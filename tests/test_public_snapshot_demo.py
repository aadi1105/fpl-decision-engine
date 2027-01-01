"""
Priority 3A — Focused tests for the Local Real-Player Public FPL Snapshot Demo.

Covers:
1. Protected DB path refusal (including personal DB, backups, AND synthetic demo DB).
2. No silent overwrite & explicit reset=True recreation.
3. Public-snapshot config isolation (forbids FPL_ENTRY_ID in public_snapshot serving mode).
4. Fictional manager/squad generation & validation (Demo Manager / Decision XI, 15 unique players,
   2 GKP / 5 DEF / 5 MID / 3 FWD, max 3/club, <= £100.0m, exact derived bank, valid XI & C/VC,
   dynamic GW resolution, ZERO invented historical snapshots).
5. Strict offline serving isolation: zero outbound live FPL HTTP requests across dashboard,
   explorer, player detail, season history, roll-vs-transfer, and sync endpoints.
6. Honest unavailable historical manager state & stale snapshot freshness indicator.
7. Draft edit isolation + reset back to fictional Decision XI reference squad.
8. Frontend restrained Public Data Demo presentation contracts.
"""

import os
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import _resolve_initial_database_url
from backend.database import get_db
from backend.demo import (
    DEFAULT_DEMO_DB_PATH,
    PUBLIC_DEMO_FREE_TRANSFERS,
    PUBLIC_DEMO_MANAGER_NAME,
    PUBLIC_DEMO_TEAM_NAME,
    assert_safe_public_snapshot_db_path,
    get_public_snapshot_metadata,
    init_public_snapshot_database,
    is_public_snapshot_db,
    validate_fictional_squad,
)
from backend.ingestion.season_state import SeasonStateManager
from backend.main import app
from backend.models import GameweekTeamSnapshot, Player, PlayerProjection, SystemSyncState, UserPick, UserSquad


def _build_offline_public_api_payloads():
    """
    Build realistic offline /bootstrap-static/ and /fixtures/ payloads (20 clubs, 60 players,
    GW1..GW20 with GW13 finished and GW14 next actionable) so unit tests run 100% offline.
    """
    now_utc = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    gw14_dl = now_utc + timedelta(days=3)

    clubs = [
        ("ARS", "Arsenal"), ("AVL", "Aston Villa"), ("BOU", "Bournemouth"), ("BRE", "Brentford"),
        ("BHA", "Brighton"), ("CHE", "Chelsea"), ("CRY", "Crystal Palace"), ("EVE", "Everton"),
        ("FUL", "Fulham"), ("IPS", "Ipswich"), ("LEI", "Leicester"), ("LIV", "Liverpool"),
        ("MCI", "Man City"), ("MUN", "Man Utd"), ("NEW", "Newcastle"), ("NFO", "Nott'm Forest"),
        ("SOU", "Southampton"), ("TOT", "Spurs"), ("WHU", "West Ham"), ("WOL", "Wolves"),
    ]
    teams = []
    for tid, (short, name) in enumerate(clubs, start=1):
        teams.append({
            "id": tid,
            "code": 100 + tid,
            "name": name,
            "short_name": short,
            "strength": 3 + (tid % 3 == 0),
            "strength_overall_home": 1100 + (tid * 10),
            "strength_overall_away": 1080 + (tid * 10),
            "strength_attack_home": 1110 + (tid * 8),
            "strength_attack_away": 1090 + (tid * 8),
            "strength_defence_home": 1105 + (tid * 9),
            "strength_defence_away": 1085 + (tid * 9),
        })

    events = []
    for gw in range(1, 21):
        dl = gw14_dl + timedelta(days=(gw - 14) * 7)
        events.append({
            "id": gw,
            "name": f"Gameweek {gw}",
            "deadline_time": dl.isoformat() + "Z",
            "average_entry_score": 52 if gw <= 13 else 0,
            "highest_score": 110 if gw <= 13 else 0,
            "is_previous": gw == 12,
            "is_current": gw == 13,
            "is_next": gw == 14,
            "finished": gw <= 13,
            "data_checked": gw <= 13,
        })

    # 60 players across 20 clubs (8 GKP, 20 DEF, 20 MID, 12 FWD) with realistic prices <= £100m squad
    elements = []
    pid = 1
    specs = [
        (1, 8, 45, 55),   # GKP
        (2, 20, 44, 62),  # DEF
        (3, 20, 50, 95),  # MID
        (4, 12, 55, 115), # FWD
    ]
    for elem_type, count, min_c, max_c in specs:
        for i in range(count):
            tid = (i % 20) + 1
            cost = min_c + ((i * 3) % max(1, (max_c - min_c)))
            pts = 45 + (i % 45)
            elements.append({
                "id": pid,
                "code": 10000 + pid,
                "web_name": f"Player_{elem_type}_{i+1}",
                "first_name": "Demo",
                "second_name": f"Player_{elem_type}_{i+1}",
                "team": tid,
                "element_type": elem_type,
                "now_cost": cost,
                "status": "a",
                "chance_of_playing_next_round": 100,
                "news": "",
                "total_points": pts,
                "event_points": 2 + (i % 9),
                "minutes": 950 + (i % 200),
                "goals_scored": (i % 7) if elem_type >= 3 else (i % 2),
                "assists": (i % 5) if elem_type >= 2 else 0,
                "clean_sheets": 3 + (i % 5),
                "goals_conceded": 10 + (i % 10),
                "bonus": 4 + (i % 10),
                "bps": 180 + (i % 140),
                "expected_goals": f"{(1.2 + (i % 6) * 0.8):.2f}" if elem_type >= 3 else "0.40",
                "expected_assists": f"{(0.9 + (i % 4) * 0.5):.2f}" if elem_type >= 2 else "0.05",
                "expected_goal_involvements": f"{(2.1 + (i % 5) * 0.9):.2f}",
                "expected_goals_conceded": "12.50",
                "defensive_contribution": 0 if elem_type == 1 else (75 + (i % 40)),
                "selected_by_percent": f"{(5.0 + (i % 25)):.1f}",
                "form": f"{(3.5 + (i % 5) * 0.6):.1f}",
                "ep_next": f"{(3.8 + (i % 5) * 0.7):.1f}",
            })
            pid += 1

    fixtures = []
    fx_id = 1
    for gw in range(1, 21):
        kickoff = gw14_dl + timedelta(days=(gw - 14) * 7, hours=3)
        for m in range(10):
            h = ((m + gw) % 20) + 1
            a = ((19 - m + gw) % 20) + 1
            if h == a:
                a = (a % 20) + 1
            fixtures.append({
                "id": fx_id,
                "code": 50000 + fx_id,
                "event": gw,
                "team_h": h,
                "team_a": a,
                "team_h_score": 1 if gw <= 13 else None,
                "team_a_score": 1 if gw <= 13 else None,
                "team_h_difficulty": 2 + (a % 3),
                "team_a_difficulty": 2 + (h % 3),
                "finished": gw <= 13,
                "started": gw <= 13,
                "kickoff_time": kickoff.isoformat() + "Z",
            })
            fx_id += 1

    return {"teams": teams, "events": events, "elements": elements}, fixtures


@pytest.mark.parametrize(
    "bad_path",
    [
        "fpl_engine.db",
        "sqlite:///fpl_engine.db",
        os.path.join("data", "fpl_database.db"),
        os.path.join("backups", "db_backup_20261019_123804", "fpl_engine_gw7_fixture.db"),
        "fpl_engine_test.db",
        DEFAULT_DEMO_DB_PATH,
        os.path.join("demo_data", "fpl_demo_synthetic.db"),
        "postgresql+psycopg2://user:pass@localhost:5432/prod_db",
    ],
)
def test_public_snapshot_refuses_protected_and_synthetic_db_paths(bad_path):
    with pytest.raises(RuntimeError, match="DEMO SAFETY VIOLATION"):
        assert_safe_public_snapshot_db_path(bad_path)


@pytest.mark.parametrize("bad_entry_id", ["900001", "100001", "1"])
def test_public_snapshot_config_forbids_any_fpl_entry_id(monkeypatch, tmp_path, bad_entry_id):
    monkeypatch.setenv("FPL_DEMO_MODE", "true")
    monkeypatch.setenv("FPL_DEMO_KIND", "public_snapshot")
    monkeypatch.setenv("FPL_ENTRY_ID", bad_entry_id)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'pub.db').as_posix()}")
    with pytest.raises(RuntimeError, match="DEMO SAFETY VIOLATION"):
        _resolve_initial_database_url()


def test_public_snapshot_init_safety_squad_validity_and_strict_offline_serving(tmp_path, monkeypatch):
    """
    End-to-end offline verification of:
    - init_public_snapshot_database() with no silent overwrite + reset=True
    - Validated 15-player fictional Decision XI squad, exact derived bank, dynamic GW14
    - ZERO invented GameweekTeamSnapshot rows
    - Strict offline serving (zero outbound HTTP requests across all key endpoints)
    - Honest unavailable historical manager data & stale snapshot freshness indicator
    - Draft edit + reset back to fictional Decision XI reference squad
    """
    pub_db = str(tmp_path / "fpl_public_snapshot_test.db")
    bootstrap_data, fixtures_data = _build_offline_public_api_payloads()

    # 1. Initialize public snapshot (never touches personal DB or /entry/ endpoints)
    info = init_public_snapshot_database(
        db_path=pub_db,
        reset=False,
        horizon_gws=4,
        bootstrap_data=bootstrap_data,
        fixtures_data=fixtures_data,
    )
    assert info["db_path"] == os.path.abspath(pub_db)
    assert info["demo_kind"] == "public_snapshot"
    assert info["manager_name"] == PUBLIC_DEMO_MANAGER_NAME
    assert info["team_name"] == PUBLIC_DEMO_TEAM_NAME
    assert info["fpl_entry_id"] is None
    assert info["confirmed_gw"] == 13
    assert info["actionable_gw"] == 14
    assert info["counts"]["teams"] == 20
    assert info["counts"]["players"] == 60
    assert info["counts"]["gameweeks"] == 20
    assert info["counts"]["fixtures"] == 200
    assert info["counts"]["projections"] >= 240  # 60 players * 4 GWs
    assert info["counts"]["snapshots"] == 0
    assert info["counts"]["user_picks"] == 15

    # 2. Refuses silent overwrite when DB already exists
    with pytest.raises(FileExistsError, match="Refusing to overwrite silently"):
        init_public_snapshot_database(
            db_path=pub_db,
            reset=False,
            horizon_gws=4,
            bootstrap_data=bootstrap_data,
            fixtures_data=fixtures_data,
        )

    # 3. Explicit reset=True recreates cleanly
    info2 = init_public_snapshot_database(
        db_path=pub_db,
        reset=True,
        horizon_gws=4,
        bootstrap_data=bootstrap_data,
        fixtures_data=fixtures_data,
    )
    assert info2["counts"]["user_picks"] == 15

    # 4. Inspect DB directly for squad legality, derived bank, and zero invented snapshots
    eng = create_engine(f"sqlite:///{pub_db.replace(os.sep, '/')}", connect_args={"check_same_thread": False})
    SessionIso = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    db = SessionIso()
    try:
        assert is_public_snapshot_db(db) is True
        meta = get_public_snapshot_metadata(db)
        assert meta is not None
        assert db.query(GameweekTeamSnapshot).count() == 0

        sq = db.query(UserSquad).first()
        assert sq is not None
        assert sq.fpl_entry_id is None
        assert sq.name == PUBLIC_DEMO_TEAM_NAME
        assert sq.free_transfers == PUBLIC_DEMO_FREE_TRANSFERS

        picks = sorted(db.query(UserPick).filter(UserPick.squad_id == sq.id).all(), key=lambda pk: pk.position)
        pids = [pk.player_id for pk in picks]
        sids = [pk.player_id for pk in picks[:11]]
        cap_id = next(pk.player_id for pk in picks if pk.is_captain)
        vc_id = next(pk.player_id for pk in picks if pk.is_vice_captain)

        val = validate_fictional_squad(db, pids, sids, cap_id, vc_id, budget_limit=1000)
        assert sq.bank == val["bank"]
        assert val["total_cost"] <= 1000
        assert val["max_club_count"] <= 3
        sample_pid = pids[0]
    finally:
        db.close()

    # 5. Serve strictly offline with outbound HTTP requests forbidden
    monkeypatch.setenv("FPL_DEMO_MODE", "true")
    monkeypatch.setenv("FPL_DEMO_KIND", "public_snapshot")
    monkeypatch.delenv("FPL_ENTRY_ID", raising=False)

    def _override_get_db():
        s = SessionIso()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)

        def _forbid_network(*args, **kwargs):
            raise AssertionError(f"Outbound HTTP call forbidden during offline public-snapshot serving: {args} {kwargs}")

        with patch("requests.Session.get", side_effect=_forbid_network), patch("requests.get", side_effect=_forbid_network):
            # Season state: fresh public demo
            st_res = client.get("/api/v1/season/state")
            assert st_res.status_code == 200
            st = st_res.json()
            assert st["demo_mode"] is True
            assert st["demo_kind"] == "public_snapshot"
            assert st["snapshot_stale"] is False
            assert st["data_fresh"] is True
            assert st["sync_status"] == "PUBLIC DATA DEMO"
            assert st["next_actionable_gameweek"] == 14
            assert st["fpl_entry_id"] is None

            # Manual sync is safely skipped in offline demo mode
            sync_res = client.post("/api/v1/season/sync")
            assert sync_res.status_code == 200
            assert sync_res.json()["sync_result"]["skipped"] is True

            # User squad & reference squad
            sq_res = client.get("/api/v1/user-squad")
            assert sq_res.status_code == 200
            sq_json = sq_res.json()
            assert sq_json["manager_name"] == PUBLIC_DEMO_MANAGER_NAME
            assert sq_json["team_name"] == PUBLIC_DEMO_TEAM_NAME
            assert sq_json["fpl_entry_id"] is None
            assert sq_json["is_local_draft"] is False
            assert len(sq_json["picks"]) == 15
            assert all(p.get("fixture_gw") == 14 and p.get("gw_fixture_status") == "SCHEDULED" for p in sq_json["picks"])

            off_res = client.get("/api/v1/user-squad/official")
            assert off_res.status_code == 200
            off_json = off_res.json()
            assert off_json["squad_kind"] == "DEMO_REFERENCE_SQUAD"
            assert off_json["fpl_entry_id"] is None

            # Season history is honestly unavailable (no invented rows or chips)
            hist_res = client.get("/api/v1/user-squad/season-history")
            assert hist_res.status_code == 200
            hist_json = hist_res.json()
            assert hist_json["history_available"] is False
            assert hist_json["history_rows"] == []
            assert hist_json["summary_metrics"]["is_available"] is False
            assert all(c["is_available"] is False for c in hist_json["chips_status"])

            # Completed GW13 snapshot honestly marks historical manager data unavailable
            gw13_res = client.get("/api/v1/user-squad/gameweek/13")
            assert gw13_res.status_code == 200
            gw13_json = gw13_res.json()
            assert gw13_json["historical_manager_data_unavailable"] is True
            assert gw13_json["net_gw_score"] is None

            # Upcoming GW14 snapshot has real projections & fixtures, and no invented season total
            gw14_res = client.get("/api/v1/user-squad/gameweek/14")
            assert gw14_res.status_code == 200
            gw14_json = gw14_res.json()
            assert gw14_json["is_future"] is True
            assert gw14_json["starting_xi_xp"] > 0
            assert gw14_json["overall_points"] is None

            # Player detail works strictly offline with observed stats + projections + fixtures
            det_res = client.get(f"/api/v1/players/{sample_pid}/detail")
            assert det_res.status_code == 200
            det_json = det_res.json()
            assert det_json["observed_season_stats"]["minutes"] > 0
            assert det_json["model_projections"]["target_gw"] == 14
            assert len(det_json["upcoming_fixtures"]) == 4

            # Roll-vs-transfer decision engine evaluates fictional squad strictly offline
            rvt_res = client.get("/api/v1/decision/roll-vs-transfer?mode=MEDIUM_TERM&target_gw=14")
            assert rvt_res.status_code == 200
            rvt_json = rvt_res.json()
            assert rvt_json["recommendation"]["recommended_action"] in ("ROLL", "TRANSFER")
            assert len(rvt_json["ranked_transfers"]) > 0

            # Draft edit & reset back to fictional Decision XI reference squad
            edit_payload = {
                "player_ids": pids,
                "starter_ids": sids,
                "captain_id": vc_id,
                "vice_captain_id": cap_id,
                "bank": sq_json["bank"] + 15,
                "free_transfers": 3,
                "active_chip": "none",
            }
            save_res = client.post("/api/v1/user-squad", json=edit_payload)
            assert save_res.status_code == 200
            assert save_res.json()["is_local_draft"] is True
            assert save_res.json()["bank"] == sq_json["bank"] + 15

            reset_res = client.post("/api/v1/user-squad/reset-to-confirmed")
            assert reset_res.status_code == 200
            assert reset_res.json()["is_local_draft"] is False
            assert reset_res.json()["bank"] == sq_json["bank"]
            assert reset_res.json()["captain_id"] == cap_id

            # 6. Verify stale snapshot indicator when snapshot timestamp is >24h old
            s_stale = SessionIso()
            try:
                rec = s_stale.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
                rec.last_successful_sync = datetime.utcnow() - timedelta(hours=36)
                s_stale.commit()
            finally:
                s_stale.close()

            stale_res = client.get("/api/v1/season/state")
            assert stale_res.status_code == 200
            stale_json = stale_res.json()
            assert stale_json["snapshot_stale"] is True
            assert stale_json["data_fresh"] is False
            assert stale_json["sync_status"] == "STALE SNAPSHOT (PUBLIC DEMO)"
    finally:
        app.dependency_overrides.pop(get_db, None)
        eng.dispose()


def test_frontend_public_snapshot_demo_presentation_contracts():
    from tests._react_frontend_helpers import read_all_react_sources

    src = read_all_react_sources()
    assert "isPublicSnapshotDemo" in src
    assert "PUBLIC DATA DEMO — Real FPL players and fixtures. Fictional manager squad (Decision XI). Model-estimated projections." in src
    assert "STALE PUBLIC SNAPSHOT" in src
    assert "Demo Reference" in src
    assert "historical_manager_data_unavailable" in src
