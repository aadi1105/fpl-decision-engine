import json
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import pytest
from sqlalchemy import text

from backend.database import SessionLocal, engine, ensure_schema_and_deduplicate
from backend.models import (
    Player,
    Team,
    Gameweek,
    Fixture,
    GameweekTeamSnapshot,
    PlayerProjection,
    UserSquad,
)
from backend.services.fpl_history_service import FPLHistoryService, _HISTORY_CACHE
from backend.decision.decision_engine import DecisionStateEngine, DecisionAction, ActionType
from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
from backend.user.user_squad import UserSquadManager


ENTRY_ID = 100001

GW10_OFFICIAL_PICKS = [
    {"element": 1, "position": 1, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 334, "position": 2, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 31, "position": 3, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 8, "position": 4, "multiplier": 1, "is_captain": False, "is_vice_captain": True},
    {"element": 566, "position": 5, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 427, "position": 6, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 154, "position": 7, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 40, "position": 8, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 249, "position": 9, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 411, "position": 10, "multiplier": 2, "is_captain": True, "is_vice_captain": False},
    {"element": 166, "position": 11, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
    {"element": 109, "position": 12, "multiplier": 0, "is_captain": False, "is_vice_captain": False},
    {"element": 124, "position": 13, "multiplier": 0, "is_captain": False, "is_vice_captain": False},
    {"element": 268, "position": 14, "multiplier": 0, "is_captain": False, "is_vice_captain": False},
    {"element": 304, "position": 15, "multiplier": 0, "is_captain": False, "is_vice_captain": False},
]


@pytest.fixture(scope="module", autouse=True)
def restore_gw7_state_after_module():
    from conftest import _restore_golden_state
    _restore_golden_state()
    yield
    engine.dispose()
    _restore_golden_state()
    ensure_schema_and_deduplicate(engine)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _build_gw10_history_payload():
    return {
        "current": [
            {"event": 1, "points": 54, "total_points": 54, "overall_rank": 3208418, "points_on_bench": 20, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 2, "points": 141, "total_points": 195, "overall_rank": 22851, "points_on_bench": 0, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1003},
            {"event": 3, "points": 48, "total_points": 243, "overall_rank": 62776, "points_on_bench": 14, "event_transfers": 1, "event_transfers_cost": 0, "bank": 4, "value": 1007},
            {"event": 4, "points": 80, "total_points": 323, "overall_rank": 129877, "points_on_bench": 18, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1008},
            {"event": 5, "points": 42, "total_points": 365, "overall_rank": 273018, "points_on_bench": 16, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1011},
            {"event": 6, "points": 73, "total_points": 438, "overall_rank": 241342, "points_on_bench": 18, "event_transfers": 3, "event_transfers_cost": 0, "bank": 0, "value": 1014},
            {"event": 7, "points": 68, "total_points": 506, "overall_rank": 287427, "points_on_bench": 11, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1020},
            {"event": 8, "points": 60, "total_points": 566, "overall_rank": 210000, "points_on_bench": 5, "event_transfers": 2, "event_transfers_cost": 0, "bank": 9, "value": 1024},
            {"event": 9, "points": 59, "total_points": 625, "overall_rank": 195000, "points_on_bench": 4, "event_transfers": 1, "event_transfers_cost": 0, "bank": 11, "value": 1028},
            # Stale matchday-batched GW10 official entry_history (16 pts / 641 total)
            {"event": 10, "points": 16, "total_points": 641, "overall_rank": 229955, "points_on_bench": 0, "event_transfers": 1, "event_transfers_cost": 0, "bank": 13, "value": 1030},
        ],
        "chips": [
            {"event": 2, "name": "bboost"},
            {"event": 3, "name": "3xc"},
            {"event": 4, "name": "wildcard"},
        ],
    }


def _build_gw10_live_elements():
    """
    5 starters finished: Raya (6), Muharemović (10), Konsa (8), Calafiori (6), Barry (16) -> sum = 46.
    1 bench player finished: King (3) -> bench_points = 3.
    Remaining 9 players (including captain Haaland) in unstarted fixtures -> 0 mins, 0 pts.
    """
    scored = {
        1: {"total_points": 6, "minutes": 90, "played": True},
        334: {"total_points": 10, "minutes": 90, "played": True},
        31: {"total_points": 8, "minutes": 90, "played": True},
        8: {"total_points": 6, "minutes": 90, "played": True},
        249: {"total_points": 16, "minutes": 90, "played": True},
        268: {"total_points": 3, "minutes": 90, "played": True},
    }
    live_map = {}
    for pk in GW10_OFFICIAL_PICKS:
        pid = pk["element"]
        info = scored.get(pid, {"total_points": 0, "minutes": 0, "played": False})
        live_map[pid] = {
            "total_points": info["total_points"],
            "minutes": info["minutes"],
            "goals_scored": 0,
            "assists": 0,
            "clean_sheets": 0,
            "bonus": 0,
            "bps": 0,
            "played": info["played"],
        }
    return live_map


def _configure_gw10_live_state_in_db(db_session):
    """
    Temporarily set GW1-9 finished=True, GW10 is_current=True & finished=False, GW11 is_next=True,
    and configure GW10 fixtures so finished starters' teams have FINISHED fixtures and unstarted
    starters' teams have NOT_STARTED fixtures.
    """
    players_map = {p.id: p for p in db_session.query(Player).all()}
    finished_pids = {1, 334, 31, 8, 249, 268}
    finished_teams = {players_map[pid].team_id for pid in finished_pids if pid in players_map}

    for g in db_session.query(Gameweek).all():
        if g.id <= 9:
            g.finished = True
            g.is_current = False
            g.is_next = False
        elif g.id == 10:
            g.finished = False
            g.is_current = True
            g.is_next = False
        elif g.id == 11:
            g.finished = False
            g.is_current = False
            g.is_next = True
        else:
            g.finished = False
            g.is_current = False
            g.is_next = False

    gw10_fixtures = db_session.query(Fixture).filter(Fixture.event_id == 10).all()
    for fx in gw10_fixtures:
        if fx.team_h_id in finished_teams or fx.team_a_id in finished_teams:
            fx.started = True
            fx.finished = True
            fx.finished_provisional = True
            fx.minutes = 90
            fx.team_h_score = 2
            fx.team_a_score = 0
        else:
            fx.started = False
            fx.finished = False
            fx.finished_provisional = False
            fx.minutes = 0
            fx.team_h_score = None
            fx.team_a_score = None
            if fx.kickoff_time is None:
                fx.kickoff_time = datetime(2026, 11, 8, 16, 30, tzinfo=timezone.utc)

    db_session.flush()


# ==============================================================================
# 1. P0 — LIVE SCOREBOARD, SEASON TOTAL, & SNAPSHOT DEDUPLICATION TESTS
# ==============================================================================

def test_p0_live_scoreboard_and_season_total_gw10(db_session):
    """
    Regression Test 1:
    - Live GW uses live-calculated element totals rather than stale entry_history.points.
    - Live season total equals previous completed GW official total + live GW score.
    - Raw official entry_history values are preserved separately.
    - Bench points are excluded from net_gw_score when Bench Boost is not active.
    - Historical completed snapshots are never overwritten with derived live values.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base
    from backend.ingestion.season_state import SeasonStateManager
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database, SYNTHETIC_ENTRY_ID

    iso_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(bind=iso_engine)
    iso_db = IsoSession()
    try:
        seed_synthetic_fpl_database(iso_db, run_projections=False)

        completed_snaps = (
            iso_db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID,
                GameweekTeamSnapshot.is_final == True,
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        )
        assert len(completed_snaps) >= 2
        prev_gw = completed_snaps[-1].gameweek_id
        prev_total_points = completed_snaps[-1].overall_points
        prev_gw_score_before = completed_snaps[-1].net_gw_score
        live_gw = prev_gw + 1

        # Configure live_gw as active LIVE via authoritative Gameweek metadata
        now = datetime.utcnow()
        for g in iso_db.query(Gameweek).all():
            if g.id <= prev_gw:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == live_gw:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=3)
            elif g.id == live_gw + 1:
                g.finished = False
                g.is_current = False
                g.is_next = True
                g.deadline_time = now + timedelta(days=5)
            else:
                g.finished = False
                g.is_current = False
                g.is_next = False
        iso_db.flush()

        s_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        assert s_state.active_gameweek == live_gw
        assert s_state.next_actionable_gameweek == live_gw + 1

        # Select 15 synthetic players (2 GKP, 5 DEF, 5 MID, 3 FWD) with disjoint fixtures for finished vs unstarted roles
        gw_fixtures = iso_db.query(Fixture).filter(Fixture.event_id == live_gw).order_by(Fixture.id.asc()).all()
        team_to_fx = {}
        for fx in gw_fixtures:
            team_to_fx[fx.team_h_id] = fx
            team_to_fx[fx.team_a_id] = fx

        all_players = iso_db.query(Player).filter(Player.status == "a").order_by(Player.id.asc()).all()
        gkps = [p for p in all_players if p.element_type == "GKP"]
        defs = [p for p in all_players if p.element_type == "DEF"]
        mids = [p for p in all_players if p.element_type == "MID"]
        fwds = [p for p in all_players if p.element_type == "FWD"]
        starters = [gkps[0]] + defs[:4] + mids[:4] + fwds[:2]
        bench = [gkps[1], defs[4], mids[4], fwds[2]]
        squad_15 = starters + bench
        assert len({p.id for p in squad_15}) == 15

        # Pick 5 finished starters + 1 finished bench player on a set of finished fixtures,
        # ensuring the captain (starters[-1]) and other unstarted players are NOT on those finished fixtures.
        cap_player = starters[-1]
        cap_fx_id = team_to_fx[cap_player.team_id].id
        finished_starters = [p for p in starters if p.id != cap_player.id and team_to_fx[p.team_id].id != cap_fx_id][:5]
        finished_bench = next(p for p in bench if team_to_fx[p.team_id].id != cap_fx_id)
        assert len(finished_starters) == 5

        finished_fx_ids = {team_to_fx[p.team_id].id for p in finished_starters + [finished_bench]}
        for fx in gw_fixtures:
            if fx.id in finished_fx_ids:
                fx.started = True
                fx.finished = True
                fx.finished_provisional = True
                fx.minutes = 90
                fx.team_h_score = 2
                fx.team_a_score = 0
            else:
                fx.started = False
                fx.finished = False
                fx.finished_provisional = False
                fx.minutes = 0
                fx.team_h_score = None
                fx.team_a_score = None
                fx.kickoff_time = now + timedelta(hours=3)
        iso_db.flush()

        starter_scores = [6, 10, 8, 6, 16]
        bench_score = 3
        expected_live_xi = sum(starter_scores)
        expected_live_bench = bench_score
        expected_season_total = prev_total_points + expected_live_xi
        stale_entry_pts = 16
        stale_entry_total = prev_total_points + stale_entry_pts

        scored_map = {p.id: pts for p, pts in zip(finished_starters, starter_scores)}
        scored_map[finished_bench.id] = bench_score

        official_picks = []
        live_map = {}
        for pos_idx, p in enumerate(squad_15, start=1):
            is_st = pos_idx <= 11
            is_cap = (p.id == cap_player.id)
            is_vc = (p.id == finished_starters[0].id)
            official_picks.append({
                "element": p.id,
                "position": pos_idx,
                "multiplier": 2 if is_cap else (1 if is_st else 0),
                "is_captain": is_cap,
                "is_vice_captain": is_vc,
            })
            if p.id in scored_map:
                live_map[p.id] = {"total_points": scored_map[p.id], "minutes": 90, "played": True}
            else:
                live_map[p.id] = {"total_points": 0, "minutes": 0, "played": False}

        hist_current = [
            {
                "event": s.gameweek_id,
                "points": s.net_gw_score,
                "total_points": s.overall_points,
                "overall_rank": s.overall_rank,
                "points_on_bench": s.bench_points,
                "event_transfers": s.transfers_count,
                "event_transfers_cost": s.points_cost,
                "bank": s.bank,
                "value": s.team_value,
            }
            for s in completed_snaps
        ]
        hist_current.append({
            "event": live_gw,
            "points": stale_entry_pts,
            "total_points": stale_entry_total,
            "overall_rank": 229955,
            "points_on_bench": 0,
            "event_transfers": 1,
            "event_transfers_cost": 0,
            "bank": 13,
            "value": 1030,
        })
        hist_payload = {
            "current": hist_current,
            "chips": [
                {"event": s.gameweek_id, "name": s.active_chip}
                for s in completed_snaps
                if s.active_chip and s.active_chip != "none"
            ],
        }
        picks_payload = {
            "active_chip": None,
            "automatic_subs": [],
            "entry_history": hist_current[-1],
            "picks": official_picks,
        }

        service = FPLHistoryService(iso_db)
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_payload),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", side_effect=lambda eid, gw: picks_payload if gw == live_gw else None),
            patch.object(FPLHistoryService, "fetch_fpl_live_elements", side_effect=lambda gw: live_map if gw == live_gw else {}),
        ):
            snap_live = service.get_gameweek_snapshot(live_gw, fpl_entry_id=SYNTHETIC_ENTRY_ID)
            assert snap_live["is_live"] is True
            assert snap_live["starting_xi_points"] == expected_live_xi
            assert snap_live["bench_points"] == expected_live_bench
            assert snap_live["points_cost"] == 0
            assert snap_live["net_gw_score"] == expected_live_xi
            assert snap_live["overall_points"] == expected_season_total
            assert snap_live["official_entry_history_points"] == stale_entry_pts
            assert snap_live["official_entry_history_total_points"] == stale_entry_total

            # Verify reconcile_historical_snapshots persists exact live totals without duplicate rows
            service.reconcile_historical_snapshots(target_entry_id=SYNTHETIC_ENTRY_ID, include_live=True)
            db_live_rows = (
                iso_db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.gameweek_id == live_gw,
                    GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID,
                )
                .all()
            )
            assert len(db_live_rows) == 1
            assert db_live_rows[0].net_gw_score == expected_live_xi
            assert db_live_rows[0].overall_points == expected_season_total

            # Verify get_season_history reports live GW score & season total accurately
            season_hist = service.get_season_history(fpl_entry_id=SYNTHETIC_ENTRY_ID)
            live_row = next(r for r in season_hist["history_rows"] if r["gw"] == live_gw)
            assert live_row["status"] == "LIVE"
            assert live_row["net_gw_score"] == expected_live_xi
            assert live_row["overall_points"] == expected_season_total
            assert live_row["official_entry_history_points"] == stale_entry_pts
            assert live_row["official_entry_history_total_points"] == stale_entry_total
            assert season_hist["summary_metrics"]["total_points"] == expected_season_total

        # Confirm previous completed snapshot was never mutated
        prev_snap_after = (
            iso_db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.gameweek_id == prev_gw,
                GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID,
            )
            .first()
        )
        assert prev_snap_after is not None
        assert prev_snap_after.net_gw_score == prev_gw_score_before
        assert prev_snap_after.overall_points == prev_total_points
    finally:
        iso_db.close()
        iso_engine.dispose()


def test_p0_snapshot_uniqueness_constraint_enforced(db_session):
    """
    Verify uix_entry_gw_snapshot unique index exists and prevents duplicate (fpl_entry_id, gameweek_id) rows.
    """
    ensure_schema_and_deduplicate(engine)
    idx_rows = db_session.execute(
        text("PRAGMA index_list(gameweek_team_snapshots);")
    ).fetchall()
    idx_names = {r[1] for r in idx_rows}
    assert "uix_entry_gw_snapshot" in idx_names


# ==============================================================================
# 2. P1 — FIXTURE-STATE DISPLAY & PLAYER CARD RENDERING TESTS
# ==============================================================================

def test_p1_fixture_state_distinguishes_not_started_live_finished_postponed_blank(db_session):
    """
    Regression Test 2:
    - Unstarted, postponed, and blank players in a live GW have actual_pts = None.
    - Finished and live players retain integer actual_pts, including genuine zeroes (0).
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base
    from backend.ingestion.season_state import SeasonStateManager
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database, SYNTHETIC_ENTRY_ID

    iso_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(bind=iso_engine)
    iso_db = IsoSession()
    try:
        seed_synthetic_fpl_database(iso_db, run_projections=False)
        base_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        prev_gw = base_state.last_completed_gameweek
        live_gw = prev_gw + 1

        now = datetime.utcnow()
        for g in iso_db.query(Gameweek).all():
            if g.id <= prev_gw:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == live_gw:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=3)
            elif g.id == live_gw + 1:
                g.finished = False
                g.is_current = False
                g.is_next = True
            else:
                g.finished = False
                g.is_current = False
                g.is_next = False
        iso_db.flush()

        s_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        assert s_state.active_gameweek == live_gw

        gw_fixtures = iso_db.query(Fixture).filter(Fixture.event_id == live_gw).order_by(Fixture.id.asc()).all()
        assert len(gw_fixtures) >= 6
        team_to_fx = {}
        for fx in gw_fixtures:
            team_to_fx[fx.team_h_id] = fx
            team_to_fx[fx.team_a_id] = fx

        all_players = iso_db.query(Player).filter(Player.status == "a").order_by(Player.id.asc()).all()
        # Pick 6 players from 6 strictly disjoint live_gw fixtures
        role_players = []
        used_fx_ids = set()
        for p in all_players:
            fx = team_to_fx.get(p.team_id)
            if fx and fx.id not in used_fx_ids:
                role_players.append(p)
                used_fx_ids.add(fx.id)
            if len(role_players) == 6:
                break
        assert len(role_players) == 6

        p_not_started, p_postponed, p_blank, p_live_zero, p_fin_zero, p_fin_scored = role_players
        # Fill out a 15-player squad
        role_ids = {p.id for p in role_players}
        extra_players = [p for p in all_players if p.id not in role_ids][:9]
        squad_15 = role_players + extra_players

        # Configure the 6 disjoint fixtures to the exact 6 fixture states
        fx_not_started = team_to_fx[p_not_started.team_id]
        fx_not_started.started = False
        fx_not_started.finished = False
        fx_not_started.finished_provisional = False
        fx_not_started.minutes = 0
        fx_not_started.team_h_score = None
        fx_not_started.team_a_score = None
        fx_not_started.kickoff_time = now + timedelta(hours=4)

        fx_postponed = team_to_fx[p_postponed.team_id]
        fx_postponed.started = False
        fx_postponed.finished = False
        fx_postponed.finished_provisional = False
        fx_postponed.minutes = 0
        fx_postponed.team_h_score = None
        fx_postponed.team_a_score = None
        fx_postponed.kickoff_time = None

        fx_blank = team_to_fx[p_blank.team_id]
        fx_blank.event_id = None

        fx_live = team_to_fx[p_live_zero.team_id]
        fx_live.started = True
        fx_live.finished = False
        fx_live.finished_provisional = False
        fx_live.minutes = 35
        fx_live.team_h_score = 0
        fx_live.team_a_score = 0

        for fx_fin in (team_to_fx[p_fin_zero.team_id], team_to_fx[p_fin_scored.team_id]):
            fx_fin.started = True
            fx_fin.finished = True
            fx_fin.finished_provisional = True
            fx_fin.minutes = 90
            fx_fin.team_h_score = 1
            fx_fin.team_a_score = 0

        iso_db.flush()

        live_map = {
            p.id: {"total_points": 0, "minutes": 0, "played": False}
            for p in squad_15
        }
        live_map[p_live_zero.id] = {"total_points": 0, "minutes": 35, "played": True}
        live_map[p_fin_zero.id] = {"total_points": 0, "minutes": 90, "played": True}
        live_map[p_fin_scored.id] = {"total_points": 6, "minutes": 90, "played": True}

        official_picks = [
            {
                "element": p.id,
                "position": idx,
                "multiplier": 2 if idx == 1 else (1 if idx <= 11 else 0),
                "is_captain": (idx == 1),
                "is_vice_captain": (idx == 2),
            }
            for idx, p in enumerate(squad_15, start=1)
        ]
        hist_payload = {
            "current": [
                {"event": live_gw, "points": 6, "total_points": 512, "overall_rank": 200000, "bank": 0, "value": 1000, "event_transfers": 0, "event_transfers_cost": 0, "points_on_bench": 0}
            ],
            "chips": [],
        }
        picks_payload = {
            "active_chip": None,
            "automatic_subs": [],
            "entry_history": hist_payload["current"][-1],
            "picks": official_picks,
        }

        service = FPLHistoryService(iso_db)
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_payload),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_payload),
            patch.object(FPLHistoryService, "fetch_fpl_live_elements", return_value=live_map),
        ):
            snap_live = service.get_gameweek_snapshot(live_gw, fpl_entry_id=SYNTHETIC_ENTRY_ID)
            by_id = {p["id"]: p for p in snap_live["picks"]}

            assert by_id[p_not_started.id]["fixture_status"] == "NOT_STARTED"
            assert by_id[p_not_started.id]["actual_pts"] is None

            assert by_id[p_postponed.id]["fixture_status"] == "POSTPONED"
            assert by_id[p_postponed.id]["actual_pts"] is None

            assert by_id[p_blank.id]["fixture_status"] == "BLANK"
            assert by_id[p_blank.id]["actual_pts"] is None

            assert by_id[p_live_zero.id]["fixture_status"] == "LIVE"
            assert by_id[p_live_zero.id]["actual_pts"] == 0
            assert by_id[p_live_zero.id]["actual_pts"] is not None

            assert by_id[p_fin_zero.id]["fixture_status"] == "FINISHED"
            assert by_id[p_fin_zero.id]["actual_pts"] == 0
            assert by_id[p_fin_zero.id]["actual_pts"] is not None

            assert by_id[p_fin_scored.id]["fixture_status"] == "FINISHED"
            assert by_id[p_fin_scored.id]["actual_pts"] == 6
    finally:
        iso_db.close()
        iso_engine.dispose()


def test_p1_auto_subs_bench_boost_and_dgw_scoring(db_session):
    """
    Coverage for:
    1. Automatic substitutions (starter with 0 mins subbed out, bench player subbed in -> effective_multiplier = 1,
       counted in starting_xi_points and excluded from bench_points).
    2. Vice-captain takeover when Captain plays 0 mins in a finished fixture.
    3. Bench Boost chip (includes all 4 bench players in calculated_gw_score).
    4. Double Gameweek (DGW) player aggregating points across 2 distinct fixtures.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base
    from backend.ingestion.season_state import SeasonStateManager
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database, SYNTHETIC_ENTRY_ID

    iso_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(bind=iso_engine)
    iso_db = IsoSession()
    try:
        seed_synthetic_fpl_database(iso_db, run_projections=False)
        base_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        prev_gw = base_state.last_completed_gameweek
        live_gw = prev_gw + 1

        prev_snaps_before = [
            (s.gameweek_id, s.net_gw_score, s.overall_points, s.picks_json)
            for s in iso_db.query(GameweekTeamSnapshot)
            .filter(GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID, GameweekTeamSnapshot.is_final == True)
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        ]

        now = datetime.utcnow()
        for g in iso_db.query(Gameweek).all():
            if g.id <= prev_gw:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == live_gw:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=3)
            elif g.id == live_gw + 1:
                g.finished = False
                g.is_current = False
                g.is_next = True
            else:
                g.finished = False
                g.is_current = False
                g.is_next = False
        iso_db.flush()

        assert SeasonStateManager(iso_db).get_season_state(auto_sync=False).active_gameweek == live_gw

        gw_fixtures = iso_db.query(Fixture).filter(Fixture.event_id == live_gw).order_by(Fixture.id.asc()).all()
        team_to_fx = {}
        for fx in gw_fixtures:
            team_to_fx[fx.team_h_id] = fx
            team_to_fx[fx.team_a_id] = fx

        all_players = iso_db.query(Player).filter(Player.status == "a").order_by(Player.id.asc()).all()
        gkps = [p for p in all_players if p.element_type == "GKP"]
        defs = [p for p in all_players if p.element_type == "DEF"]
        mids = [p for p in all_players if p.element_type == "MID"]
        fwds = [p for p in all_players if p.element_type == "FWD"]

        # Select roles on distinct teams so DGW extra fixture never collides with other roles
        p_dgw = gkps[0]
        p_vc = next(p for p in defs if p.team_id != p_dgw.team_id)
        p_cap = next(p for p in fwds if p.team_id not in {p_dgw.team_id, p_vc.team_id})
        used_ids = {p_dgw.id, p_vc.id, p_cap.id}

        other_defs = [p for p in defs if p.id not in used_ids][:4]
        other_mids = [p for p in mids if p.id not in used_ids][:5]
        other_fwds = [p for p in fwds if p.id not in used_ids][:2]
        bench_gkp = gkps[1]

        # 11 starters: 1 GKP (p_dgw), 4 DEF (p_vc + 3), 4 MID, 2 FWD (p_cap + 1)
        starters = [p_dgw, p_vc] + other_defs[:3] + other_mids[:4] + [other_fwds[0], p_cap]
        # 4 bench: bench_gkp, p_bench_sub (MID), p_bench_other (DEF), other_fwds[1]
        p_bench_sub = other_mids[4]
        p_bench_other = other_defs[3]
        bench = [bench_gkp, p_bench_sub, p_bench_other, other_fwds[1]]
        squad_15 = starters + bench
        assert len({p.id for p in squad_15}) == 15

        # Mark all existing live_gw fixtures as FINISHED for deterministic evaluation
        for fx in gw_fixtures:
            fx.started = True
            fx.finished = True
            fx.finished_provisional = True
            fx.minutes = 90
            fx.team_h_score = 1
            fx.team_a_score = 1

        # Add a genuinely distinct 2nd LIVE fixture in live_gw for p_dgw's club against an unowned club
        dgw_fx1 = team_to_fx[p_dgw.team_id]
        squad_team_ids = {p.team_id for p in squad_15}
        dgw_opp_team_id = next(
            (t.id for t in iso_db.query(Team).order_by(Team.id.desc()).all() if t.id not in squad_team_ids),
            next(t.id for t in iso_db.query(Team).order_by(Team.id.desc()).all() if t.id != p_dgw.team_id),
        )
        extra_fx = Fixture(
            id=9910,
            event_id=live_gw,
            team_h_id=p_dgw.team_id,
            team_a_id=dgw_opp_team_id,
            started=True,
            finished=False,
            finished_provisional=False,
            minutes=60,
            team_h_score=1,
            team_a_score=0,
        )
        iso_db.add(extra_fx)
        iso_db.flush()

        # Assign controlled live points:
        # - p_dgw: 6 (fx1) + 7 (extra_fx) = 13 pts across 2 fixtures
        # - p_vc: 6 pts (takes over captaincy -> 12 pts, captain_bonus=6)
        # - 3 other scoring starters: 10, 8, 16 pts
        # - p_cap: 0 mins, 0 pts (auto-subbed out)
        # - p_bench_sub: 3 pts (auto-subbed in)
        # - p_bench_other: 5 pts (stays on bench)
        scoring_starters = [p for p in starters if p.id not in {p_dgw.id, p_vc.id, p_cap.id}][:3]
        live_map = {p.id: {"total_points": 0, "minutes": 90, "played": True} for p in squad_15}
        live_map[p_dgw.id] = {
            "total_points": 13,
            "minutes": 150,
            "played": True,
            "fixture_points": {dgw_fx1.id: 6, extra_fx.id: 7},
        }
        live_map[p_vc.id] = {"total_points": 6, "minutes": 90, "played": True}
        live_map[p_cap.id] = {"total_points": 0, "minutes": 0, "played": False}
        for p, pts in zip(scoring_starters, (10, 8, 16)):
            live_map[p.id] = {"total_points": pts, "minutes": 90, "played": True}
        live_map[p_bench_sub.id] = {"total_points": 3, "minutes": 90, "played": True}
        live_map[p_bench_other.id] = {"total_points": 5, "minutes": 90, "played": True}

        official_picks = [
            {
                "element": p.id,
                "position": idx,
                "multiplier": 2 if p.id == p_cap.id else (1 if idx <= 11 else 0),
                "is_captain": (p.id == p_cap.id),
                "is_vice_captain": (p.id == p_vc.id),
            }
            for idx, p in enumerate(squad_15, start=1)
        ]
        hist_payload = {
            "current": [
                {"event": live_gw, "points": 16, "total_points": 522, "overall_rank": 200000, "bank": 0, "value": 1010, "event_transfers": 0, "event_transfers_cost": 0, "points_on_bench": 0}
            ],
            "chips": [],
        }
        picks_auto_sub = {
            "active_chip": None,
            "automatic_subs": [{"event": live_gw, "element_in": p_bench_sub.id, "element_out": p_cap.id}],
            "entry_history": hist_payload["current"][-1],
            "picks": official_picks,
        }

        service = FPLHistoryService(iso_db)
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_payload),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_auto_sub),
            patch.object(FPLHistoryService, "fetch_fpl_live_elements", return_value=live_map),
        ):
            snap_sub = service.get_gameweek_snapshot(live_gw, fpl_entry_id=SYNTHETIC_ENTRY_ID)
            by_id = {p["id"]: p for p in snap_sub["picks"]}

            # 1. DGW aggregation check across 2 distinct fixtures (1 FINISHED + 1 LIVE -> aggregate LIVE)
            assert by_id[p_dgw.id]["fixtures_count"] == 2
            assert by_id[p_dgw.id]["fixture_status"] == "LIVE"
            assert by_id[p_dgw.id]["actual_pts"] == 13

            # 2. Auto-sub check
            assert by_id[p_cap.id]["effective_starter"] is False
            assert by_id[p_cap.id]["effective_multiplier"] == 0
            assert by_id[p_bench_sub.id]["effective_starter"] is True
            assert by_id[p_bench_sub.id]["effective_multiplier"] == 1

            # 3. VC takeover check
            assert snap_sub["vc_took_over"] is True
            assert by_id[p_vc.id]["effective_multiplier"] == 2
            assert snap_sub["captain_bonus"] == 6

            # Starting XI = 13 (DGW) + 12 (VC 2x) + 10 + 8 + 16 + 3 (subbed in) = 62; Bench = 5
            assert snap_sub["starting_xi_points"] == 62
            assert snap_sub["bench_points"] == 5
            assert snap_sub["net_gw_score"] == 62

            # 4. Bench Boost chip includes all 4 bench players (59 starters + 8 bench = 67)
            picks_bb = dict(picks_auto_sub, active_chip="bboost", automatic_subs=[])
            with patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_bb):
                snap_bb = service.get_gameweek_snapshot(live_gw, fpl_entry_id=SYNTHETIC_ENTRY_ID)
                assert snap_bb["active_chip"] == "benchboost"
                assert snap_bb["starting_xi_points"] == 59
                assert snap_bb["bench_points"] == 8
                assert snap_bb["net_gw_score"] == snap_bb["starting_xi_points"] + snap_bb["bench_points"] == 67

        # 5. Historical completed snapshots remain untouched by autosubs or chip effects
        prev_snaps_after = [
            (s.gameweek_id, s.net_gw_score, s.overall_points, s.picks_json)
            for s in iso_db.query(GameweekTeamSnapshot)
            .filter(GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID, GameweekTeamSnapshot.is_final == True)
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        ]
        assert prev_snaps_after == prev_snaps_before
    finally:
        iso_db.close()
        iso_engine.dispose()


# ==============================================================================
# 3. P0 — ROLL VS TRANSFER, SELLING PRICE, HORIZON, & FT OPTION VALUE TESTS
# ==============================================================================

def test_p0_roll_vs_transfer_clamping_selling_price_single_build_and_grounding(db_session):
    """
    Regression Test 3:
    - Clamps stale/live target_gw dynamically to next_actionable_gameweek from SeasonStateManager.
    - Uses derived FPL selling_price (after 50% profit sell-on rule) instead of now_cost.
    - Builds DecisionState only once per Roll vs Transfer evaluation.
    - Grounds recommendations in the official confirmed squad unless use_draft=True is explicitly passed.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base
    from backend.ingestion.season_state import SeasonStateManager
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database, SYNTHETIC_ENTRY_ID

    iso_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(bind=iso_engine)
    iso_db = IsoSession()
    try:
        seed_synthetic_fpl_database(iso_db, run_projections=True)
        base_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        prev_gw = base_state.last_completed_gameweek
        live_gw = prev_gw + 1
        actionable_gw = live_gw + 1

        now = datetime.utcnow()
        for g in iso_db.query(Gameweek).all():
            if g.id <= prev_gw:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == live_gw:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=3)
            elif g.id == actionable_gw:
                g.finished = False
                g.is_current = False
                g.is_next = True
                g.deadline_time = now + timedelta(days=5)
            else:
                g.finished = False
                g.is_current = False
                g.is_next = False
        iso_db.flush()

        s_state = SeasonStateManager(iso_db).get_season_state(auto_sync=False)
        assert s_state.active_gameweek == live_gw
        assert s_state.next_actionable_gameweek == actionable_gw

        all_players = iso_db.query(Player).filter(Player.status == "a").order_by(Player.id.asc()).all()
        players_map = {p.id: p for p in iso_db.query(Player).all()}
        gkps = [p for p in all_players if p.element_type == "GKP"]
        defs = [p for p in all_players if p.element_type == "DEF"]
        mids = [p for p in all_players if p.element_type == "MID"]
        fwds = [p for p in all_players if p.element_type == "FWD"]
        assert len(gkps) >= 3 and len(defs) >= 5 and len(mids) >= 5 and len(fwds) >= 4

        official_gkp = gkps[0]
        bench_gkp = gkps[1]
        draft_gkp = gkps[2]
        starters = [official_gkp] + defs[:4] + mids[:4] + fwds[:2]
        bench = [bench_gkp, defs[4], mids[4], fwds[2]]
        official_15 = starters + bench
        cap_id = fwds[0].id
        vc_id = defs[0].id

        live_picks_rich = [
            {
                "id": p.id,
                "web_name": p.web_name,
                "position": p.element_type,
                "team_id": p.team_id,
                "team_name": p.team.short_name if p.team else "",
                "now_cost": p.now_cost,
                "position_order": idx,
                "is_starter": idx <= 11,
                "is_captain": (p.id == cap_id),
                "is_vice_captain": (p.id == vc_id),
                "multiplier": 2 if p.id == cap_id else (1 if idx <= 11 else 0),
                "actual_pts": 0,
            }
            for idx, p in enumerate(official_15, start=1)
        ]
        iso_db.add(
            GameweekTeamSnapshot(
                fpl_entry_id=SYNTHETIC_ENTRY_ID,
                gameweek_id=live_gw,
                picks_json=json.dumps(live_picks_rich),
                starting_xi_ids=json.dumps([p.id for p in starters]),
                bench_ids=json.dumps([p.id for p in bench]),
                captain_id=cap_id,
                vice_captain_id=vc_id,
                bank=13,
                team_value=1030,
                is_final=False,
            )
        )
        iso_db.flush()

        # Mutate local draft UserSquad (swap official_gkp -> draft_gkp and set bank=2)
        draft_ids = [draft_gkp.id if p.id == official_gkp.id else p.id for p in official_15]
        UserSquadManager(iso_db).update_user_squad(
            player_ids=draft_ids,
            bank=2,
            free_transfers=1,
            active_chip=None,
            captain_id=cap_id,
            vice_captain_id=vc_id,
            starter_ids=draft_ids[:11],
        )

        evaluator = RollVsTransferEvaluator(iso_db)

        # 1. Verify clamping stale target_gw=prev_gw to actionable_gw, single build_decision_state call, and official squad grounding
        with patch.object(
            evaluator.state_engine,
            "build_decision_state",
            wraps=evaluator.state_engine.build_decision_state,
        ) as spy_build:
            res = evaluator.evaluate_roll_vs_transfer(
                fpl_entry_id=SYNTHETIC_ENTRY_ID,
                target_gw=prev_gw,
                mode="MEDIUM_TERM",
                use_draft=False,
            )
            assert spy_build.call_count == 1
            assert res["target_gameweek"] == actionable_gw
            assert res["decision_context"]["target_gameweek"] == actionable_gw
            assert res["decision_context"]["squad_source"] == "OFFICIAL_CONFIRMED_SQUAD"
            assert res["decision_context"]["bank"] == 13
            official_ids_in_ctx = {p["id"] for p in res["decision_context"]["current_squad"]}
            assert official_gkp.id in official_ids_in_ctx and draft_gkp.id not in official_ids_in_ctx

        # 2. When use_draft=True is explicitly requested, Local Draft is used and live_gw clamps to actionable_gw
        state_draft = evaluator.state_engine.build_decision_state(
            fpl_entry_id=SYNTHETIC_ENTRY_ID,
            target_gw=live_gw,
            use_draft=True,
        )
        assert state_draft.target_gameweek == actionable_gw
        assert state_draft.squad_source == "LOCAL_DRAFT"
        assert state_draft.bank == 2
        assert draft_gkp.id in state_draft.current_squad_ids

        # 3. Verify 50% profit selling-price rule on transfer affordability and resulting_bank
        state_official = evaluator.state_engine.build_decision_state(
            fpl_entry_id=SYNTHETIC_ENTRY_ID,
            target_gw=actionable_gw,
            use_draft=False,
        )
        owned_fwd = fwds[0]
        purchase_price = owned_fwd.now_cost
        risen_now_cost = purchase_price + 8  # +£0.8m market rise
        expected_selling_price = purchase_price + (risen_now_cost - purchase_price) // 2  # 50% profit rule = +£0.4m
        owned_fwd.now_cost = risen_now_cost
        state_official.selling_prices[owned_fwd.id] = expected_selling_price
        state_official.bank = 0

        team_counts = {}
        for pid in state_official.current_squad_ids:
            t_id = players_map[pid].team_id
            team_counts[t_id] = team_counts.get(t_id, 0) + 1
        legal_teams = [t_id for t_id in {p.team_id for p in players_map.values()} if team_counts.get(t_id, 0) < 3]

        cand_fwd = (
            iso_db.query(Player)
            .filter(
                Player.element_type == "FWD",
                ~Player.id.in_(state_official.current_squad_ids),
                Player.team_id.in_(legal_teams),
            )
            .order_by(Player.id.asc())
            .first()
        )
        assert cand_fwd is not None

        # Price above selling_price (but below risen now_cost) must be rejected
        cand_fwd.now_cost = expected_selling_price + 2
        iso_db.flush()
        hyp_over_sell = evaluator.state_engine.evaluate_hypothetical_action(
            state_official,
            DecisionAction(action_type=ActionType.TRANSFER, player_out_id=owned_fwd.id, player_in_id=cand_fwd.id),
        )
        assert hyp_over_sell.is_legal is False
        assert f"selling price £{expected_selling_price / 10.0:.1f}m" in hyp_over_sell.legality_reason

        # Price £0.2m below selling_price must be legal with resulting_bank = 2 (NOT 6 from risen_now_cost)
        cand_fwd.now_cost = expected_selling_price - 2
        iso_db.flush()
        hyp_legal_sell = evaluator.state_engine.evaluate_hypothetical_action(
            state_official,
            DecisionAction(action_type=ActionType.TRANSFER, player_out_id=owned_fwd.id, player_in_id=cand_fwd.id),
        )
        assert hyp_legal_sell.is_legal is True
        assert hyp_legal_sell.resulting_bank == 2
    finally:
        iso_db.close()
        iso_engine.dispose()


def test_p0_horizon_differentiation_and_ft_option_value(db_session):
    """
    Verify:
    1. NEXT_GW (1-GW horizon [1.0]) and MEDIUM_TERM (4-GW weighted horizon [0.55, 0.20, 0.15, 0.10])
       produce distinct evaluations when single-GW and multi-GW player projections differ.
    2. Free Transfer retention option value (0.50 xP when 1 <= free_transfers < 5) prevents burning a
       free transfer when the top transfer's gain is marginal (e.g. +0.20 xP <= 0.50 xP).
    """
    _configure_gw10_live_state_in_db(db_session)
    evaluator = RollVsTransferEvaluator(db_session)
    base_state = evaluator.state_engine.build_decision_state(fpl_entry_id=ENTRY_ID, target_gw=11, use_draft=True)

    # Pick an owned MID and two unowned candidate MIDs:
    # - cand_short: high in GW11 (8.0 xP), low in GW12-14 (1.0 xP)
    # - cand_med: moderate in GW11 (5.5 xP), high in GW12-14 (9.0 xP)
    players_map = {p.id: p for p in db_session.query(Player).all()}
    owned_mid_id = next(pid for pid in base_state.current_squad_ids if players_map[pid].element_type == "MID")
    p_out = players_map[owned_mid_id]
    sell_p = base_state.selling_prices.get(owned_mid_id, p_out.now_cost)

    unowned_mids = (
        db_session.query(Player)
        .filter(
            Player.element_type == "MID",
            ~Player.id.in_(base_state.current_squad_ids),
            Player.now_cost <= sell_p + base_state.bank,
            Player.status == "a",
        )
        .limit(10)
        .all()
    )
    assert len(unowned_mids) >= 2
    cand_short, cand_med = unowned_mids[0], unowned_mids[1]

    # Set controlled projections for GW11-14
    for gw_id in (11, 12, 13, 14):
        for pid, xp_val in [
            (owned_mid_id, 3.0),
            (cand_short.id, 8.0 if gw_id == 11 else 1.0),
            (cand_med.id, 5.5 if gw_id == 11 else 9.0),
        ]:
            pr = (
                db_session.query(PlayerProjection)
                .filter(
                    PlayerProjection.player_id == pid,
                    PlayerProjection.gameweek_id == gw_id,
                    PlayerProjection.source == "internal",
                )
                .first()
            )
            if not pr:
                pr = PlayerProjection(player_id=pid, gameweek_id=gw_id, source="internal")
                db_session.add(pr)
            pr.expected_points = xp_val
    db_session.flush()

    res_next = evaluator.evaluate_roll_vs_transfer(fpl_entry_id=ENTRY_ID, target_gw=11, mode="NEXT_GW", use_draft=True)
    res_med = evaluator.evaluate_roll_vs_transfer(fpl_entry_id=ENTRY_ID, target_gw=11, mode="MEDIUM_TERM", use_draft=True)

    assert res_next["horizon_gameweeks"] == [11]
    assert res_med["horizon_gameweeks"] == [11, 12, 13, 14]
    assert res_next["roll_baseline"]["net_projected_xp"] != res_med["roll_baseline"]["net_projected_xp"] or (
        res_next["ranked_transfers"][0]["player_in"]["id"] != res_med["ranked_transfers"][0]["player_in"]["id"]
    )

    # Now test FT retention option value: set all unowned players to at most owned_mid + 0.10 xP in GW11 (with 2x captaincy -> +0.20 xP team delta)
    for pr in db_session.query(PlayerProjection).filter(PlayerProjection.gameweek_id == 11).all():
        if pr.player_id in base_state.current_squad_ids:
            pr.expected_points = 5.0
        else:
            pr.expected_points = 5.1  # +0.10 player xP -> +0.20 team xP with captaincy (< 0.50 FT option value)
    db_session.flush()

    res_marginal = evaluator.evaluate_roll_vs_transfer(fpl_entry_id=ENTRY_ID, target_gw=11, mode="NEXT_GW", use_draft=True)
    assert res_marginal["roll_baseline"]["ft_option_value"] == 0.5
    assert res_marginal["ranked_transfers"][0]["delta_vs_roll"] == 0.2
    assert res_marginal["ranked_transfers"][0]["net_gain_after_ft_option"] == -0.3
    assert res_marginal["recommendation"]["recommended_action"] == "ROLL"
    assert "option value of banking your Free Transfer" in res_marginal["recommendation"]["explanation"]


def test_p0_frontend_fetch_and_player_card_fixes():
    """
    Verify active React frontend:
    1. Does not call undefined fetchAPI() and does not hardcode '|| 8' for actionable gameweek.
    2. Checks fixture status and actual_pts in playerCardSemantics before rendering scored points.
    3. Handles rank_is_fresh in SeasonGameweekLog.
    """
    from tests._react_frontend_helpers import read_all_react_sources, read_react_file

    all_src = read_all_react_sources()
    assert "fetchAPI(" not in all_src
    assert "next_actionable_gameweek || 8" not in all_src
    assert "/api/v1/decision/roll-vs-transfer" in read_react_file("src/lib/api/endpoints.ts")

    card_sem = read_react_file("src/lib/squad/playerCardSemantics.ts")
    assert "NOT_STARTED" in card_sem or "POSTPONED" in card_sem or "BLANK" in card_sem
    assert "actual_pts" in card_sem

    gw_log = read_react_file("src/features/my-team/components/SeasonGameweekLog.tsx")
    assert "rank_is_fresh" in gw_log


# ==============================================================================
# 4. SEASON GAMEWEEK LOG — RANK ACCURACY & FUTURE PLACEHOLDER ROW FILTERING
# ==============================================================================

def test_season_gameweek_log_overall_rank_freshness_and_historical_preservation(db_session):
    """
    Verify:
    1. When official /api/entry/{id}/ has a newer rank calculation batch than /api/entry/{id}/history/,
       get_season_history displays the latest available rank and updates the DB snapshot.
    2. Historical completed gameweeks preserve their exact historical overall ranks and are never overwritten
       by the current live GW's rank.
    3. If a completed GW snapshot had a stale overall_rank despite matching net_gw_score,
       get_gameweek_snapshot reconciles and updates db_snap.overall_rank.
    4. If the official API has not provided an updated rank (None/unreachable), the last known
       valid rank is retained and rank_is_fresh is False.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base
    from backend.ingestion.season_state import SeasonStateManager
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database, SYNTHETIC_ENTRY_ID

    iso_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(bind=iso_engine)
    iso_db = IsoSession()
    try:
        seed_synthetic_fpl_database(iso_db, run_projections=False)
        completed_snaps = (
            iso_db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID,
                GameweekTeamSnapshot.is_final == True,
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        )
        assert len(completed_snaps) >= 2
        prev_snap = completed_snaps[-1]
        prev_gw = prev_snap.gameweek_id
        prev_official_rank = prev_snap.overall_rank
        prev_total_points = prev_snap.overall_points
        live_gw = prev_gw + 1

        expected_hist_ranks = {s.gameweek_id: s.overall_rank for s in completed_snaps}

        # Configure live_gw as active LIVE via SeasonStateManager
        now = datetime.utcnow()
        for g in iso_db.query(Gameweek).all():
            if g.id <= prev_gw:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == live_gw:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=3)
            elif g.id == live_gw + 1:
                g.finished = False
                g.is_current = False
                g.is_next = True
            else:
                g.finished = False
                g.is_current = False
                g.is_next = False
        for fx in iso_db.query(Fixture).filter(Fixture.event_id == live_gw).all():
            fx.started = True
            fx.finished = True
            fx.finished_provisional = True
            fx.minutes = 90
        iso_db.flush()
        assert SeasonStateManager(iso_db).get_season_state(auto_sync=False).active_gameweek == live_gw

        # Seed a stale rank (999999) on completed prev_gw and a stale rank (48851) on non-final live_gw snapshot
        prev_snap.overall_rank = 999999
        all_players = iso_db.query(Player).filter(Player.status == "a").order_by(Player.id.asc()).all()
        gkps = [p for p in all_players if p.element_type == "GKP"][:2]
        defs = [p for p in all_players if p.element_type == "DEF"][:5]
        mids = [p for p in all_players if p.element_type == "MID"][:5]
        fwds = [p for p in all_players if p.element_type == "FWD"][:3]
        squad_15 = [gkps[0]] + defs[:4] + mids[:4] + fwds[:2] + [gkps[1], defs[4], mids[4], fwds[2]]

        official_picks = [
            {
                "element": p.id,
                "position": idx,
                "multiplier": 2 if idx == 10 else (1 if idx <= 11 else 0),
                "is_captain": (idx == 10),
                "is_vice_captain": (idx == 2),
            }
            for idx, p in enumerate(squad_15, start=1)
        ]
        live_map = {p.id: {"total_points": 0, "minutes": 90, "played": True} for p in squad_15}
        # Give 5 starters points totaling 46 (4 + 10 + 8 + 6 + 9*2=18 -> 46) and 1 bench player 3 pts
        live_map[squad_15[0].id] = {"total_points": 4, "minutes": 90, "played": True}
        live_map[squad_15[1].id] = {"total_points": 10, "minutes": 90, "played": True}
        live_map[squad_15[2].id] = {"total_points": 8, "minutes": 90, "played": True}
        live_map[squad_15[3].id] = {"total_points": 6, "minutes": 90, "played": True}
        live_map[squad_15[9].id] = {"total_points": 9, "minutes": 90, "played": True}  # Captain 2x = 18
        live_map[squad_15[12].id] = {"total_points": 3, "minutes": 90, "played": True}

        expected_live_score = 46
        expected_live_total = prev_total_points + expected_live_score
        fresh_rank = 126981
        stale_rank = 48851

        iso_db.add(
            GameweekTeamSnapshot(
                fpl_entry_id=SYNTHETIC_ENTRY_ID,
                gameweek_id=live_gw,
                picks_json=prev_snap.picks_json,
                starting_xi_ids=prev_snap.starting_xi_ids,
                bench_ids=prev_snap.bench_ids,
                overall_rank=stale_rank,
                is_final=False,
            )
        )
        iso_db.commit()

        hist_current = [
            {
                "event": s.gameweek_id,
                "points": s.net_gw_score,
                "total_points": s.overall_points,
                "overall_rank": expected_hist_ranks[s.gameweek_id],
                "points_on_bench": s.bench_points,
                "event_transfers": s.transfers_count,
                "event_transfers_cost": s.points_cost,
                "bank": s.bank,
                "value": s.team_value,
            }
            for s in completed_snaps
        ]
        # /history/ lags on earlier batch (stale_rank)
        hist_current.append({
            "event": live_gw,
            "points": 50,
            "total_points": prev_total_points + 50,
            "rank": 197765,
            "overall_rank": stale_rank,
            "bank": 13,
            "value": 1030,
            "event_transfers": 1,
            "event_transfers_cost": 0,
            "points_on_bench": 3,
        })
        hist_payload = {
            "current": hist_current,
            "chips": [
                {"event": s.gameweek_id, "name": s.active_chip}
                for s in completed_snaps
                if s.active_chip and s.active_chip != "none"
            ],
        }
        profile_payload = {
            "id": SYNTHETIC_ENTRY_ID,
            "current_event": live_gw,
            "summary_overall_points": expected_live_total,
            "summary_overall_rank": fresh_rank,
            "summary_event_points": expected_live_score,
            "summary_event_rank": 1328097,
        }
        picks_payload = {
            "active_chip": None,
            "automatic_subs": [],
            "entry_history": hist_current[-1],
            "picks": official_picks,
        }

        service = FPLHistoryService(iso_db)
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=profile_payload),
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_payload),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_payload),
            patch.object(FPLHistoryService, "fetch_fpl_live_elements", return_value=live_map),
        ):
            season_hist = service.get_season_history(fpl_entry_id=SYNTHETIC_ENTRY_ID)

            # 1. Summary and current live GW row display latest rank (not stale_rank)
            assert season_hist["summary_metrics"]["current_rank"] == fresh_rank
            assert season_hist["summary_metrics"]["current_rank_is_fresh"] is True

            rows_by_gw = {r["gw"]: r for r in season_hist["history_rows"]}
            assert rows_by_gw[live_gw]["overall_rank"] == fresh_rank
            assert rows_by_gw[live_gw]["rank_is_fresh"] is True
            assert rows_by_gw[live_gw]["rank_source"] == "OFFICIAL_ENTRY_PROFILE"

            # 2. Historical completed GW ranks preserved & stale prev_gw rank reconciled in DB
            for gw_id, exp_rank in expected_hist_ranks.items():
                assert rows_by_gw[gw_id]["overall_rank"] == exp_rank
                assert rows_by_gw[gw_id]["overall_rank"] != fresh_rank

            iso_db.expire_all()
            prev_after = (
                iso_db.query(GameweekTeamSnapshot)
                .filter(GameweekTeamSnapshot.gameweek_id == prev_gw, GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID)
                .first()
            )
            live_after = (
                iso_db.query(GameweekTeamSnapshot)
                .filter(GameweekTeamSnapshot.gameweek_id == live_gw, GameweekTeamSnapshot.fpl_entry_id == SYNTHETIC_ENTRY_ID)
                .first()
            )
            assert prev_after.overall_rank == prev_official_rank
            assert live_after.overall_rank == fresh_rank

        # 3. Official API returns no updated rank -> retains last known valid rank and marks rank_is_fresh=False
        profile_no_rank = dict(profile_payload, summary_overall_rank=None, summary_event_rank=None)
        hist_no_rank = {"current": list(hist_current[:-1]) + [dict(hist_current[-1], overall_rank=None, rank=None)], "chips": hist_payload["chips"]}
        picks_no_rank = dict(picks_payload, entry_history=hist_no_rank["current"][-1])

        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=profile_no_rank),
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_no_rank),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_no_rank),
            patch.object(FPLHistoryService, "fetch_fpl_live_elements", return_value=live_map),
        ):
            season_hist_fallback = service.get_season_history(fpl_entry_id=SYNTHETIC_ENTRY_ID)
            live_fallback = next(r for r in season_hist_fallback["history_rows"] if r["gw"] == live_gw)
            assert live_fallback["overall_rank"] == fresh_rank
            assert live_fallback["rank_is_fresh"] is False
            assert season_hist_fallback["summary_metrics"]["current_rank"] == fresh_rank
            assert season_hist_fallback["summary_metrics"]["current_rank_is_fresh"] is False
    finally:
        iso_db.close()
        iso_engine.dispose()


def test_season_gameweek_log_removes_future_placeholder_rows_and_adds_next_gw_when_active(db_session):
    """
    Verify:
    1. Future unstarted Gameweeks (GW11-GW38) are not returned in history_rows.
    2. Only completed historical Gameweeks (GW1-GW9) and the current live Gameweek (GW10) are included.
    3. When GW11 becomes active (LIVE), GW11 is automatically added to history_rows while GW12-GW38 remain excluded.
    """
    _configure_gw10_live_state_in_db(db_session)
    service = FPLHistoryService(db_session)

    hist_payload = _build_gw10_history_payload()
    profile_payload = {
        "id": ENTRY_ID,
        "current_event": 10,
        "summary_overall_points": 671,
        "summary_overall_rank": 126981,
    }
    picks_payload = {
        "active_chip": None,
        "automatic_subs": [],
        "entry_history": hist_payload["current"][-1],
        "picks": GW10_OFFICIAL_PICKS,
    }
    live_map = _build_gw10_live_elements()

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=profile_payload),
        patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=hist_payload),
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=picks_payload),
        patch.object(FPLHistoryService, "fetch_fpl_live_elements", return_value=live_map),
    ):
        season_hist = service.get_season_history(fpl_entry_id=ENTRY_ID)
        gws_returned = [r["gw"] for r in season_hist["history_rows"]]
        statuses_returned = [r["status"] for r in season_hist["history_rows"]]

        assert gws_returned == list(range(1, 11))
        assert "UPCOMING" not in statuses_returned
        assert all(gw < 11 for gw in gws_returned)

        # Now transition GW10 -> COMPLETED and GW11 -> LIVE
        now = datetime.utcnow()
        for g in db_session.query(Gameweek).all():
            if g.id <= 10:
                g.finished = True
                g.is_current = False
                g.is_next = False
            elif g.id == 11:
                g.finished = False
                g.is_current = True
                g.is_next = False
                g.deadline_time = now - timedelta(hours=2)
            elif g.id == 12:
                g.finished = False
                g.is_current = False
                g.is_next = True
                g.deadline_time = now + timedelta(days=6)
        db_session.flush()

        season_hist_gw11 = service.get_season_history(fpl_entry_id=ENTRY_ID)
        gws_gw11 = [r["gw"] for r in season_hist_gw11["history_rows"]]
        assert gws_gw11 == list(range(1, 12))
        assert season_hist_gw11["history_rows"][-1]["gw"] == 11
        assert season_hist_gw11["history_rows"][-1]["status"] == "LIVE"
        assert all(r["status"] != "UPCOMING" for r in season_hist_gw11["history_rows"])
