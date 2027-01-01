"""
Product Development P4 — Comprehensive Test Suite for Mini-League Strategy & Rival Intelligence.

Covers all required Section 8 scenarios on isolated in-memory SQLite databases and injected
read-only mock FPL API clients (never touches live network or production DB):
  1.  Multiple classic mini-league selection (private sorted ahead of public, league switching)
  2.  Standings, rank movement, gap to next rival, lead over #2, gap to leader, & multi-page pagination
  3.  Rival squad retrieval, ownership overlap %, shared players, threats & differentials
  4.  Missing rival picks & missing rival history handled honestly (picks_available=False, warnings, no crash)
  5.  Captaincy exposure & Defensive vs Aggressive captaincy divergence from General Optimizer
  6.  Differential identification (user differentials & top rival threats ranked cleanly)
  7.  Strategic mode switching (AUTO, DEFENSIVE, BALANCED, AGGRESSIVE) & distinct transfer plans
  8.  Varying points gaps & late-season urgency auto-posture recommendations
  9.  P1 Multi-Transfer Planner integration (FPL legality preserved; General vs Mini-League side-by-side)
  10. P2 Captaincy & Playing XI integration (General Captain matches P2 verbatim)
  11. API failure, HTTP 429 rate-limit, and STALE_FALLBACK cached snapshot handling
  12. General Optimizer invariance proof (P1 & P2 byte-identical before & after P4 analysis)
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
from backend.decision.lineup_intelligence import LineupIntelligenceEngine
from backend.decision.mini_league_strategy import MiniLeagueStrategyEngine
from backend.decision.multi_transfer_planner import MultiTransferPlanner
from backend.models import (
    Fixture,
    Gameweek,
    GameweekTeamSnapshot,
    Player,
    PlayerProjection,
    Team,
    UserPick,
    UserSquad,
)
from backend.services.mini_league_client import MiniLeagueAPIClient, clear_mini_league_cache


def _create_isolated_session() -> Session:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return TestingSession()


class MockMiniLeagueAPIClient:
    """Deterministic in-memory stand-in for MiniLeagueAPIClient."""

    def __init__(
        self,
        profile: Optional[Dict[str, Any]] = None,
        standings_by_league_page: Optional[Dict[Tuple[int, int], Dict[str, Any]]] = None,
        picks_by_entry_gw: Optional[Dict[Tuple[int, int], Optional[Dict[str, Any]]]] = None,
        history_by_entry: Optional[Dict[int, Optional[Dict[str, Any]]]] = None,
        source_status: str = "LIVE",
        profile_error: Optional[str] = None,
        standings_error: Optional[str] = None,
    ):
        self.profile = profile
        self.standings_by_league_page = standings_by_league_page or {}
        self.picks_by_entry_gw = picks_by_entry_gw or {}
        self.history_by_entry = history_by_entry or {}
        self.source_status = source_status
        self.profile_error = profile_error
        self.standings_error = standings_error
        self.fetched_pages: List[Tuple[int, int]] = []

    def get_entry_profile(self, entry_id: int, force_refresh: bool = False):
        if self.profile is None:
            return None, "UNAVAILABLE", None, self.profile_error or "FPL API unavailable"
        return self.profile, self.source_status, "2026-12-28T12:00:00Z", (
            "Using stale cached entry profile." if self.source_status == "STALE_FALLBACK" else None
        )

    def get_classic_standings(self, league_id: int, page: int = 1, force_refresh: bool = False):
        self.fetched_pages.append((int(league_id), int(page)))
        data = self.standings_by_league_page.get((int(league_id), int(page)))
        if data is None:
            return None, "UNAVAILABLE", None, self.standings_error or f"Standings unavailable for league {league_id} page {page}"
        return data, self.source_status, "2026-12-28T12:00:00Z", (
            "Live FPL API unavailable; using cached snapshot." if self.source_status == "STALE_FALLBACK" else None
        )

    def get_entry_gw_picks(self, entry_id: int, gw: int, is_live_gw: bool = False, force_refresh: bool = False):
        data = self.picks_by_entry_gw.get((int(entry_id), int(gw)))
        if data is None:
            return None, "UNAVAILABLE", None, f"GW{gw} picks unavailable for entry {entry_id}."
        return data, self.source_status, "2026-12-28T12:00:00Z", None

    def get_entry_history(self, entry_id: int, force_refresh: bool = False):
        data = self.history_by_entry.get(int(entry_id))
        if data is None:
            return None, "UNAVAILABLE", None, f"History unavailable for entry {entry_id}."
        return data, self.source_status, "2026-12-28T12:00:00Z", None


def _seed_p4_world(
    db: Session,
    *,
    current_gw: int = 17,
    target_gw: int = 18,
    free_transfers: int = 2,
    bank: int = 25,
) -> Dict[str, Any]:
    """
    Seed deterministic 10-team world with:
      - User 15-player squad (IDs 1..15)
      - 6 transfer market candidates (IDs 16..21) designed to test Defensive shield vs Aggressive differential:
          * Player 16 (MidTemplate, £8.5m, 6.2 xP/gw): Heavily owned by rivals (100% rival own)
          * Player 17 (MidDiff,     £8.5m, 6.1 xP/gw): Owned by 0% of rivals (close xP, pure differential)
          * Player 18 (FwdTemplate, £9.0m, 6.6 xP/gw): Heavily owned by rivals
          * Player 19 (FwdDiff,     £9.0m, 6.5 xP/gw): Owned by 0% of rivals
          * Player 20 (DefTemplate, £5.5m, 4.9 xP/gw): Heavily owned by rivals
          * Player 21 (DefDiff,     £5.5m, 4.8 xP/gw): Owned by 0% of rivals
      - User's captaincy candidates:
          * Player 13 (FwdStar, 7.6 xP, 100% rival captained)
          * Player 8  (MidStar, 7.2 xP, 0% rival captained — strong differential captain!)
    """
    clubs = [
        (1, "Arsenal", "ARS"),
        (2, "Liverpool", "LIV"),
        (3, "Man City", "MCI"),
        (4, "Chelsea", "CHE"),
        (5, "Newcastle", "NEW"),
        (6, "Aston Villa", "AVL"),
        (7, "Brighton", "BHA"),
        (8, "Brentford", "BRE"),
        (9, "Fulham", "FUL"),
        (10, "Wolves", "WOL"),
    ]
    for tid, name, short in clubs:
        db.add(Team(id=tid, name=name, short_name=short, strength=3))

    dt = datetime(2026, 12, 26, 11, 0, 0)
    db.add(Gameweek(id=current_gw, name=f"Gameweek {current_gw}", deadline_time=dt, is_current=True, finished=True, data_checked=True))
    for offset in range(4):
        gw_id = target_gw + offset
        if gw_id <= 38:
            db.add(
                Gameweek(
                    id=gw_id,
                    name=f"Gameweek {gw_id}",
                    deadline_time=dt + timedelta(days=7 * (offset + 1)),
                    is_next=(offset == 0),
                    finished=False,
                )
            )
            for idx, (h, a) in enumerate([(1, 10), (2, 9), (3, 8), (4, 7), (5, 6)], start=1):
                db.add(
                    Fixture(
                        id=gw_id * 100 + idx,
                        event_id=gw_id,
                        team_h_id=h,
                        team_a_id=a,
                        team_h_difficulty=2,
                        team_a_difficulty=4,
                        kickoff_time=dt + timedelta(days=7 * (offset + 1)),
                    )
                )

    all_players = [
        # User's 15-player squad (IDs 1..15)
        (1, "GkMain", "GKP", 1, 50, 4.4, 90.0),
        (2, "GkSub", "GKP", 9, 40, 3.0, 90.0),
        (3, "Def1", "DEF", 1, 60, 4.6, 90.0),
        (4, "Def2", "DEF", 2, 55, 4.3, 88.0),
        (5, "Def3", "DEF", 3, 55, 4.1, 86.0),
        (6, "Def4", "DEF", 4, 50, 3.5, 84.0),
        (7, "DefWeak", "DEF", 10, 45, 1.8, 60.0),
        (8, "MidStar", "MID", 2, 105, 7.2, 90.0),
        (9, "Mid2", "MID", 4, 80, 5.1, 86.0),
        (10, "Mid3", "MID", 5, 70, 4.6, 82.0),
        (11, "MidWeak", "MID", 6, 75, 2.2, 70.0),
        (12, "Mid5", "MID", 8, 50, 3.1, 70.0),
        (13, "FwdStar", "FWD", 3, 140, 7.6, 90.0),
        (14, "FwdWeak", "FWD", 5, 75, 2.5, 72.0),
        (15, "Fwd3", "FWD", 7, 60, 4.4, 80.0),
        # Transfer market pool (IDs 16..21)
        (16, "MidTemplate", "MID", 1, 85, 6.2, 90.0),
        (17, "MidDiff", "MID", 7, 85, 6.1, 90.0),
        (18, "FwdTemplate", "FWD", 2, 90, 6.6, 90.0),
        (19, "FwdDiff", "FWD", 6, 90, 6.5, 90.0),
        (20, "DefTemplate", "DEF", 5, 55, 4.9, 90.0),
        (21, "DefDiff", "DEF", 8, 55, 4.8, 90.0),
    ]

    for pid, name, pos, tid, cost, xp, xm in all_players:
        db.add(
            Player(
                id=pid,
                web_name=name,
                element_type=pos,
                team_id=tid,
                now_cost=cost,
                status="a",
                chance_of_playing_next_round=100,
                minutes=1200,
            )
        )
        for offset in range(4):
            gw_id = target_gw + offset
            if gw_id <= 38:
                db.add(
                    PlayerProjection(
                        player_id=pid,
                        gameweek_id=gw_id,
                        source="internal",
                        expected_points=xp,
                        expected_minutes=xm,
                    )
                )

    entry_id = 900001
    sq = UserSquad(
        fpl_entry_id=entry_id,
        name="P4 Test Squad",
        bank=bank,
        free_transfers=free_transfers,
        active_chip=None,
    )
    db.add(sq)
    db.flush()

    st_ids = [1, 3, 4, 5, 8, 9, 10, 11, 13, 14, 15]
    bn_ids = [2, 6, 12, 7]
    picks_json = []
    for idx, pid in enumerate(st_ids + bn_ids, start=1):
        is_c = pid == 13
        is_vc = pid == 8
        mult = 2 if is_c else (1 if idx <= 11 else 0)
        db.add(
            UserPick(
                squad_id=sq.id,
                player_id=pid,
                position=idx,
                is_captain=is_c,
                is_vice_captain=is_vc,
                multiplier=mult,
            )
        )
        picks_json.append(
            {
                "id": pid,
                "element": pid,
                "position_order": idx,
                "is_starter": idx <= 11,
                "is_captain": is_c,
                "is_vice_captain": is_vc,
                "multiplier": mult,
            }
        )

    db.add(
        GameweekTeamSnapshot(
            fpl_entry_id=entry_id,
            gameweek_id=current_gw,
            picks_json=json.dumps(picks_json),
            starting_xi_ids=json.dumps(st_ids),
            bench_ids=json.dumps(bn_ids),
            captain_id=13,
            vice_captain_id=8,
            active_chip="none",
            starting_xi_points=65,
            captain_bonus=12,
            bench_points=6,
            transfers_count=0,
            points_cost=0,
            net_gw_score=65,
            overall_points=1050,
            bank=bank,
            team_value=1010,
            is_final=True,
        )
    )
    db.commit()
    return {"entry_id": entry_id, "squad_id": sq.id, "current_gw": current_gw, "target_gw": target_gw}


def _make_picks_payload(player_ids: List[int], captain_id: int, vc_id: int, transfers: int = 1, hit: int = 0, chip: Optional[str] = None) -> Dict[str, Any]:
    return {
        "active_chip": chip,
        "entry_history": {"event_transfers": transfers, "event_transfers_cost": hit},
        "picks": [
            {
                "element": pid,
                "position": idx,
                "multiplier": 2 if pid == captain_id else (1 if idx <= 11 else 0),
                "is_captain": pid == captain_id,
                "is_vice_captain": pid == vc_id,
            }
            for idx, pid in enumerate(player_ids, start=1)
        ],
    }


def _make_history_payload(chips: Optional[List[Dict[str, Any]]] = None, recent_pts: Optional[List[int]] = None) -> Dict[str, Any]:
    pts = recent_pts or [58, 72, 64]
    return {
        "chips": chips if chips is not None else [{"name": "wildcard", "event": 8}],
        "current": [
            {"event": 15 + idx, "points": p, "event_transfers": 1, "event_transfers_cost": 0}
            for idx, p in enumerate(pts)
        ],
    }


def _build_default_mock_client(entry_id: int = 900001, current_gw: int = 17) -> MockMiniLeagueAPIClient:
    """
    Two classic leagues:
      - League 1001 ("Work Classic", private 'x'): User is #1 with +32 lead (auto -> DEFENSIVE)
      - League 2002 ("Chasers Cup", private 'x'): User is #4, 24 pts behind #3, 52 pts behind #1 (auto -> AGGRESSIVE)
      - League 314  ("Overall", public 's'): User is #50,000
    """
    profile = {
        "id": entry_id,
        "player_first_name": "Alex",
        "player_last_name": "Kumar",
        "name": "Demo United",
        "summary_overall_points": 1050,
        "summary_overall_rank": 50000,
        "leagues": {
            "classic": [
                {"id": 314, "name": "Overall", "league_type": "s", "entry_rank": 50000, "entry_last_rank": 52000, "rank_count": 10000000, "start_event": 1},
                {"id": 2002, "name": "Chasers Cup", "league_type": "x", "entry_rank": 4, "entry_last_rank": 5, "rank_count": 12, "start_event": 1},
                {"id": 1001, "name": "Work Classic", "league_type": "x", "entry_rank": 1, "entry_last_rank": 2, "rank_count": 8, "start_event": 1},
            ]
        },
    }

    standings_1001 = {
        "league": {"id": 1001, "name": "Work Classic", "league_type": "x"},
        "standings": {
            "has_next": False,
            "results": [
                {"entry": entry_id, "entry_name": "Demo United", "player_name": "Alex Morgan", "rank": 1, "rank_sort": 1, "last_rank": 2, "total": 1050, "event_total": 65},
                {"entry": 9001, "entry_name": "Chaser Alpha", "player_name": "Alex One", "rank": 2, "rank_sort": 2, "last_rank": 1, "total": 1018, "event_total": 52},
                {"entry": 9002, "entry_name": "Chaser Beta", "player_name": "Beth Two", "rank": 3, "rank_sort": 3, "last_rank": 3, "total": 995, "event_total": 60},
            ],
        },
    }

    standings_2002 = {
        "league": {"id": 2002, "name": "Chasers Cup", "league_type": "x"},
        "standings": {
            "has_next": False,
            "results": [
                {"entry": 9101, "entry_name": "League Leader FC", "player_name": "Liam Lead", "rank": 1, "rank_sort": 1, "last_rank": 1, "total": 1102, "event_total": 75},
                {"entry": 9102, "entry_name": "Second Place XI", "player_name": "Sara Sec", "rank": 2, "rank_sort": 2, "last_rank": 2, "total": 1088, "event_total": 68},
                {"entry": 9103, "entry_name": "Third Target", "player_name": "Tom Third", "rank": 3, "rank_sort": 3, "last_rank": 3, "total": 1074, "event_total": 66},
                {"entry": entry_id, "entry_name": "Demo United", "player_name": "Alex Morgan", "rank": 4, "rank_sort": 4, "last_rank": 5, "total": 1050, "event_total": 65},
                {"entry": 9104, "entry_name": "Fifth Behind", "player_name": "Fay Five", "rank": 5, "rank_sort": 5, "last_rank": 4, "total": 1041, "event_total": 50},
            ],
        },
    }

    # Rivals all own MidTemplate (16), FwdTemplate (18), DefTemplate (20), and captain FwdStar (13) — NONE own MidStar (8) or Diff players (17, 19, 21)
    rival_squad = [1, 2, 3, 4, 5, 6, 20, 9, 10, 12, 16, 11, 13, 18, 15]
    picks = {
        (rid, current_gw): _make_picks_payload(rival_squad, captain_id=13, vc_id=16, transfers=1, hit=0)
        for rid in (9001, 9002, 9101, 9102, 9103, 9104)
    }
    histories = {
        rid: _make_history_payload(chips=[{"name": "wildcard", "event": 7}, {"name": "bboost", "event": 12}])
        for rid in (9001, 9002, 9101, 9102, 9103, 9104)
    }

    return MockMiniLeagueAPIClient(
        profile=profile,
        standings_by_league_page={(1001, 1): standings_1001, (2002, 1): standings_2002},
        picks_by_entry_gw=picks,
        history_by_entry=histories,
    )


# ---------------------------------------------------------------------------
# 1. Multiple Mini-League Selection & Private League Ordering
# ---------------------------------------------------------------------------

def test_multiple_classic_league_selection_and_private_priority():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db)
        client = _build_default_mock_client(meta["entry_id"], meta["current_gw"])
        engine = MiniLeagueStrategyEngine(db, api_client=client)

        listed = engine.list_classic_leagues(fpl_entry_id=meta["entry_id"])
        assert listed["status"] == "OK"
        # Private ('x') leagues must sort ahead of public ('s') Overall league, ordered by rank ascending
        assert [lg["id"] for lg in listed["leagues"]] == [1001, 2002, 314]
        assert listed["leagues"][0]["is_private"] is True
        assert listed["leagues"][2]["is_private"] is False
        assert listed["default_league_id"] == 1001

        # Default analysis selects Work Classic (1001)
        res_default = engine.analyze_mini_league(fpl_entry_id=meta["entry_id"])
        assert res_default["status"] == "OK"
        assert res_default["league_overview"]["league_id"] == 1001
        assert res_default["league_overview"]["user_rank"] == 1
        assert res_default["league_overview"]["lead_over_next_below"] == 32
        assert res_default["strategy_context"]["recommended_mode"] == "DEFENSIVE"

        # Switching to Chasers Cup (2002) updates standings, gaps, and auto-posture
        res_chase = engine.analyze_mini_league(league_id=2002, fpl_entry_id=meta["entry_id"])
        assert res_chase["status"] == "OK"
        assert res_chase["league_overview"]["league_id"] == 2002
        assert res_chase["league_overview"]["user_rank"] == 4
        assert res_chase["league_overview"]["rank_movement"] == 1  # last_rank 5 -> rank 4 (+1)
        assert res_chase["league_overview"]["gap_to_next_above"] == 24
        assert res_chase["league_overview"]["gap_to_leader"] == 52
        assert res_chase["league_overview"]["lead_over_next_below"] == 9
        assert res_chase["strategy_context"]["recommended_mode"] == "AGGRESSIVE"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 2. Multi-Page Pagination When User Rank > 50
# ---------------------------------------------------------------------------

def test_standings_pagination_fetches_user_rank_page_and_leader():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db)
        eid = meta["entry_id"]
        profile = {
            "id": eid,
            "leagues": {
                "classic": [
                    {"id": 5555, "name": "Big Private League", "league_type": "x", "entry_rank": 62, "entry_last_rank": 65, "rank_count": 120, "start_event": 1},
                ]
            },
        }
        page1 = {
            "league": {"id": 5555, "name": "Big Private League", "league_type": "x"},
            "standings": {
                "has_next": True,
                "results": [
                    {"entry": 8001, "entry_name": "Top Boss", "player_name": "Boss", "rank": 1, "rank_sort": 1, "last_rank": 1, "total": 1200, "event_total": 80},
                ],
            },
        }
        page2 = {
            "league": {"id": 5555, "name": "Big Private League", "league_type": "x"},
            "standings": {
                "has_next": True,
                "results": [
                    {"entry": 8061, "entry_name": "Rank 61", "player_name": "R61", "rank": 61, "rank_sort": 61, "last_rank": 61, "total": 1060, "event_total": 62},
                    {"entry": eid, "entry_name": "Demo United", "player_name": "Alex", "rank": 62, "rank_sort": 62, "last_rank": 65, "total": 1050, "event_total": 65},
                    {"entry": 8063, "entry_name": "Rank 63", "player_name": "R63", "rank": 63, "rank_sort": 63, "last_rank": 62, "total": 1044, "event_total": 55},
                ],
            },
        }
        client = MockMiniLeagueAPIClient(
            profile=profile,
            standings_by_league_page={(5555, 1): page1, (5555, 2): page2},
            picks_by_entry_gw={},
            history_by_entry={},
        )
        engine = MiniLeagueStrategyEngine(db, api_client=client)
        res = engine.analyze_mini_league(league_id=5555, fpl_entry_id=eid)
        assert res["status"] == "OK"
        assert (5555, 1) in client.fetched_pages
        assert (5555, 2) in client.fetched_pages
        ov = res["league_overview"]
        assert ov["user_rank"] == 62
        assert ov["rank_movement"] == 3
        assert ov["gap_to_next_above"] == 10
        assert ov["gap_to_leader"] == 150
        assert ov["lead_over_next_below"] == 6
        rival_ids = {r["entry_id"] for r in res["rival_intelligence"]["rivals"]}
        assert {8001, 8061, 8063}.issubset(rival_ids)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. Ownership Overlap, Differentials, Threats, Captaincy Exposure & Chips
# ---------------------------------------------------------------------------

def test_rival_intelligence_overlap_threats_differentials_and_chips():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db)
        client = _build_default_mock_client(meta["entry_id"], meta["current_gw"])
        engine = MiniLeagueStrategyEngine(db, api_client=client)
        res = engine.analyze_mini_league(league_id=1001, fpl_entry_id=meta["entry_id"])
        assert res["status"] == "OK"
        ri = res["rival_intelligence"]

        assert ri["rivals_selected_count"] == 2
        assert ri["rivals_picks_available"] == 2
        assert ri["rivals_picks_missing"] == 0
        # User has 1..15; rivals have 12 shared + 3 unowned (16, 18, 20) -> 12/15 = 80.0%
        assert ri["avg_overlap_pct"] == pytest.approx(80.0, abs=0.1)

        threat_ids = {t["id"] for t in ri["top_rival_threats"]}
        assert {16, 18, 20}.issubset(threat_ids)
        assert all(t["rival_own_pct"] == 100.0 for t in ri["top_rival_threats"] if t["id"] in {16, 18, 20})

        diff_ids = {d["id"] for d in ri["top_user_differentials"]}
        assert 8 in diff_ids  # MidStar owned by user, 0% rivals!
        assert 7 in diff_ids or 14 in diff_ids

        # Captain exposure: 100% rivals captained FwdStar (13)
        assert ri["captain_exposure"][0]["id"] == 13
        assert ri["captain_exposure"][0]["rival_cap_pct"] == 100.0
        assert ri["captain_exposure"][0]["owned_by_user"] is True

        # Chips accounting: wildcard + bboost used in first half -> Free Hit & Triple Captain remaining
        r0 = ri["rivals"][0]
        assert r0["history_available"] is True
        assert set(r0["remaining_chips"]) == {"Free Hit", "Triple Captain"}
        assert r0["recent_transfers_3gw"] == 3
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Missing Rival Picks & Missing Rival History Handled Honestly
# ---------------------------------------------------------------------------

def test_missing_rival_picks_and_history_handled_gracefully():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db)
        client = _build_default_mock_client(meta["entry_id"], meta["current_gw"])
        # Remove picks for rival 9001 and history for rival 9002
        client.picks_by_entry_gw.pop((9001, meta["current_gw"]), None)
        client.history_by_entry.pop(9002, None)

        engine = MiniLeagueStrategyEngine(db, api_client=client)
        res = engine.analyze_mini_league(league_id=1001, fpl_entry_id=meta["entry_id"])
        assert res["status"] == "OK"
        ri = res["rival_intelligence"]
        assert ri["rivals_picks_available"] == 1
        assert ri["rivals_picks_missing"] == 1

        r_by_id = {r["entry_id"]: r for r in ri["rivals"]}
        assert r_by_id[9001]["picks_available"] is False
        assert r_by_id[9001]["overlap_pct"] is None
        assert r_by_id[9001]["captain"] is None
        assert r_by_id[9001]["data_status_note"] is not None
        assert r_by_id[9002]["picks_available"] is True
        assert r_by_id[9002]["history_available"] is False
        assert any("unavailable" in w.lower() for w in res["data_freshness"]["warnings"])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. Strategic Mode Divergence: Defensive Shield vs Aggressive Differential
#    (Transfers + Captaincy + Legal FPL Constraints)
# ---------------------------------------------------------------------------

def test_defensive_vs_aggressive_diverges_for_transfers_and_captaincy_with_legal_squad():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db, free_transfers=2, bank=25)
        client = _build_default_mock_client(meta["entry_id"], meta["current_gw"])
        engine = MiniLeagueStrategyEngine(db, api_client=client)

        res_def = engine.analyze_mini_league(
            league_id=1001,
            fpl_entry_id=meta["entry_id"],
            strategy_mode="DEFENSIVE",
            horizon_mode="MEDIUM_TERM",
            use_projection_engine=False,
        )
        res_agg = engine.analyze_mini_league(
            league_id=2002,
            fpl_entry_id=meta["entry_id"],
            strategy_mode="AGGRESSIVE",
            horizon_mode="MEDIUM_TERM",
            use_projection_engine=False,
        )

        # Captaincy comparison:
        #   - General Optimizer picks FwdStar (13, 7.6 xP, 100% rival captained)
        #   - Defensive aligns with FwdStar (13) as Template shield
        #   - Aggressive diverges to MidStar (8, 7.2 xP, 0% rival captained) as Differential upside!
        cap_def = res_def["captaincy_comparison"]
        cap_agg = res_agg["captaincy_comparison"]
        assert cap_def["available"] is True and cap_agg["available"] is True
        assert cap_def["general_captain"]["player_id"] == 13
        assert cap_agg["general_captain"]["player_id"] == 13
        assert cap_def["mini_league_captain"]["player_id"] == 13
        assert cap_def["differs_from_general"] is False
        assert cap_agg["mini_league_captain"]["player_id"] == 8
        assert cap_agg["differs_from_general"] is True
        assert "differential" in cap_agg["why_they_differ"].lower()

        # Transfer comparison:
        #   - Defensive targets template high-rival-ownership players (16, 18, 20)
        #   - Aggressive targets low-rival-ownership differentials (17, 19, 21) -> diverges from General Optimizer!
        tc_def = res_def["transfer_comparison"]
        tc_agg = res_agg["transfer_comparison"]
        assert tc_def["available"] is True and tc_agg["available"] is True

        def_in_ids = {t["player_in_id"] for t in tc_def["mini_league_recommendation"]["transfers"]}
        agg_in_ids = {t["player_in_id"] for t in tc_agg["mini_league_recommendation"]["transfers"]}
        assert tc_agg["differs_from_general"] is True
        assert agg_in_ids & {17, 19, 21}  # At least one true 0%-rival-owned differential!
        assert def_in_ids != agg_in_ids
        assert tc_agg["mini_league_recommendation"]["avg_incoming_rival_own_pct"] < tc_def["mini_league_recommendation"]["avg_incoming_rival_own_pct"]

        # Verify FPL legality of resulting Aggressive squad (15 players, valid pos quotas, <=3 per team, non-negative bank)
        agg_rec = tc_agg["mini_league_recommendation"]
        assert agg_rec["resulting_bank_str"].startswith("£") and "-" not in agg_rec["resulting_bank_str"]
        assert len(agg_rec["starter_ids"]) == 11
        assert len(set(agg_rec["starter_ids"])) == 11
        players_map = {int(p.id): p for p in db.query(Player).all()}
        net_spend = sum(players_map[t["player_in_id"]].now_cost - players_map[t["player_out_id"]].now_cost for t in agg_rec["transfers"])
        assert 25 - net_spend >= 0
        squad_ids = (set(range(1, 16)) - {t["player_out_id"] for t in agg_rec["transfers"]}) | {
            t["player_in_id"] for t in agg_rec["transfers"]
        }
        assert len(squad_ids) == 15
        pos_counts = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        team_counts: Dict[int, int] = {}
        for pid in squad_ids:
            p = players_map[pid]
            pos_counts[p.element_type] += 1
            team_counts[p.team_id] = team_counts.get(p.team_id, 0) + 1
        assert pos_counts == {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
        assert max(team_counts.values()) <= 3
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. Auto-Posture Logic Across Varying Points Gaps & Remaining Gameweeks
# ---------------------------------------------------------------------------

def test_auto_posture_adapts_to_rank_gaps_and_season_stage():
    rec = MiniLeagueStrategyEngine._recommend_posture
    assert rec(user_rank=1, gap_to_leader=0, gap_to_next_above=None, lead_over_next_below=25, remaining_gws=18)[0] == "DEFENSIVE"
    assert rec(user_rank=1, gap_to_leader=0, gap_to_next_above=None, lead_over_next_below=6, remaining_gws=18)[0] == "BALANCED"
    assert rec(user_rank=1, gap_to_leader=0, gap_to_next_above=None, lead_over_next_below=10, remaining_gws=4)[0] == "DEFENSIVE"
    assert rec(user_rank=3, gap_to_leader=18, gap_to_next_above=8, lead_over_next_below=5, remaining_gws=20)[0] == "BALANCED"
    assert rec(user_rank=5, gap_to_leader=65, gap_to_next_above=25, lead_over_next_below=2, remaining_gws=20)[0] == "AGGRESSIVE"
    # Same modest 18-pt gap becomes AGGRESSIVE late in the season (remaining_gws=5)
    assert rec(user_rank=3, gap_to_leader=22, gap_to_next_above=18, lead_over_next_below=4, remaining_gws=5)[0] == "AGGRESSIVE"


# ---------------------------------------------------------------------------
# 7. API Failure, HTTP 429 Rate Limit, & STALE_FALLBACK Handling
# ---------------------------------------------------------------------------

def test_api_client_stale_fallback_on_429_and_unavailable_when_uncached():
    clear_mini_league_cache()
    client = MiniLeagueAPIClient(base_url="https://example.test/api", allow_external_fetch=True)

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"id": 900001, "leagues": {"classic": []}}
    ok_resp.raise_for_status.return_value = None

    rate_limit_resp = MagicMock()
    rate_limit_resp.status_code = 429

    client.session.get = MagicMock(return_value=ok_resp)
    data1, st1, ts1, err1 = client.get_entry_profile(900001)
    assert st1 == "LIVE" and data1["id"] == 900001 and err1 is None

    # Repeat within TTL returns CACHED without extra HTTP request
    data2, st2, ts2, err2 = client.get_entry_profile(900001)
    assert st2 == "CACHED" and client.session.get.call_count == 1

    # Forced refresh hitting HTTP 429 falls back cleanly to STALE_FALLBACK
    client.session.get = MagicMock(return_value=rate_limit_resp)
    data3, st3, ts3, err3 = client.get_entry_profile(900001, force_refresh=True)
    assert st3 == "STALE_FALLBACK"
    assert data3["id"] == 900001
    assert "429" in (err3 or "")

    # Uncached request raising timeout returns UNAVAILABLE honestly
    client.session.get = MagicMock(side_effect=requests.Timeout("read timed out"))
    data4, st4, ts4, err4 = client.get_classic_standings(99999, page=1)
    assert data4 is None and st4 == "UNAVAILABLE" and "timed out" in (err4 or "").lower()
    clear_mini_league_cache()


def test_engine_handles_total_api_unavailability_and_stale_fallback_honestly():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db)
        # 1. Complete API outage
        offline_client = MockMiniLeagueAPIClient(profile=None, profile_error="FPL API unavailable (HTTP 503)")
        engine_off = MiniLeagueStrategyEngine(db, api_client=offline_client)
        res_off = engine_off.analyze_mini_league(fpl_entry_id=meta["entry_id"])
        assert res_off["status"] == "UNAVAILABLE"
        assert "503" in res_off["message"]

        # 2. Stale cache fallback propagated honestly to data_freshness
        stale_client = _build_default_mock_client(meta["entry_id"], meta["current_gw"])
        stale_client.source_status = "STALE_FALLBACK"
        engine_stale = MiniLeagueStrategyEngine(db, api_client=stale_client)
        res_stale = engine_stale.analyze_mini_league(league_id=1001, fpl_entry_id=meta["entry_id"])
        assert res_stale["status"] == "OK"
        assert res_stale["data_freshness"]["source_status"] == "STALE_FALLBACK"
        assert any("cached" in w.lower() for w in res_stale["data_freshness"]["warnings"])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 8. General Optimizer Invariance Proof (P1 & P2 Unaffected)
# ---------------------------------------------------------------------------

def test_general_optimizer_p1_and_p2_remain_completely_unaffected():
    db = _create_isolated_session()
    try:
        meta = _seed_p4_world(db, free_transfers=2, bank=25)
        eid = meta["entry_id"]
        tgw = meta["target_gw"]

        p1_before = MultiTransferPlanner(db, read_only=True, allow_external_fetch=False).generate_transfer_plan(
            fpl_entry_id=eid, target_gw=tgw, mode="MEDIUM_TERM", use_draft=True, include_hits=True
        )
        p2_before = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False).generate_lineup_recommendation(
            fpl_entry_id=eid, target_gw=tgw, use_draft=True, use_projection_engine=False
        )

        # Strip timing keys before comparing deterministic decision outputs
        p1_snap_before = copy.deepcopy(p1_before)
        p1_snap_before.pop("performance_metrics", None)
        p2_snap_before = copy.deepcopy(p2_before)
        p2_snap_before.pop("performance_metrics", None)

        # Execute Mini-League Strategy across Aggressive and Defensive modes
        client = _build_default_mock_client(eid, meta["current_gw"])
        ml_engine = MiniLeagueStrategyEngine(db, api_client=client)
        ml_agg = ml_engine.analyze_mini_league(
            league_id=2002, fpl_entry_id=eid, strategy_mode="AGGRESSIVE", use_projection_engine=False
        )
        ml_def = ml_engine.analyze_mini_league(
            league_id=1001, fpl_entry_id=eid, strategy_mode="DEFENSIVE", use_projection_engine=False
        )

        # Verify P4 General column matches P1 & P2 recommendations verbatim
        assert ml_agg["transfer_comparison"]["general_recommendation"]["num_transfers"] == p1_before["recommended_plan"]["num_transfers"]
        assert [t["player_in_id"] for t in ml_agg["transfer_comparison"]["general_recommendation"]["transfers"]] == [
            t["player_in"]["id"] for t in p1_before["recommended_plan"]["transfers"]
        ]
        assert ml_def["captaincy_comparison"]["general_captain"]["player_id"] == p2_before["recommended_lineup"]["captain_id"]

        # Re-run P1 & P2 after Mini-League Strategy and assert byte-identical outputs
        p1_after = MultiTransferPlanner(db, read_only=True, allow_external_fetch=False).generate_transfer_plan(
            fpl_entry_id=eid, target_gw=tgw, mode="MEDIUM_TERM", use_draft=True, include_hits=True
        )
        p2_after = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False).generate_lineup_recommendation(
            fpl_entry_id=eid, target_gw=tgw, use_draft=True, use_projection_engine=False
        )
        p1_after.pop("performance_metrics", None)
        p2_after.pop("performance_metrics", None)

        assert p1_after == p1_snap_before
        assert p2_after == p2_snap_before
    finally:
        db.close()
