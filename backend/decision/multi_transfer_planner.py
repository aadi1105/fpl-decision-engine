"""
Product Development P1 — Intelligent Multi-Transfer Planner.

Jointly optimizes 0..K transfers simultaneously using OR-Tools MILP (`pywraplp` CBC/SCIP)
grounded in the manager's authoritative state (15-player squad, actual FPL selling prices,
bank, available free transfers, confirmed/draft transfers, and active chip rules).

Key properties:
  - Jointly solves multi-transfer combinations (e.g., downgrade in one position funding
    an upgrade in another, or freeing a 3-per-club slot) rather than greedily picking top
    single transfers.
  - Optimizes per-GW Starting XI, formation, and captaincy across configurable horizons:
      * NEXT_GW (1 GW)
      * SHORT_TERM (2 GWs)
      * MEDIUM_TERM (4 GWs, default)
  - Strictly enforces official FPL rules: 15 players, 2 GKP / 5 DEF / 5 MID / 3 FWD,
    max 3 per club, exact selling-price pooled budget, and player availability/eligibility.
  - Transparently separates Gross xP Gain, Transfer Hit Cost (-4 pts per paid transfer,
    0 on Wildcard/Free Hit), Net xP Gain, and Horizon-Derived FT Flexibility Value.
  - Pure read-only evaluation: NEVER modifies DB, Actual Squad, or FPL account.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ortools.linear_solver import pywraplp
from sqlalchemy.orm import Session

from backend.config import settings
from backend.decision.decision_engine import DecisionState, DecisionStateEngine
from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
from backend.ingestion.current_state import CurrentGameStateManager
from backend.models import Fixture, Gameweek, GameweekTeamSnapshot, Player, PlayerProjection, Team
from backend.optimizer.squad_optimizer import _estimate_play_probs_from_xmins
from backend.user.user_squad import UserSquadManager

logger = logging.getLogger("multi_transfer_planner")

# Horizon decay schedules in real GW0-equivalent FPL points so one-time -4 hits
# are directly comparable to multi-GW cumulative xP gains without distortion.
HORIZON_CONFIG: Dict[str, Dict[str, Any]] = {
    "NEXT_GW": {
        "mode": "NEXT_GW",
        "label": "Next GW (1 GW)",
        "num_gws": 1,
        "decay_weights": [1.00],
        "bench_lambda": 0.02,
        "ft_horizon_scale": 0.0,  # Pure 1-GW focus: zero future carry-over bonus
    },
    "SHORT_TERM": {
        "mode": "SHORT_TERM",
        "label": "Short Term (2 GWs)",
        "num_gws": 2,
        "decay_weights": [1.00, 0.85],
        "bench_lambda": 0.08,
        "ft_horizon_scale": 0.55,
    },
    "MEDIUM_TERM": {
        "mode": "MEDIUM_TERM",
        "label": "Medium Term (4 GWs)",
        "num_gws": 4,
        "decay_weights": [1.00, 0.85, 0.72, 0.61],
        "bench_lambda": 0.09,
        "ft_horizon_scale": 1.00,
    },
}

MODE_ALIASES: Dict[str, str] = {
    "NEXT_GW": "NEXT_GW",
    "SINGLE_GW": "NEXT_GW",
    "CURRENT_GW_ONLY": "NEXT_GW",
    "1GW": "NEXT_GW",
    "MODE_1": "NEXT_GW",
    "SHORT_TERM": "SHORT_TERM",
    "CURRENT_GW_PLUS_1": "SHORT_TERM",
    "2GW": "SHORT_TERM",
    "MODE_2": "SHORT_TERM",
    "MEDIUM_TERM": "MEDIUM_TERM",
    "CURRENT_GW_PLUS_3": "MEDIUM_TERM",
    "4GW": "MEDIUM_TERM",
    "MODE_3": "MEDIUM_TERM",
}

POS_QUOTAS: Dict[str, int] = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
# Keep candidate pool rich enough for exact global optimality while solving in <100ms per k.
CANDIDATE_TOP_PER_POS: Dict[str, int] = {"GKP": 18, "DEF": 45, "MID": 55, "FWD": 32}
CANDIDATE_CHEAP_ENABLERS_PER_POS: Dict[str, int] = {"GKP": 6, "DEF": 12, "MID": 12, "FWD": 8}

FT_DIMINISHING_WEIGHTS: Tuple[float, ...] = (1.00, 0.75, 0.56, 0.42)


def _normalize_mode(mode: Optional[str]) -> str:
    raw = (mode or "MEDIUM_TERM").strip().upper()
    return MODE_ALIASES.get(raw, "MEDIUM_TERM")


def _fmt_price(tenths: Optional[int]) -> str:
    val = int(tenths or 0)
    return f"£{val / 10.0:.1f}m"


def _strategy_label(num_transfers: int, free_transfers: int, active_chip: Optional[str], is_unlimited: bool = False) -> str:
    chip_norm = (active_chip or "").strip().lower()
    if is_unlimited:
        return "Wildcard Rebuild" if chip_norm == "wildcard" else "Free Hit Rebuild"
    if num_transfers == 0:
        return "Roll Transfers" if free_transfers > 0 else "Hold Squad"
    paid = max(0, num_transfers - free_transfers) if chip_norm not in ("wildcard", "freehit") else 0
    if paid > 0:
        return f"{num_transfers} Transfer{'s' if num_transfers > 1 else ''} (-{paid * 4} Hit)"
    if num_transfers == 1:
        return "1 Free Transfer" if free_transfers == 1 else "1 FT (Bank Remainder)"
    if num_transfers == free_transfers:
        return f"Use All {num_transfers} FTs"
    return f"Use {num_transfers} of {free_transfers} FTs"


class MultiTransferPlanner:
    """
    Joint multi-transfer FPL decision planner built on DecisionStateEngine + OR-Tools MILP.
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

    def _load_horizon_data(
        self,
        horizon_gws: List[int],
        decay_weights: List[float],
    ) -> Dict[str, Any]:
        """Load players, teams, horizon projections, xMins, and fixture metadata once."""
        players: List[Player] = self.db.query(Player).all()
        players_by_id: Dict[int, Player] = {int(p.id): p for p in players}
        teams_by_id: Dict[int, Team] = {int(t.id): t for t in self.db.query(Team).all()}

        projs: List[PlayerProjection] = (
            self.db.query(PlayerProjection)
            .filter(
                PlayerProjection.gameweek_id.in_(horizon_gws),
                PlayerProjection.source == "internal",
            )
            .all()
        )
        xp_by_player_gw: Dict[int, Dict[int, float]] = {pid: {} for pid in players_by_id}
        xmins_by_player_gw: Dict[int, Dict[int, float]] = {pid: {} for pid in players_by_id}
        for pr in projs:
            pid = int(pr.player_id)
            gw = int(pr.gameweek_id)
            if pid in xp_by_player_gw:
                xp_by_player_gw[pid][gw] = float(pr.expected_points or 0.0)
                xmins_by_player_gw[pid][gw] = float(pr.expected_minutes or 0.0)

        # Fixtures per (team_id, gw) for runway explanations, FDR, BGW/DGW detection
        fixtures = (
            self.db.query(Fixture)
            .filter(Fixture.event_id.in_(horizon_gws))
            .order_by(Fixture.event_id.asc(), Fixture.kickoff_time.asc(), Fixture.id.asc())
            .all()
        )
        team_gw_fixtures: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}
        for fx in fixtures:
            if fx.event_id is None:
                continue
            gw = int(fx.event_id)
            h_team = teams_by_id.get(int(fx.team_h_id))
            a_team = teams_by_id.get(int(fx.team_a_id))
            h_short = h_team.short_name if h_team else str(fx.team_h_id)
            a_short = a_team.short_name if a_team else str(fx.team_a_id)
            team_gw_fixtures.setdefault((int(fx.team_h_id), gw), []).append(
                {
                    "fixture_id": int(fx.id),
                    "gw": gw,
                    "opponent_short": a_short,
                    "is_home": True,
                    "label": f"{a_short} (H)",
                    "difficulty": int(fx.team_h_difficulty or 3),
                }
            )
            team_gw_fixtures.setdefault((int(fx.team_a_id), gw), []).append(
                {
                    "fixture_id": int(fx.id),
                    "gw": gw,
                    "opponent_short": h_short,
                    "is_home": False,
                    "label": f"{h_short} (A)",
                    "difficulty": int(fx.team_a_difficulty or 3),
                }
            )

        gw0 = horizon_gws[0]
        discounted_xp: Dict[int, float] = {}
        raw_sum_xp: Dict[int, float] = {}
        play_probs_by_gw: Dict[Tuple[int, int], float] = {}

        # Check which GWs have any persisted projections so fallback handles partial DB fixtures in tests
        populated_gws = {
            gw for gw in horizon_gws if any(gw in gw_map for gw_map in xp_by_player_gw.values())
        }

        for pid in players_by_id:
            gw0_xp = xp_by_player_gw[pid].get(gw0, 0.0)
            gw0_xm = xmins_by_player_gw[pid].get(gw0, 0.0)
            disc = 0.0
            rsum = 0.0
            for gw, w in zip(horizon_gws, decay_weights):
                if gw in xp_by_player_gw[pid]:
                    val = xp_by_player_gw[pid][gw]
                    xm = xmins_by_player_gw[pid].get(gw, gw0_xm)
                elif gw not in populated_gws:
                    val = gw0_xp
                    xm = gw0_xm
                else:
                    val = 0.0
                    xm = 0.0
                xp_by_player_gw[pid][gw] = val
                xmins_by_player_gw[pid][gw] = xm
                disc += w * val
                rsum += val
                play_probs_by_gw[(pid, gw)] = _estimate_play_probs_from_xmins(xm)["p_play"]
            discounted_xp[pid] = round(disc, 4)
            raw_sum_xp[pid] = round(rsum, 4)

        return {
            "players_by_id": players_by_id,
            "teams_by_id": teams_by_id,
            "xp_by_player_gw": xp_by_player_gw,
            "xmins_by_player_gw": xmins_by_player_gw,
            "play_probs_by_gw": play_probs_by_gw,
            "discounted_xp": discounted_xp,
            "raw_sum_xp": raw_sum_xp,
            "team_gw_fixtures": team_gw_fixtures,
        }

    def _select_candidate_pool(
        self,
        base_state: DecisionState,
        data: Dict[str, Any],
        horizon_gws: List[int],
    ) -> Tuple[List[Player], Dict[int, Dict[str, Any]]]:
        """
        Keep ALL owned squad players plus the highest-value & cheapest-enabler eligible
        non-owned players per position so OR-Tools solves every k globally in <100ms.
        """
        state_mgr = CurrentGameStateManager(self.db)
        players_by_id: Dict[int, Player] = data["players_by_id"]
        discounted_xp: Dict[int, float] = data["discounted_xp"]
        xp_by_player_gw: Dict[int, Dict[int, float]] = data["xp_by_player_gw"]
        team_gw_fixtures = data["team_gw_fixtures"]
        gw0 = horizon_gws[0]

        owned_set = set(int(pid) for pid in base_state.current_squad_ids)
        elig_map: Dict[int, Dict[str, Any]] = {}
        by_pos_non_owned: Dict[str, List[Player]] = {"GKP": [], "DEF": [], "MID": [], "FWD": []}

        for pid, p in players_by_id.items():
            elig = state_mgr.evaluate_player_eligibility(p)
            elig_map[pid] = elig
            if pid in owned_set:
                continue
            if not elig.get("is_optimizer_eligible", False):
                continue
            # Also skip players with zero fixtures across the entire horizon and zero projected points
            has_any_fixture = any(team_gw_fixtures.get((int(p.team_id), gw)) for gw in horizon_gws)
            if not has_any_fixture and discounted_xp.get(pid, 0.0) <= 0.0:
                continue
            pos = str(p.element_type)
            if pos in by_pos_non_owned:
                by_pos_non_owned[pos].append(p)

        pool_ids = set(owned_set)
        for pos, cands in by_pos_non_owned.items():
            # Top by discounted horizon xP
            top_xp = sorted(
                cands,
                key=lambda p: (discounted_xp.get(p.id, 0.0), xp_by_player_gw[p.id].get(gw0, 0.0), -int(p.now_cost or 0)),
                reverse=True,
            )[: CANDIDATE_TOP_PER_POS.get(pos, 40)]
            for p in top_xp:
                pool_ids.add(int(p.id))

            # Top by xP per £m value
            top_val = sorted(
                cands,
                key=lambda p: (discounted_xp.get(p.id, 0.0) / max(35, int(p.now_cost or 40)), discounted_xp.get(p.id, 0.0)),
                reverse=True,
            )[:20]
            for p in top_val:
                pool_ids.add(int(p.id))

            # Cheapest playing enablers (crucial for joint multi-transfer budget funding!)
            cheap_enablers = sorted(
                cands,
                key=lambda p: (int(p.now_cost or 999), -discounted_xp.get(p.id, 0.0)),
            )[: CANDIDATE_CHEAP_ENABLERS_PER_POS.get(pos, 10)]
            for p in cheap_enablers:
                pool_ids.add(int(p.id))

        pool_players = [players_by_id[pid] for pid in sorted(pool_ids) if pid in players_by_id]
        return pool_players, elig_map

    def _solve_joint_k_transfers(
        self,
        base_state: DecisionState,
        pool_players: List[Player],
        data: Dict[str, Any],
        horizon_gws: List[int],
        decay_weights: List[float],
        bench_lambda: float,
        exact_transfers: Optional[int],
        time_limit_seconds: float = 2.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Solve exact joint MILP for either `exact_transfers = k` (0..5) or `exact_transfers = None`
        (unlimited Wildcard / Free Hit rebuild).

        Optimizes squad selection x_p AND per-GW starting XI s_{p,t} + captaincy c_{p,t} across
        every GW t in `horizon_gws`, respecting exact selling prices, 2/5/5/3 positions, and max 3/club.
        """
        solver = pywraplp.Solver.CreateSolver("CBC")
        if solver is None:
            solver = pywraplp.Solver.CreateSolver("SCIP")
        if solver is None:
            raise RuntimeError("OR-Tools CBC/SCIP solver unavailable.")
        solver.SetTimeLimit(max(200, int(time_limit_seconds * 1000)))

        owned_set = set(int(pid) for pid in base_state.current_squad_ids)
        selling_prices = base_state.selling_prices or {}
        xp_by_player_gw = data["xp_by_player_gw"]
        xmins_by_player_gw = data["xmins_by_player_gw"]
        play_probs_by_gw = data["play_probs_by_gw"]

        chip_norm = (base_state.active_chip or "").strip().lower()
        n_gws = len(horizon_gws)

        x = {int(p.id): solver.BoolVar(f"x_{p.id}") for p in pool_players}
        s = {
            (int(p.id), t): solver.BoolVar(f"s_{p.id}_{t}")
            for p in pool_players
            for t in range(n_gws)
        }
        c = {
            (int(p.id), t): solver.BoolVar(f"c_{p.id}_{t}")
            for p in pool_players
            for t in range(n_gws)
        }

        # 1. Squad size == 15
        solver.Add(solver.Sum(x.values()) == settings.SQUAD_SIZE)

        # 2. Exact FPL position composition (2 GKP, 5 DEF, 5 MID, 3 FWD)
        by_pos: Dict[str, List[int]] = {"GKP": [], "DEF": [], "MID": [], "FWD": []}
        by_team: Dict[int, List[int]] = {}
        for p in pool_players:
            pid = int(p.id)
            by_pos.setdefault(str(p.element_type), []).append(pid)
            by_team.setdefault(int(p.team_id), []).append(pid)

        for pos, quota in POS_QUOTAS.items():
            solver.Add(solver.Sum(x[pid] for pid in by_pos.get(pos, [])) == quota)

        # 3. Max 3 players per Premier League club
        for team_pids in by_team.values():
            solver.Add(solver.Sum(x[pid] for pid in team_pids) <= settings.MAX_PLAYERS_PER_TEAM)

        # 4. Exact transfer count constraint (if not unlimited chip)
        sold_expr = solver.Sum(1 - x[pid] for pid in owned_set if pid in x)
        bought_expr = solver.Sum(x[pid] for pid in x if pid not in owned_set)
        if exact_transfers is not None:
            solver.Add(sold_expr == int(exact_transfers))
            solver.Add(bought_expr == int(exact_transfers))

        # 5. Exact FPL selling-price pooled budget constraint:
        #    sum_{j not in S0} buy_cost_j * x_j <= bank + sum_{i in S0} sell_price_i * (1 - x_i)
        #    <=> sum_{j not in S0} buy_cost_j * x_j + sum_{i in S0} sell_price_i * x_i <= bank + sum_{i in S0} sell_price_i
        total_sell_pool = sum(
            int(selling_prices.get(pid, data["players_by_id"][pid].now_cost))
            for pid in owned_set
            if pid in data["players_by_id"]
        )
        max_spend = int(base_state.bank) + total_sell_pool
        spend_terms = []
        for p in pool_players:
            pid = int(p.id)
            eff_cost = int(selling_prices.get(pid, p.now_cost)) if pid in owned_set else int(p.now_cost or 0)
            spend_terms.append(eff_cost * x[pid])
        solver.Add(solver.Sum(spend_terms) <= max_spend)

        # 6. Per-GW Starting XI, formation, and captaincy constraints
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

        # 7. Multi-GW discounted cumulative expected points objective
        obj_terms = []
        for t, (gw, w) in enumerate(zip(horizon_gws, decay_weights)):
            is_bb_gw0 = (t == 0 and chip_norm == "benchboost")
            is_tc_gw0 = (t == 0 and chip_norm == "triplecaptain")
            cap_mult = 2.0 if is_tc_gw0 else 1.0

            for p in pool_players:
                pid = int(p.id)
                xp_val = float(xp_by_player_gw[pid].get(gw, 0.0))
                p_play = float(play_probs_by_gw.get((pid, gw), 0.0))
                if is_bb_gw0:
                    # All 15 count in Bench Boost GW0
                    obj_terms.append(w * xp_val * x[pid])
                else:
                    b_coeff = bench_lambda * p_play * xp_val
                    # s_coeff * s + b_coeff * (x - s) = b_coeff * x + (s_coeff - b_coeff) * s
                    obj_terms.append(w * b_coeff * x[pid])
                    obj_terms.append(w * (xp_val - b_coeff) * s[(pid, t)])
                obj_terms.append(w * cap_mult * xp_val * c[(pid, t)])

        # Tiny deterministic tie-breaker preferring more remaining bank (£0.1m -> 1e-5) and higher GW0 xMins
        gw0 = horizon_gws[0]
        for p in pool_players:
            pid = int(p.id)
            eff_cost = int(selling_prices.get(pid, p.now_cost)) if pid in owned_set else int(p.now_cost or 0)
            xm0 = float(xmins_by_player_gw[pid].get(gw0, 0.0))
            obj_terms.append((-1e-5 * eff_cost + 1e-6 * xm0) * x[pid])

        solver.Maximize(solver.Sum(obj_terms))
        status = solver.Solve()
        if status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            return None

        selected_ids = [int(p.id) for p in pool_players if x[int(p.id)].solution_value() > 0.5]
        if len(selected_ids) != settings.SQUAD_SIZE:
            return None

        selected_set = set(selected_ids)
        out_ids = sorted(owned_set - selected_set)
        in_ids = sorted(selected_set - owned_set)

        # Compute exact resulting bank
        freed_sell = sum(int(selling_prices.get(pid, data["players_by_id"][pid].now_cost)) for pid in out_ids)
        spent_buy = sum(int(data["players_by_id"][pid].now_cost or 0) for pid in in_ids)
        resulting_bank = int(base_state.bank) + freed_sell - spent_buy
        if resulting_bank < 0:
            return None

        # Extract per-GW lineup, captain, formation, and exact scores
        per_gw_breakdown: List[Dict[str, Any]] = []
        gross_discounted_xi_xp = 0.0
        gross_raw_xi_xp = 0.0
        gross_bench_weighted_xp = 0.0
        gw0_starters: List[int] = []
        gw0_bench: List[int] = []
        gw0_cap_id: Optional[int] = None
        gw0_vc_id: Optional[int] = None
        gw0_formation = "3-4-3"

        for t, (gw, w) in enumerate(zip(horizon_gws, decay_weights)):
            st_ids = [pid for pid in selected_ids if s[(pid, t)].solution_value() > 0.5]
            bn_ids = [pid for pid in selected_ids if pid not in set(st_ids)]
            cap_id = next((pid for pid in st_ids if c[(pid, t)].solution_value() > 0.5), st_ids[0] if st_ids else None)

            # Sort starters by position order (GKP, DEF, MID, FWD) & bench by GKP first then xP desc
            pos_rank = {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}
            st_ids.sort(key=lambda pid: (pos_rank.get(str(data["players_by_id"][pid].element_type), 9), -xp_by_player_gw[pid].get(gw, 0.0), pid))
            bn_ids.sort(key=lambda pid: (0 if str(data["players_by_id"][pid].element_type) == "GKP" else 1, -xp_by_player_gw[pid].get(gw, 0.0), pid))

            is_bb_gw0 = (t == 0 and chip_norm == "benchboost")
            is_tc_gw0 = (t == 0 and chip_norm == "triplecaptain")
            cap_mult = 2.0 if is_tc_gw0 else 1.0

            xi_base = sum(xp_by_player_gw[pid].get(gw, 0.0) for pid in st_ids)
            cap_bonus = cap_mult * (xp_by_player_gw[cap_id].get(gw, 0.0) if cap_id else 0.0)
            bn_sum = sum(xp_by_player_gw[pid].get(gw, 0.0) for pid in bn_ids)
            gw_xi_total = xi_base + cap_bonus + (bn_sum if is_bb_gw0 else 0.0)

            bn_util = 0.0 if is_bb_gw0 else sum(
                bench_lambda * play_probs_by_gw.get((pid, gw), 0.0) * xp_by_player_gw[pid].get(gw, 0.0)
                for pid in bn_ids
            )

            gross_discounted_xi_xp += w * gw_xi_total
            gross_raw_xi_xp += gw_xi_total
            gross_bench_weighted_xp += w * bn_util

            n_def = sum(1 for pid in st_ids if str(data["players_by_id"][pid].element_type) == "DEF")
            n_mid = sum(1 for pid in st_ids if str(data["players_by_id"][pid].element_type) == "MID")
            n_fwd = sum(1 for pid in st_ids if str(data["players_by_id"][pid].element_type) == "FWD")
            form_str = f"{n_def}-{n_mid}-{n_fwd}"

            if t == 0:
                gw0_starters = st_ids
                gw0_bench = bn_ids
                gw0_cap_id = cap_id
                vc_pool = [pid for pid in st_ids if pid != cap_id]
                gw0_vc_id = max(vc_pool, key=lambda pid: xp_by_player_gw[pid].get(gw, 0.0)) if vc_pool else None
                gw0_formation = form_str

            per_gw_breakdown.append(
                {
                    "gw": gw,
                    "decay_weight": w,
                    "starting_xi_xp": round(gw_xi_total, 2),
                    "bench_xp": round(bn_sum, 2),
                    "captain_id": cap_id,
                    "captain_name": data["players_by_id"][cap_id].web_name if cap_id else None,
                    "formation": form_str,
                }
            )

        return {
            "solver_status": "OPTIMAL" if status == pywraplp.Solver.OPTIMAL else "FEASIBLE",
            "squad_ids": gw0_starters + gw0_bench,
            "starter_ids": gw0_starters,
            "bench_ids": gw0_bench,
            "captain_id": gw0_cap_id,
            "vice_captain_id": gw0_vc_id,
            "formation": gw0_formation,
            "out_ids": out_ids,
            "in_ids": in_ids,
            "num_transfers": len(out_ids),
            "resulting_bank": resulting_bank,
            "gross_horizon_xp": round(gross_discounted_xi_xp, 2),
            "gross_raw_sum_xp": round(gross_raw_xi_xp, 2),
            "bench_utility_xp": round(gross_bench_weighted_xp, 2),
            "immediate_gw_xp": per_gw_breakdown[0]["starting_xi_xp"] if per_gw_breakdown else 0.0,
            "per_gw_breakdown": per_gw_breakdown,
        }

    def _pair_transfers(
        self,
        out_ids: List[int],
        in_ids: List[int],
        base_state: DecisionState,
        data: Dict[str, Any],
        horizon_gws: List[int],
    ) -> List[Dict[str, Any]]:
        """
        Pair outgoing and incoming players by exact matching position (guaranteed 1-to-1
        since both squads satisfy 2/5/5/3), ordering by position and xP impact, and build
        rich per-transfer explanations including fixture runways, minutes, and interactions.
        """
        players_by_id = data["players_by_id"]
        teams_by_id = data["teams_by_id"]
        xp_by_player_gw = data["xp_by_player_gw"]
        xmins_by_player_gw = data["xmins_by_player_gw"]
        discounted_xp = data["discounted_xp"]
        team_gw_fixtures = data["team_gw_fixtures"]
        selling_prices = base_state.selling_prices or {}
        gw0 = horizon_gws[0]

        out_by_pos: Dict[str, List[int]] = {}
        in_by_pos: Dict[str, List[int]] = {}
        for pid in out_ids:
            out_by_pos.setdefault(str(players_by_id[pid].element_type), []).append(pid)
        for pid in in_ids:
            in_by_pos.setdefault(str(players_by_id[pid].element_type), []).append(pid)

        pairs: List[Tuple[int, int]] = []
        for pos in ("GKP", "DEF", "MID", "FWD"):
            outs = sorted(out_by_pos.get(pos, []), key=lambda pid: discounted_xp.get(pid, 0.0))
            ins = sorted(in_by_pos.get(pos, []), key=lambda pid: discounted_xp.get(pid, 0.0), reverse=True)
            for o_id, i_id in zip(outs, ins):
                pairs.append((o_id, i_id))

        # Precompute club counts in base squad to detect club-slot unlocking interactions
        base_team_counts: Dict[int, int] = {}
        for pid in base_state.current_squad_ids:
            if pid in players_by_id:
                tid = int(players_by_id[pid].team_id)
                base_team_counts[tid] = base_team_counts.get(tid, 0) + 1

        # Precompute per-pair net cash deltas to identify funding enablers vs funded upgrades
        pair_cash_deltas = []
        for o_id, i_id in pairs:
            sell_p = int(selling_prices.get(o_id, players_by_id[o_id].now_cost))
            buy_p = int(players_by_id[i_id].now_cost or 0)
            pair_cash_deltas.append((o_id, i_id, sell_p, buy_p, sell_p - buy_p))

        has_enabler = any(d > 0 for _, _, _, _, d in pair_cash_deltas)

        def _fixture_summary(team_id: int) -> Tuple[List[Dict[str, Any]], float, int, int]:
            runway = []
            diffs = []
            blanks = 0
            doubles = 0
            for gw in horizon_gws:
                fxs = team_gw_fixtures.get((int(team_id), gw), [])
                if not fxs:
                    blanks += 1
                    runway.append({"gw": gw, "label": "BLANK", "difficulty": 5, "is_blank": True, "is_double": False})
                else:
                    if len(fxs) >= 2:
                        doubles += 1
                    lbl = " + ".join(f["label"] for f in fxs)
                    avg_d = sum(f["difficulty"] for f in fxs) / len(fxs)
                    diffs.append(avg_d)
                    runway.append({"gw": gw, "label": lbl, "difficulty": round(avg_d, 1), "is_blank": False, "is_double": len(fxs) >= 2})
            mean_fdr = round(sum(diffs) / len(diffs), 2) if diffs else 3.0
            return runway, mean_fdr, blanks, doubles

        built: List[Dict[str, Any]] = []
        for o_id, i_id, sell_p, buy_p, cash_delta in pair_cash_deltas:
            p_out = players_by_id[o_id]
            p_in = players_by_id[i_id]
            t_out = teams_by_id.get(int(p_out.team_id))
            t_in = teams_by_id.get(int(p_in.team_id))

            out_runway, out_fdr, out_blanks, _ = _fixture_summary(int(p_out.team_id))
            in_runway, in_fdr, _, in_doubles = _fixture_summary(int(p_in.team_id))

            out_h_xp = round(discounted_xp.get(o_id, 0.0), 2)
            in_h_xp = round(discounted_xp.get(i_id, 0.0), 2)
            xp_delta = round(in_h_xp - out_h_xp, 2)
            out_gw0_xp = round(xp_by_player_gw[o_id].get(gw0, 0.0), 2)
            in_gw0_xp = round(xp_by_player_gw[i_id].get(gw0, 0.0), 2)
            out_xm0 = round(xmins_by_player_gw[o_id].get(gw0, 0.0), 1)
            in_xm0 = round(xmins_by_player_gw[i_id].get(gw0, 0.0), 1)

            # Build data-driven Why Out explanation
            why_out_parts: List[str] = []
            if p_out.status in ("i", "s", "u", "n"):
                status_words = {"i": "injured", "s": "suspended", "u": "unavailable", "n": "not in squad"}
                why_out_parts.append(f"currently {status_words.get(p_out.status, 'flagged')}")
            elif p_out.status == "d" or (p_out.chance_of_playing_next_round is not None and p_out.chance_of_playing_next_round < 100):
                why_out_parts.append(f"availability doubt ({p_out.chance_of_playing_next_round or 75}% chance)")
            if out_xm0 < 55.0:
                why_out_parts.append(f"low minutes security ({out_xm0:.0f} xMins)")
            if out_blanks > 0:
                why_out_parts.append(f"has {out_blanks} blank GW in horizon")
            elif out_fdr >= 3.5:
                why_out_parts.append(f"tougher fixture run (avg FDR {out_fdr:.1f})")
            if cash_delta > 0 and len(pairs) > 1:
                why_out_parts.append(f"frees {_fmt_price(cash_delta)} in selling funds to enable another upgrade")
            if not why_out_parts:
                why_out_parts.append(f"lower horizon output ({out_h_xp:.2f} xP over {len(horizon_gws)} GW{'s' if len(horizon_gws) > 1 else ''})")

            # Build data-driven Why In explanation
            why_in_parts: List[str] = []
            if xp_delta > 0:
                why_in_parts.append(f"projects +{xp_delta:.2f} horizon xP ({in_h_xp:.2f} vs {out_h_xp:.2f})")
            else:
                why_in_parts.append(f"strong budget enabler ({in_h_xp:.2f} horizon xP at {_fmt_price(buy_p)})")
            if in_doubles > 0:
                why_in_parts.append(f"plays {in_doubles} Double Gameweek{'s' if in_doubles > 1 else ''} in horizon")
            elif in_fdr + 0.35 <= out_fdr:
                why_in_parts.append(f"easier fixtures (avg FDR {in_fdr:.1f} vs {out_fdr:.1f})")
            if in_xm0 >= out_xm0 + 10.0:
                why_in_parts.append(f"stronger minutes security ({in_xm0:.0f} vs {out_xm0:.0f} xMins)")
            elif in_xm0 >= 75.0:
                why_in_parts.append(f"nailed starter ({in_xm0:.0f} xMins)")

            # Detect joint interaction notes when k >= 2
            interaction_note: Optional[str] = None
            if len(pairs) > 1:
                standalone_affordable = (int(base_state.bank) + sell_p - buy_p) >= 0
                standalone_club_blocked = (
                    int(p_in.team_id) != int(p_out.team_id)
                    and base_team_counts.get(int(p_in.team_id), 0) >= settings.MAX_PLAYERS_PER_TEAM
                )
                if not standalone_affordable and has_enabler:
                    shortfall = buy_p - (int(base_state.bank) + sell_p)
                    interaction_note = (
                        f"Unlocked jointly: unaffordable alone (short by {_fmt_price(shortfall)}), "
                        f"funded by cash freed elsewhere in this combination."
                    )
                elif standalone_club_blocked:
                    interaction_note = (
                        f"Unlocked jointly: frees a {t_in.short_name if t_in else ''} club slot "
                        f"by moving another player out of the same club."
                    )
                elif cash_delta > 0:
                    interaction_note = (
                        f"Funding leg: releases +{_fmt_price(cash_delta)} to support companion upgrade(s)."
                    )

            built.append(
                {
                    "position": str(p_out.element_type),
                    "player_out": {
                        "id": int(p_out.id),
                        "web_name": p_out.web_name,
                        "position": str(p_out.element_type),
                        "team_id": int(p_out.team_id),
                        "team_short": t_out.short_name if t_out else str(p_out.team_id),
                        "market_price": int(p_out.now_cost or 0),
                        "market_price_str": _fmt_price(p_out.now_cost),
                        "selling_price": sell_p,
                        "selling_price_str": _fmt_price(sell_p),
                        "status": p_out.status or "a",
                        "chance_of_playing": p_out.chance_of_playing_next_round,
                        "news": p_out.news or "",
                        "gw0_xp": out_gw0_xp,
                        "horizon_xp": out_h_xp,
                        "gw0_xmins": out_xm0,
                        "fixtures": out_runway,
                        "avg_fdr": out_fdr,
                    },
                    "player_in": {
                        "id": int(p_in.id),
                        "web_name": p_in.web_name,
                        "position": str(p_in.element_type),
                        "team_id": int(p_in.team_id),
                        "team_short": t_in.short_name if t_in else str(p_in.team_id),
                        "buying_price": buy_p,
                        "buying_price_str": _fmt_price(buy_p),
                        "status": p_in.status or "a",
                        "chance_of_playing": p_in.chance_of_playing_next_round,
                        "news": p_in.news or "",
                        "gw0_xp": in_gw0_xp,
                        "horizon_xp": in_h_xp,
                        "gw0_xmins": in_xm0,
                        "fixtures": in_runway,
                        "avg_fdr": in_fdr,
                    },
                    "cash_delta": cash_delta,
                    "cash_delta_str": f"{'+' if cash_delta >= 0 else '-'}{_fmt_price(abs(cash_delta))}",
                    "horizon_xp_delta": xp_delta,
                    "gw0_xp_delta": round(in_gw0_xp - out_gw0_xp, 2),
                    "why_out": f"Sell {p_out.web_name}: " + "; ".join(why_out_parts) + ".",
                    "why_in": f"Buy {p_in.web_name}: " + "; ".join(why_in_parts) + ".",
                    "interaction_note": interaction_note,
                }
            )

        # Put primary upgrades first, funding enablers second
        built.sort(key=lambda t: (-t["horizon_xp_delta"], t["cash_delta"]))
        return built

    def _compute_ft_flexibility_valuation(
        self,
        base_state: DecisionState,
        data: Dict[str, Any],
        horizon_gws: List[int],
        ft_horizon_scale: float,
        best_1ft_gross_gain: float,
    ) -> Dict[str, Any]:
        """
        Derive the value of retaining an extra Free Transfer from the planning horizon
        and current squad risk profile (avoiding arbitrary hardcoded constants).
        """
        players_by_id = data["players_by_id"]
        xmins_by_player_gw = data["xmins_by_player_gw"]
        team_gw_fixtures = data["team_gw_fixtures"]
        gw0 = horizon_gws[0]
        future_gws = horizon_gws[1:]

        flagged_count = 0
        low_xmins_starters = 0
        upcoming_tough_slots = 0
        upcoming_blanks = 0

        starter_set = set(int(pid) for pid in base_state.starter_ids)
        for pid in base_state.current_squad_ids:
            p = players_by_id.get(int(pid))
            if not p:
                continue
            if p.status in ("d", "i", "s", "u", "n") or (
                p.chance_of_playing_next_round is not None and p.chance_of_playing_next_round < 100
            ):
                flagged_count += 1
            if int(pid) in starter_set and xmins_by_player_gw[int(pid)].get(gw0, 0.0) < 60.0:
                low_xmins_starters += 1
            for fgw in future_gws[:2]:
                fxs = team_gw_fixtures.get((int(p.team_id), fgw), [])
                if not fxs:
                    upcoming_blanks += 1
                elif any(f["difficulty"] >= 4 for f in fxs):
                    upcoming_tough_slots += 1

        # Horizon-derived base option value of 1 genuinely banked FT entering next GW:
        # 1) Squad fragility (injuries/flags, rotation starters, upcoming blanks/tough swings)
        # 2) Empirical upgrade scale (20% of best 1-FT gross gain, reflecting value of acting next GW with fresh info)
        if ft_horizon_scale <= 0.0 or len(horizon_gws) <= 1:
            per_ft_base = 0.0
        else:
            fragility_component = (
                0.18 * min(4, flagged_count)
                + 0.14 * min(3, low_xmins_starters)
                + 0.08 * min(4, upcoming_blanks)
                + 0.025 * min(8, upcoming_tough_slots)
            )
            market_component = 0.18 * max(0.0, min(4.0, float(best_1ft_gross_gain)))
            raw_val = ft_horizon_scale * (0.25 + fragility_component + market_component)
            per_ft_base = round(max(0.25, min(1.45, raw_val)), 2)

        def _banked_value(resulting_next_gw_fts: int, chip_norm: str) -> float:
            if chip_norm in ("wildcard", "freehit") or per_ft_base <= 0.0:
                return 0.0
            # Baseline is 1 FT next GW (every manager gets at least 1 FT normally).
            # Value accrues for each *additional* banked FT above 1 (up to 4 extra, i.e., 5 FT cap).
            extra_banked = max(0, min(4, int(resulting_next_gw_fts) - 1))
            total = sum(per_ft_base * FT_DIMINISHING_WEIGHTS[i] for i in range(extra_banked))
            return round(total, 2)

        return {
            "per_ft_base_value_xp": per_ft_base,
            "horizon_scale": ft_horizon_scale,
            "squad_signals": {
                "flagged_or_doubtful_players": flagged_count,
                "low_xmins_starters": low_xmins_starters,
                "upcoming_blanks_in_next_2_gws": upcoming_blanks,
                "upcoming_tough_fdr_slots": upcoming_tough_slots,
            },
            "diminishing_weights": list(FT_DIMINISHING_WEIGHTS),
            "assumptions": (
                "Pure 1-GW horizon sets future FT retention value to 0.00 xP (strictly next-GW scoring)."
                if per_ft_base == 0.0
                else (
                    f"Derived from {len(horizon_gws)}-GW horizon: base {per_ft_base:.2f} xP per extra banked FT "
                    f"(from {flagged_count} flagged player(s), {low_xmins_starters} rotation starter(s), "
                    f"upcoming fixture swings, and current market upgrade spread), with diminishing weights "
                    f"{list(FT_DIMINISHING_WEIGHTS)} up to the 5-FT cap (0 value for FTs wasted at 5-FT cap)."
                )
            ),
            "_calc_fn": _banked_value,
        }

    def _get_current_gw_transfers_info(
        self,
        base_state: DecisionState,
        use_draft: bool,
    ) -> Dict[str, Any]:
        """Gather confirmed transfers already made in current GW + pending draft transfers."""
        confirmed_gw_transfers = 0
        if base_state.fpl_entry_id is not None:
            snap = (
                self.db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.fpl_entry_id == int(base_state.fpl_entry_id),
                    GameweekTeamSnapshot.gameweek_id == int(base_state.current_gameweek),
                )
                .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                .first()
            )
            if snap and snap.transfers_count is not None:
                confirmed_gw_transfers = int(snap.transfers_count)

        mgr = UserSquadManager(self.db)
        draft_hist = mgr._load_draft_transfer_history()
        pending_draft_transfers = list(draft_hist.get("transfers", [])) if use_draft else []
        pending_draft_hit_pts = int(draft_hist.get("cumulative_hit_pts", 0)) if use_draft else 0

        gw_obj = self.db.query(Gameweek).filter(Gameweek.id == int(base_state.target_gameweek)).first()
        next_deadline = gw_obj.deadline_time.isoformat() + "Z" if (gw_obj and gw_obj.deadline_time) else None

        return {
            "confirmed_transfers_current_gw": confirmed_gw_transfers,
            "pending_draft_transfers_count": len(pending_draft_transfers),
            "pending_draft_transfers": pending_draft_transfers,
            "pending_draft_hit_pts": pending_draft_hit_pts,
            "next_deadline_utc": next_deadline,
        }

    def generate_transfer_plan(
        self,
        fpl_entry_id: Optional[int] = None,
        target_gw: Optional[int] = None,
        mode: str = "MEDIUM_TERM",
        use_draft: bool = False,
        include_hits: bool = True,
        max_extra_hits: int = 1,
        max_transfers: Optional[int] = None,
        chip_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate 0..K jointly-optimized transfer strategies and recommend the best overall plan.
        """
        t0 = time.time()
        norm_mode = _normalize_mode(mode)
        h_cfg = HORIZON_CONFIG[norm_mode]

        base_state = self.state_engine.build_decision_state(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft,
        )

        # Allow read-only chip simulation (e.g. testing Wildcard / Free Hit) without mutating DB
        effective_chip = chip_override if chip_override is not None else base_state.active_chip
        chip_norm = (effective_chip or "").strip().lower()
        if chip_norm in ("", "none"):
            chip_norm = ""
            effective_chip = None
        if chip_override is not None:
            base_state.active_chip = effective_chip

        tgt_gw = int(base_state.target_gameweek)
        horizon_gws = [tgt_gw + i for i in range(h_cfg["num_gws"]) if (tgt_gw + i) <= 38]
        if not horizon_gws:
            horizon_gws = [tgt_gw]
        decay_weights = h_cfg["decay_weights"][: len(horizon_gws)]

        meta_info = self._get_current_gw_transfers_info(base_state, use_draft=use_draft)

        # Guard against missing or incomplete manager squad (e.g. unconfigured DB or < 15 picks)
        if len(base_state.current_squad_ids) != settings.SQUAD_SIZE:
            return {
                "status": "UNAVAILABLE_SQUAD",
                "message": (
                    f"Cannot build transfer plan: expected {settings.SQUAD_SIZE} squad players, "
                    f"found {len(base_state.current_squad_ids)} ({base_state.squad_source})."
                ),
                "target_gameweek": tgt_gw,
                "current_gameweek": int(base_state.current_gameweek),
                "mode": norm_mode,
                "horizon_label": h_cfg["label"],
                "horizon_gameweeks": horizon_gws,
                "horizon_decay_weights": decay_weights,
                "transfer_allowance": {
                    "fpl_entry_id": base_state.fpl_entry_id,
                    "squad_source": base_state.squad_source,
                    "free_transfers": int(base_state.free_transfers),
                    "bank": int(base_state.bank),
                    "bank_str": _fmt_price(base_state.bank),
                    "squad_value": int(base_state.squad_value),
                    "squad_value_str": _fmt_price(base_state.squad_value),
                    "selling_value": int(base_state.selling_value),
                    "selling_value_str": _fmt_price(base_state.selling_value),
                    "active_chip": effective_chip,
                    "available_chips": list(base_state.available_chips),
                    "used_chips": list(base_state.used_chips),
                    **meta_info,
                },
                "recommended_plan": None,
                "alternative_plans": [],
                "flexibility_valuation": None,
                "performance_metrics": {"computation_time_seconds": round(time.time() - t0, 3)},
            }

        data = self._load_horizon_data(horizon_gws=horizon_gws, decay_weights=decay_weights)
        pool_players, _ = self._select_candidate_pool(base_state=base_state, data=data, horizon_gws=horizon_gws)

        cur_ft = max(0, min(5, int(base_state.free_transfers)))
        is_unlimited_chip = chip_norm in ("wildcard", "freehit")

        # Determine exact transfer counts k to evaluate
        if is_unlimited_chip:
            k_schedule: List[Optional[int]] = [0, 1, 2, None]  # Hold, 1, 2, Full Unlimited Rebuild
        else:
            extra = max(0, int(max_extra_hits)) if include_hits else 0
            k_cap = min(5, cur_ft + extra)
            if max_transfers is not None:
                k_cap = min(k_cap, max(0, int(max_transfers)))
            k_schedule = list(range(0, k_cap + 1))

        # Solve Roll baseline (k=0) first
        sol_by_k: Dict[str, Optional[Dict[str, Any]]] = {}
        sol_0 = self._solve_joint_k_transfers(
            base_state=base_state,
            pool_players=pool_players,
            data=data,
            horizon_gws=horizon_gws,
            decay_weights=decay_weights,
            bench_lambda=float(h_cfg["bench_lambda"]),
            exact_transfers=0,
        )
        if sol_0 is None:
            raise RuntimeError("Baseline squad (k=0) could not be evaluated; verify squad composition.")
        sol_by_k["0"] = sol_0

        for k in k_schedule:
            if k == 0:
                continue
            key = "UNLIMITED" if k is None else str(k)
            sol_by_k[key] = self._solve_joint_k_transfers(
                base_state=base_state,
                pool_players=pool_players,
                data=data,
                horizon_gws=horizon_gws,
                decay_weights=decay_weights,
                bench_lambda=float(h_cfg["bench_lambda"]),
                exact_transfers=k,
            )

        base_gross_xp = sol_0["gross_horizon_xp"]
        base_bench_xp = sol_0["bench_utility_xp"]
        base_gw0_xp = sol_0["immediate_gw_xp"]
        sol_1 = sol_by_k.get("1")
        best_1ft_gross_gain = max(0.0, (sol_1["gross_horizon_xp"] - base_gross_xp)) if sol_1 else 0.0

        flex_info = self._compute_ft_flexibility_valuation(
            base_state=base_state,
            data=data,
            horizon_gws=horizon_gws,
            ft_horizon_scale=float(h_cfg["ft_horizon_scale"]),
            best_1ft_gross_gain=best_1ft_gross_gain,
        )
        calc_flex = flex_info.pop("_calc_fn")
        roll_next_fts = RollVsTransferEvaluator.compute_resulting_free_transfers(
            num_transfers=0,
            free_transfers=cur_ft,
            active_chip=effective_chip,
            roll_next_gw=True,
        )
        roll_flex_xp = calc_flex(roll_next_fts, chip_norm)

        # Build structured strategy plans for every feasible k
        plans: List[Dict[str, Any]] = []
        for k in k_schedule:
            key = "UNLIMITED" if k is None else str(k)
            sol = sol_by_k.get(key)
            if sol is None:
                continue
            actual_k = int(sol["num_transfers"])
            is_unlim = (k is None)
            if is_unlim and any(p["num_transfers"] == actual_k for p in plans):
                # Avoid duplicate row if unlimited rebuild happened to use <= 2 transfers
                continue

            hit_pts = RollVsTransferEvaluator.compute_transfer_hit_cost(
                num_transfers=actual_k,
                free_transfers=cur_ft,
                active_chip=effective_chip,
            )
            paid_transfers = 0 if is_unlimited_chip else max(0, actual_k - cur_ft)
            fts_used = 0 if is_unlimited_chip else min(cur_ft, actual_k)
            fts_remaining_now = cur_ft if is_unlimited_chip else max(0, cur_ft - actual_k)
            fts_next_gw = RollVsTransferEvaluator.compute_resulting_free_transfers(
                num_transfers=actual_k,
                free_transfers=cur_ft,
                active_chip=effective_chip,
                roll_next_gw=True,
            )
            wasted_at_cap = (not is_unlimited_chip) and (actual_k == 0) and (cur_ft >= 5)

            gross_gain = round(sol["gross_horizon_xp"] - base_gross_xp, 2)
            bench_gain = round(sol["bench_utility_xp"] - base_bench_xp, 2)
            net_gain_after_hits = round(gross_gain - hit_pts, 2)
            gw0_gross_gain = round(sol["immediate_gw_xp"] - base_gw0_xp, 2)
            gw0_net_gain = round(gw0_gross_gain - hit_pts, 2)

            plan_flex_xp = calc_flex(fts_next_gw, chip_norm)
            # Flexibility delta relative to Roll (<= 0 when spending FTs that could have been banked; 0 if capped at 5 FT)
            flex_delta_vs_roll = round(plan_flex_xp - roll_flex_xp, 2)
            # Overall decision score = net horizon gain after hits + bench cover gain + flexibility delta vs roll
            decision_score_vs_roll = round(net_gain_after_hits + bench_gain + flex_delta_vs_roll, 2)

            transfers_detailed = self._pair_transfers(
                out_ids=sol["out_ids"],
                in_ids=sol["in_ids"],
                base_state=base_state,
                data=data,
                horizon_gws=horizon_gws,
            )

            cap_id = sol["captain_id"]
            vc_id = sol["vice_captain_id"]
            cap_name = data["players_by_id"][cap_id].web_name if cap_id in data["players_by_id"] else None
            vc_name = data["players_by_id"][vc_id].web_name if vc_id in data["players_by_id"] else None
            roll_cap_id = sol_0["captain_id"]
            captain_changed = bool(cap_id is not None and cap_id != roll_cap_id)
            formation_changed = bool(sol["formation"] != sol_0["formation"])

            plans.append(
                {
                    "plan_id": f"plan_{key.lower()}",
                    "strategy_label": _strategy_label(actual_k, cur_ft, effective_chip, is_unlimited=is_unlim),
                    "is_unlimited_chip_plan": is_unlim,
                    "num_transfers": actual_k,
                    "free_transfers_used": fts_used,
                    "paid_transfers": paid_transfers,
                    "transfer_hit_cost_pts": hit_pts,
                    "free_transfers_remaining_now": fts_remaining_now,
                    "free_transfers_next_gw": fts_next_gw,
                    "wasted_ft_at_cap": wasted_at_cap,
                    "projected_horizon_xp": sol["gross_horizon_xp"],
                    "projected_raw_sum_xp": sol["gross_raw_sum_xp"],
                    "immediate_gw_xp": sol["immediate_gw_xp"],
                    "gross_xp_gain": gross_gain,
                    "net_xp_gain": net_gain_after_hits,
                    "bench_utility_gain": bench_gain,
                    "flexibility_value_xp": plan_flex_xp,
                    "flexibility_delta_vs_roll": flex_delta_vs_roll,
                    "decision_score_vs_roll": decision_score_vs_roll,
                    "immediate_gw_net_gain": gw0_net_gain,
                    "resulting_bank": sol["resulting_bank"],
                    "resulting_bank_str": _fmt_price(sol["resulting_bank"]),
                    "captain": {"id": cap_id, "web_name": cap_name} if cap_id else None,
                    "vice_captain": {"id": vc_id, "web_name": vc_name} if vc_id else None,
                    "formation": sol["formation"],
                    "captain_changed": captain_changed,
                    "formation_changed": formation_changed,
                    "resulting_squad_ids": sol["squad_ids"],
                    "resulting_starter_ids": sol["starter_ids"],
                    "resulting_bench_ids": sol["bench_ids"],
                    "transfers": transfers_detailed,
                    "per_gw_breakdown": sol["per_gw_breakdown"],
                    "solver_status": sol["solver_status"],
                }
            )

        # Rank all feasible plans by overall decision_score_vs_roll (tie-break: fewer transfers -> more bank)
        ranked = sorted(
            plans,
            key=lambda p: (
                p["decision_score_vs_roll"],
                p["net_xp_gain"],
                -p["num_transfers"],
                p["resulting_bank"],
            ),
            reverse=True,
        )
        for idx, p in enumerate(ranked, start=1):
            p["rank"] = idx
            p["is_recommended"] = (idx == 1)

        best = ranked[0]
        runner_up = ranked[1] if len(ranked) > 1 else None
        margin = round(best["decision_score_vs_roll"] - runner_up["decision_score_vs_roll"], 2) if runner_up else 0.0

        if runner_up is None or margin >= 1.25:
            conviction = "CLEAR"
            conviction_label = "Clear Edge"
        elif margin >= 0.45:
            conviction = "MODERATE"
            conviction_label = "Moderate Edge"
        else:
            conviction = "MARGINAL"
            conviction_label = "Close Call"

        # Build clear, honest executive rationale + why-fewer/roll comparison
        reasons: List[str] = []
        if best["num_transfers"] == 0:
            if cur_ft == 0:
                reasons.append("With 0 FTs available, no paid (-4) transfer clears the hit threshold over this horizon.")
            elif runner_up is not None:
                reasons.append(
                    f"Holding beats the best active move ({runner_up['strategy_label']}: "
                    f"{runner_up['net_xp_gain']:+.2f} net xP, {runner_up['flexibility_delta_vs_roll']:+.2f} FT flexibility) "
                    f"and carries {best['free_transfers_next_gw']} FT into GW{tgt_gw + 1}."
                )
            else:
                reasons.append(f"No legal improving transfer found; holding carries {best['free_transfers_next_gw']} FT into GW{tgt_gw + 1}.")
        else:
            move_summary = ", ".join(
                f"{t['player_out']['web_name']} → {t['player_in']['web_name']}"
                for t in best["transfers"]
            )
            hit_phrase = (
                f" after -{best['transfer_hit_cost_pts']} hit"
                if best["transfer_hit_cost_pts"] > 0
                else " for 0 hit pts"
            )
            reasons.append(
                f"{best['strategy_label']} ({move_summary}) delivers {best['net_xp_gain']:+.2f} net xP{hit_phrase} "
                f"over {h_cfg['label']} (GW{tgt_gw} immediate: {best['immediate_gw_net_gain']:+.2f} xP)."
            )
            if best["num_transfers"] >= 2:
                inter_notes = [t["interaction_note"] for t in best["transfers"] if t.get("interaction_note")]
                if inter_notes:
                    reasons.append(inter_notes[0])
                elif sol_1 is not None:
                    one_ft_net = round(sol_1["gross_horizon_xp"] - base_gross_xp - RollVsTransferEvaluator.compute_transfer_hit_cost(1, cur_ft, effective_chip), 2)
                    extra_gain = round(best["net_xp_gain"] - one_ft_net, 2)
                    reasons.append(
                        f"Jointly adds {extra_gain:+.2f} net xP beyond the best 1-transfer option while leaving {best['resulting_bank_str']} ITB."
                    )
            if best["captain_changed"] and best["captain"]:
                reasons.append(f"Upgrades GW{tgt_gw} captaincy to {best['captain']['web_name']}.")
            if cur_ft >= 5 and not is_unlimited_chip:
                reasons.append("At the 5-FT cap, using 1 transfer costs zero future FT capacity (still 5 FTs next GW).")

        if conviction == "MARGINAL" and runner_up is not None:
            reasons.append(
                f"Close call ({margin:+.2f} xP margin vs {runner_up['strategy_label']}): "
                f"both strategies are within projection noise — weigh personal risk preference."
            )

        # Explicit "why fewer transfers / rolling may be preferable" transparency note
        fewer_plans = [p for p in ranked if p["num_transfers"] < best["num_transfers"]]
        if best["num_transfers"] == 0:
            why_fewer_or_roll = (
                f"Rolling is already the top-ranked strategy, preserving {best['free_transfers_next_gw']} FT for "
                f"upcoming fixture swings or unexpected injuries."
            )
        elif fewer_plans:
            best_fewer = fewer_plans[0]
            why_fewer_or_roll = (
                f"Choosing {best_fewer['strategy_label']} instead gives {best_fewer['net_xp_gain']:+.2f} net xP "
                f"and banks {best_fewer['free_transfers_next_gw']} FT into GW{tgt_gw + 1} "
                f"(+{best_fewer['free_transfers_next_gw'] - best['free_transfers_next_gw']} extra FT vs recommended plan), "
                f"which can be preferable if you anticipate late injury news or want extra flexibility next week."
            )
        else:
            why_fewer_or_roll = "Rolling preserves maximum squad flexibility for future gameweeks."

        best["reasons"] = reasons
        best["why_fewer_or_roll"] = why_fewer_or_roll
        best["conviction"] = conviction
        best["conviction_label"] = conviction_label
        best["margin_over_runner_up"] = margin

        # Keep table ordered cleanly by transfer count (0, 1, 2, ..., UNLIMITED) for effortless comparison
        plans_by_count = sorted(plans, key=lambda p: (1 if p["is_unlimited_chip_plan"] else 0, p["num_transfers"]))

        # Potential hit exposure summary
        hit_exposure = (
            "0 pts (Wildcard active — unlimited free transfers)"
            if chip_norm == "wildcard"
            else (
                "0 pts (Free Hit active — unlimited free transfers, squad reverts next GW)"
                if chip_norm == "freehit"
                else (
                    "Any transfer incurs -4 pts (0 FTs available)"
                    if cur_ft == 0
                    else f"First {cur_ft} transfer{'s' if cur_ft > 1 else ''} free; -4 pts per additional transfer"
                )
            )
        )

        return {
            "status": "OK",
            "target_gameweek": tgt_gw,
            "current_gameweek": int(base_state.current_gameweek),
            "mode": norm_mode,
            "horizon_label": h_cfg["label"],
            "horizon_gameweeks": horizon_gws,
            "horizon_decay_weights": decay_weights,
            "available_horizons": [
                {"mode": k, "label": v["label"], "num_gws": v["num_gws"]}
                for k, v in HORIZON_CONFIG.items()
            ],
            "transfer_allowance": {
                "fpl_entry_id": base_state.fpl_entry_id,
                "squad_source": base_state.squad_source,
                "free_transfers": cur_ft,
                "bank": int(base_state.bank),
                "bank_str": _fmt_price(base_state.bank),
                "squad_value": int(base_state.squad_value),
                "squad_value_str": _fmt_price(base_state.squad_value),
                "selling_value": int(base_state.selling_value),
                "selling_value_str": _fmt_price(base_state.selling_value),
                "active_chip": effective_chip,
                "available_chips": list(base_state.available_chips),
                "used_chips": list(base_state.used_chips),
                "hit_exposure_summary": hit_exposure,
                **meta_info,
            },
            "recommended_plan": best,
            "runner_up_plan": runner_up,
            "conviction": conviction,
            "conviction_label": conviction_label,
            "margin_over_runner_up": margin,
            "reasons": reasons,
            "why_fewer_or_roll": why_fewer_or_roll,
            "alternative_plans": plans_by_count,
            "flexibility_valuation": flex_info,
            "performance_metrics": {
                "candidate_pool_size": len(pool_players),
                "plans_evaluated": len(plans),
                "computation_time_seconds": round(time.time() - t0, 3),
            },
        }
