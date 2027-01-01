"""
Product Development P4 — Mini-League Strategy & Rival Intelligence Engine.

Separate strategic decision perspective from the neutral General Optimizer:
  - General Optimizer (P1 Multi-Transfer Planner + P2 Playing XI & Captaincy) remains
    100% neutral and untouched — maximizing projected FPL points.
  - Mini-League Strategy evaluates standings, points gaps, closest rivals' confirmed squads,
    ownership overlap, captaincy exposure, chip exposure, and transfer activity to surface
    Defensive, Balanced, and Aggressive recommendations alongside the General Optimizer.

Pure read-only analysis: NEVER modifies DB, Actual Squad, General Optimizer objective,
or any FPL account.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ortools.linear_solver import pywraplp
from sqlalchemy.orm import Session

from backend.config import settings
from backend.decision.decision_engine import DecisionState, DecisionStateEngine
from backend.decision.lineup_intelligence import LineupIntelligenceEngine
from backend.decision.multi_transfer_planner import (
    HORIZON_CONFIG,
    POS_QUOTAS,
    MultiTransferPlanner,
    _fmt_price,
    _normalize_mode,
    _strategy_label,
)
from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
from backend.ingestion.season_state import SeasonStateManager
from backend.models import Player, PlayerProjection, Team, UserSquad
from backend.services.mini_league_client import MiniLeagueAPIClient

logger = logging.getLogger("mini_league_strategy")

VALID_STRATEGIES = ("AUTO", "DEFENSIVE", "BALANCED", "AGGRESSIVE")
ALL_CHIPS_CANONICAL = ("wildcard", "freehit", "bboost", "3xc")
CHIP_LABELS = {
    "wildcard": "Wildcard",
    "freehit": "Free Hit",
    "bboost": "Bench Boost",
    "3xc": "Triple Captain",
}


def _normalize_strategy(strategy: Optional[str]) -> str:
    raw = (strategy or "AUTO").strip().upper()
    return raw if raw in VALID_STRATEGIES else "AUTO"


def _fmt_chip_name(raw: Optional[str]) -> str:
    if not raw:
        return "None"
    norm = str(raw).strip().lower()
    return CHIP_LABELS.get(norm, norm.title())


def _valid_event_gw(raw: Any) -> Optional[int]:
    """Validate an FPL gameweek / current_event integer in [1, 38], rejecting booleans."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if 1 <= val <= 38 else None


class MiniLeagueStrategyEngine:
    """
    Mini-League Strategy & Rival Intelligence Engine (P4).
    Reuses P1 MultiTransferPlanner and P2 LineupIntelligenceEngine without altering them.
    """

    def __init__(
        self,
        db: Session,
        api_client: Optional[MiniLeagueAPIClient] = None,
        allow_external_fetch: bool = True,
    ):
        self.db = db
        self.api_client = api_client or MiniLeagueAPIClient(allow_external_fetch=allow_external_fetch)
        self.state_engine = DecisionStateEngine(db, read_only=True, allow_external_fetch=False)

    def _resolve_entry_id(self, fpl_entry_id: Optional[int] = None) -> Optional[int]:
        if fpl_entry_id is not None:
            return int(fpl_entry_id)
        sq = self.db.query(UserSquad).first()
        if sq and sq.fpl_entry_id:
            return int(sq.fpl_entry_id)
        return None

    # ------------------------------------------------------------------
    # 1. List user's classic mini-leagues
    # ------------------------------------------------------------------

    def list_classic_leagues(
        self,
        fpl_entry_id: Optional[int] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        entry_id = self._resolve_entry_id(fpl_entry_id)
        if entry_id is None:
            return {
                "status": "UNAVAILABLE",
                "message": "No FPL entry ID is linked to your squad.",
                "fpl_entry_id": None,
                "source_status": "UNAVAILABLE",
                "fetched_at_utc": None,
                "leagues": [],
                "warnings": ["Link your FPL Entry ID in My Team to inspect classic mini-leagues."],
            }

        profile, status, fetched_at, err = self.api_client.get_entry_profile(
            entry_id=entry_id,
            force_refresh=force_refresh,
        )
        if not profile:
            return {
                "status": "UNAVAILABLE",
                "message": err or "Unable to fetch classic mini-leagues from official FPL API.",
                "fpl_entry_id": entry_id,
                "source_status": status,
                "fetched_at_utc": fetched_at,
                "leagues": [],
                "warnings": [err] if err else [],
            }

        raw_classic = (profile.get("leagues") or {}).get("classic") or []
        leagues: List[Dict[str, Any]] = []
        for lg in raw_classic:
            lid = lg.get("id")
            if lid is None:
                continue
            rank = lg.get("entry_rank")
            last_rank = lg.get("entry_last_rank")
            movement = (int(last_rank) - int(rank)) if (rank and last_rank) else 0
            ltype = str(lg.get("league_type") or "s").lower()
            leagues.append(
                {
                    "id": int(lid),
                    "name": str(lg.get("name") or f"League {lid}"),
                    "league_type": ltype,
                    "is_private": ltype == "x",
                    "entry_rank": int(rank) if rank is not None else None,
                    "entry_last_rank": int(last_rank) if last_rank is not None else None,
                    "rank_movement": movement,
                    "rank_count": int(lg["rank_count"]) if lg.get("rank_count") is not None else None,
                    "start_event": int(lg.get("start_event") or 1),
                }
            )

        # Prioritize private invitational mini-leagues ('x') first, then smaller/higher-ranked leagues
        leagues.sort(
            key=lambda l: (
                0 if l["is_private"] else 1,
                l["entry_rank"] if l["entry_rank"] is not None else 999_999_999,
                l["name"].lower(),
            )
        )

        warnings: List[str] = []
        if status == "STALE_FALLBACK" and err:
            warnings.append(err)

        return {
            "status": "OK",
            "fpl_entry_id": entry_id,
            "manager_name": f"{profile.get('player_first_name', '')} {profile.get('player_last_name', '')}".strip() or None,
            "team_name": profile.get("name"),
            "current_event": _valid_event_gw(profile.get("current_event")),
            "overall_points": profile.get("summary_overall_points"),
            "overall_rank": profile.get("summary_overall_rank"),
            "source_status": status,
            "fetched_at_utc": fetched_at,
            "default_league_id": leagues[0]["id"] if leagues else None,
            "leagues": leagues,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # 2. Fetch standings & select closest relevant rivals
    # ------------------------------------------------------------------

    def _fetch_standings_neighborhood(
        self,
        league_id: int,
        entry_id: int,
        known_rank: Optional[int],
        max_rivals: int,
        force_refresh: bool,
    ) -> Dict[str, Any]:
        warnings: List[str] = []
        p1, st1, fetched1, err1 = self.api_client.get_classic_standings(
            league_id=league_id, page=1, force_refresh=force_refresh
        )
        if not p1:
            return {
                "ok": False,
                "error": err1 or f"Unable to load standings for league {league_id}.",
                "source_status": st1,
                "fetched_at_utc": fetched1,
                "warnings": [err1] if err1 else [],
            }

        if st1 == "STALE_FALLBACK" and err1:
            warnings.append(err1)

        league_meta = p1.get("league") or {}
        p1_results = list((p1.get("standings") or {}).get("results") or [])
        has_next_p1 = bool((p1.get("standings") or {}).get("has_next"))

        all_rows_by_entry: Dict[int, Dict[str, Any]] = {}
        for row in p1_results:
            if row.get("entry") is not None:
                all_rows_by_entry[int(row["entry"])] = row

        # If user is not on page 1, fetch the page matching their rank (plus adjacent page if on boundary)
        if entry_id not in all_rows_by_entry and known_rank and known_rank > 50:
            target_page = max(2, (int(known_rank) - 1) // 50 + 1)
            pages_to_fetch = [target_page]
            pos_in_page = (int(known_rank) - 1) % 50
            if pos_in_page < 4 and target_page > 2:
                pages_to_fetch.append(target_page - 1)
            if pos_in_page >= 46:
                pages_to_fetch.append(target_page + 1)
            for pg in pages_to_fetch:
                pg_data, pg_st, _, pg_err = self.api_client.get_classic_standings(
                    league_id=league_id, page=pg, force_refresh=force_refresh
                )
                if pg_data:
                    for row in (pg_data.get("standings") or {}).get("results") or []:
                        if row.get("entry") is not None:
                            all_rows_by_entry[int(row["entry"])] = row
                elif pg_err:
                    warnings.append(pg_err)

        ordered_rows = sorted(
            all_rows_by_entry.values(),
            key=lambda r: (int(r.get("rank_sort") or r.get("rank") or 999_999), -int(r.get("total") or 0)),
        )

        leader_row = ordered_rows[0] if ordered_rows else None
        user_idx = next((i for i, r in enumerate(ordered_rows) if int(r["entry"]) == entry_id), None)
        user_row = ordered_rows[user_idx] if user_idx is not None else None

        if user_row is None:
            warnings.append("Your exact standing row was outside the fetched standings page; rival gaps may be partial.")

        # Select closest relevant rivals (up to max_rivals):
        # Priority: 1) Leader (if not user), 2) up to 3 directly above, 3) up to 3 directly below
        selected_rivals: List[Dict[str, Any]] = []
        seen_ids = {entry_id}

        def _add_rival(row: Optional[Dict[str, Any]], rel: str) -> None:
            if row is None:
                return
            eid = int(row["entry"])
            if eid in seen_ids or len(selected_rivals) >= max_rivals:
                return
            seen_ids.add(eid)
            selected_rivals.append({**row, "_relation": rel})

        if user_idx is not None:
            # Immediate above (closest first: user_idx-1, user_idx-2, user_idx-3)
            above_indices = [i for i in range(user_idx - 1, max(-1, user_idx - 4), -1)]
            below_indices = [i for i in range(user_idx + 1, min(len(ordered_rows), user_idx + 4))]
            # Interleave closest above & below so both threats & targets are represented
            if above_indices:
                _add_rival(ordered_rows[above_indices[0]], "TARGET_ABOVE")
            if below_indices:
                _add_rival(ordered_rows[below_indices[0]], "CHASER_BELOW")
            if leader_row and int(leader_row["entry"]) != entry_id:
                _add_rival(leader_row, "LEADER")
            for idx in above_indices[1:]:
                _add_rival(ordered_rows[idx], "TARGET_ABOVE")
            for idx in below_indices[1:]:
                _add_rival(ordered_rows[idx], "CHASER_BELOW")
        else:
            for i, r in enumerate(ordered_rows[:max_rivals]):
                _add_rival(r, "LEADER" if i == 0 else "RIVAL")

        # Keep selected rivals cleanly sorted by league rank ascending
        selected_rivals.sort(key=lambda r: int(r.get("rank") or 999_999))

        next_above = ordered_rows[user_idx - 1] if (user_idx is not None and user_idx > 0) else None
        next_below = ordered_rows[user_idx + 1] if (user_idx is not None and user_idx + 1 < len(ordered_rows)) else None

        user_total = int(user_row.get("total") or 0) if user_row else 0
        user_rank = int(user_row.get("rank") or 0) if user_row else (int(known_rank) if known_rank else None)
        user_last_rank = int(user_row.get("last_rank") or 0) if (user_row and user_row.get("last_rank")) else None
        rank_movement = (user_last_rank - user_rank) if (user_rank and user_last_rank) else 0

        leader_total = int(leader_row.get("total") or 0) if leader_row else user_total
        gap_to_leader = max(0, leader_total - user_total) if (leader_row and user_row) else None
        gap_to_next_above = max(0, int(next_above.get("total") or 0) - user_total) if (next_above and user_row) else None
        lead_over_next_below = max(0, user_total - int(next_below.get("total") or 0)) if (next_below and user_row) else None

        return {
            "ok": True,
            "source_status": st1,
            "fetched_at_utc": fetched1,
            "league_meta": league_meta,
            "standings_sample_count": len(ordered_rows),
            "has_more_standings": has_next_p1,
            "user_row": user_row,
            "user_rank": user_rank,
            "user_last_rank": user_last_rank,
            "rank_movement": rank_movement,
            "user_total": user_total,
            "leader_row": leader_row,
            "next_above": next_above,
            "next_below": next_below,
            "gap_to_leader": gap_to_leader,
            "gap_to_next_above": gap_to_next_above,
            "lead_over_next_below": lead_over_next_below,
            "selected_rivals": selected_rivals,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # 3. Auto-detect strategic posture (Defensive / Balanced / Aggressive)
    # ------------------------------------------------------------------

    @staticmethod
    def _recommend_posture(
        user_rank: Optional[int],
        gap_to_leader: Optional[int],
        gap_to_next_above: Optional[int],
        lead_over_next_below: Optional[int],
        remaining_gws: int,
    ) -> Tuple[str, str]:
        if user_rank == 1:
            lead = lead_over_next_below or 0
            if lead >= 15 or (remaining_gws <= 6 and lead >= 8):
                return (
                    "DEFENSIVE",
                    f"You lead #1 by +{lead} pts with {remaining_gws} GWs left — protecting against rival captaincy and high-ownership threats takes priority.",
                )
            return (
                "BALANCED",
                f"You hold #1 by a narrow +{lead} pts — stay anchored to expected points while covering your closest chaser's key threats.",
            )

        gap_above = gap_to_next_above if gap_to_next_above is not None else 0
        gap_lead = gap_to_leader if gap_to_leader is not None else gap_above

        # Late-season urgency scales the chase threshold
        urgency = 1.0 if remaining_gws > 12 else (1.35 if remaining_gws > 6 else 1.75)
        effective_chase_gap = max(gap_above, int(gap_lead * 0.55)) * urgency

        if effective_chase_gap >= 28 or (gap_above >= 22):
            return (
                "AGGRESSIVE",
                f"Trailing next rival by {gap_above} pts (leader by {gap_lead} pts) — calculated low-rival-ownership differentials give you a realistic path to make up ground.",
            )
        return (
            "BALANCED",
            f"Within striking distance ({gap_above} pts behind next rival, {gap_lead} pts off #1) — maximize expected points while picking smart spots to diverge.",
        )

    # ------------------------------------------------------------------
    # 4. Rival squad, ownership, captaincy, chip & transfer intelligence
    # ------------------------------------------------------------------

    def _analyze_rivals(
        self,
        selected_rivals: Sequence[Dict[str, Any]],
        user_squad_ids: Sequence[int],
        confirmed_gw: int,
        target_gw: int,
        is_live_gw: bool,
        players_by_id: Dict[int, Player],
        teams_by_id: Dict[int, Team],
        gw_xp_map: Dict[int, float],
        horizon_xp_map: Dict[int, float],
        user_total: int,
        force_refresh: bool,
        local_confirmed_gw: Optional[int] = None,
        official_profile_gw: Optional[int] = None,
    ) -> Dict[str, Any]:
        warnings: List[str] = []
        user_set = set(int(pid) for pid in user_squad_ids)
        local_gw = int(local_confirmed_gw if local_confirmed_gw is not None else confirmed_gw)
        fallback_gw = int(official_profile_gw) if official_profile_gw is not None else local_gw

        def _fetch_one(rival_row: Dict[str, Any]) -> Dict[str, Any]:
            rid = int(rival_row["entry"])
            r_prof, r_prof_st, r_prof_ts, r_prof_err = self.api_client.get_entry_profile(
                entry_id=rid, force_refresh=force_refresh
            )
            rival_profile_gw = (
                _valid_event_gw(r_prof.get("current_event"))
                if isinstance(r_prof, dict)
                else None
            )
            rival_picks_gw = rival_profile_gw if rival_profile_gw is not None else fallback_gw
            rival_is_live = bool(is_live_gw or (rival_picks_gw > local_gw))

            picks_data, picks_st, picks_ts, picks_err = self.api_client.get_entry_gw_picks(
                entry_id=rid, gw=rival_picks_gw, is_live_gw=rival_is_live, force_refresh=force_refresh
            )
            hist_data, hist_st, hist_ts, hist_err = self.api_client.get_entry_history(
                entry_id=rid, force_refresh=force_refresh
            )
            return {
                "row": rival_row,
                "rival_profile_gw": rival_profile_gw,
                "rival_profile_status": r_prof_st,
                "rival_profile_err": r_prof_err,
                "picks_gw": rival_picks_gw,
                "picks_data": picks_data,
                "picks_status": picks_st,
                "picks_ts": picks_ts,
                "picks_err": picks_err,
                "hist_data": hist_data,
                "hist_status": hist_st,
                "hist_ts": hist_ts,
                "hist_err": hist_err,
            }

        fetched: List[Dict[str, Any]] = []
        if selected_rivals:
            with ThreadPoolExecutor(max_workers=min(4, len(selected_rivals))) as pool:
                futs = [pool.submit(_fetch_one, r) for r in selected_rivals]
                for f in as_completed(futs):
                    try:
                        fetched.append(f.result())
                    except Exception as exc:
                        warnings.append(f"Rival fetch error: {exc}")

        # Preserve league rank order
        fetched.sort(key=lambda item: int(item["row"].get("rank") or 999_999))

        rival_profiles: List[Dict[str, Any]] = []
        picks_avail_count = 0
        hist_avail_count = 0

        # Weighted rival ownership & captaincy exposure (closer rivals carry slightly higher weight)
        own_counts: Dict[int, int] = {}
        cap_counts: Dict[int, int] = {}
        own_weight_sum: Dict[int, float] = {}
        cap_weight_sum: Dict[int, float] = {}
        total_rival_weight = 0.0

        def _player_ref(pid: int) -> Dict[str, Any]:
            p = players_by_id.get(pid)
            t = teams_by_id.get(int(p.team_id)) if p else None
            return {
                "id": pid,
                "web_name": p.web_name if p else f"Player {pid}",
                "position": str(p.element_type) if p else "MID",
                "team_short": t.short_name if t else "",
                "price_str": _fmt_price(p.now_cost) if p else "£0.0m",
                "gw_xp": round(gw_xp_map.get(pid, 0.0), 2),
                "horizon_xp": round(horizon_xp_map.get(pid, 0.0), 2),
            }

        for item in fetched:
            row = item["row"]
            rid = int(row["entry"])
            r_total = int(row.get("total") or 0)
            r_rank = int(row.get("rank") or 0)
            r_last = int(row.get("last_rank") or 0) if row.get("last_rank") else None
            points_gap_vs_user = r_total - user_total  # positive = rival is ahead; negative = user is ahead
            rel = row.get("_relation", "RIVAL")

            # Proximity weight for strategic scoring: immediate target/chaser gets highest weight
            proximity_w = 1.5 if rel in ("TARGET_ABOVE", "CHASER_BELOW") and abs(points_gap_vs_user) <= 35 else (1.2 if rel == "LEADER" else 0.85)

            picks_data = item["picks_data"]
            picks_avail = bool(picks_data and isinstance(picks_data.get("picks"), list) and len(picks_data["picks"]) > 0)
            hist_data = item["hist_data"]
            hist_avail = bool(hist_data and isinstance(hist_data.get("current"), list))

            if picks_avail:
                picks_avail_count += 1
                total_rival_weight += proximity_w
            if hist_avail:
                hist_avail_count += 1

            shared_ids: List[int] = []
            rival_only_ids: List[int] = []
            user_only_ids: List[int] = []
            cap_ref: Optional[Dict[str, Any]] = None
            vc_ref: Optional[Dict[str, Any]] = None
            active_chip_gw: Optional[str] = None
            gw_transfers_made: Optional[int] = None
            gw_hits_taken: Optional[int] = None
            overlap_pct: Optional[float] = None

            if picks_avail:
                raw_picks = picks_data["picks"]
                rival_pids = [int(pk["element"]) for pk in raw_picks if pk.get("element") is not None]
                rival_set = set(rival_pids)
                shared_ids = sorted(user_set & rival_set, key=lambda pid: -gw_xp_map.get(pid, 0.0))
                rival_only_ids = sorted(rival_set - user_set, key=lambda pid: -gw_xp_map.get(pid, 0.0))
                user_only_ids = sorted(user_set - rival_set, key=lambda pid: -gw_xp_map.get(pid, 0.0))
                overlap_pct = round((len(shared_ids) / max(1, len(user_set))) * 100.0, 1)

                for pid in rival_set:
                    own_counts[pid] = own_counts.get(pid, 0) + 1
                    own_weight_sum[pid] = own_weight_sum.get(pid, 0.0) + proximity_w

                cap_pk = next((pk for pk in raw_picks if pk.get("is_captain")), None)
                vc_pk = next((pk for pk in raw_picks if pk.get("is_vice_captain")), None)
                if cap_pk and cap_pk.get("element") is not None:
                    cid = int(cap_pk["element"])
                    cap_counts[cid] = cap_counts.get(cid, 0) + 1
                    cap_weight_sum[cid] = cap_weight_sum.get(cid, 0.0) + proximity_w
                    cap_ref = {
                        **_player_ref(cid),
                        "multiplier": int(cap_pk.get("multiplier") or 2),
                        "owned_by_user": cid in user_set,
                    }
                if vc_pk and vc_pk.get("element") is not None:
                    vcid = int(vc_pk["element"])
                    vc_ref = {**_player_ref(vcid), "owned_by_user": vcid in user_set}

                active_chip_gw = picks_data.get("active_chip") or None
                eh = picks_data.get("entry_history") or {}
                if eh.get("event_transfers") is not None:
                    gw_transfers_made = int(eh["event_transfers"])
                if eh.get("event_transfers_cost") is not None:
                    gw_hits_taken = int(eh["event_transfers_cost"])

            # Chips & recent 3-GW form from rival history
            used_chips: List[Dict[str, Any]] = []
            remaining_chips: List[str] = []
            recent_gw_points: List[Dict[str, Any]] = []
            recent_transfers_3gw: Optional[int] = None
            if hist_avail:
                raw_chips = hist_data.get("chips") or []
                used_chip_names_half = set()
                # Second half starts at GW20 (2025/26+ FPL chip reset rules)
                in_second_half = target_gw >= 20
                for ch in raw_chips:
                    cname = str(ch.get("name") or "").lower()
                    cev = int(ch.get("event") or 0)
                    used_chips.append({"chip": cname, "label": _fmt_chip_name(cname), "event": cev})
                    if (in_second_half and cev >= 20) or (not in_second_half and cev < 20):
                        used_chip_names_half.add(cname)
                remaining_chips = [_fmt_chip_name(c) for c in ALL_CHIPS_CANONICAL if c not in used_chip_names_half]

                cur_hist = hist_data.get("current") or []
                last3 = cur_hist[-3:]
                recent_gw_points = [
                    {
                        "gw": int(h.get("event") or 0),
                        "points": int(h.get("points") or 0),
                        "transfers": int(h.get("event_transfers") or 0),
                        "hit": int(h.get("event_transfers_cost") or 0),
                    }
                    for h in last3
                ]
                recent_transfers_3gw = sum(x["transfers"] for x in recent_gw_points)

            rival_picks_gw = int(item.get("picks_gw") or fallback_gw)
            status_notes: List[str] = []
            if not picks_avail:
                status_notes.append(item["picks_err"] or f"GW{rival_picks_gw} picks unavailable.")
            if not hist_avail:
                status_notes.append(item["hist_err"] or "Season chip/history unavailable.")

            rival_profiles.append(
                {
                    "entry_id": rid,
                    "entry_name": str(row.get("entry_name") or f"Entry {rid}"),
                    "player_name": str(row.get("player_name") or "Manager"),
                    "rank": r_rank,
                    "last_rank": r_last,
                    "rank_movement": (r_last - r_rank) if r_last else 0,
                    "total_points": r_total,
                    "event_total": int(row.get("event_total") or 0),
                    "points_gap_vs_user": points_gap_vs_user,
                    "relation": rel,
                    "picks_gw": rival_picks_gw,
                    "picks_available": picks_avail,
                    "history_available": hist_avail,
                    "picks_source_status": item["picks_status"],
                    "history_source_status": item["hist_status"],
                    "data_status_note": " ".join(status_notes) if status_notes else None,
                    "overlap_count": len(shared_ids) if picks_avail else None,
                    "overlap_pct": overlap_pct,
                    "shared_players": [_player_ref(pid) for pid in shared_ids[:15]],
                    "rival_threats": [_player_ref(pid) for pid in rival_only_ids[:8]],
                    "user_differentials": [_player_ref(pid) for pid in user_only_ids[:8]],
                    "captain": cap_ref,
                    "vice_captain": vc_ref,
                    "active_chip_confirmed_gw": _fmt_chip_name(active_chip_gw) if active_chip_gw else None,
                    "gw_transfers_made": gw_transfers_made,
                    "gw_hits_taken": gw_hits_taken,
                    "used_chips": used_chips,
                    "remaining_chips": remaining_chips,
                    "recent_gw_points": recent_gw_points,
                    "recent_transfers_3gw": recent_transfers_3gw,
                }
            )

        # Compute cohort ownership & captaincy exposure maps
        denom = max(1, picks_avail_count)
        w_denom = max(1e-6, total_rival_weight)
        rival_own_pct: Dict[int, float] = {pid: round(cnt / denom, 3) for pid, cnt in own_counts.items()}
        rival_cap_pct: Dict[int, float] = {pid: round(cnt / denom, 3) for pid, cnt in cap_counts.items()}
        weighted_own: Dict[int, float] = {pid: round(w / w_denom, 3) for pid, w in own_weight_sum.items()}
        weighted_cap: Dict[int, float] = {pid: round(w / w_denom, 3) for pid, w in cap_weight_sum.items()}

        # Top Rival Threats (not owned by user, high rival ownership + strong xP)
        threat_pids = [pid for pid in own_counts if pid not in user_set]
        threat_pids.sort(key=lambda pid: (own_counts[pid], gw_xp_map.get(pid, 0.0)), reverse=True)
        top_rival_threats = [
            {
                **_player_ref(pid),
                "rival_own_count": own_counts[pid],
                "rival_own_pct": round(rival_own_pct[pid] * 100.0, 1),
                "rival_cap_count": cap_counts.get(pid, 0),
                "rival_cap_pct": round(rival_cap_pct.get(pid, 0.0) * 100.0, 1),
            }
            for pid in threat_pids[:6]
        ]

        # Top User Differentials (owned by user, owned by <= 50% of rivals)
        diff_pids = [pid for pid in user_set if rival_own_pct.get(pid, 0.0) <= 0.5]
        diff_pids.sort(key=lambda pid: (gw_xp_map.get(pid, 0.0), -rival_own_pct.get(pid, 0.0)), reverse=True)
        top_user_differentials = [
            {
                **_player_ref(pid),
                "rival_own_count": own_counts.get(pid, 0),
                "rival_own_pct": round(rival_own_pct.get(pid, 0.0) * 100.0, 1),
            }
            for pid in diff_pids[:6]
        ]

        # Captaincy exposure summary across rivals
        cap_exposure_rows = [
            {
                **_player_ref(pid),
                "rival_cap_count": cnt,
                "rival_cap_pct": round((cnt / denom) * 100.0, 1),
                "owned_by_user": pid in user_set,
            }
            for pid, cnt in sorted(cap_counts.items(), key=lambda kv: (-kv[1], -gw_xp_map.get(kv[0], 0.0)))
        ]

        valid_overlaps = [r["overlap_pct"] for r in rival_profiles if r["overlap_pct"] is not None]
        avg_overlap_pct = round(sum(valid_overlaps) / len(valid_overlaps), 1) if valid_overlaps else None

        observed_official_gws = [
            int(item["rival_profile_gw"])
            for item in fetched
            if item.get("rival_profile_gw") is not None
        ]
        if official_profile_gw is not None:
            observed_official_gws.append(int(official_profile_gw))
        effective_picks_gw = max(observed_official_gws) if observed_official_gws else local_gw

        if observed_official_gws and effective_picks_gw != local_gw:
            warnings.append(
                f"Official FPL live standings/profiles are on GW{effective_picks_gw} while local season state is on GW{local_gw}; "
                f"rival picks were aligned to GW{effective_picks_gw} to match live standings. Run Sync FPL to update local metadata."
            )

        distinct_rival_gws = sorted({int(r["picks_gw"]) for r in rival_profiles})
        if len(distinct_rival_gws) > 1:
            warnings.append(
                f"Rival profiles reported mixed gameweeks ({', '.join(f'GW{g}' for g in distinct_rival_gws)}); "
                "each rival's picks were fetched for their reported official gameweek."
            )

        if picks_avail_count < len(selected_rivals):
            missing = len(selected_rivals) - picks_avail_count
            warnings.append(
                f"Confirmed GW{effective_picks_gw} picks were unavailable for {missing} of {len(selected_rivals)} selected rivals; ownership metrics reflect the {picks_avail_count} available squads."
            )

        return {
            "effective_picks_gw": effective_picks_gw,
            "rivals": rival_profiles,
            "rivals_selected_count": len(selected_rivals),
            "rivals_picks_available": picks_avail_count,
            "rivals_picks_missing": len(selected_rivals) - picks_avail_count,
            "rivals_history_available": hist_avail_count,
            "avg_overlap_pct": avg_overlap_pct,
            "top_rival_threats": top_rival_threats,
            "top_user_differentials": top_user_differentials,
            "captain_exposure": cap_exposure_rows,
            "rival_own_pct": rival_own_pct,
            "rival_cap_pct": rival_cap_pct,
            "weighted_own": weighted_own,
            "weighted_cap": weighted_cap,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # 5. Strategic Transfer Solver (Reusing P1 MultiTransferPlanner)
    # ------------------------------------------------------------------

    def _solve_strategic_k_transfers(
        self,
        planner: MultiTransferPlanner,
        base_state: DecisionState,
        pool_players: List[Player],
        data: Dict[str, Any],
        horizon_gws: List[int],
        decay_weights: List[float],
        bench_lambda: float,
        exact_transfers: int,
        strategy_mode: str,
        weighted_own: Dict[int, float],
        gap_factor: float,
    ) -> Optional[Dict[str, Any]]:
        """
        Solve the exact same legal FPL MILP structure as P1 MultiTransferPlanner with a bounded
        Mini-League strategic tilt (Defensive shield vs Aggressive differential), NEVER modifying
        the neutral General Optimizer's plan or relaxing any FPL rule.
        """
        solver = pywraplp.Solver.CreateSolver("CBC")
        if solver is None:
            solver = pywraplp.Solver.CreateSolver("SCIP")
        if solver is None:
            return None
        solver.SetTimeLimit(1500)

        owned_set = set(int(pid) for pid in base_state.current_squad_ids)
        selling_prices = base_state.selling_prices or {}
        xp_by_player_gw = data["xp_by_player_gw"]
        xmins_by_player_gw = data["xmins_by_player_gw"]
        play_probs_by_gw = data["play_probs_by_gw"]
        n_gws = len(horizon_gws)

        x = {int(p.id): solver.BoolVar(f"x_{p.id}") for p in pool_players}
        s = {(int(p.id), t): solver.BoolVar(f"s_{p.id}_{t}") for p in pool_players for t in range(n_gws)}
        c = {(int(p.id), t): solver.BoolVar(f"c_{p.id}_{t}") for p in pool_players for t in range(n_gws)}

        # Hard FPL rules (identical to P1)
        solver.Add(solver.Sum(x.values()) == settings.SQUAD_SIZE)
        by_pos: Dict[str, List[int]] = {"GKP": [], "DEF": [], "MID": [], "FWD": []}
        by_team: Dict[int, List[int]] = {}
        for p in pool_players:
            pid = int(p.id)
            by_pos.setdefault(str(p.element_type), []).append(pid)
            by_team.setdefault(int(p.team_id), []).append(pid)
        for pos, quota in POS_QUOTAS.items():
            solver.Add(solver.Sum(x[pid] for pid in by_pos.get(pos, [])) == quota)
        for team_pids in by_team.values():
            solver.Add(solver.Sum(x[pid] for pid in team_pids) <= settings.MAX_PLAYERS_PER_TEAM)

        solver.Add(solver.Sum(1 - x[pid] for pid in owned_set if pid in x) == int(exact_transfers))
        solver.Add(solver.Sum(x[pid] for pid in x if pid not in owned_set) == int(exact_transfers))

        total_sell_pool = sum(
            int(selling_prices.get(pid, data["players_by_id"][pid].now_cost))
            for pid in owned_set
            if pid in data["players_by_id"]
        )
        max_spend = int(base_state.bank) + total_sell_pool
        solver.Add(
            solver.Sum(
                (int(selling_prices.get(int(p.id), p.now_cost)) if int(p.id) in owned_set else int(p.now_cost or 0))
                * x[int(p.id)]
                for p in pool_players
            )
            <= max_spend
        )

        for t in range(n_gws):
            for p in pool_players:
                pid = int(p.id)
                solver.Add(s[(pid, t)] <= x[pid])
                solver.Add(c[(pid, t)] <= s[(pid, t)])
            solver.Add(solver.Sum(s[(int(p.id), t)] for p in pool_players) == 11)
            solver.Add(solver.Sum(c[(int(p.id), t)] for p in pool_players) == 1)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["GKP"]) == 1)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["DEF"]) >= 3)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["DEF"]) <= 5)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["MID"]) >= 2)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["MID"]) <= 5)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["FWD"]) >= 1)
            solver.Add(solver.Sum(s[(pid, t)] for pid in by_pos["FWD"]) <= 3)

        # Bounded Mini-League relative utility multiplier on player xP:
        #   - DEFENSIVE: modestly boosts high-rival-ownership players to neutralize rival swings.
        #   - BALANCED: subtle tilt towards value + threat blocking.
        #   - AGGRESSIVE: modestly boosts low-rival-ownership, high-xP differentials (scaled by gap_factor).
        obj_terms = []
        for t, (gw, w) in enumerate(zip(horizon_gws, decay_weights)):
            for p in pool_players:
                pid = int(p.id)
                raw_xp = float(xp_by_player_gw[pid].get(gw, 0.0))
                p_play = float(play_probs_by_gw.get((pid, gw), 0.0))
                r_own = float(weighted_own.get(pid, 0.0))
                if strategy_mode == "DEFENSIVE":
                    # Reward covering high-rival-ownership assets (shielding lead)
                    strat_mult = 1.0 + (0.20 * r_own)
                elif strategy_mode == "AGGRESSIVE":
                    # Reward genuine low-rival-ownership differentials (chasing ground)
                    strat_mult = 1.0 + (0.24 * gap_factor * (1.0 - r_own))
                else:
                    # BALANCED: light awareness of rival coverage without sacrificing xP
                    strat_mult = 1.0 + (0.05 * r_own)

                eff_xp = raw_xp * strat_mult
                b_coeff = bench_lambda * p_play * eff_xp
                obj_terms.append(w * b_coeff * x[pid])
                obj_terms.append(w * (eff_xp - b_coeff) * s[(pid, t)])
                obj_terms.append(w * eff_xp * c[(pid, t)])

        solver.Maximize(solver.Sum(obj_terms))
        if solver.Solve() not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            return None

        selected_ids = [int(p.id) for p in pool_players if x[int(p.id)].solution_value() > 0.5]
        if len(selected_ids) != settings.SQUAD_SIZE:
            return None

        selected_set = set(selected_ids)
        out_ids = sorted(owned_set - selected_set)
        in_ids = sorted(selected_set - owned_set)

        # Compute EXACT neutral gross horizon xP (apples-to-apples against General Optimizer!)
        gross_horizon_xp = 0.0
        immediate_gw_xp = 0.0
        for t, (gw, w) in enumerate(zip(horizon_gws, decay_weights)):
            gw_xi_xp = sum(
                float(xp_by_player_gw[pid].get(gw, 0.0))
                for pid in selected_ids
                if s[(pid, t)].solution_value() > 0.5
            )
            gw_cap_xp = sum(
                float(xp_by_player_gw[pid].get(gw, 0.0))
                for pid in selected_ids
                if c[(pid, t)].solution_value() > 0.5
            )
            gross_horizon_xp += w * (gw_xi_xp + gw_cap_xp)
            if t == 0:
                immediate_gw_xp = gw_xi_xp + gw_cap_xp

        freed_sell = sum(int(selling_prices.get(oid, data["players_by_id"][oid].now_cost)) for oid in out_ids)
        spent_buy = sum(int(data["players_by_id"][iid].now_cost or 0) for iid in in_ids)
        resulting_bank = int(base_state.bank) + freed_sell - spent_buy
        if resulting_bank < 0:
            return None

        starter_ids_gw0 = [pid for pid in selected_ids if s[(pid, 0)].solution_value() > 0.5]
        cap_id_gw0 = next((pid for pid in selected_ids if c[(pid, 0)].solution_value() > 0.5), starter_ids_gw0[0])
        vc_id_gw0 = max(
            (pid for pid in starter_ids_gw0 if pid != cap_id_gw0),
            key=lambda pid: float(xp_by_player_gw[pid].get(horizon_gws[0], 0.0)),
            default=starter_ids_gw0[0],
        )

        return {
            "num_transfers": len(in_ids),
            "out_ids": out_ids,
            "in_ids": in_ids,
            "gross_horizon_xp": round(gross_horizon_xp, 2),
            "immediate_gw_xp": round(immediate_gw_xp, 2),
            "resulting_bank": resulting_bank,
            "resulting_bank_str": _fmt_price(resulting_bank),
            "starter_ids": starter_ids_gw0,
            "captain_id": cap_id_gw0,
            "vice_captain_id": vc_id_gw0,
            "transfers": planner._pair_transfers(
                out_ids=out_ids,
                in_ids=in_ids,
                base_state=base_state,
                data=data,
                horizon_gws=horizon_gws,
            ),
        }

    def _build_transfer_comparison(
        self,
        fpl_entry_id: int,
        target_gw: int,
        horizon_mode: str,
        use_draft: bool,
        include_hits: bool,
        active_strategy: str,
        rival_intel: Dict[str, Any],
        gap_to_target: int,
    ) -> Dict[str, Any]:
        """
        Compare neutral General Optimizer transfer plan (P1) against the Mini-League
        strategic recommendation (Defensive / Balanced / Aggressive).
        """
        norm_horizon = _normalize_mode(horizon_mode)
        h_cfg = HORIZON_CONFIG[norm_horizon]

        planner = MultiTransferPlanner(self.db, read_only=True, allow_external_fetch=False)
        general_res = planner.generate_transfer_plan(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            mode=norm_horizon,
            use_draft=use_draft,
            include_hits=include_hits,
            max_extra_hits=1,
        )

        if general_res.get("status") != "OK" or not general_res.get("recommended_plan"):
            return {
                "available": False,
                "reason": general_res.get("message") or "Transfer planner unavailable.",
                "general_recommendation": None,
                "mini_league_recommendation": None,
                "differs_from_general": False,
                "why_they_differ": None,
                "strategic_options": [],
            }

        gen_best = general_res["recommended_plan"]
        allowance = general_res["transfer_allowance"]
        cur_ft = int(allowance["free_transfers"])
        active_chip = allowance.get("active_chip")
        roll_plan = next((p for p in general_res["alternative_plans"] if p["num_transfers"] == 0), gen_best)
        base_gross_xp = float(roll_plan["projected_horizon_xp"])

        weighted_own = rival_intel["weighted_own"]
        rival_own_pct = rival_intel["rival_own_pct"]
        has_rival_data = rival_intel["rivals_picks_available"] > 0

        def _annotate_plan(plan: Dict[str, Any], tag: str) -> Dict[str, Any]:
            legs = plan.get("transfers") or []
            in_own_vals = [round(rival_own_pct.get(int(t["player_in"]["id"]), 0.0) * 100.0, 1) for t in legs]
            out_own_vals = [round(rival_own_pct.get(int(t["player_out"]["id"]), 0.0) * 100.0, 1) for t in legs]
            avg_in_own = round(sum(in_own_vals) / len(in_own_vals), 1) if in_own_vals else 0.0
            diff_moves = sum(1 for v in in_own_vals if v <= 35.0)
            shield_moves = sum(1 for v in in_own_vals if v >= 50.0)
            return {
                "tag": tag,
                "strategy_label": plan["strategy_label"],
                "num_transfers": int(plan["num_transfers"]),
                "transfer_hit_cost_pts": int(plan.get("transfer_hit_cost_pts", 0)),
                "gross_xp_gain": float(plan.get("gross_xp_gain", 0.0)),
                "net_xp_gain": float(plan.get("net_xp_gain", 0.0)),
                "resulting_bank_str": plan.get("resulting_bank_str", "£0.0m"),
                "free_transfers_next_gw": int(plan.get("free_transfers_next_gw", 1)),
                "avg_incoming_rival_own_pct": avg_in_own,
                "differential_legs_count": diff_moves,
                "shield_legs_count": shield_moves,
                "starter_ids": plan.get("resulting_starter_ids") or plan.get("starter_ids") or [],
                "captain_id": (plan.get("captain") or {}).get("id") if isinstance(plan.get("captain"), dict) else plan.get("captain_id"),
                "vice_captain_id": (plan.get("vice_captain") or {}).get("id") if isinstance(plan.get("vice_captain"), dict) else plan.get("vice_captain_id"),
                "transfers": [
                    {
                        "position": t["position"],
                        "player_out_id": int(t["player_out"]["id"]),
                        "player_out_name": t["player_out"]["web_name"],
                        "player_out_price": t["player_out"]["selling_price_str"],
                        "player_out_rival_own_pct": out_own_vals[i],
                        "player_in_id": int(t["player_in"]["id"]),
                        "player_in_name": t["player_in"]["web_name"],
                        "player_in_price": t["player_in"]["buying_price_str"],
                        "player_in_rival_own_pct": in_own_vals[i],
                        "horizon_xp_delta": float(t["horizon_xp_delta"]),
                    }
                    for i, t in enumerate(legs)
                ],
            }

        gen_annotated = _annotate_plan(gen_best, "General Optimizer")

        # If no rival picks are available, honestly keep Mini-League recommendation aligned with General Optimizer
        if not has_rival_data:
            return {
                "available": True,
                "horizon_mode": norm_horizon,
                "horizon_label": h_cfg["label"],
                "transfer_allowance": allowance,
                "general_recommendation": gen_annotated,
                "mini_league_recommendation": {**gen_annotated, "tag": f"{active_strategy.title()} Strategy"},
                "differs_from_general": False,
                "why_they_differ": "Rival squad picks are unavailable right now, so Mini-League Strategy stays aligned with the neutral General Optimizer rather than guessing rival ownership.",
                "risk_note": "No rival ownership tilt applied without verified rival picks.",
                "strategic_options": [gen_annotated],
            }

        # Solve strategic candidate plans for k = 1 .. min(cur_ft + (1 if include_hits and aggressive), 3)
        base_state = planner.state_engine.build_decision_state(
            fpl_entry_id=fpl_entry_id, target_gw=target_gw, use_draft=use_draft
        )
        horizon_gws = list(general_res["horizon_gameweeks"])
        decay_weights = list(general_res["horizon_decay_weights"])
        data = planner._load_horizon_data(horizon_gws=horizon_gws, decay_weights=decay_weights)
        pool_players, _ = planner._select_candidate_pool(base_state=base_state, data=data, horizon_gws=horizon_gws)

        gap_factor = min(1.35, max(0.75, 0.75 + (gap_to_target / 60.0)))
        max_k = min(3, cur_ft + (1 if (include_hits and active_strategy == "AGGRESSIVE") else 0))
        if max_k == 0 and include_hits and active_strategy == "AGGRESSIVE":
            max_k = 1

        # Gather unique candidate plans: Roll + General P1 plans + Strategic MILP solutions for active_strategy
        candidates: List[Dict[str, Any]] = []
        seen_sigs = set()

        def _plan_sig(legs: List[Dict[str, Any]]) -> Tuple[Tuple[int, int], ...]:
            return tuple(sorted((int(t["player_out_id"]), int(t["player_in_id"])) for t in legs))

        for alt in general_res["alternative_plans"]:
            ann = _annotate_plan(alt, "General Optimizer" if alt.get("is_recommended") else "P1 Option")
            sig = _plan_sig(ann["transfers"])
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                candidates.append(ann)

        if active_strategy in ("DEFENSIVE", "AGGRESSIVE") and max_k >= 1:
            for k in range(1, max_k + 1):
                sol = self._solve_strategic_k_transfers(
                    planner=planner,
                    base_state=base_state,
                    pool_players=pool_players,
                    data=data,
                    horizon_gws=horizon_gws,
                    decay_weights=decay_weights,
                    bench_lambda=float(h_cfg["bench_lambda"]),
                    exact_transfers=k,
                    strategy_mode=active_strategy,
                    weighted_own=weighted_own,
                    gap_factor=gap_factor,
                )
                if sol is None:
                    continue
                hit_pts = RollVsTransferEvaluator.compute_transfer_hit_cost(k, cur_ft, active_chip)
                gross_gain = round(sol["gross_horizon_xp"] - base_gross_xp, 2)
                net_gain = round(gross_gain - hit_pts, 2)
                fts_next = RollVsTransferEvaluator.compute_resulting_free_transfers(k, cur_ft, active_chip, roll_next_gw=True)
                wrapped = {
                    "strategy_label": _strategy_label(k, cur_ft, active_chip),
                    "num_transfers": k,
                    "transfer_hit_cost_pts": hit_pts,
                    "gross_xp_gain": gross_gain,
                    "net_xp_gain": net_gain,
                    "resulting_bank_str": sol["resulting_bank_str"],
                    "free_transfers_next_gw": fts_next,
                    "starter_ids": sol["starter_ids"],
                    "captain_id": sol["captain_id"],
                    "vice_captain_id": sol["vice_captain_id"],
                    "transfers": sol["transfers"],
                }
                ann = _annotate_plan(wrapped, f"{active_strategy.title()} Option")
                sig = _plan_sig(ann["transfers"])
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    candidates.append(ann)

        # Score all candidate plans cleanly under the active strategy (transparent & bounded!)
        flex_base = float((general_res.get("flexibility_valuation") or {}).get("per_ft_base_value_xp", 0.0))
        roll_fts_next = int(roll_plan.get("free_transfers_next_gw", min(5, cur_ft + 1)))

        def _strategic_score(cand: Dict[str, Any]) -> Tuple[float, float, float]:
            net_xp = float(cand["net_xp_gain"])
            hit_pts = int(cand["transfer_hit_cost_pts"])
            ft_lost = max(0, roll_fts_next - int(cand["free_transfers_next_gw"]))
            flex_pen = ft_lost * flex_base * 0.75

            legs = cand["transfers"]
            # Shield bonus: buying high-rival-ownership players that rival cohorts rely on
            shield_bonus = sum(
                (t["player_in_rival_own_pct"] / 100.0) * max(0.0, t["horizon_xp_delta"] + 1.5)
                for t in legs
            )
            # Differential bonus: buying low-rival-ownership players with positive horizon value
            diff_bonus = sum(
                (1.0 - (t["player_in_rival_own_pct"] / 100.0)) * max(0.0, t["horizon_xp_delta"] + 1.2)
                for t in legs
            )

            if active_strategy == "DEFENSIVE":
                # Guard lead: heavily penalize unnecessary hits, reward blocking rival threats & banking FTs
                hit_extra_pen = 1.5 if hit_pts > 0 else 0.0
                score = net_xp - (flex_pen * 1.15) - hit_extra_pen + (0.45 * shield_bonus)
            elif active_strategy == "AGGRESSIVE":
                # Chase ground: reward high-xP differentials scaled by gap, while never chasing negative-value punts
                if legs and net_xp < (gen_annotated["net_xp_gain"] - 2.2):
                    # Guardrail: never sacrifice > 2.2 net xP solely for low ownership!
                    score = net_xp - flex_pen - 2.0
                else:
                    score = net_xp - (flex_pen * 0.75) + (0.52 * gap_factor * diff_bonus)
            else:
                # BALANCED: tightly anchored to neutral xP + light exposure awareness
                score = net_xp - flex_pen + (0.12 * shield_bonus) + (0.08 * diff_bonus)

            return round(score, 2), round(shield_bonus, 2), round(diff_bonus, 2)

        for c in candidates:
            sc, sh, df = _strategic_score(c)
            c["strategic_score"] = sc
            c["shield_score"] = sh
            c["differential_score"] = df
            c["xp_tradeoff_vs_general"] = round(c["net_xp_gain"] - gen_annotated["net_xp_gain"], 2)

        candidates.sort(key=lambda c: (c["strategic_score"], c["net_xp_gain"], -c["num_transfers"]), reverse=True)
        ml_best = {**candidates[0], "tag": f"{active_strategy.title()} Strategy"}

        gen_sig = _plan_sig(gen_annotated["transfers"])
        ml_sig = _plan_sig(ml_best["transfers"])
        differs = (gen_sig != ml_sig)

        if not differs:
            why_diff = (
                f"Both the neutral General Optimizer and {active_strategy.title()} Mini-League strategy agree on "
                f"{ml_best['strategy_label']} ({ml_best['net_xp_gain']:+.2f} net xP) — no justified divergence."
            )
            risk_note = (
                "Aligned with expected-points consensus; carries normal projection variance without extra differential risk."
            )
        else:
            xp_gap = ml_best["xp_tradeoff_vs_general"]
            if active_strategy == "DEFENSIVE":
                why_diff = (
                    f"Defensive mode prefers {ml_best['strategy_label']} (avg {ml_best['avg_incoming_rival_own_pct']:.0f}% rival ownership) "
                    f"over the General Optimizer's {gen_annotated['strategy_label']} to neutralize rival swings "
                    f"({xp_gap:+.2f} net xP trade-off)."
                )
                risk_note = "Lower variance vs closest rivals; trades minor raw xP upside for stronger rank protection."
            elif active_strategy == "AGGRESSIVE":
                why_diff = (
                    f"Aggressive mode targets {ml_best['strategy_label']} ({ml_best['differential_legs_count']} low-rival-ownership move(s), "
                    f"avg {ml_best['avg_incoming_rival_own_pct']:.0f}% rival ownership) to create separation against rivals "
                    f"({xp_gap:+.2f} net xP vs General Optimizer)."
                )
                risk_note = (
                    "Higher variance: differentials can close points gaps faster if they haul, "
                    "but never guarantee rank gain and can widen the gap if template picks outscore them."
                )
            else:
                why_diff = (
                    f"Balanced mode selects {ml_best['strategy_label']} ({xp_gap:+.2f} net xP vs General Optimizer) "
                    f"for a better blend of expected points and rival exposure."
                )
                risk_note = "Moderate variance relative to mini-league cohort."

        return {
            "available": True,
            "horizon_mode": norm_horizon,
            "horizon_label": h_cfg["label"],
            "transfer_allowance": allowance,
            "general_recommendation": gen_annotated,
            "mini_league_recommendation": ml_best,
            "differs_from_general": differs,
            "why_they_differ": why_diff,
            "risk_note": risk_note,
            "strategic_options": candidates[:4],
        }

    # ------------------------------------------------------------------
    # 6. Strategic Captaincy Comparison (Reusing P2 LineupIntelligenceEngine)
    # ------------------------------------------------------------------

    def _build_captaincy_comparison(
        self,
        fpl_entry_id: int,
        target_gw: int,
        use_draft: bool,
        active_strategy: str,
        rival_intel: Dict[str, Any],
        use_projection_engine: bool = True,
    ) -> Dict[str, Any]:
        """
        Reuse P2 LineupIntelligenceEngine to compare neutral Highest-xP Captain against
        Defensive (template shield), Balanced, and Aggressive (differential upside) captaincy.
        """
        p2_res = LineupIntelligenceEngine(
            self.db, read_only=True, allow_external_fetch=False
        ).generate_lineup_recommendation(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft,
            use_projection_engine=use_projection_engine,
        )

        if p2_res.get("status") != "OK" or not p2_res.get("recommended_lineup"):
            return {
                "available": False,
                "reason": p2_res.get("message") or "Captaincy intelligence unavailable.",
                "general_captain": None,
                "mini_league_captain": None,
                "differs_from_general": False,
                "why_they_differ": None,
                "candidates": [],
            }

        rec_xi = p2_res["recommended_lineup"]
        cap_eval = rec_xi["captaincy"]
        gen_cap = cap_eval["recommended_captain"]
        starters = rec_xi["starters"]
        eligible_starters = [s for s in starters if s["is_available"] and s["p_play"] > 0.0 and s["position"] != "GKP"]
        if not eligible_starters:
            eligible_starters = [s for s in starters if s["is_available"]] or starters

        rival_own_pct = rival_intel["rival_own_pct"]
        rival_cap_pct = rival_intel["rival_cap_pct"]
        weighted_cap = rival_intel["weighted_cap"]
        weighted_own = rival_intel["weighted_own"]
        has_rival_data = rival_intel["rivals_picks_available"] > 0

        best_xp = max((float(s["gw_xp"]) for s in eligible_starters), default=0.0)
        scored_cands: List[Dict[str, Any]] = []

        for s in eligible_starters:
            pid = int(s["id"])
            xp = float(s["gw_xp"])
            p_start = float(s["p_start"])
            r_cap = float(rival_cap_pct.get(pid, 0.0))
            r_own = float(rival_own_pct.get(pid, 0.0))
            w_cap = float(weighted_cap.get(pid, 0.0))
            w_own = float(weighted_own.get(pid, 0.0))
            xp_gap_vs_best = round(xp - best_xp, 2)

            # Strategic role classification
            if r_cap >= 0.35 or (r_own >= 0.65 and xp_gap_vs_best >= -0.8):
                role = "Template shield"
            elif r_cap <= 0.15 and xp >= max(3.5, best_xp - 2.0):
                role = "Differential upside"
            else:
                role = "Balanced pick"

            # Strategic score per mode (never picks weak/injured punts!)
            if not has_rival_data:
                strat_score = xp
            elif active_strategy == "DEFENSIVE":
                # Protect lead: favor matching heavily-captained/owned rival template when close in xP
                minutes_pen = 0.0 if s["minutes_risk"] == "Low" else (0.5 if s["minutes_risk"] == "Moderate" else 1.2)
                strat_score = xp + (1.15 * w_cap) + (0.35 * w_own) - minutes_pen
            elif active_strategy == "AGGRESSIVE":
                # Chase ground: reward credible low-rival-captaincy starters with strong xP & attacking upside
                credible = (p_start >= 0.72 and xp >= best_xp - 2.15)
                if credible:
                    dgw_boost = 0.35 if s["is_double_gw"] else 0.0
                    strat_score = xp + (1.55 * (1.0 - w_cap)) + (0.45 * (1.0 - w_own)) + (0.25 * float(s["upside_xp"])) + dgw_boost
                else:
                    strat_score = xp - 2.0
            else:
                # BALANCED: tightly anchored to xP with subtle protection against extreme rival captaincy concentration
                strat_score = xp + (0.25 * w_cap)

            scored_cands.append(
                {
                    "player_id": pid,
                    "web_name": s["web_name"],
                    "position": s["position"],
                    "team_short": s["team_short"],
                    "fixture_display": s["fixture_display"],
                    "is_double_gw": bool(s["is_double_gw"]),
                    "gw_xp": xp,
                    "xp_vs_general_captain": round(xp - float(gen_cap["gw_xp"]), 2),
                    "p_start": p_start,
                    "p_play": float(s["p_play"]),
                    "gw_xmins": float(s["gw_xmins"]),
                    "minutes_risk": s["minutes_risk"],
                    "floor_xp": float(s["floor_xp"]),
                    "upside_xp": float(s["upside_xp"]),
                    "p_attacking_return": float(s["p_attacking_return"]),
                    "rival_own_pct": round(r_own * 100.0, 1),
                    "rival_cap_pct": round(r_cap * 100.0, 1),
                    "strategic_role": role,
                    "strategic_score": round(strat_score, 2),
                }
            )

        scored_cands.sort(key=lambda c: (c["strategic_score"], c["gw_xp"]), reverse=True)
        ml_cap = scored_cands[0]
        gen_cap_entry = next((c for c in scored_cands if c["player_id"] == int(gen_cap["player_id"])), scored_cands[0])
        differs = (int(ml_cap["player_id"]) != int(gen_cap["player_id"]))

        if not has_rival_data:
            why_diff = "Rival captaincy picks are unavailable, so Mini-League Captain matches the neutral General Optimizer."
            risk_note = "Aligned with Highest xP captaincy."
        elif not differs:
            why_diff = (
                f"Both General Optimizer and {active_strategy.title()} strategy select {ml_cap['web_name']} "
                f"({ml_cap['gw_xp']:.2f} xP, {ml_cap['rival_cap_pct']:.0f}% rival cap exposure)."
            )
            risk_note = (
                "High rival coverage neutralizes captaincy downside."
                if ml_cap["rival_cap_pct"] >= 35.0
                else "Strongest xP leader also offers meaningful differential separation."
            )
        else:
            xp_diff = ml_cap["xp_vs_general_captain"]
            if active_strategy == "DEFENSIVE":
                why_diff = (
                    f"Defensive mode shields with {ml_cap['web_name']} ({ml_cap['rival_cap_pct']:.0f}% rival cap exposure, "
                    f"{ml_cap['gw_xp']:.2f} xP) instead of {gen_cap_entry['web_name']} ({gen_cap_entry['gw_xp']:.2f} xP, "
                    f"{gen_cap_entry['rival_cap_pct']:.0f}% rival cap) to prevent a rival captain haul eroding your lead."
                )
                risk_note = f"Trades {abs(xp_diff):.2f} xP of raw expectation for tighter lead protection."
            else:
                why_diff = (
                    f"Aggressive mode backs differential captain {ml_cap['web_name']} ({ml_cap['gw_xp']:.2f} xP, "
                    f"{ml_cap['rival_cap_pct']:.0f}% rival cap, {int(round(ml_cap['p_attacking_return'] * 100))}% return prob) "
                    f"against heavily-owned {gen_cap_entry['web_name']} ({gen_cap_entry['rival_cap_pct']:.0f}% rival cap) "
                    f"to create a high-leverage rank swing."
                )
                risk_note = (
                    f"High variance: concedes {abs(xp_diff):.2f} expected points vs {gen_cap_entry['web_name']}. "
                    f"Can gain big ground if {ml_cap['web_name']} outscores the template, or lose ground if {gen_cap_entry['web_name']} hauls."
                )

        # Keep top 5 candidates sorted by gw_xp for clean visual scanning
        top_cands = sorted(scored_cands, key=lambda c: (-c["gw_xp"], -c["strategic_score"]))[:5]
        if not any(c["player_id"] == ml_cap["player_id"] for c in top_cands):
            top_cands[-1] = ml_cap

        return {
            "available": True,
            "general_captain": gen_cap_entry,
            "mini_league_captain": ml_cap,
            "differs_from_general": differs,
            "why_they_differ": why_diff,
            "risk_note": risk_note,
            "conviction_label": cap_eval["conviction_label"],
            "candidates": top_cands,
        }

    # ------------------------------------------------------------------
    # 7. Public Orchestrator: Full Mini-League Strategy Analysis
    # ------------------------------------------------------------------

    def analyze_mini_league(
        self,
        league_id: Optional[int] = None,
        fpl_entry_id: Optional[int] = None,
        strategy_mode: str = "AUTO",
        horizon_mode: str = "MEDIUM_TERM",
        use_draft: bool = True,
        include_hits: bool = True,
        max_rivals: int = 6,
        force_refresh: bool = False,
        use_projection_engine: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.time()
        norm_strat = _normalize_strategy(strategy_mode)
        entry_id = self._resolve_entry_id(fpl_entry_id)

        if entry_id is None:
            return {
                "status": "UNAVAILABLE",
                "message": "No FPL entry ID is configured for this workspace.",
                "warnings": ["Link your FPL entry ID to use Mini-League Strategy."],
            }

        # 1. Fetch classic leagues list
        leagues_res = self.list_classic_leagues(fpl_entry_id=entry_id, force_refresh=force_refresh)
        if leagues_res["status"] != "OK" or not leagues_res["leagues"]:
            return {
                "status": "UNAVAILABLE",
                "message": leagues_res.get("message") or "No classic mini-leagues found for this manager.",
                "fpl_entry_id": entry_id,
                "source_status": leagues_res.get("source_status", "UNAVAILABLE"),
                "fetched_at_utc": leagues_res.get("fetched_at_utc"),
                "leagues": [],
                "warnings": leagues_res.get("warnings", []),
            }

        selected_league_id = int(league_id) if league_id is not None else int(leagues_res["default_league_id"])
        selected_league_summary = next(
            (lg for lg in leagues_res["leagues"] if int(lg["id"]) == selected_league_id),
            None,
        )
        known_rank = selected_league_summary["entry_rank"] if selected_league_summary else None

        # 2. Fetch standings neighborhood around user
        standings_info = self._fetch_standings_neighborhood(
            league_id=selected_league_id,
            entry_id=entry_id,
            known_rank=known_rank,
            max_rivals=max(1, min(10, int(max_rivals))),
            force_refresh=force_refresh,
        )
        if not standings_info["ok"]:
            return {
                "status": "UNAVAILABLE",
                "message": standings_info["error"],
                "fpl_entry_id": entry_id,
                "league_id": selected_league_id,
                "leagues": leagues_res["leagues"],
                "source_status": standings_info["source_status"],
                "fetched_at_utc": standings_info["fetched_at_utc"],
                "warnings": standings_info["warnings"],
            }

        # 3. Resolve current & target GW + user squad + projections
        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        local_confirmed_gw = int(season_state.active_gameweek or season_state.last_completed_gameweek or 1)
        official_profile_gw = _valid_event_gw(leagues_res.get("current_event"))
        confirmed_gw = official_profile_gw if official_profile_gw is not None else local_confirmed_gw
        target_gw = int(season_state.next_actionable_gameweek or min(38, confirmed_gw + 1))
        is_live_gw = bool(
            season_state.is_live
            or (official_profile_gw is not None and official_profile_gw > local_confirmed_gw)
        )
        remaining_gws = max(1, 38 - confirmed_gw)

        base_state = self.state_engine.build_decision_state(
            fpl_entry_id=entry_id, target_gw=target_gw, use_draft=use_draft
        )
        players_by_id = {int(p.id): p for p in self.db.query(Player).all()}
        teams_by_id = {int(t.id): t for t in self.db.query(Team).all()}

        h_gws = [target_gw + i for i in range(4) if (target_gw + i) <= 38] or [target_gw]
        projs = (
            self.db.query(PlayerProjection)
            .filter(PlayerProjection.gameweek_id.in_(h_gws), PlayerProjection.source == "internal")
            .all()
        )
        gw_xp_map: Dict[int, float] = {}
        horizon_xp_map: Dict[int, float] = {}
        for pr in projs:
            pid = int(pr.player_id)
            val = float(pr.expected_points or 0.0)
            horizon_xp_map[pid] = round(horizon_xp_map.get(pid, 0.0) + val, 2)
            if int(pr.gameweek_id) == target_gw:
                gw_xp_map[pid] = round(val, 2)

        # 4. Determine recommended vs active strategy mode
        auto_mode, auto_reason = self._recommend_posture(
            user_rank=standings_info["user_rank"],
            gap_to_leader=standings_info["gap_to_leader"],
            gap_to_next_above=standings_info["gap_to_next_above"],
            lead_over_next_below=standings_info["lead_over_next_below"],
            remaining_gws=remaining_gws,
        )
        active_strategy = auto_mode if norm_strat == "AUTO" else norm_strat

        # 5. Rival intelligence (squads, overlap, differentials, threats, captaincy, chips, transfers)
        rival_intel = self._analyze_rivals(
            selected_rivals=standings_info["selected_rivals"],
            user_squad_ids=base_state.current_squad_ids,
            confirmed_gw=confirmed_gw,
            target_gw=target_gw,
            is_live_gw=is_live_gw,
            players_by_id=players_by_id,
            teams_by_id=teams_by_id,
            gw_xp_map=gw_xp_map,
            horizon_xp_map=horizon_xp_map,
            user_total=standings_info["user_total"],
            force_refresh=force_refresh,
            local_confirmed_gw=local_confirmed_gw,
            official_profile_gw=official_profile_gw,
        )
        resolved_confirmed_gw = int(rival_intel.get("effective_picks_gw") or confirmed_gw)
        remaining_gws = max(1, 38 - resolved_confirmed_gw)

        # 6. Strategic Transfer & Captaincy Comparisons (reusing P1 & P2 cleanly!)
        gap_to_target = int(standings_info["gap_to_next_above"] or standings_info["gap_to_leader"] or 0)
        transfer_comp = self._build_transfer_comparison(
            fpl_entry_id=entry_id,
            target_gw=target_gw,
            horizon_mode=horizon_mode,
            use_draft=use_draft,
            include_hits=include_hits,
            active_strategy=active_strategy,
            rival_intel=rival_intel,
            gap_to_target=gap_to_target,
        )
        captaincy_comp = self._build_captaincy_comparison(
            fpl_entry_id=entry_id,
            target_gw=target_gw,
            use_draft=use_draft,
            active_strategy=active_strategy,
            rival_intel=rival_intel,
            use_projection_engine=use_projection_engine,
        )

        all_warnings = list(leagues_res.get("warnings", [])) + list(standings_info["warnings"]) + list(rival_intel["warnings"])

        leader_row = standings_info["leader_row"]
        next_above = standings_info["next_above"]
        next_below = standings_info["next_below"]

        return {
            "status": "OK",
            "fpl_entry_id": entry_id,
            "confirmed_gameweek": resolved_confirmed_gw,
            "target_gameweek": target_gw,
            "remaining_gameweeks": remaining_gws,
            "leagues": leagues_res["leagues"],
            "league_overview": {
                "league_id": selected_league_id,
                "league_name": str(
                    standings_info["league_meta"].get("name")
                    or (selected_league_summary["name"] if selected_league_summary else f"League {selected_league_id}")
                ),
                "league_type": str(standings_info["league_meta"].get("league_type") or "x").lower(),
                "user_rank": standings_info["user_rank"],
                "user_last_rank": standings_info["user_last_rank"],
                "rank_movement": standings_info["rank_movement"],
                "user_total_points": standings_info["user_total"],
                "gap_to_leader": standings_info["gap_to_leader"],
                "gap_to_next_above": standings_info["gap_to_next_above"],
                "lead_over_next_below": standings_info["lead_over_next_below"],
                "leader": (
                    {
                        "entry_id": int(leader_row["entry"]),
                        "entry_name": str(leader_row.get("entry_name") or ""),
                        "player_name": str(leader_row.get("player_name") or ""),
                        "total_points": int(leader_row.get("total") or 0),
                    }
                    if leader_row
                    else None
                ),
                "next_rival_above": (
                    {
                        "entry_id": int(next_above["entry"]),
                        "entry_name": str(next_above.get("entry_name") or ""),
                        "player_name": str(next_above.get("player_name") or ""),
                        "rank": int(next_above.get("rank") or 0),
                        "total_points": int(next_above.get("total") or 0),
                    }
                    if next_above
                    else None
                ),
                "next_rival_below": (
                    {
                        "entry_id": int(next_below["entry"]),
                        "entry_name": str(next_below.get("entry_name") or ""),
                        "player_name": str(next_below.get("player_name") or ""),
                        "rank": int(next_below.get("rank") or 0),
                        "total_points": int(next_below.get("total") or 0),
                    }
                    if next_below
                    else None
                ),
            },
            "strategy_context": {
                "requested_mode": norm_strat,
                "recommended_mode": auto_mode,
                "active_mode": active_strategy,
                "posture_rationale": auto_reason,
                "is_defending": standings_info["user_rank"] == 1,
            },
            "rival_intelligence": {
                "picks_gw": resolved_confirmed_gw,
                "picks_note": f"Rival squads & captains reflect confirmed GW{resolved_confirmed_gw} deadline picks (unrevealed GW{target_gw} transfers are not publicly available).",
                "rivals_selected_count": rival_intel["rivals_selected_count"],
                "rivals_picks_available": rival_intel["rivals_picks_available"],
                "rivals_picks_missing": rival_intel["rivals_picks_missing"],
                "rivals_history_available": rival_intel["rivals_history_available"],
                "avg_overlap_pct": rival_intel["avg_overlap_pct"],
                "top_rival_threats": rival_intel["top_rival_threats"],
                "top_user_differentials": rival_intel["top_user_differentials"],
                "captain_exposure": rival_intel["captain_exposure"],
                "rivals": rival_intel["rivals"],
            },
            "transfer_comparison": transfer_comp,
            "captaincy_comparison": captaincy_comp,
            "data_freshness": {
                "source_status": standings_info["source_status"],
                "fetched_at_utc": standings_info["fetched_at_utc"],
                "rivals_picks_available": rival_intel["rivals_picks_available"],
                "rivals_picks_missing": rival_intel["rivals_picks_missing"],
                "warnings": all_warnings,
            },
            "performance_metrics": {
                "computation_time_seconds": round(time.time() - t0, 3),
            },
        }
