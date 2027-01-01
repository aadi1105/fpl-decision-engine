"""
Focused Test Suite (6 Targeted Tests) — P5B Wave 2: R-03 (Attacking Integrity) & R-07 (Balanced Squad Constraints).

Covers:
  1. Genuine chronological rolling xG/xA availability and zero fabricated rolling statistics.
  2. Single attacking fixture adjustment with zero duplicate form/FDR/hardcoded multiplier stacking.
  3. Audited calibration JSON provenance (`expected_xp_calibrated_v2.json`) and coherent component sum.
  4. Empirical-Bayes bonus and FPL fantasy-assist calculation (fixing 0.40x bonus & 0.52x assist bias).
  5. Legal FPL formation and forward coverage under R-07 (1-FWD formation with Sub-3 FWD cover incurs zero penalty).
  6. Per-gameweek availability awareness (BGW/0-min week not masked by 4-GW average) & Balanced rotation.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
from backend.ml.xa_predictor import XAPredictor
from backend.ml.xg_predictor import XGPredictor
from backend.models import (
    Fixture,
    Gameweek,
    Player,
    PlayerFixtureActual,
    PlayerFixturePrediction,
    PlayerProjection,
    PredictionRun,
    Team,
)
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.projections.engine import (
    ATTACKING_MODEL_VERSION,
    CALIBRATION_POLICY_VERSION,
    ProjectionEngine,
    calculate_eb_attacking_rates,
    calculate_eb_bonus_xp,
    inspect_calibration_metadata,
)
from backend.projections.rolling_features import RollingMinutesFeatureBuilder


def _make_mem_db() -> Session:
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    return sessionmaker(autocommit=False, autoflush=False, bind=eng)()


# ---------------------------------------------------------------------------
# Test 1 — Genuine rolling xG/xA availability and no fabricated statistics
# ---------------------------------------------------------------------------
def test_1_genuine_rolling_xg_xa_no_fabrication():
    db = _make_mem_db()
    try:
        t1 = Team(id=1, name="Alpha", short_name="ALP", strength_attack_home=1100, strength_defence_home=1100, strength_attack_away=1000, strength_defence_away=1000)
        t2 = Team(id=2, name="Beta", short_name="BET", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=950, strength_defence_away=950)
        db.add_all([t1, t2])
        dt0 = datetime(2026, 9, 1, 14, 0, 0)
        for gw in range(1, 12):
            db.add(Gameweek(id=gw, name=f"GW{gw}", deadline_time=dt0 + timedelta(days=7 * gw), finished=(gw <= 10), data_checked=(gw <= 10)))
        fx_target = Fixture(id=999, event_id=11, team_h_id=1, team_a_id=2, kickoff_time=dt0 + timedelta(days=77), team_h_difficulty=3, team_a_difficulty=3)
        db.add(fx_target)

        p_hist = Player(id=1, web_name="Striker", team_id=1, element_type="FWD", now_cost=90, status="a", minutes=900, starts=10, goals_scored=8, assists=2, expected_goals=7.0, expected_assists=1.5, bonus=10, bps=250)
        p_no_hist = Player(id=2, web_name="NewSigning", team_id=1, element_type="MID", now_cost=70, status="a", minutes=0, starts=0, goals_scored=0, assists=0, expected_goals=0.0, expected_assists=0.0)
        db.add_all([p_hist, p_no_hist])
        db.flush()

        # Distinct genuine rolling xG/xA across 10 matches: early low (0.2/0.05), recent surge (1.0/0.30)
        for idx in range(1, 11):
            ko = dt0 + timedelta(days=7 * idx)
            xg_val = 1.0 if idx >= 8 else (0.5 if idx >= 6 else 0.2)
            xa_val = 0.30 if idx >= 8 else (0.15 if idx >= 6 else 0.05)
            db.add(
                PlayerFixtureActual(
                    season="2026-27",
                    player_id=1,
                    fixture_id=100 + idx,
                    gameweek_id=idx,
                    team_id=1,
                    opponent_team_id=2,
                    is_home=(idx % 2 == 1),
                    kickoff_time_utc=ko,
                    minutes=90,
                    started=1,
                    played_60_plus=1,
                    goals_scored=1 if idx >= 6 else 0,
                    assists=1 if idx >= 9 else 0,
                    expected_goals_postmatch=xg_val,
                    expected_assists_postmatch=xa_val,
                    bonus=2 if idx >= 8 else 0,
                    bps=30,
                )
            )
        db.commit()

        rfb = RollingMinutesFeatureBuilder(db)
        f_hist = rfb.build_features(p_hist, fixture=fx_target)
        f_new = rfb.build_features(p_no_hist, fixture=fx_target)

        # Genuine rolling windows MUST be distinct (not forced identical!)
        assert f_hist["has_rolling_xg_actuals"] is True
        assert f_hist["has_rolling_xa_actuals"] is True
        assert f_hist["xg_90_3"] == pytest.approx(1.0, abs=1e-3)
        assert f_hist["xg_90_5"] == pytest.approx(0.8, abs=1e-3)
        assert f_hist["xg_90_10"] == pytest.approx(0.5, abs=1e-3)
        assert f_hist["xg_90_3"] > f_hist["xg_90_5"] > f_hist["xg_90_10"]
        assert f_hist["xa_90_3"] > f_hist["xa_90_5"] > f_hist["xa_90_10"]

        # Player with no actuals MUST have None rolling xG/xA (zero fabrication!)
        assert f_new["has_rolling_xg_actuals"] is False
        assert f_new["xg_last_5"] is None
        assert f_new["xg_90_5"] is None
        assert f_new["xa_90_5"] is None

        # XGPredictor & XAPredictor accept None/distinct windows cleanly without crashing
        xg_out = XGPredictor().predict({"position": "MID", "xg_90_3": None, "xg_90_5": None, "xg_90_10": None, "xg_90_career": 0.16, "tot_mins_prior": 0.0, "minutes_last_5": 0.0, "starts_last_5": 0.0})
        xa_out = XAPredictor().predict({"position": "MID", "xa_90_3": None, "xa_90_5": None, "xa_90_10": None, "xa_90_career": 0.16, "tot_mins_prior": 0.0, "minutes_last_5": 0.0, "starts_last_5": 0.0})
        assert xg_out["expected_goals"] >= 0.0
        assert xa_out["expected_assists"] >= 0.0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 2 — Single fixture adjustment and no duplicate form/FDR stacking
# ---------------------------------------------------------------------------
def test_2_single_fixture_and_no_duplicate_form_multiplier():
    db = _make_mem_db()
    try:
        t1 = Team(id=1, name="Alpha", short_name="ALP", strength_attack_home=1150, strength_defence_home=1100, strength_attack_away=1050, strength_defence_away=1000)
        t2 = Team(id=2, name="Beta", short_name="BET", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=950, strength_defence_away=950)
        db.add_all([t1, t2, Gameweek(id=18, name="GW18", is_next=True)])
        # Two fixtures with IDENTICAL team/opponent ratings but different FDR tags (2 vs 5)
        fx_fdr2 = Fixture(id=1, event_id=18, team_h_id=1, team_a_id=2, team_h_difficulty=2, team_a_difficulty=4)
        fx_fdr5 = Fixture(id=2, event_id=18, team_h_id=1, team_a_id=2, team_h_difficulty=5, team_a_difficulty=2)
        p_hot = Player(id=1, web_name="HotMid", team_id=1, element_type="MID", now_cost=90, status="a", minutes=1260, starts=14, goals_scored=7, assists=5, expected_goals=6.5, expected_assists=4.5, total_points=90, form=9.5, bonus=10, bps=350)
        p_cold = Player(id=2, web_name="ColdMid", team_id=1, element_type="MID", now_cost=90, status="a", minutes=1260, starts=14, goals_scored=7, assists=5, expected_goals=6.5, expected_assists=4.5, total_points=90, form=1.5, bonus=10, bps=350)
        db.add_all([fx_fdr2, fx_fdr5, p_hot, p_cold])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        bd_fdr2 = pe.calculate_player_xp_breakdown(p_hot, fx_fdr2, True, t2)
        bd_fdr5 = pe.calculate_player_xp_breakdown(p_hot, fx_fdr5, True, t2)
        bd_cold = pe.calculate_player_xp_breakdown(p_cold, fx_fdr2, True, t2)

        # Fixture adjustment happens ONCE in att_multiplier; changing FDR tag must NOT stack a second multiplier
        assert bd_fdr2["goals_xp"] == bd_fdr5["goals_xp"]
        assert bd_fdr2["assists_xp"] == bd_fdr5["assists_xp"]
        assert bd_fdr2["total_xp"] == bd_fdr5["total_xp"]

        # Changing noisy FPL form string with identical underlying xG/xA/minutes must NOT stack a second multiplier
        assert bd_fdr2["goals_xp"] == bd_cold["goals_xp"]
        assert bd_fdr2["assists_xp"] == bd_cold["assists_xp"]
        assert bd_fdr2["goals_xp"] == round(bd_fdr2["xg_match"] * 5.0, 2)
        assert bd_fdr2["assists_xp"] == round(bd_fdr2["xa_match"] * 3.0, 2)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 3 — Audited calibration JSON mapping & coherent component aggregation
# ---------------------------------------------------------------------------
def test_3_calibration_metadata_audit_and_component_mapping():
    db = _make_mem_db()
    try:
        t1 = Team(id=1, name="Alpha", short_name="ALP", strength_attack_home=1200, strength_defence_home=1300, strength_attack_away=1100, strength_defence_away=1200)
        t2 = Team(id=2, name="Beta", short_name="BET", strength_attack_home=900, strength_defence_home=850, strength_attack_away=850, strength_defence_away=800)
        db.add_all([t1, t2, Gameweek(id=18, name="GW18", is_next=True)])
        fx = Fixture(id=1, event_id=18, team_h_id=1, team_a_id=2, team_h_difficulty=2, team_a_difficulty=4)
        gk = Player(id=1, web_name="Keeper", team_id=1, element_type="GKP", now_cost=50, status="a", minutes=1440, starts=16, saves=40, bonus=6, bps=300, total_points=75)
        fwd = Player(id=2, web_name="Striker", team_id=1, element_type="FWD", now_cost=120, status="a", minutes=1440, starts=16, goals_scored=14, assists=2, expected_goals=12.0, expected_assists=1.5, bonus=20, bps=450, total_points=120)
        db.add_all([fx, gk, fwd])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        audit = inspect_calibration_metadata(pe.calibration_meta)
        assert audit["loaded"] is True
        assert audit["maps_to_element_type"] is False
        assert audit["applied_archetype_ratios"] is False
        assert audit["policy"] == CALIBRATION_POLICY_VERSION

        bd_gk = pe.calculate_player_xp_breakdown(gk, fx, True, t2)
        bd_fwd = pe.calculate_player_xp_breakdown(fwd, fx, True, t2)

        # GKP must NEVER get phantom attacking goals_xp
        assert bd_gk["xg_match"] == 0.0
        assert bd_gk["goals_xp"] == 0.0
        assert bd_fwd["xg_model_version"] == ATTACKING_MODEL_VERSION
        assert bd_fwd["calibration_policy"] == CALIBRATION_POLICY_VERSION

        # Every observable component sums directly to total_xp (no hidden unmapped multiplier gap)
        for bd in (bd_gk, bd_fwd):
            comp_sum = (
                bd["appearance_xp"] + bd["goals_xp"] + bd["assists_xp"]
                + bd["cs_xp"] + bd["defcon_xp"] + bd["saves_xp"]
                + bd["bonus_xp"] + bd["cards_xp"] + bd["gc_penalty_xp"]
            )
            assert abs(bd["total_xp"] - max(0.0, round(comp_sum, 2))) <= 0.04
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 4 — EB bonus & FPL fantasy-assist calculation
# ---------------------------------------------------------------------------
def test_4_eb_bonus_and_fpl_assist_calculation():
    # High-output FWD (Haaland/Jackson profile) vs small-sample FWD
    p_star = Player(id=1, web_name="StarFwd", team_id=1, element_type="FWD", now_cost=120, minutes=1440, goals_scored=14, assists=4, expected_goals=12.0, expected_assists=1.6, bonus=22, bps=460)
    p_low = Player(id=2, web_name="LowFwd", team_id=1, element_type="FWD", now_cost=50, minutes=1440, goals_scored=2, assists=0, expected_goals=2.5, expected_assists=0.4, bonus=1, bps=150)

    rf_empty = {"used_actuals_log": False, "has_rolling_xg_actuals": False, "has_rolling_xa_actuals": False, "minutes_last_5": 0.0}
    att_star = calculate_eb_attacking_rates(p_star, rf_empty, "FWD", gw_offset=0)
    # Raw Opta xA/90 is 1.6*90/1440 = 0.10; FPL assist rate with conversion (1.75x) + actual assists (0.25/90) MUST exceed raw Opta xA/90
    assert att_star["xa_rate_90"] > 0.16

    bn_star = calculate_eb_bonus_xp(p_star, rf_empty, "FWD", mins_ratio=0.93, goals_xp=3.0, assists_xp=0.5, cs_xp=0.0, saves_xp=0.0)
    bn_low = calculate_eb_bonus_xp(p_low, rf_empty, "FWD", mins_ratio=0.93, goals_xp=0.6, assists_xp=0.1, cs_xp=0.0, saves_xp=0.0)
    assert bn_star > 0.90  # fixes 0.40x bonus underprediction on bonus magnets
    assert bn_star > bn_low + 0.50
    assert calculate_eb_bonus_xp(p_star, rf_empty, "FWD", mins_ratio=0.0, goals_xp=0.0, assists_xp=0.0, cs_xp=0.0, saves_xp=0.0) == 0.0


# ---------------------------------------------------------------------------
# Test 5 — R-07: Legal FPL formation & forward coverage (1-FWD with Sub-3 cover)
# ---------------------------------------------------------------------------
def test_5_legal_fpl_formation_and_forward_coverage_r07():
    """
    When a 4-5-1 (1 starting FWD) is clearly optimal and a playable cheap FWD sits on Sub 3,
    R-07 must allow that legal 1-FWD formation with ZERO artificial sl_fwd1 penalty (instead of
    forcing a 2nd FWD into the XI or Sub 1/Sub 2).
    """
    db = _make_mem_db()
    try:
        dt = datetime(2026, 12, 26, 11, 0, 0)
        for tid in range(1, 9):
            db.add(Team(id=tid, name=f"T{tid}", short_name=f"T{tid}", strength=3))
        for idx, gw in enumerate([18, 19, 20, 21]):
            db.add(Gameweek(id=gw, name=f"GW{gw}", deadline_time=dt + timedelta(days=7 * idx), is_next=(idx == 0)))
            for p_i, (h, a) in enumerate([(1, 2), (3, 4), (5, 6), (7, 8)], start=1):
                db.add(Fixture(id=gw * 100 + p_i, event_id=gw, team_h_id=h, team_a_id=a, kickoff_time=dt + timedelta(days=7 * idx)))
        db.flush()

        run = PredictionRun(run_id="r07_fwd_test", season="2026-27", anchor_gw=18, end_gw=21, run_type="PRODUCTION_SERVING_SNAPSHOT", validity_tier="SERVING_RUNTIME_SNAPSHOT", is_finalized=True, model_version="v2")
        db.add(run)
        db.flush()

        # Strong 4 DEFs + 5 MIDs + 1 elite FWD; backup DEFs/MIDs outscore backup FWDs -> 4-5-1 with FWD on Sub 3 is strictly optimal!
        specs = [
            (1, "GK1", "GKP", 1, 50, 4.2, 85.0), (2, "GK2", "GKP", 2, 45, 3.5, 85.0),
            (10, "D1", "DEF", 1, 55, 5.2, 85.0), (11, "D2", "DEF", 2, 55, 5.1, 85.0), (12, "D3", "DEF", 3, 55, 5.0, 85.0),
            (13, "D4", "DEF", 4, 55, 4.9, 85.0), (14, "D5Sub1", "DEF", 5, 45, 4.4, 85.0),
            (20, "M1", "MID", 3, 85, 6.2, 85.0), (21, "M2", "MID", 4, 80, 6.0, 85.0), (22, "M3", "MID", 5, 75, 5.8, 85.0),
            (23, "M4", "MID", 6, 70, 5.6, 85.0), (24, "M5", "MID", 7, 65, 5.4, 85.0),
            (30, "F1Star", "FWD", 8, 120, 7.2, 85.0),
            (31, "F2SubPlay", "FWD", 6, 50, 3.2, 80.0),  # Playable cheap FWD -> belongs on Sub 3 (or Sub 2)
            (32, "F3SubPlay", "FWD", 7, 48, 3.0, 78.0),  # Playable cheap FWD -> belongs on Sub 3
        ]
        for pid, name, pos, tid, cost, xp, xm in specs:
            db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=cost, status="a", minutes=1200, starts=14))
            for gw in [18, 19, 20, 21]:
                db.add(PlayerProjection(player_id=pid, gameweek_id=gw, source="internal", expected_minutes=xm, expected_points=xp))
                db.add(PlayerFixturePrediction(run_id=run.run_id, player_id=pid, gameweek_id=gw, fixture_id=gw * 100 + ((tid - 1) // 2) + 1, season="2026-27", horizon_offset=gw - 18, team_id=tid, p_start=0.92, p_60_plus=0.88, p_zero=0.05, expected_minutes=xm, calibrated_xp=xp))
        db.commit()

        opt = SquadOptimizer(db)
        res = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        assert res["solver_status"] == "OPTIMAL"
        # Legal 4-5-1 starts 1 FWD, keeps highest-xP DEF D5Sub1 as Sub 1, and places playable FWDs in Sub 2/Sub 3 with zero penalty!
        assert res["formation"] == "4-5-1"
        assert res["bench"][1]["web_name"] == "D5Sub1"  # Sub 1 is DEF (not forced to be a weaker FWD!)
        assert res["balanced_squad_plan"]["playable_squad_count"] == 15
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 6 — R-07: Per-GW availability (BGW not masked by 4-GW average) & rotation
# ---------------------------------------------------------------------------
def test_6_per_gw_availability_bgw_masking_and_balanced_rotation():
    """
    A player with xMins = [90, 90, 0, 90] (blanking in GW20) has a 4-GW weighted average
    of 76.5 >= 60, yet MUST NOT count as playable cover in GW20. An always-playing
    alternative with fixtures in all 4 GWs must be preferred for playable depth & rotation.
    """
    db = _make_mem_db()
    try:
        dt = datetime(2026, 12, 26, 11, 0, 0)
        for tid in range(1, 9):
            db.add(Team(id=tid, name=f"T{tid}", short_name=f"T{tid}", strength=3))
        for idx, gw in enumerate([18, 19, 20, 21]):
            db.add(Gameweek(id=gw, name=f"GW{gw}", deadline_time=dt + timedelta(days=7 * idx), is_next=(idx == 0)))
            for p_i, (h, a) in enumerate([(1, 2), (3, 4), (5, 6), (7, 8)], start=1):
                # Team 7 & 8 blank in GW20!
                if gw == 20 and (h == 7 or a == 8):
                    continue
                db.add(Fixture(id=gw * 100 + p_i, event_id=gw, team_h_id=h, team_a_id=a, kickoff_time=dt + timedelta(days=7 * idx)))
        db.flush()

        run = PredictionRun(run_id="r07_bgw_test", season="2026-27", anchor_gw=18, end_gw=21, run_type="PRODUCTION_SERVING_SNAPSHOT", validity_tier="SERVING_RUNTIME_SNAPSHOT", is_finalized=True, model_version="v2")
        db.add(run)
        db.flush()

        # 16 players: 14 core + 2 competing 5th defenders at identical price:
        #   - DefBGW (Team 7): blanks in GW20 (xM=[90,90,0,90], avg=76.5 >= 60!)
        #   - DefAll4 (Team 6): plays all 4 GWs & rotates in GW20 (xP=[3.4,3.4,5.5,3.4])
        base_specs = [
            (1, "GK1", "GKP", 1, 50, [4.2, 4.2, 4.2, 4.2], [85, 85, 85, 85]),
            (2, "GK2", "GKP", 2, 45, [3.5, 3.5, 3.5, 3.5], [85, 85, 85, 85]),
            (10, "D1", "DEF", 1, 55, [4.8, 4.8, 4.8, 4.8], [85, 85, 85, 85]),
            (11, "D2", "DEF", 2, 55, [4.7, 4.7, 4.7, 4.7], [85, 85, 85, 85]),
            (12, "D3", "DEF", 3, 55, [4.6, 4.6, 4.6, 4.6], [85, 85, 85, 85]),
            (13, "D4", "DEF", 4, 50, [4.3, 4.3, 3.0, 4.3], [85, 85, 85, 85]),
            (14, "DefBGW", "DEF", 7, 45, [3.9, 3.9, 0.0, 3.9], [90, 90, 0, 90]),
            (15, "DefAll4", "DEF", 6, 45, [3.5, 3.5, 5.5, 3.5], [85, 85, 85, 85]),
            (20, "M1", "MID", 1, 85, [6.2, 6.2, 6.2, 6.2], [85, 85, 85, 85]),
            (21, "M2", "MID", 2, 80, [5.8, 5.8, 5.8, 5.8], [85, 85, 85, 85]),
            (22, "M3", "MID", 3, 75, [5.4, 5.4, 5.4, 5.4], [85, 85, 85, 85]),
            (23, "M4", "MID", 4, 65, [5.0, 5.0, 5.0, 5.0], [85, 85, 85, 85]),
            (24, "M5", "MID", 5, 55, [4.2, 4.2, 4.2, 4.2], [85, 85, 85, 85]),
            (30, "F1", "FWD", 5, 110, [7.2, 7.2, 7.2, 7.2], [85, 85, 85, 85]),
            (31, "F2", "FWD", 6, 70, [5.0, 5.0, 5.0, 5.0], [85, 85, 85, 85]),
            (32, "F3", "FWD", 3, 50, [3.5, 3.5, 3.5, 3.5], [85, 85, 85, 85]),
        ]
        for pid, name, pos, tid, cost, xps, xms in base_specs:
            db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=cost, status="a", minutes=1200, starts=14))
            for idx, gw in enumerate([18, 19, 20, 21]):
                xm_g, xp_g = float(xms[idx]), float(xps[idx])
                db.add(PlayerProjection(player_id=pid, gameweek_id=gw, source="internal", expected_minutes=xm_g, expected_points=xp_g))
                is_bgw = (xm_g == 0.0)
                db.add(
                    PlayerFixturePrediction(
                        run_id=run.run_id,
                        player_id=pid,
                        gameweek_id=gw,
                        fixture_id=0 if is_bgw else (gw * 100 + ((tid - 1) // 2) + 1),
                        season="2026-27",
                        horizon_offset=idx,
                        team_id=tid,
                        p_start=0.0 if is_bgw else 0.92,
                        p_60_plus=0.0 if is_bgw else 0.88,
                        p_zero=1.0 if is_bgw else 0.05,
                        expected_minutes=xm_g,
                        calibrated_xp=xp_g,
                    )
                )
        db.commit()

        opt = SquadOptimizer(db)
        # 6a. When forcing DefBGW into squad, playable_count_by_gw[20] MUST drop to 14 (NOT masked as 15!)
        res_forced_bgw = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000, locked_player_ids=[14])
        bp_bgw = res_forced_bgw["balanced_squad_plan"]
        assert bp_bgw["playable_count_by_gw"][18] == 15
        assert bp_bgw["playable_count_by_gw"][20] == 14
        assert bp_bgw["playable_squad_count"] == 14  # Strict all-GW playability excludes BGW player!

        # 6b. Unconstrained Balanced Squad prefers DefAll4 (15/15 in every GW) and actively rotates them in GW20!
        res_free = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        squad_names = {p["web_name"] for p in res_free["starting_11"] + res_free["bench"]}
        assert "DefAll4" in squad_names
        assert "DefBGW" not in squad_names
        bp_free = res_free["balanced_squad_plan"]
        assert bp_free["playable_count_by_gw"] == {18: 15, 19: 15, 20: 15, 21: 15}
        assert bp_free["unique_starters_count"] >= 12
    finally:
        db.close()
