"""
Focused isolated tests for Priority 1 corrections:
  1. SeasonState.is_live correctness across live, upcoming, and completed states.
  2. Mini-League rival picks alignment with live standings GW & official/local mismatch warning.
  3. Mini-League live vs settled TTL selection (120s live vs 1800s settled).
  4. GW17-to-GW18 completed transfer reconciliation, GW19 FT -> 1, and draft lineup preservation.
  5. Mixed stack: verified prior-GW transfers reconciled while genuine unconfirmed GW19 transfer stays intact.
  6. Ambiguous transfer histories (no official confirmation despite matching squad; missing GW provenance;
     wildcard ambiguity) preserved rather than discarded, with conflict reported.

All tests use strictly isolated in-memory SQLite databases and mocked official FPL API responses.
Never touches live fpl_engine.db or external network.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base
from backend.decision.mini_league_strategy import MiniLeagueStrategyEngine
from backend.ingestion.season_state import SeasonStateManager
from backend.models import (
    Fixture,
    Gameweek,
    GameweekTeamSnapshot,
    Player,
    PlayerProjection,
    SystemSyncState,
    Team,
    UserPick,
    UserSquad,
)
from backend.services.fpl_history_service import FPLHistoryService
from backend.services.mini_league_client import (
    MiniLeagueAPIClient,
    TTL_RIVAL_PICKS_LIVE,
    TTL_RIVAL_PICKS_SETTLED,
    clear_mini_league_cache,
)
from backend.user.user_squad import UserSquadManager


def _make_isolated_db() -> Session:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return SessionFactory()


# ---------------------------------------------------------------------------
# 1. SeasonState.is_live across LIVE, UPCOMING (PRE/BETWEEN), and COMPLETED
# ---------------------------------------------------------------------------


def test_season_state_is_live_across_lifecycle_states():
    # A. GAMEWEEK_LIVE (GW17 finished, GW18 current & deadline passed, not finished)
    db = _make_isolated_db()
    now = datetime.utcnow()
    db.add_all([
        Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_previous=True),
        Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(hours=6), finished=False, data_checked=False, is_current=True),
        Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
    ])
    db.commit()

    live_state = SeasonStateManager(db).get_season_state(auto_sync=False)
    live_dict = live_state.to_dict()
    assert live_state.status == "GAMEWEEK_LIVE"
    assert live_state.active_gameweek == 18
    assert live_state.is_live is True
    assert live_dict["is_live"] is True
    db.close()

    # B. BETWEEN_GAMEWEEKS (GW18 finished, GW19 upcoming deadline in future)
    db2 = _make_isolated_db()
    db2.add_all([
        Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(days=2), finished=True, data_checked=True, is_current=True),
        Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
    ])
    db2.commit()

    between_state = SeasonStateManager(db2).get_season_state(auto_sync=False)
    assert between_state.status == "BETWEEN_GAMEWEEKS"
    assert between_state.active_gameweek is None
    assert between_state.is_live is False
    assert between_state.to_dict()["is_live"] is False
    db2.close()

    # C. PRE_SEASON (GW1 upcoming deadline in future)
    db3 = _make_isolated_db()
    db3.add(Gameweek(id=1, name="Gameweek 1", deadline_time=now + timedelta(days=5), finished=False, is_next=True))
    db3.commit()

    pre_state = SeasonStateManager(db3).get_season_state(auto_sync=False)
    assert pre_state.status == "PRE_SEASON"
    assert pre_state.is_live is False
    assert pre_state.to_dict()["is_live"] is False
    db3.close()

    # D. POST_SEASON (GW38 finished)
    db4 = _make_isolated_db()
    db4.add(Gameweek(id=38, name="Gameweek 38", deadline_time=now - timedelta(days=3), finished=True, data_checked=True, is_current=True))
    db4.commit()

    post_state = SeasonStateManager(db4).get_season_state(auto_sync=False)
    assert post_state.status == "POST_SEASON"
    assert post_state.is_live is False
    assert post_state.to_dict()["is_live"] is False
    db4.close()


# ---------------------------------------------------------------------------
# 2 & 3. Mini-League GW Alignment & Live vs Settled TTL Selection
# ---------------------------------------------------------------------------


def _seed_ml_world(db: Session, *, gw18_live_locally: bool) -> None:
    now = datetime.utcnow()
    for tid in range(1, 11):
        db.add(Team(id=tid, name=f"Club{tid}", short_name=f"C{tid:02d}", strength=3))

    if gw18_live_locally:
        db.add_all([
            Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_previous=True),
            Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(hours=12), finished=False, data_checked=False, is_current=True),
            Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
        ])
        proj_gws = [18, 19, 20, 21, 22]
        snap_gw = 18
    else:
        # Stale local DB: still thinks GW17 is completed and GW18 is upcoming (not started)
        db.add_all([
            Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_current=True),
            Gameweek(id=18, name="Gameweek 18", deadline_time=now + timedelta(hours=12), finished=False, data_checked=False, is_next=True),
            Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=3), finished=False, data_checked=False),
        ])
        proj_gws = [18, 19, 20, 21]
        snap_gw = 17

    for gw in proj_gws:
        for idx in range(5):
            db.add(Fixture(id=gw * 100 + idx + 1, event_id=gw, team_h_id=idx * 2 + 1, team_a_id=idx * 2 + 2, team_h_difficulty=3, team_a_difficulty=3))

    pos_plan = (
        [("GKP", 1), ("GKP", 2)]
        + [("DEF", t) for t in (1, 2, 3, 4, 5)]
        + [("MID", t) for t in (3, 4, 5, 6, 7)]
        + [("FWD", t) for t in (6, 7, 8)]
        + [("MID", 9), ("FWD", 10)]
    )
    for pid, (pos, tid) in enumerate(pos_plan, start=1):
        db.add(Player(id=pid, web_name=f"P{pid}", element_type=pos, team_id=tid, now_cost=60, status="a", chance_of_playing_next_round=100, minutes=1200))
        for gw in proj_gws:
            db.add(PlayerProjection(player_id=pid, gameweek_id=gw, source="internal", expected_points=5.0, expected_minutes=85.0))

    sq = UserSquad(fpl_entry_id=900001, name="Demo United", bank=10, free_transfers=1)
    db.add(sq)
    db.flush()
    picks_json = []
    for idx, pid in enumerate(range(1, 16), start=1):
        db.add(UserPick(squad_id=sq.id, player_id=pid, position=idx, is_captain=(pid == 13), is_vice_captain=(pid == 8), multiplier=2 if pid == 13 else (1 if idx <= 11 else 0)))
        picks_json.append({"id": pid, "element": pid, "position_order": idx, "is_starter": idx <= 11, "is_captain": pid == 13, "is_vice_captain": pid == 8, "multiplier": 2 if pid == 13 else (1 if idx <= 11 else 0)})

    db.add(GameweekTeamSnapshot(
        fpl_entry_id=900001,
        gameweek_id=snap_gw,
        picks_json=json.dumps(picks_json),
        starting_xi_ids=json.dumps(list(range(1, 12))),
        bench_ids=json.dumps(list(range(12, 16))),
        captain_id=13,
        vice_captain_id=8,
        active_chip="none",
        net_gw_score=50,
        overall_points=1100,
        bank=10,
        team_value=1030,
        is_final=(snap_gw == 17),
    ))
    db.commit()


class _RecordingMiniLeagueClient:
    def __init__(self, profiles_by_entry: Dict[int, Optional[Dict[str, Any]]], picks_by_entry_gw: Dict[Tuple[int, int], Optional[Dict[str, Any]]]):
        self.profiles_by_entry = profiles_by_entry
        self.picks_by_entry_gw = picks_by_entry_gw
        self.picks_calls: List[Tuple[int, int, bool]] = []

    def get_entry_profile(self, entry_id: int, force_refresh: bool = False):
        prof = self.profiles_by_entry.get(int(entry_id))
        if prof is None:
            return None, "UNAVAILABLE", None, f"Profile unavailable for {entry_id}"
        return prof, "LIVE", "2026-12-30T16:00:00Z", None

    def get_classic_standings(self, league_id: int, page: int = 1, force_refresh: bool = False):
        return {
            "league": {"id": league_id, "name": "Demo Classic League", "league_type": "x"},
            "standings": {
                "has_next": False,
                "results": [
                    {"rank": 1, "last_rank": 1, "entry": 900001, "entry_name": "Demo United", "player_name": "Alex", "event_total": 19, "total": 1127},
                    {"rank": 2, "last_rank": 2, "entry": 900002, "entry_name": "Rival Rovers", "player_name": "Jordan Lee", "event_total": 27, "total": 1099},
                    {"rank": 3, "last_rank": 3, "entry": 900003, "entry_name": "Athletic FC", "player_name": "Sam Patel", "event_total": 15, "total": 1029},
                ],
            },
        }, "LIVE", "2026-12-30T16:00:00Z", None

    def get_entry_gw_picks(self, entry_id: int, gw: int, is_live_gw: bool = False, force_refresh: bool = False):
        self.picks_calls.append((int(entry_id), int(gw), bool(is_live_gw)))
        data = self.picks_by_entry_gw.get((int(entry_id), int(gw)))
        if data is None:
            return None, "UNAVAILABLE", None, f"GW{gw} picks unavailable"
        return data, "LIVE", "2026-12-30T16:00:00Z", None

    def get_entry_history(self, entry_id: int, force_refresh: bool = False):
        return {"current": [{"event": 18, "points": 20, "event_transfers": 1, "event_transfers_cost": 0}], "chips": []}, "LIVE", "2026-12-30T16:00:00Z", None


def _sample_picks(cap_id: int, chip: Optional[str] = None) -> Dict[str, Any]:
    return {
        "active_chip": chip,
        "entry_history": {"event_transfers": 1, "event_transfers_cost": 0},
        "picks": [
            {"element": pid, "position": idx, "multiplier": 2 if pid == cap_id else (1 if idx <= 11 else 0), "is_captain": pid == cap_id, "is_vice_captain": pid == 8}
            for idx, pid in enumerate(range(1, 16), start=1)
        ],
    }


def test_mini_league_aligns_rival_picks_to_official_gw18_when_local_state_is_stale_gw17():
    db = _make_isolated_db()
    _seed_ml_world(db, gw18_live_locally=False)

    user_prof = {
        "id": 900001,
        "name": "Demo United",
        "player_first_name": "Alex",
        "player_last_name": "Jain",
        "current_event": 18,
        "summary_overall_points": 1127,
        "summary_overall_rank": 160232,
        "leagues": {"classic": [{"id": 880001, "name": "Demo Classic League", "league_type": "x", "entry_rank": 1, "entry_last_rank": 1}]},
    }
    client = _RecordingMiniLeagueClient(
        profiles_by_entry={
            900001: user_prof,
            900002: {"id": 900002, "current_event": 18},
            900003: None,  # Rival profile unavailable -> should align via user's live GW18 fallback, not stale GW17
        },
        picks_by_entry_gw={
            (900002, 18): _sample_picks(13, chip="bboost"),
            (900003, 18): _sample_picks(14, chip=None),
            (900002, 17): _sample_picks(9, chip=None),  # Stale GW17 picks must NOT be fetched!
        },
    )

    res = MiniLeagueStrategyEngine(db, api_client=client).analyze_mini_league(league_id=880001, use_projection_engine=False)

    assert res["status"] == "OK"
    assert res["confirmed_gameweek"] == 18
    assert res["rival_intelligence"]["picks_gw"] == 18
    assert all(r["picks_gw"] == 18 for r in res["rival_intelligence"]["rivals"])
    # Verify both rivals fetched GW18 with is_live_gw=True (not stale GW17!)
    assert sorted((eid, gw) for eid, gw, _ in client.picks_calls) == [(900002, 18), (900003, 18)]
    assert all(is_live for _, _, is_live in client.picks_calls)
    # Warning surfaced about official GW18 vs local GW17 disagreement
    warnings = res["data_freshness"]["warnings"]
    assert any("GW18" in w and "GW17" in w for w in warnings)
    db.close()


def test_mini_league_falls_back_to_local_gw_and_selects_live_vs_settled_ttl():
    # Part A: Local GW18 LIVE -> engine passes is_live_gw=True; client enforces TTL_RIVAL_PICKS_LIVE (120s)
    db_live = _make_isolated_db()
    _seed_ml_world(db_live, gw18_live_locally=True)
    user_prof_no_event = {
        "id": 900001,
        "name": "Demo United",
        "leagues": {"classic": [{"id": 880001, "name": "Demo Classic League", "league_type": "x", "entry_rank": 1}]},
    }
    client_live = _RecordingMiniLeagueClient(
        profiles_by_entry={900001: user_prof_no_event, 900002: None, 900003: None},
        picks_by_entry_gw={(900002, 18): _sample_picks(13), (900003, 18): None},
    )
    res_live = MiniLeagueStrategyEngine(db_live, api_client=client_live).analyze_mini_league(league_id=880001, use_projection_engine=False)
    assert res_live["confirmed_gameweek"] == 18
    assert all(gw == 18 and is_live is True for _, gw, is_live in client_live.picks_calls)
    # Unavailable rival picks must NOT be invented
    rival_900003 = next(r for r in res_live["rival_intelligence"]["rivals"] if r["entry_id"] == 900003)
    assert rival_900003["picks_available"] is False
    db_live.close()

    # Part B: Local GW17 COMPLETED (BETWEEN_GAMEWEEKS) & official profiles on GW17 -> is_live_gw=False (settled TTL)
    db_settled = _make_isolated_db()
    _seed_ml_world(db_settled, gw18_live_locally=False)
    user_prof_17 = {**user_prof_no_event, "current_event": 17}
    client_settled = _RecordingMiniLeagueClient(
        profiles_by_entry={900001: user_prof_17, 900002: {"id": 900002, "current_event": 17}, 900003: {"id": 900003, "current_event": 17}},
        picks_by_entry_gw={(900002, 17): _sample_picks(13), (900003, 17): _sample_picks(14)},
    )
    res_settled = MiniLeagueStrategyEngine(db_settled, api_client=client_settled).analyze_mini_league(league_id=880001, use_projection_engine=False)
    assert res_settled["confirmed_gameweek"] == 17
    assert all(gw == 17 and is_live is False for _, gw, is_live in client_settled.picks_calls)
    db_settled.close()

    # Part C: Verify MiniLeagueAPIClient actually routes is_live_gw to TTL_RIVAL_PICKS_LIVE vs TTL_RIVAL_PICKS_SETTLED
    clear_mini_league_cache()
    api_client = MiniLeagueAPIClient(allow_external_fetch=False)
    captured_ttls: List[float] = []

    def _spy_get_json(cache_key: str, path: str, ttl: float, force_refresh: bool = False):
        captured_ttls.append(ttl)
        return None, "UNAVAILABLE", None, "disabled"

    api_client._get_json = _spy_get_json  # type: ignore[method-assign]
    api_client.get_entry_gw_picks(900002, 18, is_live_gw=True)
    api_client.get_entry_gw_picks(900002, 17, is_live_gw=False)
    assert captured_ttls == [TTL_RIVAL_PICKS_LIVE, TTL_RIVAL_PICKS_SETTLED]


# ---------------------------------------------------------------------------
# 4, 5, 6. Free-Transfer Reconciliation (Completed, Mixed, & Ambiguous Cases)
# ---------------------------------------------------------------------------

# Exact player IDs mirroring the audited Entry 900001 GW17 -> GW18 transition:
# GW17 official squad: [1, 504, 566, 112, 480, 124, 366, 40, 453, 411, 249, 109, 166, 334, 31]
# GW18 official transfers: Verbruggen (109) -> Dubravka (497), N.Jackson (166) -> Thiago (106)
# GW18 official lineup: Muharemović (334) starts at pos 4, Van Hecke (112) benched at pos 14
# Local draft lineup:   Van Hecke (112) starts at pos 4, Muharemović (334) benched at pos 14
GW17_OFFICIAL_ORDER = [1, 504, 566, 112, 480, 124, 366, 40, 453, 411, 249, 109, 166, 334, 31]
GW18_OFFICIAL_ORDER = [1, 504, 566, 334, 480, 124, 366, 40, 453, 411, 106, 497, 249, 112, 31]
LOCAL_DRAFT_ORDER = [1, 504, 566, 112, 480, 124, 366, 40, 453, 411, 106, 497, 249, 334, 31]
EXTRA_NEW_MID_ID = 154  # Palmer (for unconfirmed GW19 transfer test: Rogers 40 -> Palmer 154)


def _seed_reconciliation_world(
    db: Session,
    *,
    draft_order: List[int] = LOCAL_DRAFT_ORDER,
    draft_fts: int = 0,
    draft_bank: int = 3,
    transfer_history_payload: Optional[Dict[str, Any]] = None,
    explicit_draft_payload: Optional[Dict[str, Any]] = None,
) -> UserSquad:
    now = datetime.utcnow()
    for tid in range(1, 16):
        db.add(Team(id=tid, name=f"Team{tid}", short_name=f"T{tid:02d}", strength=3))

    db.add_all([
        Gameweek(id=17, name="Gameweek 17", deadline_time=now - timedelta(days=4), finished=True, data_checked=True, is_previous=True),
        Gameweek(id=18, name="Gameweek 18", deadline_time=now - timedelta(hours=12), finished=False, data_checked=False, is_current=True),
        Gameweek(id=19, name="Gameweek 19", deadline_time=now + timedelta(days=2), finished=False, data_checked=False, is_next=True),
    ])

    player_defs = [
        (1, "Raya", "GKP", 1, 55),
        (504, "Vuskovic", "DEF", 2, 45),
        (566, "Silva", "DEF", 3, 50),
        (112, "Van Hecke", "DEF", 4, 46),
        (480, "Gibbs-White", "MID", 5, 65),
        (124, "Groß", "MID", 2, 65),
        (366, "Wirtz", "MID", 6, 95),
        (40, "Rogers", "MID", 7, 70),
        (453, "Barnes", "MID", 8, 65),
        (411, "Haaland", "FWD", 9, 150),
        (106, "Thiago", "FWD", 10, 79),
        (497, "Dubravka", "GKP", 4, 38),
        (249, "Barry", "FWD", 11, 55),
        (334, "Muharemović", "DEF", 12, 45),
        (31, "Konsa", "DEF", 1, 45),
        (109, "Verbruggen", "GKP", 2, 47),
        (166, "N.Jackson", "FWD", 7, 68),
        (EXTRA_NEW_MID_ID, "Palmer", "MID", 13, 70),
    ]
    for pid, name, pos, tid, cost in player_defs:
        db.add(Player(id=pid, web_name=name, element_type=pos, team_id=tid, now_cost=cost, status="a", chance_of_playing_next_round=100, minutes=1200))
        db.add(PlayerProjection(player_id=pid, gameweek_id=19, source="internal", expected_points=4.5, expected_minutes=85.0))

    sq = UserSquad(fpl_entry_id=900001, name="Demo United (Alex Morgan)", bank=draft_bank, free_transfers=draft_fts)
    db.add(sq)
    db.flush()
    for idx, pid in enumerate(draft_order, start=1):
        db.add(UserPick(
            squad_id=sq.id,
            player_id=pid,
            position=idx,
            is_captain=(pid == 411),
            is_vice_captain=(pid == 106),
            multiplier=2 if pid == 411 else (1 if idx <= 11 else 0),
        ))

    def _snap_picks(order: List[int], vc_id: int) -> str:
        return json.dumps([
            {"id": pid, "element": pid, "position_order": idx, "is_starter": idx <= 11, "is_captain": pid == 411, "is_vice_captain": pid == vc_id, "multiplier": 2 if pid == 411 else (1 if idx <= 11 else 0)}
            for idx, pid in enumerate(order, start=1)
        ])

    db.add_all([
        GameweekTeamSnapshot(
            fpl_entry_id=900001, gameweek_id=17,
            picks_json=_snap_picks(GW17_OFFICIAL_ORDER, vc_id=40),
            starting_xi_ids=json.dumps(GW17_OFFICIAL_ORDER[:11]),
            bench_ids=json.dumps(GW17_OFFICIAL_ORDER[11:]),
            captain_id=411, vice_captain_id=40, active_chip="none",
            transfers_count=0, points_cost=0, net_gw_score=60, overall_points=1108, bank=5, team_value=1035, is_final=True,
        ),
        GameweekTeamSnapshot(
            fpl_entry_id=900001, gameweek_id=18,
            picks_json=_snap_picks(GW18_OFFICIAL_ORDER, vc_id=106),
            starting_xi_ids=json.dumps(GW18_OFFICIAL_ORDER[:11]),
            bench_ids=json.dumps(GW18_OFFICIAL_ORDER[11:]),
            captain_id=411, vice_captain_id=106, active_chip="none",
            transfers_count=2, points_cost=0, net_gw_score=19, overall_points=1127, bank=3, team_value=1030, is_final=False,
        ),
    ])

    if transfer_history_payload is not None:
        db.add(SystemSyncState(
            key=UserSquadManager.EXPLICIT_DRAFT_TRANSFER_STACK_KEY,
            sync_status="SAVED",
            error_message=json.dumps(transfer_history_payload),
        ))
    if explicit_draft_payload is not None:
        db.add(SystemSyncState(
            key=UserSquadManager.EXPLICIT_DRAFT_STATE_KEY,
            sync_status="SAVED",
            error_message=json.dumps(explicit_draft_payload),
        ))
    db.commit()
    return sq


def _legacy_gw17_to_gw18_transfer_history() -> Dict[str, Any]:
    return {
        "stack": [
            {"player_ids": list(GW17_OFFICIAL_ORDER), "starter_ids": list(GW17_OFFICIAL_ORDER[:11]), "captain_id": 411, "vice_captain_id": 40, "bank": 5, "free_transfers": 2, "active_chip": None, "cumulative_hit_pts": 0},
            {"player_ids": [1, 504, 566, 112, 480, 124, 366, 40, 453, 411, 249, 497, 166, 334, 31], "starter_ids": list(GW17_OFFICIAL_ORDER[:11]), "captain_id": 411, "vice_captain_id": 40, "bank": 14, "free_transfers": 1, "active_chip": None, "cumulative_hit_pts": 0},
        ],
        "cumulative_hit_pts": 0,
        "transfers": [
            {"player_out_id": 109, "player_out_name": "Verbruggen", "selling_price": 47, "selling_price_str": "£4.7m", "player_in_id": 497, "player_in_name": "Dubravka", "buying_price": 38, "buying_price_str": "£3.8m", "transfer_cost_pts": 0},
            {"player_out_id": 166, "player_out_name": "N.Jackson", "selling_price": 68, "selling_price_str": "£6.8m", "player_in_id": 106, "player_in_name": "Thiago", "buying_price": 79, "buying_price_str": "£7.9m", "transfer_cost_pts": 0},
        ],
    }


def _legacy_gw17_explicit_draft() -> Dict[str, Any]:
    return {
        "fpl_entry_id": 900001,
        "confirmed_gw": 17,
        "target_gw": 18,
        "player_ids": list(LOCAL_DRAFT_ORDER),
        "captain_id": 411,
        "vice_captain_id": 106,
        "baseline_official": {
            "source": "confirmed_fpl",
            "fpl_entry_id": 900001,
            "confirmed_gw": 17,
            "effective_squad_gw": 17,
            "player_ids": list(GW17_OFFICIAL_ORDER),
            "captain_id": 411,
            "vice_captain_id": 40,
            "bank": 5,
            "free_transfers": None,
        },
    }


def _official_gw18_picks_payload() -> Dict[str, Any]:
    return {
        "active_chip": None,
        "entry_history": {"bank": 3, "value": 1030, "event_transfers": 2, "event_transfers_cost": 0},
        "picks": [
            {"element": pid, "position": idx, "is_captain": pid == 411, "is_vice_captain": pid == 106, "multiplier": 2 if pid == 411 else (1 if idx <= 11 else 0)}
            for idx, pid in enumerate(GW18_OFFICIAL_ORDER, start=1)
        ],
    }


def _official_gw18_fin_state() -> Dict[str, Any]:
    return {
        "entry_id": 900001,
        "manager_name": "Alex Morgan",
        "team_name": "Demo United",
        "free_transfers": 1,
        "last_deadline_bank": 3,
        "last_deadline_value": 1030,
        "current_market_value": 1030,
        "selling_value": 1030,
        "per_player_pricing": {},
    }


def _official_gw18_transfers() -> List[Dict[str, Any]]:
    return [
        {"event": 18, "element_out": 109, "element_in": 497, "element_out_cost": 47, "element_in_cost": 38, "time": "2026-12-29T16:30:00Z"},
        {"event": 18, "element_out": 166, "element_in": 106, "element_out_cost": 68, "element_in_cost": 79, "time": "2026-12-29T16:31:00Z"},
    ]


def test_gw17_to_gw18_completed_transfer_reconciliation_updates_gw19_ft_to_1_and_preserves_draft_lineup():
    db = _make_isolated_db()
    _seed_reconciliation_world(
        db,
        draft_order=LOCAL_DRAFT_ORDER,
        draft_fts=0,
        draft_bank=3,
        transfer_history_payload=_legacy_gw17_to_gw18_transfer_history(),
        explicit_draft_payload=_legacy_gw17_explicit_draft(),
    )

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=_official_gw18_picks_payload()),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=_official_gw18_fin_state()),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=_official_gw18_transfers()),
        patch.object(FPLHistoryService, "get_used_chips_history", return_value={"wildcard": [4], "freehit": [12]}),
    ):
        mgr = UserSquadManager(db)
        res = mgr.sync_from_confirmed_fpl(entry_id=900001, force_overwrite_draft=False)

    assert res["success"] is True
    assert res["status"] == "PRESERVED_LOCAL_DRAFT"
    assert res["free_transfers"] == 1
    assert res["bank"] == 3
    assert res["transfer_reconciliation"]["status"] == "RECONCILED_ALL"
    assert res["transfer_reconciliation"]["reconciled_count"] == 2
    assert res["transfer_reconciliation"]["remaining_pending_count"] == 0

    # Verify DB user_squads & user_picks: FT updated to 1, draft lineup/bench ordering 100% preserved!
    sq = db.query(UserSquad).first()
    assert sq.free_transfers == 1
    persisted_order = [pk.player_id for pk in sorted(sq.picks, key=lambda x: x.position)]
    assert persisted_order == LOCAL_DRAFT_ORDER
    assert persisted_order[3] == 112   # Van Hecke STILL starting at pos 4
    assert persisted_order[13] == 334  # Muharemović STILL benched at pos 14

    # Verify reconciled transfers are auditable in local_draft_transfer_history & active undo stack cleared
    hist = mgr._load_draft_transfer_history()
    assert hist["transfers"] == []
    assert hist["stack"] == []
    assert len(hist["reconciled_transfers"]) == 2
    assert all(r["status"] == "RECONCILED" and r["official_transfer_verified"] is True for r in hist["reconciled_transfers"])
    assert hist["reconciliation_audit"]["status"] == "RECONCILED_ALL"
    db.close()


def test_mixed_stack_reconciles_gw18_transfers_while_preserving_genuine_unconfirmed_gw19_transfer():
    db = _make_isolated_db()
    # Draft has the 2 executed GW18 transfers PLUS 1 genuine unconfirmed GW19 transfer (Rogers 40 -> Palmer 154)
    draft_with_gw19_move = [EXTRA_NEW_MID_ID if pid == 40 else pid for pid in LOCAL_DRAFT_ORDER]
    mixed_hist = _legacy_gw17_to_gw18_transfer_history()
    mixed_hist["stack"].append({
        "player_ids": list(LOCAL_DRAFT_ORDER),
        "starter_ids": list(LOCAL_DRAFT_ORDER[:11]),
        "captain_id": 411,
        "vice_captain_id": 106,
        "bank": 3,
        "free_transfers": 0,
        "active_chip": None,
        "cumulative_hit_pts": 0,
        "target_gw": 19,
    })
    mixed_hist["transfers"].append({
        "player_out_id": 40,
        "player_out_name": "Rogers",
        "selling_price": 70,
        "selling_price_str": "£7.0m",
        "player_in_id": EXTRA_NEW_MID_ID,
        "player_in_name": "Palmer",
        "buying_price": 70,
        "buying_price_str": "£7.0m",
        "transfer_cost_pts": 4,
        "target_gw": 19,
        "baseline_confirmed_gw": 18,
        "status": "PENDING",
    })
    mixed_hist["cumulative_hit_pts"] = 4

    _seed_reconciliation_world(
        db,
        draft_order=draft_with_gw19_move,
        draft_fts=0,
        draft_bank=3,
        transfer_history_payload=mixed_hist,
        explicit_draft_payload=_legacy_gw17_explicit_draft(),
    )

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=_official_gw18_picks_payload()),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=_official_gw18_fin_state()),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=_official_gw18_transfers()),
        patch.object(FPLHistoryService, "get_used_chips_history", return_value={"wildcard": [4], "freehit": [12]}),
    ):
        mgr = UserSquadManager(db)
        res = mgr.sync_from_confirmed_fpl(entry_id=900001, force_overwrite_draft=False)

    assert res["status"] == "PRESERVED_LOCAL_DRAFT"
    assert res["transfer_reconciliation"]["status"] == "RECONCILED_PARTIAL"
    assert res["transfer_reconciliation"]["reconciled_count"] == 2
    assert res["transfer_reconciliation"]["remaining_pending_count"] == 1
    # Starting from authoritative GW19 effective_fts=1, 1 unconfirmed GW19 transfer consumes 1 FT with 0 hit pts!
    assert res["free_transfers"] == 0

    sq = db.query(UserSquad).first()
    persisted_order = [pk.player_id for pk in sorted(sq.picks, key=lambda x: x.position)]
    assert persisted_order == draft_with_gw19_move  # Palmer & Van Hecke lineup untouched!

    hist = mgr._load_draft_transfer_history()
    assert len(hist["reconciled_transfers"]) == 2
    assert len(hist["transfers"]) == 1
    assert hist["transfers"][0]["player_out_id"] == 40
    assert hist["transfers"][0]["player_in_id"] == EXTRA_NEW_MID_ID
    assert hist["cumulative_hit_pts"] == 0  # Recomputed from GW19 1 FT -> no longer falsely penalized -4!
    assert len(hist["stack"]) == 1
    assert hist["stack"][0]["free_transfers"] == 1  # Undoing the GW19 transfer will restore 1 FT!
    db.close()


def test_matching_squad_without_official_transfer_confirmation_is_preserved_as_conflict():
    """Never assume matching squad composition alone proves prior-GW draft transfers were executed."""
    db = _make_isolated_db()
    _seed_reconciliation_world(
        db,
        draft_order=LOCAL_DRAFT_ORDER,
        draft_fts=0,
        draft_bank=3,
        transfer_history_payload=_legacy_gw17_to_gw18_transfer_history(),
        explicit_draft_payload=_legacy_gw17_explicit_draft(),
    )

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=_official_gw18_picks_payload()),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=_official_gw18_fin_state()),
        # Official transfers API returns empty (unavailable) -> MUST NOT auto-consume!
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(FPLHistoryService, "get_used_chips_history", return_value={}),
    ):
        mgr = UserSquadManager(db)
        res = mgr.sync_from_confirmed_fpl(entry_id=900001, force_overwrite_draft=False)

    assert res["status"] == "PRESERVED_LOCAL_DRAFT"
    assert res["transfer_reconciliation"]["status"] == "CONFLICT_PRESERVED"
    assert res["free_transfers"] == 0  # Preserved untouched on conflict
    hist = mgr._load_draft_transfer_history()
    assert len(hist["transfers"]) == 2  # Not discarded!
    assert len(hist["stack"]) == 2
    assert hist["reconciliation_audit"]["status"] == "CONFLICT_PRESERVED"
    db.close()


def test_ambiguous_transfer_provenance_and_wildcard_gw_are_preserved_without_discarding():
    # Case A: Missing explicit draft baseline -> ambiguous GW provenance for legacy transfers
    db = _make_isolated_db()
    _seed_reconciliation_world(
        db,
        draft_order=LOCAL_DRAFT_ORDER,
        draft_fts=0,
        draft_bank=3,
        transfer_history_payload=_legacy_gw17_to_gw18_transfer_history(),
        explicit_draft_payload=None,  # No baseline to prove which GW legacy transfers belong to!
    )
    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=_official_gw18_picks_payload()),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=_official_gw18_fin_state()),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=_official_gw18_transfers()),
        patch.object(FPLHistoryService, "get_used_chips_history", return_value={}),
    ):
        mgr = UserSquadManager(db)
        res = mgr.sync_from_confirmed_fpl(entry_id=900001, force_overwrite_draft=False)

    assert res["transfer_reconciliation"]["status"] == "CONFLICT_PRESERVED"
    assert res["free_transfers"] == 0
    assert len(mgr._load_draft_transfer_history()["transfers"]) == 2
    db.close()

    # Case B: Wildcard played in GW18 -> ambiguous transfer log, preserve draft history
    db2 = _make_isolated_db()
    _seed_reconciliation_world(
        db2,
        draft_order=LOCAL_DRAFT_ORDER,
        draft_fts=0,
        draft_bank=3,
        transfer_history_payload=_legacy_gw17_to_gw18_transfer_history(),
        explicit_draft_payload=_legacy_gw17_explicit_draft(),
    )
    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=_official_gw18_picks_payload()),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=_official_gw18_fin_state()),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=_official_gw18_transfers()),
        patch.object(FPLHistoryService, "get_used_chips_history", return_value={"wildcard": [18]}),
    ):
        mgr2 = UserSquadManager(db2)
        res2 = mgr2.sync_from_confirmed_fpl(entry_id=900001, force_overwrite_draft=False)

    assert res2["transfer_reconciliation"]["status"] == "CONFLICT_PRESERVED"
    assert "Wildcard" in (res2["transfer_reconciliation"]["conflict_reason"] or "")
    assert res2["free_transfers"] == 0
    assert len(mgr2._load_draft_transfer_history()["transfers"]) == 2
    db2.close()
