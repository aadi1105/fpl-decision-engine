"""
Focused Stage 1 Production Integration Tests for P5B Wave 3A (R-02).

Exercises the LIVE PRODUCTION code paths (`MinutesPredictor`, `ProjectionEngine`,
`reconcile_club_fixture_minutes`) exclusively on isolated temporary SQLite databases
(NEVER touching live `fpl_engine.db`).

Covers all 8 required Stage 1 verifications:
  1. Five observed unused-substitute matches are genuine evidence, not a cold start.
  2. Genuine cold starts (0 observed matches / new signing or empty-actuals DB) use position priors.
  3. Regular starters (4/5 & 5/5 starts) are not penalized by phantom reserves or double-shrinkage.
  4. Substitutes and rotation-risk players are not indiscriminately boosted.
  5. Start, 60+, and zero-minute probabilities remain strictly coherent post-rounding.
  6. Unavailable and genuine zero-minute players remain correctly handled.
  7. Club-fixture totals respect physical constraints (GKP <= 90m/1.0, Outfield <= 900m/10.0).
  8. Downstream expected-points calculations receive corrected minutes exposure and reconcile cleanly.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timedelta
from typing import Generator

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
from backend.ml.minutes_predictor import (
    MinutesPredictor,
    POSITION_NO_EVIDENCE_PRIORS,
    coerce_coherent_minutes_probs,
)
from backend.ml.reconciled_minutes import (
    CLUB_GKP_MINUTES_CAP,
    CLUB_GKP_STARTS_CAP,
    CLUB_OUTFIELD_MINUTES_CAP,
    CLUB_OUTFIELD_STARTS_CAP,
    reconcile_club_fixture_minutes,
)
from backend.models import Fixture, Gameweek, Player, PlayerFixtureActual, Team
from backend.projections.engine import ProjectionEngine


@pytest.fixture()
def isolated_session() -> Generator[Session, None, None]:
    tmp_dir = tempfile.mkdtemp(prefix="fpl_w3a_prod_test_")
    db_file = os.path.join(tmp_dir, "w3a_isolated.db")
    eng = create_engine(f"sqlite:///{db_file.replace(os.sep, '/')}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = SessionFactory()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=eng)
        eng.dispose()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _seed_club_world(db: Session) -> tuple[Fixture, Team, dict[str, Player]]:
    """Seed a realistic 2-team world with 5 completed prior GWs (GW1-GW5) and upcoming GW6."""
    t1 = Team(
        id=1, name="Alpha FC", short_name="ALP",
        strength_attack_home=1160, strength_attack_away=1140,
        strength_defence_home=1180, strength_defence_away=1150,
    )
    t2 = Team(
        id=2, name="Beta FC", short_name="BET",
        strength_attack_home=1020, strength_attack_away=1000,
        strength_defence_home=1000, strength_defence_away=980,
    )
    db.add_all([t1, t2])

    base_dt = datetime(2026, 9, 1, 15, 0, 0)
    prior_fixtures = []
    for gw in range(1, 6):
        ko = base_dt + timedelta(days=7 * (gw - 1))
        db.add(Gameweek(id=gw, name=f"Gameweek {gw}", finished=True, data_checked=True, deadline_time=ko - timedelta(hours=2)))
        fx = Fixture(id=100 + gw, event_id=gw, team_h_id=1, team_a_id=2, team_h_difficulty=3, team_a_difficulty=3, finished=True, kickoff_time=ko)
        prior_fixtures.append(fx)
        db.add(fx)

    ko6 = base_dt + timedelta(days=35)
    db.add(Gameweek(id=6, name="Gameweek 6", finished=False, data_checked=False, is_next=True, deadline_time=ko6 - timedelta(hours=2)))
    fx6 = Fixture(id=106, event_id=6, team_h_id=1, team_a_id=2, team_h_difficulty=2, team_a_difficulty=4, finished=False, kickoff_time=ko6)
    db.add(fx6)

    named: dict[str, Player] = {}

    def _add_p(pid, name, pos, cost, status="a", ch=100, mins=450, pts=30, team_id=1, xg=1.0, xa=0.8):
        p = Player(
            id=pid, web_name=name, team_id=team_id, element_type=pos,
            now_cost=cost, status=status, chance_of_playing_next_round=ch,
            minutes=mins, total_points=pts, expected_goals=xg, expected_assists=xa,
            goals_scored=int(round(xg)), assists=int(round(xa)), saves=15 if pos == "GKP" else 0,
        )
        db.add(p)
        named[name] = p
        return p

    # 2 GKPs (1 primary, 1 backup)
    _add_p(1, "PrimaryGK", "GKP", 55, mins=450, pts=25, xg=0.0, xa=0.0)
    _add_p(2, "BackupGK", "GKP", 40, mins=0, pts=0, xg=0.0, xa=0.0)

    # 7 nailed 90-min starters
    for pid, (nm, pos) in enumerate(
        [("DefA", "DEF"), ("DefB", "DEF"), ("DefC", "DEF"), ("MidA", "MID"), ("MidB", "MID"), ("MidC", "MID"), ("FwdA", "FWD")],
        start=3,
    ):
        _add_p(pid, nm, pos, 60, mins=450, pts=30)

    # 8th starter: missed 1 match in L5 (4/5 starts, 360 mins)
    _add_p(10, "Starter4of5", "DEF", 58, mins=360, pts=24, xg=0.5, xa=0.6)
    # 9th starter: subbed early twice (De Cuyper profile: 90, 69, 67, 90, 86)
    _add_p(11, "EarlySubStarter", "DEF", 58, mins=402, pts=32, xg=1.2, xa=1.0)
    # 10th starter: benched & cameoed L1 (Palmer profile: 90, 90, 82, 90, 28)
    _add_p(12, "BenchedL1Star", "MID", 95, mins=380, pts=35, xg=2.5, xa=1.5)

    # 2 genuine bench subs + 1 injured starter + 1 brand-new cold-start signing (0 prior actuals)
    _add_p(13, "PureSub", "FWD", 50, mins=55, pts=5, xg=0.2, xa=0.1)
    _add_p(14, "ImpactSub", "MID", 55, mins=95, pts=9, xg=0.5, xa=0.3)
    _add_p(15, "InjuredStar", "FWD", 90, status="i", ch=0, mins=450, pts=40, xg=3.0, xa=1.0)
    _add_p(16, "NewSigningCold", "MID", 65, status="a", ch=100, mins=0, pts=0, xg=0.0, xa=0.0)

    # 10 healthy unused reserves (0 mins in all 5 observed matches)
    for pid in range(17, 27):
        _add_p(pid, f"UnusedRes{pid}", "DEF", 40, status="a", ch=100, mins=0, pts=0, xg=0.0, xa=0.0)

    db.flush()

    # Seed GW1-GW5 PlayerFixtureActuals for everyone EXCEPT NewSigningCold (id=16, true cold start!)
    def _log_seq(p: Player, seq: list[tuple[int, int]]):
        for fx, (m, st) in zip(prior_fixtures, seq):
            db.add(
                PlayerFixtureActual(
                    season="2026-27", gameweek_id=fx.event_id, fixture_id=fx.id,
                    player_id=p.id, team_id=1, opponent_team_id=2, is_home=True,
                    kickoff_time_utc=fx.kickoff_time,
                    minutes=m, started=st, played_60_plus=1 if m >= 60 else 0,
                    total_points=2 if m >= 60 else (1 if m > 0 else 0),
                    expected_goals_postmatch=0.2 if m >= 60 and p.element_type != "GKP" else 0.0,
                    expected_assists_postmatch=0.1 if m >= 60 and p.element_type != "GKP" else 0.0,
                )
            )

    _log_seq(named["PrimaryGK"], [(90, 1)] * 5)
    _log_seq(named["BackupGK"], [(0, 0)] * 5)
    for nm in ("DefA", "DefB", "DefC", "MidA", "MidB", "MidC", "FwdA", "InjuredStar"):
        _log_seq(named[nm], [(90, 1)] * 5)
    _log_seq(named["Starter4of5"], [(90, 1), (90, 1), (0, 0), (90, 1), (90, 1)])
    _log_seq(named["EarlySubStarter"], [(90, 1), (69, 1), (67, 1), (90, 1), (86, 1)])
    _log_seq(named["BenchedL1Star"], [(90, 1), (90, 1), (82, 1), (90, 1), (28, 0)])
    _log_seq(named["PureSub"], [(12, 0), (15, 0), (0, 0), (16, 0), (12, 0)])
    _log_seq(named["ImpactSub"], [(20, 0), (22, 0), (0, 0), (28, 0), (25, 0)])
    for pid in range(17, 27):
        _log_seq(named[f"UnusedRes{pid}"], [(0, 0)] * 5)

    db.commit()
    return fx6, t2, named


def test_1_five_observed_unused_subs_are_evidence_not_cold_start(isolated_session: Session):
    """5 observed 0-minute unused-sub matches must NOT receive POSITION_NO_EVIDENCE_PRIORS."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    # Direct MinutesPredictor check (predict + predict_batch) with realistic fixture/schedule features
    reserve_pdata = {
        "position": "DEF", "pos_DEF": 1.0,
        "fixture_difficulty": 3.0,
        "team_attack_rating": 1100.0, "team_defence_rating": 1100.0,
        "opponent_attack_rating": 1050.0, "opponent_defence_rating": 1050.0,
        "home_away_is_home": 1.0,
        "days_since_last_match": 7.0,
        "matches_in_previous_14_days": 2.0,
        "matches_in_previous_21_days": 3.0,
        "minutes_last_1": 0.0, "minutes_last_3": 0.0, "minutes_last_5": 0.0, "minutes_last_10": 0.0,
        "starts_last_1": 0.0, "starts_last_3": 0.0, "starts_last_5": 0.0, "starts_last_10": 0.0,
        "appearances_last_5": 0.0, "bench_appearances_last_5": 0.0,
        "unused_substitute_last_5": 5.0, "n_prior_matches": 5, "used_actuals_log": True,
    }
    res_p = engine.minutes_predictor.predict(reserve_pdata)
    assert res_p["expected_minutes"] < 5.0
    assert res_p["p_zero"] >= 0.88
    assert res_p["p_start"] <= 0.05

    df_b = engine.minutes_predictor.predict_batch(pd.DataFrame([reserve_pdata]))
    assert df_b.loc[0, "expected_minutes_v1"] < 5.0
    assert df_b.loc[0, "p_zero"] >= 0.88

    # End-to-end ProjectionEngine check on UnusedRes17 (5 observed 0-min matches)
    bd = engine.calculate_player_xp_breakdown(named["UnusedRes17"], fx6, True, opp, gw_offset=0)
    assert bd["xMins"] < 5.0, f"Unused reserve received phantom xMins={bd['xMins']}"
    assert bd["p_zero"] >= 0.88
    assert bd["p_start"] <= 0.05


def test_2_genuine_cold_starts_still_use_position_priors(isolated_session: Session):
    """True cold-start new signings (n_prior_matches==0) and empty-actuals calls use POSITION_NO_EVIDENCE_PRIORS."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    # Direct cold-start call (n_prior_matches=0)
    for pos, (exp_m, exp_ps, _, _) in POSITION_NO_EVIDENCE_PRIORS.items():
        res = engine.minutes_predictor.predict({
            "position": pos,
            "pos_DEF": 1.0 if pos == "DEF" else 0.0,
            "pos_MID": 1.0 if pos == "MID" else 0.0,
            "pos_FWD": 1.0 if pos == "FWD" else 0.0,
            "minutes_last_5": 0.0, "starts_last_5": 0.0, "appearances_last_5": 0.0,
            "unused_substitute_last_5": 0.0, "n_prior_matches": 0, "used_actuals_log": True,
        })
        assert res["expected_minutes"] == exp_m
        assert res["p_start"] == exp_ps

    # End-to-end ProjectionEngine check on NewSigningCold (0 rows in player_fixture_actuals)
    bd_new = engine.calculate_player_xp_breakdown(named["NewSigningCold"], fx6, True, opp, gw_offset=0)
    assert bd_new["xMins"] == pytest.approx(POSITION_NO_EVIDENCE_PRIORS["MID"][0], abs=2.0)
    assert bd_new["p_start"] == pytest.approx(POSITION_NO_EVIDENCE_PRIORS["MID"][1], abs=0.02)


def test_3_regular_starters_not_penalized_by_phantom_reserves_or_double_shrinkage(isolated_session: Session):
    """Regular starters (4/5 and 5/5) retain full ML expectations and are NOT cut by 10 unused reserves."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    bd_4of5 = engine.calculate_player_xp_breakdown(named["Starter4of5"], fx6, True, opp, gw_offset=0)
    bd_early = engine.calculate_player_xp_breakdown(named["EarlySubStarter"], fx6, True, opp, gw_offset=0)
    bd_l1 = engine.calculate_player_xp_breakdown(named["BenchedL1Star"], fx6, True, opp, gw_offset=0)

    # 10 unused reserves must NOT push club outfield total above 900m -> zero phantom reconciliation cut!
    if engine.minutes_predictor.is_loaded:
        assert bd_4of5["used_reconciliation"] is False
        assert bd_early["used_reconciliation"] is False
        assert bd_l1["used_reconciliation"] is False
    else:
        # In deterministic L5 fallback mode, BenchedL1Star keeps unweighted 76.0m (no L1 tree decay),
        # putting active starters+subs+cold-start at 903.4m (reserves contribute 0.0m), so regular
        # starters still absorb < 1.0m of reconciliation trim.
        assert abs(bd_4of5["xMins"] - 72.0) <= 1.0
        assert abs(bd_early["xMins"] - 80.4) <= 1.0
        assert abs(bd_l1["xMins"] - 76.0) <= 1.0

    # Starter4of5 (4/5 starts = 360m, 5 observed matches) is NOT double-shrunk by 20% toward 16m prior
    assert bd_4of5["xMins"] >= 68.0
    assert bd_4of5["p_start"] >= 0.80

    # Total minutes across all 10 unused reserves stays tiny (<35m instead of ~160m phantom prior)
    reserves_total = sum(
        engine.calculate_player_xp_breakdown(named[f"UnusedRes{pid}"], fx6, True, opp, gw_offset=0)["xMins"]
        for pid in range(17, 27)
    )
    assert reserves_total < 35.0


def test_4_substitutes_and_rotation_risks_not_indiscriminately_boosted(isolated_session: Session):
    """Pure bench subs and impact subs stay strictly bounded in both LightGBM and deterministic fallback modes."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    bd_pure = engine.calculate_player_xp_breakdown(named["PureSub"], fx6, True, opp, gw_offset=0)
    bd_imp = engine.calculate_player_xp_breakdown(named["ImpactSub"], fx6, True, opp, gw_offset=0)

    assert bd_pure["xMins"] <= 28.0 and bd_pure["p_start"] < 0.30
    assert bd_imp["xMins"] <= 36.0 and bd_imp["p_start"] < 0.45


def test_4b_lightgbm_l1_benched_rotation_uncertainty(isolated_session: Session):
    """LightGBM-specific: an L1-benched starter (28' cameo) receives non-linear tree rotation discount."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)
    if not engine.minutes_predictor.is_loaded:
        pytest.skip("Requires optional locally supplied pretrained LightGBM minutes weights (models/minutes_*_v1.pkl)")

    bd_rot = engine.calculate_player_xp_breakdown(named["BenchedL1Star"], fx6, True, opp, gw_offset=0)
    assert 55.0 <= bd_rot["xMins"] <= 72.0
    assert 0.60 <= bd_rot["p_start"] <= 0.82
    assert bd_rot["p_zero"] >= 0.08


def test_4c_deterministic_fallback_mode_explicit_contract(isolated_session: Session, tmp_path):
    """Explicit public-release fallback mode contract (zero pretrained .pkl weights)."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)
    engine.minutes_predictor = MinutesPredictor(model_dir=str(tmp_path))
    assert engine.minutes_predictor.is_loaded is False

    # 1. predict_batch() succeeds without precomputed average_minutes_last_5 and matches predict()
    row_no_avg = {
        "position": "DEF",
        "pos_DEF": 1.0,
        "minutes_last_5": 0.0,
        "starts_last_5": 0.0,
        "appearances_last_5": 0.0,
        "unused_substitute_last_5": 5.0,
        "n_prior_matches": 5,
        "used_actuals_log": True,
    }
    single = engine.minutes_predictor.predict(row_no_avg)
    batch = engine.minutes_predictor.predict_batch(pd.DataFrame([row_no_avg]))
    assert single["used_fallback"] is True
    assert single["model_version"] == "expected_minutes_baseline_v1"
    assert batch.loc[0, "expected_minutes_v1"] == single["expected_minutes"]
    assert batch.loc[0, "p_start"] == single["p_start"]
    assert batch.loc[0, "p_60_plus"] == single["p_60_plus"]
    assert batch.loc[0, "p_zero"] == single["p_zero"]

    # 2. Genuine cold-start new signing retains exact position prior end-to-end
    bd_cold = engine.calculate_player_xp_breakdown(named["NewSigningCold"], fx6, True, opp, gw_offset=0)
    assert bd_cold["used_fallback"] is True
    assert bd_cold["xMins"] == pytest.approx(POSITION_NO_EVIDENCE_PRIORS["MID"][0], abs=0.5)
    assert bd_cold["p_start"] == pytest.approx(POSITION_NO_EVIDENCE_PRIORS["MID"][1], abs=0.01)

    # 3. Deterministic baseline uses unweighted 5-match average (380/5 = 76.0) without fabricating ML tree decay
    bd_rot = engine.calculate_player_xp_breakdown(named["BenchedL1Star"], fx6, True, opp, gw_offset=0)
    assert bd_rot["used_fallback"] is True
    assert bd_rot["model_version"] == "expected_minutes_baseline_v1"
    assert bd_rot["xMins"] == pytest.approx(76.0, abs=0.5)
    assert bd_rot["p_start"] == pytest.approx(0.80, abs=0.01)
    assert bd_rot["p_zero"] == pytest.approx(0.05, abs=0.01)


def test_5_probability_coherence_across_all_paths(isolated_session: Session):
    """p_start + p_zero <= 1.0 and p_60_plus <= 1.0 - p_zero hold strictly post-rounding everywhere."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    # Check every player in the seeded club through full ProjectionEngine
    for nm, p in named.items():
        bd = engine.calculate_player_xp_breakdown(p, fx6, True, opp, gw_offset=0)
        assert 0.0 <= bd["xMins"] <= 90.0, nm
        assert 0.0 <= bd["p_start"] <= 1.0, nm
        assert 0.0 <= bd["p_60_plus"] <= 1.0, nm
        assert 0.0 <= bd["p_zero"] <= 1.0, nm
        assert bd["p_start"] + bd["p_zero"] <= 1.0 + 1e-9, f"{nm}: p_start+p_zero={bd['p_start']+bd['p_zero']}"
        assert bd["p_60_plus"] <= (1.0 - bd["p_zero"]) + 1e-9, f"{nm}: p_60_plus > 1-p_zero"

    # Stress-test post-rounding boundary cases directly in coerce_coherent_minutes_probs
    ps, p60, pz = coerce_coherent_minutes_probs(0.4005, 0.45, 0.5995, 45.0, decimals=3)
    assert ps + pz <= 1.0 + 1e-9
    assert p60 <= (1.0 - pz) + 1e-9

    # Fallback path coherence
    fb = engine.minutes_predictor.get_fallback_prediction({"starts_last_5": 5, "unused_substitute_last_5": 5, "pos_MID": 1.0})
    assert fb["p_start"] + fb["p_zero"] <= 1.0 + 1e-9
    assert fb["p_60_plus"] <= (1.0 - fb["p_zero"]) + 1e-9


def test_6_unavailable_and_zero_minute_players_correctly_handled(isolated_session: Session):
    """Injured/suspended players and backup GKs get exact 0 xMins, p_zero=1.0, and 0.0 total_xp."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    for nm in ("InjuredStar", "BackupGK"):
        bd = engine.calculate_player_xp_breakdown(named[nm], fx6, True, opp, gw_offset=0)
        assert bd["xMins"] == 0.0
        assert bd["p_start"] == 0.0
        assert bd["p_60_plus"] == 0.0
        assert bd["p_zero"] == 1.0
        assert bd["total_xp"] == 0.0
        assert bd["gc_penalty_xp"] == 0.0
        assert bd["appearance_xp"] == 0.0


def test_7_club_fixture_totals_respect_physical_constraints(isolated_session: Session):
    """Even under a stressed 15-starter club roster, club-fixture totals obey GKP<=90/1.0 and Outfield<=900/10.0."""
    fx6, opp, named = _seed_club_world(isolated_session)
    # Add 5 extra 90-minute starters to force genuine club-fixture reconciliation (>900m active)
    prior_fxs = isolated_session.query(Fixture).filter(Fixture.event_id.between(1, 5)).order_by(Fixture.event_id).all()
    for pid in range(30, 35):
        p = Player(id=pid, web_name=f"ExtraStart{pid}", team_id=1, element_type="MID", now_cost=65, status="a", chance_of_playing_next_round=100, minutes=450, total_points=30)
        isolated_session.add(p)
        for fx in prior_fxs:
            isolated_session.add(
                PlayerFixtureActual(
                    season="2026-27", gameweek_id=fx.event_id, fixture_id=fx.id,
                    player_id=pid, team_id=1, opponent_team_id=2, is_home=True,
                    kickoff_time_utc=fx.kickoff_time, minutes=90, started=1, played_60_plus=1, total_points=2,
                )
            )
    isolated_session.commit()

    engine = ProjectionEngine(isolated_session)
    all_club = isolated_session.query(Player).filter(Player.team_id == 1).all()
    bds = [engine.calculate_player_xp_breakdown(p, fx6, True, opp, gw_offset=0) for p in all_club]

    gks = [b for b in bds if b["position"] == "GKP"]
    outfield = [b for b in bds if b["position"] != "GKP"]

    assert sum(b["xMins"] for b in gks) <= CLUB_GKP_MINUTES_CAP + 1e-6
    assert sum(b["p_start"] for b in gks) <= CLUB_GKP_STARTS_CAP + 1e-6
    assert sum(b["xMins"] for b in outfield) <= CLUB_OUTFIELD_MINUTES_CAP + 1e-6
    assert sum(b["p_start"] for b in outfield) <= CLUB_OUTFIELD_STARTS_CAP + 1e-6
    # Coherence holds for every player even AFTER forced reconciliation
    for b in bds:
        assert b["p_start"] + b["p_zero"] <= 1.0 + 1e-9
        assert b["p_60_plus"] <= (1.0 - b["p_zero"]) + 1e-9


def test_8_downstream_xp_exposure_and_nine_component_reconciliation(isolated_session: Session):
    """Downstream xP components receive corrected W3-A minutes exposure and reconcile cleanly to total_xp."""
    fx6, opp, named = _seed_club_world(isolated_session)
    engine = ProjectionEngine(isolated_session)

    for nm in ("PrimaryGK", "DefA", "Starter4of5", "EarlySubStarter", "BenchedL1Star", "PureSub", "UnusedRes17", "InjuredStar"):
        bd = engine.calculate_player_xp_breakdown(named[nm], fx6, True, opp, gw_offset=0)
        comp_sum = round(
            bd["appearance_xp"] + bd["goals_xp"] + bd["assists_xp"]
            + bd["cs_xp"] + bd["defcon_xp"] + bd["saves_xp"]
            + bd["bonus_xp"] + bd["cards_xp"] + bd["gc_penalty_xp"],
            2,
        )
        assert abs(bd["total_xp"] - max(0.0, comp_sum)) < 0.05, f"{nm}: {bd['total_xp']} vs {comp_sum}"
        if bd["xMins"] > 0:
            expected_app = round((1.0 - bd["p_zero"]) + bd["p_60_plus"], 2)
            assert abs(bd["appearance_xp"] - expected_app) <= 0.02, f"{nm}: app_xp mismatch"

    # Unused reserve's total_xp drops sharply (<0.30 xP) while Starter4of5 stays strong (>3.0 xP)
    bd_res = engine.calculate_player_xp_breakdown(named["UnusedRes17"], fx6, True, opp, gw_offset=0)
    bd_st4 = engine.calculate_player_xp_breakdown(named["Starter4of5"], fx6, True, opp, gw_offset=0)
    assert bd_res["total_xp"] < 0.35
    assert bd_st4["total_xp"] > 3.0
