"""
Phase 4A Comprehensive Correctness & Regression Test Suite.

Covers:
  1. HTTP Purity & Database Safety (AUD-008, AUD-013, AUD-014)
  2. Actuals Ingestion & Transferred-Player Integrity (AUD-001)
  3. Postponed / Rescheduled / SGW / DGW / BGW & data_checked Gating (AUD-015)
  4. Archive Evaluation Join Integrity incl. GW15->GW25 Postponement (AUD-007)
  5. Transfer Hit Accounting: Historical net_gw_score & 1/4/7-GW Horizons (AUD-020)
  6. Historical Cache Concurrency, Error-Poisoning Prevention & Atomic Commits (AUD-027, AUD-028)

All tests execute strictly against isolated in-memory or temporary disposable SQLite databases.
"""

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.database import Base, ensure_schema_and_deduplicate, get_db
from backend.decision.decision_engine import DecisionState, DecisionStateEngine
from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
from backend.ingestion.actuals_ingestion import FixtureActualsIngestionService
from backend.ingestion.current_state import CurrentGameStateManager, PlayerEligibilityStatus
from backend.ingestion.fpl_api import FPLDataIngestion
from backend.ingestion.season_state import SeasonStateManager
from backend.main import app
from backend.models import (
    Fixture,
    Gameweek,
    GameweekTeamSnapshot,
    Player,
    PlayerFixtureActual,
    PlayerFixturePrediction,
    PlayerProjection,
    PredictionRun,
    SystemSyncState,
    Team,
    UserPick,
    UserSquad,
)
from backend.projections.engine import ProjectionEngine
from backend.projections.rolling_features import RollingMinutesFeatureBuilder
from backend.services.fpl_history_service import (
    FPLHistoryService,
    _HISTORY_CACHE,
    clear_history_cache,
)
from backend.services.prediction_archive_service import PredictionArchiveService
from backend.user.user_squad import UserSquadManager


def _make_disposable_db(tmp_path: Path, name: str = "phase4a_test.db"):
    db_path = tmp_path / name
    eng = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30.0},
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.close()

    Base.metadata.create_all(bind=eng)
    ensure_schema_and_deduplicate(eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    return eng, Session, db_path


def _seed_minimal_league(db, finished_gw: int = 1, next_gw: int = 2):
    teams = [
        Team(id=8, name="Crystal Palace", short_name="CRY", strength=3),
        Team(id=9, name="Everton", short_name="EVE", strength=3),
        Team(id=13, name="Leeds", short_name="LEE", strength=3),
        Team(id=18, name="Nott'm Forest", short_name="NFO", strength=3),
    ]
    for t in teams:
        db.merge(t)

    now = datetime.utcnow()
    gws = [
        Gameweek(
            id=finished_gw,
            name=f"Gameweek {finished_gw}",
            deadline_time=now - timedelta(days=10),
            finished=True,
            data_checked=True,
            is_previous=True,
            is_current=False,
            is_next=False,
        ),
        Gameweek(
            id=next_gw,
            name=f"Gameweek {next_gw}",
            deadline_time=now + timedelta(days=3),
            finished=False,
            data_checked=False,
            is_previous=False,
            is_current=False,
            is_next=True,
        ),
    ]
    for g in gws:
        db.merge(g)
    db.commit()


# ==============================================================================
# 1. HTTP PURITY & DATABASE SAFETY (AUD-008, AUD-013, AUD-014)
# ==============================================================================


def test_get_endpoints_zero_db_writes_zero_ddl_zero_external_http(tmp_path):
    """
    AUD-008 & AUD-013: Prove EVERY key GET endpoint executes:
      - ZERO SQL writes/DDL (INSERT/UPDATE/DELETE/CREATE/ALTER/DROP/REPLACE)
      - ZERO outbound HTTP calls (requests.Session.get / requests.get)
      - ZERO mutations to protected tables, sync state, or projections
    even when system_sync_state is stale (>1h old), projections_anchor is absent,
    and user_squads is empty or linked.
    """
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database
    eng, Session, db_path = _make_disposable_db(tmp_path, "minimal_get_purity.db")
    setup_db = Session()
    seed_synthetic_fpl_database(setup_db)
    fpl_rec = setup_db.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
    if fpl_rec:
        fpl_rec.last_successful_sync = datetime.utcnow() - timedelta(hours=3)
    else:
        setup_db.add(
            SystemSyncState(
                key="fpl_api",
                sync_status="HEALTHY",
                last_successful_sync=datetime.utcnow() - timedelta(hours=3),
            )
        )
    setup_db.query(SystemSyncState).filter(SystemSyncState.key == "projections_anchor").delete()
    setup_db.commit()
    setup_db.close()

    # Record pre-GET table hashes
    def _snapshot_hashes():
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        out = {}
        for tbl in (
            "user_squads",
            "user_picks",
            "gameweek_team_snapshots",
            "player_projections",
            "system_sync_state",
            "prediction_runs",
            "player_fixture_predictions",
            "player_fixture_actuals",
            "players",
            "teams",
        ):
            rows = con.execute(f'SELECT * FROM "{tbl}"').fetchall()
            h = hashlib.sha256(json.dumps(rows, default=str).encode("utf-8")).hexdigest()
            out[tbl] = (len(rows), h)
        con.close()
        return out

    before_hashes = _snapshot_hashes()

    write_sql_statements = []
    WRITE_RE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|REPLACE)\b", re.IGNORECASE)

    @event.listens_for(eng, "before_cursor_execute")
    def _intercept_sql(_conn, _cursor, statement, _params, _ctx, _execmany):
        if WRITE_RE.match(statement or ""):
            write_sql_statements.append(statement)

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    clear_history_cache()
    app.dependency_overrides[get_db] = _override_get_db
    external_calls = []

    def _blocked_http(*args, **kwargs):
        external_calls.append((args, kwargs))
        raise AssertionError(f"GET endpoint attempted unexpected outbound HTTP call: {args}")

    get_routes = [
        "/health",
        "/api/v1/season/state",
        "/api/v1/season/state?force_refresh=true",
        "/api/v1/state/status",
        "/api/v1/state/status?force_refresh=true",
        "/api/v1/gameweeks",
        "/api/v1/players?limit=10",
        "/api/v1/players/explorer?limit=10",
        "/api/v1/players/1/detail",
        "/api/v1/players/leaders",
        "/api/v1/projections/diagnostics?limit=10",
        "/api/v1/projections/consensus_audit?limit=10",
        "/api/v1/projections/benchmark",
        "/api/v1/user-squad",
        "/api/v1/user-squad/draft",
        "/api/v1/user-squad/official",
        "/api/v1/user-squad/gameweek/1",
        "/api/v1/user-squad/gameweek/15",
        "/api/v1/user-squad/season-history",
        "/api/v1/manager/audit",
        "/api/v1/fpl/live/1",
        "/api/v1/decision/state",
        "/api/v1/decision/roll-vs-transfer?max_candidates=5",
        "/api/v1/diagnostics/trace/Raya",
    ]

    try:
        with patch.object(requests.Session, "get", side_effect=_blocked_http), patch.object(
            requests, "get", side_effect=_blocked_http
        ):
            client = TestClient(app)
            for route in get_routes:
                resp = client.get(route)
                assert resp.status_code == 200, f"GET {route} failed ({resp.status_code}): {resp.text[:300]}"
    finally:
        app.dependency_overrides.pop(get_db, None)
        eng.dispose()

    after_hashes = _snapshot_hashes()
    assert external_calls == [], f"Outbound HTTP calls occurred during GETs: {external_calls}"
    assert write_sql_statements == [], f"DB write/DDL statements executed during GETs: {write_sql_statements}"
    assert after_hashes == before_hashes, f"Protected DB tables changed during GETs: {before_hashes} != {after_hashes}"


def test_get_endpoints_do_not_insert_user_squad_on_empty_db(tmp_path):
    """AUD-013: Even when user_squads is completely empty, GET endpoints never insert UserSquad(id=1)."""
    eng, Session, _ = _make_disposable_db(tmp_path, "empty_squad_get.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.close()

    def _override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch.object(requests.Session, "get", side_effect=AssertionError("No HTTP on GET")):
            client = TestClient(app)
            for route in (
                "/api/v1/user-squad",
                "/api/v1/user-squad/draft",
                "/api/v1/user-squad/official",
                "/api/v1/manager/audit",
                "/api/v1/decision/state",
                "/api/v1/user-squad/gameweek/2",
            ):
                resp = client.get(route)
                assert resp.status_code == 200, f"{route}: {resp.text}"
    finally:
        app.dependency_overrides.pop(get_db, None)

    chk = Session()
    assert chk.query(UserSquad).count() == 0, "GET endpoint illegally inserted a UserSquad row!"
    chk.close()
    eng.dispose()


def test_database_constraints_foreign_keys_user_picks_and_unlinked_snapshots(tmp_path):
    """AUD-014: Verify PRAGMA foreign_keys=ON, UserPick uniqueness, and unlinked NULL snapshot uniqueness."""
    eng, Session, _ = _make_disposable_db(tmp_path, "constraints.db")
    db = Session()

    fk_on = db.execute(text("PRAGMA foreign_keys;")).scalar()
    assert fk_on == 1

    # SeasonStateManager.__init__ must emit zero DDL statements
    ddl_seen = []

    @event.listens_for(eng, "before_cursor_execute")
    def _watch_ddl(_c, _cur, stmt, _p, _ctx, _em):
        if re.match(r"^\s*CREATE\b", stmt or "", re.IGNORECASE):
            ddl_seen.append(stmt)

    _ = SeasonStateManager(db)
    assert ddl_seen == [], f"SeasonStateManager.__init__ ran DDL: {ddl_seen}"

    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.add(Player(id=10, web_name="P10", team_id=8, element_type="MID", now_cost=60))
    db.add(Player(id=11, web_name="P11", team_id=8, element_type="MID", now_cost=60))
    db.add(UserSquad(id=1, name="Test"))
    db.commit()

    # Duplicate (squad_id, player_id) must fail
    db.add(UserPick(squad_id=1, player_id=10, position=1))
    db.commit()
    db.add(UserPick(squad_id=1, player_id=10, position=2))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    # Duplicate (squad_id, position) must fail
    db.add(UserPick(squad_id=1, player_id=11, position=1))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    # Duplicate unlinked (fpl_entry_id=NULL, gameweek_id=1) snapshot must fail
    db.add(GameweekTeamSnapshot(fpl_entry_id=None, gameweek_id=1, picks_json="[]", starting_xi_ids="[]", bench_ids="[]", is_final=True))
    db.commit()
    db.add(GameweekTeamSnapshot(fpl_entry_id=None, gameweek_id=1, picks_json="[]", starting_xi_ids="[]", bench_ids="[]", is_final=False))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    db.close()
    eng.dispose()


def test_concurrent_sync_single_flight_deduplication_and_partial_sync_retry(tmp_path):
    """AUD-008 & AUD-028: Concurrent sync calls coalesce to 1 execution; PARTIAL_SYNC does not suppress retries."""
    import backend.ingestion.season_state as ssm_mod

    eng, Session, _ = _make_disposable_db(tmp_path, "sync_lock.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.close()

    ssm_mod._LAST_SYNC_COMPLETED_MONO = 0.0
    sync_calls = []

    def _slow_sync_all(_self, _db):
        sync_calls.append(time.monotonic())
        time.sleep(0.15)
        return {"teams": 4, "gameweeks": 2, "players": 0, "fixtures": 0}

    barrier = threading.Barrier(4)
    results = []

    def _worker():
        sess = Session()
        try:
            mgr = SeasonStateManager(sess)
            barrier.wait()
            res = mgr.sync_fpl_data_if_stale(force_refresh=True)
            results.append(res)
        finally:
            sess.close()

    with patch.object(FPLDataIngestion, "sync_all", _slow_sync_all), patch.object(
        FixtureActualsIngestionService, "sync_completed_gameweeks", return_value={"completed_gws_checked": 0}
    ), patch.object(
        FPLHistoryService, "reconcile_historical_chips", return_value={"status": "SUCCESS"}
    ), patch.object(
        FPLHistoryService, "reconcile_historical_snapshots", return_value={"status": "SUCCESS"}
    ), patch.object(
        UserSquadManager, "sync_from_confirmed_fpl", return_value={"success": True}
    ), patch.object(ProjectionEngine, "run_projections", return_value=0):
        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

    assert len(sync_calls) == 1, f"Expected single-flight sync (1 call), got {len(sync_calls)}"
    assert sum(1 for r in results if r.get("deduplicated")) == 3

    # Verify PARTIAL_SYNC does NOT advance last_successful_sync (AUD-028)
    ssm_mod._LAST_SYNC_COMPLETED_MONO = 0.0
    db2 = Session()
    old_ts = datetime.utcnow() - timedelta(hours=2)
    rec = db2.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
    rec.last_successful_sync = old_ts
    db2.add(UserSquad(id=1, fpl_entry_id=999999, name="Linked"))
    db2.commit()

    with patch.object(FPLDataIngestion, "sync_all", return_value={"teams": 4, "gameweeks": 2, "players": 0, "fixtures": 0}), patch.object(
        FixtureActualsIngestionService, "sync_completed_gameweeks", return_value={"completed_gws_checked": 0}
    ), patch.object(
        FPLHistoryService, "reconcile_historical_chips", return_value={"status": "API_UNAVAILABLE"}
    ), patch.object(
        FPLHistoryService, "reconcile_historical_snapshots", return_value={"status": "API_UNAVAILABLE"}
    ), patch.object(
        UserSquadManager, "sync_from_confirmed_fpl", return_value={"success": False, "message": "offline"}
    ), patch.object(ProjectionEngine, "run_projections", return_value=0):
        partial_res = SeasonStateManager(db2).sync_fpl_data_if_stale(force_refresh=False)

    assert partial_res["success"] is False
    rec_after = db2.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
    assert rec_after.sync_status.startswith("PARTIAL_SYNC")
    assert rec_after.last_successful_sync == old_ts, "PARTIAL_SYNC illegally advanced last_successful_sync!"
    assert "fixture_actuals" in SeasonStateManager(db2).get_sync_components_status()
    db2.close()
    eng.dispose()


# ==============================================================================
# 2. ACTUALS INGESTION & TRANSFERRED-PLAYER INTEGRITY (AUD-001)
# ==============================================================================


def test_munoz_mid_season_transfer_gw1_starts_and_zero_phantom_rows(tmp_path):
    """
    AUD-001: Exact Muñoz (id=201, CRY->NFO) reproduction.
    - Played 54 mins and STARTED in GW1 (EVE 9 v CRY 8, fixture_id=3).
    - Current player.team_id is 18 (NFO, played NFO 18 v LEE 13, fixture_id=6).
    Must produce:
      * Exactly 1 row for GW1 (fixture_id=3) — ZERO phantom row for NFO (fixture_id=6)
      * started == 1 (NOT 0 from minutes>=60 heuristic)
      * team_id == 8 (CRY, NOT 9 EVE), opponent_team_id == 9, is_home == False
      * bps, xG, xA, defensive_contributions fully preserved
      * Pre-existing phantom row (201, 6) deleted cleanly
      * players.starts (11) NEVER clobbered
    """
    eng, Session, _ = _make_disposable_db(tmp_path, "munoz_transfer.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)

    ko1 = datetime.utcnow() - timedelta(days=9)
    db.add(Fixture(id=3, event_id=1, team_h_id=9, team_a_id=8, kickoff_time=ko1, finished=True, minutes=90))
    db.add(Fixture(id=6, event_id=1, team_h_id=18, team_a_id=13, kickoff_time=ko1, finished=True, minutes=90))

    # Muñoz currently on NFO (18) with official starts=11; unused sub on NFO (id=202)
    db.add(Player(id=201, web_name="Muñoz", team_id=18, element_type="DEF", now_cost=52, minutes=54, starts=11))
    db.add(Player(id=202, web_name="UnusedSub", team_id=18, element_type="DEF", now_cost=45, minutes=0, starts=0))

    # Pre-seed an old phantom row (201, 6) to verify cleanup removes it
    db.add(
        PlayerFixtureActual(
            season="2026-27",
            gameweek_id=1,
            player_id=201,
            fixture_id=6,
            team_id=18,
            opponent_team_id=13,
            is_home=True,
            minutes=0,
            started=0,
            data_source="fpl_live_explain_dgw",
        )
    )
    db.commit()

    live_payload = {
        "elements": [
            {
                "id": 201,
                "stats": {
                    "minutes": 54,
                    "starts": 1,
                    "total_points": 1,
                    "bps": -4,
                    "expected_goals": "0.23",
                    "expected_assists": "0.01",
                    "defensive_contribution": 4,
                },
                "explain": [
                    {"fixture": 3, "stats": [{"identifier": "minutes", "points": 1, "value": 54}]}
                ],
            },
            {
                "id": 202,
                "stats": {"minutes": 0, "starts": 0, "total_points": 0},
                "explain": [{"fixture": 6, "stats": []}],
            },
        ]
    }
    element_summaries = {
        201: {
            "history": [
                {
                    "fixture": 3,
                    "round": 1,
                    "opponent_team": 9,
                    "was_home": False,
                    "minutes": 54,
                    "starts": 1,
                    "total_points": 1,
                    "bps": -4,
                    "expected_goals": "0.23",
                    "expected_assists": "0.01",
                    "defensive_contribution": 4,
                }
            ]
        }
    }

    svc = FixtureActualsIngestionService(db, season="2026-27")
    res = svc.ingest_gameweek_actuals(1, live_payload=live_payload, element_summaries=element_summaries)

    assert res["status"] == "INGESTED"
    assert res["rows_deleted"] == 1  # Phantom (201, 6) deleted!

    munoz_rows = db.query(PlayerFixtureActual).filter(PlayerFixtureActual.player_id == 201).all()
    assert len(munoz_rows) == 1, f"Expected 1 row for Muñoz in GW1, got {len(munoz_rows)}"
    r = munoz_rows[0]
    assert r.fixture_id == 3
    assert r.team_id == 8  # Crystal Palace (actual historical club, NOT EVE 9 or NFO 18)
    assert r.opponent_team_id == 9  # Everton
    assert r.is_home is False
    assert r.minutes == 54
    assert r.started == 1  # Authoritative start preserved despite <60 mins!
    assert r.bps == -4
    assert r.expected_goals_postmatch == pytest.approx(0.23)
    assert r.expected_assists_postmatch == pytest.approx(0.01)
    assert r.defensive_contributions == 4
    assert r.data_source == "fpl_element_summary_transfer"

    # Valid 0-minute unused-sub record preserved for id=202
    sub_rows = db.query(PlayerFixtureActual).filter(PlayerFixtureActual.player_id == 202).all()
    assert len(sub_rows) == 1
    assert sub_rows[0].fixture_id == 6 and sub_rows[0].minutes == 0 and sub_rows[0].started == 0

    # sync_completed_gameweeks must NOT clobber players.starts
    sync_res = svc.sync_completed_gameweeks(start_gw=1, end_gw=1)
    assert db.query(Player).filter(Player.id == 201).first().starts == 11
    assert sync_res["parity"]["exact_minutes_matches"] == 1
    db.close()
    eng.dispose()


# ==============================================================================
# 3. POSTPONED, RESCHEDULED, SGW, DGW, BGW & data_checked GATING (AUD-015)
# ==============================================================================


def test_postponed_rescheduled_bgw_dgw_and_data_checked_gating(tmp_path):
    """AUD-015: Verify postponed kickoff clearing, stoppage-time LIVE status, data_checked gate, BGW, and DGW."""
    eng, Session, _ = _make_disposable_db(tmp_path, "fixtures_lifecycle.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.add(Player(id=301, web_name="CryPlayer", team_id=8, element_type="MID", now_cost=60))
    db.add(Player(id=302, web_name="NfoPlayer", team_id=18, element_type="DEF", now_cost=50))
    db.commit()

    ing = FPLDataIngestion()
    ko_orig = "2026-12-01T15:00:00Z"

    # 1. Initial sync schedules fixture 50 in GW2, and fixture 51 in stoppage time (90', NOT finished_provisional)
    ing.sync_fixtures(
        db,
        [
            {"id": 50, "event": 2, "team_h": 8, "team_a": 9, "kickoff_time": ko_orig, "finished": False, "minutes": 0},
            {
                "id": 51,
                "event": 2,
                "team_h": 18,
                "team_a": 13,
                "kickoff_time": ko_orig,
                "started": True,
                "finished": False,
                "finished_provisional": False,
                "minutes": 90,
                "team_h_score": 1,
                "team_a_score": 1,
            },
        ],
    )
    fx51 = db.query(Fixture).filter(Fixture.id == 51).first()
    assert fx51.finished_provisional is False, "90+ stoppage-time fixture was prematurely forced to finished_provisional=True!"
    team_states = FPLHistoryService(db)._resolve_team_fixture_states(2, is_completed_gw=False, is_live_gw=True)
    assert team_states[18]["status"] == "LIVE"

    # 2. Postpone fixture 50 (event=None, kickoff_time=None) -> kickoff_time MUST be cleared!
    ing.sync_fixtures(
        db,
        [{"id": 50, "event": None, "team_h": 8, "team_a": 9, "kickoff_time": None, "finished": False, "minutes": 0}],
    )
    fx50 = db.query(Fixture).filter(Fixture.id == 50).first()
    assert fx50.event_id is None
    assert fx50.kickoff_time is None, "Postponed fixture retained stale kickoff_time!"

    # RollingMinutesFeatureBuilder must exclude unscheduled/postponed fixtures from _team_kickoffs
    rfb = RollingMinutesFeatureBuilder(db, season="2026-27")
    rfb._ensure_loaded()
    assert 8 not in rfb._team_kickoffs, "Postponed fixture leaked into RollingMinutesFeatureBuilder._team_kickoffs!"

    # 3. data_checked gating: GW2 finished=True but data_checked=False MUST be skipped by sync_completed_gameweeks
    gw2 = db.query(Gameweek).filter(Gameweek.id == 2).first()
    gw2.finished = True
    gw2.data_checked = False
    fx51.finished = True
    fx51.finished_provisional = True
    db.commit()

    svc = FixtureActualsIngestionService(db, season="2026-27")
    res_unchecked = svc.sync_completed_gameweeks(start_gw=2, end_gw=2, require_data_checked=True)
    assert res_unchecked["completed_gws_checked"] == 0

    # 4. Reschedule fixture 50 into GW3 alongside fixture 52 (creating a DGW for CRY=8, BGW for NFO=18)
    ko3a = datetime.utcnow() - timedelta(days=3)
    ko3b = datetime.utcnow() - timedelta(days=1)
    db.add(Gameweek(id=3, name="GW3", deadline_time=ko3a - timedelta(hours=2), finished=True, data_checked=True))
    fx50.event_id = 3
    fx50.kickoff_time = ko3a
    fx50.finished = True
    db.add(Fixture(id=52, event_id=3, team_h_id=8, team_a_id=13, kickoff_time=ko3b, finished=True, minutes=90))
    db.commit()

    dgw_live = {
        "elements": [
            {
                "id": 301,
                "stats": {"minutes": 144, "starts": 2, "total_points": 9, "bps": 30, "expected_goals": "0.60"},
                "explain": [
                    {"fixture": 50, "stats": [{"identifier": "minutes", "points": 1, "value": 54}]},
                    {"fixture": 52, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]},
                ],
            }
        ]
    }
    dgw_summaries = {
        301: {
            "history": [
                {"fixture": 50, "round": 3, "opponent_team": 9, "was_home": True, "minutes": 54, "starts": 1, "total_points": 3, "bps": 10},
                {"fixture": 52, "round": 3, "opponent_team": 13, "was_home": True, "minutes": 90, "starts": 1, "total_points": 6, "bps": 20},
            ]
        }
    }
    res_dgw = svc.ingest_gameweek_actuals(3, live_payload=dgw_live, element_summaries=dgw_summaries, require_data_checked=True)
    assert res_dgw["status"] == "INGESTED"
    cry_rows = sorted(
        db.query(PlayerFixtureActual).filter(PlayerFixtureActual.player_id == 301, PlayerFixtureActual.gameweek_id == 3).all(),
        key=lambda r: r.fixture_id,
    )
    assert len(cry_rows) == 2
    assert (cry_rows[0].minutes, cry_rows[0].started) == (54, 1)
    assert (cry_rows[1].minutes, cry_rows[1].started) == (90, 1)
    # BGW team (NFO=18) has 0 rows in GW3
    assert db.query(PlayerFixtureActual).filter(PlayerFixtureActual.player_id == 302, PlayerFixtureActual.gameweek_id == 3).count() == 0

    db.close()
    eng.dispose()


# ==============================================================================
# 4. ARCHIVE EVALUATION JOIN INTEGRITY — GW15->GW25 POSTPONEMENT (AUD-007)
# ==============================================================================


def test_archive_evaluation_join_rejects_postponed_gw15_to_gw25_and_unfinalized(tmp_path):
    """
    AUD-007: Reproduce exact GW15->GW25 postponed-fixture cross-GW misjoin.
    - Finalized pre-deadline GW15 archive predicts player 401 in fixture 145 (GW15) + BGW player 402 (fixture 0).
    - Fixture 145 is postponed to GW25 and played in GW25 (12 pts).
    - get_verified_evaluation_rows(gameweeks=[15]) MUST NOT join GW25's 12 pts onto GW15!
    - Also verifies unfinalized actuals (data_checked=False) are rejected, and valid finalized GW15 matches succeed.
    """
    eng, Session, _ = _make_disposable_db(tmp_path, "archive_join.db")
    db = Session()
    db.add(Team(id=1, name="Arsenal", short_name="ARS"))
    db.add(Team(id=2, name="Chelsea", short_name="CHE"))
    db.add(Team(id=3, name="BlankFC", short_name="BLK"))

    dl15 = datetime(2026, 12, 12, 13, 30, 0)
    dl25 = datetime(2027, 2, 14, 13, 30, 0)
    db.add(Gameweek(id=15, name="GW15", deadline_time=dl15, finished=True, data_checked=True))
    db.add(Gameweek(id=25, name="GW25", deadline_time=dl25, finished=True, data_checked=True))

    # Fixture 145 postponed from GW15 -> GW25; Fixture 146 stayed and finished in GW15
    db.add(Fixture(id=145, event_id=25, team_h_id=1, team_a_id=2, kickoff_time=dl25 + timedelta(hours=2), finished=True, minutes=90))
    db.add(Fixture(id=146, event_id=15, team_h_id=2, team_a_id=1, kickoff_time=dl15 + timedelta(hours=2), finished=True, minutes=90))

    db.add(Player(id=401, web_name="PostponedStar", team_id=1, element_type="MID", now_cost=80))
    db.add(Player(id=402, web_name="BgwPlayer", team_id=3, element_type="DEF", now_cost=45))
    db.add(Player(id=403, web_name="PlayedStar", team_id=2, element_type="FWD", now_cost=90))

    run = PredictionRun(
        run_id="2026-27_gw15_canonical_test",
        season="2026-27",
        anchor_gw=15,
        end_gw=21,
        run_type="PRE_DEADLINE_CANONICAL",
        validity_tier="VERIFIED_PRE_DEADLINE",
        is_canonical_champion=True,
        is_verified_pre_deadline=True,
        is_finalized=True,
        model_version="v2",
        created_at_utc=dl15 - timedelta(hours=2),
        finalized_at_utc=dl15 - timedelta(hours=1, minutes=59),
        gw_deadline_utc=dl15,
        rows_written=3,
    )
    db.add(run)
    db.flush()

    db.add_all(
        [
            PlayerFixturePrediction(
                run_id=run.run_id, season="2026-27", gameweek_id=15, team_id=1,
                player_id=401, fixture_id=145, horizon_offset=0, expected_minutes=85.0, calibrated_xp=6.0,
            ),
            PlayerFixturePrediction(
                run_id=run.run_id, season="2026-27", gameweek_id=15, team_id=3,
                player_id=402, fixture_id=0, horizon_offset=0, expected_minutes=0.0, calibrated_xp=0.0,
            ),
            PlayerFixturePrediction(
                run_id=run.run_id, season="2026-27", gameweek_id=15, team_id=2,
                player_id=403, fixture_id=146, horizon_offset=0, expected_minutes=88.0, calibrated_xp=5.5,
            ),
        ]
    )

    # Actual for fixture 145 occurred in GW25 (12 pts) — MUST NOT join GW15!
    db.add(
        PlayerFixtureActual(
            season="2026-27", gameweek_id=25, player_id=401, fixture_id=145,
            team_id=1, opponent_team_id=2, is_home=True, minutes=90, started=1,
            played_60_plus=1, total_points=12, finalized_at_utc=dl25 + timedelta(hours=5),
        )
    )
    # Valid finalized actual for fixture 146 in GW15 (9 pts)
    db.add(
        PlayerFixtureActual(
            season="2026-27", gameweek_id=15, player_id=403, fixture_id=146,
            team_id=2, opponent_team_id=1, is_home=True, minutes=90, started=1,
            played_60_plus=1, total_points=9, finalized_at_utc=dl15 + timedelta(hours=5),
        )
    )
    db.commit()

    arch = PredictionArchiveService(db, season="2026-27")
    rows = {r["player_id"]: r for r in arch.get_verified_evaluation_rows(canonical_only=True, max_horizon=0, gameweeks=[15])}

    # Postponed GW15->GW25 fixture MUST NOT silently score 12 pts
    assert rows[401]["evaluation_status"] == "POSTPONED_OR_MOVED"
    assert rows[401]["has_actual"] is False
    assert rows[401]["actual_total_points"] is None
    assert rows[401]["actual_gameweek_id"] is None

    # BGW fixture_id=0 classified explicitly
    assert rows[402]["evaluation_status"] == "BGW_NO_FIXTURE"
    assert rows[402]["has_actual"] is False

    # Valid finalized GW15 match accepted
    assert rows[403]["evaluation_status"] == "FINALIZED_MATCH"
    assert rows[403]["has_actual"] is True
    assert rows[403]["actual_gameweek_id"] == 15
    assert rows[403]["actual_total_points"] == 9

    # matched_only=True returns strictly the 1 valid finalized match
    matched = arch.get_verified_evaluation_rows(canonical_only=True, max_horizon=0, gameweeks=[15], matched_only=True)
    assert [m["player_id"] for m in matched] == [403]

    # Unfinalized GW (data_checked=False) rejects match under require_finalized_actuals=True
    db.query(Gameweek).filter(Gameweek.id == 15).update({"data_checked": False})
    db.commit()
    rows_unfin = {r["player_id"]: r for r in arch.get_verified_evaluation_rows(canonical_only=True, max_horizon=0, gameweeks=[15])}
    assert rows_unfin[403]["evaluation_status"] == "UNFINALIZED_ACTUAL"
    assert rows_unfin[403]["has_actual"] is False
    assert rows_unfin[403]["actual_total_points"] is None

    db.close()
    eng.dispose()


# ==============================================================================
# 5. TRANSFER HIT ACCOUNTING — HISTORICAL net_gw_score & 1/4/7-GW HORIZONS (AUD-020)
# ==============================================================================


def test_transfer_hit_accounting_1gw_4gw_7gw_horizons_and_multi_transfers():
    """
    AUD-020: Explicit mathematical verification of one-time transfer hit accounting across
    1-GW, 4-GW, and 7-GW horizons, plus single/multi transfers, FTs, rolled FTs, and chips.
    """
    # Transfer hit cost rules
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(1, free_transfers=1) == 0
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(1, free_transfers=0) == 4
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(2, free_transfers=1) == 4
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(3, free_transfers=1) == 8
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(4, free_transfers=0, active_chip="wildcard") == 0
    assert RollVsTransferEvaluator.compute_transfer_hit_cost(5, free_transfers=1, active_chip="freehit") == 0

    # Rolled FT rules (cap at 5; WC/FH preserves banked FTs without +1 accrual)
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(0, 1) == 2
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(0, 4) == 5
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(0, 5) == 5
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(2, 3) == 2  # 3-2=1 +1=2
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(2, 1) == 1  # max(0,1-2)=0 +1=1
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(4, 3, active_chip="wildcard") == 3
    assert RollVsTransferEvaluator.compute_resulting_free_transfers(0, 2, active_chip="freehit") == 2

    # Horizon-consistent one-time hit scaling:
    # net_xp = w_0*(XI_0 - hit) + sum_{k>=1} w_k*XI_k == gross_xp - w_0*hit
    w_1gw = [1.0]
    w_4gw = [0.55, 0.20, 0.15, 0.10]
    w_7gw = [0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05]

    # Single -4 hit
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(4, w_1gw) == pytest.approx(4.0)
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(4, w_4gw) == pytest.approx(2.20)
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(4, w_7gw) == pytest.approx(1.20)

    # Double -8 hit (2 extra transfers)
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(8, w_1gw) == pytest.approx(8.0)
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(8, w_4gw) == pytest.approx(4.40)
    assert RollVsTransferEvaluator.compute_horizon_weighted_hit(8, w_7gw) == pytest.approx(2.40)

    # Exact identity check against explicit GW-by-GW discounted sum for all 3 horizons
    for weights, uniform_gain_per_gw, hit in [
        (w_1gw, 4.0, 4),   # 1-GW exact break-even at +4.0/gw
        (w_4gw, 2.20, 4),  # 4-GW exact break-even at +2.20/gw (= +4.0 discounted GW0-equiv)
        (w_7gw, 1.20, 4),  # 7-GW exact break-even at +1.20/gw (= +4.0 discounted GW0-equiv)
    ]:
        base_xi = [50.0] * len(weights)
        new_xi = [50.0 + uniform_gain_per_gw] * len(weights)
        explicit_base = sum(w * x for w, x in zip(weights, base_xi))
        explicit_new_net = weights[0] * (new_xi[0] - hit) + sum(w * x for w, x in zip(weights[1:], new_xi[1:]))
        gross_new = sum(w * x for w, x in zip(weights, new_xi))
        helper_new_net = RollVsTransferEvaluator.compute_net_horizon_score(gross_new, hit, weights)
        assert helper_new_net == pytest.approx(explicit_new_net, abs=1e-4)
        assert helper_new_net == pytest.approx(explicit_base, abs=1e-4)

    # A transfer gaining +2.50/gw over 4 GWs (+10.0 cumulative) MUST beat a -4 hit (previously failed under -4.0 subtraction!)
    assert RollVsTransferEvaluator.compute_net_horizon_score(52.50, 4, w_4gw) > 50.0
    # A transfer gaining +1.50/gw over 7 GWs (+10.5 cumulative) MUST beat a -4 hit
    assert RollVsTransferEvaluator.compute_net_horizon_score(51.50, 4, w_7gw) > 50.0


def test_historical_net_gw_score_deducts_transfer_hit_and_suspended_classification(tmp_path):
    """AUD-020: Completed GW net_gw_score = gross - hit (consistent with live GW), and status='s' -> SUSPENDED."""
    eng, Session, _ = _make_disposable_db(tmp_path, "hit_and_suspended.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)

    susp_player = Player(id=501, web_name="RedCard", team_id=8, element_type="DEF", now_cost=50, status="s", chance_of_playing_next_round=0)
    db.add(susp_player)
    for pid in range(1, 16):
        pos = "GKP" if pid <= 2 else ("DEF" if pid <= 7 else ("MID" if pid <= 12 else "FWD"))
        db.add(Player(id=pid, web_name=f"P{pid}", team_id=8, element_type=pos, now_cost=50, status="a"))
    db.add(UserSquad(id=1, fpl_entry_id=777, name="HitTest"))
    db.commit()

    # Suspended eligibility check
    elig = CurrentGameStateManager(db).evaluate_player_eligibility(susp_player)
    assert elig["eligibility_status"] == PlayerEligibilityStatus.SUSPENDED
    assert elig["is_optimizer_eligible"] is False

    # Reconcile completed GW1 with GROSS=60, hit=-4, official total_points=56
    svc = FPLHistoryService(db, allow_external_fetch=True)
    fake_history = {
        "current": [
            {"event": 1, "points": 60, "total_points": 56, "event_transfers": 2, "event_transfers_cost": 4, "bank": 10, "value": 1000}
        ],
        "chips": [],
    }
    fake_picks = {
        "active_chip": None,
        "entry_history": fake_history["current"][0],
        "picks": [
            {"element": pid, "position": pid, "multiplier": (2 if pid == 1 else (1 if pid <= 11 else 0)), "is_captain": (pid == 1), "is_vice_captain": (pid == 2)}
            for pid in range(1, 16)
        ],
    }
    fake_live = {pid: {"total_points": 5, "minutes": 90, "played": True, "fixture_points": {}} for pid in range(1, 16)}

    with patch.object(svc, "fetch_fpl_entry_history", return_value=fake_history), patch.object(
        svc, "fetch_fpl_entry_picks", return_value=fake_picks
    ), patch.object(svc, "fetch_fpl_live_elements", return_value=fake_live), patch.object(
        svc, "fetch_fpl_entry_profile", return_value={"id": 777, "current_event": 1}
    ):
        svc.reconcile_historical_snapshots(target_entry_id=777)

    snap = db.query(GameweekTeamSnapshot).filter(GameweekTeamSnapshot.fpl_entry_id == 777, GameweekTeamSnapshot.gameweek_id == 1).first()
    assert snap is not None
    assert snap.points_cost == 4
    assert snap.net_gw_score == 56, f"Expected net_gw_score=56 (60 gross - 4 hit), got {snap.net_gw_score}"
    assert snap.overall_points == 56

    db.close()
    eng.dispose()


# ==============================================================================
# 6. HISTORICAL CACHE RELIABILITY & ATOMIC TRANSACTIONS (AUD-027, AUD-028)
# ==============================================================================


def test_history_cache_never_poisons_on_error_and_is_thread_safe(tmp_path):
    """AUD-027: Failed live fetch must NOT cache {} for 1h; concurrent cache ops must be thread-safe."""
    eng, Session, _ = _make_disposable_db(tmp_path, "cache_safety.db")
    db = Session()
    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.close()

    clear_history_cache()
    svc = FPLHistoryService(Session(), allow_external_fetch=True)

    # 1. Simulate transient timeout on completed GW1
    with patch.object(svc.session, "get", side_effect=requests.Timeout("transient timeout")):
        res_err = svc.fetch_fpl_live_elements(1)
    assert res_err == {}
    assert "live_elements_1" not in _HISTORY_CACHE, "Failed fetch poisoned _HISTORY_CACHE with empty {}!"

    # 2. Immediate retry after API recovers MUST return real data (not stale {})
    good_resp = MagicMock(ok=True)
    good_resp.json.return_value = {
        "elements": [{"id": 10, "stats": {"total_points": 14, "minutes": 90}, "explain": []}]
    }
    with patch.object(svc.session, "get", return_value=good_resp):
        res_ok = svc.fetch_fpl_live_elements(1)
    assert res_ok[10]["total_points"] == 14
    assert "live_elements_1" in _HISTORY_CACHE

    # 3. Concurrent cache read/write/clear stress test (8 threads)
    errors = []

    def _stress_worker(idx: int):
        s = Session()
        h = FPLHistoryService(s, allow_external_fetch=True)
        try:
            for _ in range(25):
                if idx % 3 == 0:
                    clear_history_cache()
                else:
                    with patch.object(h.session, "get", return_value=good_resp):
                        d = h.fetch_fpl_live_elements(1)
                        assert d[10]["total_points"] == 14
        except Exception as exc:
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=_stress_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert errors == [], f"Concurrent _HISTORY_CACHE errors: {errors}"
    svc.db.close()
    eng.dispose()


def test_sync_all_and_draft_transfer_atomic_rollback(tmp_path):
    """AUD-028: Mid-sync failure rolls back all 4 tables; mid-draft-transfer failure rolls back picks."""
    eng, Session, _ = _make_disposable_db(tmp_path, "atomicity.db")
    db = Session()

    ing = FPLDataIngestion()
    with patch.object(
        ing,
        "fetch_bootstrap_static",
        return_value={
            "teams": [{"id": 1, "name": "Arsenal", "short_name": "ARS"}],
            "events": [{"id": 1, "name": "GW1", "finished": False}],
            "elements": [{"id": 1, "web_name": "Saka", "team": 1, "element_type": 3, "now_cost": 100}],
        },
    ), patch.object(ing, "fetch_fixtures", return_value=[{"id": 1}]), patch.object(
        ing, "sync_fixtures", side_effect=RuntimeError("simulated fixture failure")
    ):
        with pytest.raises(RuntimeError, match="simulated fixture failure"):
            ing.sync_all(db)

    # Atomic rollback: teams, gameweeks, players must ALL be 0!
    assert db.query(Team).count() == 0
    assert db.query(Gameweek).count() == 0
    assert db.query(Player).count() == 0

    # Draft transfer atomicity: seed 16 valid players (2 GKP, 5 DEF, 5 MID, 4 FWD) across 5 clubs
    _seed_minimal_league(db, finished_gw=1, next_gw=2)
    db.merge(Team(id=19, name="Tottenham", short_name="TOT", strength=3))
    club_ids = [8, 9, 13, 18, 19]
    for pid in range(1, 17):
        pos = "GKP" if pid <= 2 else ("DEF" if pid <= 7 else ("MID" if pid <= 12 else "FWD"))
        tid = club_ids[(pid - 1) % 5] if pid <= 15 else club_ids[(15 - 1) % 5]
        db.add(Player(id=pid, web_name=f"P{pid}", team_id=tid, element_type=pos, now_cost=50, status="a"))
    db.commit()

    usm = UserSquadManager(db)
    # Legal 3-5-2 starting XI (1 GKP, 3 DEF, 5 MID, 2 FWD)
    usm.update_user_squad(
        player_ids=list(range(1, 16)),
        starter_ids=[1, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14],
        bank=20,
        free_transfers=1,
        captain_id=13,
        vice_captain_id=14,
        validate_formation=True,
    )
    picks_before = [pk.player_id for pk in sorted(db.query(UserPick).all(), key=lambda x: x.position)]

    # Attempt transfer 15 -> 16 (both FWD), fail on history save -> picks MUST roll back to picks_before!
    with patch.object(usm, "_save_draft_transfer_history", side_effect=RuntimeError("history write failed")):
        with pytest.raises(RuntimeError, match="history write failed"):
            usm.apply_draft_transfer(player_out_id=15, player_in_id=16)

    db.expire_all()
    picks_after = [pk.player_id for pk in sorted(db.query(UserPick).all(), key=lambda x: x.position)]
    assert picks_after == picks_before, "Non-atomic draft transfer left picks mutated despite history write failure!"

    db.close()
    eng.dispose()
