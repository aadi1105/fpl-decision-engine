"""
Focused isolated tests for P2 Automatic Live Matchday Refresher:
  1. Combined live player & fixture refresh via GET endpoints with zero DB writes.
  2. Single-flight coalescing under concurrent requests (N threads -> 1 upstream pair).
  3. Adaptive refresh cadence transitions (ACTIVE_MATCH, FINISHED_PROVISIONAL,
     BETWEEN_MATCHES_PROVISIONAL, pre-kickoff resume at T-2m, BETWEEN_MATCHES, ALL_FINISHED).
  4. Player live-point semantics: unstarted pending, genuine 0-pt appearance, unused sub in
     active LIVE match (pending, not 0-pt appearance), FINISHED_PROVISIONAL vs FINISHED.
  5. Stale-cache fallback on upstream 5xx/timeout without overwriting a valid cached snapshot.
  6. HTTP 429 rate-limit handling with Retry-After and exponential backoff.

All tests run on strictly isolated in-memory SQLite databases and mocked upstream HTTP.
Never touches live fpl_engine.db or external network.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base, get_db
from backend.main import app
from backend.models import Fixture, Gameweek, GameweekTeamSnapshot, Player, Team, UserPick, UserSquad
from backend.services.live_matchday_refresher import (
    POLL_ACTIVE_MATCH_SECONDS,
    POLL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS,
    POLL_FINISHED_PROVISIONAL_SECONDS,
    TTL_ACTIVE_MATCH_SECONDS,
    TTL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS,
    TTL_FINISHED_PROVISIONAL_SECONDS,
    LiveMatchdayRefresher,
    clear_live_matchday_cache,
    compute_adaptive_cadence,
    normalize_upstream_fixture,
)


def _make_isolated_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, SessionFactory


def _seed_live_gw18_world(db: Session) -> Dict[str, Any]:
    """
    Seed a minimal isolated GW18 LIVE world with 5 fixtures covering every fixture/player state:
      - fx 1801 (T1 vs T2): NOT_STARTED (kickoff in +3h)
      - fx 1802 (T3 vs T4): LIVE (min=42) -> starter genuine 0-pt (mins=42, pts=0) + unused sub (mins=0, pts=0)
      - fx 1803 (T5 vs T6): FINISHED_PROVISIONAL (min=90, fin=False, fin_prov=True)
      - fx 1804 (T7 vs T8): FINISHED (min=90, fin=True, fin_prov=True)
      - fx 1805 (T9 vs T10): POSTPONED (kickoff=None, started=False)
    """
    now = datetime(2026, 12, 30, 20, 0, 0)
    for tid in range(1, 11):
        db.add(Team(id=tid, name=f"Club{tid}", short_name=f"C{tid:02d}", strength=3))

    db.add_all([
        Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_previous=True),
        Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(hours=26), finished=False, data_checked=False, is_current=True),
        Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
    ])

    # Stale DB fixture states (all initially NOT_STARTED except fx 1805 postponed) to prove live override works without DB writes!
    db.add_all([
        Fixture(id=1801, event_id=18, team_h_id=1, team_a_id=2, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now + timedelta(hours=3), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=1802, event_id=18, team_h_id=3, team_a_id=4, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(minutes=45), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=1803, event_id=18, team_h_id=5, team_a_id=6, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=2), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=1804, event_id=18, team_h_id=7, team_a_id=8, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=24), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=1805, event_id=18, team_h_id=9, team_a_id=10, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=None, team_h_difficulty=3, team_a_difficulty=3),
    ])

    # 15 players in squad:
    # 1 (GKP, T1 - NOT_STARTED)
    # 2 (DEF, T3 - LIVE genuine 0-pt starter, mins=42, pts=0)
    # 3 (DEF, T4 - LIVE unused sub during active match, mins=0, pts=0)
    # 4 (DEF, T5 - FINISHED_PROVISIONAL scored 6 pts, bonus=2 provisional)
    # 5 (DEF, T7 - FINISHED scored 8 pts, bonus=2 confirmed)
    # 6 (MID, T9 - POSTPONED)
    # 7..15 (remaining squad players on T1/T7/T8)
    squad_defs = [
        (1, "UnstartedGK", "GKP", 1),
        (2, "LiveZeroDef", "DEF", 3),
        (3, "LiveUnusedSub", "DEF", 4),
        (4, "ProvScorer", "DEF", 5),
        (5, "FinalScorer", "DEF", 7),
        (6, "PostponedMid", "MID", 9),
        (7, "LiveGoalMid", "MID", 3),
        (8, "FinalMid", "MID", 8),
        (9, "UnstartedMid", "MID", 2),
        (10, "CapFwd", "FWD", 5),
        (11, "VcFwd", "FWD", 7),
        (12, "BenchGK", "GKP", 4),
        (13, "BenchProvDnp", "DEF", 6),
        (14, "BenchFinDnp", "MID", 8),
        (15, "BenchUnstarted", "FWD", 1),
    ]
    for pid, name, pos, tid in squad_defs:
        db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=55, status="a", chance_of_playing_next_round=100, minutes=900))

    sq = UserSquad(fpl_entry_id=900001, name="Test Squad", bank=3, free_transfers=1)
    db.add(sq)
    db.flush()
    picks_json = []
    for idx, (pid, name, pos, tid) in enumerate(squad_defs, start=1):
        is_c = pid == 10
        is_vc = pid == 11
        mult = 2 if is_c else (1 if idx <= 11 else 0)
        db.add(UserPick(squad_id=sq.id, player_id=pid, position=idx, is_captain=is_c, is_vice_captain=is_vc, multiplier=mult))
        picks_json.append({
            "id": pid, "web_name": name, "position": pos, "team_id": tid, "team_name": f"C{tid:02d}",
            "now_cost": 55, "now_cost_str": "£5.5m", "position_order": idx, "is_starter": idx <= 11,
            "is_captain": is_c, "is_vice_captain": is_vc, "multiplier": mult, "effective_multiplier": mult,
            "actual_pts": None, "projected_xp": 4.0, "live_minutes": 0, "played": False,
        })

    db.add(GameweekTeamSnapshot(
        fpl_entry_id=900001, gameweek_id=18,
        picks_json=json.dumps(picks_json),
        starting_xi_ids=json.dumps(list(range(1, 12))),
        bench_ids=json.dumps(list(range(12, 16))),
        captain_id=10, vice_captain_id=11, active_chip="none",
        starting_xi_points=0, captain_bonus=0, bench_points=0,
        transfers_count=0, points_cost=0, net_gw_score=0, overall_points=1108,
        bank=3, team_value=1030, is_final=False,
    ))
    db.commit()
    return {"now": now}


def _mock_upstream_payloads(now: datetime) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    live_payload = {
        "elements": [
            {"id": 1, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": []},
            {"id": 2, "stats": {"total_points": 0, "minutes": 42, "bonus": 0, "bps": 6}, "explain": [{"fixture": 1802, "stats": [{"identifier": "minutes", "points": 1, "value": 42}, {"identifier": "yellow_cards", "points": -1, "value": 1}]}]},
            {"id": 3, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 1802, "stats": []}]},
            {"id": 4, "stats": {"total_points": 6, "minutes": 90, "bonus": 2, "bps": 28}, "explain": [{"fixture": 1803, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}]}]},
            {"id": 5, "stats": {"total_points": 8, "minutes": 90, "bonus": 2, "bps": 32}, "explain": [{"fixture": 1804, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}, {"identifier": "bonus", "points": 2, "value": 2}]}]},
            {"id": 6, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": []},
            {"id": 7, "stats": {"total_points": 7, "minutes": 42, "bonus": 0, "bps": 25}, "explain": [{"fixture": 1802, "stats": [{"identifier": "minutes", "points": 1, "value": 42}, {"identifier": "goals_scored", "points": 6, "value": 1}]}]},
            {"id": 8, "stats": {"total_points": 2, "minutes": 90, "bonus": 0, "bps": 12}, "explain": [{"fixture": 1804, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}]},
            {"id": 9, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": []},
            {"id": 10, "stats": {"total_points": 5, "minutes": 90, "bonus": 0, "bps": 22}, "explain": [{"fixture": 1803, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "assists", "points": 3, "value": 1}]}]},
            {"id": 11, "stats": {"total_points": 2, "minutes": 90, "bonus": 0, "bps": 11}, "explain": [{"fixture": 1804, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}]},
            {"id": 12, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 1802, "stats": []}]},
            {"id": 13, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 1803, "stats": []}]},
            {"id": 14, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 1804, "stats": []}]},
            {"id": 15, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": []},
        ]
    }
    fixtures_payload = [
        {"id": 1801, "event": 18, "team_h": 1, "team_a": 2, "team_h_score": None, "team_a_score": None, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": (now + timedelta(hours=3)).isoformat() + "Z"},
        {"id": 1802, "event": 18, "team_h": 3, "team_a": 4, "team_h_score": 1, "team_a_score": 0, "started": True, "finished": False, "finished_provisional": False, "minutes": 42, "kickoff_time": (now - timedelta(minutes=45)).isoformat() + "Z"},
        {"id": 1803, "event": 18, "team_h": 5, "team_a": 6, "team_h_score": 1, "team_a_score": 0, "started": True, "finished": False, "finished_provisional": True, "minutes": 90, "kickoff_time": (now - timedelta(hours=2)).isoformat() + "Z"},
        {"id": 1804, "event": 18, "team_h": 7, "team_a": 8, "team_h_score": 2, "team_a_score": 0, "started": True, "finished": True, "finished_provisional": True, "minutes": 90, "kickoff_time": (now - timedelta(hours=24)).isoformat() + "Z"},
        {"id": 1805, "event": 18, "team_h": 9, "team_a": 10, "team_h_score": None, "team_a_score": None, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": None},
    ]
    return live_payload, fixtures_payload


def _fake_http_response(payload: Any, status_code: int = 200, headers: Dict[str, str] | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    resp.json.return_value = payload
    return resp


# ---------------------------------------------------------------------------
# 1 & 4. Combined Refresh, Semantics, and Zero DB Writes via FastAPI Endpoints
# ---------------------------------------------------------------------------


def test_combined_live_refresh_endpoint_semantics_and_zero_db_writes():
    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    seed = _seed_live_gw18_world(db)
    now = seed["now"]
    db.close()

    live_payload, fixtures_payload = _mock_upstream_payloads(now)
    write_sql: List[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _track_writes(_conn, _cursor, statement, *_args):
        norm = " ".join(statement.strip().upper().split())
        if norm.startswith(("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER")):
            write_sql.append(norm)

    refresher = LiveMatchdayRefresher(clock_utc=lambda: now)
    upstream_calls: List[str] = []

    def _mock_get(url: str, timeout: float = 10.0):
        upstream_calls.append(url)
        if "/event/18/live/" in url:
            return _fake_http_response(live_payload)
        if "/fixtures/?event=18" in url:
            return _fake_http_response(fixtures_payload)
        raise AssertionError(f"Unexpected upstream URL: {url}")

    refresher._session.get = _mock_get  # type: ignore[method-assign]

    def _override_db():
        s = SessionFactory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with patch("backend.services.live_matchday_refresher.get_live_matchday_refresher", return_value=refresher):
            client = TestClient(app)
            # First call populates shared cache via combined live + fixtures refresh
            r1 = client.get("/api/v1/user-squad/gameweek/18")
            assert r1.status_code == 200
            snap = r1.json()

            # Second call to /fpl/live/18 hits the EXACT same shared cache -> zero extra HTTP calls!
            r2 = client.get("/api/v1/fpl/live/18")
            assert r2.status_code == 200
            live_api = r2.json()
    finally:
        app.dependency_overrides.pop(get_db, None)

    # Exactly 1 combined upstream fetch pair (2 requests total across both endpoints)
    assert len(upstream_calls) == 2
    assert any("/event/18/live/" in u for u in upstream_calls)
    assert any("/fixtures/?event=18" in u for u in upstream_calls)
    # Zero DB writes occurred!
    assert write_sql == []

    # Freshness metadata present on both endpoints
    assert snap["fetched_at_utc"] is not None
    assert snap["live_fetched_at_utc"] == snap["fetched_at_utc"]
    assert snap["live_data_stale"] is False
    assert snap["live_refresh_window"] == "ACTIVE_MATCH"
    assert snap["live_next_poll_seconds"] == POLL_ACTIVE_MATCH_SECONDS
    assert snap["has_provisional_fixtures"] is True
    assert live_api["fetched_at_utc"] == snap["fetched_at_utc"]
    assert live_api["live_data_stale"] is False

    # Verify all 5 fixture & player point semantics:
    by_id = {p["id"]: p for p in snap["picks"]}

    # 1) Unstarted player -> pending
    assert by_id[1]["fixture_status"] == "NOT_STARTED"
    assert by_id[1]["actual_pts"] is None
    assert by_id[1]["played"] is False
    assert by_id[1]["points_status"] == "PENDING"

    # 2) Postponed player -> pending
    assert by_id[6]["fixture_status"] == "POSTPONED"
    assert by_id[6]["actual_pts"] is None
    assert by_id[6]["played"] is False

    # 3) Genuine 0-point appearance in LIVE match -> actual_pts=0, played=True, mins=42
    assert by_id[2]["fixture_status"] == "LIVE"
    assert by_id[2]["actual_pts"] == 0
    assert by_id[2]["played"] is True
    assert by_id[2]["live_minutes"] == 42

    # 4) Unused substitute during ACTIVE LIVE match -> pending (NOT completed 0-pt appearance!)
    assert by_id[3]["fixture_status"] == "LIVE"
    assert by_id[3]["actual_pts"] is None
    assert by_id[3]["played"] is False
    assert by_id[3]["points_status"] == "PENDING_SUB"
    assert by_id[3]["gw_fixtures"][0]["status"] == "LIVE"
    assert by_id[12]["fixture_status"] == "LIVE"
    assert by_id[12]["actual_pts"] is None
    assert by_id[12]["points_status"] == "PENDING_SUB"

    # 5) FINISHED_PROVISIONAL distinct from FINISHED (never claims bonus confirmed)
    assert by_id[4]["fixture_status"] == "FINISHED_PROVISIONAL"
    assert by_id[4]["actual_pts"] == 6
    assert by_id[4]["is_provisional"] is True
    assert by_id[4]["bonus_confirmed"] is False
    assert by_id[4]["gw_fixtures"][0]["status"] == "FINISHED_PROVISIONAL"

    # 6) FINISHED only when official finished=True
    assert by_id[5]["fixture_status"] == "FINISHED"
    assert by_id[5]["actual_pts"] == 8
    assert by_id[5]["is_provisional"] is False
    assert by_id[5]["bonus_confirmed"] is True
    assert by_id[5]["gw_fixtures"][0]["status"] == "FINISHED"

    # 7) Live GW total updated dynamically (0 + 6 + 8 + 7 + 2 + 5*2 + 2 = 35; cap bonus = 5)
    assert snap["starting_xi_points"] == 35
    assert snap["captain_bonus"] == 5
    assert snap["net_gw_score"] == 35

    engine.dispose()


# ---------------------------------------------------------------------------
# 2. Single-Flight Coalescing Under Concurrent Requests
# ---------------------------------------------------------------------------


def test_single_flight_coalesces_concurrent_requests_into_one_upstream_fetch():
    now = datetime(2026, 12, 30, 20, 0, 0)
    live_payload, fixtures_payload = _mock_upstream_payloads(now)
    refresher = LiveMatchdayRefresher(clock_utc=lambda: now)

    call_count_lock = threading.Lock()
    call_counts = {"live": 0, "fixtures": 0}
    barrier_reached = threading.Event()

    def _slow_get(url: str, timeout: float = 10.0):
        with call_count_lock:
            if "/event/18/live/" in url:
                call_counts["live"] += 1
            elif "/fixtures/?event=18" in url:
                call_counts["fixtures"] += 1
        barrier_reached.set()
        time.sleep(0.15)  # Hold leader open while 7 followers arrive
        if "/event/18/live/" in url:
            return _fake_http_response(live_payload)
        return _fake_http_response(fixtures_payload)

    refresher._session.get = _slow_get  # type: ignore[method-assign]

    results = []
    errors = []

    def _worker():
        try:
            results.append(refresher.get_live_snapshot(18))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert errors == []
    assert len(results) == 8
    assert call_counts == {"live": 1, "fixtures": 1}
    assert all(r.has_upstream_data and not r.is_stale for r in results)
    assert len({r.fetched_at_utc for r in results}) == 1


# ---------------------------------------------------------------------------
# 3. Adaptive Refresh Cadence Transitions
# ---------------------------------------------------------------------------


def test_adaptive_cadence_transitions_across_all_matchday_windows():
    base = datetime(2026, 12, 30, 18, 0, 0)

    # A. ACTIVE_MATCH (live fixture in play)
    fx_live = [normalize_upstream_fixture({"id": 1, "event": 18, "team_h": 1, "team_a": 2, "started": True, "finished": False, "finished_provisional": False, "minutes": 30, "kickoff_time": (base - timedelta(minutes=35)).isoformat() + "Z"}, 18)]
    cad_live = compute_adaptive_cadence(fx_live, now_utc=base)
    assert cad_live["refresh_window"] == "ACTIVE_MATCH"
    assert cad_live["cache_ttl_seconds"] == TTL_ACTIVE_MATCH_SECONDS
    assert cad_live["recommended_poll_seconds"] == POLL_ACTIVE_MATCH_SECONDS

    # B. Pre-kickoff resume ~2 minutes before next fixture kickoff
    fx_imminent = [normalize_upstream_fixture({"id": 2, "event": 18, "team_h": 3, "team_a": 4, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": (base + timedelta(seconds=90)).isoformat() + "Z"}, 18)]
    cad_imminent = compute_adaptive_cadence(fx_imminent, now_utc=base)
    assert cad_imminent["refresh_window"] == "ACTIVE_MATCH"
    assert cad_imminent["recommended_poll_seconds"] == POLL_ACTIVE_MATCH_SECONDS

    # C. FINISHED_PROVISIONAL (recent post-match provisional bonus wait -> ~2.5 min)
    fx_recent_prov = [normalize_upstream_fixture({"id": 3, "event": 18, "team_h": 5, "team_a": 6, "started": True, "finished": False, "finished_provisional": True, "minutes": 90, "kickoff_time": (base - timedelta(minutes=115)).isoformat() + "Z"}, 18)]
    cad_prov = compute_adaptive_cadence(fx_recent_prov, now_utc=base)
    assert cad_prov["refresh_window"] == "FINISHED_PROVISIONAL"
    assert cad_prov["cache_ttl_seconds"] == TTL_FINISHED_PROVISIONAL_SECONDS
    assert cad_prov["recommended_poll_seconds"] == POLL_FINISHED_PROVISIONAL_SECONDS

    # D. BETWEEN_MATCHES_PROVISIONAL (overnight provisional fixture + next kickoff 4h away -> ~10m heartbeat)
    fx_overnight_prov = [
        normalize_upstream_fixture({"id": 4, "event": 18, "team_h": 5, "team_a": 6, "started": True, "finished": False, "finished_provisional": True, "minutes": 90, "kickoff_time": (base - timedelta(hours=18)).isoformat() + "Z"}, 18),
        normalize_upstream_fixture({"id": 5, "event": 18, "team_h": 7, "team_a": 8, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": (base + timedelta(hours=4)).isoformat() + "Z"}, 18),
    ]
    cad_hb = compute_adaptive_cadence(fx_overnight_prov, now_utc=base)
    assert cad_hb["refresh_window"] == "BETWEEN_MATCHES_PROVISIONAL"
    assert cad_hb["cache_ttl_seconds"] == TTL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS
    assert cad_hb["recommended_poll_seconds"] == POLL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS

    # E. BETWEEN_MATCHES (no active or provisional fixtures; next KO in 20 min -> sleeps until KO - 2 min)
    fx_between = [
        normalize_upstream_fixture({"id": 6, "event": 18, "team_h": 1, "team_a": 2, "started": True, "finished": True, "finished_provisional": True, "minutes": 90, "kickoff_time": (base - timedelta(hours=18)).isoformat() + "Z"}, 18),
        normalize_upstream_fixture({"id": 7, "event": 18, "team_h": 3, "team_a": 4, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": (base + timedelta(minutes=20)).isoformat() + "Z"}, 18),
    ]
    cad_between = compute_adaptive_cadence(fx_between, now_utc=base)
    assert cad_between["refresh_window"] == "BETWEEN_MATCHES"
    assert cad_between["recommended_poll_seconds"] == 18 * 60  # wakes right at T-2m!

    # F. ALL_FINISHED (every non-postponed fixture officially finished=True -> stop live polling!)
    fx_all_done = [
        normalize_upstream_fixture({"id": 8, "event": 18, "team_h": 1, "team_a": 2, "started": True, "finished": True, "finished_provisional": True, "minutes": 90, "kickoff_time": (base - timedelta(hours=5)).isoformat() + "Z"}, 18),
        normalize_upstream_fixture({"id": 9, "event": 18, "team_h": 3, "team_a": 4, "started": False, "finished": False, "finished_provisional": False, "minutes": 0, "kickoff_time": None}, 18),
    ]
    cad_done = compute_adaptive_cadence(fx_all_done, now_utc=base)
    assert cad_done["refresh_window"] == "ALL_FINISHED"
    assert cad_done["recommended_poll_seconds"] is None


# ---------------------------------------------------------------------------
# 5. Stale-Cache Fallback on Upstream Failure (Never Overwrites Good Cache)
# ---------------------------------------------------------------------------


def test_stale_cache_fallback_preserves_last_known_snapshot_on_upstream_failure():
    now_mono = [1000.0]
    now_utc = [datetime(2026, 12, 30, 20, 0, 0)]
    live_payload, fixtures_payload = _mock_upstream_payloads(now_utc[0])

    refresher = LiveMatchdayRefresher(
        clock_mono=lambda: now_mono[0],
        clock_utc=lambda: now_utc[0],
    )

    fail_mode = [False]

    def _mock_get(url: str, timeout: float = 10.0):
        if fail_mode[0]:
            return _fake_http_response({}, status_code=503)
        if "/event/18/live/" in url:
            return _fake_http_response(live_payload)
        return _fake_http_response(fixtures_payload)

    refresher._session.get = _mock_get  # type: ignore[method-assign]

    # Step 1: Seed valid live snapshot
    snap_ok = refresher.get_live_snapshot(18)
    assert snap_ok.has_upstream_data is True
    assert snap_ok.is_stale is False
    assert snap_ok.live_elements[7]["total_points"] == 7
    good_ts = snap_ok.fetched_at_utc

    # Step 2: Advance past TTL (60s) and inject HTTP 503 upstream failure
    now_mono[0] += 65.0
    now_utc[0] += timedelta(seconds=65)
    fail_mode[0] = True

    snap_stale = refresher.get_live_snapshot(18)
    assert snap_stale.is_stale is True
    assert snap_stale.has_upstream_data is True
    assert snap_stale.fetched_at_utc == good_ts  # Preserved original timestamp!
    assert snap_stale.live_elements[7]["total_points"] == 7  # Good data NOT overwritten!
    assert len(snap_stale.fixtures) == 5
    assert "503" in (snap_stale.upstream_error or "")


# ---------------------------------------------------------------------------
# 6. Rate Limiting (HTTP 429 + Retry-After) and Exponential Backoff
# ---------------------------------------------------------------------------


def test_rate_limit_retry_after_and_exponential_backoff():
    now_mono = [2000.0]
    now_utc = [datetime(2026, 12, 30, 20, 0, 0)]
    live_payload, fixtures_payload = _mock_upstream_payloads(now_utc[0])

    refresher = LiveMatchdayRefresher(
        clock_mono=lambda: now_mono[0],
        clock_utc=lambda: now_utc[0],
    )

    upstream_attempts = [0]
    mode = ["ok"]

    def _mock_get(url: str, timeout: float = 10.0):
        upstream_attempts[0] += 1
        if mode[0] == "429_retry_after":
            return _fake_http_response({}, status_code=429, headers={"Retry-After": "90"})
        if mode[0] == "500":
            return _fake_http_response({}, status_code=500)
        if "/event/18/live/" in url:
            return _fake_http_response(live_payload)
        return _fake_http_response(fixtures_payload)

    refresher._session.get = _mock_get  # type: ignore[method-assign]

    # Initial healthy pull (2 HTTP calls)
    refresher.get_live_snapshot(18)
    assert upstream_attempts[0] == 2

    # Advance past TTL -> trigger HTTP 429 with Retry-After: 90
    now_mono[0] += 60.0
    now_utc[0] += timedelta(seconds=60)
    mode[0] = "429_retry_after"
    s1 = refresher.get_live_snapshot(18)
    assert s1.is_stale is True
    assert upstream_attempts[0] == 3  # Failed on first of the pair

    # 45s later (still inside Retry-After 90s window) -> MUST NOT hit upstream!
    now_mono[0] += 45.0
    now_utc[0] += timedelta(seconds=45)
    s2 = refresher.get_live_snapshot(18)
    assert s2.is_stale is True
    assert upstream_attempts[0] == 3

    # 50s later (95s > 90s Retry-After) -> allowed to retry; inject 500 -> exponential backoff 60s (2nd failure)
    now_mono[0] += 50.0
    now_utc[0] += timedelta(seconds=50)
    mode[0] = "500"
    s3 = refresher.get_live_snapshot(18)
    assert s3.is_stale is True
    assert s3.consecutive_failures == 2
    assert upstream_attempts[0] == 4

    # 30s later (inside 60s exponential backoff) -> suppressed
    now_mono[0] += 30.0
    now_utc[0] += timedelta(seconds=30)
    refresher.get_live_snapshot(18)
    assert upstream_attempts[0] == 4

    # 35s later (65s > 60s backoff) -> upstream recovers -> resets stale & failures!
    now_mono[0] += 35.0
    now_utc[0] += timedelta(seconds=35)
    mode[0] = "ok"
    s_rec = refresher.get_live_snapshot(18)
    assert s_rec.is_stale is False
    assert s_rec.consecutive_failures == 0
    assert s_rec.upstream_error is None
    assert upstream_attempts[0] == 6  # +2 calls (live + fixtures)


# ---------------------------------------------------------------------------
# 7. POST /api/v1/fpl/live/{gw}/refresh Shares Refresher & Updates Fixtures
# ---------------------------------------------------------------------------


def test_post_live_refresh_updates_shared_cache_and_completed_gw_get_makes_zero_http():
    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    seed = _seed_live_gw18_world(db)
    now = seed["now"]
    db.close()

    live_payload, fixtures_payload = _mock_upstream_payloads(now)
    refresher = LiveMatchdayRefresher(clock_utc=lambda: now)
    calls: List[str] = []

    def _mock_get(url: str, timeout: float = 10.0):
        calls.append(url)
        if "/event/18/live/" in url:
            return _fake_http_response(live_payload)
        return _fake_http_response(fixtures_payload)

    refresher._session.get = _mock_get  # type: ignore[method-assign]

    def _override_db():
        s = SessionFactory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with patch("backend.services.live_matchday_refresher.get_live_matchday_refresher", return_value=refresher):
            client = TestClient(app)
            # Completed GW17 GET must make ZERO external HTTP calls
            r17 = client.get("/api/v1/fpl/live/17")
            assert r17.status_code == 200
            assert calls == []
            assert r17.json()["recommended_poll_seconds"] is None

            # POST /api/v1/fpl/live/18/refresh fetches BOTH live elements & fixtures into shared cache
            rp = client.post("/api/v1/fpl/live/18/refresh")
            assert rp.status_code == 200
            body = rp.json()
            assert len(calls) == 2
            assert len(body["fixtures"]) == 5
            assert body["live_data_stale"] is False
            assert body["fetched_at_utc"] is not None

            # Subsequent GET /api/v1/user-squad/gameweek/18 reuses that exact shared cache (0 new calls!)
            rg = client.get("/api/v1/user-squad/gameweek/18")
            assert rg.status_code == 200
            assert len(calls) == 2
            assert rg.json()["net_gw_score"] == 35
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
