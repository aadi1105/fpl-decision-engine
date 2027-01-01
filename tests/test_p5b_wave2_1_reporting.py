"""
Focused tests for P5B Wave 2.1 — Projection Diagnostics Visibility & Weekly Captain Reporting Audit.

Covers:
1. Fast-path GET /api/v1/projections/diagnostics exposes gc_penalty_xp, calibration_policy,
   and used_genuine_rolling_xg across GKP, DEF, MID, FWD, zero-minute, and BYE players,
   and reconciles all 9 components directly to total_xp without altering underlying values.
2. Fallback (non-persisted) path and DGW aggregation in GET /api/v1/projections/diagnostics
   expose identical fields and correctly sum gc_penalty_xp across double-gameweek fixtures.
3. Vice-captain reporting contract: SquadOptimizer exposes single squad-level (GW0)
   vice_captain and per-GW captain in weekly_plans without fabricating weekly vice-captains;
   LineupIntelligenceEngine exposes single-GW recommended_vice_captain.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base, get_db
from backend.decision.lineup_intelligence import LineupIntelligenceEngine
from backend.main import app
from backend.models import (
    Fixture,
    Gameweek,
    Player,
    PlayerFixtureActual,
    Team,
)
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.projections.engine import CALIBRATION_POLICY_VERSION, ProjectionEngine


@pytest.fixture()
def isolated_db() -> Generator[tuple[sessionmaker, str], None, None]:
    tmp_dir = tempfile.mkdtemp(prefix="fpl_wave2_1_reporting_")
    db_file = os.path.join(tmp_dir, "test_wave2_1.db")
    db_url = f"sqlite:///{db_file.replace(os.sep, '/')}"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)

    def _override_get_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    prev_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield SessionFactory, db_file
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prev_overrides)
        Base.metadata.drop_all(bind=eng)
        eng.dispose()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _seed_diagnostics_world(db: Session, *, with_dgw: bool = False) -> None:
    teams = [
        Team(
            id=1, name="Arsenal", short_name="ARS",
            strength_attack_home=1260, strength_attack_away=1220,
            strength_defence_home=1300, strength_defence_away=1240,
        ),
        Team(
            id=2, name="Ipswich", short_name="IPS",
            strength_attack_home=880, strength_attack_away=840,
            strength_defence_home=860, strength_defence_away=820,
        ),
        Team(
            id=3, name="Blank FC", short_name="BLK",
            strength_attack_home=1000, strength_attack_away=1000,
            strength_defence_home=1000, strength_defence_away=1000,
        ),
        Team(
            id=4, name="Chelsea", short_name="CHE",
            strength_attack_home=1160, strength_attack_away=1140,
            strength_defence_home=1120, strength_defence_away=1100,
        ),
    ]
    db.add_all(teams)
    db.add_all([
        Gameweek(id=17, name="Gameweek 17", finished=True, data_checked=True, is_current=False),
        Gameweek(id=18, name="Gameweek 18", finished=False, data_checked=False, is_current=False, is_next=True),
    ])
    fixtures = [
        Fixture(
            id=100, event_id=17, team_h_id=1, team_a_id=2,
            team_h_difficulty=2, team_a_difficulty=4, finished=True,
            kickoff_time=datetime(2026, 12, 26, 15, 0, 0),
        ),
        Fixture(
            id=200, event_id=18, team_h_id=1, team_a_id=2,
            team_h_difficulty=2, team_a_difficulty=4, finished=False,
            kickoff_time=datetime(2026, 12, 30, 15, 0, 0),
        ),
    ]
    if with_dgw:
        fixtures.append(
            Fixture(
                id=201, event_id=18, team_h_id=4, team_a_id=1,
                team_h_difficulty=3, team_a_difficulty=3, finished=False,
                kickoff_time=datetime(2027, 1, 2, 15, 0, 0),
            )
        )
    db.add_all(fixtures)

    players = [
        # Playing GKP & DEF on Team 1 (ARS) and Team 2 (IPS)
        Player(id=1, web_name="Raya", team_id=1, element_type="GKP", now_cost=55, status="a", minutes=1530, total_points=75, saves=45),
        Player(id=2, web_name="Gabriel", team_id=1, element_type="DEF", now_cost=63, status="a", minutes=1440, total_points=82, goals_scored=2, assists=1),
        Player(id=3, web_name="Walton", team_id=2, element_type="GKP", now_cost=45, status="a", minutes=1350, total_points=42, saves=50),
        # Playing MID with genuine rolling PlayerFixtureActuals
        Player(id=4, web_name="Saka", team_id=1, element_type="MID", now_cost=102, status="a", minutes=1400, total_points=108, goals_scored=8, assists=7),
        # Playing FWD with NO prior PlayerFixtureActuals (used_genuine_rolling_xg must be False)
        Player(id=5, web_name="Delap", team_id=2, element_type="FWD", now_cost=56, status="a", minutes=1200, total_points=58, goals_scored=6, assists=1),
        # Zero-minute injured defender
        Player(id=6, web_name="InjuredDef", team_id=1, element_type="DEF", now_cost=45, status="i", chance_of_playing_next_round=0, minutes=0, total_points=0),
        # BYE team player (Team 3 has no GW18 fixture)
        Player(id=7, web_name="ByeMid", team_id=3, element_type="MID", now_cost=60, status="a", minutes=1200, total_points=65),
    ]
    db.add_all(players)

    # Genuine prior-GW actuals for Saka (player 4) only (strictly prior kickoff_time_utc)
    db.add(
        PlayerFixtureActual(
            season="2026-27",
            gameweek_id=17,
            fixture_id=100,
            player_id=4,
            team_id=1,
            opponent_team_id=2,
            is_home=True,
            kickoff_time_utc=datetime(2026, 12, 26, 15, 0, 0),
            minutes=90,
            started=1,
            played_60_plus=1,
            goals_scored=1,
            assists=1,
            expected_goals_postmatch=0.72,
            expected_assists_postmatch=0.45,
            bonus=3,
            total_points=13,
        )
    )
    db.commit()


def test_diagnostics_fast_path_exposes_gc_calibration_and_rolling_xg(isolated_db):
    SessionFactory, _ = isolated_db
    db = SessionFactory()
    try:
        _seed_diagnostics_world(db, with_dgw=False)
        engine = ProjectionEngine(db)
        engine.run_projections(start_gw=18, end_gw=18, source="internal")

        # Capture exact engine breakdown for Gabriel (DEF) and Saka (MID) to confirm zero value changes
        gw18_fix = db.query(Fixture).filter(Fixture.id == 200).one()
        t_ips = db.query(Team).filter(Team.id == 2).one()
        p_gabriel = db.query(Player).filter(Player.id == 2).one()
        p_saka = db.query(Player).filter(Player.id == 4).one()
        bd_gabriel = engine.calculate_player_xp_breakdown(p_gabriel, gw18_fix, True, t_ips, gw_offset=0)
        bd_saka = engine.calculate_player_xp_breakdown(p_saka, gw18_fix, True, t_ips, gw_offset=0)
    finally:
        db.close()

    client = TestClient(app)
    resp = client.get("/api/v1/projections/diagnostics?target_gw=18&mode=NEXT_GW&limit=20")
    assert resp.status_code == 200
    rows = resp.json()
    by_name = {r["web_name"]: r for r in rows}
    assert set(by_name.keys()) == {"Raya", "Gabriel", "Walton", "Saka", "Delap", "InjuredDef", "ByeMid"}

    for name, row in by_name.items():
        assert "gc_penalty_xp" in row, f"{name} missing gc_penalty_xp"
        assert "calibration_policy" in row, f"{name} missing calibration_policy"
        assert "used_genuine_rolling_xg" in row, f"{name} missing used_genuine_rolling_xg"
        assert row["calibration_policy"] == CALIBRATION_POLICY_VERSION
        assert isinstance(row["used_genuine_rolling_xg"], bool)

        # Complete 9-component reconciliation with total_xp
        comp_sum = round(
            row["appearance_xp"] + row["goals_xp"] + row["assists_xp"]
            + row["cs_xp"] + row["defcon_xp"] + row["saves_xp"]
            + row["bonus_xp"] + row["cards_xp"] + row["gc_penalty_xp"],
            2,
        )
        assert abs(row["total_xp"] - max(0.0, comp_sum)) < 0.05, f"{name}: {row['total_xp']} vs {comp_sum}"
        assert row["arithmetic_valid"] is True

    # Position & edge-case checks
    assert by_name["Raya"]["gc_penalty_xp"] < 0.0
    assert by_name["Gabriel"]["gc_penalty_xp"] < 0.0
    assert by_name["Walton"]["gc_penalty_xp"] < by_name["Raya"]["gc_penalty_xp"]
    assert by_name["Saka"]["gc_penalty_xp"] == 0.0
    assert by_name["Delap"]["gc_penalty_xp"] == 0.0
    assert by_name["InjuredDef"]["gc_penalty_xp"] == 0.0
    assert by_name["ByeMid"]["gc_penalty_xp"] == 0.0

    # Genuine rolling xG flag matches actuals availability
    assert by_name["Saka"]["used_genuine_rolling_xg"] is True
    assert by_name["Delap"]["used_genuine_rolling_xg"] is False
    assert by_name["InjuredDef"]["used_genuine_rolling_xg"] is False
    assert by_name["ByeMid"]["used_genuine_rolling_xg"] is False

    # Exact parity with ProjectionEngine (reporting-only; zero value changes)
    assert by_name["Gabriel"]["gc_penalty_xp"] == bd_gabriel["gc_penalty_xp"]
    assert by_name["Gabriel"]["total_xp"] == bd_gabriel["total_xp"]
    assert by_name["Saka"]["total_xp"] == bd_saka["total_xp"]
    assert by_name["Saka"]["used_genuine_rolling_xg"] == bd_saka["used_genuine_rolling_xg"]


def test_diagnostics_fallback_path_and_dgw_gc_penalty_aggregation(isolated_db):
    """When no persisted PlayerProjection rows exist (slow-path), expose all fields and sum DGW gc_penalty_xp."""
    SessionFactory, _ = isolated_db
    db = SessionFactory()
    try:
        _seed_diagnostics_world(db, with_dgw=True)
        # Intentionally do NOT persist PlayerProjection -> exercises fallback path (has_full_persisted_coverage=False)
        engine = ProjectionEngine(db)
        p_gabriel = db.query(Player).filter(Player.id == 2).one()
        f1 = db.query(Fixture).filter(Fixture.id == 200).one()
        f2 = db.query(Fixture).filter(Fixture.id == 201).one()
        t_ips = db.query(Team).filter(Team.id == 2).one()
        t_che = db.query(Team).filter(Team.id == 4).one()
        bd1 = engine.calculate_player_xp_breakdown(p_gabriel, f1, True, t_ips, gw_offset=0)
        bd2 = engine.calculate_player_xp_breakdown(p_gabriel, f2, False, t_che, gw_offset=0)
        expected_dgw_gc = round(bd1["gc_penalty_xp"] + bd2["gc_penalty_xp"], 2)
    finally:
        db.close()

    client = TestClient(app)
    resp = client.get("/api/v1/projections/diagnostics?target_gw=18&mode=NEXT_GW&limit=20")
    assert resp.status_code == 200
    by_name = {r["web_name"]: r for r in resp.json()}

    gab = by_name["Gabriel"]
    assert "+" in gab["opponent"]
    assert gab["gc_penalty_xp"] == expected_dgw_gc
    assert gab["gc_penalty_xp"] < bd1["gc_penalty_xp"]
    assert gab["calibration_policy"] == CALIBRATION_POLICY_VERSION
    assert gab["arithmetic_valid"] is True

    saka = by_name["Saka"]
    assert saka["used_genuine_rolling_xg"] is True
    assert saka["gc_penalty_xp"] == 0.0
    assert saka["calibration_policy"] == CALIBRATION_POLICY_VERSION
    assert saka["arithmetic_valid"] is True

    bye = by_name["ByeMid"]
    assert bye["opponent"] == "BYE"
    assert bye["gc_penalty_xp"] == 0.0
    assert bye["calibration_policy"] == CALIBRATION_POLICY_VERSION
    assert bye["used_genuine_rolling_xg"] is False
    assert bye["arithmetic_valid"] is True


def test_balanced_squad_vice_captain_is_squad_level_only_and_not_fabricated_weekly(isolated_db):
    """
    Confirm the audited vice-captain contract:
    - SquadOptimizer exposes top-level squad/GW0 captain & vice_captain (distinct starters).
    - balanced_squad_plan['weekly_plans'] reports per-GW captain_id/captain_name/captain_xp,
      and does NOT fabricate a weekly vice-captain field.
    """
    SessionFactory, _ = isolated_db
    db = SessionFactory()
    try:
        teams = [Team(id=i, name=f"Team {i}", short_name=f"T{i:02d}") for i in range(1, 11)]
        db.add_all(teams)
        for gw in (18, 19):
            db.add(Gameweek(id=gw, name=f"Gameweek {gw}", finished=False, is_next=(gw == 18)))
            for idx in range(5):
                db.add(
                    Fixture(
                        id=gw * 100 + idx,
                        event_id=gw,
                        team_h_id=idx * 2 + 1,
                        team_a_id=idx * 2 + 2,
                        team_h_difficulty=3,
                        team_a_difficulty=3,
                    )
                )

        # Build 18 players across positions (valid 15-man squad with budget headroom)
        specs = [
            ("GKP", 3, 45),
            ("DEF", 6, 48),
            ("MID", 6, 65),
            ("FWD", 3, 75),
        ]
        pid = 1
        custom_xps = {}
        custom_xm = {}
        for pos, cnt, cost in specs:
            for k in range(cnt):
                db.add(
                    Player(
                        id=pid,
                        web_name=f"{pos}_{k}",
                        team_id=((pid - 1) % 10) + 1,
                        element_type=pos,
                        now_cost=cost,
                        status="a",
                        minutes=1400,
                        total_points=80,
                    )
                )
                # Make FWD_0 lead GW18 and MID_0 lead GW19 so weekly captains differ
                if pos == "FWD" and k == 0:
                    custom_xps[pid] = {18: 8.2, 19: 5.0}
                elif pos == "MID" and k == 0:
                    custom_xps[pid] = {18: 6.4, 19: 8.5}
                else:
                    custom_xps[pid] = {18: 4.5 - 0.1 * k, 19: 4.5 - 0.1 * k}
                custom_xm[pid] = {18: 88.0, 19: 88.0}
                pid += 1
        db.commit()

        from backend.models import PlayerProjection
        for p_id, gw_map in custom_xps.items():
            for gw_id, xp_val in gw_map.items():
                db.add(
                    PlayerProjection(
                        player_id=p_id,
                        gameweek_id=gw_id,
                        source="internal",
                        expected_points=xp_val,
                        expected_minutes=custom_xm[p_id][gw_id],
                    )
                )
        db.commit()

        opt = SquadOptimizer(db)
        res = opt.solve_squad_selection(
            mode="BALANCED_BENCH",
            current_gw=18,
            total_budget=1000,
            weights=[0.6, 0.4],
        )

        # Squad-level (GW0) captain & vice-captain exist and are distinct GW0 starters
        assert res["captain"] is not None
        assert res["vice_captain"] is not None
        assert res["captain"]["id"] != res["vice_captain"]["id"]
        starter_ids = {p["id"] for p in res["starting_11"]}
        assert res["captain"]["id"] in starter_ids
        assert res["vice_captain"]["id"] in starter_ids

        # Per-GW weekly_plans expose independent weekly captain, and no fabricated weekly vice-captain
        plan = res["balanced_squad_plan"]
        assert plan is not None
        assert len(plan["weekly_plans"]) == 2
        assert plan["weekly_plans"][0]["captain_name"] == "FWD_0"
        assert plan["weekly_plans"][1]["captain_name"] == "MID_0"
        for wp in plan["weekly_plans"]:
            assert "captain_id" in wp and "captain_name" in wp and "captain_xp" in wp
            assert "vice_captain_id" not in wp
            assert "vice_captain_name" not in wp
    finally:
        db.close()


def test_lineup_intelligence_single_gw_captain_and_vice_captain(isolated_db):
    """Verify LineupIntelligenceEngine evaluates single-GW Captain & Vice-Captain distinctly."""
    SessionFactory, _ = isolated_db
    db = SessionFactory()
    try:
        eng = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        starters = [
            {
                "id": 10, "web_name": "Haaland", "position": "FWD", "team_id": 1, "team_short": "MCI",
                "fixture_display": "IPS (H)", "avg_fdr": 2.0, "is_double_gw": False, "is_available": True,
                "effective_xp": 7.8, "gw_xmins": 88.0, "p_play": 0.96, "p_start": 0.95, "p_60_plus": 0.92,
                "p_zero": 0.04, "minutes_risk": "Low", "floor_xp": 2.1, "upside_xp": 6.2,
                "p_attacking_return": 0.68, "p_blank_return": 0.32,
            },
            {
                "id": 11, "web_name": "Saka", "position": "MID", "team_id": 2, "team_short": "ARS",
                "fixture_display": "BHA (H)", "avg_fdr": 2.0, "is_double_gw": False, "is_available": True,
                "effective_xp": 6.5, "gw_xmins": 86.0, "p_play": 0.95, "p_start": 0.93, "p_60_plus": 0.89,
                "p_zero": 0.05, "minutes_risk": "Low", "floor_xp": 2.2, "upside_xp": 4.9,
                "p_attacking_return": 0.55, "p_blank_return": 0.45,
            },
        ]
        cap_eval = eng._evaluate_captaincy(starters, current_captain_id=10, current_vc_id=11, active_chip=None)
        assert cap_eval["recommended_captain"]["player_id"] == 10
        assert cap_eval["recommended_vice_captain"]["player_id"] == 11
        assert cap_eval["recommended_captain"]["player_id"] != cap_eval["recommended_vice_captain"]["player_id"]
    finally:
        db.close()
