"""
Focused Test Suite (8 Targeted Tests) — P5B Wave 1 Production Prediction Formula & Data Integrity Fixes.

Covers:
  1. R-01: Defensive feature-key correctness (`team_cs_last_5` / `team_cs_rate_last_5`),
     verified-fixture EB team ratings, and pure analytical team Poisson CS probability.
  2. R-01: Exact Poisson goals-conceded penalty with partial-match minutes exposure.
  3. R-04: Deterministic Phase 4B.3 Empirical-Bayes Poisson goalkeeper saves xP.
  4. R-05: Current-gameweek probability freshness (rejects stale GW15 PFP, persists & uses
     current GW18 serving snapshot, transparent fallback, isolated from verified eval archive).
  5. R-06: DEFCON single minutes scaling and no redundant MID/FWD recovery add-on.
  6. R-08: Zero-minute component breakdown schema consistency (`gc_penalty_xp: 0.0`).
  7. GW18 player-level defensive/saves separation regression (Raya/Verbruggen > Walton;
     De Cuyper/Gabriel > Thomas under verified ratings & formulas).
  8. Total expected-points arithmetic aggregation (raw_xp and calibrated total_xp with gc_penalty_xp).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
from backend.ml.cs_predictor import CSPredictor
from backend.ml.defcon_predictor import DEFCONPredictor
from backend.models import (
    ElementType,
    Fixture,
    Gameweek,
    Player,
    PlayerFixturePrediction,
    PlayerProjection,
    PredictionRun,
    Team,
)
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.projections.engine import (
    ANALYTICAL_CS_MODEL_VERSION,
    ProjectionEngine,
    calculate_gk_eb_saves_xp,
    exact_poisson_gc_penalty,
    exact_poisson_save_points,
)
from backend.projections.team_ratings import TeamRatingCalculator
from backend.services.prediction_archive_service import PredictionArchiveService


def _make_mem_db() -> Session:
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    return sessionmaker(autocommit=False, autoflush=False, bind=eng)()


def _seed_verified_league(db: Session) -> None:
    """Seed 4 teams with 6 completed+checked GWs (plus 1 unfinished GW7) and upcoming GW18 fixtures."""
    teams = [
        Team(id=1, name="Brighton", short_name="BHA", strength=4),
        Team(id=2, name="Arsenal", short_name="ARS", strength=5),
        Team(id=3, name="Coventry", short_name="COV", strength=2),
        Team(id=4, name="Ipswich", short_name="IPS", strength=2),
    ]
    db.add_all(teams)

    dt = datetime(2026, 9, 1, 14, 0, 0)
    # 6 completed & checked GWs: BHA concedes 0.5/g, ARS 0.67/g, COV 2.17/g, IPS 2.33/g
    scores_by_gw = [
        [(1, 3, 2, 0), (2, 4, 3, 0)],
        [(3, 2, 1, 2), (4, 1, 0, 2)],
        [(1, 4, 3, 1), (2, 3, 2, 1)],
        [(3, 1, 0, 2), (4, 2, 1, 2)],
        [(1, 2, 1, 1), (3, 4, 2, 2)],
        [(2, 1, 1, 0), (4, 3, 1, 2)],
    ]
    fx_id = 1
    for gw_num, pairs in enumerate(scores_by_gw, start=1):
        db.add(
            Gameweek(
                id=gw_num,
                name=f"Gameweek {gw_num}",
                deadline_time=dt + timedelta(days=7 * gw_num),
                finished=True,
                data_checked=True,
            )
        )
        for h, a, hs, as_ in pairs:
            db.add(
                Fixture(
                    id=fx_id,
                    event_id=gw_num,
                    team_h_id=h,
                    team_a_id=a,
                    team_h_score=hs,
                    team_a_score=as_,
                    finished=True,
                    started=True,
                    team_h_difficulty=3,
                    team_a_difficulty=3,
                    kickoff_time=dt + timedelta(days=7 * gw_num),
                )
            )
            fx_id += 1

    # Unchecked GW7 with crazy 9-0 score that MUST be excluded from verified ratings
    db.add(Gameweek(id=7, name="Gameweek 7", finished=True, data_checked=False))
    db.add(
        Fixture(
            id=fx_id,
            event_id=7,
            team_h_id=4,
            team_a_id=1,
            team_h_score=9,
            team_a_score=0,
            finished=True,
            started=True,
            team_h_difficulty=3,
            team_a_difficulty=3,
        )
    )

    # Upcoming GW18 fixtures
    db.add(Gameweek(id=18, name="Gameweek 18", deadline_time=datetime(2026, 12, 30, 11, 0, 0), is_next=True))
    db.add_all(
        [
            Fixture(id=1801, event_id=18, team_h_id=1, team_a_id=3, team_h_difficulty=2, team_a_difficulty=4),
            Fixture(id=1802, event_id=18, team_h_id=4, team_a_id=2, team_h_difficulty=4, team_a_difficulty=2),
        ]
    )
    db.commit()


# ---------------------------------------------------------------------------
# Test 1 — R-01: CS feature key fix, verified EB team ratings, pure Poisson CS
# ---------------------------------------------------------------------------
def test_r01_defensive_feature_key_ratings_and_poisson_cs():
    # 1a. CSPredictor accepts both team_cs_rate_last_5 and team_cs_last_5 identically
    csp = CSPredictor()
    base = {"is_home": 1.0, "team_defence_rating": 1200.0, "opponent_attack_rating": 1000.0, "team_gc_avg_last_5": 0.8}
    r_rate = csp.predict({**base, "team_cs_rate_last_5": 0.60})
    r_count = csp.predict({**base, "team_cs_last_5": 3.0})  # 3/5 == 0.60
    r_frac = csp.predict({**base, "team_cs_last_5": 0.60})
    assert r_rate["clean_sheet_probability"] == r_count["clean_sheet_probability"] == r_frac["clean_sheet_probability"]

    # 1b. TeamRatingCalculator uses strictly finished+data_checked GWs (excludes GW7 9-0) with shrinkage
    db = _make_mem_db()
    try:
        _seed_verified_league(db)
        rmap = TeamRatingCalculator(db).calculate_and_update_team_ratings()
        assert rmap[1]["checked_through_gw"] == 6
        assert rmap[1]["matches_played"] == 6
        assert rmap[1]["source"] == "verified_checked_fixtures_eb"
        assert rmap[1]["def_h"] > rmap[2]["def_h"] > rmap[3]["def_h"] > rmap[4]["def_h"]

        # 1c. ProjectionEngine uses pure analytical team Poisson CS (not legacy cs_v1_lgbm)
        bha_def = Player(id=101, web_name="De Cuyper", team_id=1, element_type="DEF", now_cost=58, status="a", minutes=1400, starts=16, expected_goals=3.0, expected_assists=3.0, bps=350, defensive_contributions=90)
        ips_def = Player(id=102, web_name="IpsDef", team_id=4, element_type="DEF", now_cost=40, status="a", minutes=1400, starts=16, expected_goals=0.5, expected_assists=0.5, bps=180, defensive_contributions=90)
        db.add_all([bha_def, ips_def])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        fx_bha = db.query(Fixture).filter_by(id=1801).first()
        fx_ips = db.query(Fixture).filter_by(id=1802).first()
        t_cov = db.query(Team).filter_by(id=3).first()
        t_ars = db.query(Team).filter_by(id=2).first()

        bd_bha = pe.calculate_player_xp_breakdown(bha_def, fx_bha, True, t_cov)
        bd_ips = pe.calculate_player_xp_breakdown(ips_def, fx_ips, True, t_ars)

        assert bd_bha["cs_model_version"] == ANALYTICAL_CS_MODEL_VERSION
        assert bd_bha["cs_prob"] == bd_bha["cal_cs_prob"]
        assert bd_bha["cs_prob"] > bd_ips["cs_prob"] + 0.15
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 2 — R-01: Exact Poisson goals-conceded penalty & partial minutes exposure
# ---------------------------------------------------------------------------
def test_r01_exact_poisson_gc_penalty_and_partial_exposure():
    # Exact analytical identity check against explicit Poisson PMF sum k=0..30
    lam = 1.85
    expected_sum = sum(
        (math.exp(-lam) * (lam ** k) / math.factorial(k)) * (k // 2)
        for k in range(31)
    )
    gc_full = exact_poisson_gc_penalty(lambda_opp_goals=lam, expected_minutes=90.0, p_zero=0.0)
    assert abs(gc_full - (-expected_sum)) < 1e-9

    # Partial match exposure (30 mins) must incur substantially smaller penalty than full 90m
    gc_30 = exact_poisson_gc_penalty(lambda_opp_goals=lam, expected_minutes=30.0, p_zero=0.0)
    assert gc_full < gc_30 < 0.0
    assert abs(gc_30) < 0.30 * abs(gc_full)  # convex in lambda at low exposure

    # Zero minutes or p_zero == 1.0 -> exactly 0.0 penalty
    assert exact_poisson_gc_penalty(lam, expected_minutes=0.0, p_zero=1.0) == 0.0
    assert exact_poisson_gc_penalty(lam, expected_minutes=60.0, p_zero=1.0) == 0.0


# ---------------------------------------------------------------------------
# Test 3 — R-04: Goalkeeper EB Poisson saves expected points
# ---------------------------------------------------------------------------
def test_r04_gk_eb_poisson_saves_xp():
    # Exact E[floor(S/3)] for Poisson(3.0) matches explicit PMF sum (~0.6646, NOT inflated linear 3.0/3 = 1.00!)
    lam = 3.0
    exact_sum = sum((math.exp(-lam) * (lam ** k) / math.factorial(k)) * (k // 3) for k in range(26))
    pts_lam3 = exact_poisson_save_points(lam)
    assert abs(pts_lam3 - exact_sum) < 1e-9
    assert pts_lam3 < 0.70  # strictly eliminates linear lam/3 inflation

    gk_busy = Player(id=1, web_name="Walton", team_id=4, element_type="GKP", now_cost=44, minutes=1080, saves=42)
    gk_quiet = Player(id=2, web_name="Raya", team_id=2, element_type="GKP", now_cost=62, minutes=1440, saves=32)

    # Busy GK on weak defence vs strong attack earns more saves xP than quiet GK on strong defence vs weak attack
    sv_busy = calculate_gk_eb_saves_xp(gk_busy, expected_minutes=85.0, p_zero=0.04, opp_att_rating=1250.0, team_def_rating=770.0)
    sv_quiet = calculate_gk_eb_saves_xp(gk_quiet, expected_minutes=85.0, p_zero=0.04, opp_att_rating=820.0, team_def_rating=1350.0)
    sv_part = calculate_gk_eb_saves_xp(gk_busy, expected_minutes=45.0, p_zero=0.04, opp_att_rating=1250.0, team_def_rating=770.0)
    sv_zero = calculate_gk_eb_saves_xp(gk_busy, expected_minutes=0.0, p_zero=1.0, opp_att_rating=1250.0, team_def_rating=770.0)

    assert sv_busy > sv_quiet > 0.0
    assert sv_part < sv_busy
    assert sv_zero == 0.0


# ---------------------------------------------------------------------------
# Test 4 — R-05: Current-GW probability freshness & archive isolation
# ---------------------------------------------------------------------------
def test_r05_current_gw_probability_freshness_and_isolation():
    db = _make_mem_db()
    try:
        dt = datetime(2026, 12, 20, 11, 0, 0)
        for tid in range(1, 7):
            db.add(Team(id=tid, name=f"T{tid}", short_name=f"T{tid}", strength=3))
        for gw in [15, 18, 19, 20, 21]:
            db.add(Gameweek(id=gw, name=f"GW{gw}", deadline_time=dt + timedelta(days=7 * (gw - 15)), is_next=(gw == 18)))
            db.add_all([
                Fixture(id=gw * 10 + 1, event_id=gw, team_h_id=1, team_a_id=2),
                Fixture(id=gw * 10 + 2, event_id=gw, team_h_id=3, team_a_id=4),
                Fixture(id=gw * 10 + 3, event_id=gw, team_h_id=5, team_a_id=6),
            ])
        db.flush()

        # Seed minimal valid 15-player squad across 6 teams
        roster = [
            (1, "GK1", "GKP", 1, 50), (2, "GK2", "GKP", 2, 45),
            (3, "D1", "DEF", 1, 55), (4, "D2", "DEF", 2, 55), (5, "D3", "DEF", 3, 50), (6, "D4", "DEF", 4, 45), (7, "D5", "DEF", 5, 40),
            (8, "M1", "MID", 1, 80), (9, "M2", "MID", 2, 75), (10, "M3", "MID", 3, 70), (11, "M4", "MID", 4, 65), (12, "M5", "MID", 5, 50),
            (13, "F1", "FWD", 6, 90), (14, "F2", "FWD", 6, 70), (15, "F3", "FWD", 6, 55),
        ]
        for pid, name, pos, tid, cost in roster:
            db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=cost, status="a", minutes=1200, starts=14, total_points=60))
        db.flush()

        # Stale GW15 finalized run with WRONG p_zero=0.42 for player 7
        stale_run = PredictionRun(
            run_id="2026-27_gw15_pre_deadline_early_baseline_stale",
            season="2026-27",
            anchor_gw=15,
            end_gw=21,
            run_type="PRE_DEADLINE_EARLY_BASELINE",
            validity_tier="VERIFIED_PRE_DEADLINE",
            is_finalized=True,
            is_verified_pre_deadline=True,
            is_canonical_champion=False,
            created_at_utc=datetime(2026, 12, 7, 19, 0, 0),
            gw_deadline_utc=datetime(2026, 12, 12, 11, 0, 0),
            model_version="v1",
        )
        db.add(stale_run)
        for pid, _, _, tid, _ in roster:
            for gw in [18, 19, 20, 21]:
                db.add(PlayerProjection(player_id=pid, gameweek_id=gw, source="internal", expected_minutes=80.0, expected_points=4.0))
                db.add(
                    PlayerFixturePrediction(
                        run_id=stale_run.run_id,
                        player_id=pid,
                        gameweek_id=gw,
                        fixture_id=gw * 10 + ((tid - 1) // 2) + 1,
                        season="2026-27",
                        horizon_offset=gw - 15,
                        team_id=tid,
                        p_start=0.55 if pid == 7 else 0.90,
                        p_60_plus=0.50 if pid == 7 else 0.85,
                        p_zero=0.42 if pid == 7 else 0.05,
                        expected_minutes=78.0,
                    )
                )
        db.commit()

        # 4a. Without a GW18-anchored run, SquadOptimizer MUST reject GW15 stale run & report fallback
        opt = SquadOptimizer(db)
        res_stale = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        assert res_stale["probability_source"] == "xmins_fallback_no_current_pfp"
        assert res_stale["probability_run_id"] is None
        d5_role = next(r for r in res_stale["balanced_squad_plan"]["player_horizon_roles"] if r["id"] == 7)
        assert d5_role["avg_p_zero"] != pytest.approx(0.42, abs=0.05)

        # 4b. Running ProjectionEngine.run_projections(18..21) persists GW18 PRODUCTION_SERVING_SNAPSHOT
        pe = ProjectionEngine(db, use_ml_minutes=False)
        pe.run_projections(start_gw=18, end_gw=21, source="internal", force=True)

        res_fresh = opt.solve_squad_selection(mode="BALANCED_BENCH", current_gw=18, total_budget=1000)
        assert res_fresh["probability_source"] == "persisted_current_gw_pfp"
        assert res_fresh["probability_run_id"] is not None
        assert "gw18_serving" in res_fresh["probability_run_id"]

        # 4c. Serving snapshot MUST NOT leak into verified pre-deadline evaluation archive
        eval_rows = PredictionArchiveService(db).get_verified_evaluation_rows(canonical_only=False, max_horizon=6)
        assert all("serving" not in r["run_id"] for r in eval_rows)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 5 — R-06: DEFCON single minutes scaling & no redundant MID/FWD recoveries
# ---------------------------------------------------------------------------
def test_r06_defcon_single_minutes_scaling_and_no_double_recoveries():
    pred = DEFCONPredictor()
    # MID with 6.0 CBIRT/90 at 90m against neutral 1000 opponent -> exact P(Pois(6.0) >= 12), NOT P(Pois(9.0) >= 12)
    res_mid = pred.predict({"position": "MID", "expected_minutes_v1": 90.0, "p_zero": 0.0, "cbit90": 6.0, "opponent_attack_rating": 1000.0})
    exact_pois_6_ge_12 = 1.0 - sum((math.exp(-6.0) * (6.0 ** k)) / math.factorial(k) for k in range(12))
    assert abs(res_mid["defcon_probability"] - round(exact_pois_6_ge_12, 3)) < 1e-6

    # Verify ProjectionEngine does NOT multiply defcon_prob by mins_ratio a second time or by 0.78
    db = _make_mem_db()
    try:
        t1 = Team(id=1, name="T1", short_name="T1", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=1000, strength_defence_away=1000)
        t2 = Team(id=2, name="T2", short_name="T2", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=1000, strength_defence_away=1000)
        gw1 = Gameweek(id=1, name="GW1")
        fx1 = Fixture(id=1, event_id=1, team_h_id=1, team_a_id=2, team_h_difficulty=3, team_a_difficulty=3)
        p_def = Player(id=1, web_name="BallWinner", team_id=1, element_type="DEF", now_cost=45, status="a", minutes=900, starts=10, defensive_contributions=105, bps=180)
        db.add_all([t1, t2, gw1, fx1, p_def])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        bd = pe.calculate_player_xp_breakdown(p_def, fx1, True, t2)
        assert abs(bd["defcon_xp"] - round(bd["defcon_prob"] * 2.0, 2)) <= 0.01
        old_double_scaled = bd["defcon_prob"] * 2.0 * 0.78 * (bd["xMins"] / 90.0)
        assert bd["defcon_xp"] > old_double_scaled + 0.08
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 6 — R-08: Zero-minute component breakdown schema consistency
# ---------------------------------------------------------------------------
def test_r08_zero_minute_component_schema_consistency():
    db = _make_mem_db()
    try:
        t1 = Team(id=1, name="T1", short_name="T1", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=1000, strength_defence_away=1000)
        t2 = Team(id=2, name="T2", short_name="T2", strength_attack_home=1000, strength_defence_home=1000, strength_attack_away=1000, strength_defence_away=1000)
        gw1 = Gameweek(id=1, name="GW1")
        fx1 = Fixture(id=1, event_id=1, team_h_id=1, team_a_id=2)
        p_inj = Player(id=1, web_name="InjuredZero", team_id=1, element_type="DEF", now_cost=50, status="i", chance_of_playing_next_round=0, minutes=450, starts=5)
        p_fit = Player(id=2, web_name="FitStarter", team_id=1, element_type="DEF", now_cost=50, status="a", minutes=900, starts=10, defensive_contributions=60)
        db.add_all([t1, t2, gw1, fx1, p_inj, p_fit])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        bd_zero = pe.calculate_player_xp_breakdown(p_inj, fx1, True, t2)
        bd_fit = pe.calculate_player_xp_breakdown(p_fit, fx1, True, t2)

        required_keys = [
            "appearance_xp", "goals_xp", "assists_xp", "cs_xp", "defcon_xp",
            "saves_xp", "bonus_xp", "cards_xp", "gc_penalty_xp", "cs_prob",
            "cal_cs_prob", "cs_model_version", "defcon_model_version",
            "raw_xp", "calibrated_xp", "total_xp",
        ]
        for k in required_keys:
            assert k in bd_zero, f"Zero-minute breakdown missing {k}"
            assert k in bd_fit, f"Active breakdown missing {k}"
        assert bd_zero["xMins"] == 0.0
        assert bd_zero["gc_penalty_xp"] == 0.0
        assert bd_zero["total_xp"] == 0.0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 7 — GW18 Player-Level Separation Regression
# ---------------------------------------------------------------------------
def test_gw18_player_level_defensive_and_gk_separation():
    db = _make_mem_db()
    try:
        _seed_verified_league(db)
        TeamRatingCalculator(db).calculate_and_update_team_ratings()

        walton = Player(id=1, web_name="Walton", team_id=4, element_type="GKP", now_cost=44, status="a", minutes=1080, starts=12, saves=39, total_points=29, bps=210)
        raya = Player(id=2, web_name="Raya", team_id=2, element_type="GKP", now_cost=62, status="a", minutes=1440, starts=16, saves=32, total_points=74, bps=310)
        thomas = Player(id=3, web_name="Thomas", team_id=3, element_type="DEF", now_cost=39, status="a", minutes=1260, starts=14, expected_goals=0.66, expected_assists=0.82, defensive_contributions=120, total_points=50, bps=200)
        decuyper = Player(id=4, web_name="De Cuyper", team_id=1, element_type="DEF", now_cost=58, status="a", minutes=1350, starts=16, goals_scored=2, assists=7, expected_goals=4.04, expected_assists=3.77, defensive_contributions=60, total_points=115, bps=400)
        gabriel = Player(id=5, web_name="Gabriel", team_id=2, element_type="DEF", now_cost=84, status="a", minutes=1440, starts=16, goals_scored=2, assists=1, expected_goals=2.07, expected_assists=0.39, defensive_contributions=85, total_points=86, bps=340)
        db.add_all([walton, raya, thomas, decuyper, gabriel])
        db.commit()

        pe = ProjectionEngine(db, use_ml_minutes=False)
        fx_1801 = db.query(Fixture).filter_by(id=1801).first()  # BHA (H) vs COV (A)
        fx_1802 = db.query(Fixture).filter_by(id=1802).first()  # IPS (H) vs ARS (A)
        teams = {t.id: t for t in db.query(Team).all()}

        bd_walton = pe.calculate_player_xp_breakdown(walton, fx_1802, True, teams[2])
        bd_raya = pe.calculate_player_xp_breakdown(raya, fx_1802, False, teams[4])
        bd_thomas = pe.calculate_player_xp_breakdown(thomas, fx_1801, False, teams[1])
        bd_decuyper = pe.calculate_player_xp_breakdown(decuyper, fx_1801, True, teams[3])
        bd_gabriel = pe.calculate_player_xp_breakdown(gabriel, fx_1802, False, teams[4])

        # Elite GK/DEFs on strong defences must clearly separate from relegation GK/DEFs
        assert bd_raya["total_xp"] > bd_walton["total_xp"] + 0.50
        assert bd_walton["gc_penalty_xp"] < bd_raya["gc_penalty_xp"] - 0.20
        assert bd_decuyper["total_xp"] > bd_thomas["total_xp"] + 1.00
        assert bd_gabriel["total_xp"] > bd_thomas["total_xp"] + 0.75
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Test 8 — Correct Total Expected-Points Component Aggregation
# ---------------------------------------------------------------------------
def test_total_xp_component_aggregation_raw_and_calibrated():
    db = _make_mem_db()
    try:
        _seed_verified_league(db)
        TeamRatingCalculator(db).calculate_and_update_team_ratings()
        gk = Player(id=1, web_name="Keeper", team_id=2, element_type="GKP", now_cost=55, status="a", minutes=1440, starts=16, saves=40, bps=300, total_points=70)
        df = Player(id=2, web_name="Defender", team_id=1, element_type="DEF", now_cost=55, status="a", minutes=1440, starts=16, expected_goals=1.5, expected_assists=2.0, defensive_contributions=110, bps=300, total_points=80)
        fw = Player(id=3, web_name="Striker", team_id=2, element_type="FWD", now_cost=100, status="a", minutes=1440, starts=16, goals_scored=10, expected_goals=9.5, expected_assists=2.5, bps=420, total_points=110)
        db.add_all([gk, df, fw])
        db.commit()

        fx_1801 = db.query(Fixture).filter_by(id=1801).first()
        fx_1802 = db.query(Fixture).filter_by(id=1802).first()
        teams = {t.id: t for t in db.query(Team).all()}

        # Verify raw_xp equals sum of 8 raw components and total_xp includes gc_penalty_xp when uncalibrated
        pe_raw = ProjectionEngine(db, use_ml_minutes=False)
        pe_raw.calibration_meta = None
        for p, fx, is_h, opp in [(gk, fx_1802, False, teams[4]), (df, fx_1801, True, teams[3]), (fw, fx_1802, False, teams[4])]:
            bd = pe_raw.calculate_player_xp_breakdown(p, fx, is_h, opp)
            raw_sum = (
                bd["appearance_xp"] + bd["goals_xp"] + bd["assists_xp"]
                + bd["cs_xp"] + bd["defcon_xp"] + bd["saves_xp"]
                + bd["bonus_xp"] + bd["cards_xp"]
            )
            assert abs(bd["raw_xp"] - max(0.0, round(raw_sum, 2))) <= 0.04
            assert abs(bd["total_xp"] - max(0.0, round(raw_sum + bd["gc_penalty_xp"], 2))) <= 0.04
            if p.element_type == "FWD":
                assert bd["gc_penalty_xp"] == 0.0
            else:
                assert bd["gc_penalty_xp"] < 0.0
    finally:
        db.close()
