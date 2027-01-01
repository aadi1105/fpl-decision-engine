"""
Focused isolated backend tests for P3 Provisional Bonus & BPS Presentation:
  1. Official live bonus already included in total_points without double-counting.
  2. BPS-based provisional bonus estimate when official bonus is unavailable (non-additive).
  3. Official FPL BPS tie-breaking rules (1st, 2nd, 3rd ties) and missing/incomplete BPS safety.
  4. LIVE vs FINISHED_PROVISIONAL vs FINISHED semantics & finalized bonus immutability.
  5. Genuine zero-point appearance vs unused substitute (PENDING_SUB) vs DNP vs unplayed pending.
  6. End-to-end P2 polling transition from FINISHED_PROVISIONAL -> FINISHED with zero DB writes.

All tests run on strictly isolated in-memory SQLite databases and mocked upstream HTTP.
Never touches live fpl_engine.db or external network.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base, get_db
from backend.main import app
from backend.models import Fixture, Gameweek, GameweekTeamSnapshot, Player, Team, UserPick, UserSquad
from backend.services.live_matchday_refresher import (
    LiveMatchdayRefresher,
    enrich_live_elements_with_provisional_bonus,
    estimate_bps_provisional_bonus,
    normalize_upstream_fixture,
    parse_live_elements_payload,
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


def _fake_http_response(payload: Any, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = {}
    resp.json.return_value = payload
    return resp


def _seed_p3_gw18_world(db: Session) -> datetime:
    """
    Seed an isolated GW18 world with 6 clubs/fixtures covering all P3 scenarios:
      - fx 3001 (T1 vs T2): FINISHED_PROVISIONAL with official live bonus ALREADY posted (Rogers=17 incl +3B)
      - fx 3002 (T3 vs T4): FINISHED_PROVISIONAL with official bonus=0, complete BPS leaderboard -> BPS estimate
      - fx 3003 (T5 vs T6): LIVE (min 65) with official bonus=0, complete BPS -> live BPS estimate + zero-pt player + unused sub
      - fx 3004 (T7 vs T8): FINISHED (official finished=True) -> confirmed bonus, NEVER recalculated from BPS
      - fx 3005 (T9 vs T10): NOT_STARTED (future kickoff) -> pending
      - fx 3006 (T11 vs T12): FINISHED_PROVISIONAL with MISSING BPS data -> no invented estimate
      - T13: BLANK (no fixture in GW18) -> pending
    """
    now = datetime(2026, 12, 30, 21, 30, 0)
    for tid in range(1, 14):
        db.add(Team(id=tid, name=f"Club{tid}", short_name=f"C{tid:02d}", strength=3))

    db.add_all([
        Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_previous=True),
        Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(hours=27), finished=False, data_checked=False, is_current=True),
        Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
    ])

    db.add_all([
        Fixture(id=3001, event_id=18, team_h_id=1, team_a_id=2, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=2), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=3002, event_id=18, team_h_id=3, team_a_id=4, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=2), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=3003, event_id=18, team_h_id=5, team_a_id=6, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(minutes=70), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=3004, event_id=18, team_h_id=7, team_a_id=8, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=24), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=3005, event_id=18, team_h_id=9, team_a_id=10, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now + timedelta(hours=3), team_h_difficulty=3, team_a_difficulty=3),
        Fixture(id=3006, event_id=18, team_h_id=11, team_a_id=12, started=False, finished=False, finished_provisional=False, minutes=0, kickoff_time=now - timedelta(hours=2), team_h_difficulty=3, team_a_difficulty=3),
    ])

    squad_defs = [
        (1, "ProvOffCap", "MID", 1),      # fx 3001: FINISHED_PROVISIONAL, official bonus=3 ALREADY in total_points=17 (Captain -> 34)
        (2, "ProvOffDnp", "DEF", 2),      # fx 3001: FINISHED_PROVISIONAL, 0 mins DNP
        (3, "ProvBps1st", "FWD", 3),      # fx 3002: FINISHED_PROVISIONAL, bonus=0, BPS=44 (1st -> est +3B, NOT added to total_points=9)
        (4, "ProvBpsTie2", "DEF", 4),     # fx 3002: FINISHED_PROVISIONAL, bonus=0, BPS=38 (tied 2nd -> est +2B)
        (5, "LiveBpsTop", "MID", 5),      # fx 3003: LIVE (65'), bonus=0, BPS=36 (1st -> est +3B)
        (6, "LiveZeroApp", "DEF", 5),     # fx 3003: LIVE (65'), played 65', genuine 0 pts (yellow + goals conceded)
        (7, "LiveUnusedSub", "MID", 6),   # fx 3003: LIVE (65'), 0 mins unused sub -> PENDING_SUB (actual_pts=None)
        (8, "FinalConfirmed", "DEF", 7),  # fx 3004: FINISHED, official bonus=2, total_points=8 (confirmed, never recalculated from BPS)
        (9, "FinalDnp", "MID", 8),        # fx 3004: FINISHED, 0 mins -> FINAL_DNP
        (10, "UnstartedGK", "GKP", 9),    # fx 3005: NOT_STARTED -> PENDING (actual_pts=None)
        (11, "MissingBpsProv", "FWD", 11),# fx 3006: FINISHED_PROVISIONAL with missing BPS -> est=None
        (12, "BenchGK", "GKP", 10),       # fx 3005: NOT_STARTED -> PENDING
        (13, "BenchBlank", "DEF", 13),    # T13: BLANK -> PENDING
        (14, "BenchProvLowBps", "MID", 3),# fx 3002: FINISHED_PROVISIONAL, BPS=14 (outside top 3 -> est=0)
        (15, "BenchFinal", "FWD", 7),     # fx 3004: FINISHED, 2 pts
    ]
    for pid, name, pos, tid in squad_defs:
        db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=60, status="a", chance_of_playing_next_round=100, minutes=900))

    sq = UserSquad(fpl_entry_id=900001, name="P3 Test Squad", bank=3, free_transfers=1)
    db.add(sq)
    db.flush()
    picks_json = []
    for idx, (pid, name, pos, tid) in enumerate(squad_defs, start=1):
        is_c = pid == 1
        is_vc = pid == 3
        mult = 2 if is_c else (1 if idx <= 11 else 0)
        db.add(UserPick(squad_id=sq.id, player_id=pid, position=idx, is_captain=is_c, is_vice_captain=is_vc, multiplier=mult))
        picks_json.append({
            "id": pid, "web_name": name, "position": pos, "team_id": tid, "team_name": f"C{tid:02d}",
            "now_cost": 60, "now_cost_str": "£6.0m", "position_order": idx, "is_starter": idx <= 11,
            "is_captain": is_c, "is_vice_captain": is_vc, "multiplier": mult, "effective_multiplier": mult,
            "actual_pts": None, "projected_xp": 4.5, "live_minutes": 0, "played": False,
        })

    db.add(GameweekTeamSnapshot(
        fpl_entry_id=900001, gameweek_id=18,
        picks_json=json.dumps(picks_json),
        starting_xi_ids=json.dumps(list(range(1, 12))),
        bench_ids=json.dumps(list(range(12, 16))),
        captain_id=1, vice_captain_id=3, active_chip="none",
        starting_xi_points=0, captain_bonus=0, bench_points=0,
        transfers_count=0, points_cost=0, net_gw_score=0, overall_points=1108,
        bank=3, team_value=1030, is_final=False,
    ))
    db.commit()
    return now


def _build_p3_mock_payloads(now: datetime, *, finalize_all: bool = False):
    live_payload = {
        "elements": [
            # fx 3001: official bonus=3 ALREADY included in total_points=17 (2+10+2+3=17)
            {"id": 1, "stats": {"total_points": 17, "minutes": 90, "bonus": 3, "bps": 58}, "explain": [{"fixture": 3001, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "goals_scored", "points": 10, "value": 2}, {"identifier": "defensive_contribution", "points": 2, "value": 10}, {"identifier": "bonus", "points": 3, "value": 3}]}]},
            {"id": 2, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 3001, "stats": []}]},
            # fx 3002: official bonus=0 so far (or +3 when finalized), complete BPS leaderboard
            {"id": 3, "stats": {"total_points": 12 if finalize_all else 9, "minutes": 90, "bonus": 3 if finalize_all else 0, "bps": 44}, "explain": [{"fixture": 3002, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "goals_scored", "points": 7, "value": 1}] + ([{"identifier": "bonus", "points": 3, "value": 3}] if finalize_all else [])}]},
            {"id": 4, "stats": {"total_points": 8 if finalize_all else 6, "minutes": 90, "bonus": 2 if finalize_all else 0, "bps": 38}, "explain": [{"fixture": 3002, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}] + ([{"identifier": "bonus", "points": 2, "value": 2}] if finalize_all else [])}]},
            # fx 3003: LIVE match (or finalized)
            {"id": 5, "stats": {"total_points": 10 if finalize_all else 7, "minutes": 90 if finalize_all else 65, "bonus": 3 if finalize_all else 0, "bps": 36}, "explain": [{"fixture": 3003, "stats": [{"identifier": "minutes", "points": 2, "value": 90 if finalize_all else 65}, {"identifier": "goals_scored", "points": 5, "value": 1}] + ([{"identifier": "bonus", "points": 3, "value": 3}] if finalize_all else [])}]},
            {"id": 6, "stats": {"total_points": 0, "minutes": 65, "bonus": 0, "bps": 5}, "explain": [{"fixture": 3003, "stats": [{"identifier": "minutes", "points": 2, "value": 65}, {"identifier": "yellow_cards", "points": -1, "value": 1}, {"identifier": "goals_conceded", "points": -1, "value": 2}]}]},
            {"id": 7, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 3003, "stats": []}]},
            # fx 3004: FINISHED — note BPS=50 would be #1 if recalculated, but official confirmed bonus=2 MUST stay 2!
            {"id": 8, "stats": {"total_points": 8, "minutes": 90, "bonus": 2, "bps": 50}, "explain": [{"fixture": 3004, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}, {"identifier": "bonus", "points": 2, "value": 2}]}]},
            {"id": 9, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": [{"fixture": 3004, "stats": []}]},
            # fx 3005: NOT_STARTED (or finalized)
            {"id": 10, "stats": {"total_points": 6 if finalize_all else 0, "minutes": 90 if finalize_all else 0, "bonus": 0, "bps": 24 if finalize_all else 0}, "explain": [{"fixture": 3005, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}]}] if finalize_all else []},
            # fx 3006: FINISHED_PROVISIONAL with missing BPS data
            {"id": 11, "stats": {"total_points": 5, "minutes": 90, "bonus": 0, "bps": None}, "explain": [{"fixture": 3006, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "assists", "points": 3, "value": 1}]}]},
            {"id": 12, "stats": {"total_points": 2 if finalize_all else 0, "minutes": 90 if finalize_all else 0, "bonus": 0, "bps": 12 if finalize_all else 0}, "explain": [{"fixture": 3005, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}] if finalize_all else []},
            {"id": 13, "stats": {"total_points": 0, "minutes": 0, "bonus": 0, "bps": 0}, "explain": []},
            {"id": 14, "stats": {"total_points": 2, "minutes": 90, "bonus": 0, "bps": 14}, "explain": [{"fixture": 3002, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}]},
            {"id": 15, "stats": {"total_points": 2, "minutes": 90, "bonus": 0, "bps": 10}, "explain": [{"fixture": 3004, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}]},
            # Non-squad opponent tying player 4 for 2nd in fx 3002 (BPS=38)
            {"id": 999, "stats": {"total_points": 6, "minutes": 90, "bonus": 0, "bps": 38}, "explain": [{"fixture": 3002, "stats": [{"identifier": "minutes", "points": 2, "value": 90}]}]},
        ]
    }

    fixtures_payload = [
        {
            "id": 3001, "event": 18, "team_h": 1, "team_a": 2, "team_h_score": 2, "team_a_score": 0,
            "started": True, "finished": finalize_all, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=2)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 1, "value": 58}, {"element": 901, "value": 34}], "a": [{"element": 902, "value": 25}]},
                {"identifier": "bonus", "h": [{"element": 1, "value": 3}, {"element": 901, "value": 2}], "a": [{"element": 902, "value": 1}]},
            ],
        },
        {
            "id": 3002, "event": 18, "team_h": 3, "team_a": 4, "team_h_score": 1, "team_a_score": 0,
            "started": True, "finished": finalize_all, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=2)).isoformat() + "Z",
            "stats": [
                {
                    "identifier": "bps",
                    "h": [{"element": 3, "value": 44}, {"element": 14, "value": 14}],
                    "a": [{"element": 4, "value": 38}, {"element": 999, "value": 38}, {"element": 998, "value": 31}],
                },
                {"identifier": "bonus", "h": [{"element": 3, "value": 3}] if finalize_all else [], "a": [{"element": 4, "value": 2}, {"element": 999, "value": 2}] if finalize_all else []},
            ],
        },
        {
            "id": 3003, "event": 18, "team_h": 5, "team_a": 6, "team_h_score": 1, "team_a_score": 2,
            "started": True, "finished": finalize_all, "finished_provisional": finalize_all, "minutes": 90 if finalize_all else 65,
            "kickoff_time": (now - timedelta(minutes=70)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 5, "value": 36}, {"element": 6, "value": 5}], "a": [{"element": 950, "value": 30}, {"element": 951, "value": 24}]},
                {"identifier": "bonus", "h": [{"element": 5, "value": 3}] if finalize_all else [], "a": [{"element": 950, "value": 2}, {"element": 951, "value": 1}] if finalize_all else []},
            ],
        },
        {
            "id": 3004, "event": 18, "team_h": 7, "team_a": 8, "team_h_score": 2, "team_a_score": 0,
            "started": True, "finished": True, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=24)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 8, "value": 50}, {"element": 15, "value": 10}], "a": [{"element": 960, "value": 20}]},
                {"identifier": "bonus", "h": [{"element": 8, "value": 2}], "a": []},
            ],
        },
        {
            "id": 3005, "event": 18, "team_h": 9, "team_a": 10, "team_h_score": 1 if finalize_all else None, "team_a_score": 0 if finalize_all else None,
            "started": finalize_all, "finished": finalize_all, "finished_provisional": finalize_all, "minutes": 90 if finalize_all else 0,
            "kickoff_time": (now + timedelta(hours=3)).isoformat() + "Z",
            "stats": [],
        },
        {
            "id": 3006, "event": 18, "team_h": 11, "team_a": 12, "team_h_score": 1, "team_a_score": 1,
            "started": True, "finished": finalize_all, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=2)).isoformat() + "Z",
            "stats": [],  # Missing BPS data intentionally
        },
    ]
    return live_payload, fixtures_payload


# ---------------------------------------------------------------------------
# 1. BPS Tie-Breaking Rules & Missing/Incomplete BPS Safety
# ---------------------------------------------------------------------------


def test_bps_provisional_bonus_official_tie_rules_and_missing_bps_safety():
    # Standard top 3 -> 3, 2, 1, 0
    assert estimate_bps_provisional_bonus({10: 45, 11: 38, 12: 31, 13: 20}) == {10: 3, 11: 2, 12: 1, 13: 0}

    # 2-way tie for 1st -> both get 3, next gets 1 (no 2 awarded)
    assert estimate_bps_provisional_bonus({1: 42, 2: 42, 3: 35, 4: 28}) == {1: 3, 2: 3, 3: 1, 4: 0}

    # 3-way tie for 1st -> all 3 get 3 (no 2 or 1 awarded)
    assert estimate_bps_provisional_bonus({1: 40, 2: 40, 3: 40, 4: 39}) == {1: 3, 2: 3, 3: 3, 4: 0}

    # Single 1st, 2-way tie for 2nd -> 3, 2, 2, 0 (no 1 awarded — matches live GW18 fixture 176!)
    assert estimate_bps_provisional_bonus({335: 45, 339: 41, 598: 41, 332: 37}) == {335: 3, 339: 2, 598: 2, 332: 0}

    # Single 1st, single 2nd, 2-way tie for 3rd -> 3, 2, 1, 1, 0
    assert estimate_bps_provisional_bonus({1: 50, 2: 40, 3: 33, 4: 33, 5: 29}) == {1: 3, 2: 2, 3: 1, 4: 1, 5: 0}

    # Missing, empty, all-zero, or single-player incomplete BPS -> None (NEVER invent bonus!)
    assert estimate_bps_provisional_bonus(None) is None
    assert estimate_bps_provisional_bonus({}) is None
    assert estimate_bps_provisional_bonus({1: 0, 2: 0, 3: -4}) is None
    assert estimate_bps_provisional_bonus({1: 35}) is None


# ---------------------------------------------------------------------------
# 2. Official Live Bonus Included Without Double-Counting vs BPS Estimate
# ---------------------------------------------------------------------------


def test_official_live_bonus_never_double_counted_and_bps_estimate_non_additive():
    now = datetime(2026, 12, 30, 21, 30, 0)
    live_payload, fixtures_payload = _build_p3_mock_payloads(now, finalize_all=False)

    parsed = parse_live_elements_payload(live_payload)
    norm_fxs = [normalize_upstream_fixture(f, fallback_gw=18) for f in fixtures_payload]
    enriched = enrich_live_elements_with_provisional_bonus(parsed, norm_fxs)

    # Player 1 (fx 3001): official bonus=3 ALREADY included in total_points=17 -> MUST remain 17, NOT 20!
    assert enriched[1]["total_points"] == 17
    assert enriched[1]["official_live_bonus"] == 3
    assert enriched[1]["bonus_included_in_total"] is True
    assert enriched[1]["estimated_provisional_bonus"] is None
    assert enriched[1]["bonus_source"] == "OFFICIAL_LIVE"
    assert enriched[1]["live_bps"] == 58

    # Player 3 & 4 (fx 3002): official bonus=0, complete BPS -> estimate 3 & 2 (tie for 2nd!), total_points UNCHANGED!
    assert enriched[3]["total_points"] == 9
    assert enriched[3]["official_live_bonus"] == 0
    assert enriched[3]["estimated_provisional_bonus"] == 3
    assert enriched[3]["bonus_included_in_total"] is False
    assert enriched[3]["bonus_source"] == "BPS_ESTIMATE"

    assert enriched[4]["total_points"] == 6
    assert enriched[4]["estimated_provisional_bonus"] == 2  # 2-way tie for 2nd with 999
    assert enriched[999]["estimated_provisional_bonus"] == 2
    assert enriched[14]["estimated_provisional_bonus"] == 0  # Evaluated outside top 3

    # Player 8 (fx 3004 FINISHED): official bonus=2 confirmed, NEVER recalculated to 3 from BPS=50!
    assert enriched[8]["total_points"] == 8
    assert enriched[8]["official_live_bonus"] == 2
    assert enriched[8]["estimated_provisional_bonus"] is None
    assert enriched[8]["bonus_source"] == "CONFIRMED"

    # Player 11 (fx 3006 missing BPS): MUST NOT invent estimate
    assert enriched[11]["total_points"] == 5
    assert enriched[11]["official_live_bonus"] == 0
    assert enriched[11]["estimated_provisional_bonus"] is None
    assert enriched[11]["live_bps"] is None
    assert enriched[11]["bonus_source"] == "PENDING"


# ---------------------------------------------------------------------------
# 3, 4, 5. Full Endpoint Contract: LIVE vs FINISHED_PROVISIONAL vs FINISHED,
#          Zero-Pt Appearance vs Unused Sub vs DNP vs Pending, & Zero DB Writes
# ---------------------------------------------------------------------------


def test_p3_endpoint_contract_live_provisional_finished_zero_pt_sub_and_zero_db_writes():
    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    now = _seed_p3_gw18_world(db)
    db.close()

    live_payload, fixtures_payload = _build_p3_mock_payloads(now, finalize_all=False)
    write_sql: List[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _track_writes(_conn, _cursor, statement, *_args):
        norm = " ".join(statement.strip().upper().split())
        if norm.startswith(("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER")):
            write_sql.append(norm)

    refresher = LiveMatchdayRefresher(clock_utc=lambda: now)

    def _mock_get(url: str, timeout: float = 10.0):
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
            resp = client.get("/api/v1/user-squad/gameweek/18")
            assert resp.status_code == 200
            snap = resp.json()
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()

    assert write_sql == []  # Strictly zero DB writes / zero player_fixture_actuals writes!

    by_id = {p["id"]: p for p in snap["picks"]}

    # 1. Official live bonus already in total_points (Captain: 17 * 2 = 34; bonus NOT double-counted!)
    assert by_id[1]["fixture_status"] == "FINISHED_PROVISIONAL"
    assert by_id[1]["actual_pts"] == 17
    assert by_id[1]["official_live_bonus"] == 3
    assert by_id[1]["estimated_provisional_bonus"] is None
    assert by_id[1]["bonus_included_in_total"] is True
    assert by_id[1]["is_provisional"] is True
    assert by_id[1]["bonus_confirmed"] is False
    assert by_id[1]["live_bps"] == 58
    assert by_id[1]["points_status"] == "PROVISIONAL"

    # 2. FINISHED_PROVISIONAL DNP vs genuine 0-pt appearance
    assert by_id[2]["fixture_status"] == "FINISHED_PROVISIONAL"
    assert by_id[2]["actual_pts"] == 0
    assert by_id[2]["played"] is False
    assert by_id[2]["points_status"] == "PROVISIONAL_DNP"

    # 3. FINISHED_PROVISIONAL with BPS estimate (non-additive)
    assert by_id[3]["actual_pts"] == 9
    assert by_id[3]["official_live_bonus"] == 0
    assert by_id[3]["estimated_provisional_bonus"] == 3
    assert by_id[3]["bonus_source"] == "BPS_ESTIMATE"
    assert by_id[3]["is_provisional"] is True
    assert by_id[3]["bonus_confirmed"] is False

    # 4. LIVE fixture: provisional bonus + live BPS estimate + genuine 0-pt appearance + unused sub PENDING_SUB
    assert by_id[5]["fixture_status"] == "LIVE"
    assert by_id[5]["actual_pts"] == 7
    assert by_id[5]["is_provisional"] is True
    assert by_id[5]["bonus_confirmed"] is False
    assert by_id[5]["estimated_provisional_bonus"] == 3
    assert by_id[5]["live_bps"] == 36
    assert by_id[5]["points_status"] == "LIVE"

    assert by_id[6]["fixture_status"] == "LIVE"
    assert by_id[6]["actual_pts"] == 0
    assert by_id[6]["played"] is True
    assert by_id[6]["live_minutes"] == 65
    assert by_id[6]["points_status"] == "LIVE"

    assert by_id[7]["fixture_status"] == "LIVE"
    assert by_id[7]["actual_pts"] is None
    assert by_id[7]["played"] is False
    assert by_id[7]["points_status"] == "PENDING_SUB"
    assert by_id[7]["estimated_provisional_bonus"] is None

    # 5. FINISHED fixture: confirmed bonus, NO provisional flags, NO BPS recalculation
    assert by_id[8]["fixture_status"] == "FINISHED"
    assert by_id[8]["actual_pts"] == 8
    assert by_id[8]["official_live_bonus"] == 2
    assert by_id[8]["estimated_provisional_bonus"] is None
    assert by_id[8]["is_provisional"] is False
    assert by_id[8]["bonus_confirmed"] is True
    assert by_id[8]["points_status"] == "FINAL"

    assert by_id[9]["fixture_status"] == "FINISHED"
    assert by_id[9]["actual_pts"] == 0
    assert by_id[9]["played"] is False
    assert by_id[9]["points_status"] == "FINAL_DNP"

    # 6. Unstarted & Blank remain PENDING with actual_pts=None and live_bps=None
    assert by_id[10]["fixture_status"] == "NOT_STARTED"
    assert by_id[10]["actual_pts"] is None
    assert by_id[10]["points_status"] == "PENDING"
    assert by_id[10]["live_bps"] is None
    assert by_id[10]["is_provisional"] is False

    assert by_id[13]["fixture_status"] == "BLANK"
    assert by_id[13]["actual_pts"] is None
    assert by_id[13]["points_status"] == "PENDING"

    # 7. Missing BPS fixture does not invent estimate
    assert by_id[11]["fixture_status"] == "FINISHED_PROVISIONAL"
    assert by_id[11]["actual_pts"] == 5
    assert by_id[11]["estimated_provisional_bonus"] is None
    assert by_id[11]["live_bps"] is None

    # 8. GW totals use authoritative actual_pts ONLY (17*2 + 0 + 9 + 6 + 7 + 0 + 0 + 8 + 0 + 0 + 5 = 69)
    #    official_live_bonus_total = 3*2 + 2 = 8 (informational; already in 69)
    #    estimated_provisional_bonus_total = 3 + 2 + 3 = 8 (informational; NOT added to 69!)
    assert snap["starting_xi_points"] == 69
    assert snap["net_gw_score"] == 69
    assert snap["captain_bonus"] == 17
    assert snap["official_live_bonus_total"] == 8
    assert snap["estimated_provisional_bonus_total"] == 8
    assert snap["gw_points_provisional"] is True
    assert snap["has_live_fixtures"] is True
    assert snap["has_provisional_fixtures"] is True


# ---------------------------------------------------------------------------
# 6. P2 Polling Transition: FINISHED_PROVISIONAL -> FINISHED Clears Provisional Flags
# ---------------------------------------------------------------------------


def test_p2_polling_transition_from_provisional_to_finished_clears_provisional_indicators():
    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    now = _seed_p3_gw18_world(db)
    db.close()

    mono = [5000.0]
    utc = [now]
    phase = ["provisional"]

    refresher = LiveMatchdayRefresher(
        clock_mono=lambda: mono[0],
        clock_utc=lambda: utc[0],
    )

    def _mock_get(url: str, timeout: float = 10.0):
        live_p, fx_p = _build_p3_mock_payloads(utc[0], finalize_all=(phase[0] == "finished"))
        if "/event/18/live/" in url:
            return _fake_http_response(live_p)
        return _fake_http_response(fx_p)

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

            # Poll 1: Provisional + Live
            r1 = client.get("/api/v1/user-squad/gameweek/18").json()
            p3_before = {p["id"]: p for p in r1["picks"]}[3]
            assert r1["gw_points_provisional"] is True
            assert p3_before["is_provisional"] is True
            assert p3_before["bonus_confirmed"] is False
            assert p3_before["estimated_provisional_bonus"] == 3
            assert p3_before["actual_pts"] == 9

            # Advance clock past TTL and flip all fixtures to official finished=True
            mono[0] += 200.0
            utc[0] += timedelta(seconds=200)
            phase[0] = "finished"

            # Poll 2: Automatic P2 refresh transitions cleanly to FINISHED
            r2 = client.get("/api/v1/user-squad/gameweek/18").json()
            p3_after = {p["id"]: p for p in r2["picks"]}[3]
            assert r2["live_refresh_window"] == "ALL_FINISHED"
            assert r2["live_next_poll_seconds"] is None
            assert r2["gw_points_provisional"] is False
            assert r2["has_provisional_fixtures"] is False
            assert r2["has_live_fixtures"] is False
            assert r2["estimated_provisional_bonus_total"] == 0

            assert p3_after["fixture_status"] == "FINISHED"
            assert p3_after["actual_pts"] == 12
            assert p3_after["official_live_bonus"] == 3
            assert p3_after["estimated_provisional_bonus"] is None
            assert p3_after["is_provisional"] is False
            assert p3_after["bonus_confirmed"] is True
            assert p3_after["points_status"] == "FINAL"
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


# ---------------------------------------------------------------------------
# 5. Completed/Finalized Historical Actuals Stay Confirmed & Never Recalculated
# ---------------------------------------------------------------------------


def test_completed_gw_finalized_actuals_preserve_bonus_and_never_mark_provisional():
    from backend.models import PlayerFixtureActual
    from backend.services.fpl_history_service import FPLHistoryService

    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    now = _seed_p3_gw18_world(db)

    # Seed a completed GW17 fixture & finalized actual row where bonus=2 despite high BPS=55
    db.add(
        Fixture(
            id=2901,
            event_id=17,
            team_h_id=1,
            team_a_id=2,
            team_h_score=2,
            team_a_score=0,
            started=True,
            finished=True,
            finished_provisional=True,
            minutes=90,
            kickoff_time=now - timedelta(days=5),
            team_h_difficulty=3,
            team_a_difficulty=3,
        )
    )
    db.add(
        PlayerFixtureActual(
            season="2026-27",
            player_id=1,
            fixture_id=2901,
            gameweek_id=17,
            team_id=1,
            opponent_team_id=2,
            is_home=True,
            minutes=90,
            total_points=10,
            goals_scored=1,
            assists=0,
            clean_sheets=1,
            bonus=2,
            bps=55,
        )
    )
    db.commit()

    svc = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
    live_from_actuals = svc.fetch_fpl_live_elements(17)
    assert live_from_actuals[1]["total_points"] == 10
    assert live_from_actuals[1]["official_live_bonus"] == 2
    assert live_from_actuals[1]["estimated_provisional_bonus"] is None
    assert live_from_actuals[1]["bonus_source"] == "CONFIRMED"
    assert live_from_actuals[1]["live_bps"] == 55

    db.close()
    engine.dispose()


# ---------------------------------------------------------------------------
# 6. LIVE vs FINISHED_PROVISIONAL Distinction Preserved Separately
# ---------------------------------------------------------------------------


def test_live_vs_finished_provisional_distinction_and_non_confirmed_bonus():
    now = datetime(2026, 12, 30, 21, 30, 0)
    live_payload, fixtures_payload = _build_p3_mock_payloads(now, finalize_all=False)

    engine, SessionFactory = _make_isolated_db()
    db = SessionFactory()
    _seed_p3_gw18_world(db)

    parsed = parse_live_elements_payload(live_payload)
    norm_fxs = [normalize_upstream_fixture(f, fallback_gw=18) for f in fixtures_payload]
    enriched = enrich_live_elements_with_provisional_bonus(parsed, norm_fxs)

    from backend.services.fpl_history_service import FPLHistoryService

    svc = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
    players_map = {p.id: p for p in db.query(Player).all()}
    picks = [
        {"id": 5, "web_name": "LiveBpsTop", "team_id": 5, "is_starter": True, "position_order": 1, "multiplier": 1},
        {"id": 3, "web_name": "ProvBps1st", "team_id": 3, "is_starter": True, "position_order": 2, "multiplier": 1},
        {"id": 8, "web_name": "FinalConfirmed", "team_id": 7, "is_starter": True, "position_order": 3, "multiplier": 1},
    ]
    res = svc._evaluate_picks_and_scores(
        gw=18,
        picks_list=picks,
        live_stats_map=enriched,
        auto_subs=[],
        norm_chip="none",
        is_completed_gw=False,
        is_live_gw=True,
        players_map=players_map,
        projs_map={},
        live_fixtures_override=norm_fxs,
    )
    by_id = {p["id"]: p for p in res["starters"]}

    # LIVE vs FINISHED_PROVISIONAL vs FINISHED all remain cleanly distinguishable
    assert by_id[5]["fixture_status"] == "LIVE"
    assert by_id[5]["points_status"] == "LIVE"
    assert by_id[5]["is_provisional"] is True
    assert by_id[5]["bonus_confirmed"] is False

    assert by_id[3]["fixture_status"] == "FINISHED_PROVISIONAL"
    assert by_id[3]["points_status"] == "PROVISIONAL"
    assert by_id[3]["is_provisional"] is True
    assert by_id[3]["bonus_confirmed"] is False

    assert by_id[8]["fixture_status"] == "FINISHED"
    assert by_id[8]["points_status"] == "FINAL"
    assert by_id[8]["is_provisional"] is False
    assert by_id[8]["bonus_confirmed"] is True

    db.close()
    engine.dispose()


# ---------------------------------------------------------------------------
# 7. Double-Gameweek (DGW) Per-Fixture Independent BPS Estimation & Safety
# ---------------------------------------------------------------------------


def test_dgw_per_fixture_independent_bps_estimates_and_no_cross_fixture_suppression():
    """
    Verify all Double-Gameweek provisional bonus invariants:
      A. Player with 2 unfinalized fixtures (LIVE + FINISHED_PROVISIONAL) receives independent
         BPS estimates per fixture, summed cleanly without mutating total_points.
      B. Player whose Match 1 already posted official bonus (even when `explain` only lists Match 1)
         STILL receives a legitimate BPS estimate for unfinalized Match 2 (no cross-fixture suppression).
      C. FINISHED Match 1 is NEVER recalculated from BPS (even if player led Match 1 BPS), while
         unfinalized Match 2 still produces its independent estimate; once BOTH fixtures reach
         FINISHED, estimated_provisional_bonus becomes None and bonus_source becomes CONFIRMED.
    """
    now = datetime(2026, 12, 30, 21, 30, 0)

    # Scenario A & B:
    # - Player 100 (DGW): Match 1 (fx 4001 FINISHED_PROVISIONAL, official bonus=3 ALREADY posted in total_points=10)
    #                     Match 2 (fx 4002 LIVE, official bonus NOT posted yet, BPS=40 #1 in Match 2 -> est +3)
    #   Deliberately omit fx 4002 from Player 100's `explain` to prove cross-fixture fallback does NOT suppress fx 4002!
    # - Player 101 (DGW): Match 1 (fx 4003 FINISHED_PROVISIONAL, no official bonus, BPS=38 #2 -> est +2)
    #                     Match 2 (fx 4004 LIVE, no official bonus, BPS=45 #1 -> est +3) -> aggregated est = 5
    # - Player 102 (DGW): Match 1 (fx 4005 FINISHED, official bonus=1 despite highest BPS=50 -> NEVER recalculated!)
    #                     Match 2 (fx 4006 FINISHED_PROVISIONAL, no official bonus, BPS=32 #2 -> est +2 only from Match 2)
    live_payload = {
        "elements": [
            {
                "id": 100,
                "stats": {"total_points": 12, "minutes": 150, "bonus": 3, "bps": 82},
                "explain": [
                    {
                        "fixture": 4001,
                        "stats": [
                            {"identifier": "minutes", "points": 2, "value": 90},
                            {"identifier": "goals_scored", "points": 5, "value": 1},
                            {"identifier": "bonus", "points": 3, "value": 3},
                        ],
                    }
                ],
            },
            {
                "id": 101,
                "stats": {"total_points": 9, "minutes": 155, "bonus": 0, "bps": 83},
                "explain": [
                    {"fixture": 4003, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "assists", "points": 3, "value": 1}]},
                    {"fixture": 4004, "stats": [{"identifier": "minutes", "points": 2, "value": 65}, {"identifier": "clean_sheets", "points": 2, "value": 1}]},
                ],
            },
            {
                "id": 102,
                "stats": {"total_points": 11, "minutes": 180, "bonus": 1, "bps": 82},
                "explain": [
                    {"fixture": 4005, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "clean_sheets", "points": 4, "value": 1}, {"identifier": "bonus", "points": 1, "value": 1}]},
                    {"fixture": 4006, "stats": [{"identifier": "minutes", "points": 2, "value": 90}, {"identifier": "goals_scored", "points": 2, "value": 1}]},
                ],
            },
        ]
    }

    fixtures_payload = [
        # Player 100 Match 1: FINISHED_PROVISIONAL with official bonus posted
        {
            "id": 4001, "event": 18, "team_h": 1, "team_a": 2, "team_h_score": 1, "team_a_score": 0,
            "started": True, "finished": False, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=24)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 100, "value": 42}, {"element": 910, "value": 30}], "a": [{"element": 911, "value": 20}]},
                {"identifier": "bonus", "h": [{"element": 100, "value": 3}], "a": []},
            ],
        },
        # Player 100 Match 2: LIVE, official bonus NOT posted, Player 100 leads BPS -> must get +3 est!
        {
            "id": 4002, "event": 18, "team_h": 1, "team_a": 3, "team_h_score": 1, "team_a_score": 1,
            "started": True, "finished": False, "finished_provisional": False, "minutes": 60,
            "kickoff_time": (now - timedelta(minutes=65)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 100, "value": 40}, {"element": 912, "value": 28}], "a": [{"element": 913, "value": 25}]},
                {"identifier": "bonus", "h": [], "a": []},
            ],
        },
        # Player 101 Match 1: FINISHED_PROVISIONAL, no official bonus, Player 101 is 2nd in BPS -> +2 est
        {
            "id": 4003, "event": 18, "team_h": 4, "team_a": 5, "team_h_score": 2, "team_a_score": 1,
            "started": True, "finished": False, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=24)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 920, "value": 46}, {"element": 101, "value": 38}], "a": [{"element": 921, "value": 22}]},
                {"identifier": "bonus", "h": [], "a": []},
            ],
        },
        # Player 101 Match 2: LIVE, no official bonus, Player 101 is 1st in BPS -> +3 est (total est = 5)
        {
            "id": 4004, "event": 18, "team_h": 4, "team_a": 6, "team_h_score": 1, "team_a_score": 0,
            "started": True, "finished": False, "finished_provisional": False, "minutes": 65,
            "kickoff_time": (now - timedelta(minutes=70)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 101, "value": 45}, {"element": 922, "value": 30}], "a": [{"element": 923, "value": 21}]},
                {"identifier": "bonus", "h": [], "a": []},
            ],
        },
        # Player 102 Match 1: FINISHED, official bonus=1 despite BPS=50 -> NEVER recalculated!
        {
            "id": 4005, "event": 18, "team_h": 7, "team_a": 8, "team_h_score": 1, "team_a_score": 0,
            "started": True, "finished": True, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=48)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 102, "value": 50}, {"element": 930, "value": 25}], "a": [{"element": 931, "value": 20}]},
                {"identifier": "bonus", "h": [{"element": 102, "value": 1}], "a": []},
            ],
        },
        # Player 102 Match 2: FINISHED_PROVISIONAL, no official bonus, Player 102 is 2nd in BPS -> +2 est ONLY from Match 2
        {
            "id": 4006, "event": 18, "team_h": 7, "team_a": 9, "team_h_score": 1, "team_a_score": 1,
            "started": True, "finished": False, "finished_provisional": True, "minutes": 90,
            "kickoff_time": (now - timedelta(hours=2)).isoformat() + "Z",
            "stats": [
                {"identifier": "bps", "h": [{"element": 932, "value": 41}, {"element": 102, "value": 32}], "a": [{"element": 933, "value": 19}]},
                {"identifier": "bonus", "h": [], "a": []},
            ],
        },
    ]

    parsed = parse_live_elements_payload(live_payload)
    norm_fxs = [normalize_upstream_fixture(f, fallback_gw=18) for f in fixtures_payload]
    enriched = enrich_live_elements_with_provisional_bonus(parsed, norm_fxs)

    # Player 100: Match 1 official bonus (+3) preserved in total_points=12 AND Match 2 BPS estimate (+3) NOT suppressed!
    assert enriched[100]["total_points"] == 12
    assert enriched[100]["official_live_bonus"] == 3
    assert enriched[100]["bonus_included_in_total"] is True
    assert enriched[100]["estimated_provisional_bonus"] == 3
    assert enriched[100]["fixture_estimated_bonus"] == {4002: 3}
    assert enriched[100]["bonus_source"] == "BPS_ESTIMATE"

    # Player 101: Independent per-fixture estimates summed (Match 1 +2, Match 2 +3 = 5); total_points unchanged (9)!
    assert enriched[101]["total_points"] == 9
    assert enriched[101]["official_live_bonus"] == 0
    assert enriched[101]["estimated_provisional_bonus"] == 5
    assert enriched[101]["fixture_estimated_bonus"] == {4003: 2, 4004: 3}

    # Player 102: Match 1 FINISHED (+1 confirmed, NOT recalculated to +3); Match 2 contributes +2 est ONLY!
    assert enriched[102]["total_points"] == 11
    assert enriched[102]["official_live_bonus"] == 1
    assert enriched[102]["estimated_provisional_bonus"] == 2
    assert enriched[102]["fixture_estimated_bonus"] == {4006: 2}

    # Scenario C: Once Match 2 (fx 4006) also becomes FINISHED, Player 102 retains ZERO estimates
    fixtures_payload_fin = [dict(f) for f in fixtures_payload]
    fixtures_payload_fin[5] = {**fixtures_payload_fin[5], "finished": True, "finished_provisional": True}
    parsed_fin = parse_live_elements_payload(live_payload)
    norm_fxs_fin = [normalize_upstream_fixture(f, fallback_gw=18) for f in fixtures_payload_fin]
    enriched_fin = enrich_live_elements_with_provisional_bonus(parsed_fin, norm_fxs_fin)
    assert enriched_fin[102]["total_points"] == 11
    assert enriched_fin[102]["estimated_provisional_bonus"] is None
    assert enriched_fin[102]["fixture_estimated_bonus"] == {}
    assert enriched_fin[102]["bonus_source"] == "CONFIRMED"
