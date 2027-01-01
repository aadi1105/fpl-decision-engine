"""
Focused tests for the isolated synthetic demo mode (backend/demo.py) and its
database/network/manager-ID isolation guarantees.
"""

import os
from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import is_demo_mode_enabled, settings
from backend.demo import (
    DEMO_ENTRY_ID,
    DEMO_MANAGER_NAME,
    DEMO_TEAM_NAME,
    assert_safe_demo_db_path,
    assert_safe_demo_entry_id,
    init_demo_database,
)
from backend.ingestion.fpl_api import FPLDataIngestion
from backend.ingestion.season_state import SeasonStateManager
from backend.main import app
from backend.models import Fixture, Gameweek, GameweekTeamSnapshot, Player, SystemSyncState, Team, UserPick
from backend.services.fpl_history_service import FPLHistoryService


def test_demo_mode_is_explicit_opt_in_by_default(monkeypatch):
    """Normal startup must never silently activate demo mode."""
    monkeypatch.delenv("FPL_DEMO_MODE", raising=False)
    assert is_demo_mode_enabled() is False
    assert settings.DEMO_MODE is False


@pytest.mark.parametrize(
    "bad_path",
    [
        "fpl_engine.db",
        "sqlite:///fpl_engine.db",
        os.path.join("data", "fpl_database.db"),
        os.path.join("backups", "db_backup_20261019_123804", "fpl_engine_gw7_fixture.db"),
        "fpl_engine_test.db",
        "postgresql+psycopg2://user:pass@localhost:5432/prod_db",
    ],
)
def test_demo_refuses_protected_and_non_sqlite_database_paths(bad_path):
    with pytest.raises(RuntimeError, match="DEMO SAFETY VIOLATION"):
        assert_safe_demo_db_path(bad_path)


@pytest.mark.parametrize("bad_entry_id", [900001, 1, 99999, "900001", "invalid"])
def test_demo_refuses_non_synthetic_manager_entry_ids(bad_entry_id):
    with pytest.raises(RuntimeError, match="DEMO SAFETY VIOLATION"):
        assert_safe_demo_entry_id(bad_entry_id)


def test_demo_accepts_only_synthetic_entry_id():
    assert assert_safe_demo_entry_id(None) == DEMO_ENTRY_ID
    assert assert_safe_demo_entry_id(DEMO_ENTRY_ID) == DEMO_ENTRY_ID


def test_demo_init_seeds_isolated_db_and_refuses_silent_overwrite(tmp_path, monkeypatch):
    """
    Verify:
    1. init_demo_database() seeds a complete synthetic DB at an isolated path.
    2. A second init_demo_database(reset=False) refuses to overwrite silently.
    3. init_demo_database(reset=True) cleanly recreates ONLY the dedicated demo DB.
    """
    demo_db = str(tmp_path / "isolated_demo.db")
    # Preserve test environment after init_demo_database sets demo env vars
    monkeypatch.setenv("FPL_DEMO_MODE", "false")
    orig_db_url = os.environ.get("DATABASE_URL")
    orig_entry = os.environ.get("FPL_ENTRY_ID")
    try:
        info = init_demo_database(db_path=demo_db, reset=False, run_projections=False)
        assert info["db_path"] == os.path.abspath(demo_db)
        assert info["fpl_entry_id"] == DEMO_ENTRY_ID
        assert info["counts"] == {
            "teams": 20,
            "players": 60,
            "gameweeks": 15,
            "fixtures": 150,
            "snapshots": 7,
            "user_picks": 15,
        }

        # Verify seeded content and demo polish (HEALTHY sync markers & upcoming GW8 deadline)
        eng = create_engine(f"sqlite:///{demo_db.replace(os.sep, '/')}")
        Sess = sessionmaker(bind=eng)
        s = Sess()
        try:
            assert s.query(Team).count() == 20
            assert s.query(Player).count() == 60
            assert s.query(Gameweek).count() == 15
            assert s.query(Fixture).count() == 150
            assert s.query(GameweekTeamSnapshot).count() == 7
            assert s.query(UserPick).count() == 15
            gw8 = s.query(Gameweek).filter(Gameweek.id == 8).first()
            assert gw8 is not None and gw8.deadline_time > datetime.utcnow()
            fpl_sync = s.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
            assert fpl_sync is not None and fpl_sync.sync_status == "HEALTHY"
        finally:
            s.close()
            eng.dispose()

        # Refuses silent overwrite when file already exists
        with pytest.raises(FileExistsError, match="Refusing to overwrite silently"):
            init_demo_database(db_path=demo_db, reset=False, run_projections=False)

        # Explicit reset=True recreates cleanly
        info2 = init_demo_database(db_path=demo_db, reset=True, run_projections=False)
        assert info2["counts"]["players"] == 60
        assert info2["counts"]["user_picks"] == 15
    finally:
        monkeypatch.delenv("FPL_DEMO_MODE", raising=False)
        if orig_db_url is not None:
            os.environ["DATABASE_URL"] = orig_db_url
        if orig_entry is not None:
            os.environ["FPL_ENTRY_ID"] = orig_entry


def test_demo_mode_blocks_all_live_fpl_api_calls_and_serves_offline_synthetic_data(monkeypatch):
    """
    When FPL_DEMO_MODE=true:
    - FPLHistoryService returns offline synthetic data for Entry 100001 without HTTP calls.
    - Non-synthetic entry IDs (e.g. 900001) return None/[] without HTTP calls.
    - SeasonStateManager.sync_fpl_data_if_stale() skips live sync cleanly.
    - FPLDataIngestion refuses outbound requests.
    - POST /api/v1/ingest returns HTTP 400 and POST /api/v1/season/sync stays offline.
    """
    from backend.database import SessionLocal

    monkeypatch.setenv("FPL_DEMO_MODE", "true")
    db = SessionLocal()
    try:
        with patch("requests.Session.get", side_effect=AssertionError("Live HTTP call forbidden in demo mode!")):
            hist = FPLHistoryService(db)
            prof = hist.fetch_fpl_entry_profile(DEMO_ENTRY_ID)
            assert prof is not None
            assert prof["id"] == DEMO_ENTRY_ID
            assert prof["name"] == DEMO_TEAM_NAME
            assert f"{prof['player_first_name']} {prof['player_last_name']}".strip() == DEMO_MANAGER_NAME

            assert hist.fetch_fpl_entry_profile(900001) is None
            assert hist.fetch_fpl_entry_history(900001) is None
            assert hist.fetch_fpl_entry_transfers(900001) == []
            assert hist.fetch_fpl_entry_picks(900001, 7) is None

            history = hist.fetch_fpl_entry_history(DEMO_ENTRY_ID)
            assert history is not None and len(history["current"]) == 7
            assert len(history["chips"]) == 3

            picks_gw7 = hist.fetch_fpl_entry_picks(DEMO_ENTRY_ID, 7)
            assert picks_gw7 is not None and len(picks_gw7["picks"]) == 15

            live_gw7 = hist.fetch_fpl_live_elements(7)
            assert len(live_gw7) == 15
            assert hist.fetch_fpl_live_elements(8) == {}

            sync_res = SeasonStateManager(db).sync_fpl_data_if_stale(force_refresh=True)
            assert sync_res["success"] is True
            assert sync_res["skipped"] is True
            assert sync_res["demo_mode"] is True

            with pytest.raises(RuntimeError, match="disabled in synthetic demo mode"):
                FPLDataIngestion().fetch_bootstrap_static()

            with TestClient(app) as client:
                ingest_resp = client.post("/api/v1/ingest")
                assert ingest_resp.status_code == 400
                sync_resp = client.post("/api/v1/season/sync")
                assert sync_resp.status_code == 200
                sync_data = sync_resp.json()
                assert sync_data["sync_result"]["demo_mode"] is True
                assert sync_data["sync_result"]["skipped"] is True
    finally:
        db.close()
