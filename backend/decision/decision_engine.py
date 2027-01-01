import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Player, Team, UserSquad, UserPick, Gameweek, PlayerProjection
from backend.ingestion.current_state import CurrentGameStateManager
from backend.user.user_squad import UserSquadManager
from backend.services.fpl_history_service import FPLHistoryService
from backend.optimizer.squad_optimizer import SquadOptimizer

logger = logging.getLogger("decision_engine")

class ActionType(str, Enum):
    ROLL = "ROLL"
    TRANSFER = "TRANSFER"
    CAPTAIN = "CAPTAIN"
    START_BENCH = "START_BENCH"
    CHIP = "CHIP"

@dataclass(frozen=True)
class DecisionAction:
    action_type: ActionType
    player_out_id: Optional[int] = None
    player_in_id: Optional[int] = None
    captain_id: Optional[int] = None
    vice_captain_id: Optional[int] = None
    starter_ids: Optional[List[int]] = None
    chip_name: Optional[str] = None
    description: str = ""

@dataclass
class DecisionState:
    """
    Immutable representation of manager decision context derived dynamically from real user state.
    """
    fpl_entry_id: Optional[int]
    current_gameweek: int
    target_gameweek: int
    current_squad_ids: List[int]
    starter_ids: List[int]
    bench_ids: List[int]
    captain_id: Optional[int]
    vice_captain_id: Optional[int]
    bank: int  # in £0.1m units (e.g. 10 = £1.0m)
    free_transfers: int
    active_chip: Optional[str]
    used_chips: List[str]
    available_chips: List[str]
    squad_value: int
    total_budget: int
    selling_prices: Dict[int, int] = field(default_factory=dict)
    selling_value: int = 0
    squad_source: str = "OFFICIAL_CONFIRMED_SQUAD"

@dataclass
class HypotheticalDecisionState:
    """
    Resulting state after applying a hypothetical action to a DecisionState.
    Does NOT mutate real database UserSquad state or historical snapshots.
    """
    base_state: DecisionState
    action: DecisionAction
    is_legal: bool
    legality_reason: str
    resulting_squad_ids: List[int]
    resulting_starter_ids: List[int]
    resulting_bench_ids: List[int]
    resulting_captain_id: Optional[int]
    resulting_vice_captain_id: Optional[int]
    resulting_bank: int
    resulting_free_transfers: int
    transfer_cost_pts: int
    resulting_chip: Optional[str]

class DecisionStateEngine:
    def __init__(self, db: Session, read_only: bool = False, allow_external_fetch: bool = True):
        self.db = db
        self.read_only = bool(read_only)
        self.allow_external_fetch = bool(allow_external_fetch)
        self.history_service = FPLHistoryService(
            db,
            allow_external_fetch=self.allow_external_fetch,
            read_only=self.read_only,
        )

    def build_decision_state(
        self,
        fpl_entry_id: Optional[int] = None,
        target_gw: Optional[int] = None,
        use_draft: bool = False
    ) -> DecisionState:
        """
        Build DecisionState dynamically from real user squad (grounded in official confirmed squad
        unless use_draft=True is explicitly selected), clamping stale/live target gameweeks to
        next_actionable_gameweek, and deriving actual FPL selling prices.
        """
        from backend.ingestion.season_state import SeasonStateManager
        from backend.models import GameweekTeamSnapshot
        import json

        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        curr_gw = s_state.active_gameweek if s_state.active_gameweek is not None else s_state.next_actionable_gameweek

        cutoff = max(s_state.last_completed_gameweek or 0, s_state.active_gameweek or 0)
        if target_gw is None or int(target_gw) <= cutoff:
            tgt_gw = s_state.next_actionable_gameweek
        else:
            tgt_gw = int(target_gw)

        squad_mgr = UserSquadManager(self.db)
        if self.read_only:
            user_squad = squad_mgr.get_existing_user_squad()
            if user_squad is None:
                user_squad = UserSquad(
                    id=0,
                    name="My FPL Team",
                    bank=0,
                    free_transfers=1,
                    active_chip=None,
                )
        else:
            user_squad = squad_mgr.get_or_create_user_squad()
        entry_id = int(fpl_entry_id) if fpl_entry_id is not None else user_squad.fpl_entry_id
        squad_matches_entry = bool(
            user_squad is not None and (
                (entry_id is None and user_squad.fpl_entry_id is None)
                or (entry_id is not None and user_squad.fpl_entry_id == int(entry_id))
            )
        )

        used_chips_map = self.history_service.get_used_chips_map(entry_id, for_gw=tgt_gw)
        used_chips = list(used_chips_map.keys())

        all_chips = ["wildcard", "freehit", "benchboost", "triplecaptain"]
        available_chips = [c for c in all_chips if c not in used_chips]

        confirmed_gw = s_state.active_gameweek if s_state.active_gameweek is not None else s_state.last_completed_gameweek
        snap, reverted_from_freehit_gw = squad_mgr._resolve_effective_confirmed_snapshot(
            entry_id=entry_id,
            confirmed_gw=confirmed_gw,
        )
        if confirmed_gw and snap is None and not squad_matches_entry:
            fallback_q = self.db.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.gameweek_id <= confirmed_gw
            )
            if entry_id is not None:
                fallback_q = fallback_q.filter(GameweekTeamSnapshot.fpl_entry_id == int(entry_id))
            else:
                fallback_q = fallback_q.filter(GameweekTeamSnapshot.fpl_entry_id.is_(None))
            for cand in fallback_q.order_by(
                GameweekTeamSnapshot.gameweek_id.desc(),
                GameweekTeamSnapshot.is_final.desc(),
                GameweekTeamSnapshot.id.desc(),
            ).all():
                if not squad_mgr._is_freehit_chip(cand.active_chip) or cand.gameweek_id == 1:
                    snap = cand
                    break

        snap_picks = []
        if snap and snap.picks_json:
            try:
                snap_picks = json.loads(snap.picks_json)
            except Exception:
                snap_picks = []

        snap_ids = [int(p["id"]) for p in snap_picks if isinstance(p, dict) and "id" in p]
        snap_cap = next((int(p["id"]) for p in snap_picks if isinstance(p, dict) and p.get("is_captain")), None)
        snap_vc = next((int(p["id"]) for p in snap_picks if isinstance(p, dict) and p.get("is_vice_captain")), None)
        picks = sorted(user_squad.picks, key=lambda x: x.position) if (squad_matches_entry and user_squad) else []
        user_pick_ids = [int(p.player_id) for p in picks]
        user_cap = next((int(p.player_id) for p in picks if p.is_captain), None)
        user_vc = next((int(p.player_id) for p in picks if p.is_vice_captain), None)
        is_local_draft = bool(
            squad_matches_entry
            and len(snap_ids) == 15
            and (snap_ids != user_pick_ids or snap_cap != user_cap or snap_vc != user_vc)
        )

        if not squad_matches_entry:
            # Requested manager does not match singleton UserSquad: never use UserSquad picks, bank, FTs, or chip
            if len(snap_ids) == 15:
                squad_ids = snap_ids
                starter_ids = [int(p["id"]) for p in snap_picks if p.get("is_starter", p.get("position_order", 1) <= 11)]
                bench_ids = [int(p["id"]) for p in snap_picks if not p.get("is_starter", p.get("position_order", 1) <= 11)]
                cap_id = next((int(p["id"]) for p in snap_picks if p.get("is_captain")), starter_ids[0] if starter_ids else None)
                vc_id = next((int(p["id"]) for p in snap_picks if p.get("is_vice_captain")), starter_ids[1] if len(starter_ids) > 1 else None)
                squad_source = "OFFICIAL_CONFIRMED_SQUAD"
            else:
                squad_ids = []
                starter_ids = []
                bench_ids = []
                cap_id = None
                vc_id = None
                squad_source = "UNAVAILABLE_MANAGER_STATE"
            bank = 0
        elif not use_draft and is_local_draft and len(snap_ids) == 15:
            # Ground in official confirmed squad rather than unconfirmed local draft
            squad_ids = snap_ids
            starter_ids = [int(p["id"]) for p in snap_picks if p.get("is_starter", p.get("position_order", 1) <= 11)]
            bench_ids = [int(p["id"]) for p in snap_picks if not p.get("is_starter", p.get("position_order", 1) <= 11)]
            cap_id = next((int(p["id"]) for p in snap_picks if p.get("is_captain")), starter_ids[0] if starter_ids else None)
            vc_id = next((int(p["id"]) for p in snap_picks if p.get("is_vice_captain")), starter_ids[1] if len(starter_ids) > 1 else None)
            bank = snap.bank if (snap and snap.bank is not None) else (user_squad.bank or 0)
            squad_source = "OFFICIAL_CONFIRMED_SQUAD"
        else:
            squad_ids = user_pick_ids
            starters = [p for p in picks if (p.position <= 11 or p.multiplier > 0)]
            bench = [p for p in picks if not (p.position <= 11 or p.multiplier > 0)]
            starter_ids = [p.player_id for p in starters]
            bench_ids = [p.player_id for p in bench]
            cap_pick = next((p for p in picks if p.is_captain), None)
            vc_pick = next((p for p in picks if p.is_vice_captain), None)
            cap_id = cap_pick.player_id if cap_pick else (starter_ids[0] if starter_ids else None)
            vc_id = vc_pick.player_id if vc_pick else (starter_ids[1] if len(starter_ids) > 1 else None)
            bank = user_squad.bank if user_squad.bank is not None else (snap.bank if snap and snap.bank is not None else 0)
            squad_source = "LOCAL_DRAFT" if (use_draft and is_local_draft) else "OFFICIAL_CONFIRMED_SQUAD"

        players_map = {p.id: p for p in self.db.query(Player).filter(Player.id.in_(squad_ids)).all()} if squad_ids else {}
        squad_value = sum(players_map[pid].now_cost for pid in squad_ids if pid in players_map)

        fin_state = self.history_service.derive_financial_and_transfer_state(
            target_entry_id=entry_id,
            squad_player_ids=squad_ids
        )
        if not squad_matches_entry:
            if squad_source == "UNAVAILABLE_MANAGER_STATE":
                bank = 0
                resolved_fts = 1
                resolved_chip = None
            else:
                bank = snap.bank if (snap and snap.bank is not None) else (fin_state.get("last_deadline_bank", 0) if fin_state else 0)
                resolved_fts = (fin_state.get("free_transfers", 1) if fin_state else 1) or 1
                resolved_chip = None
        elif not use_draft:
            # Grounding in official confirmed squad: prefer official derived FTs and never leak a local draft chip
            derived_fts = fin_state.get("free_transfers") if (fin_state and fin_state.get("free_transfers_source") == "DERIVED_FROM_OFFICIAL_HISTORY") else None
            fallback_fts = user_squad.free_transfers if (user_squad is not None and user_squad.free_transfers is not None) else 1
            resolved_fts = int(derived_fts) if derived_fts is not None else int(fallback_fts)
            resolved_chip = None
            if reverted_from_freehit_gw is not None and snap and snap.bank is not None:
                bank = snap.bank
        else:
            derived_fts = fin_state.get("free_transfers") if (fin_state and fin_state.get("free_transfers_source") == "DERIVED_FROM_OFFICIAL_HISTORY") else None
            draft_fts = user_squad.free_transfers if (user_squad is not None and user_squad.free_transfers is not None) else None
            if is_local_draft or (entry_id is None and draft_fts is not None):
                resolved_fts = int(draft_fts) if draft_fts is not None else 1
            elif draft_fts is not None and derived_fts is not None and int(draft_fts) != int(derived_fts):
                # Preserve explicit local draft FT balance (including 0 FT after spending free transfers in draft)
                resolved_fts = int(draft_fts)
            else:
                resolved_fts = int(derived_fts) if derived_fts is not None else (int(draft_fts) if draft_fts is not None else 1)
            resolved_chip = user_squad.active_chip

        snap_sell_map = {
            int(p["id"]): int(p["selling_price"])
            for p in snap_picks
            if isinstance(p, dict) and p.get("id") is not None and p.get("selling_price") is not None
        }
        pricing_map = fin_state.get("per_player_pricing", {}) or {}
        selling_prices: Dict[int, int] = {}
        for pid in squad_ids:
            p_entry = pricing_map.get(pid)
            if (
                p_entry
                and p_entry.get("selling_price") is not None
                and not (p_entry.get("price_source") == "CURRENT_COST_FALLBACK" and pid in snap_sell_map)
            ):
                selling_prices[pid] = int(p_entry["selling_price"])
            elif pid in snap_sell_map:
                selling_prices[pid] = snap_sell_map[pid]
            elif pid in players_map:
                selling_prices[pid] = int(players_map[pid].now_cost)

        selling_value = sum(selling_prices.get(pid, players_map[pid].now_cost) for pid in squad_ids if pid in players_map)
        total_budget = selling_value + bank

        return DecisionState(
            fpl_entry_id=entry_id,
            current_gameweek=curr_gw,
            target_gameweek=tgt_gw,
            current_squad_ids=squad_ids,
            starter_ids=starter_ids,
            bench_ids=bench_ids,
            captain_id=cap_id,
            vice_captain_id=vc_id,
            bank=bank,
            free_transfers=resolved_fts,
            active_chip=resolved_chip,
            used_chips=used_chips,
            available_chips=available_chips,
            squad_value=squad_value,
            total_budget=total_budget,
            selling_prices=selling_prices,
            selling_value=selling_value,
            squad_source=squad_source
        )

    def evaluate_hypothetical_action(
        self,
        base_state: DecisionState,
        action: DecisionAction
    ) -> HypotheticalDecisionState:
        """
        Apply a hypothetical DecisionAction to a base DecisionState.
        Returns HypotheticalDecisionState without mutating persistent DB state.
        """
        if action.action_type == ActionType.ROLL:
            return HypotheticalDecisionState(
                base_state=base_state,
                action=action,
                is_legal=True,
                legality_reason="Roll transfer preserves squad state and advances to target Gameweek.",
                resulting_squad_ids=list(base_state.current_squad_ids),
                resulting_starter_ids=list(base_state.starter_ids),
                resulting_bench_ids=list(base_state.bench_ids),
                resulting_captain_id=base_state.captain_id,
                resulting_vice_captain_id=base_state.vice_captain_id,
                resulting_bank=base_state.bank,
                resulting_free_transfers=min(5, base_state.free_transfers + 1),
                transfer_cost_pts=0,
                resulting_chip=base_state.active_chip
            )

        elif action.action_type == ActionType.TRANSFER:
            p_out_id = action.player_out_id
            p_in_id = action.player_in_id

            if not p_out_id or not p_in_id:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason="Transfer action requires both player_out_id and player_in_id.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            # 1. Ownership audit
            if p_out_id not in base_state.current_squad_ids:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Player OUT ID {p_out_id} is not owned in current squad.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            if p_in_id in base_state.current_squad_ids:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Player IN ID {p_in_id} is ALREADY owned in current squad.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            p_out = self.db.query(Player).filter(Player.id == p_out_id).first()
            p_in = self.db.query(Player).filter(Player.id == p_in_id).first()

            if not p_out or not p_in:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason="Player OUT or Player IN not found in database.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            # 2. Position compatibility audit
            if p_out.element_type != p_in.element_type:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Position mismatch: Cannot swap {p_out.element_type} ({p_out.web_name}) for {p_in.element_type} ({p_in.web_name}).",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            # 3. Budget / Financial audit (using derived FPL selling_price after 50% profit sell-on rule)
            sell_price = base_state.selling_prices.get(p_out.id, p_out.now_cost) if base_state.selling_prices else p_out.now_cost
            resulting_bank = base_state.bank + sell_price - p_in.now_cost
            if resulting_bank < 0:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Insufficient funds: Transfer requires £{p_in.now_cost/10:.1f}m, but available funds are £{(base_state.bank + sell_price)/10:.1f}m (selling price £{sell_price/10:.1f}m + bank £{base_state.bank/10:.1f}m).",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            # 4. Club limit audit (max 3 per PL team)
            resulting_squad_ids = [pid if pid != p_out_id else p_in_id for pid in base_state.current_squad_ids]
            squad_players = self.db.query(Player).filter(Player.id.in_(resulting_squad_ids)).all()

            team_counts = {}
            for p in squad_players:
                team_counts[p.team_id] = team_counts.get(p.team_id, 0) + 1
                if team_counts[p.team_id] > settings.MAX_PLAYERS_PER_TEAM:
                    team_name = p.team.short_name if p.team else str(p.team_id)
                    return HypotheticalDecisionState(
                        base_state=base_state, action=action, is_legal=False,
                        legality_reason=f"Club limit exceeded: Resulting squad has {team_counts[p.team_id]} players from team {team_name} (max 3 allowed).",
                        resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                        resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                        resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                        resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                    )

            # 5. Resulting starter / bench / captain updates
            resulting_starter_ids = [pid if pid != p_out_id else p_in_id for pid in base_state.starter_ids]
            resulting_bench_ids = [pid if pid != p_out_id else p_in_id for pid in base_state.bench_ids]

            res_captain_id = p_in_id if base_state.captain_id == p_out_id else base_state.captain_id
            res_vc_id = p_in_id if base_state.vice_captain_id == p_out_id else base_state.vice_captain_id

            # 6. Transfer cost calculation (respecting active Wildcard / Free Hit)
            chip_norm = str(base_state.active_chip or "").strip().lower()
            if chip_norm in ("wildcard", "freehit"):
                res_ft = base_state.free_transfers
                transfer_cost_pts = 0
            elif base_state.free_transfers >= 1:
                res_ft = base_state.free_transfers - 1
                transfer_cost_pts = 0
            else:
                res_ft = 0
                transfer_cost_pts = 4

            return HypotheticalDecisionState(
                base_state=base_state,
                action=action,
                is_legal=True,
                legality_reason=f"Legal transfer: {p_out.web_name} (sell £{sell_price/10:.1f}m) -> {p_in.web_name} (buy £{p_in.now_cost/10:.1f}m). Resulting bank: £{resulting_bank/10:.1f}m.",
                resulting_squad_ids=resulting_squad_ids,
                resulting_starter_ids=resulting_starter_ids,
                resulting_bench_ids=resulting_bench_ids,
                resulting_captain_id=res_captain_id,
                resulting_vice_captain_id=res_vc_id,
                resulting_bank=resulting_bank,
                resulting_free_transfers=res_ft,
                transfer_cost_pts=transfer_cost_pts,
                resulting_chip=base_state.active_chip
            )

        elif action.action_type == ActionType.CAPTAIN:
            cap_id = action.captain_id or base_state.captain_id
            vc_id = action.vice_captain_id or base_state.vice_captain_id

            if cap_id not in base_state.starter_ids:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Captain ID {cap_id} is not in starting XI.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )

            return HypotheticalDecisionState(
                base_state=base_state, action=action, is_legal=True,
                legality_reason="Legal captaincy update.",
                resulting_squad_ids=list(base_state.current_squad_ids),
                resulting_starter_ids=list(base_state.starter_ids),
                resulting_bench_ids=list(base_state.bench_ids),
                resulting_captain_id=cap_id, resulting_vice_captain_id=vc_id,
                resulting_bank=base_state.bank, resulting_free_transfers=base_state.free_transfers,
                transfer_cost_pts=0, resulting_chip=base_state.active_chip
            )

        elif action.action_type == ActionType.CHIP:
            chip_name = (action.chip_name or "").lower().strip()
            if chip_name not in base_state.available_chips:
                return HypotheticalDecisionState(
                    base_state=base_state, action=action, is_legal=False,
                    legality_reason=f"Chip '{chip_name}' has already been used or is not available for selection in Gameweek {base_state.target_gameweek}.",
                    resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                    resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                    resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                    resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=base_state.active_chip
                )
            return HypotheticalDecisionState(
                base_state=base_state, action=action, is_legal=True,
                legality_reason=f"Legal chip activation: {chip_name.upper()}.",
                resulting_squad_ids=list(base_state.current_squad_ids), resulting_starter_ids=list(base_state.starter_ids),
                resulting_bench_ids=list(base_state.bench_ids), resulting_captain_id=base_state.captain_id,
                resulting_vice_captain_id=base_state.vice_captain_id, resulting_bank=base_state.bank,
                resulting_free_transfers=base_state.free_transfers, transfer_cost_pts=0, resulting_chip=chip_name
            )


        # Fallback for unhandled action types
        return HypotheticalDecisionState(
            base_state=base_state, action=action, is_legal=True,
            legality_reason="Default state transition.",
            resulting_squad_ids=list(base_state.current_squad_ids),
            resulting_starter_ids=list(base_state.starter_ids),
            resulting_bench_ids=list(base_state.bench_ids),
            resulting_captain_id=base_state.captain_id,
            resulting_vice_captain_id=base_state.vice_captain_id,
            resulting_bank=base_state.bank,
            resulting_free_transfers=base_state.free_transfers,
            transfer_cost_pts=0, resulting_chip=base_state.active_chip
        )

    def evaluate_action_with_optimizer(
        self,
        base_state: DecisionState,
        action: DecisionAction,
        mode: str = "MEDIUM_TERM"
    ) -> Dict[str, Any]:
        """
        Evaluate hypothetical decision outcome using model projections.
        Consumes the decision context without mutating persistent base state or optimizer.
        """
        hyp_state = self.evaluate_hypothetical_action(base_state, action)
        if not hyp_state.is_legal:
            return {
                "is_legal": False,
                "legality_reason": hyp_state.legality_reason,
                "projected_starting_xi_xp": 0.0,
                "net_projected_xp": 0.0,
                "hypothetical_state": hyp_state
            }

        # Query projections for target gameweek
        projs = self.db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id == base_state.target_gameweek,
            PlayerProjection.source == "internal"
        ).all()
        proj_map = {p.player_id: p.expected_points for p in projs}

        # Calculate starting XI score for hypothetical resulting squad
        cap_id = hyp_state.resulting_captain_id
        starting_xi_xp = 0.0

        for pid in hyp_state.resulting_starter_ids:
            base_xp = proj_map.get(pid, 0.0)
            if pid == cap_id:
                mult = 3 if hyp_state.resulting_chip == "triplecaptain" else 2
            else:
                mult = 1
            starting_xi_xp += base_xp * mult

        if hyp_state.resulting_chip == "benchboost":
            for pid in hyp_state.resulting_bench_ids:
                starting_xi_xp += proj_map.get(pid, 0.0)

        net_xp = round(starting_xi_xp - hyp_state.transfer_cost_pts, 2)

        return {
            "is_legal": True,
            "legality_reason": hyp_state.legality_reason,
            "projected_starting_xi_xp": round(starting_xi_xp, 2),
            "transfer_cost_pts": hyp_state.transfer_cost_pts,
            "net_projected_xp": net_xp,
            "hypothetical_state": hyp_state
        }

    def get_decision_context_dict(
        self,
        fpl_entry_id: Optional[int] = None,
        target_gw: Optional[int] = None,
        state: Optional[DecisionState] = None,
        use_draft: bool = False
    ) -> Dict[str, Any]:
        """
        Return structured Decision Context API object for decision layer consumption.
        Accepts pre-built `state` so callers like RollVsTransferEvaluator do not build state twice.
        """
        if state is None:
            state = self.build_decision_state(fpl_entry_id=fpl_entry_id, target_gw=target_gw, use_draft=use_draft)

        players = self.db.query(Player).filter(Player.id.in_(state.current_squad_ids)).all()
        players_map = {p.id: p for p in players}

        squad_list = []
        for pid in state.current_squad_ids:
            p = players_map.get(pid)
            if p:
                sell_p = state.selling_prices.get(pid, p.now_cost) if state.selling_prices else p.now_cost
                squad_list.append({
                    "id": p.id,
                    "web_name": p.web_name,
                    "position": p.element_type,
                    "team_name": p.team.short_name if p.team else "",
                    "now_cost": p.now_cost,
                    "price_str": f"£{p.now_cost/10:.1f}m",
                    "selling_price": sell_p,
                    "selling_price_str": f"£{sell_p/10:.1f}m",
                    "is_starter": (pid in state.starter_ids),
                    "is_captain": (pid == state.captain_id),
                    "is_vice_captain": (pid == state.vice_captain_id)
                })

        return {
            "fpl_entry_id": state.fpl_entry_id,
            "current_gameweek": state.current_gameweek,
            "target_gameweek": state.target_gameweek,
            "squad_source": state.squad_source,
            "bank": state.bank,
            "bank_str": f"£{state.bank / 10.0:.1f}m",
            "free_transfers": state.free_transfers,
            "active_chip": state.active_chip,
            "used_chips": state.used_chips,
            "available_chips": state.available_chips,
            "squad_value_str": f"£{state.squad_value / 10.0:.1f}m",
            "selling_value_str": f"£{(state.selling_value or state.squad_value) / 10.0:.1f}m",
            "total_budget_str": f"£{state.total_budget / 10.0:.1f}m",
            "current_squad": squad_list,
            "available_decision_actions": {
                "roll": True,
                "transfer": True,
                "captain": True,
                "start_bench": True,
                "chip": len(state.available_chips) > 0
            }
        }
