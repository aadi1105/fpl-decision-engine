import logging
import time
from dataclasses import dataclass
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Player, Team, PlayerProjection
from backend.ingestion.current_state import CurrentGameStateManager
from backend.decision.decision_engine import (
    DecisionStateEngine, DecisionState, DecisionAction, ActionType, HypotheticalDecisionState
)
from backend.optimizer.squad_optimizer import SquadOptimizer

logger = logging.getLogger("roll_vs_transfer")

class RollVsTransferEvaluator:
    # Option value (in GW0-equivalent xP) of retaining/banking a Free Transfer into the next Gameweek
    # when 1 <= free_transfers < 5 (and not on Wildcard / Free Hit).
    FT_RETENTION_OPTION_VALUE: float = 0.50

    def __init__(self, db: Session, read_only: bool = False, allow_external_fetch: bool = True):
        self.db = db
        self.read_only = bool(read_only)
        self.allow_external_fetch = bool(allow_external_fetch)
        self.state_engine = DecisionStateEngine(
            db,
            read_only=self.read_only,
            allow_external_fetch=self.allow_external_fetch,
        )

    @staticmethod
    def compute_transfer_hit_cost(
        num_transfers: int,
        free_transfers: int,
        active_chip: Optional[str] = None,
    ) -> int:
        """
        Compute exact one-time FPL transfer hit points (4 pts per transfer exceeding free_transfers).
        Wildcard and Free Hit waive all transfer hit costs (0 pts).
        """
        chip_norm = (active_chip or "").strip().lower()
        if chip_norm in ("wildcard", "freehit"):
            return 0
        paid_transfers = max(0, int(num_transfers) - max(0, int(free_transfers)))
        return paid_transfers * 4

    @staticmethod
    def compute_resulting_free_transfers(
        num_transfers: int,
        free_transfers: int,
        active_chip: Optional[str] = None,
        roll_next_gw: bool = True,
    ) -> int:
        """
        Compute resulting free transfers under 2024/25+ FPL rules (max 5 FTs):
        - Wildcard / Free Hit preserve banked FTs without consuming or accruing +1 FT.
        - Otherwise remaining = max(0, free_transfers - num_transfers); next GW = min(5, remaining + 1).
        """
        chip_norm = (active_chip or "").strip().lower()
        cur_ft = max(0, min(5, int(free_transfers)))
        if chip_norm in ("wildcard", "freehit"):
            return cur_ft
        remaining = max(0, cur_ft - max(0, int(num_transfers)))
        return min(5, remaining + 1) if roll_next_gw else remaining

    @staticmethod
    def compute_horizon_weighted_hit(
        transfer_cost_pts: int,
        horizon_weights: List[float],
    ) -> float:
        """
        Scale a one-time GW0 transfer hit consistently onto the normalized horizon objective:
            gross_xp = w_0 * XI_0 + sum_{k>=1} w_k * XI_k   (where sum(w_k) = 1.0)
            net_xp   = w_0 * (XI_0 - hit) + sum_{k>=1} w_k * XI_k
                     = gross_xp - w_0 * hit
        For 1-GW (w_0=1.0), effective hit = 1.00 * hit (4.0 for -4).
        For 4-GW (w_0=0.55), effective hit = 0.55 * hit (2.20 per-GW = 4.0 discounted cumulative).
        For 7-GW (w_0=0.30), effective hit = 0.30 * hit (1.20 per-GW = 4.0 discounted cumulative).
        """
        w0 = float(horizon_weights[0]) if horizon_weights else 1.0
        return round(float(transfer_cost_pts) * w0, 4)

    @classmethod
    def compute_net_horizon_score(
        cls,
        gross_horizon_xp: float,
        transfer_cost_pts: int,
        horizon_weights: List[float],
    ) -> float:
        """Return net horizon-weighted xP deducting one-time GW0 hit consistently with horizon_weights."""
        eff_hit = cls.compute_horizon_weighted_hit(transfer_cost_pts, horizon_weights)
        return round(float(gross_horizon_xp) - eff_hit, 4)

    def _resolve_horizon_weights(self, target_gw: int, mode: str = "MEDIUM_TERM") -> tuple[List[int], List[float]]:
        """
        Resolve Gameweek horizon and decay weights for the requested decision mode.
        """
        m = (mode or "MEDIUM_TERM").upper().strip()
        if m in ("NEXT_GW", "SINGLE_GW", "CURRENT_GW_ONLY", "MODE_1"):
            gws = [target_gw]
            raw_w = [1.0]
        elif m in ("SHORT_TERM", "CURRENT_GW_PLUS_1", "MODE_2"):
            gws = list(range(target_gw, min(39, target_gw + 2)))
            raw_w = [0.65, 0.35][:len(gws)]
        elif m in ("LONG_TERM", "CURRENT_GW_PLUS_6", "MODE_4"):
            gws = list(range(target_gw, min(39, target_gw + 7)))
            raw_w = [0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05][:len(gws)]
        else:
            # Default: MEDIUM_TERM / CURRENT_GW_PLUS_3 / MODE_3 (4-GW weighted horizon)
            gws = list(range(target_gw, min(39, target_gw + 4)))
            raw_w = [0.55, 0.20, 0.15, 0.10][:len(gws)]

        if not gws:
            gws = [target_gw]
            raw_w = [1.0]

        w_sum = sum(raw_w) or 1.0
        weights = [w / w_sum for w in raw_w]
        return gws, weights

    def _build_projection_maps(
        self,
        target_gw: int,
        mode: str = "MEDIUM_TERM",
        squad_ids: Optional[List[int]] = None
    ) -> tuple[Dict[int, float], Dict[int, float], List[int], List[float]]:
        """
        Return (weighted_proj_map, gw0_proj_map, horizon_gws, weights).
        Ensures NEXT_GW (1-GW) and MEDIUM_TERM (4-GW weighted) use their distinct horizon objectives.
        """
        horizon_gws, weights = self._resolve_horizon_weights(target_gw, mode)
        q = self.db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id.in_(horizon_gws),
            PlayerProjection.source == "internal"
        )
        if squad_ids is not None:
            q = q.filter(PlayerProjection.player_id.in_(squad_ids))
        projs = q.all()

        by_gw: Dict[int, Dict[int, float]] = {g: {} for g in horizon_gws}
        all_pids = set(squad_ids) if squad_ids else set()
        for pr in projs:
            by_gw.setdefault(pr.gameweek_id, {})[pr.player_id] = float(pr.expected_points or 0.0)
            all_pids.add(pr.player_id)

        gw0_map = by_gw.get(target_gw, {})
        weighted_map: Dict[int, float] = {}
        for pid in all_pids:
            gw0_val = gw0_map.get(pid, 0.0)
            w_score = 0.0
            for g, w in zip(horizon_gws, weights):
                g_map = by_gw.get(g, {})
                # If a future GW in horizon has projections in DB, use it; otherwise fallback to gw0_val
                val = g_map.get(pid, gw0_val if not g_map else 0.0)
                w_score += w * val
            weighted_map[pid] = w_score

        return weighted_map, gw0_map, horizon_gws, weights

    def _evaluate_squad_lineup(
        self,
        squad_ids: List[int],
        target_gw: int,
        active_chip: Optional[str] = None,
        mode: str = "NEXT_GW",
        proj_map: Optional[Dict[int, float]] = None,
        gw0_proj_map: Optional[Dict[int, float]] = None
    ) -> Dict[str, Any]:
        """
        Evaluate optimal 11 starting XI, bench, formation, and captaincy from a 15-player squad
        under the requested projection horizon (`mode`).
        """
        players = self.db.query(Player).filter(Player.id.in_(squad_ids)).all()

        if proj_map is None or gw0_proj_map is None:
            proj_map, gw0_proj_map, _, _ = self._build_projection_maps(
                target_gw=target_gw,
                mode=mode,
                squad_ids=squad_ids
            )

        gkps = [p for p in players if p.element_type == "GKP"]
        defs = [p for p in players if p.element_type == "DEF"]
        mids = [p for p in players if p.element_type == "MID"]
        fwds = [p for p in players if p.element_type == "FWD"]

        gkps.sort(key=lambda p: (proj_map.get(p.id, 0.0), gw0_proj_map.get(p.id, 0.0)), reverse=True)
        defs.sort(key=lambda p: (proj_map.get(p.id, 0.0), gw0_proj_map.get(p.id, 0.0)), reverse=True)
        mids.sort(key=lambda p: (proj_map.get(p.id, 0.0), gw0_proj_map.get(p.id, 0.0)), reverse=True)
        fwds.sort(key=lambda p: (proj_map.get(p.id, 0.0), gw0_proj_map.get(p.id, 0.0)), reverse=True)

        starter_gkp = gkps[0] if gkps else None
        bench_gkp = gkps[1] if len(gkps) > 1 else None

        valid_formations = [
            (3, 5, 2), (3, 4, 3), (4, 4, 2), (4, 5, 1),
            (4, 3, 3), (5, 3, 2), (5, 4, 1), (5, 2, 3)
        ]

        best_score = -1.0
        best_starters = []
        best_bench = []
        best_formation_str = "3-4-3"

        for n_def, n_mid, n_fwd in valid_formations:
            if len(defs) < n_def or len(mids) < n_mid or len(fwds) < n_fwd:
                continue

            sel_defs = defs[:n_def]
            sel_mids = mids[:n_mid]
            sel_fwds = fwds[:n_fwd]

            b_defs = defs[n_def:]
            b_mids = mids[n_mid:]
            b_fwds = fwds[n_fwd:]

            curr_starters = ([starter_gkp] if starter_gkp else []) + sel_defs + sel_mids + sel_fwds
            curr_bench = ([bench_gkp] if bench_gkp else []) + b_defs + b_mids + b_fwds

            cap = max(curr_starters, key=lambda p: proj_map.get(p.id, 0.0)) if curr_starters else None
            cap_xp = proj_map.get(cap.id, 0.0) if cap else 0.0

            base_starters_xp = sum(proj_map.get(p.id, 0.0) for p in curr_starters)
            tot_xp = base_starters_xp + cap_xp

            if active_chip == "benchboost":
                tot_xp += sum(proj_map.get(p.id, 0.0) for p in curr_bench)

            if tot_xp > best_score:
                best_score = tot_xp
                best_starters = curr_starters
                best_bench = curr_bench
                best_formation_str = f"{n_def}-{n_mid}-{n_fwd}"

        cap = max(best_starters, key=lambda p: proj_map.get(p.id, 0.0)) if best_starters else None
        vc_cands = [p for p in best_starters if p.id != (cap.id if cap else None)]
        vc = max(vc_cands, key=lambda p: proj_map.get(p.id, 0.0)) if vc_cands else None

        gw0_cap_xp = gw0_proj_map.get(cap.id, 0.0) if cap else 0.0
        gw0_starters_xp = sum(gw0_proj_map.get(p.id, 0.0) for p in best_starters)
        gw0_total = gw0_starters_xp + gw0_cap_xp
        if active_chip == "benchboost":
            gw0_total += sum(gw0_proj_map.get(p.id, 0.0) for p in best_bench)

        return {
            "starting_11": [
                {
                    "id": p.id,
                    "web_name": p.web_name,
                    "position": p.element_type,
                    "gw0_xp": round(gw0_proj_map.get(p.id, 0.0), 2),
                    "horizon_xp": round(proj_map.get(p.id, 0.0), 2),
                }
                for p in best_starters
            ],
            "bench": [
                {
                    "id": p.id,
                    "web_name": p.web_name,
                    "position": p.element_type,
                    "gw0_xp": round(gw0_proj_map.get(p.id, 0.0), 2),
                    "horizon_xp": round(proj_map.get(p.id, 0.0), 2),
                }
                for p in best_bench
            ],
            "captain": {"id": cap.id, "web_name": cap.web_name} if cap else None,
            "vice_captain": {"id": vc.id, "web_name": vc.web_name} if vc else None,
            "formation": best_formation_str,
            "current_gw_starting_xi_xp": round(gw0_starters_xp, 2),
            "immediate_gw_total_xp": round(gw0_total, 2),
            "captain_contribution_xp": round(proj_map.get(cap.id, 0.0) if cap else 0.0, 2),
            "total_score": round(best_score, 2)
        }

    def evaluate_roll_baseline(
        self,
        base_state: DecisionState,
        mode: str = "MEDIUM_TERM",
        proj_map: Optional[Dict[int, float]] = None,
        gw0_proj_map: Optional[Dict[int, float]] = None
    ) -> Dict[str, Any]:
        """
        Evaluate Roll baseline for user's actual current squad with 0 transfer penalty.
        Re-evaluates optimal lineup, formation, and captaincy for current 15 players.
        """
        roll_action = DecisionAction(action_type=ActionType.ROLL, description="Roll transfer")
        hyp = self.state_engine.evaluate_hypothetical_action(base_state, roll_action)

        opt_res = self._evaluate_squad_lineup(
            squad_ids=base_state.current_squad_ids,
            target_gw=base_state.target_gameweek,
            active_chip=base_state.active_chip,
            mode=mode,
            proj_map=proj_map,
            gw0_proj_map=gw0_proj_map
        )

        starting_xi_xp = opt_res["total_score"]
        chip_norm = (base_state.active_chip or "").strip().lower()
        is_unlimited_chip = chip_norm in ("wildcard", "freehit")
        ft_option_value = (
            self.FT_RETENTION_OPTION_VALUE
            if (not is_unlimited_chip and 1 <= base_state.free_transfers < 5)
            else 0.0
        )
        resulting_fts = self.compute_resulting_free_transfers(
            num_transfers=0,
            free_transfers=base_state.free_transfers,
            active_chip=base_state.active_chip,
            roll_next_gw=True,
        )

        return {
            "action": "ROLL",
            "is_legal": True,
            "transfer_cost_pts": 0,
            "effective_horizon_hit_pts": 0.0,
            "projected_starting_xi_xp": round(starting_xi_xp, 2),
            "immediate_gw_xp": opt_res.get("immediate_gw_total_xp", round(starting_xi_xp, 2)),
            "net_projected_xp": round(starting_xi_xp, 2),
            "ft_option_value": round(ft_option_value, 2),
            "captain": opt_res.get("captain"),
            "vice_captain": opt_res.get("vice_captain"),
            "formation": opt_res.get("formation"),
            "starting_11": opt_res.get("starting_11"),
            "bench": opt_res.get("bench"),
            "resulting_bank": base_state.bank,
            "resulting_free_transfers": resulting_fts,
            "hypothetical_state": hyp
        }

    def generate_legal_single_transfers(
        self,
        base_state: DecisionState
    ) -> List[DecisionAction]:
        """
        Generate candidate 1-to-1 legal transfer actions from current squad using derived FPL selling_price.
        """
        squad_players = self.db.query(Player).filter(Player.id.in_(base_state.current_squad_ids)).all()
        team_counts = {}
        for p in squad_players:
            team_counts[p.team_id] = team_counts.get(p.team_id, 0) + 1

        actions = []
        state_mgr = CurrentGameStateManager(self.db)

        for p_out in squad_players:
            sell_price = (
                base_state.selling_prices.get(p_out.id, p_out.now_cost)
                if base_state.selling_prices
                else p_out.now_cost
            )
            max_cost = sell_price + base_state.bank
            candidates = self.db.query(Player).filter(
                ~Player.id.in_(base_state.current_squad_ids),
                Player.element_type == p_out.element_type,
                Player.now_cost <= max_cost
            ).all()

            for p_in in candidates:
                elig = state_mgr.evaluate_player_eligibility(p_in)
                if not elig["is_optimizer_eligible"]:
                    continue

                c_team = p_in.team_id
                eff_count = team_counts.get(c_team, 0) - (1 if c_team == p_out.team_id else 0)
                if eff_count + 1 > settings.MAX_PLAYERS_PER_TEAM:
                    continue

                actions.append(DecisionAction(
                    action_type=ActionType.TRANSFER,
                    player_out_id=p_out.id,
                    player_in_id=p_in.id,
                    description=f"Transfer: {p_out.web_name} -> {p_in.web_name}"
                ))

        return actions

    def evaluate_roll_vs_transfer(
        self,
        fpl_entry_id: Optional[int] = None,
        target_gw: Optional[int] = None,
        mode: str = "MEDIUM_TERM",
        max_candidates: int = 25,
        use_draft: bool = False
    ) -> Dict[str, Any]:
        """
        Main Roll vs Transfer Decision Engine evaluation.
        - Builds DecisionState once (avoiding duplicate state construction).
        - Uses actual derived FPL selling_price for affordability and resulting bank.
        - Evaluates over the requested projection horizon (`NEXT_GW` vs `MEDIUM_TERM` vs `LONG_TERM`).
        - Accounts for the option value of retaining/banking a free transfer.
        """
        start_time = time.time()

        base_state = self.state_engine.build_decision_state(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft
        )
        proj_map, gw0_proj_map, horizon_gws, horizon_weights = self._build_projection_maps(
            target_gw=base_state.target_gameweek,
            mode=mode
        )

        roll_eval = self.evaluate_roll_baseline(
            base_state,
            mode=mode,
            proj_map=proj_map,
            gw0_proj_map=gw0_proj_map
        )
        roll_net_xp = roll_eval["net_projected_xp"]
        roll_immediate_xp = roll_eval["immediate_gw_xp"]
        ft_option_value = roll_eval["ft_option_value"]

        candidate_actions = self.generate_legal_single_transfers(base_state)

        candidate_actions.sort(
            key=lambda a: (
                proj_map.get(a.player_in_id, 0.0) - proj_map.get(a.player_out_id, 0.0),
                gw0_proj_map.get(a.player_in_id, 0.0) - gw0_proj_map.get(a.player_out_id, 0.0),
            ),
            reverse=True
        )

        top_candidates = candidate_actions[:max_candidates]
        all_players_map = {p.id: p for p in self.db.query(Player).all()}
        evaluated_transfers = []

        for action in top_candidates:
            hyp = self.state_engine.evaluate_hypothetical_action(base_state, action)
            if not hyp.is_legal:
                continue

            opt_res = self._evaluate_squad_lineup(
                squad_ids=hyp.resulting_squad_ids,
                target_gw=base_state.target_gameweek,
                active_chip=hyp.resulting_chip,
                mode=mode,
                proj_map=proj_map,
                gw0_proj_map=gw0_proj_map
            )

            gross_xp = opt_res["total_score"]
            effective_hit_pts = self.compute_horizon_weighted_hit(hyp.transfer_cost_pts, horizon_weights)
            net_xp = gross_xp - effective_hit_pts
            delta_vs_roll = round(net_xp - roll_net_xp, 2)
            net_gain_after_ft_option = round(delta_vs_roll - ft_option_value, 2)
            immediate_delta = round((opt_res["immediate_gw_total_xp"] - hyp.transfer_cost_pts) - roll_immediate_xp, 2)

            p_out = all_players_map.get(action.player_out_id)
            p_in = all_players_map.get(action.player_in_id)
            if not p_out or not p_in:
                continue

            sell_price = (
                base_state.selling_prices.get(p_out.id, p_out.now_cost)
                if base_state.selling_prices
                else p_out.now_cost
            )

            evaluated_transfers.append({
                "action": "TRANSFER",
                "player_out": {
                    "id": p_out.id,
                    "web_name": p_out.web_name,
                    "position": p_out.element_type,
                    "now_cost": p_out.now_cost,
                    "selling_price": sell_price,
                    "price_str": f"£{sell_price/10:.1f}m",
                    "market_price_str": f"£{p_out.now_cost/10:.1f}m",
                },
                "player_in": {
                    "id": p_in.id,
                    "web_name": p_in.web_name,
                    "position": p_in.element_type,
                    "now_cost": p_in.now_cost,
                    "price_str": f"£{p_in.now_cost/10:.1f}m",
                },
                "transfer_cost_pts": hyp.transfer_cost_pts,
                "effective_horizon_hit_pts": round(effective_hit_pts, 2),
                "projected_starting_xi_xp": round(gross_xp, 2),
                "immediate_gw_xp": round(opt_res["immediate_gw_total_xp"] - hyp.transfer_cost_pts, 2),
                "immediate_delta_vs_roll": immediate_delta,
                "net_projected_xp": round(net_xp, 2),
                "delta_vs_roll": delta_vs_roll,
                "ft_option_value": ft_option_value,
                "net_gain_after_ft_option": net_gain_after_ft_option,
                "resulting_bank": hyp.resulting_bank,
                "resulting_bank_str": f"£{hyp.resulting_bank/10:.1f}m",
                "captain": opt_res.get("captain", {}).get("web_name"),
                "formation": opt_res.get("formation"),
                "squad_changes": {
                    "captain_changed": (roll_eval.get("captain", {}).get("id") != opt_res.get("captain", {}).get("id")),
                    "formation_changed": (roll_eval.get("formation") != opt_res.get("formation"))
                }
            })

        evaluated_transfers.sort(
            key=lambda t: (t["delta_vs_roll"], t["immediate_delta_vs_roll"]),
            reverse=True
        )
        top_transfer = evaluated_transfers[0] if evaluated_transfers else None

        if top_transfer and top_transfer["delta_vs_roll"] > 0.0 and top_transfer["net_gain_after_ft_option"] > 0.0:
            rec_action = "TRANSFER"
            rec_detail = top_transfer
            explanation = (
                f"RECOMMENDATION: TRANSFER {top_transfer['player_out']['web_name']} ({top_transfer['player_out']['price_str']}) -> "
                f"{top_transfer['player_in']['web_name']} ({top_transfer['player_in']['price_str']}).\n"
                f"Across the {mode} horizon (GW{horizon_gws[0]}"
                f"{f'–GW{horizon_gws[-1]}' if len(horizon_gws) > 1 else ''}), the resulting team projects "
                f"+{top_transfer['delta_vs_roll']:.2f} xP higher than rolling "
                f"({top_transfer['net_projected_xp']:.2f} vs {roll_net_xp:.2f} xP; +{top_transfer['net_gain_after_ft_option']:.2f} xP net of the {ft_option_value:.2f} xP FT banking option value), "
                f"with a transfer cost of {top_transfer['transfer_cost_pts']} pts. Resulting bank: {top_transfer['resulting_bank_str']}."
            )
        else:
            rec_action = "ROLL"
            rec_detail = {
                "action": "ROLL",
                "transfer_cost_pts": 0,
                "projected_starting_xi_xp": roll_net_xp,
                "net_projected_xp": roll_net_xp,
                "delta_vs_roll": 0.0,
                "ft_option_value": ft_option_value,
                "resulting_bank": base_state.bank,
                "resulting_bank_str": f"£{base_state.bank/10:.1f}m"
            }
            if not evaluated_transfers:
                explanation = "RECOMMENDATION: ROLL TRANSFER. No legal single transfers are available within budget and team limits."
            elif top_transfer and top_transfer["delta_vs_roll"] > 0.0:
                explanation = (
                    f"RECOMMENDATION: ROLL TRANSFER. The top legal transfer ({top_transfer['player_out']['web_name']} -> {top_transfer['player_in']['web_name']}) "
                    f"yields +{top_transfer['delta_vs_roll']:.2f} xP ({top_transfer['net_projected_xp']:.2f} vs {roll_net_xp:.2f} xP), "
                    f"which does not exceed the +{ft_option_value:.2f} xP option value of banking your Free Transfer for GW{base_state.target_gameweek + 1}."
                )
            elif top_transfer:
                explanation = (
                    f"RECOMMENDATION: ROLL TRANSFER. The top legal transfer ({top_transfer['player_out']['web_name']} -> {top_transfer['player_in']['web_name']}) "
                    f"yields a delta of {top_transfer['delta_vs_roll']:.2f} xP vs rolling ({top_transfer['net_projected_xp']:.2f} vs {roll_net_xp:.2f} xP), "
                    f"which does not justify taking a transfer. Rolling preserves your free transfer."
                )
            else:
                explanation = "RECOMMENDATION: ROLL TRANSFER."

        elapsed_time = time.time() - start_time

        return {
            "target_gameweek": base_state.target_gameweek,
            "mode": mode,
            "horizon_gameweeks": horizon_gws,
            "horizon_weights": [round(w, 4) for w in horizon_weights],
            "decision_context": self.state_engine.get_decision_context_dict(state=base_state),
            "roll_baseline": {
                "action": "ROLL",
                "transfer_cost_pts": 0,
                "projected_starting_xi_xp": roll_net_xp,
                "immediate_gw_xp": roll_immediate_xp,
                "net_projected_xp": roll_net_xp,
                "ft_option_value": ft_option_value,
                "delta_vs_roll": 0.0,
                "resulting_bank": base_state.bank,
                "resulting_bank_str": f"£{base_state.bank/10:.1f}m",
                "resulting_free_transfers": roll_eval["resulting_free_transfers"],
                "captain": roll_eval.get("captain", {}).get("web_name"),
                "formation": roll_eval.get("formation")
            },
            "recommendation": {
                "recommended_action": rec_action,
                "details": rec_detail,
                "explanation": explanation
            },
            "ranked_transfers": evaluated_transfers[:10],
            "performance_metrics": {
                "total_candidates_generated": len(candidate_actions),
                "total_candidates_evaluated": len(evaluated_transfers),
                "computation_time_seconds": round(elapsed_time, 3)
            }
        }
