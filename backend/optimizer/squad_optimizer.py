import itertools
import math
import logging
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from ortools.linear_solver import pywraplp

from backend.config import settings
from backend.models import Player, Team, Fixture, PlayerProjection, PlayerFixturePrediction, PredictionRun, ElementType

logger = logging.getLogger("squad_optimizer")
logging.basicConfig(level=logging.INFO)

DEFAULT_SOLVER_TIME_LIMIT_SECONDS = 15.0
DEFAULT_MODEST_BENCH_LAMBDA = 0.08
DEFAULT_LONG_TERM_BENCH_LAMBDA = 0.10
DEFAULT_BALANCED_BENCH_LAMBDA = 0.15  # Nominal scale factor (1.0x unscaled FPL auto-sub probabilities at default)
DEFAULT_BALANCED_BENCH_COVER_MODE = "soft"  # 'soft' | 'hard' | 'none'
DEFAULT_BALANCED_BENCH_COVER_XMINS = 50.0
DEFAULT_BALANCED_BENCH_COVER_P_START = 0.50
DEFAULT_BALANCED_BENCH_SOFT_PENALTY = 0.85
# Lexicographic Stage 2 cost tie-break for STRONG_XI_DUMP_BENCH:
# - Units: expected FPL points (xP) per £0.1m (1 integer-tenth unit of now_cost).
# - At 1e-6 xP per £0.1m, even a full £10.0m (100 tenths) difference equals 1e-4 xP,
#   so cost can NEVER outweigh any meaningful expected auto-sub utility gain while
#   cleanly preferring cheaper players among equal-utility benches.
STRONG_XI_STAGE2_COST_TIEBREAK_PER_TENTH = 1e-6
STRONG_XI_STAGE2_CASCADE_MISS_RATE = 0.12

ACTIVE_UI_STRATEGIES = [
    "CURRENT_GW_ONLY",
    "CURRENT_GW_PLUS_3",
    "LONG_TERM",
    "STRONG_XI_DUMP_BENCH",
    "BALANCED_BENCH",
]


def _estimate_play_probs_from_xmins(xmins: float) -> Dict[str, float]:
    """Smooth, monotonic fallback mapping from projected xMins to (p_play, p_start, p_60_plus, p_zero)."""
    xm = max(0.0, min(90.0, float(xmins or 0.0)))
    if xm <= 0.0:
        return {"p_play": 0.0, "p_start": 0.0, "p_60_plus": 0.0, "p_zero": 1.0}
    p_play = min(0.96, max(0.10, xm / 55.0))
    p_start = min(0.95, max(0.0, (xm - 10.0) / 72.0))
    p_60_plus = min(p_play, min(0.93, max(0.0, (xm - 18.0) / 68.0)))
    p_zero = max(0.0, min(1.0, 1.0 - p_play))
    return {
        "p_play": round(p_play, 3),
        "p_start": round(p_start, 3),
        "p_60_plus": round(p_60_plus, 3),
        "p_zero": round(p_zero, 3),
    }


def _poisson_binomial_tail_probs(miss_probs: List[float]) -> Dict[str, float]:
    """
    Exact Poisson-Binomial distribution for K = number of missing starters out of `miss_probs`.
    Returns P(K==1), P(K==2), P(K>=1), P(K>=2), P(K>=3).
    """
    dist = [1.0]
    for q_raw in miss_probs:
        q = max(0.0, min(1.0, float(q_raw)))
        nxt = [0.0] * (len(dist) + 1)
        for k, prob in enumerate(dist):
            nxt[k] += prob * (1.0 - q)
            nxt[k + 1] += prob * q
        dist = nxt
    p1 = dist[1] if len(dist) > 1 else 0.0
    p2 = dist[2] if len(dist) > 2 else 0.0
    ge1 = sum(dist[1:]) if len(dist) > 1 else 0.0
    ge2 = sum(dist[2:]) if len(dist) > 2 else 0.0
    ge3 = sum(dist[3:]) if len(dist) > 3 else 0.0
    return {"p1": p1, "p2": p2, "ge1": ge1, "ge2": ge2, "ge3": ge3}


def _effective_sub_ev_xp(gw_xp: float, p_play: float) -> float:
    """
    Expected bench-player contribution conditional on being selected by the FPL auto-sub waterfall,
    matching `_compute_auto_sub_ev` (`p_play * (effective_xp / max(0.05, p_play))`).
    """
    pp = max(0.0, min(1.0, float(p_play or 0.0)))
    if pp <= 0.0:
        return 0.0
    xp = max(0.0, float(gw_xp or 0.0))
    return xp * min(1.0, pp / 0.05)


def _compute_static_xi_slot_activation_probs(
    starters_xi: List[Any],
    horizon_gws: List[int],
    player_probs_by_gw: Dict[int, Dict[int, Dict[str, float]]],
    cascade_miss_rate: float = STRONG_XI_STAGE2_CASCADE_MISS_RATE,
) -> Dict[int, Dict[str, Any]]:
    """
    Compute exact formation-constrained FPL automatic-substitution activation probabilities
    for a fixed Stage-1 Starting XI across every gameweek in `horizon_gws`.

    For each gameweek g:
      - `gk`: exact P(starting GKP plays 0 minutes) = p_zero(gk_starter, g).
      - For each outfield position pos in {DEF, MID, FWD} and ordered bench slot in {sub1, sub2, sub3}:
          * Accounts for exact 1-missing-starter and 2-missing-starter events derived from the
            Stage-1 outfield starters' p_zero probabilities in GW g.
          * Enforces legal FPL formation limits (>=3 DEF, >=2 MID, >=1 FWD; <=5 DEF, <=5 MID, <=3 FWD),
            distinguishing positions that are legally eligible vs strictly required when a starting
            position sits at its formation minimum.
          * Incorporates >=3-missing-starter Poisson-Binomial tail probability and waterfall cascade
            (`cascade_miss_rate`) when an earlier substitute also fails to appear.
          * Preserves strict slot ordering: alpha(sub1, pos) >= alpha(sub2, pos) >= alpha(sub3, pos) >= 0.
    """
    gk_starter = next((p for p in starters_xi if p.element_type == "GKP"), None)
    outfield_starters = [p for p in starters_xi if p.element_type != "GKP"]
    base_cnt = {"DEF": 0, "MID": 0, "FWD": 0}
    for p in outfield_starters:
        if p.element_type in base_cnt:
            base_cnt[p.element_type] += 1

    min_lim = {"DEF": 3, "MID": 2, "FWD": 1}
    max_lim = {"DEF": 5, "MID": 5, "FWD": 3}

    def _legal_single(miss_pos: str, sub_pos: str) -> bool:
        trial = dict(base_cnt)
        trial[miss_pos] -= 1
        trial[sub_pos] += 1
        return all(min_lim[k] <= trial[k] <= max_lim[k] for k in min_lim)

    def _legal_pair_any(m1: str, m2: str, sub_pos: str) -> bool:
        trial = dict(base_cnt)
        trial[m1] -= 1
        trial[m2] -= 1
        trial[sub_pos] += 1
        deficit = sum(max(0, min_lim[k] - trial[k]) for k in min_lim)
        return trial[sub_pos] <= max_lim[sub_pos] and deficit <= 1

    q_casc = max(0.0, min(0.5, float(cascade_miss_rate)))
    slot_probs_by_gw: Dict[int, Dict[str, Any]] = {}

    for g in horizon_gws:
        q_gk = (
            max(0.0, min(1.0, float(player_probs_by_gw.get(gk_starter.id, {}).get(g, {}).get("p_zero", 0.0))))
            if gk_starter is not None
            else 0.0
        )
        qs = [
            max(0.0, min(1.0, float(player_probs_by_gw.get(p.id, {}).get(g, {}).get("p_zero", 0.0))))
            for p in outfield_starters
        ]
        ps = [1.0 - q for q in qs]
        n_out = len(outfield_starters)

        p1_leg = {"DEF": 0.0, "MID": 0.0, "FWD": 0.0}
        p1_req = {"DEF": 0.0, "MID": 0.0, "FWD": 0.0}
        p2_leg = {"DEF": 0.0, "MID": 0.0, "FWD": 0.0}

        for i in range(n_out):
            prob1 = qs[i]
            for r in range(n_out):
                if r != i:
                    prob1 *= ps[r]
            if prob1 <= 0.0:
                continue
            mp = outfield_starters[i].element_type
            leg_positions = [pos for pos in ("DEF", "MID", "FWD") if _legal_single(mp, pos)]
            for pos in leg_positions:
                p1_leg[pos] += prob1
                if len(leg_positions) == 1:
                    p1_req[pos] += prob1

        for i in range(n_out):
            for j in range(i + 1, n_out):
                prob2 = qs[i] * qs[j]
                for r in range(n_out):
                    if r != i and r != j:
                        prob2 *= ps[r]
                if prob2 <= 0.0:
                    continue
                m1 = outfield_starters[i].element_type
                m2 = outfield_starters[j].element_type
                for pos in ("DEF", "MID", "FWD"):
                    if _legal_pair_any(m1, m2, pos):
                        p2_leg[pos] += prob2

        p_ge3 = _poisson_binomial_tail_probs(qs)["ge3"]
        gw_entry: Dict[str, Any] = {"gk": round(q_gk, 6)}
        for pos in ("DEF", "MID", "FWD"):
            f3 = 1.0 if base_cnt[pos] < max_lim[pos] else (base_cnt[pos] / max(1, n_out))
            a1 = min(1.0, p1_leg[pos] + p2_leg[pos] + p_ge3 * f3)
            a2 = min(a1, p2_leg[pos] + p_ge3 * f3 + q_casc * p1_leg[pos] + 0.50 * p1_req[pos])
            a3 = min(a2, p_ge3 * f3 + q_casc * p2_leg[pos] + (q_casc ** 2) * p1_leg[pos] + 0.20 * p1_req[pos])
            gw_entry[pos] = {
                "sub1": round(a1, 6),
                "sub2": round(a2, 6),
                "sub3": round(a3, 6),
            }
        slot_probs_by_gw[g] = gw_entry

    return slot_probs_by_gw


def _solver_status_name(status_code: int) -> str:
    mapping = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
        pywraplp.Solver.ABNORMAL: "ABNORMAL",
        pywraplp.Solver.NOT_SOLVED: "TIMEOUT_OR_NOT_SOLVED",
    }
    return mapping.get(status_code, f"UNKNOWN({status_code})")


class SquadOptimizer:
    def __init__(self, db: Session):
        self.db = db

    def solve_squad_selection(
        self,
        mode: str = "CURRENT_GW_PLUS_3",
        current_gw: int = 1,
        total_budget: int = settings.TOTAL_BUDGET,
        max_players_per_team: int = settings.MAX_PLAYERS_PER_TEAM,
        projection_source: str = "internal",
        weights: Optional[List[float]] = None,
        banned_player_ids: Optional[List[int]] = None,
        locked_player_ids: Optional[List[int]] = None,
        is_bench_boost: bool = False,
        time_limit_seconds: float = DEFAULT_SOLVER_TIME_LIMIT_SECONDS,
        balanced_bench_lambda: float = DEFAULT_BALANCED_BENCH_LAMBDA,
        balanced_bench_cover_mode: str = DEFAULT_BALANCED_BENCH_COVER_MODE,
        balanced_bench_cover_xmins: float = DEFAULT_BALANCED_BENCH_COVER_XMINS,
        balanced_bench_cover_p_start: float = DEFAULT_BALANCED_BENCH_COVER_P_START,
        balanced_bench_soft_penalty: float = DEFAULT_BALANCED_BENCH_SOFT_PENALTY,
        modest_bench_lambda: float = DEFAULT_MODEST_BENCH_LAMBDA,
        player_play_probs: Optional[Dict[int, Dict[str, float]]] = None,
    ) -> Dict[str, Any]:
        """
        Phase 3D — Strategy-Aligned Two-Stage Lexicographic MILP Squad Optimizer.

        Stage 1 (Primary Objective):
        - Effective GW starter weights match declared `horizon_weights` exactly (no hidden `fut_mean` double-blending).
        - Captaincy maximizes GW0 expected points consistently with post-solve captain assignment.
        - Strategy-specific bench valuation:
          * CURRENT_GW_ONLY / STRONG_XI_DUMP_BENCH: 0.0 bench weight in Stage 1.
          * CURRENT_GW_PLUS_3: modest playing-weighted bench contribution.
          * LONG_TERM: declared 7-GW weights + 0.10 playing-weighted bench contribution.
          * BALANCED_BENCH: auto-sub coverage objective + soft (or hard) playing & formation-legality cover terms.
        - Bench Boost Mode: maximizes all 15 players + captain bonus.

        Stage 2 (Secondary Objective, locking Stage-1 Starting XI + Captain optimum Z1*):
        - STRONG_XI_DUMP_BENCH: maximizes genuine expected FPL automatic-substitution bench utility
          across the full horizon (`sum_g w_g * [alpha_g(GK)*xP_eff(p,g)*bgk_p + sum_{k=1..3} alpha_g(sub_k,pos_p)*xP_eff(p,g)*bs_k_p]`),
          derived from Stage-1 Starting XI p_zero probabilities and legal formation rules, with a tiny
          lexicographic cost tie-break (-1e-6 xP per £0.1m) that only breaks ties among equally useful benches.
        - All other zero-bench Stage-1 modes: maximizes strategy-appropriate bench utility with epsilon xMins tie-breaker.
        """
        banned_player_ids = banned_player_ids or []
        locked_player_ids = locked_player_ids or []

        # Determine horizon GWs and weights based on optimization mode
        if mode in ["NEXT_GW", "CURRENT_GW_ONLY", "MODE_1"]:
            horizon_gws = [current_gw]
            gw_weights = [1.0]
        elif mode in ["SHORT_TERM", "MODE_2"]:
            horizon_gws = [current_gw + k for k in range(2) if (current_gw + k) <= 38]
            gw_weights = [0.65, 0.35][:len(horizon_gws)]
        elif mode in ["LONG_TERM", "MODE_4"]:
            horizon_gws = [current_gw + k for k in range(7) if (current_gw + k) <= 38]
            gw_weights = [0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05][:len(horizon_gws)]
        elif mode in ["STRONG_XI_DUMP_BENCH"]:
            horizon_gws = [current_gw + k for k in range(4) if (current_gw + k) <= 38]
            gw_weights = [0.70, 0.15, 0.10, 0.05][:len(horizon_gws)]
        elif mode in ["BALANCED_BENCH"]:
            horizon_gws = [current_gw + k for k in range(4) if (current_gw + k) <= 38]
            gw_weights = [0.45, 0.25, 0.15, 0.15][:len(horizon_gws)]
        elif mode in ["MEDIUM_TERM", "CURRENT_GW_PLUS_3", "MODE_3"]:
            horizon_gws = [current_gw + k for k in range(4) if (current_gw + k) <= 38]
            gw_weights = [0.55, 0.20, 0.15, 0.10][:len(horizon_gws)]
        else:
            horizon_gws = [current_gw + k for k in range(4) if (current_gw + k) <= 38]
            gw_weights = [0.55, 0.20, 0.15, 0.10][:len(horizon_gws)]

        if not horizon_gws:
            horizon_gws = [current_gw]

        custom_weights_applied = False
        if weights is not None:
            if not isinstance(weights, (list, tuple)) or len(weights) == 0:
                raise ValueError("weights must be a non-empty list of non-negative finite numbers.")
            parsed_weights: List[float] = []
            for w in weights:
                try:
                    wf = float(w)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid weight value: {w!r}") from exc
                if not math.isfinite(wf) or wf < 0.0:
                    raise ValueError(f"weights must be non-negative finite numbers, got {w!r}")
                parsed_weights.append(wf)
            if sum(parsed_weights) <= 0.0:
                raise ValueError("weights must have a strictly positive sum.")
            horizon_gws = [current_gw + k for k in range(len(parsed_weights)) if (current_gw + k) <= 38]
            if not horizon_gws:
                horizon_gws = [current_gw]
            gw_weights = parsed_weights[:len(horizon_gws)]
            if sum(gw_weights) <= 0.0:
                raise ValueError("Active horizon weights must have a strictly positive sum.")
            custom_weights_applied = True

        # Normalize weights to sum to 1.0
        w_sum = sum(gw_weights)
        gw_weights = [round(w / w_sum, 4) for w in gw_weights]

        if time_limit_seconds is None or not math.isfinite(float(time_limit_seconds)) or float(time_limit_seconds) <= 0.0:
            raise ValueError("time_limit_seconds must be a positive finite number.")
        time_limit_seconds = float(time_limit_seconds)
        total_limit_ms = max(2, int(time_limit_seconds * 1000))
        stage1_limit_ms = max(1, int(total_limit_ms * 0.7))
        stage2_limit_ms = max(1, total_limit_ms - stage1_limit_ms)

        logger.info(
            f"Configuring SquadOptimizer for mode={mode} | horizon_gws={horizon_gws} | "
            f"weights={gw_weights} | custom_weights={custom_weights_applied} | "
            f"time_limit_s={time_limit_seconds}"
        )

        players = self.db.query(Player).all()
        teams = self.db.query(Team).all()

        # Fetch projections for horizon
        projections = self.db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id.in_(horizon_gws),
            PlayerProjection.source == projection_source
        ).all()

        player_gw_xp: Dict[int, Dict[int, float]] = {p.id: {} for p in players}
        player_gw_xmins: Dict[int, Dict[int, float]] = {p.id: {} for p in players}
        player_gw0_xmins: Dict[int, float] = {p.id: 0.0 for p in players}
        for proj in projections:
            if proj.player_id in player_gw_xp:
                player_gw_xp[proj.player_id][proj.gameweek_id] = float(proj.expected_points or 0.0)
                player_gw_xmins[proj.player_id][proj.gameweek_id] = float(proj.expected_minutes or 0.0)
                if proj.gameweek_id == current_gw:
                    player_gw0_xmins[proj.player_id] = float(proj.expected_minutes or 0.0)

        # Load real persisted fixture-level appearance probabilities strictly from a
        # finalized run anchored at current_gw covering the target horizon (never silently
        # reusing stale earlier-GW runs such as GW15 when optimizing GW18).
        pfp_by_player_gw: Dict[tuple, List[Any]] = {}
        probability_run_id: Optional[str] = None
        pfp_used_count = 0
        pfp_fallback_count = 0
        if player_play_probs is None:
            latest_run = (
                self.db.query(PredictionRun)
                .filter(
                    PredictionRun.is_finalized == True,  # noqa: E712
                    PredictionRun.anchor_gw == int(current_gw),
                    PredictionRun.end_gw >= max(horizon_gws),
                )
                .order_by(PredictionRun.created_at_utc.desc())
                .first()
            )
            if latest_run is not None:
                probability_run_id = latest_run.run_id
                pfp_rows = (
                    self.db.query(PlayerFixturePrediction)
                    .filter(
                        PlayerFixturePrediction.run_id == latest_run.run_id,
                        PlayerFixturePrediction.gameweek_id.in_(horizon_gws),
                    )
                    .all()
                )
                for pf in pfp_rows:
                    pfp_by_player_gw.setdefault((int(pf.player_id), int(pf.gameweek_id)), []).append(pf)

        player_weighted_xp: Dict[int, float] = {}
        player_gw0_xp: Dict[int, float] = {}
        player_future_xp: Dict[int, float] = {}
        player_stage1_starter_coeff: Dict[int, float] = {}
        player_stage1_bench_coeff: Dict[int, float] = {}
        player_stage1_cap_coeff: Dict[int, float] = {}
        player_bench_cover_score: Dict[int, float] = {}
        player_is_playable_cover: Dict[int, int] = {}
        player_probs_resolved: Dict[int, Dict[str, float]] = {}
        player_probs_by_gw: Dict[int, Dict[int, Dict[str, float]]] = {}
        player_horizon_p_zero: Dict[int, float] = {}

        is_next_gw_mode = mode in ["NEXT_GW", "CURRENT_GW_ONLY", "MODE_1"]
        is_strong_xi_mode = mode in ["STRONG_XI_DUMP_BENCH"]
        is_balanced_bench_mode = mode in ["BALANCED_BENCH"]
        is_long_term_mode = mode in ["LONG_TERM", "MODE_4"]

        if balanced_bench_cover_mode not in ("soft", "hard", "none"):
            raise ValueError(f"Invalid balanced_bench_cover_mode={balanced_bench_cover_mode!r}")

        def _resolve_gw_probs(pid: int, gw: int) -> Dict[str, float]:
            nonlocal pfp_used_count, pfp_fallback_count
            xm_g = player_gw_xmins[pid].get(gw, 0.0)
            if player_play_probs and pid in player_play_probs:
                pp = player_play_probs[pid]
                p_zero = max(0.0, min(1.0, float(pp.get("p_zero", 1.0))))
                p_play = max(0.0, min(1.0, float(pp.get("p_play", 1.0 - p_zero))))
                p_start = max(0.0, min(1.0, float(pp.get("p_start", 0.0))))
                p_60 = max(0.0, min(1.0, float(pp.get("p_60_plus", 0.0))))
                return {"p_play": p_play, "p_start": p_start, "p_60_plus": p_60, "p_zero": p_zero}
            if xm_g <= 0.0:
                return {"p_play": 0.0, "p_start": 0.0, "p_60_plus": 0.0, "p_zero": 1.0}
            rows = pfp_by_player_gw.get((pid, gw), [])
            if rows:
                # Aggregate across fixtures in the GW: for a DGW, player plays if they play >=1 fixture.
                non_bgw_rows = [r for r in rows if int(r.fixture_id or 0) != 0]
                if non_bgw_rows:
                    pfp_xm_sum = sum(float(r.expected_minutes or 0.0) for r in non_bgw_rows)
                    # Strict current-GW alignment guard (matches current PlayerProjection minutes)
                    if abs(pfp_xm_sum - xm_g) <= 2.5:
                        p_zero = 1.0
                        no_start = 1.0
                        no_60 = 1.0
                        for r in non_bgw_rows:
                            pz = max(0.0, min(1.0, float(r.p_zero if r.p_zero is not None else 1.0)))
                            ps = max(0.0, min(1.0, float(r.p_start if r.p_start is not None else 0.0)))
                            p60 = max(0.0, min(1.0, float(r.p_60_plus if r.p_60_plus is not None else 0.0)))
                            p_zero *= pz
                            no_start *= (1.0 - ps)
                            no_60 *= (1.0 - p60)
                        pfp_used_count += 1
                        return {
                            "p_play": round(1.0 - p_zero, 4),
                            "p_start": round(1.0 - no_start, 4),
                            "p_60_plus": round(1.0 - no_60, 4),
                            "p_zero": round(p_zero, 4),
                        }
            # Transparent current-data fallback when no fresh current-GW PFP exists
            pfp_fallback_count += 1
            if xm_g > 90.0:
                p_half = _estimate_play_probs_from_xmins(xm_g / 2.0)
                p_zero = round(p_half["p_zero"] ** 2, 4)
                return {
                    "p_play": round(1.0 - p_zero, 4),
                    "p_start": round(1.0 - (1.0 - p_half["p_start"]) ** 2, 4),
                    "p_60_plus": round(1.0 - (1.0 - p_half["p_60_plus"]) ** 2, 4),
                    "p_zero": p_zero,
                }
            return _estimate_play_probs_from_xmins(xm_g)

        for p in players:
            pid = p.id
            gw0_xp = player_gw_xp[pid].get(current_gw, 0.0)
            player_gw0_xp[pid] = gw0_xp

            weighted = 0.0
            h_p_zero = 0.0
            player_probs_by_gw[pid] = {}
            for idx, gw in enumerate(horizon_gws):
                xp_val = player_gw_xp[pid].get(gw, 0.0)
                weighted += xp_val * gw_weights[idx]
                g_probs = _resolve_gw_probs(pid, gw)
                player_probs_by_gw[pid][gw] = g_probs
                h_p_zero += g_probs["p_zero"] * gw_weights[idx]

            w_xp = round(weighted, 4)
            player_weighted_xp[pid] = w_xp
            player_horizon_p_zero[pid] = round(max(0.0, min(1.0, h_p_zero)), 4)

            if len(horizon_gws) > 1:
                future_gws = horizon_gws[1:]
                fut_mean = sum(player_gw_xp[pid].get(g, 0.0) for g in future_gws) / len(future_gws)
            else:
                fut_mean = gw0_xp
            player_future_xp[pid] = round(fut_mean, 3)

            xm0 = player_gw0_xmins.get(pid, 0.0)
            probs = player_probs_by_gw[pid].get(current_gw) or _estimate_play_probs_from_xmins(xm0)
            player_probs_resolved[pid] = probs

            # Auto-sub coverage utility (kept for non-balanced diagnostics; BALANCED_BENCH uses exact slot activation)
            cover_score = probs["p_play"] * (0.50 * gw0_xp + 0.50 * w_xp) * (0.50 + 0.50 * probs["p_60_plus"])
            player_bench_cover_score[pid] = round(cover_score, 4)
            player_is_playable_cover[pid] = (
                1
                if (xm0 >= balanced_bench_cover_xmins and probs["p_start"] >= balanced_bench_cover_p_start)
                else 0
            )

            # Exact effective GW weights: declared horizon_weights == Stage-1 starter weights (no fut_mean double-blending)
            # Captaincy maximizes GW0 xP consistently with FPL per-GW captain selection
            player_stage1_starter_coeff[pid] = w_xp
            player_stage1_cap_coeff[pid] = round(gw0_xp, 4)

            if custom_weights_applied:
                player_stage1_bench_coeff[pid] = (
                    0.0
                    if (len(gw_weights) == 1 or gw_weights[0] >= 0.999)
                    else round(modest_bench_lambda * probs["p_play"] * w_xp, 4)
                )
            elif is_next_gw_mode or is_strong_xi_mode:
                player_stage1_bench_coeff[pid] = 0.0
            elif is_balanced_bench_mode:
                # Marker > 0 so joint Stage-1 slot-ordered auto-sub EV solve handles bench slots directly
                player_stage1_bench_coeff[pid] = round(w_xp, 4)
            elif is_long_term_mode:
                player_stage1_bench_coeff[pid] = round(DEFAULT_LONG_TERM_BENCH_LAMBDA * probs["p_play"] * w_xp, 4)
            else:
                # CURRENT_GW_PLUS_3 / MEDIUM_TERM / SHORT_TERM: modest playing-weighted bench contribution
                player_stage1_bench_coeff[pid] = round(float(modest_bench_lambda) * probs["p_play"] * w_xp, 4)

        from backend.ingestion.current_state import CurrentGameStateManager
        state_mgr = CurrentGameStateManager(self.db)

        # Precompute eligibility once and derive exact pool-level slot activation probabilities for BALANCED_BENCH
        eligible_ids = set()
        for p in players:
            elig_info = state_mgr.evaluate_player_eligibility(p)
            if elig_info["is_optimizer_eligible"] or p.id in locked_player_ids:
                if p.id not in banned_player_ids:
                    eligible_ids.add(p.id)

        balanced_slot_probs: Dict[str, float] = {"gk": 0.0, "sub1": 0.0, "sub2": 0.0, "sub3": 0.0}
        balanced_slot_probs_by_gw: Dict[int, Dict[str, float]] = {}
        player_is_playable_squad: Dict[int, int] = {}
        player_is_playable_gw: Dict[int, Dict[int, int]] = {}
        if is_balanced_bench_mode and not is_bench_boost:
            elig_players = [p for p in players if p.id in eligible_ids]
            lambda_scale = (
                float(balanced_bench_lambda) / float(DEFAULT_BALANCED_BENCH_LAMBDA)
                if DEFAULT_BALANCED_BENCH_LAMBDA > 0
                else 1.0
            )
            # Wave 2 (R-07): Gameweek-aware playability — a player NEVER counts as playable
            # cover in a gameweek where they are blanking or lack credible starting probability,
            # even if their 4-GW average minutes are high.
            for p in players:
                pid = p.id
                per_gw_flags: Dict[int, int] = {}
                for g in horizon_gws:
                    xm_g = player_gw_xmins[pid].get(g, 0.0)
                    ps_g = player_probs_by_gw[pid][g]["p_start"]
                    per_gw_flags[g] = (
                        1
                        if (xm_g >= balanced_bench_cover_xmins and ps_g >= balanced_bench_cover_p_start)
                        else 0
                    )
                player_is_playable_gw[pid] = per_gw_flags
                # Strict squad-wide playability requires playable availability in every horizon GW
                player_is_playable_squad[pid] = (
                    1 if (horizon_gws and all(per_gw_flags[g] == 1 for g in horizon_gws)) else 0
                )

            # Compute exact per-gameweek slot activation probabilities (Bench GK + Sub 1/2/3)
            for g in horizon_gws:
                playing_gks_g = sorted(
                    [p for p in elig_players if p.element_type == "GKP" and player_gw_xp[p.id].get(g, 0.0) > 0.0],
                    key=lambda p: player_gw_xp[p.id].get(g, 0.0),
                    reverse=True,
                )
                q_gk_g = player_probs_by_gw[playing_gks_g[0].id][g]["p_zero"] if playing_gks_g else 0.0

                def_g = sorted([p for p in elig_players if p.element_type == "DEF"], key=lambda p: player_gw_xp[p.id].get(g, 0.0), reverse=True)
                mid_g = sorted([p for p in elig_players if p.element_type == "MID"], key=lambda p: player_gw_xp[p.id].get(g, 0.0), reverse=True)
                fwd_g = sorted([p for p in elig_players if p.element_type == "FWD"], key=lambda p: player_gw_xp[p.id].get(g, 0.0), reverse=True)
                core_out_g = def_g[:3] + mid_g[:2] + fwd_g[:1]
                core_ids_g = {p.id for p in core_out_g}
                rem_out_g = sorted(
                    [p for p in (def_g[3:5] + mid_g[2:5] + fwd_g[1:3]) if p.id not in core_ids_g],
                    key=lambda p: player_gw_xp[p.id].get(g, 0.0),
                    reverse=True,
                )[:4]
                out_q_g = [player_probs_by_gw[p.id][g]["p_zero"] for p in (core_out_g + rem_out_g)]
                pb_g = _poisson_binomial_tail_probs(out_q_g)

                balanced_slot_probs_by_gw[g] = {
                    "gk": round(min(1.0, q_gk_g * lambda_scale), 4),
                    "sub1": round(min(1.0, pb_g["ge1"] * lambda_scale), 4),
                    "sub2": round(min(1.0, (pb_g["ge2"] + 0.12 * pb_g["p1"]) * lambda_scale), 4),
                    "sub3": round(min(1.0, (pb_g["ge3"] + 0.05 * pb_g["p2"]) * lambda_scale), 4),
                }
            balanced_slot_probs = dict(balanced_slot_probs_by_gw.get(current_gw, balanced_slot_probs))

        # -------------------------------------------------------------
        # STAGE 1: PRIMARY OBJECTIVE MILP (STARTING XI OPTIMIZATION)
        # -------------------------------------------------------------
        solver1 = pywraplp.Solver.CreateSolver('CBC')
        if not solver1: solver1 = pywraplp.Solver.CreateSolver('SCIP')
        if not solver1: raise RuntimeError("OR-Tools CBC/SCIP solver unavailable.")

        x1 = {p.id: solver1.BoolVar(f"x1_{p.id}") for p in players}
        s1 = {p.id: solver1.BoolVar(f"s1_{p.id}") for p in players}
        b1 = {p.id: solver1.BoolVar(f"b1_{p.id}") for p in players}
        c1 = {p.id: solver1.BoolVar(f"c1_{p.id}") for p in players}
        v1 = {p.id: solver1.BoolVar(f"v1_{p.id}") for p in players}

        # Multi-GW independent Starting XI + Captain + Ordered Bench slots for BALANCED_BENCH:
        # For every gameweek g in horizon_gws, jointly choose legal XI_g subset S (11 starters, legal formation),
        # Captain_g in XI_g, and mutually-exclusive ordered bench slots (GK, Sub 1, Sub 2, Sub 3).
        use_ordered_bench_slots = bool(is_balanced_bench_mode and not is_bench_boost)
        bgk1: Dict[int, Any] = {}
        bs1_slot: Dict[int, Any] = {}
        bs2_slot: Dict[int, Any] = {}
        bs3_slot: Dict[int, Any] = {}
        s_gw: Dict[tuple, Any] = {}
        c_gw: Dict[tuple, Any] = {}
        bgk_gw: Dict[tuple, Any] = {}
        bs1_gw: Dict[tuple, Any] = {}
        bs2_gw: Dict[tuple, Any] = {}
        bs3_gw: Dict[tuple, Any] = {}
        if use_ordered_bench_slots:
            for p in players:
                if p.element_type == "GKP":
                    bgk1[p.id] = solver1.BoolVar(f"bgk1_{p.id}")
                    bgk_gw[(p.id, current_gw)] = bgk1[p.id]
                else:
                    bs1_slot[p.id] = solver1.BoolVar(f"bs1_{p.id}")
                    bs2_slot[p.id] = solver1.BoolVar(f"bs2_{p.id}")
                    bs3_slot[p.id] = solver1.BoolVar(f"bs3_{p.id}")
                    bs1_gw[(p.id, current_gw)] = bs1_slot[p.id]
                    bs2_gw[(p.id, current_gw)] = bs2_slot[p.id]
                    bs3_gw[(p.id, current_gw)] = bs3_slot[p.id]
                s_gw[(p.id, current_gw)] = s1[p.id]
                c_gw[(p.id, current_gw)] = c1[p.id]

            # Independent per-gameweek XI, Captain & Ordered Bench variables for future GWs in horizon
            elig_pool_for_gw = [p for p in players if p.id in eligible_ids]
            for g in horizon_gws:
                if g == current_gw:
                    continue
                for p in elig_pool_for_gw:
                    s_gw[(p.id, g)] = solver1.BoolVar(f"s_{p.id}_{g}")
                    c_gw[(p.id, g)] = solver1.BoolVar(f"c_{p.id}_{g}")
                    if p.element_type == "GKP":
                        bgk_gw[(p.id, g)] = solver1.BoolVar(f"bgk_{p.id}_{g}")
                        solver1.Add(x1[p.id] == s_gw[(p.id, g)] + bgk_gw[(p.id, g)])
                    else:
                        bs1_gw[(p.id, g)] = solver1.BoolVar(f"bs1_{p.id}_{g}")
                        bs2_gw[(p.id, g)] = solver1.BoolVar(f"bs2_{p.id}_{g}")
                        bs3_gw[(p.id, g)] = solver1.BoolVar(f"bs3_{p.id}_{g}")
                        solver1.Add(
                            x1[p.id] == s_gw[(p.id, g)] + bs1_gw[(p.id, g)] + bs2_gw[(p.id, g)] + bs3_gw[(p.id, g)]
                        )
                    solver1.Add(c_gw[(p.id, g)] <= s_gw[(p.id, g)])

                solver1.Add(solver1.Sum(s_gw[(p.id, g)] for p in elig_pool_for_gw) == 11)
                solver1.Add(solver1.Sum(c_gw[(p.id, g)] for p in elig_pool_for_gw) == 1)
                solver1.Add(solver1.Sum(bgk_gw[(p.id, g)] for p in elig_pool_for_gw if p.element_type == "GKP") == 1)
                solver1.Add(solver1.Sum(bs1_gw[(p.id, g)] for p in elig_pool_for_gw if p.element_type != "GKP") == 1)
                solver1.Add(solver1.Sum(bs2_gw[(p.id, g)] for p in elig_pool_for_gw if p.element_type != "GKP") == 1)
                solver1.Add(solver1.Sum(bs3_gw[(p.id, g)] for p in elig_pool_for_gw if p.element_type != "GKP") == 1)
                for pos, (min_start, max_start) in settings.STARTING_FORMATION_LIMITS.items():
                    pos_elig = [p for p in elig_pool_for_gw if p.element_type == pos]
                    solver1.Add(solver1.Sum(s_gw[(p.id, g)] for p in pos_elig) >= min_start)
                    solver1.Add(solver1.Sum(s_gw[(p.id, g)] for p in pos_elig) <= max_start)

        for p in players:
            if p.id not in eligible_ids and p.id not in locked_player_ids:
                solver1.Add(x1[p.id] == 0)

            solver1.Add(x1[p.id] == s1[p.id] + b1[p.id])
            if use_ordered_bench_slots:
                if p.element_type == "GKP":
                    solver1.Add(b1[p.id] == bgk1[p.id])
                else:
                    solver1.Add(b1[p.id] == bs1_slot[p.id] + bs2_slot[p.id] + bs3_slot[p.id])
            solver1.Add(c1[p.id] <= s1[p.id])
            solver1.Add(v1[p.id] <= s1[p.id])
            solver1.Add(c1[p.id] + v1[p.id] <= 1)

        if use_ordered_bench_slots:
            solver1.Add(solver1.Sum(bgk1.values()) == 1)
            solver1.Add(solver1.Sum(bs1_slot.values()) == 1)
            solver1.Add(solver1.Sum(bs2_slot.values()) == 1)
            solver1.Add(solver1.Sum(bs3_slot.values()) == 1)

        for pid in banned_player_ids:
            if pid in x1: solver1.Add(x1[pid] == 0)
        for pid in locked_player_ids:
            if pid in x1: solver1.Add(x1[pid] == 1)

        solver1.Add(solver1.Sum([x1[p.id] for p in players]) == settings.SQUAD_SIZE)
        solver1.Add(solver1.Sum([s1[p.id] for p in players]) == 11)
        solver1.Add(solver1.Sum([b1[p.id] for p in players]) == 4)
        solver1.Add(solver1.Sum([c1[p.id] for p in players]) == 1)
        solver1.Add(solver1.Sum([v1[p.id] for p in players]) == 1)

        solver1.Add(solver1.Sum([p.now_cost * x1[p.id] for p in players]) <= total_budget)

        for pos, count in settings.POSITION_COUNTS.items():
            pos_players = [p for p in players if p.element_type == pos]
            solver1.Add(solver1.Sum([x1[p.id] for p in pos_players]) == count)

        for pos, (min_start, max_start) in settings.STARTING_FORMATION_LIMITS.items():
            pos_players = [p for p in players if p.element_type == pos]
            solver1.Add(solver1.Sum([s1[p.id] for p in pos_players]) >= min_start)
            solver1.Add(solver1.Sum([s1[p.id] for p in pos_players]) <= max_start)

        for team in teams:
            t_players = [p for p in players if p.team_id == team.id]
            solver1.Add(solver1.Sum([x1[p.id] for p in t_players]) <= max_players_per_team)

        # BALANCED_BENCH playing-cover & formation-legality cover terms (soft or hard; soft guarantees feasibility)
        use_bal_cover = bool(
            is_balanced_bench_mode
            and not is_bench_boost
            and balanced_bench_cover_mode in ("soft", "hard")
        )
        weighted_slacks1: List[tuple] = []
        if use_bal_cover:
            outfield_players = [p for p in players if p.element_type != "GKP"]
            def_players = [p for p in players if p.element_type == "DEF"]
            mid_players = [p for p in players if p.element_type == "MID"]
            fwd_players = [p for p in players if p.element_type == "FWD"]

            if balanced_bench_cover_mode == "hard":
                solver1.Add(solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in outfield_players]) >= 2)
                solver1.Add(
                    solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in def_players])
                    + solver1.Sum([s1[p.id] for p in def_players])
                    >= 4
                )
                solver1.Add(
                    solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in mid_players])
                    + solver1.Sum([s1[p.id] for p in mid_players])
                    >= 3
                )
                solver1.Add(
                    solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in fwd_players])
                    + solver1.Sum([s1[p.id] for p in fwd_players])
                    >= 2
                )
            else:
                # Wave 2 (R-07): Gameweek-aware playable depth & genuine FPL auto-sub formation legality.
                # For every gameweek g in horizon_gws:
                #   1) Playable depth uses per-GW playability (blanking/unavailable players in GW g score 0).
                #   2) Formation cover uses the FULL bench (b_gw = x1 - s_gw, i.e., Sub 1/2/3), matching
                #      official FPL auto-sub rules (e.g., a 1-FWD formation only needs >=1 playable FWD
                #      anywhere on the bench; it does NOT force a 2nd FWD into Sub 1/Sub 2!).
                if use_ordered_bench_slots:
                    for idx_g, g in enumerate(horizon_gws):
                        w_g = gw_weights[idx_g]
                        sl_depth_g = solver1.NumVar(0.0, float(settings.SQUAD_SIZE), f"sl_depth_{g}")
                        sl_def_g = solver1.NumVar(0.0, 1.0, f"sl_def_{g}")
                        sl_mid_g = solver1.NumVar(0.0, 1.0, f"sl_mid_{g}")
                        sl_fwd_g = solver1.NumVar(0.0, 1.0, f"sl_fwd_{g}")
                        weighted_slacks1.extend([
                            (sl_depth_g, w_g),
                            (sl_def_g, w_g),
                            (sl_mid_g, w_g),
                            (sl_fwd_g, w_g),
                        ])

                        solver1.Add(
                            solver1.Sum([player_is_playable_gw[p.id][g] * x1[p.id] for p in players])
                            + sl_depth_g
                            >= settings.SQUAD_SIZE
                        )
                        # Minimum legal FPL formation cover per GW: DEF >= 3 -> need >=4 (XI + playable bench DEF),
                        # MID >= 2 -> need >=3, FWD >= 1 -> need >=2 across FULL bench (Sub 1/2/3)
                        solver1.Add(
                            solver1.Sum([
                                s_gw[(p.id, g)] + player_is_playable_gw[p.id][g] * (x1[p.id] - s_gw[(p.id, g)])
                                for p in def_players if (p.id, g) in s_gw
                            ]) + sl_def_g >= 4
                        )
                        solver1.Add(
                            solver1.Sum([
                                s_gw[(p.id, g)] + player_is_playable_gw[p.id][g] * (x1[p.id] - s_gw[(p.id, g)])
                                for p in mid_players if (p.id, g) in s_gw
                            ]) + sl_mid_g >= 3
                        )
                        solver1.Add(
                            solver1.Sum([
                                s_gw[(p.id, g)] + player_is_playable_gw[p.id][g] * (x1[p.id] - s_gw[(p.id, g)])
                                for p in fwd_players if (p.id, g) in s_gw
                            ]) + sl_fwd_g >= 2
                        )
                else:
                    sl_depth1 = solver1.NumVar(0.0, float(settings.SQUAD_SIZE), "sl_depth1")
                    sl_def1 = solver1.NumVar(0.0, 1.0, "sl_def1")
                    sl_mid1 = solver1.NumVar(0.0, 1.0, "sl_mid1")
                    sl_fwd1 = solver1.NumVar(0.0, 1.0, "sl_fwd1")
                    weighted_slacks1 = [(sl_depth1, 1.0), (sl_def1, 1.0), (sl_mid1, 1.0), (sl_fwd1, 1.0)]
                    solver1.Add(
                        solver1.Sum([player_is_playable_squad.get(p.id, 0) * x1[p.id] for p in players]) + sl_depth1 >= settings.SQUAD_SIZE
                    )
                    solver1.Add(
                        solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in def_players])
                        + solver1.Sum([s1[p.id] for p in def_players]) + sl_def1 >= 4
                    )
                    solver1.Add(
                        solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in mid_players])
                        + solver1.Sum([s1[p.id] for p in mid_players]) + sl_mid1 >= 3
                    )
                    solver1.Add(
                        solver1.Sum([player_is_playable_cover[p.id] * b1[p.id] for p in fwd_players])
                        + solver1.Sum([s1[p.id] for p in fwd_players]) + sl_fwd1 >= 2
                    )

        # Determine whether Stage 2 lexicographic bench optimization is needed:
        # - Required when Stage 1 has zero bench weight (CURRENT_GW_ONLY, STRONG_XI_DUMP_BENCH, custom 1-GW)
        #   so Stage 2 cleanly optimizes bench slots without sacrificing Stage-1 XI+Captain score.
        # - For joint XI+Bench Stage-1 modes (CURRENT_GW_PLUS_3, BALANCED_BENCH, LONG_TERM, Bench Boost),
        #   Stage 1 already jointly optimizes XI, Bench, Captain, and tiny epsilon tie-breakers in one exact solve.
        needs_stage2 = (not is_bench_boost) and (not use_ordered_bench_slots) and all(
            v <= 0.0 for v in player_stage1_bench_coeff.values()
        )

        obj1 = solver1.Objective()
        if is_bench_boost:
            for p in players:
                obj1.SetCoefficient(x1[p.id], player_stage1_starter_coeff.get(p.id, 0.0))
                obj1.SetCoefficient(c1[p.id], player_stage1_cap_coeff.get(p.id, 0.0))
                obj1.SetCoefficient(v1[p.id], 1e-6 * player_gw0_xp.get(p.id, 0.0))
        elif use_ordered_bench_slots:
            # Multi-GW Balanced Squad Objective:
            # Planned per-GW Starting XI + per-GW Captain + Separate per-GW Auto-Sub Contingency (zero double-counting!)
            for idx_g, g in enumerate(horizon_gws):
                w_g = gw_weights[idx_g]
                sp_g = balanced_slot_probs_by_gw.get(g, balanced_slot_probs)
                for p in players:
                    if (p.id, g) not in s_gw:
                        continue
                    xp_g = player_gw_xp[p.id].get(g, 0.0)
                    xm_tie = 1e-6 * w_g * player_gw_xmins[p.id].get(g, 0.0)
                    obj1.SetCoefficient(s_gw[(p.id, g)], w_g * xp_g)
                    obj1.SetCoefficient(c_gw[(p.id, g)], w_g * xp_g)
                    if p.element_type == "GKP":
                        obj1.SetCoefficient(bgk_gw[(p.id, g)], w_g * sp_g["gk"] * xp_g + xm_tie)
                    else:
                        obj1.SetCoefficient(bs1_gw[(p.id, g)], w_g * sp_g["sub1"] * xp_g + 3.0 * xm_tie)
                        obj1.SetCoefficient(bs2_gw[(p.id, g)], w_g * sp_g["sub2"] * xp_g + 2.0 * xm_tie)
                        obj1.SetCoefficient(bs3_gw[(p.id, g)], w_g * sp_g["sub3"] * xp_g + xm_tie)
            for p in players:
                obj1.SetCoefficient(v1[p.id], 1e-6 * player_gw0_xp.get(p.id, 0.0))
            for sl, sl_w in weighted_slacks1:
                obj1.SetCoefficient(sl, -float(balanced_bench_soft_penalty) * float(sl_w))
        else:
            for p in players:
                obj1.SetCoefficient(s1[p.id], player_stage1_starter_coeff.get(p.id, 0.0))
                b_coeff = player_stage1_bench_coeff.get(p.id, 0.0)
                if b_coeff > 0:
                    # Include tiny epsilon xMins tie-breaker directly in joint Stage 1
                    obj1.SetCoefficient(b1[p.id], b_coeff + 1e-6 * player_gw0_xmins.get(p.id, 0.0))
                obj1.SetCoefficient(c1[p.id], player_stage1_cap_coeff.get(p.id, 0.0))
                obj1.SetCoefficient(v1[p.id], 1e-6 * player_gw0_xp.get(p.id, 0.0))
            for sl, sl_w in weighted_slacks1:
                obj1.SetCoefficient(sl, -float(balanced_bench_soft_penalty) * float(sl_w))

        obj1.SetMaximization()
        solver1.SetTimeLimit(stage1_limit_ms if needs_stage2 else total_limit_ms)
        status1 = solver1.Solve()
        stage1_status = _solver_status_name(status1)
        if status1 == pywraplp.Solver.INFEASIBLE:
            raise RuntimeError(f"Stage 1 Optimization failed with solver status INFEASIBLE (code: {status1}).")
        if status1 not in [pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE]:
            raise RuntimeError(
                f"Stage 1 Optimization failed with solver status {stage1_status} (code: {status1}, "
                f"time_limit_seconds={time_limit_seconds})."
            )

        z1_star = obj1.Value()

        # -------------------------------------------------------------
        # STAGE 2: SECONDARY OBJECTIVE MILP (BENCH OPTIMIZATION)
        # Executed for zero-bench Stage-1 modes (CURRENT_GW_ONLY, STRONG_XI_DUMP_BENCH)
        # to lock Z1* and optimize bench contingency utility with remaining budget.
        # -------------------------------------------------------------
        use_stage2_ordered_bench = bool(needs_stage2 and is_strong_xi_mode)
        bgk2: Dict[int, Any] = {}
        bs1_2: Dict[int, Any] = {}
        bs2_2: Dict[int, Any] = {}
        bs3_2: Dict[int, Any] = {}
        strong_xi_stage2_slot_probs: Optional[Dict[int, Dict[str, Any]]] = None

        if not needs_stage2:
            s2, b2, c2, v2, x2 = s1, b1, c1, v1, x1
            stage2_status = stage1_status
        else:
            solver2 = pywraplp.Solver.CreateSolver('CBC')
            if not solver2: solver2 = pywraplp.Solver.CreateSolver('SCIP')

            x2 = {p.id: solver2.BoolVar(f"x2_{p.id}") for p in players}
            s2 = {p.id: solver2.BoolVar(f"s2_{p.id}") for p in players}
            b2 = {p.id: solver2.BoolVar(f"b2_{p.id}") for p in players}
            c2 = {p.id: solver2.BoolVar(f"c2_{p.id}") for p in players}
            v2 = {p.id: solver2.BoolVar(f"v2_{p.id}") for p in players}

            if use_stage2_ordered_bench:
                stage1_starters = [p for p in players if s1[p.id].solution_value() > 0.5]
                strong_xi_stage2_slot_probs = _compute_static_xi_slot_activation_probs(
                    starters_xi=stage1_starters,
                    horizon_gws=horizon_gws,
                    player_probs_by_gw=player_probs_by_gw,
                )
                for p in players:
                    if p.element_type == "GKP":
                        bgk2[p.id] = solver2.BoolVar(f"bgk2_{p.id}")
                    else:
                        bs1_2[p.id] = solver2.BoolVar(f"bs1_2_{p.id}")
                        bs2_2[p.id] = solver2.BoolVar(f"bs2_2_{p.id}")
                        bs3_2[p.id] = solver2.BoolVar(f"bs3_2_{p.id}")

            for p in players:
                elig_info = state_mgr.evaluate_player_eligibility(p)
                if not elig_info["is_optimizer_eligible"]:
                    if p.id not in locked_player_ids:
                        solver2.Add(x2[p.id] == 0)

                solver2.Add(x2[p.id] == s2[p.id] + b2[p.id])
                if use_stage2_ordered_bench:
                    if p.element_type == "GKP":
                        solver2.Add(b2[p.id] == bgk2[p.id])
                    else:
                        solver2.Add(b2[p.id] == bs1_2[p.id] + bs2_2[p.id] + bs3_2[p.id])
                solver2.Add(c2[p.id] <= s2[p.id])
                solver2.Add(v2[p.id] <= s2[p.id])
                solver2.Add(c2[p.id] + v2[p.id] <= 1)

            if use_stage2_ordered_bench:
                solver2.Add(solver2.Sum(bgk2.values()) == 1)
                solver2.Add(solver2.Sum(bs1_2.values()) == 1)
                solver2.Add(solver2.Sum(bs2_2.values()) == 1)
                solver2.Add(solver2.Sum(bs3_2.values()) == 1)

            for pid in banned_player_ids:
                if pid in x2: solver2.Add(x2[pid] == 0)
            for pid in locked_player_ids:
                if pid in x2: solver2.Add(x2[pid] == 1)

            solver2.Add(solver2.Sum([x2[p.id] for p in players]) == settings.SQUAD_SIZE)
            solver2.Add(solver2.Sum([s2[p.id] for p in players]) == 11)
            solver2.Add(solver2.Sum([b2[p.id] for p in players]) == 4)
            solver2.Add(solver2.Sum([c2[p.id] for p in players]) == 1)
            solver2.Add(solver2.Sum([v2[p.id] for p in players]) == 1)
            solver2.Add(solver2.Sum([p.now_cost * x2[p.id] for p in players]) <= total_budget)

            for pos, count in settings.POSITION_COUNTS.items():
                pos_players = [p for p in players if p.element_type == pos]
                solver2.Add(solver2.Sum([x2[p.id] for p in pos_players]) == count)

            for pos, (min_start, max_start) in settings.STARTING_FORMATION_LIMITS.items():
                pos_players = [p for p in players if p.element_type == pos]
                solver2.Add(solver2.Sum([s2[p.id] for p in pos_players]) >= min_start)
                solver2.Add(solver2.Sum([s2[p.id] for p in pos_players]) <= max_start)

            for team in teams:
                t_players = [p for p in players if p.team_id == team.id]
                solver2.Add(solver2.Sum([x2[p.id] for p in t_players]) <= max_players_per_team)

            # LOCK STAGE 1 OPTIMAL SCORE (exact XI + Captain score preserved lexicographically)
            if use_stage2_ordered_bench:
                z1_xi_cap_star = sum(
                    player_stage1_starter_coeff.get(p.id, 0.0) * s1[p.id].solution_value()
                    + player_stage1_cap_coeff.get(p.id, 0.0) * c1[p.id].solution_value()
                    for p in players
                )
                z1_lock_rhs = z1_xi_cap_star - 1e-5
            else:
                z1_lock_rhs = z1_star - 1e-4

            solver2.Add(solver2.Sum([
                player_stage1_starter_coeff.get(p.id, 0.0) * s2[p.id] +
                player_stage1_cap_coeff.get(p.id, 0.0) * c2[p.id]
                for p in players
            ]) >= z1_lock_rhs)

            # STAGE 2 OBJECTIVE: Strategy-aligned secondary objective
            obj2 = solver2.Objective()
            if use_stage2_ordered_bench and strong_xi_stage2_slot_probs is not None:
                # Expected FPL automatic-substitution bench utility across the weighted horizon (units: xP):
                #   max sum_{g in H} w_g * [
                #       sum_{p in GKP} alpha_g(GK) * xP_sub_eff(p, g) * bgk2_p
                #     + sum_{p not in GKP} sum_{k in {1,2,3}} alpha_g(sub_k, pos_p) * xP_sub_eff(p, g) * bs_{k,2,p}
                #   ] - 1e-6 * sum_p now_cost_p * b2_p
                # Cost tie-break (-1e-6 xP per £0.1m) only breaks ties among equally useful benches
                # without ever sacrificing genuine expected auto-sub points or rewarding raw spend.
                for p in players:
                    gw0_xp_p = player_gw0_xp.get(p.id, 0.0)
                    cost_tie = STRONG_XI_STAGE2_COST_TIEBREAK_PER_TENTH * float(p.now_cost)
                    if p.element_type == "GKP":
                        gk_ev_coeff = sum(
                            gw_weights[idx_g]
                            * strong_xi_stage2_slot_probs[g]["gk"]
                            * _effective_sub_ev_xp(
                                player_gw_xp[p.id].get(g, 0.0),
                                player_probs_by_gw[p.id][g]["p_play"],
                            )
                            for idx_g, g in enumerate(horizon_gws)
                        )
                        obj2.SetCoefficient(bgk2[p.id], gk_ev_coeff - cost_tie)
                    else:
                        pos_key = p.element_type
                        for slot_key, slot_var_map in (("sub1", bs1_2), ("sub2", bs2_2), ("sub3", bs3_2)):
                            slot_ev_coeff = sum(
                                gw_weights[idx_g]
                                * strong_xi_stage2_slot_probs[g][pos_key][slot_key]
                                * _effective_sub_ev_xp(
                                    player_gw_xp[p.id].get(g, 0.0),
                                    player_probs_by_gw[p.id][g]["p_play"],
                                )
                                for idx_g, g in enumerate(horizon_gws)
                            )
                            obj2.SetCoefficient(slot_var_map[p.id], slot_ev_coeff - cost_tie)
                    obj2.SetCoefficient(c2[p.id], 1e-6 * gw0_xp_p)
                    obj2.SetCoefficient(v2[p.id], 5e-7 * gw0_xp_p)
            else:
                for p in players:
                    w_xp = player_weighted_xp.get(p.id, 0.0)
                    gw0_xp_p = player_gw0_xp.get(p.id, 0.0)
                    xm0 = player_gw0_xmins.get(p.id, 0.0)
                    if is_next_gw_mode:
                        bench_s2_coeff = gw0_xp_p + (1e-4 * xm0)
                    else:
                        bench_s2_coeff = w_xp + (1e-4 * xm0)

                    obj2.SetCoefficient(b2[p.id], bench_s2_coeff)
                    obj2.SetCoefficient(c2[p.id], 1e-4 * gw0_xp_p)
                    obj2.SetCoefficient(v2[p.id], 5e-5 * gw0_xp_p)

            obj2.SetMaximization()
            solver2.SetTimeLimit(stage2_limit_ms)
            status2 = solver2.Solve()

            if status2 not in [pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE]:
                s2, b2, c2, v2, x2 = s1, b1, c1, v1, x1
                use_stage2_ordered_bench = False
                stage2_status = "FALLBACK_TO_STAGE1"
            else:
                stage2_status = _solver_status_name(status2)

        starters = [p for p in players if s2[p.id].solution_value() > 0.5]
        bench_players = [p for p in players if b2[p.id].solution_value() > 0.5]
        selected_squad = starters + bench_players

        # Never return an invalid or incomplete squad as successful
        selected_ids = [p.id for p in selected_squad]
        selected_cost = sum(p.now_cost for p in selected_squad)
        if (
            len(starters) != 11
            or len(bench_players) != 4
            or len(selected_ids) != settings.SQUAD_SIZE
            or len(set(selected_ids)) != settings.SQUAD_SIZE
            or selected_cost > total_budget
        ):
            raise RuntimeError(
                f"Optimization produced an invalid/incomplete squad "
                f"(starters={len(starters)}, bench={len(bench_players)}, cost={selected_cost}/{total_budget}, "
                f"stage1={stage1_status}, stage2={stage2_status})."
            )

        is_optimal = (stage1_status == "OPTIMAL" and stage2_status == "OPTIMAL")
        overall_solver_status = "OPTIMAL" if is_optimal else "FEASIBLE"

        # Deterministic Captain & Vice-Captain selection from Starting XI maximizing target GW expected points (gw0_xp)
        sorted_starters_for_cap = sorted(
            starters,
            key=lambda p: (player_gw0_xp.get(p.id, 0.0), player_weighted_xp.get(p.id, 0.0), p.now_cost),
            reverse=True
        )
        captain_player = sorted_starters_for_cap[0] if sorted_starters_for_cap else None
        vice_captain_player = sorted_starters_for_cap[1] if len(sorted_starters_for_cap) > 1 else None

        starting_11_dicts = []
        bench_dicts = []
        total_cost = 0
        current_gw_starting_xi_xp = 0.0
        weighted_squad_xp = 0.0

        for p in selected_squad:
            total_cost += p.now_cost
            pid = p.id
            is_starter = (p in starters)
            is_cap = (p == captain_player)
            is_vc = (p == vice_captain_player)

            gw0 = round(player_gw0_xp.get(pid, 0.0), 2)
            w_xp = round(player_weighted_xp.get(pid, 0.0), 2)
            weighted_squad_xp += w_xp

            p_dict = {
                "id": p.id,
                "web_name": p.web_name,
                "first_name": p.first_name,
                "second_name": p.second_name,
                "element_type": p.element_type,
                "team_id": p.team_id,
                "team_name": p.team.short_name if p.team else "",
                "now_cost": p.now_cost,
                "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                "gw0_xp": gw0,
                "weighted_xp": w_xp,
                "expected_points_total": w_xp,
                "expected_points_per_gw": gw0,
                "expected_points": gw0,
                "is_starter": is_starter,
                "is_captain": is_cap,
                "is_vice_captain": is_vc
            }

            if is_starter:
                current_gw_starting_xi_xp += gw0
                starting_11_dicts.append(p_dict)
            else:
                bench_dicts.append(p_dict)

        captain_dict = next((d for d in starting_11_dicts if d["is_captain"]), None)
        vice_captain_dict = next((d for d in starting_11_dicts if d["is_vice_captain"]), None)

        captain_extra = captain_dict["gw0_xp"] if captain_dict else 0.0
        total_current_gw_xp = current_gw_starting_xi_xp + captain_extra

        def_cnt = sum(1 for d in starting_11_dicts if d["element_type"] == "DEF")
        mid_cnt = sum(1 for d in starting_11_dicts if d["element_type"] == "MID")
        fwd_cnt = sum(1 for d in starting_11_dicts if d["element_type"] == "FWD")
        formation_str = f"{def_cnt}-{mid_cnt}-{fwd_cnt}"

        pos_order = {"GKP": 1, "DEF": 2, "MID": 3, "FWD": 4}
        starting_11_dicts.sort(key=lambda d: (pos_order.get(d["element_type"], 5), -d["gw0_xp"]))
        # Compute exact post-solve FPL formation-constrained auto-sub EV & multi-GW rotation plan across horizon_gws
        from backend.decision.lineup_intelligence import _compute_auto_sub_ev

        if use_ordered_bench_slots:
            bench_slot_rank: Dict[int, int] = {}
            bench_slot_label_map: Dict[int, str] = {}
            for d in bench_dicts:
                pid = d["id"]
                if pid in bgk1 and bgk1[pid].solution_value() > 0.5:
                    bench_slot_rank[pid] = 0
                    bench_slot_label_map[pid] = "GK"
                elif pid in bs1_slot and bs1_slot[pid].solution_value() > 0.5:
                    bench_slot_rank[pid] = 1
                    bench_slot_label_map[pid] = "SUB_1"
                elif pid in bs2_slot and bs2_slot[pid].solution_value() > 0.5:
                    bench_slot_rank[pid] = 2
                    bench_slot_label_map[pid] = "SUB_2"
                else:
                    bench_slot_rank[pid] = 3
                    bench_slot_label_map[pid] = "SUB_3"
                d["bench_slot"] = bench_slot_label_map[pid]
            bench_dicts.sort(key=lambda d: bench_slot_rank.get(d["id"], 9))
        elif use_stage2_ordered_bench:
            # Verify/refine the exact optimal ordering of the 3 selected outfield bench slots (3! = 6 permutations)
            # directly against the official FPL formation-constrained `_compute_auto_sub_ev` waterfall over horizon_gws.
            gk_b_d = next((d for d in bench_dicts if d["element_type"] == "GKP"), None)
            out_b_ds = [d for d in bench_dicts if d["element_type"] != "GKP"]
            best_perm = tuple(out_b_ds)
            best_perm_key: Optional[tuple] = None
            for perm in itertools.permutations(out_b_ds):
                perm_ev = 0.0
                for idx_gw, gw_id in enumerate(horizon_gws):
                    xi_p = [
                        {
                            "id": d["id"],
                            "position": d["element_type"],
                            "effective_xp": float(player_gw_xp[d["id"]].get(gw_id, 0.0)),
                            "p_play": float(player_probs_by_gw[d["id"]][gw_id]["p_play"]),
                            "p_zero": float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]),
                            "is_available": True,
                        }
                        for d in starting_11_dicts
                    ]
                    ob_p = [
                        {
                            "id": d["id"],
                            "position": d["element_type"],
                            "effective_xp": float(player_gw_xp[d["id"]].get(gw_id, 0.0)),
                            "p_play": float(player_probs_by_gw[d["id"]][gw_id]["p_play"]),
                            "p_zero": float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]),
                            "is_available": True,
                        }
                        for d in perm
                    ]
                    ev_p = _compute_auto_sub_ev(xi_p, None, ob_p)
                    perm_ev += gw_weights[idx_gw] * float(ev_p["outfield_sub_ev"])
                # Deterministic tie-break: higher weighted_xp earlier on bench
                tie_key = (
                    round(perm_ev, 9),
                    tuple(round(float(player_weighted_xp.get(d["id"], 0.0)), 6) for d in perm),
                )
                if best_perm_key is None or tie_key > best_perm_key:
                    best_perm_key = tie_key
                    best_perm = perm

            ordered_bench: List[Dict[str, Any]] = []
            if gk_b_d is not None:
                gk_b_d["bench_slot"] = "GK"
                ordered_bench.append(gk_b_d)
            for idx_s, d in enumerate(best_perm, start=1):
                d["bench_slot"] = f"SUB_{idx_s}"
                ordered_bench.append(d)
            bench_dicts = ordered_bench
        else:
            bench_dicts.sort(key=lambda d: (pos_order.get(d["element_type"], 5), -d["gw0_xp"]))

        all_selected_dicts = starting_11_dicts + bench_dicts
        dict_by_id = {d["id"]: d for d in all_selected_dicts}
        team_short_map = {t.id: t.short_name for t in teams}

        # Lightweight fixture display map across horizon_gws for per-GW rotation schedule
        gw_team_fx: Dict[tuple, List[str]] = {}
        for fx in self.db.query(Fixture).filter(Fixture.event_id.in_(horizon_gws)).all():
            gw_team_fx.setdefault((int(fx.team_h_id), int(fx.event_id)), []).append(
                f"{team_short_map.get(fx.team_a_id, 'OPP')} (H)"
            )
            gw_team_fx.setdefault((int(fx.team_a_id), int(fx.event_id)), []).append(
                f"{team_short_map.get(fx.team_h_id, 'OPP')} (A)"
            )

        def _fx_disp(team_id: int, gw_id: int) -> str:
            lst = gw_team_fx.get((int(team_id), int(gw_id)), [])
            return " + ".join(lst) if lst else "BGW"

        weighted_xi_xp = 0.0
        weighted_cap_xp = 0.0
        weighted_auto_sub_xp = 0.0
        gw0_auto_sub_xp = 0.0
        gw0_gk_auto_sub_xp = 0.0
        gw0_outfield_auto_sub_xp = 0.0
        weekly_plans: List[Dict[str, Any]] = []
        starts_gws_by_pid: Dict[int, List[int]] = {d["id"]: [] for d in all_selected_dicts}
        benched_gws_by_pid: Dict[int, List[int]] = {d["id"]: [] for d in all_selected_dicts}
        gw_schedule_by_pid: Dict[int, List[Dict[str, Any]]] = {d["id"]: [] for d in all_selected_dicts}
        marginal_rot_xp_by_pid: Dict[int, float] = {d["id"]: 0.0 for d in all_selected_dicts}
        prev_xi_ids: Optional[set] = None

        ordered_gk_bench_gw0 = next((d for d in bench_dicts if d["element_type"] == "GKP"), None)
        ordered_out_bench_gw0 = (
            [d for d in bench_dicts if d["element_type"] != "GKP"]
            if (use_ordered_bench_slots or use_stage2_ordered_bench)
            else sorted([d for d in bench_dicts if d["element_type"] != "GKP"], key=lambda d: -float(d["gw0_xp"]))
        )

        for idx_gw, gw_id in enumerate(horizon_gws):
            w_g = gw_weights[idx_gw]
            if use_ordered_bench_slots:
                gw_starters = [
                    d for d in all_selected_dicts
                    if (d["id"], gw_id) in s_gw and s_gw[(d["id"], gw_id)].solution_value() > 0.5
                ]
                gw_starter_ids = {d["id"] for d in gw_starters}
                gw_bench_all = [d for d in all_selected_dicts if d["id"] not in gw_starter_ids]
                gw_gk_b = next(
                    (d for d in gw_bench_all if d["element_type"] == "GKP"),
                    None,
                )
                gw_out_b = [d for d in gw_bench_all if d["element_type"] != "GKP"]

                def _slot_idx_gw(d: Dict[str, Any]) -> int:
                    pid = d["id"]
                    if (pid, gw_id) in bs1_gw and bs1_gw[(pid, gw_id)].solution_value() > 0.5:
                        return 1
                    if (pid, gw_id) in bs2_gw and bs2_gw[(pid, gw_id)].solution_value() > 0.5:
                        return 2
                    return 3

                gw_out_b.sort(key=lambda d: (_slot_idx_gw(d), -player_gw_xp[d["id"]].get(gw_id, 0.0)))
                gw_cap_d = max(gw_starters, key=lambda d: (player_gw_xp[d["id"]].get(gw_id, 0.0), d["now_cost"])) if gw_starters else None
            else:
                gw_starters = list(starting_11_dicts)
                gw_starter_ids = {d["id"] for d in gw_starters}
                gw_gk_b = ordered_gk_bench_gw0
                gw_out_b = list(ordered_out_bench_gw0)
                gw_cap_d = captain_dict

            gw_xi_sum = sum(float(player_gw_xp[d["id"]].get(gw_id, 0.0)) for d in gw_starters)
            gw_cap_val = float(player_gw_xp[gw_cap_d["id"]].get(gw_id, 0.0)) if gw_cap_d else 0.0
            weighted_xi_xp += w_g * gw_xi_sum
            weighted_cap_xp += w_g * gw_cap_val

            xi_prof = [
                {
                    "id": d["id"],
                    "position": d["element_type"],
                    "effective_xp": float(player_gw_xp[d["id"]].get(gw_id, 0.0)),
                    "p_play": float(player_probs_by_gw[d["id"]][gw_id]["p_play"]),
                    "p_zero": float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]),
                    "is_available": True,
                }
                for d in gw_starters
            ]
            bgk_prof = (
                {
                    "id": gw_gk_b["id"],
                    "position": "GKP",
                    "effective_xp": float(player_gw_xp[gw_gk_b["id"]].get(gw_id, 0.0)),
                    "p_play": float(player_probs_by_gw[gw_gk_b["id"]][gw_id]["p_play"]),
                    "p_zero": float(player_probs_by_gw[gw_gk_b["id"]][gw_id]["p_zero"]),
                    "is_available": True,
                }
                if gw_gk_b is not None
                else None
            )
            ob_prof = [
                {
                    "id": d["id"],
                    "position": d["element_type"],
                    "effective_xp": float(player_gw_xp[d["id"]].get(gw_id, 0.0)),
                    "p_play": float(player_probs_by_gw[d["id"]][gw_id]["p_play"]),
                    "p_zero": float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]),
                    "is_available": True,
                }
                for d in gw_out_b
            ]
            ev_gw = _compute_auto_sub_ev(xi_prof, bgk_prof, ob_prof)
            weighted_auto_sub_xp += float(ev_gw["total_auto_sub_ev"]) * w_g
            if gw_id == current_gw:
                gw0_auto_sub_xp = round(float(ev_gw["total_auto_sub_ev"]), 3)
                gw0_gk_auto_sub_xp = round(float(ev_gw["gk_sub_ev"]), 3)
                gw0_outfield_auto_sub_xp = round(float(ev_gw["outfield_sub_ev"]), 3)

            if use_ordered_bench_slots:
                gw_def_c = sum(1 for d in gw_starters if d["element_type"] == "DEF")
                gw_mid_c = sum(1 for d in gw_starters if d["element_type"] == "MID")
                gw_fwd_c = sum(1 for d in gw_starters if d["element_type"] == "FWD")
                gw_form = f"{gw_def_c}-{gw_mid_c}-{gw_fwd_c}"

                # Marginal value of each starter in this GW vs best legal benched replacement in the squad
                min_lim = {"GKP": 1, "DEF": 3, "MID": 2, "FWD": 1}
                pos_cnt_gw = {"GKP": 1, "DEF": gw_def_c, "MID": gw_mid_c, "FWD": gw_fwd_c}
                for d in gw_starters:
                    pid = d["id"]
                    pos = d["element_type"]
                    starts_gws_by_pid[pid].append(gw_id)
                    if pos == "GKP":
                        repl_cands = [gw_gk_b] if gw_gk_b else []
                    elif pos_cnt_gw[pos] <= min_lim[pos]:
                        repl_cands = [b for b in gw_out_b if b["element_type"] == pos]
                    else:
                        repl_cands = list(gw_out_b)
                    best_repl_xp = max((float(player_gw_xp[b["id"]].get(gw_id, 0.0)) for b in repl_cands), default=0.0)
                    gain = max(0.0, float(player_gw_xp[pid].get(gw_id, 0.0)) - best_repl_xp)
                    marginal_rot_xp_by_pid[pid] += w_g * gain

                for d in ([gw_gk_b] if gw_gk_b else []) + gw_out_b:
                    benched_gws_by_pid[d["id"]].append(gw_id)

                for d in all_selected_dicts:
                    pid = d["id"]
                    pr_g = player_probs_by_gw[pid][gw_id]
                    gw_schedule_by_pid[pid].append(
                        {
                            "gw": gw_id,
                            "status": "XI" if pid in gw_starter_ids else "BENCH",
                            "is_captain": bool(gw_cap_d and pid == gw_cap_d["id"]),
                            "gw_xp": round(float(player_gw_xp[pid].get(gw_id, 0.0)), 2),
                            "gw_xmins": round(float(player_gw_xmins[pid].get(gw_id, 0.0)), 1),
                            "p_start": round(float(pr_g["p_start"]), 3),
                            "p_zero": round(float(pr_g["p_zero"]), 3),
                            "fixture_display": _fx_disp(d["team_id"], gw_id),
                        }
                    )

                rotated_in = sorted(
                    [dict_by_id[pid]["web_name"] for pid in (gw_starter_ids - prev_xi_ids)]
                ) if prev_xi_ids is not None else []
                rotated_out = sorted(
                    [dict_by_id[pid]["web_name"] for pid in (prev_xi_ids - gw_starter_ids)]
                ) if prev_xi_ids is not None else []
                prev_xi_ids = set(gw_starter_ids)

                gw_starters_sorted = sorted(
                    gw_starters,
                    key=lambda d: (pos_order.get(d["element_type"], 5), -player_gw_xp[d["id"]].get(gw_id, 0.0)),
                )
                gw_bench_ordered = ([gw_gk_b] if gw_gk_b else []) + gw_out_b
                slot_labels_gw = ["GK"] + [f"SUB_{i}" for i in range(1, len(gw_out_b) + 1)]
                weekly_plans.append(
                    {
                        "gw": gw_id,
                        "weight": w_g,
                        "formation": gw_form,
                        "starting_xi_xp": round(gw_xi_sum, 2),
                        "captain_id": gw_cap_d["id"] if gw_cap_d else None,
                        "captain_name": gw_cap_d["web_name"] if gw_cap_d else None,
                        "captain_xp": round(gw_cap_val, 2),
                        "total_xi_plus_cap_xp": round(gw_xi_sum + gw_cap_val, 2),
                        "auto_sub_contingency_xp": round(float(ev_gw["total_auto_sub_ev"]), 2),
                        "gk_auto_sub_xp": round(float(ev_gw["gk_sub_ev"]), 2),
                        "outfield_auto_sub_xp": round(float(ev_gw["outfield_sub_ev"]), 2),
                        "rotated_in": rotated_in,
                        "rotated_out": rotated_out,
                        "starters": [
                            {
                                "id": d["id"],
                                "web_name": d["web_name"],
                                "element_type": d["element_type"],
                                "team_name": d["team_name"],
                                "now_cost_str": d["now_cost_str"],
                                "gw_xp": round(float(player_gw_xp[d["id"]].get(gw_id, 0.0)), 2),
                                "gw_xmins": round(float(player_gw_xmins[d["id"]].get(gw_id, 0.0)), 1),
                                "p_start": round(float(player_probs_by_gw[d["id"]][gw_id]["p_start"]), 3),
                                "p_zero": round(float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]), 3),
                                "fixture_display": _fx_disp(d["team_id"], gw_id),
                                "is_captain": bool(gw_cap_d and d["id"] == gw_cap_d["id"]),
                            }
                            for d in gw_starters_sorted
                        ],
                        "bench": [
                            {
                                "id": d["id"],
                                "web_name": d["web_name"],
                                "element_type": d["element_type"],
                                "team_name": d["team_name"],
                                "now_cost_str": d["now_cost_str"],
                                "bench_slot": sl_lbl,
                                "gw_xp": round(float(player_gw_xp[d["id"]].get(gw_id, 0.0)), 2),
                                "gw_xmins": round(float(player_gw_xmins[d["id"]].get(gw_id, 0.0)), 1),
                                "p_start": round(float(player_probs_by_gw[d["id"]][gw_id]["p_start"]), 3),
                                "p_zero": round(float(player_probs_by_gw[d["id"]][gw_id]["p_zero"]), 3),
                                "fixture_display": _fx_disp(d["team_id"], gw_id),
                            }
                            for d, sl_lbl in zip(gw_bench_ordered, slot_labels_gw)
                        ],
                    }
                )

        weighted_xi_xp = round(weighted_xi_xp, 2)
        weighted_cap_xp = round(weighted_cap_xp, 2)
        weighted_auto_sub_xp = round(weighted_auto_sub_xp, 2)

        balanced_squad_plan: Optional[Dict[str, Any]] = None
        if use_ordered_bench_slots:
            player_horizon_roles: List[Dict[str, Any]] = []
            for d in all_selected_dicts:
                pid = d["id"]
                s_gws = starts_gws_by_pid[pid]
                b_gws = benched_gws_by_pid[pid]
                if len(s_gws) == len(horizon_gws):
                    role_lbl = "CORE_STARTER"
                elif len(s_gws) > 0:
                    role_lbl = "ROTATION_OPTION"
                else:
                    role_lbl = "BENCH_COVER"
                avg_xm = round(
                    sum(player_gw_xmins[pid].get(g, 0.0) * gw_weights[i] for i, g in enumerate(horizon_gws)), 1
                )
                avg_ps = round(
                    sum(player_probs_by_gw[pid][g]["p_start"] * gw_weights[i] for i, g in enumerate(horizon_gws)), 3
                )
                avg_pz = round(
                    sum(player_probs_by_gw[pid][g]["p_zero"] * gw_weights[i] for i, g in enumerate(horizon_gws)), 3
                )
                avail_risk = "Low" if avg_pz <= 0.08 else ("Moderate" if avg_pz <= 0.18 else "High")
                marg_rot = round(marginal_rot_xp_by_pid[pid], 2)

                # Attach horizon justification directly onto each player card for player inspection
                d["horizon_role"] = role_lbl
                d["horizon_starts_gws"] = s_gws
                d["horizon_benched_gws"] = b_gws
                d["rotation_marginal_xp"] = marg_rot
                d["gw_schedule"] = gw_schedule_by_pid[pid]

                player_horizon_roles.append(
                    {
                        "id": pid,
                        "web_name": d["web_name"],
                        "element_type": d["element_type"],
                        "team_name": d["team_name"],
                        "now_cost_str": d["now_cost_str"],
                        "role": role_lbl,
                        "starts_gws": s_gws,
                        "benched_gws": b_gws,
                        "starts_count": len(s_gws),
                        "weighted_xp": d["weighted_xp"],
                        "avg_xmins": avg_xm,
                        "avg_p_start": avg_ps,
                        "avg_p_zero": avg_pz,
                        "availability_risk": avail_risk,
                        "marginal_rotation_xp": marg_rot,
                        "gw_schedule": gw_schedule_by_pid[pid],
                    }
                )

            role_rank = {"ROTATION_OPTION": 0, "BENCH_COVER": 1, "CORE_STARTER": 2}
            player_horizon_roles.sort(key=lambda r: (role_rank.get(r["role"], 3), -r["starts_count"], -r["weighted_xp"]))

            core_cnt = sum(1 for r in player_horizon_roles if r["role"] == "CORE_STARTER")
            rot_cnt = sum(1 for r in player_horizon_roles if r["role"] == "ROTATION_OPTION")
            cov_cnt = sum(1 for r in player_horizon_roles if r["role"] == "BENCH_COVER")
            playable_sq_cnt = sum(player_is_playable_squad.get(d["id"], 0) for d in all_selected_dicts)
            playable_count_by_gw = {
                int(g): sum(player_is_playable_gw.get(d["id"], {}).get(g, 0) for d in all_selected_dicts)
                for g in horizon_gws
            }
            distinct_formations = sorted({wp["formation"] for wp in weekly_plans})
            rotator_names = [r["web_name"] for r in player_horizon_roles if r["role"] == "ROTATION_OPTION"]
            diff_vs_strong_summary = (
                f"Constructs a {playable_sq_cnt}/15 playable squad (no zero-minute bench fodder) with "
                f"{core_cnt + rot_cnt}/15 unique starters across GW{horizon_gws[0]}–GW{horizon_gws[-1]}"
                + (
                    f", actively rotating {', '.join(rotator_names)} into favorable fixtures"
                    if rotator_names
                    else ", keeping high-xP depth ready for fixture turns"
                )
                + f" plus +{weighted_auto_sub_xp:.2f} xP separate auto-sub contingency protection."
            )
            balanced_squad_plan = {
                "horizon_gws": list(horizon_gws),
                "horizon_weights": list(gw_weights),
                "playable_squad_count": playable_sq_cnt,
                "playable_count_by_gw": playable_count_by_gw,
                "unique_starters_count": core_cnt + rot_cnt,
                "always_starting_count": core_cnt,
                "rotating_players_count": rot_cnt,
                "pure_cover_count": cov_cnt,
                "distinct_formations": distinct_formations,
                "weighted_planned_xi_xp": weighted_xi_xp,
                "weighted_planned_cap_xp": weighted_cap_xp,
                "weighted_auto_sub_contingency_xp": weighted_auto_sub_xp,
                "difference_vs_strong_xi_summary": diff_vs_strong_summary,
                "weekly_plans": weekly_plans,
                "player_horizon_roles": player_horizon_roles,
            }

        # In BALANCED_BENCH, weighted_horizon_xp reflects Planned Multi-GW Starting XI + separate Auto-Sub Contingency
        # (never treating all 4 bench players as 100% starters!)
        reported_weighted_horizon_xp = (
            round(weighted_xi_xp + weighted_auto_sub_xp, 2)
            if use_ordered_bench_slots
            else round(weighted_squad_xp, 2)
        )

        from backend.services.fixture_display import enrich_player_picks_with_fixtures
        enrich_player_picks_with_fixtures(self.db, starting_11_dicts + bench_dicts, current_gw)

        explanations = [
            f"Primary Optimization Objective: Maximize Starting XI Expected Points ({current_gw_starting_xi_xp:.2f} xP) with {formation_str} formation.",
            f"Captain Pick: {captain_dict['web_name']} ({captain_dict['gw0_xp']} GW{current_gw} xP) selected for highest starting XI expected return." if captain_dict else ""
        ]
        if balanced_squad_plan is not None:
            explanations.append(balanced_squad_plan["difference_vs_strong_xi_summary"])

        anomalies = []
        if total_cost < 950:
            anomalies.append(f"Unused budget alert: £{(total_budget - total_cost)/10.0:.1f}m unspent.")

        bench_spend = sum(int(d["now_cost"]) for d in bench_dicts)
        bench_gw0_xp = round(sum(float(d["gw0_xp"]) for d in bench_dicts), 2)
        bench_total_xmins = round(sum(player_gw0_xmins.get(d["id"], 0.0) for d in bench_dicts), 1)
        bench_avg_p_start = round(
            sum(player_probs_resolved.get(d["id"], {}).get("p_start", 0.0) for d in bench_dicts) / max(1, len(bench_dicts)),
            3,
        )
        bench_playable_outfield_count = sum(
            player_is_playable_cover.get(d["id"], 0)
            for d in bench_dicts
            if d["element_type"] != "GKP"
        )

        return {
            "model_version": settings.MODEL_VERSION,
            "squad_kind": "THEORETICAL_OPTIMAL_SQUAD",
            "squad_kind_label": f"THEORETICAL OPTIMAL SQUAD (GW{current_gw} UNCONSTRAINED FREE-HIT SOLVER)",
            "is_read_only": True,
            "is_theoretical_optimal": True,
            "optimization_mode": mode,
            "current_gw": current_gw,
            "horizon_weights": gw_weights,
            "effective_horizon_weights": gw_weights,
            "formation": formation_str,
            "is_bench_boost": is_bench_boost,
            "total_budget": total_budget,
            "total_cost": total_cost,
            "total_cost_str": f"£{total_cost / 10.0:.1f}m",
            "bank": total_budget - total_cost,
            "bank_str": f"£{(total_budget - total_cost) / 10.0:.1f}m",
            "bench_spend": bench_spend,
            "bench_spend_str": f"£{bench_spend / 10.0:.1f}m",
            "bench_gw0_xp": bench_gw0_xp,
            "bench_total_xmins": bench_total_xmins,
            "bench_avg_p_start": bench_avg_p_start,
            "bench_playable_outfield_count": bench_playable_outfield_count,
            "stage1_objective_value": round(z1_star, 4),
            "current_gw_starting_xi_xp": round(current_gw_starting_xi_xp, 2),
            "captain_contribution_xp": round(captain_extra, 2),
            "total_current_gw_xp": round(total_current_gw_xp, 2),
            "weighted_horizon_xp": reported_weighted_horizon_xp,
            "weighted_xi_xp": weighted_xi_xp,
            "weighted_auto_sub_xp": weighted_auto_sub_xp,
            "gw0_auto_sub_xp": gw0_auto_sub_xp,
            "gw0_gk_auto_sub_xp": gw0_gk_auto_sub_xp,
            "gw0_outfield_auto_sub_xp": gw0_outfield_auto_sub_xp,
            "raw_15_player_weighted_xp": round(weighted_squad_xp, 2),
            "captain": captain_dict,
            "vice_captain": vice_captain_dict,
            "starting_11": starting_11_dicts,
            "bench": bench_dicts,
            "squad_count": len(starting_11_dicts) + len(bench_dicts),
            "solver_status": overall_solver_status,
            "stage1_status": stage1_status,
            "stage2_status": stage2_status,
            "is_optimal": is_optimal,
            "time_limit_seconds": time_limit_seconds,
            "custom_weights_applied": custom_weights_applied,
            "balanced_bench_config": (
                {
                    "lambda": balanced_bench_lambda,
                    "cover_mode": balanced_bench_cover_mode,
                    "cover_xmins": balanced_bench_cover_xmins,
                    "cover_p_start": balanced_bench_cover_p_start,
                    "soft_penalty": balanced_bench_soft_penalty,
                    "slot_activation_probs": balanced_slot_probs,
                    "slot_activation_probs_by_gw": balanced_slot_probs_by_gw,
                }
                if is_balanced_bench_mode
                else None
            ),
            "balanced_squad_plan": balanced_squad_plan,
            "probability_source": (
                "caller_injected"
                if player_play_probs is not None
                else (
                    "persisted_current_gw_pfp"
                    if (pfp_used_count > 0 and pfp_fallback_count == 0)
                    else (
                        "mixed_current_pfp_and_fallback"
                        if pfp_used_count > 0
                        else "xmins_fallback_no_current_pfp"
                    )
                )
            ),
            "probability_run_id": probability_run_id,
            "anomalies": anomalies,
            "explanations": explanations
        }

    def explain_optimization(
        self,
        mode: str = "NEXT_GW",
        current_gw: int = 1,
        total_budget: int = settings.TOTAL_BUDGET,
        max_players_per_team: int = settings.MAX_PLAYERS_PER_TEAM,
        projection_source: str = "internal"
    ) -> Dict[str, Any]:
        """
        Forensic Solver Explanation / Debug Capability.
        Explains exact objective formulas, top projected players, selection status,
        and mathematical reasons for rejection based on marginal xP and constraints.
        """
        res = self.solve_squad_selection(
            mode=mode,
            current_gw=current_gw,
            total_budget=total_budget,
            max_players_per_team=max_players_per_team,
            projection_source=projection_source
        )

        all_players = self.db.query(Player).all()
        from backend.ingestion.current_state import CurrentGameStateManager
        state_mgr = CurrentGameStateManager(self.db)

        # Get GW projections
        projs = self.db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id == current_gw,
            PlayerProjection.source == projection_source
        ).all()
        proj_map = {p.player_id: p.expected_points for p in projs}

        # Build top 25 projected players list
        top_players = []
        for p in all_players:
            xp = proj_map.get(p.id, 0.0)
            top_players.append((p, xp))

        top_players.sort(key=lambda t: t[1], reverse=True)
        top_25 = top_players[:25]

        selected_xi_ids = set(d["id"] for d in res["starting_11"])
        selected_bench_ids = set(d["id"] for d in res["bench"])
        all_selected = res["starting_11"] + res["bench"]
        team_sel_map: Dict[int, List[str]] = {}
        for d in all_selected:
            tid = d.get("team_id")
            if tid:
                team_sel_map.setdefault(tid, []).append(f"{d['web_name']} ({d['gw0_xp']:.2f} xP)")

        pos_starters_map: Dict[str, List[Dict[str, Any]]] = {}
        for d in res["starting_11"]:
            pos_starters_map.setdefault(d["element_type"], []).append(d)

        rejected_high_value = []
        top_projected_breakdown = []

        for rank, (p, xp) in enumerate(top_25, start=1):
            is_xi = p.id in selected_xi_ids
            is_bench = p.id in selected_bench_ids
            is_sel = is_xi or is_bench

            status_str = "Selected (Starting XI)" if is_xi else ("Selected (Bench)" if is_bench else "Rejected")

            # Determine exact marginal xP and constraint reason for rejection
            rejection_reason = "Selected"
            if not is_sel:
                elig = state_mgr.evaluate_player_eligibility(p)
                team_picks = team_sel_map.get(p.team_id, [])
                pos_starters = pos_starters_map.get(p.element_type, [])
                min_pos_starter = min(pos_starters, key=lambda d: d["gw0_xp"]) if pos_starters else None

                if not elig["is_optimizer_eligible"]:
                    rejection_reason = f"Ineligible ({elig['eligibility_status']}): status={p.status}, chance={p.chance_of_playing_next_round}%"
                elif len(team_picks) >= max_players_per_team:
                    rejection_reason = (
                        f"Club 3-player limit binding ({p.team.short_name if p.team else 'Club'}): "
                        f"Already selected {', '.join(team_picks)} with higher combined marginal value."
                    )
                elif min_pos_starter is not None:
                    s_name = min_pos_starter["web_name"]
                    s_xp = min_pos_starter["gw0_xp"]
                    s_cost = min_pos_starter["now_cost"]
                    dxp = xp - s_xp
                    dcost = (p.now_cost - s_cost) / 10.0
                    if dxp <= 0:
                        rejection_reason = (
                            f"Dominated in {p.element_type} slot by {s_name} ({s_xp:.2f} vs {xp:.2f} xP, "
                            f"ΔxP={dxp:+.2f}, ΔCost=£{dcost:+.1f}m)."
                        )
                    else:
                        rejection_reason = (
                            f"Budget constraint (£{p.now_cost/10:.1f}m): +{dxp:.2f} marginal xP over {s_name} "
                            f"({s_xp:.2f} xP, £{s_cost/10:.1f}m) costs +£{dcost:.1f}m, forcing downgrades elsewhere exceeding +{dxp:.2f} xP."
                        )
                else:
                    rejection_reason = f"Sub-optimal marginal xP per £m (£{p.now_cost/10:.1f}m for {xp:.2f} xP)"

                rejected_high_value.append({
                    "rank": rank,
                    "id": p.id,
                    "web_name": p.web_name,
                    "element_type": p.element_type,
                    "team_name": p.team.short_name if p.team else "",
                    "now_cost_str": f"£{p.now_cost/10:.1f}m",
                    "gw_xp": round(xp, 2),
                    "rejection_reason": rejection_reason
                })

            top_projected_breakdown.append({
                "rank": rank,
                "id": p.id,
                "web_name": p.web_name,
                "element_type": p.element_type,
                "team_name": p.team.short_name if p.team else "",
                "now_cost_str": f"£{p.now_cost/10:.1f}m",
                "gw_xp": round(xp, 2),
                "status": status_str,
                "selected": is_sel
            })

        # Calculate Marginal Swap Analysis for each selected starter
        marginal_swap_analysis = []
        for starter in res["starting_11"]:
            s_pos = starter["element_type"]
            s_xp = starter["gw0_xp"]
            cands = [p for p in all_players if p.id not in selected_xi_ids and p.element_type == s_pos and state_mgr.evaluate_player_eligibility(p)["is_optimizer_eligible"]]
            cands.sort(key=lambda p: proj_map.get(p.id, 0.0), reverse=True)
            best_alt = cands[0] if cands else None
            alt_xp = proj_map.get(best_alt.id, 0.0) if best_alt else 0.0

            marginal_swap_analysis.append({
                "starter_name": starter["web_name"],
                "position": s_pos,
                "starter_xp": round(s_xp, 2),
                "best_alternative_name": best_alt.web_name if best_alt else "None",
                "best_alternative_xp": round(alt_xp, 2),
                "marginal_advantage_xp": round(s_xp - alt_xp, 2)
            })

        return {
            "architecture": "Starting-XI-First Lexicographic MILP",
            "mode": mode,
            "target_gw": current_gw,
            "horizon": res["horizon_weights"],
            "formation": res["formation"],
            "is_bench_boost": res["is_bench_boost"],
            "total_budget_str": f"£{total_budget/10:.1f}m",
            "primary_objective": f"Maximize Starting XI Expected Points ({res['current_gw_starting_xi_xp']:.2f} xP) + Captain Bonus ({res['captain_contribution_xp']:.2f} xP)",
            "secondary_objective": f"Lock Starting XI score (Z1*), then maximize Bench Quality ({sum(d['gw0_xp'] for d in res['bench']):.2f} xP)",
            "starting_xi_projected_total": res["current_gw_starting_xi_xp"],
            "captain_name": res["captain"]["web_name"] if res["captain"] else "None",
            "captain_bonus_xp": res["captain_contribution_xp"],
            "total_projected_score": res["total_current_gw_xp"],
            "bench_projected_total": sum(d["gw0_xp"] for d in res["bench"]),
            "constraints_valid": True,
            "marginal_swap_analysis": marginal_swap_analysis,
            "top_projected_players": top_projected_breakdown,
            "rejected_high_value_players": rejected_high_value,
            "optimization_result": res
        }

    def run_counterfactual_analysis(
        self,
        target_player_id: int,
        action: str = "auto",
        mode: str = "MEDIUM_TERM",
        current_gw: int = 1,
        total_budget: int = settings.TOTAL_BUDGET,
        max_players_per_team: int = settings.MAX_PLAYERS_PER_TEAM,
        projection_source: str = "internal",
        is_bench_boost: bool = False
    ) -> Dict[str, Any]:
        """
        Phase 3N.28B — Global Counterfactual Re-Optimization Engine.

        Performs full MILP re-optimization with a forced inclusion (x_p = 1) or forbidden exclusion (x_p = 0)
        constraint on target_player_id, preserving all global FPL rules, formations, budget, and starting-XI objective.

        Returns exact mathematical baseline vs counterfactual objective deltas, squad differences,
        and human-readable opportunity cost explanations.
        """
        # 1. BASELINE SOLVE
        baseline = self.solve_squad_selection(
            mode=mode,
            current_gw=current_gw,
            total_budget=total_budget,
            max_players_per_team=max_players_per_team,
            projection_source=projection_source,
            is_bench_boost=is_bench_boost
        )

        baseline_squad = baseline.get("starting_11", []) + baseline.get("bench", [])
        baseline_squad_ids = {p["id"] for p in baseline_squad}
        baseline_starter_ids = {p["id"] for p in baseline.get("starting_11", [])}
        baseline_bench_ids = {p["id"] for p in baseline.get("bench", [])}

        # Primary Objective: Starting XI xP + Captain Bonus (Standard) or Total Squad xP + Captain Bonus (Bench Boost)
        baseline_objective = baseline["current_gw_starting_xi_xp"] + baseline["captain_contribution_xp"] if not is_bench_boost else baseline["total_current_gw_xp"]

        target_player = self.db.query(Player).filter(Player.id == target_player_id).first()
        if not target_player:
            return {
                "target_player": None,
                "action": action,
                "feasible": False,
                "infeasible_reason": f"Player ID {target_player_id} not found in database.",
                "baseline_objective": round(baseline_objective, 2),
                "counterfactual_objective": None,
                "objective_delta": None
            }

        # 2. DETERMINE COUNTERFACTUAL ACTION
        if action == "auto":
            resolved_action = "forbid" if target_player_id in baseline_squad_ids else "force"
        else:
            resolved_action = action.lower().strip()

        # 3. PRE-SOLVE ELIGIBILITY AUDIT
        from backend.ingestion.current_state import CurrentGameStateManager
        state_mgr = CurrentGameStateManager(self.db)
        elig_info = state_mgr.evaluate_player_eligibility(target_player)

        if resolved_action == "force" and not elig_info["is_optimizer_eligible"]:
            return {
                "target_player": {
                    "id": target_player.id,
                    "web_name": target_player.web_name,
                    "position": target_player.element_type,
                    "now_cost": target_player.now_cost,
                    "price_str": f"£{target_player.now_cost / 10.0:.1f}m"
                },
                "action": resolved_action,
                "feasible": False,
                "infeasible_reason": f"Player '{target_player.web_name}' is ineligible ({elig_info['reason']}). Cannot force into squad.",
                "baseline_objective": round(baseline_objective, 2),
                "counterfactual_objective": None,
                "objective_delta": None,
                "human_readable_explanation": f"Forcing '{target_player.web_name}' is infeasible because the player is currently ineligible ({elig_info['reason']})."
            }

        # 4. EXECUTE GLOBAL COUNTERFACTUAL MILP RE-OPTIMIZATION
        cf_locked = [target_player_id] if resolved_action == "force" else []
        cf_banned = [target_player_id] if resolved_action == "forbid" else []

        try:
            cf_res = self.solve_squad_selection(
                mode=mode,
                current_gw=current_gw,
                total_budget=total_budget,
                max_players_per_team=max_players_per_team,
                projection_source=projection_source,
                locked_player_ids=cf_locked,
                banned_player_ids=cf_banned,
                is_bench_boost=is_bench_boost
            )
            feasible = True
            infeasible_reason = None
        except Exception as e:
            feasible = False
            cf_res = None
            infeasible_reason = f"No legal FPL squad construction possible with constraint ({str(e)})"

        if not feasible or not cf_res:
            return {
                "target_player": {
                    "id": target_player.id,
                    "web_name": target_player.web_name,
                    "position": target_player.element_type,
                    "now_cost": target_player.now_cost,
                    "price_str": f"£{target_player.now_cost / 10.0:.1f}m"
                },
                "action": resolved_action,
                "feasible": False,
                "infeasible_reason": infeasible_reason,
                "baseline_objective": round(baseline_objective, 2),
                "counterfactual_objective": None,
                "objective_delta": None,
                "human_readable_explanation": f"Applying constraint '{resolved_action.upper()} {target_player.web_name}' produces no legal squad due to budget or formation limits."
            }

        # 5. SQUAD & OBJECTIVE DELTA CALCULATION
        cf_squad = cf_res.get("starting_11", []) + cf_res.get("bench", [])
        cf_squad_ids = {p["id"] for p in cf_squad}
        cf_starter_ids = {p["id"] for p in cf_res.get("starting_11", [])}
        cf_bench_ids = {p["id"] for p in cf_res.get("bench", [])}

        cf_objective = cf_res["current_gw_starting_xi_xp"] + cf_res["captain_contribution_xp"] if not is_bench_boost else cf_res["total_current_gw_xp"]
        objective_delta = round(cf_objective - baseline_objective, 2)
        baseline_stage1_obj = float(baseline.get("stage1_objective_value", baseline_objective))
        cf_stage1_obj = float(cf_res.get("stage1_objective_value", cf_objective))
        stage1_objective_delta = round(cf_stage1_obj - baseline_stage1_obj, 2)

        removed_ids = baseline_squad_ids - cf_squad_ids
        added_ids = cf_squad_ids - baseline_squad_ids
        starter_swaps_in_ids = cf_starter_ids - baseline_starter_ids
        starter_swaps_out_ids = baseline_starter_ids - cf_starter_ids

        players_map = {p.id: p for p in self.db.query(Player).filter(Player.id.in_(list(baseline_squad_ids | cf_squad_ids))).all()}

        removed_players = [{"id": pid, "web_name": players_map[pid].web_name, "position": players_map[pid].element_type, "price_str": f"£{players_map[pid].now_cost/10:.1f}m"} for pid in removed_ids if pid in players_map]
        added_players = [{"id": pid, "web_name": players_map[pid].web_name, "position": players_map[pid].element_type, "price_str": f"£{players_map[pid].now_cost/10:.1f}m"} for pid in added_ids if pid in players_map]
        starter_swaps_in = [{"id": pid, "web_name": players_map[pid].web_name, "position": players_map[pid].element_type} for pid in starter_swaps_in_ids if pid in players_map]
        starter_swaps_out = [{"id": pid, "web_name": players_map[pid].web_name, "position": players_map[pid].element_type} for pid in starter_swaps_out_ids if pid in players_map]

        captain_changed = (baseline.get("captain", {}).get("id") != cf_res.get("captain", {}).get("id"))
        vice_captain_changed = (baseline.get("vice_captain", {}).get("id") != cf_res.get("vice_captain", {}).get("id"))
        formation_changed = (baseline.get("formation") != cf_res.get("formation"))

        # 6. FORMULATE HUMAN-READABLE EXPLANATION WITH MARGINAL XP & CONSTRAINT BREAKDOWN
        swaps_in_str = ", ".join(f"{p['web_name']}" for p in starter_swaps_in) if starter_swaps_in else "None"
        swaps_out_str = ", ".join(f"{p['web_name']}" for p in starter_swaps_out) if starter_swaps_out else "None"
        cap_note = (
            f" Captaincy shifts from {baseline.get('captain', {}).get('web_name')} "
            f"(+{baseline.get('captain_contribution_xp', 0.0):.2f} xP) to "
            f"{cf_res.get('captain', {}).get('web_name')} (+{cf_res.get('captain_contribution_xp', 0.0):.2f} xP)."
            if captain_changed else
            f" Captaincy remains on {baseline.get('captain', {}).get('web_name')} (+{cf_res.get('captain_contribution_xp', 0.0):.2f} xP)."
        )

        if resolved_action == "force":
            if objective_delta < 0:
                explanation = (
                    f"Player '{target_player.web_name}' (£{target_player.now_cost/10:.1f}m) is not in the baseline optimal squad. "
                    f"Forcing '{target_player.web_name}' into the squad requires compensating structural changes under the £{total_budget/10:.1f}m budget "
                    f"(XI in: {swaps_in_str}; XI out: {swaps_out_str}). "
                    f"The best legal squad containing '{target_player.web_name}' projects {abs(objective_delta):.2f} xP lower "
                    f"({cf_objective:.2f} vs {baseline_objective:.2f} xP) than the unrestricted optimum.{cap_note}"
                )
            else:
                explanation = (
                    f"Forcing '{target_player.web_name}' (£{target_player.now_cost/10:.1f}m) into the squad produces an alternative legal squad "
                    f"with {objective_delta:+.2f} xP difference ({cf_objective:.2f} vs {baseline_objective:.2f} xP; "
                    f"XI in: {swaps_in_str}; XI out: {swaps_out_str}).{cap_note}"
                )
        else: # "forbid"
            if objective_delta < 0:
                explanation = (
                    f"Player '{target_player.web_name}' (£{target_player.now_cost/10:.1f}m) is selected in the baseline optimal squad. "
                    f"Forbidding '{target_player.web_name}' forces a global squad restructure (XI in: {swaps_in_str}; XI out: {swaps_out_str}). "
                    f"The best alternative squad without '{target_player.web_name}' projects {abs(objective_delta):.2f} xP lower "
                    f"({cf_objective:.2f} vs {baseline_objective:.2f} xP).{cap_note}"
                )
            else:
                explanation = (
                    f"Forbidding '{target_player.web_name}' (£{target_player.now_cost/10:.1f}m) produces an alternative legal squad "
                    f"with {objective_delta:+.2f} xP difference ({cf_objective:.2f} vs {baseline_objective:.2f} xP; "
                    f"XI in: {swaps_in_str}; XI out: {swaps_out_str}).{cap_note}"
                )

        return {
            "target_player": {
                "id": target_player.id,
                "web_name": target_player.web_name,
                "position": target_player.element_type,
                "now_cost": target_player.now_cost,
                "price_str": f"£{target_player.now_cost / 10.0:.1f}m"
            },
            "action": resolved_action,
            "feasible": True,
            "infeasible_reason": None,
            "baseline_objective": round(baseline_objective, 2),
            "counterfactual_objective": round(cf_objective, 2),
            "objective_delta": objective_delta,
            "gw0_xi_cap_delta": objective_delta,
            "baseline_stage1_objective": round(baseline_stage1_obj, 2),
            "counterfactual_stage1_objective": round(cf_stage1_obj, 2),
            "stage1_objective_delta": stage1_objective_delta,
            "opportunity_cost_xp": abs(objective_delta),
            "squad_changes": {
                "removed_players": removed_players,
                "added_players": added_players,
                "starter_swaps_in": starter_swaps_in,
                "starter_swaps_out": starter_swaps_out,
                "captain_changed": captain_changed,
                "baseline_captain": baseline.get("captain", {}).get("web_name"),
                "counterfactual_captain": cf_res.get("captain", {}).get("web_name"),
                "vice_captain_changed": vice_captain_changed,
                "baseline_vice_captain": baseline.get("vice_captain", {}).get("web_name"),
                "counterfactual_vice_captain": cf_res.get("vice_captain", {}).get("web_name"),
                "formation_changed": formation_changed,
                "baseline_formation": baseline.get("formation"),
                "counterfactual_formation": cf_res.get("formation")
            },
            "human_readable_explanation": explanation,
            "baseline_result": baseline,
            "counterfactual_result": cf_res
        }
