"""
Focused Test Suite (6 Targeted Tests) — Multi-GW Rotating Balanced Squad / Bench Cover.

Covers:
  1. Multi-gameweek planned rotation: player benched in GW18 rotates INTO Starting XI in GW19–GW20.
  2. Formation flexibility: same 15-man squad switches formations across gameweeks (e.g. 3-5-2 <-> 4-4-2).
  3. Genuine bench quality: zero-minute £4.0m fodder is NOT rewarded as depth; genuine playable cheap rotator IS selected.
  4. Per-gameweek XI scoring & captaincy: independent weekly XIs and weighted_xi_xp == sum(w_g * XI_g).
  5. Strict automatic-substitution separation: zero double-counting between planned XI and contingency auto-sub EV.
  6. GW18–GW21 live regression scenario & Strong XI vs Balanced Squad comparison.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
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


def _make_db() -> Session:
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    return sessionmaker(autocommit=False, autoflush=False, bind=eng)()


def _seed_rotation_world(
    db: Session,
    *,
    def4_xps: List[float] = (2.0, 5.8, 5.6, 2.0),
    def3_xps: List[float] = (5.4, 2.2, 2.2, 5.4),
    mid5_xps: List[float] = (5.2, 3.0, 5.2, 5.2),
    include_fodder: bool = True,
) -> None:
    """Seed an 8-team, 4-GW (GW18..21) world with genuine home/away fixture swings."""
    dt = datetime(2026, 12, 26, 11, 0, 0)
    for tid in range(1, 9):
        db.add(Team(id=tid, name=f"Team{tid}", short_name=f"T{tid}", strength=3))
    for off, gw in enumerate([18, 19, 20, 21]):
        db.add(Gameweek(id=gw, name=f"Gameweek {gw}", deadline_time=dt + timedelta(days=7 * off), is_next=(off == 0), finished=False))
        for p_idx, (h, a) in enumerate([(1, 2), (3, 4), (5, 6), (7, 8)], start=1):
            db.add(Fixture(id=gw * 100 + p_idx, event_id=gw, team_h_id=h, team_a_id=a, kickoff_time=dt + timedelta(days=7 * off)))
    db.flush()

    run = PredictionRun(
        run_id="test_rot_run",
        season="2026-27",
        anchor_gw=18,
        end_gw=21,
        run_type="PRE_DEADLINE_CANONICAL_T2H",
        validity_tier="VERIFIED_PRE_DEADLINE",
        is_finalized=True,
        is_verified_pre_deadline=True,
        is_canonical_champion=True,
        model_version="test_rot_v1",
    )
    db.add(run)
    db.flush()

    specs: List[Dict[str, Any]] = [
        # GKPs
        {"id": 1, "name": "GkMain", "pos": "GKP", "tid": 1, "cost": 50, "xps": [4.3, 4.3, 4.3, 4.3], "xm": 90.0, "pz": 0.04},
        {"id": 2, "name": "GkPlay", "pos": "GKP", "tid": 2, "cost": 44, "xps": [3.3, 3.3, 3.3, 3.3], "xm": 90.0, "pz": 0.04},
        # DEFs (DefRotA and DefRotB have inverse home/away schedules!)
        {"id": 10, "name": "DefCore1", "pos": "DEF", "tid": 1, "cost": 60, "xps": [5.1, 5.1, 5.1, 5.1], "xm": 90.0, "pz": 0.05},
        {"id": 11, "name": "DefCore2", "pos": "DEF", "tid": 2, "cost": 58, "xps": [5.0, 5.0, 5.0, 5.0], "xm": 90.0, "pz": 0.05},
        {"id": 12, "name": "DefRotA", "pos": "DEF", "tid": 3, "cost": 48, "xps": list(def3_xps), "xm": 86.0, "pz": 0.06},
        {"id": 13, "name": "DefRotB", "pos": "DEF", "tid": 4, "cost": 48, "xps": list(def4_xps), "xm": 86.0, "pz": 0.06},
        {"id": 14, "name": "DefDepth", "pos": "DEF", "tid": 5, "cost": 40, "xps": [3.0, 3.0, 3.0, 3.0], "xm": 82.0, "pz": 0.06},
        # MIDs (Mid5 drops to 3.0 in GW19 so DefRotB/DefRotA can flip formation to 4-4-2!)
        {"id": 20, "name": "MidCap", "pos": "MID", "tid": 5, "cost": 110, "xps": [6.5, 6.2, 7.8, 6.2], "xm": 90.0, "pz": 0.05},
        {"id": 21, "name": "MidStar2", "pos": "MID", "tid": 6, "cost": 90, "xps": [5.8, 5.8, 5.8, 5.8], "xm": 88.0, "pz": 0.05},
        {"id": 22, "name": "MidStar3", "pos": "MID", "tid": 7, "cost": 80, "xps": [5.5, 5.5, 5.5, 5.5], "xm": 86.0, "pz": 0.05},
        {"id": 23, "name": "MidStar4", "pos": "MID", "tid": 8, "cost": 72, "xps": [5.3, 5.3, 5.3, 5.3], "xm": 85.0, "pz": 0.05},
        {"id": 24, "name": "MidFlex5", "pos": "MID", "tid": 6, "cost": 65, "xps": list(mid5_xps), "xm": 84.0, "pz": 0.06},
        # FWDs
        {"id": 30, "name": "FwdCap", "pos": "FWD", "tid": 7, "cost": 140, "xps": [7.5, 7.2, 5.5, 7.6], "xm": 90.0, "pz": 0.05},
        {"id": 31, "name": "FwdStar2", "pos": "FWD", "tid": 8, "cost": 75, "xps": [5.2, 5.2, 5.2, 5.2], "xm": 86.0, "pz": 0.05},
        {"id": 32, "name": "FwdPlay3", "pos": "FWD", "tid": 3, "cost": 50, "xps": [3.2, 3.2, 3.2, 3.2], "xm": 78.0, "pz": 0.08},
    ]
    if include_fodder:
        specs.extend([
            {"id": 3, "name": "GkFodder", "pos": "GKP", "tid": 4, "cost": 38, "xps": [0.0, 0.0, 0.0, 0.0], "xm": 0.0, "pz": 1.0},
            {"id": 15, "name": "DefFodder", "pos": "DEF", "tid": 6, "cost": 38, "xps": [0.0, 0.0, 0.0, 0.0], "xm": 0.0, "pz": 1.0},
            {"id": 33, "name": "FwdFodder", "pos": "FWD", "tid": 4, "cost": 40, "xps": [0.2, 0.2, 0.2, 0.2], "xm": 6.0, "pz": 0.90},
        ])

    for sp in specs:
        db.add(
            Player(
                id=sp["id"],
                web_name=sp["name"],
                element_type=sp["pos"],
                team_id=sp["tid"],
                now_cost=sp["cost"],
                status="a",
                chance_of_playing_next_round=100,
                minutes=1200 if sp["xm"] >= 50 else 0,
            )
        )
        for idx, gw in enumerate([18, 19, 20, 21]):
            xp = sp["xps"][idx]
            xm = sp["xm"]
            pz = sp["pz"]
            ps = max(0.0, 1.0 - pz - 0.02) if xm >= 50 else 0.0
            db.add(PlayerProjection(player_id=sp["id"], gameweek_id=gw, source="internal", expected_points=xp, expected_minutes=xm))
            db.add(
                PlayerFixturePrediction(
                    run_id=run.run_id,
                    player_id=sp["id"],
                    gameweek_id=gw,
                    fixture_id=gw * 100 + 1,
                    season="2026-27",
                    horizon_offset=idx,
                    team_id=sp["tid"],
                    is_dgw_game=False,
                    p_start=ps,
                    p_60_plus=max(0.0, ps - 0.03),
                    p_zero=pz,
                    expected_minutes=xm,
                    raw_xp=xp,
                    calibrated_xp=xp,
                )
            )
    db.commit()


# 1. Multi-Gameweek Planned Rotation (Benched in GW18 -> Starts in GW19–GW20)
def test_1_benched_gw18_player_rotates_into_future_starting_xis():
    db = _make_db()
    try:
        # DefRotB has poor GW18 (2.0) & GW21 (2.0) but strong GW19 (5.8) & GW20 (5.6);
        # DefRotA has inverse schedule (5.4, 2.2, 2.2, 5.4).
        _seed_rotation_world(db)
        res = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        plan = res["balanced_squad_plan"]
        assert plan is not None

        roles_by_id = {r["id"]: r for r in plan["player_horizon_roles"]}
        # DefRotB (13) is benched in GW18 & GW21, and rotates INTO the Starting XI in GW19 & GW20!
        assert roles_by_id[13]["starts_gws"] == [19, 20]
        assert roles_by_id[13]["benched_gws"] == [18, 21]
        assert roles_by_id[13]["role"] == "ROTATION_OPTION"
        assert roles_by_id[13]["marginal_rotation_xp"] > 0.5

        # DefRotA (12) starts GW18 & GW21 and rotates to bench in GW19 & GW20!
        assert roles_by_id[12]["starts_gws"] == [18, 21]
        assert roles_by_id[12]["role"] == "ROTATION_OPTION"

        # Weekly plan explicitly reports DefRotB rotating IN for GW19 and DefRotA rotating IN for GW21
        wp_by_gw = {wp["gw"]: wp for wp in plan["weekly_plans"]}
        assert "DefRotB" in wp_by_gw[19]["rotated_in"]
        assert "DefRotA" in wp_by_gw[19]["rotated_out"]
        assert "DefRotA" in wp_by_gw[21]["rotated_in"]
        assert "DefRotB" in wp_by_gw[21]["rotated_out"]
    finally:
        db.close()


# 2. Formation Flexibility Across Gameweeks (3-5-2 <-> 4-4-2)
def test_2_formation_switches_dynamically_across_gameweeks():
    db = _make_db()
    try:
        # Both DefRotA (5.4 in GW19) & DefRotB (5.8 in GW19) beat MidFlex5 (3.0 in GW19),
        # while MidFlex5 (5.2) beats DefRotB (2.0) in GW18 -> GW18 = 3-5-2, GW19 = 4-4-2!
        _seed_rotation_world(
            db,
            def3_xps=[5.4, 5.4, 5.4, 5.4],
            def4_xps=[2.0, 5.8, 2.0, 2.0],
            mid5_xps=[5.2, 3.0, 5.2, 5.2],
        )
        res = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        plan = res["balanced_squad_plan"]
        wp_by_gw = {wp["gw"]: wp for wp in plan["weekly_plans"]}

        assert wp_by_gw[18]["formation"] == "3-5-2"
        assert wp_by_gw[19]["formation"] == "4-4-2"
        assert wp_by_gw[20]["formation"] == "3-5-2"
        assert "3-5-2" in plan["distinct_formations"] and "4-4-2" in plan["distinct_formations"]
    finally:
        db.close()


# 3. Genuine Bench Quality (Rejects Zero-Minute £4.0m Fodder in Favor of Playable Depth)
def test_3_genuine_playable_depth_beats_zero_minute_fodder():
    db = _make_db()
    try:
        _seed_rotation_world(db, include_fodder=True)
        res_bal = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        plan = res_bal["balanced_squad_plan"]

        selected_ids = {p["id"] for p in res_bal["starting_11"] + res_bal["bench"]}
        # Zero-minute fodder (GkFodder=3, DefFodder=15, FwdFodder=33) must NOT be selected in Balanced Squad!
        assert not (selected_ids & {3, 15, 33})
        assert plan["playable_squad_count"] == 15
    finally:
        db.close()


# 4. Per-Gameweek XI Scoring & Per-GW Captaincy
def test_4_per_gameweek_xi_scoring_and_independent_captaincy():
    db = _make_db()
    try:
        # FwdCap leads GW18/19/21 (7.5, 7.2, 7.6) while MidCap leads GW20 (7.8 vs 5.5)
        _seed_rotation_world(db)
        res = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        plan = res["balanced_squad_plan"]
        wp_by_gw = {wp["gw"]: wp for wp in plan["weekly_plans"]}

        assert wp_by_gw[18]["captain_name"] == "FwdCap"
        assert wp_by_gw[20]["captain_name"] == "MidCap"
        assert wp_by_gw[21]["captain_name"] == "FwdCap"

        # Verify weighted_xi_xp equals exact weighted sum of each GW's independent rotated XI (never 15-player sum)
        manual_w_xi = round(sum(wp["weight"] * wp["starting_xi_xp"] for wp in plan["weekly_plans"]), 2)
        assert res["weighted_xi_xp"] == pytest.approx(manual_w_xi, abs=0.02)
        assert plan["weighted_planned_xi_xp"] == pytest.approx(manual_w_xi, abs=0.02)
    finally:
        db.close()


# 5. Strict Separation of Planned XI Points vs Auto-Sub Contingency (Zero Double-Counting)
def test_5_planned_rotation_and_autosub_contingency_strictly_separated():
    db = _make_db()
    try:
        _seed_rotation_world(db)
        res = SquadOptimizer(db).solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1050)
        plan = res["balanced_squad_plan"]

        for wp in plan["weekly_plans"]:
            starter_ids = {p["id"] for p in wp["starters"]}
            bench_ids = {p["id"] for p in wp["bench"]}
            # Strict mutual exclusion in every single GW: no player is both starter and bench
            assert len(starter_ids) == 11 and len(bench_ids) == 4
            assert not (starter_ids & bench_ids)
            # Starting XI sum matches exact sum of the 11 starters ONLY (no bench/auto-sub blended in!)
            assert wp["starting_xi_xp"] == pytest.approx(sum(p["gw_xp"] for p in wp["starters"]), abs=0.02)
            assert wp["auto_sub_contingency_xp"] > 0.0

        assert res["weighted_horizon_xp"] == pytest.approx(
            plan["weighted_planned_xi_xp"] + plan["weighted_auto_sub_contingency_xp"], abs=0.02
        )
    finally:
        db.close()


# 6. GW18–GW21 Live Regression Scenario & Strong XI vs Balanced Squad Comparison
def test_6_gw18_21_balanced_squad_rotates_and_differs_from_strong_xi():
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
        res_strong = opt.solve_squad_selection(mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1000)
        res_bal = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        res_bb = opt.solve_squad_selection(mode="CURRENT_GW_PLUS_3", current_gw=18, total_budget=1000, is_bench_boost=True)

        plan = res_bal["balanced_squad_plan"]
        assert plan is not None
        assert res_bal["solver_status"] == "OPTIMAL"
        # Balanced Squad delivers 15/15 playable squad with real multi-GW rotation across GW18–GW21
        assert plan["playable_squad_count"] == 15
        assert plan["unique_starters_count"] >= 12
        assert plan["rotating_players_count"] >= 2
        assert len(plan["weekly_plans"]) == 4

        # Genuine separation from Strong XI: full 15/15 playable rotation depth, higher auto-sub contingency, different 15-man squad
        strong_ids = {p["id"] for p in res_strong["starting_11"] + res_strong["bench"]}
        bal_ids = {p["id"] for p in res_bal["starting_11"] + res_bal["bench"]}
        assert strong_ids != bal_ids
        assert res_bal["weighted_auto_sub_xp"] > res_strong["weighted_auto_sub_xp"]
        assert res_strong["current_gw_starting_xi_xp"] >= res_bal["current_gw_starting_xi_xp"]

        # Strong XI & Bench Boost modes remain cleanly unaffected (no balanced_squad_plan attached)
        assert res_strong["balanced_squad_plan"] is None
        assert res_bb["balanced_squad_plan"] is None
        assert res_bb["is_bench_boost"] is True
    finally:
        db.close()
        ro_engine.dispose()
