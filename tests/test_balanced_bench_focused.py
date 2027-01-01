"""
Focused Test Suite (6 Targeted Tests) — Balanced Bench Optimizer Fix (GW18).

Covers:
  1. Correct starting XI vs bench expected-points accounting (no 15-player sum, zero duplicated credit).
  2. Probability-weighted automatic-substitution value (responds to real starter non-appearance risk).
  3. Formation-constrained substitution legality (3-DEF boundary requires DEF bench cover).
  4. Bench goalkeeper handling (bench GKP only covers starting GKP p_zero, never outfield slots).
  5. Double-gameweek bench coverage (evaluates DGW player across both fixtures via exact product p_zero).
  6. Exact GW18 regression scenario + fast diagnostics endpoint verification.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base, SessionLocal
from backend.models import (
    Fixture,
    Gameweek,
    Player,
    PlayerFixturePrediction,
    PlayerProjection,
    PredictionRun,
    Team,
)
from backend.optimizer.squad_optimizer import SquadOptimizer


def _make_isolated_db() -> Session:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


def _seed_controlled_pool(
    db: Session,
    *,
    starter_gk_p_zero: float = 0.04,
    starter_out_p_zero: float = 0.06,
    custom_players: Optional[List[Dict[str, Any]]] = None,
    dgw_player_id: Optional[int] = None,
) -> Dict[int, Player]:
    """Seed a clean 8-team, 4-GW (GW18..21) pool with deterministic projections and PFP rows."""
    dt = datetime(2026, 12, 26, 11, 0, 0)
    for tid in range(1, 9):
        db.add(Team(id=tid, name=f"Team{tid}", short_name=f"T{tid}", strength=3))
    for offset, gw in enumerate([18, 19, 20, 21]):
        db.add(
            Gameweek(
                id=gw,
                name=f"Gameweek {gw}",
                deadline_time=dt + timedelta(days=7 * offset),
                is_next=(offset == 0),
                finished=False,
            )
        )
        for pair_idx, (h, a) in enumerate([(1, 2), (3, 4), (5, 6), (7, 8)], start=1):
            db.add(
                Fixture(
                    id=gw * 100 + pair_idx,
                    event_id=gw,
                    team_h_id=h,
                    team_a_id=a,
                    kickoff_time=dt + timedelta(days=7 * offset),
                )
            )
    db.flush()

    run = PredictionRun(
        run_id="test_balanced_bench_run",
        season="2026-27",
        anchor_gw=18,
        end_gw=21,
        run_type="PRE_DEADLINE_CANONICAL_T2H",
        validity_tier="VERIFIED_PRE_DEADLINE",
        is_finalized=True,
        is_verified_pre_deadline=True,
        is_canonical_champion=True,
        model_version="test_v1",
    )
    db.add(run)
    db.flush()

    # Standard 24-player pool across 8 teams (guaranteed valid <=3/team)
    specs: List[Dict[str, Any]] = custom_players if custom_players is not None else [
        # GKPs
        {"id": 1, "name": "GkStart", "pos": "GKP", "tid": 1, "cost": 50, "xp": 4.2, "xm": 90.0, "p_zero": starter_gk_p_zero, "p_start": 1.0 - starter_gk_p_zero},
        {"id": 2, "name": "GkPlaySub", "pos": "GKP", "tid": 2, "cost": 46, "xp": 3.5, "xm": 90.0, "p_zero": 0.04, "p_start": 0.94},
        {"id": 3, "name": "GkCheapZero", "pos": "GKP", "tid": 3, "cost": 38, "xp": 0.0, "xm": 0.0, "p_zero": 1.0, "p_start": 0.0},
        # DEFs (5 needed: 3 starters + 2 bench candidates + alternatives)
        {"id": 10, "name": "DefStar1", "pos": "DEF", "tid": 1, "cost": 60, "xp": 5.0, "xm": 90.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 11, "name": "DefStar2", "pos": "DEF", "tid": 2, "cost": 60, "xp": 4.9, "xm": 90.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 12, "name": "DefStar3", "pos": "DEF", "tid": 3, "cost": 58, "xp": 4.7, "xm": 90.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 13, "name": "DefSubGood", "pos": "DEF", "tid": 4, "cost": 42, "xp": 3.4, "xm": 85.0, "p_zero": 0.05, "p_start": 0.92},
        {"id": 14, "name": "DefSubCheap", "pos": "DEF", "tid": 5, "cost": 38, "xp": 2.6, "xm": 80.0, "p_zero": 0.07, "p_start": 0.88},
        {"id": 15, "name": "DefZero", "pos": "DEF", "tid": 6, "cost": 38, "xp": 0.1, "xm": 5.0, "p_zero": 0.95, "p_start": 0.0},
        # MIDs (5 needed)
        {"id": 20, "name": "MidStar1", "pos": "MID", "tid": 4, "cost": 105, "xp": 6.8, "xm": 90.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 21, "name": "MidStar2", "pos": "MID", "tid": 5, "cost": 95, "xp": 6.2, "xm": 88.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 22, "name": "MidStar3", "pos": "MID", "tid": 6, "cost": 80, "xp": 5.4, "xm": 86.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 23, "name": "MidStar4", "pos": "MID", "tid": 7, "cost": 72, "xp": 5.0, "xm": 85.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 24, "name": "MidStar5", "pos": "MID", "tid": 8, "cost": 65, "xp": 4.6, "xm": 84.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 25, "name": "MidCheap", "pos": "MID", "tid": 1, "cost": 45, "xp": 2.4, "xm": 75.0, "p_zero": 0.10, "p_start": 0.80},
        # FWDs (3 needed)
        {"id": 30, "name": "FwdCap", "pos": "FWD", "tid": 7, "cost": 140, "xp": 7.5, "xm": 90.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 31, "name": "FwdStar2", "pos": "FWD", "tid": 8, "cost": 75, "xp": 5.2, "xm": 86.0, "p_zero": starter_out_p_zero, "p_start": 1.0 - starter_out_p_zero},
        {"id": 32, "name": "FwdSubPlay", "pos": "FWD", "tid": 2, "cost": 55, "xp": 3.2, "xm": 78.0, "p_zero": 0.08, "p_start": 0.82},
        {"id": 33, "name": "FwdSubCheap", "pos": "FWD", "tid": 3, "cost": 42, "xp": 0.5, "xm": 12.0, "p_zero": 0.72, "p_start": 0.05},
    ]

    p_map: Dict[int, Player] = {}
    for sp in specs:
        p = Player(
            id=sp["id"],
            web_name=sp["name"],
            element_type=sp["pos"],
            team_id=sp["tid"],
            now_cost=sp["cost"],
            status="a",
            chance_of_playing_next_round=100,
            minutes=1200 if sp["xm"] >= 50 else 50,
        )
        db.add(p)
        p_map[sp["id"]] = p

        for gw in [18, 19, 20, 21]:
            is_dgw = (dgw_player_id is not None and sp["id"] == dgw_player_id and gw == 18)
            xp_val = sp["xp"] * 2.0 if is_dgw else sp["xp"]
            xm_val = sp["xm"] * 2.0 if is_dgw else sp["xm"]
            db.add(
                PlayerProjection(
                    player_id=sp["id"],
                    gameweek_id=gw,
                    source="internal",
                    expected_points=xp_val,
                    expected_minutes=xm_val,
                )
            )
            if is_dgw:
                for fx_off in (1, 2):
                    db.add(
                        PlayerFixturePrediction(
                            run_id=run.run_id,
                            player_id=sp["id"],
                            gameweek_id=gw,
                            fixture_id=gw * 1000 + fx_off,
                            season="2026-27",
                            horizon_offset=gw - 18,
                            team_id=sp["tid"],
                            is_dgw_game=True,
                            p_start=sp["p_start"],
                            p_60_plus=max(0.0, sp["p_start"] - 0.03),
                            p_zero=sp["p_zero"],
                            expected_minutes=sp["xm"],
                            raw_xp=sp["xp"],
                            calibrated_xp=sp["xp"],
                        )
                    )
            else:
                db.add(
                    PlayerFixturePrediction(
                        run_id=run.run_id,
                        player_id=sp["id"],
                        gameweek_id=gw,
                        fixture_id=gw * 100 + 1,
                        season="2026-27",
                        horizon_offset=gw - 18,
                        team_id=sp["tid"],
                        is_dgw_game=False,
                        p_start=sp["p_start"],
                        p_60_plus=max(0.0, sp["p_start"] - 0.03),
                        p_zero=sp["p_zero"],
                        expected_minutes=sp["xm"],
                        raw_xp=sp["xp"],
                        calibrated_xp=sp["xp"],
                    )
                )
    db.commit()
    return p_map


# 1. Starting XI vs Bench Expected-Points Accounting (Zero Duplicated Credit)
def test_1_balanced_bench_xi_vs_bench_accounting_no_15_player_double_count():
    db = _make_isolated_db()
    try:
        _seed_controlled_pool(db)
        res = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)

        xi_ids = {p["id"] for p in res["starting_11"]}
        bn_ids = {p["id"] for p in res["bench"]}
        assert len(xi_ids) == 11 and len(bn_ids) == 4 and not (xi_ids & bn_ids)

        # Bench slots are mutually exclusive and strictly ordered: GK, SUB_1, SUB_2, SUB_3
        assert [b["bench_slot"] for b in res["bench"]] == ["GK", "SUB_1", "SUB_2", "SUB_3"]
        assert res["bench"][0]["element_type"] == "GKP"

        # Reported weighted_horizon_xp equals Weighted XI + probability-weighted Auto-Sub EV,
        # strictly less than the misleading raw 15-player sum!
        assert res["weighted_horizon_xp"] == pytest.approx(
            res["weighted_xi_xp"] + res["weighted_auto_sub_xp"], abs=0.02
        )
        assert res["weighted_horizon_xp"] < res["raw_15_player_weighted_xp"]
    finally:
        db.close()


# 2. Probability-Weighted Automatic-Substitution Value Responds to Starter Risk
def test_2_probability_weighted_autosub_scales_with_starter_non_appearance_risk():
    db_nailed = _make_isolated_db()
    db_risky = _make_isolated_db()
    try:
        _seed_controlled_pool(db_nailed, starter_gk_p_zero=0.0, starter_out_p_zero=0.0)
        _seed_controlled_pool(db_risky, starter_gk_p_zero=0.10, starter_out_p_zero=0.18)

        res_nailed = SquadOptimizer(db_nailed).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        res_risky = SquadOptimizer(db_risky).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)

        # Zero starter non-appearance risk => zero auto-sub EV & zero slot activation weights!
        assert res_nailed["balanced_bench_config"]["slot_activation_probs"] == {
            "gk": 0.0, "sub1": 0.0, "sub2": 0.0, "sub3": 0.0
        }
        assert res_nailed["gw0_auto_sub_xp"] == pytest.approx(0.0, abs=1e-4)
        assert res_nailed["weighted_auto_sub_xp"] == pytest.approx(0.0, abs=1e-4)

        # Elevated starter non-appearance risk => strictly positive & ordered slot weights (Sub1 > Sub2 > Sub3)
        sp_risky = res_risky["balanced_bench_config"]["slot_activation_probs"]
        assert sp_risky["sub1"] > sp_risky["sub2"] > sp_risky["sub3"] > 0.0
        assert res_risky["gw0_auto_sub_xp"] > 1.0
    finally:
        db_nailed.close()
        db_risky.close()


# 3. Formation-Constrained Substitution Legality (3-DEF Boundary Requires DEF Cover)
def test_3_formation_constrained_substitution_legality_3_def_requires_def_cover():
    db = _make_isolated_db()
    try:
        # 3-5-2 Starting XI leaves 2 DEF bench slots + 1 FWD bench slot.
        # Put a playing DEF (DefSubGood, £4.2m) vs a non-playing DEF (DefZero, £3.8m)
        # under tight budget so solver must respect 3-DEF formation cover in active subs (SUB_1/SUB_2)!
        _seed_controlled_pool(db, starter_gk_p_zero=0.04, starter_out_p_zero=0.10)
        res = SquadOptimizer(db).solve_squad_selection(
            mode="BALANCED_BENCH",
            current_gw=18,
            total_budget=980,
            balanced_bench_cover_mode="soft",
        )
        xi_defs = sum(1 for p in res["starting_11"] if p["element_type"] == "DEF")
        active_subs = [b for b in res["bench"] if b["bench_slot"] in ("SUB_1", "SUB_2")]
        if xi_defs == 3:
            # At least one active sub (SUB_1 or SUB_2) MUST be a playing DEF to legally cover a missing DEF!
            assert any(b["element_type"] == "DEF" and b["gw0_xp"] >= 2.0 for b in active_subs)
        assert res["gw0_outfield_auto_sub_xp"] > 0.0
    finally:
        db.close()


# 4. Bench Goalkeeper Handling (Only Covers Starting GKP, Never Outfield)
def test_4_bench_gk_only_covers_starting_gk_non_appearance():
    db_safe_gk = _make_isolated_db()
    db_risky_gk = _make_isolated_db()
    try:
        # At budget=1020, 11 stars (860) + GkCheapZero (38) + DefSubGood (42) + DefSubCheap (38) + FwdSubCheap (42) == 1020.
        # Buying GkPlaySub (+£0.8m) requires downgrading a starter (e.g. DefStar3 4.7 -> 3.4, -1.30 xP).
        # Safe GK (p_zero=0.0): GK sub EV = 0.00 -> keeps all 11 stars + GkCheapZero (id=3)!
        # Risky GK (p_zero=0.60): GK sub EV = 0.60 * 3.5 = +2.10 > starter+cover downgrade -> buys GkPlaySub (id=2)!
        _seed_controlled_pool(db_safe_gk, starter_gk_p_zero=0.0, starter_out_p_zero=0.06)
        _seed_controlled_pool(db_risky_gk, starter_gk_p_zero=0.60, starter_out_p_zero=0.06)

        res_safe = SquadOptimizer(db_safe_gk).solve_squad_selection(
            mode="BALANCED_BENCH", current_gw=18, total_budget=1020, balanced_bench_cover_mode="none"
        )
        res_risky = SquadOptimizer(db_risky_gk).solve_squad_selection(
            mode="BALANCED_BENCH", current_gw=18, total_budget=1020, balanced_bench_cover_mode="none"
        )

        assert res_safe["balanced_bench_config"]["slot_activation_probs"]["gk"] == 0.0
        assert res_safe["gw0_gk_auto_sub_xp"] == 0.0
        # Safe starting GKP does not waste budget on £4.6m GkPlaySub
        assert res_safe["bench"][0]["id"] == 3  # GkCheapZero (£3.8m)

        # Risky starting GKP (60% miss prob) activates bench GK cover and picks GkPlaySub (£4.6m)
        assert res_risky["balanced_bench_config"]["slot_activation_probs"]["gk"] == pytest.approx(0.60, abs=0.01)
        assert res_risky["bench"][0]["id"] == 2  # GkPlaySub (£4.6m)
        assert res_risky["gw0_gk_auto_sub_xp"] == pytest.approx(0.60 * 3.5, abs=0.05)
    finally:
        db_safe_gk.close()
        db_risky_gk.close()


# 5. Double-Gameweek Bench Coverage (Evaluated Across Both Fixtures)
def test_5_double_gameweek_bench_player_evaluated_across_both_fixtures():
    db_sgw = _make_isolated_db()
    db_dgw = _make_isolated_db()
    try:
        # Give DefSubGood (id=13) a GW18 DGW (two fixtures, each p_zero=0.20 -> combined p_zero=0.04, 2x GW18 xP)
        _seed_controlled_pool(db_sgw, starter_out_p_zero=0.10, dgw_player_id=None)
        _seed_controlled_pool(db_dgw, starter_out_p_zero=0.10, dgw_player_id=13)

        res_sgw = SquadOptimizer(db_sgw).solve_squad_selection(
            mode="BALANCED_BENCH", current_gw=18, total_budget=990, banned_player_ids=[]
        )
        res_dgw = SquadOptimizer(db_dgw).solve_squad_selection(
            mode="BALANCED_BENCH", current_gw=18, total_budget=990, banned_player_ids=[]
        )

        # In DGW world, id=13's GW18 xP doubles across both fixtures -> enters XI or boosts total expected value
        dgw_squad = {p["id"]: p for p in res_dgw["starting_11"] + res_dgw["bench"]}
        assert 13 in dgw_squad
        assert dgw_squad[13]["gw0_xp"] == pytest.approx(6.8, abs=0.05)
        assert res_dgw["weighted_horizon_xp"] > res_sgw["weighted_horizon_xp"]
    finally:
        db_sgw.close()
        db_dgw.close()


# 6. Exact GW18 Regression Scenario + Fast Diagnostics Endpoint
def test_6_gw18_balanced_bench_regression_and_fast_diagnostics():
    from pathlib import Path
    db_path = Path("fpl_engine.db").resolve()
    if not db_path.exists() or db_path.stat().st_size == 0:
        pytest.skip("Requires private local GW18 fpl_engine.db snapshot (excluded from public release)")
    ro_engine = create_engine(
        f"sqlite:///file:{db_path.as_posix()}?mode=ro&uri=true",
        connect_args={"uri": True, "check_same_thread": False},
    )
    db = sessionmaker(autocommit=False, autoflush=False, bind=ro_engine)()
    try:
        opt = SquadOptimizer(db)
        res_bal = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        res_strong = opt.solve_squad_selection(mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1000)

        # Corrected GW18 BALANCED_BENCH strictly outperforms the old flat-weight squad
        # (old: XI=51.21, Auto-Sub=2.032, TrueTotal=60.052, BenchSpend=£17.4m with Kinsky/Thomas/Mfuni/Thomas-Asante)
        assert res_bal["current_gw_starting_xi_xp"] > 51.21
        assert res_bal["gw0_auto_sub_xp"] > 2.032
        assert (res_bal["total_current_gw_xp"] + res_bal["gw0_auto_sub_xp"]) > 60.50
        assert res_bal["weighted_horizon_xp"] == pytest.approx(
            res_bal["weighted_xi_xp"] + res_bal["weighted_auto_sub_xp"], abs=0.02
        )
        assert res_bal["balanced_squad_plan"]["playable_squad_count"] == 15
        assert res_bal["balanced_squad_plan"]["unique_starters_count"] >= 12
        assert [b["bench_slot"] for b in res_bal["bench"]] == ["GK", "SUB_1", "SUB_2", "SUB_3"]

        # Slot activation weights strictly respect FPL probabilities: Sub1 > Sub2 > Sub3 and GK <= 0.08
        sp = res_bal["balanced_bench_config"]["slot_activation_probs"]
        assert sp["sub1"] > sp["sub2"] > sp["sub3"] > 0.0
        assert sp["gk"] <= 0.08

        # Strong XI retains Stage-1 XI priority (static XI, no balanced_squad_plan) while using leftover
        # budget on genuine Stage-2 auto-sub utility rather than dumping playable bench cover.
        assert res_strong["balanced_squad_plan"] is None
        assert res_strong["current_gw_starting_xi_xp"] >= res_bal["current_gw_starting_xi_xp"]
        assert res_bal["weighted_auto_sub_xp"] > res_strong["weighted_auto_sub_xp"]

        # Fast diagnostics endpoint check (must complete in < 8s instead of old 51.8s!)
        from backend.main import get_diagnostics
        t0 = time.time()
        rows = get_diagnostics(target_gw=None, position=None, mode="BALANCED_BENCH", search=None, sort_by="weighted_xp", limit=100, db=db)
        elapsed = time.time() - t0
        assert len(rows) == 100
        assert elapsed < 8.0, f"Diagnostics endpoint too slow: {elapsed:.2f}s"
    finally:
        db.close()
        ro_engine.dispose()
