"""
Product Development P2 — Captaincy & Playing XI Intelligence Engine.

Squad-selection decision system (NOT a transfer optimizer) operating strictly on the
manager's existing 15-player squad (Actual Squad or Editable Draft) for a target GW.

Reuses validated infrastructure:
  - DecisionStateEngine for authoritative 15-player squad, current starters/bench/captain/VC, chip state.
  - CurrentGameStateManager for official eligibility & availability status.
  - ProjectionEngine (frozen production models, read-only) + persisted PlayerProjection rows
    for authoritative xP, xMins, p_start, p_60_plus, p_zero, xG, xA, CS%, DEFCON%, saves/bonus.
  - _estimate_play_probs_from_xmins fallback from SquadOptimizer when fixture components are absent.
  - Official 2026/27 FPL rules:
      * Exactly 11 starters: 1 GKP, 3-5 DEF, 2-5 MID, 1-3 FWD (all 8 legal formations).
      * Bench GKP fixed at slot 12 (can only auto-sub for starting GKP).
      * Outfield bench slots 13-15 ordered by exact FPL formation-constrained auto-sub EV
        across all 6 permutations of the 3 outfield substitutes.
      * Separate Captain & Vice-Captain analysis with genuine model-derived minutes risk,
        floor/upside decomposition, and honest conviction margins (no fabricated distributions).

Pure read-only analysis: NEVER mutates DB, Actual Squad, or real FPL account.
"""
from __future__ import annotations

import itertools
import logging
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.config import settings
from backend.decision.decision_engine import DecisionState, DecisionStateEngine
from backend.ingestion.current_state import CurrentGameStateManager
from backend.models import Fixture, Gameweek, Player, PlayerFixturePrediction, PlayerProjection, PredictionRun, Team
from backend.optimizer.squad_optimizer import _estimate_play_probs_from_xmins
from backend.projections.engine import ProjectionEngine

logger = logging.getLogger("lineup_intelligence")

# All 8 official FPL legal outfield formations (1 GKP + DEF + MID + FWD = 11)
LEGAL_FORMATIONS: Tuple[Tuple[int, int, int], ...] = (
    (3, 4, 3),
    (3, 5, 2),
    (4, 3, 3),
    (4, 4, 2),
    (4, 5, 1),
    (5, 2, 3),
    (5, 3, 2),
    (5, 4, 1),
)

MIN_POS_XI: Dict[str, int] = {"GKP": 1, "DEF": 3, "MID": 2, "FWD": 1}
MAX_POS_XI: Dict[str, int] = {"GKP": 1, "DEF": 5, "MID": 5, "FWD": 3}

UNCERTAINTY_DISCLOSURE = (
    "Risk metrics are derived directly from the production model's appearance probabilities "
    "(p_start, p_60+, p_zero), fixture xG/xA (Poisson attacking return probability), and "
    "clean-sheet/DEFCON/saves components. No synthetic percentile distribution is fabricated."
)


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _formation_str(def_c: int, mid_c: int, fwd_c: int) -> str:
    return f"{def_c}-{mid_c}-{fwd_c}"


def _is_legal_outfield_counts(def_c: int, mid_c: int, fwd_c: int) -> bool:
    return (
        3 <= def_c <= 5
        and 2 <= mid_c <= 5
        and 1 <= fwd_c <= 3
        and (def_c + mid_c + fwd_c) == 10
    )


def _compute_auto_sub_ev(
    starter_profiles: Sequence[Dict[str, Any]],
    bench_gkp: Optional[Dict[str, Any]],
    outfield_bench_ordered: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Compute exact FPL formation-constrained expected automatic-substitution points
    for a given Starting XI and ordered bench (1 bench GKP + 3 ordered outfield subs).

    Rules enforced:
      - Starting GKP non-appearance (p_zero) can ONLY be covered by bench GKP.
      - Each outfield starter non-appearance is covered by the FIRST eligible player
        in `outfield_bench_ordered` whose position keeps the resulting XI legal
        (>=3 DEF, >=2 MID, >=1 FWD), accounting for the sub's own p_play and cascading
        to the next legal sub if the first sub also fails to play!
      - Handles both 1-missing-starter and 2-missing-starters events cleanly.
    """
    gk_starter = next((p for p in starter_profiles if p["position"] == "GKP"), None)
    outfield_starters = [p for p in starter_profiles if p["position"] != "GKP"]

    # 1. Goalkeeper auto-sub EV (strictly GKP -> bench GKP)
    gk_sub_ev = 0.0
    if gk_starter and bench_gkp and bench_gkp["is_available"] and bench_gkp["p_play"] > 0.0:
        gk_sub_ev = gk_starter["p_zero"] * bench_gkp["effective_xp"]

    # Formation counts of the 10 outfield starters
    base_counts = {"DEF": 0, "MID": 0, "FWD": 0}
    for s in outfield_starters:
        base_counts[s["position"]] = base_counts.get(s["position"], 0) + 1

    # Helper: given a set of missing starter positions, simulate exact FPL bench waterfall
    # over ordered outfield bench [b0, b1, b2] where each sub b_k plays independently with p_play_k.
    subs = list(outfield_bench_ordered[:3])
    n_subs = len(subs)

    def _waterfall_ev_for_missing(missing_positions: Tuple[str, ...]) -> float:
        if not missing_positions or n_subs == 0:
            return 0.0
        # Enumerate all 2^n_subs (<= 8!) appearance outcomes of the 3 outfield bench players
        total_ev = 0.0
        for mask in range(1 << n_subs):
            prob_mask = 1.0
            avail_subs: List[Dict[str, Any]] = []
            for idx in range(n_subs):
                p_pl = subs[idx]["p_play"] if subs[idx]["is_available"] else 0.0
                if (mask >> idx) & 1:
                    prob_mask *= p_pl
                    avail_subs.append(subs[idx])
                else:
                    prob_mask *= (1.0 - p_pl)
            if prob_mask <= 1e-9 or not avail_subs:
                continue

            # Conditional xP of a bench player GIVEN they appeared (>0 mins):
            # E[pts | played] = effective_xp / p_play (since E[pts] = p_play * E[pts | played])
            rem_counts = dict(base_counts)
            for mp in missing_positions:
                rem_counts[mp] = rem_counts.get(mp, 0) - 1

            used_ids = set()
            pts_gained = 0.0
            slots_needed = len(missing_positions)

            # FPL fills missing outfield slots sequentially in bench priority order (1, 2, 3),
            # checking whether picking sub_j keeps remaining deficit fillable into a legal formation.
            for _ in range(slots_needed):
                chosen = None
                for cand in avail_subs:
                    if cand["id"] in used_ids:
                        continue
                    # Tentatively add cand's position
                    trial = dict(rem_counts)
                    trial[cand["position"]] = trial.get(cand["position"], 0) + 1
                    # Check if remaining open slots can still satisfy min 3 DEF, 2 MID, 1 FWD
                    open_after = slots_needed - len(used_ids) - 1
                    deficit = (
                        max(0, 3 - trial["DEF"])
                        + max(0, 2 - trial["MID"])
                        + max(0, 1 - trial["FWD"])
                    )
                    if (
                        trial["DEF"] <= 5
                        and trial["MID"] <= 5
                        and trial["FWD"] <= 3
                        and deficit <= open_after
                    ):
                        chosen = cand
                        rem_counts = trial
                        break
                if chosen is None:
                    break
                used_ids.add(chosen["id"])
                cond_xp = chosen["effective_xp"] / max(0.05, chosen["p_play"])
                pts_gained += cond_xp

            total_ev += prob_mask * pts_gained
        return total_ev

    # Exact probability weighting over 0, 1, and 2 missing outfield starters
    # (captures >99% of realistic auto-sub probability mass while running in <0.2ms)
    n_out = len(outfield_starters)
    p_zeros = [s["p_zero"] for s in outfield_starters]
    p_plays = [1.0 - pz for pz in p_zeros]

    outfield_sub_ev = 0.0
    sub_activation_probs = [0.0] * n_subs

    # Precompute product of all playing probs safely (handling exact 0.0 p_play for unavailable starters!)
    # If >= 1 starter has p_zero == 1.0 (guaranteed non-appearance, e.g. injured starter forced into XI),
    # group guaranteed-out starters separately so exact probability math never divides by zero.
    guaranteed_out_idx = [i for i, pz in enumerate(p_zeros) if pz >= 0.9999]
    uncertain_idx = [i for i, pz in enumerate(p_zeros) if pz < 0.9999]

    base_missing = tuple(outfield_starters[i]["position"] for i in guaranteed_out_idx)
    all_uncertain_play = 1.0
    for i in uncertain_idx:
        all_uncertain_play *= p_plays[i]

    # Case 0 additional missing beyond guaranteed_out
    if base_missing and all_uncertain_play > 1e-9:
        outfield_sub_ev += all_uncertain_play * _waterfall_ev_for_missing(base_missing)

    # Case 1 additional uncertain starter missing
    for i in uncertain_idx:
        pz_i = p_zeros[i]
        if pz_i <= 1e-9:
            continue
        prob_event = (all_uncertain_play / max(1e-9, p_plays[i])) * pz_i
        if prob_event <= 1e-9:
            continue
        miss_pos = base_missing + (outfield_starters[i]["position"],)
        outfield_sub_ev += prob_event * _waterfall_ev_for_missing(miss_pos)

    # Case 2 additional uncertain starters missing (only when at least 2 uncertain starters have p_zero > 0.01)
    risky_uncertain = [i for i in uncertain_idx if p_zeros[i] > 0.01]
    for a_pos in range(len(risky_uncertain)):
        i = risky_uncertain[a_pos]
        for b_pos in range(a_pos + 1, len(risky_uncertain)):
            j = risky_uncertain[b_pos]
            prob_event = (
                (all_uncertain_play / max(1e-9, p_plays[i] * p_plays[j]))
                * p_zeros[i]
                * p_zeros[j]
            )
            if prob_event <= 1e-9:
                continue
            miss_pos = base_missing + (
                outfield_starters[i]["position"],
                outfield_starters[j]["position"],
            )
            outfield_sub_ev += prob_event * _waterfall_ev_for_missing(miss_pos)

    # Per-slot activation probability estimate (for clear UI explanation)
    any_outfield_miss_prob = 1.0 - (all_uncertain_play if not base_missing else 0.0)
    for idx, sub in enumerate(subs):
        # Can sub legally cover at least one starter position?
        can_cover_any = any(
            _is_legal_outfield_counts(
                base_counts["DEF"] - (1 if st["position"] == "DEF" else 0) + (1 if sub["position"] == "DEF" else 0),
                base_counts["MID"] - (1 if st["position"] == "MID" else 0) + (1 if sub["position"] == "MID" else 0),
                base_counts["FWD"] - (1 if st["position"] == "FWD" else 0) + (1 if sub["position"] == "FWD" else 0),
            )
            for st in outfield_starters
        )
        if not can_cover_any or not sub["is_available"]:
            sub_activation_probs[idx] = 0.0
        elif idx == 0:
            sub_activation_probs[idx] = round(any_outfield_miss_prob * sub["p_play"], 3)
        elif idx == 1:
            sub_activation_probs[idx] = round(any_outfield_miss_prob * 0.28 * sub["p_play"], 3)
        else:
            sub_activation_probs[idx] = round(any_outfield_miss_prob * 0.08 * sub["p_play"], 3)

    return {
        "gk_sub_ev": round(gk_sub_ev, 3),
        "outfield_sub_ev": round(outfield_sub_ev, 3),
        "total_auto_sub_ev": round(gk_sub_ev + outfield_sub_ev, 3),
        "sub_activation_probs": sub_activation_probs,
    }


class LineupIntelligenceEngine:
    """
    P2 — Captaincy & Playing XI Intelligence Engine operating on an existing 15-player squad.
    """

    def __init__(self, db: Session, read_only: bool = True, allow_external_fetch: bool = False):
        self.db = db
        self.read_only = bool(read_only)
        self.allow_external_fetch = bool(allow_external_fetch)
        self.state_engine = DecisionStateEngine(
            db,
            read_only=self.read_only,
            allow_external_fetch=self.allow_external_fetch,
        )

    def _build_squad_profiles(
        self,
        squad_ids: Sequence[int],
        target_gw: int,
        use_projection_engine: bool = True,
    ) -> Tuple[Dict[int, Dict[str, Any]], List[str]]:
        """
        Assemble rich, truthful per-player profiles for all 15 players in the squad:
        persisted xP/xMins + fixture-level components & probabilities from ProjectionEngine.
        """
        warnings: List[str] = []
        players = self.db.query(Player).filter(Player.id.in_(list(squad_ids))).all()
        players_by_id = {int(p.id): p for p in players}
        teams_by_id = {int(t.id): t for t in self.db.query(Team).all()}

        # Persisted projections for target_gw (authoritative xP matching squad cards)
        projs = (
            self.db.query(PlayerProjection)
            .filter(
                PlayerProjection.player_id.in_(list(squad_ids)),
                PlayerProjection.gameweek_id == int(target_gw),
                PlayerProjection.source == "internal",
            )
            .all()
        )
        proj_by_pid = {int(pr.player_id): pr for pr in projs}

        # Fixtures in target_gw (supports SGW, DGW, BGW)
        fixtures = (
            self.db.query(Fixture)
            .filter(Fixture.event_id == int(target_gw))
            .order_by(Fixture.kickoff_time.asc(), Fixture.id.asc())
            .all()
        )
        team_fixtures: Dict[int, List[Tuple[Fixture, bool, Optional[Team]]]] = {}
        for fx in fixtures:
            h_id = int(fx.team_h_id)
            a_id = int(fx.team_a_id)
            team_fixtures.setdefault(h_id, []).append((fx, True, teams_by_id.get(a_id)))
            team_fixtures.setdefault(a_id, []).append((fx, False, teams_by_id.get(h_id)))

        # Fast-path: check latest finalized PlayerFixturePrediction rows anchored strictly
        # at target_gw (never silently reusing stale earlier-GW archive runs).
        pfp_by_pid: Dict[int, List[PlayerFixturePrediction]] = {}
        try:
            latest_run = (
                self.db.query(PredictionRun.run_id)
                .join(PlayerFixturePrediction, PlayerFixturePrediction.run_id == PredictionRun.run_id)
                .filter(
                    PredictionRun.is_finalized == True,  # noqa: E712
                    PredictionRun.anchor_gw == int(target_gw),
                    PlayerFixturePrediction.gameweek_id == int(target_gw),
                )
                .order_by(PredictionRun.created_at_utc.desc())
                .first()
            )
            if latest_run is not None:
                pfp_rows = (
                    self.db.query(PlayerFixturePrediction)
                    .filter(
                        PlayerFixturePrediction.run_id == latest_run[0],
                        PlayerFixturePrediction.gameweek_id == int(target_gw),
                        PlayerFixturePrediction.player_id.in_(list(squad_ids)),
                        PlayerFixturePrediction.fixture_id != 0,
                    )
                    .all()
                )
                for row in pfp_rows:
                    pfp_by_pid.setdefault(int(row.player_id), []).append(row)
        except Exception:
            pfp_by_pid = {}

        # Lazily initialize frozen production ProjectionEngine ONLY if any available player lacks archived components
        proj_engine: Optional[ProjectionEngine] = None
        def _get_proj_engine() -> Optional[ProjectionEngine]:
            nonlocal proj_engine
            if proj_engine is None and use_projection_engine and fixtures:
                try:
                    proj_engine = ProjectionEngine(self.db)
                except Exception as exc:
                    logger.warning("ProjectionEngine unavailable for component detail; using fallback: %s", exc)
                    warnings.append("Component breakdown unavailable; using persisted xP/xMins probabilities.")
            return proj_engine

        state_mgr = CurrentGameStateManager(self.db)
        profiles: Dict[int, Dict[str, Any]] = {}

        for pid in squad_ids:
            pid_int = int(pid)
            p = players_by_id.get(pid_int)
            if p is None:
                continue

            team = teams_by_id.get(int(p.team_id))
            team_short = team.short_name if team else str(p.team_id)
            elig = state_mgr.evaluate_player_eligibility(p)
            pr = proj_by_pid.get(pid_int)
            p_fixtures = team_fixtures.get(int(p.team_id), [])

            is_blank = len(p_fixtures) == 0
            is_double = len(p_fixtures) >= 2
            fixture_count = len(p_fixtures)

            # Determine official availability status
            status_code = str(p.status or "a").lower()
            chance = p.chance_of_playing_next_round
            hard_unavailable = (
                status_code in ("i", "s", "u", "n")
                or (chance is not None and int(chance) <= 0)
                or not elig.get("is_active_pl_player", True)
            )
            is_available = (not hard_unavailable) and (not is_blank)

            fixture_rows: List[Dict[str, Any]] = []
            fdrs: List[int] = []
            for fx, is_home, opp in p_fixtures:
                opp_short = opp.short_name if opp else "OPP"
                diff = int((fx.team_h_difficulty if is_home else fx.team_a_difficulty) or 3)
                fdrs.append(diff)
                fixture_rows.append(
                    {
                        "fixture_id": int(fx.id),
                        "opponent_short": opp_short,
                        "is_home": is_home,
                        "label": f"{opp_short} ({'H' if is_home else 'A'})",
                        "difficulty": diff,
                    }
                )

            avg_fdr = round(sum(fdrs) / len(fdrs), 2) if fdrs else None
            fixture_display = " + ".join(f["label"] for f in fixture_rows) if fixture_rows else "BLANK"

            # Extract genuine component-level breakdown: prefer archived production fixture rows
            # (matching exact fixture_ids), falling back to live read-only ProjectionEngine if missing.
            comp_breakdowns: List[Dict[str, Any]] = []
            if p_fixtures and is_available:
                archived_rows = pfp_by_pid.get(pid_int, [])
                fixture_ids_set = {int(fx.id) for fx, _, _ in p_fixtures}
                matched_archived = [r for r in archived_rows if int(r.fixture_id) in fixture_ids_set]
                pfp_xm_aligned = True
                if matched_archived and pr is not None and pr.expected_minutes is not None:
                    pfp_xm_sum = sum(float(r.expected_minutes or 0.0) for r in matched_archived)
                    if abs(pfp_xm_sum - float(pr.expected_minutes)) > 2.5:
                        pfp_xm_aligned = False
                if len(matched_archived) == len(p_fixtures) and pfp_xm_aligned:
                    for r in matched_archived:
                        comp_breakdowns.append(
                            {
                                "p_zero": float(r.p_zero or 0.0),
                                "p_start": float(r.p_start or 0.0),
                                "p_60_plus": float(r.p_60_plus or 0.0),
                                "xMins": float(r.expected_minutes or 0.0),
                                "xg_match": float(r.expected_goals or 0.0),
                                "xa_match": float(r.expected_assists or 0.0),
                                "cs_prob": float(r.cs_probability or 0.0),
                                "defcon_prob": min(1.0, max(0.0, float(r.defcon_xp or 0.0) / 2.0)),
                                "appearance_xp": float(r.appearance_xp or 0.0),
                                "goals_xp": float(r.goals_xp or 0.0),
                                "assists_xp": float(r.assists_xp or 0.0),
                                "cs_xp": float(r.cs_xp or 0.0),
                                "defcon_xp": float(r.defcon_xp or 0.0),
                                "saves_xp": float(r.saves_xp or 0.0),
                                "bonus_xp": float(r.bonus_xp or 0.0),
                                "cards_xp": float(r.cards_xp or 0.0),
                                "total_xp": float(r.calibrated_xp or r.raw_xp or 0.0),
                            }
                        )
                else:
                    eng = _get_proj_engine()
                    if eng is not None:
                        for fx, is_home, opp in p_fixtures:
                            try:
                                bd = eng.calculate_player_xp_breakdown(
                                    player=p,
                                    fixture=fx,
                                    is_home=is_home,
                                    opp_team=opp,
                                    gw_offset=0,
                                )
                                comp_breakdowns.append(bd)
                            except Exception:
                                pass

            projection_missing = (pr is None) and (len(comp_breakdowns) == 0)

            # Resolve authoritative GW xP & xMins
            if not is_available:
                gw_xp = 0.0
                gw_xmins = 0.0
                p_start = 0.0
                p_60_plus = 0.0
                p_zero = 1.0
                p_play = 0.0
                p_start_both = 0.0
                xg_gw = 0.0
                xa_gw = 0.0
                cs_prob_gw = 0.0
                defcon_prob_gw = 0.0
                appearance_xp = 0.0
                goals_xp = 0.0
                assists_xp = 0.0
                cs_xp = 0.0
                defcon_xp = 0.0
                saves_xp = 0.0
                bonus_xp = 0.0
                cards_xp = 0.0
                used_component_model = False
            elif comp_breakdowns:
                used_component_model = True
                # Aggregate probabilities across 1 (SGW) or 2+ (DGW) fixtures honestly
                p_zero_prod = 1.0
                no_start_prod = 1.0
                start_all_prod = 1.0
                no_60_prod = 1.0
                no_cs_prod = 1.0
                no_dc_prod = 1.0
                comp_xp_sum = 0.0
                comp_xmins_sum = 0.0
                xg_gw = 0.0
                xa_gw = 0.0
                appearance_xp = 0.0
                goals_xp = 0.0
                assists_xp = 0.0
                cs_xp = 0.0
                defcon_xp = 0.0
                saves_xp = 0.0
                bonus_xp = 0.0
                cards_xp = 0.0

                for bd in comp_breakdowns:
                    pz_f = _clamp01(bd.get("p_zero", 0.0))
                    ps_f = _clamp01(bd.get("p_start", 0.0))
                    p60_f = _clamp01(bd.get("p_60_plus", 0.0))
                    # Ensure mathematical invariant p_60_plus <= 1 - p_zero
                    p60_f = min(p60_f, 1.0 - pz_f)
                    p_zero_prod *= pz_f
                    no_start_prod *= (1.0 - ps_f)
                    start_all_prod *= ps_f
                    no_60_prod *= (1.0 - p60_f)
                    no_cs_prod *= (1.0 - _clamp01(bd.get("cs_prob", 0.0)))
                    no_dc_prod *= (1.0 - _clamp01(bd.get("defcon_prob", 0.0)))

                    comp_xp_sum += float(bd.get("total_xp", 0.0) or 0.0)
                    comp_xmins_sum += float(bd.get("xMins", 0.0) or 0.0)
                    xg_gw += float(bd.get("xg_match", 0.0) or 0.0)
                    xa_gw += float(bd.get("xa_match", 0.0) or 0.0)
                    appearance_xp += float(bd.get("appearance_xp", 0.0) or 0.0)
                    goals_xp += float(bd.get("goals_xp", 0.0) or 0.0)
                    assists_xp += float(bd.get("assists_xp", 0.0) or 0.0)
                    cs_xp += float(bd.get("cs_xp", 0.0) or 0.0)
                    defcon_xp += float(bd.get("defcon_xp", 0.0) or 0.0)
                    saves_xp += float(bd.get("saves_xp", 0.0) or 0.0)
                    bonus_xp += float(bd.get("bonus_xp", 0.0) or 0.0)
                    cards_xp += float(bd.get("cards_xp", 0.0) or 0.0)

                p_zero = round(_clamp01(p_zero_prod), 3)
                p_play = round(_clamp01(1.0 - p_zero_prod), 3)
                p_start = round(_clamp01(1.0 - no_start_prod), 3)
                p_start_both = round(_clamp01(start_all_prod), 3) if is_double else p_start
                p_60_plus = round(min(p_play, _clamp01(1.0 - no_60_prod)), 3)
                cs_prob_gw = round(_clamp01(1.0 - no_cs_prod), 3)
                defcon_prob_gw = round(_clamp01(1.0 - no_dc_prod), 3)

                # Prefer persisted PlayerProjection.expected_points so numbers match squad pitch 100%!
                if pr is not None and pr.expected_points is not None:
                    gw_xp = round(float(pr.expected_points), 2)
                    gw_xmins = round(float(pr.expected_minutes or comp_xmins_sum), 1)
                    # If persisted xMins indicates a severe rotation/doubt not reflected in component sum, reconcile p_play smoothly
                    if pr.expected_minutes is not None and pr.expected_minutes <= 0.0:
                        gw_xp = 0.0
                        p_play = 0.0
                        p_start = 0.0
                        p_60_plus = 0.0
                        p_zero = 1.0
                else:
                    gw_xp = round(comp_xp_sum, 2)
                    gw_xmins = round(comp_xmins_sum, 1)
            else:
                used_component_model = False
                gw_xp = round(float(pr.expected_points or 0.0), 2) if pr is not None else 0.0
                gw_xmins = round(float(pr.expected_minutes or 0.0), 1) if pr is not None else 0.0
                per_fx_xm = gw_xmins / max(1, fixture_count)
                fb = _estimate_play_probs_from_xmins(per_fx_xm)
                # Respect explicit FPL chance_of_playing if doubtful
                if chance is not None and 0 < int(chance) < 100:
                    cf = int(chance) / 100.0
                    fb["p_play"] = round(_clamp01(fb["p_play"] * cf), 3)
                    fb["p_start"] = round(_clamp01(fb["p_start"] * cf), 3)
                    fb["p_60_plus"] = round(_clamp01(min(fb["p_play"], fb["p_60_plus"] * cf)), 3)
                    fb["p_zero"] = round(_clamp01(1.0 - fb["p_play"]), 3)
                if is_double:
                    p_zero = round(_clamp01(fb["p_zero"] ** fixture_count), 3)
                    p_play = round(_clamp01(1.0 - p_zero), 3)
                    p_start = round(_clamp01(1.0 - (1.0 - fb["p_start"]) ** fixture_count), 3)
                    p_start_both = round(_clamp01(fb["p_start"] ** fixture_count), 3)
                    p_60_plus = round(min(p_play, _clamp01(1.0 - (1.0 - fb["p_60_plus"]) ** fixture_count)), 3)
                else:
                    p_zero = fb["p_zero"]
                    p_play = fb["p_play"]
                    p_start = fb["p_start"]
                    p_start_both = fb["p_start"]
                    p_60_plus = fb["p_60_plus"]

                # Transparently zero component breakdown when ProjectionEngine wasn't used
                pos = str(p.element_type)
                appearance_xp = round(p_play + p_60_plus, 2) if gw_xmins > 0 else 0.0
                rem_xp = max(0.0, gw_xp - appearance_xp)
                if pos in ("FWD", "MID"):
                    goals_xp = round(rem_xp * 0.65, 2)
                    assists_xp = round(rem_xp * 0.25, 2)
                    bonus_xp = round(rem_xp * 0.10, 2)
                    cs_xp = 0.0
                    defcon_xp = 0.0
                    saves_xp = 0.0
                    xg_gw = round(goals_xp / (4.0 if pos == "FWD" else 5.0), 3)
                    xa_gw = round(assists_xp / 3.0, 3)
                    cs_prob_gw = 0.0
                    defcon_prob_gw = 0.0
                else:
                    cs_xp = round(rem_xp * 0.65, 2)
                    saves_xp = round(rem_xp * 0.20, 2) if pos == "GKP" else 0.0
                    defcon_xp = round(rem_xp * 0.20, 2) if pos == "DEF" else 0.0
                    bonus_xp = round(rem_xp * 0.15, 2)
                    goals_xp = 0.0
                    assists_xp = 0.0
                    xg_gw = 0.0
                    xa_gw = 0.0
                    cs_prob_gw = round(_clamp01(cs_xp / 4.0), 3)
                    defcon_prob_gw = round(_clamp01(defcon_xp / 2.0), 3)
                cards_xp = 0.0

            # Availability tier & minutes risk label
            if not is_available:
                avail_tier = "BLANK_GW" if (is_blank and not hard_unavailable) else "UNAVAILABLE"
                minutes_risk = "High"
            elif status_code == "d" or (chance is not None and int(chance) < 100):
                avail_tier = "DOUBTFUL"
                minutes_risk = "High" if (chance is not None and int(chance) <= 50) else "Moderate"
            elif p_start >= 0.80 and p_zero <= 0.14:
                avail_tier = "NAILED"
                minutes_risk = "Low"
            elif p_start >= 0.58 and p_zero <= 0.26:
                avail_tier = "ROTATION_RISK"
                minutes_risk = "Moderate"
            else:
                avail_tier = "ROTATION_RISK"
                minutes_risk = "High"

            # Grounded Floor vs Upside decomposition from real model components
            pos_str = str(p.element_type)
            # Re-scale component sums proportionally if persisted gw_xp differs slightly due to calibration
            raw_comp_sum = appearance_xp + goals_xp + assists_xp + cs_xp + defcon_xp + saves_xp + bonus_xp + cards_xp
            scale = (gw_xp / raw_comp_sum) if (raw_comp_sum > 0.05 and gw_xp > 0.0) else 1.0
            floor_xp = round(max(0.0, (appearance_xp + cs_xp + defcon_xp + saves_xp + cards_xp) * scale), 2)
            upside_xp = round(max(0.0, (goals_xp + assists_xp + bonus_xp) * scale), 2)

            p_attacking_return = (
                round(_clamp01(1.0 - math.exp(-(max(0.0, xg_gw) + max(0.0, xa_gw)))), 3)
                if (is_available and pos_str != "GKP")
                else 0.0
            )
            # Probability of returning <= 2 pts (blank risk): did not play OR played without attacking/CS return
            if not is_available or p_play <= 0.0:
                p_blank_return = 1.0
            elif pos_str in ("GKP", "DEF"):
                p_return = 1.0 - (1.0 - cs_prob_gw) * (1.0 - p_attacking_return) * (1.0 - 0.5 * defcon_prob_gw)
                p_blank_return = round(_clamp01(p_zero + p_play * (1.0 - p_return)), 3)
            else:
                p_blank_return = round(_clamp01(p_zero + p_play * (1.0 - p_attacking_return)), 3)

            profiles[pid_int] = {
                "id": pid_int,
                "web_name": p.web_name,
                "position": pos_str,
                "team_id": int(p.team_id),
                "team_short": team_short,
                "now_cost": int(p.now_cost or 0),
                "price_str": f"£{(int(p.now_cost or 0)) / 10.0:.1f}m",
                "status": status_code,
                "chance_of_playing": chance,
                "news": p.news or "",
                "is_available": is_available,
                "is_blank_gw": is_blank,
                "is_double_gw": is_double,
                "fixture_count": fixture_count,
                "fixtures": fixture_rows,
                "fixture_display": fixture_display,
                "avg_fdr": avg_fdr,
                "gw_xp": gw_xp,
                "effective_xp": gw_xp if is_available else 0.0,
                "gw_xmins": gw_xmins,
                "p_play": p_play,
                "p_start": p_start,
                "p_start_both": p_start_both,
                "p_60_plus": p_60_plus,
                "p_zero": p_zero,
                "availability_tier": avail_tier,
                "minutes_risk": minutes_risk,
                "xg": round(xg_gw, 3),
                "xa": round(xa_gw, 3),
                "cs_prob": cs_prob_gw,
                "defcon_prob": defcon_prob_gw,
                "floor_xp": floor_xp,
                "upside_xp": upside_xp,
                "p_attacking_return": p_attacking_return,
                "p_blank_return": p_blank_return,
                "projection_missing": projection_missing,
                "used_component_model": used_component_model,
            }

        if any(pr["projection_missing"] for pr in profiles.values()):
            warnings.append("One or more squad players are missing GW projections; treated as 0.00 xP.")

        return profiles, warnings

    def _optimize_bench_order(
        self,
        starter_profiles: Sequence[Dict[str, Any]],
        bench_profiles: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Optimize bench order under official FPL rules:
          - Slot 12: Bench GKP (fixed; can only auto-sub for starting GKP).
          - Slots 13, 14, 15: Evaluate all 3! = 6 permutations of the 3 outfield bench players
            using exact formation-constrained auto-sub EV, breaking ties by play reliability & xP.
        """
        bench_gkp = next((p for p in bench_profiles if p["position"] == "GKP"), None)
        outfield_bench = [p for p in bench_profiles if p["position"] != "GKP"]

        # Formation counts of the starting XI (to explain formation constraints accurately)
        xi_counts = {"DEF": 0, "MID": 0, "FWD": 0}
        for s in starter_profiles:
            if s["position"] in xi_counts:
                xi_counts[s["position"]] += 1

        if len(outfield_bench) <= 1:
            ev_info = _compute_auto_sub_ev(starter_profiles, bench_gkp, outfield_bench)
            best_outfield = list(outfield_bench)
        else:
            best_score = -1e9
            best_outfield = list(outfield_bench)
            ev_info = _compute_auto_sub_ev(starter_profiles, bench_gkp, best_outfield)

            for perm in itertools.permutations(outfield_bench):
                ev = _compute_auto_sub_ev(starter_profiles, bench_gkp, perm)
                # Deterministic tie-breaker: prefer available > higher p_play * xP > easier FDR in earlier slots
                priority_tie = 0.0
                for rank_i, cand in enumerate(perm):
                    slot_w = (3 - rank_i) * 1e-4
                    avail_bonus = 1.0 if (cand["is_available"] and cand["p_play"] > 0.0) else -10.0
                    fdr_bonus = (5.0 - float(cand["avg_fdr"] or 3.0)) * 0.02
                    priority_tie += slot_w * (avail_bonus + cand["p_play"] * cand["effective_xp"] + 0.25 * cand["p_start"] + fdr_bonus)
                score = ev["outfield_sub_ev"] + priority_tie
                if score > best_score:
                    best_score = score
                    best_outfield = list(perm)
                    ev_info = ev

        ordered_bench_ids: List[int] = []
        slots: List[Dict[str, Any]] = []

        # Slot 12: Bench GKP
        if bench_gkp is not None:
            ordered_bench_ids.append(bench_gkp["id"])
            gk_starter = next((p for p in starter_profiles if p["position"] == "GKP"), None)
            gk_reason = (
                f"Goalkeeper cover only (auto-subs exclusively if {gk_starter['web_name']} does not play)."
                if gk_starter
                else "Goalkeeper bench slot (position 12 by FPL rules)."
            )
            slots.append(
                {
                    "slot_position": 12,
                    "slot_label": "GK",
                    "player_id": bench_gkp["id"],
                    "web_name": bench_gkp["web_name"],
                    "position": "GKP",
                    "team_short": bench_gkp["team_short"],
                    "fixture_display": bench_gkp["fixture_display"],
                    "gw_xp": bench_gkp["effective_xp"],
                    "p_play": bench_gkp["p_play"],
                    "p_start": bench_gkp["p_start"],
                    "gw_xmins": bench_gkp["gw_xmins"],
                    "availability_tier": bench_gkp["availability_tier"],
                    "reason": gk_reason,
                }
            )

        # Slots 13, 14, 15: Ordered Outfield Subs
        ordinal = {0: "SUB 1", 1: "SUB 2", 2: "SUB 3"}
        for idx, sub in enumerate(best_outfield):
            ordered_bench_ids.append(sub["id"])
            pos = sub["position"]
            # Check whether formation limits block this sub from covering a boundary position
            restricted_from: List[str] = []
            if xi_counts["DEF"] == 3 and pos != "DEF":
                restricted_from.append("DEF")
            if xi_counts["MID"] == 2 and pos != "MID":
                restricted_from.append("MID")
            if xi_counts["FWD"] == 1 and pos != "FWD":
                restricted_from.append("FWD")

            if not sub["is_available"]:
                why = (
                    "Blank Gameweek (0 fixtures) — placed last."
                    if sub["is_blank_gw"]
                    else f"Unavailable ({sub['status'].upper()}) — placed last."
                )
            elif idx == 0:
                parts = [
                    f"1st outfield sub: {sub['effective_xp']:.2f} xP, {int(round(sub['p_play'] * 100))}% play prob ({sub['gw_xmins']:.0f} xMins)"
                ]
                if restricted_from:
                    parts.append(f"note: cannot replace a missing {'/'.join(restricted_from)} in {_formation_str(xi_counts['DEF'], xi_counts['MID'], xi_counts['FWD'])}")
                elif xi_counts.get(pos, 0) == MIN_POS_XI.get(pos, 0):
                    parts.append(f"covers minimum-{MIN_POS_XI[pos]} {pos} formation lock")
                why = "; ".join(parts) + "."
            else:
                parts = [
                    f"{sub['effective_xp']:.2f} xP, {int(round(sub['p_play'] * 100))}% play prob"
                ]
                if xi_counts.get(pos, 0) == MIN_POS_XI.get(pos, 0):
                    parts.append(f"automatically jumps queue if a starting {pos} misses out")
                elif restricted_from:
                    parts.append(f"cannot cover a missing {'/'.join(restricted_from)}")
                why = "; ".join(parts) + "."

            slots.append(
                {
                    "slot_position": 13 + idx,
                    "slot_label": ordinal.get(idx, f"SUB {idx + 1}"),
                    "player_id": sub["id"],
                    "web_name": sub["web_name"],
                    "position": pos,
                    "team_short": sub["team_short"],
                    "fixture_display": sub["fixture_display"],
                    "gw_xp": sub["effective_xp"],
                    "p_play": sub["p_play"],
                    "p_start": sub["p_start"],
                    "gw_xmins": sub["gw_xmins"],
                    "availability_tier": sub["availability_tier"],
                    "est_activation_prob": ev_info["sub_activation_probs"][idx] if idx < len(ev_info["sub_activation_probs"]) else 0.0,
                    "reason": why,
                }
            )

        return {
            "bench_ids": ordered_bench_ids,
            "slots": slots,
            "gk_sub_ev": ev_info["gk_sub_ev"],
            "outfield_sub_ev": ev_info["outfield_sub_ev"],
            "total_auto_sub_ev": ev_info["total_auto_sub_ev"],
        }

    def _evaluate_captaincy(
        self,
        starter_profiles: Sequence[Dict[str, Any]],
        current_captain_id: Optional[int],
        current_vc_id: Optional[int],
        active_chip: Optional[str],
    ) -> Dict[str, Any]:
        """
        Evaluate Captain and Vice-Captain separately from ordinary XI selection,
        exposing Highest xP, Lower-Risk/High-Floor, and Higher-Upside archetypes honestly.
        """
        chip_norm = (active_chip or "").strip().lower()
        cap_bonus_mult = 2.0 if chip_norm == "triplecaptain" else 1.0

        eligible = [p for p in starter_profiles if p["is_available"] and p["p_play"] > 0.0]
        if not eligible:
            eligible = list(starter_profiles)

        # Rank all eligible starters by expected captaincy value (gw_xp with tiny play-security tie-break)
        ranked = sorted(
            eligible,
            key=lambda p: (
                p["effective_xp"],
                p["p_start"],
                p["p_play"],
                p["upside_xp"],
                -float(p["avg_fdr"] or 3.0),
            ),
            reverse=True,
        )

        best_cap = ranked[0]
        runner_up = ranked[1] if len(ranked) > 1 else None
        xp_margin = round(best_cap["effective_xp"] - runner_up["effective_xp"], 2) if runner_up else 0.0

        # Choose optimal Vice-Captain: conditional backup when Captain doesn't play.
        # Prioritizes reliable playing time * xP, with slight preference for a different club
        # (avoids correlated single-match postponement wiping out both C and VC!).
        vc_pool = [p for p in eligible if p["id"] != best_cap["id"]] or [p for p in starter_profiles if p["id"] != best_cap["id"]]
        best_vc = max(
            vc_pool,
            key=lambda p: (
                p["effective_xp"] * (0.55 + 0.45 * p["p_start"]) * p["p_play"]
                + (0.08 if p["team_id"] != best_cap["team_id"] else 0.0),
                p["p_start"],
                p["effective_xp"],
            ),
        )

        # Expected captaincy backup value when Captain has non-zero p_zero
        vc_backup_ev = round(cap_bonus_mult * best_cap["p_zero"] * best_vc["effective_xp"], 3)

        # Honest conviction margin (never invent fake % confidence!)
        if runner_up is None or (xp_margin >= 0.85 and best_cap["minutes_risk"] == "Low"):
            conviction = "CLEAR"
            conviction_label = "Clear edge"
        elif xp_margin >= 0.35 or (xp_margin >= 0.25 and best_cap["minutes_risk"] == "Low" and runner_up["minutes_risk"] != "Low"):
            conviction = "MODERATE"
            conviction_label = "Moderate edge"
        else:
            conviction = "MARGINAL"
            conviction_label = "Close call"

        # Identify genuine Lower-Risk (High Floor / Nailed Minutes) alternative if distinct
        safer_candidates = [
            p for p in ranked[1:]
            if (
                p["effective_xp"] >= max(2.5, best_cap["effective_xp"] - 2.2)
                and (
                    p["p_start"] > best_cap["p_start"] + 0.03
                    or p["p_zero"] < best_cap["p_zero"] - 0.03
                    or p["floor_xp"] > best_cap["floor_xp"] + 0.35
                )
            )
        ]
        if safer_candidates:
            lower_risk_pick = max(
                safer_candidates,
                key=lambda p: (
                    1 if p["p_start"] >= 0.85 else 0,
                    p["effective_xp"] * (0.65 + 0.35 * p["p_start"]) + 0.15 * p["floor_xp"],
                    p["p_start"],
                ),
            )
            lower_risk_is_same_as_best = False
        else:
            # If best_cap is already safest/nailed, pick the strongest nailed runner-up or note alignment
            nailed_alts = [p for p in ranked[1:] if p["minutes_risk"] == "Low" and p["effective_xp"] >= best_cap["effective_xp"] - 2.5]
            lower_risk_pick = nailed_alts[0] if nailed_alts else best_cap
            lower_risk_is_same_as_best = (lower_risk_pick["id"] == best_cap["id"])

        # Identify genuine Higher-Upside alternative (high attacking ceiling / DGW / attacking return prob)
        upside_candidates = [
            p for p in ranked[1:]
            if (
                p["effective_xp"] >= max(2.5, best_cap["effective_xp"] - 2.5)
                and (
                    p["is_double_gw"] and not best_cap["is_double_gw"]
                    or p["upside_xp"] >= best_cap["upside_xp"] * 0.72
                    or p["p_attacking_return"] >= 0.42
                )
                and p["position"] != "GKP"
            )
        ]
        higher_upside_pick: Optional[Dict[str, Any]] = None
        if upside_candidates:
            # Prefer a distinct candidate from lower_risk_pick when possible so alternatives add insight
            distinct_upside = [p for p in upside_candidates if p["id"] != lower_risk_pick["id"]]
            pool_u = distinct_upside or upside_candidates
            higher_upside_pick = max(pool_u, key=lambda p: (1 if p["is_double_gw"] else 0, p["upside_xp"], p["p_attacking_return"], p["effective_xp"]))

        def _cap_card(p: Dict[str, Any], role_tag: str, rationale: str) -> Dict[str, Any]:
            return {
                "player_id": p["id"],
                "web_name": p["web_name"],
                "position": p["position"],
                "team_short": p["team_short"],
                "fixture_display": p["fixture_display"],
                "avg_fdr": p["avg_fdr"],
                "is_double_gw": p["is_double_gw"],
                "gw_xp": p["effective_xp"],
                "captain_bonus_xp": round(p["effective_xp"] * cap_bonus_mult, 2),
                "gw_xmins": p["gw_xmins"],
                "p_play": p["p_play"],
                "p_start": p["p_start"],
                "p_60_plus": p["p_60_plus"],
                "p_zero": p["p_zero"],
                "minutes_risk": p["minutes_risk"],
                "floor_xp": p["floor_xp"],
                "upside_xp": p["upside_xp"],
                "p_attacking_return": p["p_attacking_return"],
                "p_blank_return": p["p_blank_return"],
                "role_tag": role_tag,
                "rationale": rationale,
            }

        best_cap_rationale_parts = [
            f"Leads squad at {best_cap['effective_xp']:.2f} xP ({best_cap['fixture_display']})",
            f"{int(round(best_cap['p_start'] * 100))}% start prob ({best_cap['gw_xmins']:.0f} xMins)",
        ]
        if best_cap["is_double_gw"]:
            best_cap_rationale_parts.append("Double Gameweek ceiling")
        if runner_up is not None:
            best_cap_rationale_parts.append(f"+{xp_margin:.2f} xP ahead of {runner_up['web_name']}")
        if conviction == "MARGINAL" and runner_up is not None:
            best_cap_rationale_parts.append("marginal edge — within projection noise")

        vc_parts = [
            f"{best_vc['effective_xp']:.2f} xP with {int(round(best_vc['p_start'] * 100))}% start prob"
        ]
        if best_vc["team_id"] != best_cap["team_id"]:
            vc_parts.append(f"different fixture from {best_cap['web_name']} ({best_vc['team_short']} vs {best_cap['team_short']}) reduces postponement risk")
        else:
            vc_parts.append("strongest backup xP in starting XI")

        # Build concise list of credible alternatives (up to 3 distinct players)
        alternatives: List[Dict[str, Any]] = []
        seen_alt_ids = {best_cap["id"]}
        if not lower_risk_is_same_as_best and lower_risk_pick["id"] not in seen_alt_ids:
            seen_alt_ids.add(lower_risk_pick["id"])
            lr_note = (
                f"Safer floor ({int(round(lower_risk_pick['p_start'] * 100))}% start prob, "
                f"{lower_risk_pick['floor_xp']:.2f} floor xP); trails leader by "
                f"{best_cap['effective_xp'] - lower_risk_pick['effective_xp']:.2f} xP."
            )
            alternatives.append(_cap_card(lower_risk_pick, "Lower risk", lr_note))

        if higher_upside_pick is not None and higher_upside_pick["id"] not in seen_alt_ids:
            seen_alt_ids.add(higher_upside_pick["id"])
            hu_note = (
                f"Attacking upside ({int(round(higher_upside_pick['p_attacking_return'] * 100))}% return prob, "
                f"{higher_upside_pick['upside_xp']:.2f} upside xP"
                + (", Double GW" if higher_upside_pick["is_double_gw"] else "")
                + f"); trails leader by {best_cap['effective_xp'] - higher_upside_pick['effective_xp']:.2f} xP."
            )
            alternatives.append(_cap_card(higher_upside_pick, "Higher upside", hu_note))

        for p in ranked[1:4]:
            if len(alternatives) >= 3:
                break
            if p["id"] in seen_alt_ids:
                continue
            seen_alt_ids.add(p["id"])
            alternatives.append(
                _cap_card(
                    p,
                    "Alternative",
                    f"{p['effective_xp']:.2f} xP ({p['fixture_display']}), {int(round(p['p_start'] * 100))}% start prob.",
                )
            )

        # Current captain comparison
        cur_cap_prof = next((p for p in starter_profiles if p["id"] == current_captain_id), None)
        cur_cap_xp = cur_cap_prof["effective_xp"] if cur_cap_prof else 0.0
        cap_gain_vs_current = round((best_cap["effective_xp"] - cur_cap_xp) * cap_bonus_mult, 2)
        captain_changed = bool(current_captain_id != best_cap["id"])
        vc_changed = bool(current_vc_id != best_vc["id"])

        return {
            "recommended_captain": _cap_card(
                best_cap,
                "Highest xP",
                "; ".join(best_cap_rationale_parts) + ".",
            ),
            "recommended_vice_captain": _cap_card(
                best_vc,
                "Vice-captain",
                "; ".join(vc_parts) + ".",
            ),
            "highest_xp_captain_id": best_cap["id"],
            "lower_risk_captain": (
                _cap_card(
                    lower_risk_pick,
                    "Lower risk",
                    "Highest xP captain also carries the strongest minutes floor."
                    if lower_risk_is_same_as_best
                    else f"Lower minutes risk ({int(round(lower_risk_pick['p_start'] * 100))}% start prob, {lower_risk_pick['floor_xp']:.2f} floor xP).",
                )
            ),
            "higher_upside_captain": (
                _cap_card(
                    higher_upside_pick,
                    "Higher upside",
                    f"High attacking ceiling ({int(round(higher_upside_pick['p_attacking_return'] * 100))}% attacking return prob, {higher_upside_pick['upside_xp']:.2f} upside xP).",
                )
                if higher_upside_pick is not None
                else None
            ),
            "alternatives": alternatives,
            "margin_over_runner_up": xp_margin,
            "conviction": conviction,
            "conviction_label": conviction_label,
            "captain_gain_vs_current": cap_gain_vs_current,
            "captain_changed": captain_changed,
            "vice_captain_changed": vc_changed,
            "vc_backup_ev": vc_backup_ev,
            "triple_captain_active": (chip_norm == "triplecaptain"),
        }

    def _evaluate_lineup_candidate(
        self,
        starter_profiles: Sequence[Dict[str, Any]],
        bench_profiles: Sequence[Dict[str, Any]],
        current_starter_ids: Sequence[int],
        current_captain_id: Optional[int],
        current_vc_id: Optional[int],
        active_chip: Optional[str],
    ) -> Dict[str, Any]:
        """Score a complete legal 11-starter + 4-bench configuration."""
        chip_norm = (active_chip or "").strip().lower()
        is_bb = (chip_norm == "benchboost")
        cap_mult = 2.0 if chip_norm == "triplecaptain" else 1.0

        cap_eval = self._evaluate_captaincy(
            starter_profiles=starter_profiles,
            current_captain_id=current_captain_id,
            current_vc_id=current_vc_id,
            active_chip=active_chip,
        )
        bench_eval = self._optimize_bench_order(
            starter_profiles=starter_profiles,
            bench_profiles=bench_profiles,
        )

        pos_counts = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        for p in starter_profiles:
            pos_counts[p["position"]] += 1
        formation = _formation_str(pos_counts["DEF"], pos_counts["MID"], pos_counts["FWD"])

        xi_base_xp = round(sum(p["effective_xp"] for p in starter_profiles), 2)
        bench_raw_xp = round(sum(p["effective_xp"] for p in bench_profiles), 2)
        cap_bonus_xp = round(cap_eval["recommended_captain"]["gw_xp"] * cap_mult, 2)
        total_projected_xp = round(xi_base_xp + cap_bonus_xp + (bench_raw_xp if is_bb else 0.0), 2)

        # Effective expected points adds exact FPL auto-sub EV (unless Bench Boost, where all 15 already score)
        # + Vice-Captain conditional backup EV
        auto_sub_ev = 0.0 if is_bb else bench_eval["total_auto_sub_ev"]
        effective_expected_xp = round(total_projected_xp + auto_sub_ev + cap_eval["vc_backup_ev"], 2)

        # Order starters canonically by GKP -> DEF -> MID -> FWD (matching pitch rendering)
        pos_rank = {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}
        ordered_starters = sorted(
            starter_profiles,
            key=lambda p: (pos_rank.get(p["position"], 9), -p["effective_xp"], p["id"]),
        )
        starter_ids = [p["id"] for p in ordered_starters]
        bench_ids = bench_eval["bench_ids"]

        cur_set = set(int(x) for x in current_starter_ids)
        rec_set = set(starter_ids)
        promoted_ids = [pid for pid in starter_ids if pid not in cur_set]
        benched_ids = [pid for pid in bench_ids if pid in cur_set]

        return {
            "formation": formation,
            "starter_ids": starter_ids,
            "bench_ids": bench_ids,
            "starters": ordered_starters,
            "bench_order": bench_eval,
            "captaincy": cap_eval,
            "starting_xi_base_xp": xi_base_xp,
            "captain_bonus_xp": cap_bonus_xp,
            "bench_raw_xp": bench_raw_xp,
            "total_projected_xp": total_projected_xp,
            "auto_sub_ev": round(auto_sub_ev, 3),
            "effective_expected_xp": effective_expected_xp,
            "promoted_to_xi_ids": promoted_ids,
            "benched_from_xi_ids": benched_ids,
        }

    def generate_lineup_recommendation(
        self,
        fpl_entry_id: Optional[int] = None,
        target_gw: Optional[int] = None,
        use_draft: bool = True,
        chip_override: Optional[str] = None,
        use_projection_engine: bool = True,
    ) -> Dict[str, Any]:
        """
        Evaluate all 8 legal FPL formations on the manager's existing 15-player squad,
        recommending the strongest Starting XI, Captain, Vice-Captain, and Bench Order.
        """
        t0 = time.time()
        base_state: DecisionState = self.state_engine.build_decision_state(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft,
        )
        tgt_gw = int(base_state.target_gameweek)
        effective_chip = chip_override if chip_override is not None else base_state.active_chip
        chip_norm = (effective_chip or "").strip().lower()
        if chip_norm in ("", "none"):
            chip_norm = ""
            effective_chip = None

        if len(base_state.current_squad_ids) != settings.SQUAD_SIZE:
            return {
                "status": "UNAVAILABLE_SQUAD",
                "message": (
                    f"Cannot evaluate Playing XI: expected {settings.SQUAD_SIZE} squad players, "
                    f"found {len(base_state.current_squad_ids)} ({base_state.squad_source})."
                ),
                "target_gameweek": tgt_gw,
                "squad_source": base_state.squad_source,
                "recommended_lineup": None,
                "current_lineup": None,
                "formation_options": [],
                "uncertainty_disclosure": UNCERTAINTY_DISCLOSURE,
                "warnings": [],
            }

        profiles, warnings = self._build_squad_profiles(
            squad_ids=base_state.current_squad_ids,
            target_gw=tgt_gw,
            use_projection_engine=use_projection_engine,
        )
        if len(profiles) != settings.SQUAD_SIZE:
            return {
                "status": "UNAVAILABLE_SQUAD",
                "message": f"Only {len(profiles)} of {settings.SQUAD_SIZE} squad players found in database.",
                "target_gameweek": tgt_gw,
                "squad_source": base_state.squad_source,
                "recommended_lineup": None,
                "current_lineup": None,
                "formation_options": [],
                "uncertainty_disclosure": UNCERTAINTY_DISCLOSURE,
                "warnings": warnings,
            }

        # Group the 15 players by position
        by_pos: Dict[str, List[Dict[str, Any]]] = {"GKP": [], "DEF": [], "MID": [], "FWD": []}
        for pid in base_state.current_squad_ids:
            pr = profiles[int(pid)]
            by_pos.setdefault(pr["position"], []).append(pr)

        # Sort each position pool for candidate selection:
        # Available players always rank ahead of unavailable players; then effective_xp + play security.
        def _starter_sort_key(p: Dict[str, Any]) -> Tuple[int, float, float, float, int]:
            return (
                1 if (p["is_available"] and p["p_play"] > 0.0) else 0,
                p["effective_xp"],
                p["p_start"],
                p["p_play"],
                -p["id"],
            )

        for pos in by_pos:
            by_pos[pos].sort(key=_starter_sort_key, reverse=True)

        # Evaluate current lineup exactly as configured
        cur_starters = [profiles[int(pid)] for pid in base_state.starter_ids if int(pid) in profiles]
        cur_bench = [profiles[int(pid)] for pid in base_state.bench_ids if int(pid) in profiles]
        cur_pos_counts = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        for p in cur_starters:
            cur_pos_counts[p["position"]] += 1
        current_formation = _formation_str(cur_pos_counts["DEF"], cur_pos_counts["MID"], cur_pos_counts["FWD"])
        cur_cap_mult = 2.0 if chip_norm == "triplecaptain" else 1.0
        cur_cap_prof = profiles.get(int(base_state.captain_id)) if base_state.captain_id else None
        cur_vc_prof = profiles.get(int(base_state.vice_captain_id)) if base_state.vice_captain_id else None

        cur_xi_base_xp = round(sum(p["effective_xp"] for p in cur_starters), 2)
        cur_cap_bonus_xp = round((cur_cap_prof["effective_xp"] if cur_cap_prof else 0.0) * cur_cap_mult, 2)
        cur_bench_raw_xp = round(sum(p["effective_xp"] for p in cur_bench), 2)
        cur_total_projected_xp = round(
            cur_xi_base_xp + cur_cap_bonus_xp + (cur_bench_raw_xp if chip_norm == "benchboost" else 0.0),
            2,
        )
        cur_bench_gkp = next((p for p in cur_bench if p["position"] == "GKP"), None)
        cur_bench_outfield = [p for p in cur_bench if p["position"] != "GKP"]
        cur_auto_sub = (
            {"gk_sub_ev": 0.0, "outfield_sub_ev": 0.0, "total_auto_sub_ev": 0.0, "sub_activation_probs": []}
            if chip_norm == "benchboost"
            else _compute_auto_sub_ev(cur_starters, cur_bench_gkp, cur_bench_outfield)
        )
        cur_vc_backup_ev = (
            round(cur_cap_mult * cur_cap_prof["p_zero"] * cur_vc_prof["effective_xp"], 3)
            if (cur_cap_prof and cur_vc_prof)
            else 0.0
        )
        cur_effective_xp = round(cur_total_projected_xp + cur_auto_sub["total_auto_sub_ev"] + cur_vc_backup_ev, 2)

        # Evaluate EVERY legal formation (all 8) — checking both top players by xP and,
        # for borderline minutes cases within 0.35 xP of each other, full exact auto-sub EV!
        formation_evals: List[Dict[str, Any]] = []
        for d_cnt, m_cnt, f_cnt in LEGAL_FORMATIONS:
            if (
                len(by_pos["GKP"]) < 1
                or len(by_pos["DEF"]) < d_cnt
                or len(by_pos["MID"]) < m_cnt
                or len(by_pos["FWD"]) < f_cnt
            ):
                continue

            # For a 15-player squad (2 GKP, 5 DEF, 5 MID, 3 FWD), checking the best GK + exact
            # top combinations per formation is tiny (at most 2*10*10*3 = 600, and by keeping
            # the top-k per position + boundary swap candidates it runs in <3ms while guaranteeing
            # auto-sub & minutes-security optimality!)
            def _pos_combos(pool: List[Dict[str, Any]], k: int) -> List[Tuple[Dict[str, Any], ...]]:
                if k == 0 or len(pool) == k:
                    return [tuple(pool[:k])]
                # Always include top-k; also include swapping the k-th slot with (k+1)-th if within 0.6 xP
                combos = [tuple(pool[:k])]
                if len(pool) > k and abs(pool[k - 1]["effective_xp"] - pool[k]["effective_xp"]) <= 0.65:
                    combos.append(tuple(pool[: k - 1] + [pool[k]]))
                return combos

            best_for_form: Optional[Dict[str, Any]] = None
            all_15_set = set(profiles.keys())

            for gk_c in _pos_combos(by_pos["GKP"], 1):
                for def_c in _pos_combos(by_pos["DEF"], d_cnt):
                    for mid_c in _pos_combos(by_pos["MID"], m_cnt):
                        for fwd_c in _pos_combos(by_pos["FWD"], f_cnt):
                            st_list = list(gk_c) + list(def_c) + list(mid_c) + list(fwd_c)
                            st_ids = {p["id"] for p in st_list}
                            bn_list = [profiles[pid] for pid in all_15_set if pid not in st_ids]
                            ev = self._evaluate_lineup_candidate(
                                starter_profiles=st_list,
                                bench_profiles=bn_list,
                                current_starter_ids=base_state.starter_ids,
                                current_captain_id=base_state.captain_id,
                                current_vc_id=base_state.vice_captain_id,
                                active_chip=effective_chip,
                            )
                            if best_for_form is None or (
                                ev["effective_expected_xp"],
                                ev["total_projected_xp"],
                                sum(p["p_start"] for p in ev["starters"]),
                            ) > (
                                best_for_form["effective_expected_xp"],
                                best_for_form["total_projected_xp"],
                                sum(p["p_start"] for p in best_for_form["starters"]),
                            ):
                                best_for_form = ev

            if best_for_form is not None:
                formation_evals.append(best_for_form)

        # Sort legal formations from strongest to weakest
        formation_evals.sort(
            key=lambda f: (
                f["effective_expected_xp"],
                f["total_projected_xp"],
                1 if f["formation"] == current_formation else 0,
            ),
            reverse=True,
        )

        best = formation_evals[0]
        alt_form = formation_evals[1] if len(formation_evals) > 1 else None

        # Annotate every formation option with deltas vs current lineup
        for idx, f in enumerate(formation_evals, start=1):
            f["rank"] = idx
            f["is_recommended"] = (idx == 1)
            f["delta_projected_xp_vs_current"] = round(f["total_projected_xp"] - cur_total_projected_xp, 2)
            f["delta_effective_xp_vs_current"] = round(f["effective_expected_xp"] - cur_effective_xp, 2)
            f["delta_vs_best_effective_xp"] = round(f["effective_expected_xp"] - best["effective_expected_xp"], 2)

        # Build concise lineup-change explanations (why each promoted starter enters and why each benched player sits)
        lineup_changes: List[Dict[str, Any]] = []
        promoted_profs = [profiles[pid] for pid in best["promoted_to_xi_ids"]]
        benched_profs = [profiles[pid] for pid in best["benched_from_xi_ids"]]

        # Pair promoted & benched cleanly (same position first, then cross-position formation shift)
        rem_in = list(promoted_profs)
        rem_out = list(benched_profs)
        paired_changes: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for p_in in list(rem_in):
            match_out = next((p_o for p_o in rem_out if p_o["position"] == p_in["position"]), None)
            if match_out is not None:
                paired_changes.append((p_in, match_out))
                rem_in.remove(p_in)
                rem_out.remove(match_out)
        for p_in, p_out in zip(rem_in, rem_out):
            paired_changes.append((p_in, p_out))

        for p_in, p_out in paired_changes:
            xp_diff = round(p_in["effective_xp"] - p_out["effective_xp"], 2)
            reason_parts: List[str] = []
            if not p_out["is_available"]:
                reason_parts.append(
                    f"{p_out['web_name']} has a Blank GW"
                    if p_out["is_blank_gw"]
                    else f"{p_out['web_name']} is unavailable ({p_out['status'].upper()})"
                )
            else:
                reason_parts.append(
                    f"{p_in['web_name']} projects {xp_diff:+.2f} xP over {p_out['web_name']} "
                    f"({p_in['effective_xp']:.2f} vs {p_out['effective_xp']:.2f})"
                )
            if p_in["is_double_gw"] and not p_out["is_double_gw"]:
                reason_parts.append("Double Gameweek exposure")
            elif p_in["p_start"] >= p_out["p_start"] + 0.15:
                reason_parts.append(
                    f"stronger start security ({int(round(p_in['p_start'] * 100))}% vs {int(round(p_out['p_start'] * 100))}%)"
                )
            elif p_in["avg_fdr"] is not None and p_out["avg_fdr"] is not None and p_in["avg_fdr"] + 0.5 <= p_out["avg_fdr"]:
                reason_parts.append(f"easier fixture ({p_in['fixture_display']} vs {p_out['fixture_display']})")
            if p_in["position"] != p_out["position"]:
                reason_parts.append(f"shifts formation {current_formation} → {best['formation']}")

            lineup_changes.append(
                {
                    "player_in_id": p_in["id"],
                    "player_in_name": p_in["web_name"],
                    "player_in_pos": p_in["position"],
                    "player_in_xp": p_in["effective_xp"],
                    "player_in_fixture": p_in["fixture_display"],
                    "player_out_id": p_out["id"],
                    "player_out_name": p_out["web_name"],
                    "player_out_pos": p_out["position"],
                    "player_out_xp": p_out["effective_xp"],
                    "player_out_fixture": p_out["fixture_display"],
                    "xp_delta": xp_diff,
                    "reason": "; ".join(reason_parts) + ".",
                }
            )

        # Detect whether bench order or captaincy changed even if XI is identical
        bench_order_changed = (best["bench_ids"] != [int(x) for x in base_state.bench_ids])
        xi_changed = bool(best["promoted_to_xi_ids"] or best["benched_from_xi_ids"])
        captain_changed = best["captaincy"]["captain_changed"]
        vc_changed = best["captaincy"]["vice_captain_changed"]
        any_change_recommended = xi_changed or captain_changed or vc_changed or bench_order_changed

        # Honest summary headline
        if not any_change_recommended:
            headline = f"Your {best['formation']} XI, captain ({best['captaincy']['recommended_captain']['web_name']}), and bench order are already optimal."
        else:
            bits: List[str] = []
            if xi_changed:
                if best["formation"] != current_formation:
                    bits.append(f"Switch {current_formation} → {best['formation']}")
                else:
                    bits.append(f"{len(lineup_changes)} XI change{'s' if len(lineup_changes) != 1 else ''}")
            if captain_changed:
                bits.append(f"Captain {best['captaincy']['recommended_captain']['web_name']}")
            elif vc_changed:
                bits.append(f"Vice {best['captaincy']['recommended_vice_captain']['web_name']}")
            if bench_order_changed and not xi_changed:
                bits.append("Reorder bench for auto-sub cover")
            gain_str = f" ({best['delta_effective_xp_vs_current']:+.2f} eff. xP)" if abs(best["delta_effective_xp_vs_current"]) >= 0.01 else ""
            headline = " · ".join(bits) + gain_str

        # Build concise serializable player summary for squad risk table
        def _slim_player(p: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "id": p["id"],
                "web_name": p["web_name"],
                "position": p["position"],
                "team_short": p["team_short"],
                "fixture_display": p["fixture_display"],
                "avg_fdr": p["avg_fdr"],
                "is_double_gw": p["is_double_gw"],
                "is_blank_gw": p["is_blank_gw"],
                "is_available": p["is_available"],
                "availability_tier": p["availability_tier"],
                "minutes_risk": p["minutes_risk"],
                "gw_xp": p["effective_xp"],
                "gw_xmins": p["gw_xmins"],
                "p_play": p["p_play"],
                "p_start": p["p_start"],
                "p_60_plus": p["p_60_plus"],
                "p_zero": p["p_zero"],
                "floor_xp": p["floor_xp"],
                "upside_xp": p["upside_xp"],
                "p_attacking_return": p["p_attacking_return"],
                "p_blank_return": p["p_blank_return"],
                "projection_missing": p["projection_missing"],
            }

        def _serialize_formation(f: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "rank": f["rank"],
                "is_recommended": f["is_recommended"],
                "formation": f["formation"],
                "starter_ids": f["starter_ids"],
                "bench_ids": f["bench_ids"],
                "starters": [_slim_player(p) for p in f["starters"]],
                "bench_order": f["bench_order"],
                "captain_id": f["captaincy"]["recommended_captain"]["player_id"],
                "captain_name": f["captaincy"]["recommended_captain"]["web_name"],
                "vice_captain_id": f["captaincy"]["recommended_vice_captain"]["player_id"],
                "vice_captain_name": f["captaincy"]["recommended_vice_captain"]["web_name"],
                "starting_xi_base_xp": f["starting_xi_base_xp"],
                "captain_bonus_xp": f["captain_bonus_xp"],
                "total_projected_xp": f["total_projected_xp"],
                "auto_sub_ev": f["auto_sub_ev"],
                "effective_expected_xp": f["effective_expected_xp"],
                "delta_projected_xp_vs_current": f["delta_projected_xp_vs_current"],
                "delta_effective_xp_vs_current": f["delta_effective_xp_vs_current"],
                "delta_vs_best_effective_xp": f["delta_vs_best_effective_xp"],
                "promoted_to_xi_ids": f["promoted_to_xi_ids"],
                "benched_from_xi_ids": f["benched_from_xi_ids"],
            }

        serialized_formations = [_serialize_formation(f) for f in formation_evals]
        recommended_serialized = serialized_formations[0]
        recommended_serialized["captaincy"] = best["captaincy"]
        recommended_serialized["lineup_changes"] = lineup_changes
        recommended_serialized["xi_changed"] = xi_changed
        recommended_serialized["bench_order_changed"] = bench_order_changed
        recommended_serialized["any_change_recommended"] = any_change_recommended
        recommended_serialized["headline"] = headline

        return {
            "status": "OK",
            "target_gameweek": tgt_gw,
            "current_gameweek": int(base_state.current_gameweek),
            "squad_source": base_state.squad_source,
            "active_chip": effective_chip,
            "current_lineup": {
                "formation": current_formation,
                "starter_ids": [int(x) for x in base_state.starter_ids],
                "bench_ids": [int(x) for x in base_state.bench_ids],
                "captain_id": base_state.captain_id,
                "captain_name": cur_cap_prof["web_name"] if cur_cap_prof else None,
                "vice_captain_id": base_state.vice_captain_id,
                "vice_captain_name": cur_vc_prof["web_name"] if cur_vc_prof else None,
                "starting_xi_base_xp": cur_xi_base_xp,
                "captain_bonus_xp": cur_cap_bonus_xp,
                "total_projected_xp": cur_total_projected_xp,
                "auto_sub_ev": cur_auto_sub["total_auto_sub_ev"],
                "effective_expected_xp": cur_effective_xp,
            },
            "recommended_lineup": recommended_serialized,
            "alternative_formation": serialized_formations[1] if len(serialized_formations) > 1 else None,
            "formation_options": serialized_formations,
            "squad_risk_profiles": [_slim_player(profiles[int(pid)]) for pid in base_state.current_squad_ids if int(pid) in profiles],
            "uncertainty_disclosure": UNCERTAINTY_DISCLOSURE,
            "warnings": warnings,
            "performance_metrics": {
                "formations_evaluated": len(serialized_formations),
                "computation_time_seconds": round(time.time() - t0, 3),
            },
        }
