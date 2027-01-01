"""
Focused regression tests for the upcoming-gameweek draft reversion bug in
backend/user/user_squad.py::_is_stale_prior_gw_squad().

Covers:
1. Exact reproduction: GW6 and GW7 share the same 15-player roster and ordering
   with different captain/vice-captain selections; an explicit GW8 draft edit
   matching GW6's captain/VC must survive repeated GET requests across all squad
   endpoints and non-destructive confirmed syncs.
2. Three-way squad separation and historical immutability: confirmed historical
   snapshots (GW6), confirmed current-GW squad (GW7 / official), and editable
   upcoming-GW draft (GW8) remain strictly separated and historical snapshots
   are never mutated.
3. Genuine stale-draft recovery: unedited prior-GW squads (both same-roster
   prior-GW captaincy and pre-transfer prior-GW rosters) still auto-recover to
   the latest confirmed gameweek snapshot.
4. Planning-cycle scoping: an explicit draft marker saved during confirmed GW7
   does not falsely apply after confirmed_gw advances to GW8.
"""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from backend.database import SessionLocal
from backend.ingestion.season_state import SeasonStateManager
from backend.main import app
from backend.models import Gameweek, GameweekTeamSnapshot, SystemSyncState, UserPick
from backend.services.fpl_history_service import FPLHistoryService
from backend.user.user_squad import UserSquadManager


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _snapshot_signature(db, entry_id: int, gw: int):
    snap = (
        db.query(GameweekTeamSnapshot)
        .filter(
            GameweekTeamSnapshot.fpl_entry_id == entry_id,
            GameweekTeamSnapshot.gameweek_id == gw,
        )
        .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
        .first()
    )
    assert snap is not None, f"Missing GameweekTeamSnapshot for entry={entry_id} gw={gw}"
    return (
        snap.picks_json,
        snap.starting_xi_ids,
        snap.bench_ids,
        snap.captain_id,
        snap.vice_captain_id,
        snap.net_gw_score,
        snap.is_final,
    )


def test_explicit_upcoming_draft_survives_repeated_gets_when_matching_prior_gw_captaincy(client, db_session):
    """
    Exact reproduction of the upcoming draft reversion bug:
    - GW6 and GW7 have identical 15-player selections and ordering, differing in captain/VC.
    - User explicitly edits GW8 local draft to set GW6's captain (Saka, ID 12) and
      vice-captain (Haaland, ID 411).
    - Repeated GET requests to /api/v1/user-squad/gameweek/8, /api/v1/user-squad,
      /api/v1/user-squad/draft, and /api/v1/user-squad/official must preserve the user's
      explicit GW8 edits without silently reverting to GW7 or mutating historical snapshots.
    """
    state = SeasonStateManager(db_session).get_season_state(auto_sync=False)
    confirmed_gw = state.active_gameweek or state.last_completed_gameweek
    actionable_gw = state.next_actionable_gameweek
    prev_gw = confirmed_gw - 1
    assert confirmed_gw == 7
    assert actionable_gw == 8
    assert prev_gw == 6

    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    entry_id = squad.fpl_entry_id
    assert entry_id is not None

    gw6_snap_before = _snapshot_signature(db_session, entry_id, prev_gw)
    gw7_snap_before = _snapshot_signature(db_session, entry_id, confirmed_gw)

    gw6_starters = json.loads(gw6_snap_before[1])
    gw6_bench = json.loads(gw6_snap_before[2])
    gw7_starters = json.loads(gw7_snap_before[1])
    gw7_bench = json.loads(gw7_snap_before[2])
    gw6_cap, gw6_vc = gw6_snap_before[3], gw6_snap_before[4]
    gw7_cap, gw7_vc = gw7_snap_before[3], gw7_snap_before[4]

    # Confirm exact precondition: GW6 and GW7 share the exact same 15-player roster & order,
    # while captain/vice-captain differ (GW6: 12/411 vs GW7: 411/165).
    assert gw6_starters == gw7_starters
    assert gw6_bench == gw7_bench
    assert (gw6_cap, gw6_vc) != (gw7_cap, gw7_vc)
    assert (gw6_cap, gw6_vc) == (12, 411)
    assert (gw7_cap, gw7_vc) == (411, 165)

    initial_draft = client.get("/api/v1/user-squad/draft").json()
    expected_starters = [p["id"] for p in initial_draft["starting_11"]]
    expected_bench = [p["id"] for p in initial_draft["bench"]]
    expected_all = expected_starters + expected_bench

    try:
        # User explicitly saves GW8 local draft matching GW6's captain (12) and VC (411)
        post_res = client.post(
            "/api/v1/user-squad",
            json={
                "player_ids": expected_all,
                "bank": initial_draft["bank"],
                "free_transfers": initial_draft["free_transfers"],
                "active_chip": None,
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
                "starter_ids": expected_starters,
            },
        )
        assert post_res.status_code == 200
        saved = post_res.json()
        assert saved["squad_kind"] == "EDITABLE_DRAFT"
        assert saved["is_local_draft"] is True
        assert saved["captain_id"] == gw6_cap
        assert saved["vice_captain_id"] == gw6_vc
        assert saved["draft_changes"]["captain_changed"] is True
        assert [p["id"] for p in saved["starting_11"]] == expected_starters
        assert [p["id"] for p in saved["bench"]] == expected_bench

        # Repeated GETs across all endpoints must preserve the explicit GW8 draft
        for _ in range(3):
            gw8_res = client.get(f"/api/v1/user-squad/gameweek/{actionable_gw}")
            assert gw8_res.status_code == 200
            gw8_payload = gw8_res.json()
            assert gw8_payload["squad_kind"] == "EDITABLE_DRAFT"
            assert gw8_payload["is_read_only"] is False
            assert gw8_payload["is_local_draft"] is True
            assert gw8_payload["captain_id"] == gw6_cap
            assert gw8_payload["vice_captain_id"] == gw6_vc
            assert gw8_payload["draft_changes"]["captain_changed"] is True
            assert [p["id"] for p in gw8_payload["starting_11"]] == expected_starters
            assert [p["id"] for p in gw8_payload["bench"]] == expected_bench

            draft_payload = client.get("/api/v1/user-squad/draft").json()
            assert draft_payload["is_local_draft"] is True
            assert draft_payload["captain_id"] == gw6_cap
            assert draft_payload["vice_captain_id"] == gw6_vc
            assert [p["id"] for p in draft_payload["starting_11"]] == expected_starters
            assert [p["id"] for p in draft_payload["bench"]] == expected_bench

            root_payload = client.get("/api/v1/user-squad").json()
            assert root_payload["is_local_draft"] is True
            assert root_payload["captain_id"] == gw6_cap
            assert root_payload["vice_captain_id"] == gw6_vc

            # Official confirmed endpoint stays strictly read-only on GW7
            official_payload = client.get("/api/v1/user-squad/official").json()
            assert official_payload["squad_kind"] == "ACTUAL_FPL_SQUAD"
            assert official_payload["is_read_only"] is True
            assert official_payload["is_local_draft"] is False
            assert official_payload["confirmed_gw"] == confirmed_gw
            assert official_payload["captain_id"] == gw7_cap
            assert official_payload["vice_captain_id"] == gw7_vc

            # Confirmed GW7 and historical GW6 snapshots stay strictly separated and immutable
            gw7_payload = client.get(f"/api/v1/user-squad/gameweek/{confirmed_gw}").json()
            assert gw7_payload["squad_kind"] == "ACTUAL_FPL_SQUAD"
            assert gw7_payload["is_read_only"] is True
            assert gw7_payload["captain_id"] == gw7_cap
            assert gw7_payload["vice_captain_id"] == gw7_vc

            gw6_payload = client.get(f"/api/v1/user-squad/gameweek/{prev_gw}").json()
            assert gw6_payload["squad_kind"] == "ACTUAL_FPL_SQUAD"
            assert gw6_payload["is_read_only"] is True
            assert gw6_payload["captain_id"] == gw6_cap
            assert gw6_payload["vice_captain_id"] == gw6_vc

        # Non-destructive confirmed sync must also preserve the explicit local draft
        gw7_fpl_picks = {
            "picks": [
                {
                    "element": pid,
                    "position": idx,
                    "is_captain": (pid == gw7_cap),
                    "is_vice_captain": (pid == gw7_vc),
                    "multiplier": 2 if pid == gw7_cap else (1 if idx <= 11 else 0),
                }
                for idx, pid in enumerate(gw7_starters + gw7_bench, start=1)
            ]
        }
        with patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=gw7_fpl_picks):
            db_session.expire_all()
            sync_res = UserSquadManager(db_session).sync_from_confirmed_fpl(
                entry_id=entry_id,
                force_overwrite_draft=False,
            )
            assert sync_res["success"] is True
            assert sync_res["status"] == "PRESERVED_LOCAL_DRAFT"

        after_sync_gw8 = client.get(f"/api/v1/user-squad/gameweek/{actionable_gw}").json()
        assert after_sync_gw8["is_local_draft"] is True
        assert after_sync_gw8["captain_id"] == gw6_cap
        assert after_sync_gw8["vice_captain_id"] == gw6_vc

        # Historical snapshots in DB must be completely untouched
        db_session.expire_all()
        assert _snapshot_signature(db_session, entry_id, prev_gw) == gw6_snap_before
        assert _snapshot_signature(db_session, entry_id, confirmed_gw) == gw7_snap_before
    finally:
        reset_res = client.post("/api/v1/user-squad/reset-to-confirmed")
        assert reset_res.status_code == 200
        restored = reset_res.json()
        assert restored["is_local_draft"] is False
        assert restored["captain_id"] == gw7_cap
        assert restored["vice_captain_id"] == gw7_vc

        # Verify reset-to-confirmed invalidated the singleton explicit-draft marker in place
        db_session.expire_all()
        marker = (
            db_session.query(SystemSyncState)
            .filter(SystemSyncState.key == UserSquadManager.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        assert marker is not None
        assert marker.sync_status == "CLEARED"
        assert marker.error_message is None
        assert UserSquadManager(db_session)._matches_explicit_local_draft(
            entry_id, confirmed_gw, expected_all, gw6_cap, gw6_vc
        ) is False


def test_genuinely_stale_prior_gw_draft_still_recovers_and_history_remains_immutable(client, db_session):
    """
    Verify genuinely stale unedited prior-GW drafts still recover cleanly from the latest
    confirmed snapshot while historical snapshots remain immutable:
    - Case A: Unedited GW6 picks (same 15 players as GW7, stale GW6 captain/VC, no explicit GW8 save)
      recovered on GET.
    - Case B: Pre-transfer GW5 picks (different 15-player roster prior to GW6 transfers) recovered on GET.
    - Case C: Unedited stale GW6 captaincy squad recovered by sync_from_confirmed_fpl(force_overwrite_draft=False).
    """
    state = SeasonStateManager(db_session).get_season_state(auto_sync=False)
    confirmed_gw = state.active_gameweek or state.last_completed_gameweek
    actionable_gw = state.next_actionable_gameweek
    assert confirmed_gw == 7
    assert actionable_gw == 8

    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    entry_id = squad.fpl_entry_id

    gw5_snap_before = _snapshot_signature(db_session, entry_id, 5)
    gw6_snap_before = _snapshot_signature(db_session, entry_id, 6)
    gw7_snap_before = _snapshot_signature(db_session, entry_id, 7)

    gw5_all = json.loads(gw5_snap_before[1]) + json.loads(gw5_snap_before[2])
    gw6_all = json.loads(gw6_snap_before[1]) + json.loads(gw6_snap_before[2])
    gw7_starters = json.loads(gw7_snap_before[1])
    gw7_bench = json.loads(gw7_snap_before[2])
    gw7_cap, gw7_vc = gw7_snap_before[3], gw7_snap_before[4]

    try:
        # Ensure marker is cleared via normal reset path (not manual SQL deletion)
        assert client.post("/api/v1/user-squad/reset-to-confirmed").status_code == 200

        # Case A: Simulate unedited stale GW6 UserPick rows (no active explicit GW8 save marker)
        db_session.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
        for pos, pid in enumerate(gw6_all, start=1):
            db_session.add(
                UserPick(
                    squad_id=squad.id,
                    player_id=pid,
                    position=pos,
                    is_captain=(pid == gw6_snap_before[3]),
                    is_vice_captain=(pid == gw6_snap_before[4]),
                    multiplier=2 if pid == gw6_snap_before[3] else (1 if pos <= 11 else 0),
                )
            )
        db_session.commit()

        recovered_a = client.get(f"/api/v1/user-squad/gameweek/{actionable_gw}").json()
        assert recovered_a["is_local_draft"] is False
        assert recovered_a["captain_id"] == gw7_cap
        assert recovered_a["vice_captain_id"] == gw7_vc
        assert [p["id"] for p in recovered_a["starting_11"]] == gw7_starters
        assert [p["id"] for p in recovered_a["bench"]] == gw7_bench

        # Case B: Simulate stale pre-transfer GW5 UserPick rows (different 15-player roster)
        assert set(gw5_all) != set(gw7_starters + gw7_bench)
        db_session.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
        for pos, pid in enumerate(gw5_all, start=1):
            db_session.add(
                UserPick(
                    squad_id=squad.id,
                    player_id=pid,
                    position=pos,
                    is_captain=(pid == gw5_snap_before[3]),
                    is_vice_captain=(pid == gw5_snap_before[4]),
                    multiplier=2 if pid == gw5_snap_before[3] else (1 if pos <= 11 else 0),
                )
            )
        db_session.commit()

        recovered_b = client.get("/api/v1/user-squad").json()
        assert recovered_b["is_local_draft"] is False
        assert recovered_b["captain_id"] == gw7_cap
        assert recovered_b["vice_captain_id"] == gw7_vc
        assert [p["id"] for p in recovered_b["starting_11"]] == gw7_starters
        assert [p["id"] for p in recovered_b["bench"]] == gw7_bench

        # Case C: Simulate unedited stale GW6 captaincy squad and verify
        # sync_from_confirmed_fpl(force_overwrite_draft=False) recovers it to GW7
        db_session.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
        for pos, pid in enumerate(gw6_all, start=1):
            db_session.add(
                UserPick(
                    squad_id=squad.id,
                    player_id=pid,
                    position=pos,
                    is_captain=(pid == gw6_snap_before[3]),
                    is_vice_captain=(pid == gw6_snap_before[4]),
                    multiplier=2 if pid == gw6_snap_before[3] else (1 if pos <= 11 else 0),
                )
            )
        db_session.commit()

        gw7_fpl_picks = {
            "picks": [
                {
                    "element": pid,
                    "position": idx,
                    "is_captain": (pid == gw7_cap),
                    "is_vice_captain": (pid == gw7_vc),
                    "multiplier": 2 if pid == gw7_cap else (1 if idx <= 11 else 0),
                }
                for idx, pid in enumerate(gw7_starters + gw7_bench, start=1)
            ]
        }
        with patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=gw7_fpl_picks):
            db_session.expire_all()
            sync_res = UserSquadManager(db_session).sync_from_confirmed_fpl(
                entry_id=entry_id,
                force_overwrite_draft=False,
            )
            assert sync_res["success"] is True
            assert sync_res["status"] == "SYNCED_CONFIRMED_FPL"
            assert sync_res["confirmed_gw"] == confirmed_gw

        recovered_c = client.get("/api/v1/user-squad").json()
        assert recovered_c["is_local_draft"] is False
        assert recovered_c["captain_id"] == gw7_cap
        assert recovered_c["vice_captain_id"] == gw7_vc
        assert [p["id"] for p in recovered_c["starting_11"]] == gw7_starters
        assert [p["id"] for p in recovered_c["bench"]] == gw7_bench

        # Historical snapshots remain completely immutable
        db_session.expire_all()
        assert _snapshot_signature(db_session, entry_id, 5) == gw5_snap_before
        assert _snapshot_signature(db_session, entry_id, 6) == gw6_snap_before
        assert _snapshot_signature(db_session, entry_id, 7) == gw7_snap_before
    finally:
        client.post("/api/v1/user-squad/reset-to-confirmed")


def test_confirmed_gw_rollover_and_manager_id_scoping_invalidate_old_marker(client, db_session):
    """
    Verify:
    1. An explicit draft saved during confirmed GW7 (for GW8) is scoped to entry_id and GW7:
       a mismatched manager ID cannot use another manager's marker.
    2. When confirmed_gw rolls over from GW7 to GW8 (end-to-end with GW8 confirmed snapshot),
       the GW7 marker no longer protects the previous cycle's draft, so a stale GW6/GW7-matching
       squad auto-recovers to GW8 confirmed while GW6/GW7 historical snapshots remain immutable.
    """
    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    entry_id = squad.fpl_entry_id

    gw6_snap = _snapshot_signature(db_session, entry_id, 6)
    gw7_snap = _snapshot_signature(db_session, entry_id, 7)
    all_pids = json.loads(gw7_snap[1]) + json.loads(gw7_snap[2])
    gw6_cap, gw6_vc = gw6_snap[3], gw6_snap[4]
    gw7_cap, gw7_vc = gw7_snap[3], gw7_snap[4]
    # Pick a distinct third starter for GW8's confirmed captain so GW8 differs from both GW6 and GW7
    gw8_cap = next(pid for pid in all_pids[:11] if pid not in (gw6_cap, gw7_cap))
    gw8_vc = gw7_cap

    orig_gws = {
        g.id: (g.finished, g.data_checked, g.is_previous, g.is_current, g.is_next, g.deadline_time)
        for g in db_session.query(Gameweek).filter(Gameweek.id.in_([7, 8, 9])).all()
    }
    created_gw8_snap_id = None

    try:
        # 1. Explicitly save GW8 draft matching GW6 captaincy while confirmed_gw == 7
        mgr.update_user_squad(
            player_ids=all_pids,
            bank=squad.bank,
            free_transfers=squad.free_transfers,
            active_chip=None,
            captain_id=gw6_cap,
            vice_captain_id=gw6_vc,
            starter_ids=all_pids[:11],
        )

        # Matches active (entry_id, confirmed_gw=7), fails for any other manager ID
        assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, gw6_cap, gw6_vc) is True
        assert mgr._is_stale_prior_gw_squad(entry_id, 7, all_pids, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id + 1, 7, all_pids, gw6_cap, gw6_vc) is False

        # 2. Roll confirmed_gw forward from GW7 -> GW8 (GW8 confirmed, GW9 actionable)
        gw7_obj = db_session.query(Gameweek).filter(Gameweek.id == 7).first()
        gw8_obj = db_session.query(Gameweek).filter(Gameweek.id == 8).first()
        gw9_obj = db_session.query(Gameweek).filter(Gameweek.id == 9).first()

        gw7_obj.finished = True
        gw7_obj.data_checked = True
        gw7_obj.is_previous = True
        gw7_obj.is_current = False
        gw7_obj.is_next = False

        gw8_obj.finished = True
        gw8_obj.data_checked = True
        gw8_obj.is_previous = False
        gw8_obj.is_current = True
        gw8_obj.is_next = False
        gw8_obj.deadline_time = datetime.utcnow() - timedelta(days=2)

        gw9_obj.finished = False
        gw9_obj.data_checked = False
        gw9_obj.is_previous = False
        gw9_obj.is_current = False
        gw9_obj.is_next = True
        gw9_obj.deadline_time = datetime.utcnow() + timedelta(days=3)

        gw8_picks_json = json.dumps([
            {
                "id": pid,
                "web_name": f"Player_{pid}",
                "position": "MID",
                "position_order": pos,
                "is_starter": pos <= 11,
                "is_captain": (pid == gw8_cap),
                "is_vice_captain": (pid == gw8_vc),
                "multiplier": 2 if pid == gw8_cap else (1 if pos <= 11 else 0),
            }
            for pos, pid in enumerate(all_pids, start=1)
        ])
        gw8_snap = GameweekTeamSnapshot(
            fpl_entry_id=entry_id,
            gameweek_id=8,
            picks_json=gw8_picks_json,
            starting_xi_ids=json.dumps(all_pids[:11]),
            bench_ids=json.dumps(all_pids[11:]),
            captain_id=gw8_cap,
            vice_captain_id=gw8_vc,
            active_chip="none",
            starting_xi_points=60,
            captain_bonus=10,
            bench_points=8,
            transfers_count=0,
            points_cost=0,
            net_gw_score=60,
            overall_points=566,
            overall_rank=250000,
            gw_rank=250000,
            bank=0,
            team_value=1020,
            is_final=True,
        )
        db_session.add(gw8_snap)
        db_session.commit()
        created_gw8_snap_id = gw8_snap.id

        # Previous GW7 marker no longer applies under confirmed_gw == 8
        assert mgr._matches_explicit_local_draft(entry_id, 8, all_pids, gw6_cap, gw6_vc) is False

        # End-to-end GET under GW8 confirmed recovers the stale GW6-matching picks to GW8 confirmed
        rolled = client.get("/api/v1/user-squad").json()
        assert rolled["confirmed_gw"] == 8
        assert rolled["target_gw"] == 9
        assert rolled["is_local_draft"] is False
        assert rolled["captain_id"] == gw8_cap
        assert rolled["vice_captain_id"] == gw8_vc

        # Historical GW6 and GW7 snapshots remain immutable
        db_session.expire_all()
        assert _snapshot_signature(db_session, entry_id, 6) == gw6_snap
        assert _snapshot_signature(db_session, entry_id, 7) == gw7_snap
    finally:
        if created_gw8_snap_id is not None:
            db_session.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.id == created_gw8_snap_id
            ).delete(synchronize_session="fetch")
        for gw_id, vals in orig_gws.items():
            g = db_session.query(Gameweek).filter(Gameweek.id == gw_id).first()
            if g is not None:
                g.finished, g.data_checked, g.is_previous, g.is_current, g.is_next, g.deadline_time = vals
        db_session.commit()
        client.post("/api/v1/user-squad/reset-to-confirmed")


def test_malformed_and_unexpectedly_typed_metadata_fails_closed(client, db_session):
    """
    Defensive validation in _matches_explicit_local_draft():
    - Malformed JSON, non-dict JSON, boolean-typed integer fields, and invalid player_ids
      must all fail closed (return False).
    - Missing/invalid/boolean caller arguments must also return False.
    """
    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    entry_id = squad.fpl_entry_id
    gw7_snap = _snapshot_signature(db_session, entry_id, 7)
    all_pids = json.loads(gw7_snap[1]) + json.loads(gw7_snap[2])
    gw6_snap = _snapshot_signature(db_session, entry_id, 6)
    gw6_cap, gw6_vc = gw6_snap[3], gw6_snap[4]

    def set_raw_marker(status: str, raw_payload):
        rec = (
            db_session.query(SystemSyncState)
            .filter(SystemSyncState.key == UserSquadManager.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        if rec is None:
            rec = SystemSyncState(key=UserSquadManager.EXPLICIT_DRAFT_STATE_KEY)
            db_session.add(rec)
        rec.sync_status = status
        rec.error_message = raw_payload
        db_session.commit()

    try:
        bad_payloads = [
            "{not valid json",
            "[]",
            "123",
            '"just a string"',
            "null",
            "{}",
            # Boolean-typed integer fields (in Python, True == 1)
            json.dumps({
                "fpl_entry_id": True,
                "confirmed_gw": 7,
                "player_ids": all_pids,
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": True,
                "player_ids": all_pids,
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": 7,
                "player_ids": [True] + all_pids[1:],
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": 7,
                "player_ids": all_pids,
                "captain_id": True,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": 7,
                "player_ids": all_pids,
                "captain_id": gw6_cap,
                "vice_captain_id": False,
            }),
            # Wrong container / stringified ints / empty player list
            json.dumps({
                "fpl_entry_id": str(entry_id),
                "confirmed_gw": 7,
                "player_ids": all_pids,
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": 7,
                "player_ids": "not-a-list",
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
            json.dumps({
                "fpl_entry_id": entry_id,
                "confirmed_gw": 7,
                "player_ids": [],
                "captain_id": gw6_cap,
                "vice_captain_id": gw6_vc,
            }),
        ]

        for raw in bad_payloads:
            set_raw_marker("SAVED", raw)
            assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, gw6_cap, gw6_vc) is False
            # Also verify True does not match 1 when caller passes 1
            assert mgr._matches_explicit_local_draft(1, 1, [1] + all_pids[1:], 1, 0) is False

        # Valid JSON payload with CLEARED status must also fail closed
        valid_payload = json.dumps({
            "fpl_entry_id": entry_id,
            "confirmed_gw": 7,
            "player_ids": all_pids,
            "captain_id": gw6_cap,
            "vice_captain_id": gw6_vc,
        })
        set_raw_marker("CLEARED", valid_payload)
        assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, gw6_cap, gw6_vc) is False

        # Invalid/boolean caller arguments must fail closed even when stored payload is valid
        set_raw_marker("SAVED", valid_payload)
        assert mgr._matches_explicit_local_draft(None, 7, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(0, 7, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(True, 7, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, None, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, 0, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, True, all_pids, gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, 7, [], gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, 7, [True] + all_pids[1:], gw6_cap, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, True, gw6_vc) is False
        assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, gw6_cap, False) is False
    finally:
        client.post("/api/v1/user-squad/reset-to-confirmed")


def test_metadata_save_rollback_atomicity_and_integrity_error_recovery(client, db_session):
    """
    Verify transactional integrity of UserPick + explicit-draft metadata persistence:
    1. If recording explicit-draft metadata raises a DB error, update_user_squad() rolls back
       the entire transaction so UserPick rows are NOT partially saved without their marker.
    2. If first-time concurrent insertion hits IntegrityError on system_sync_state.key inside
       the savepoint, the savepoint rolls back only the failed insert, preserves the 15 flushed
       UserPick rows, and updates the winning singleton row in place.
    """
    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    entry_id = squad.fpl_entry_id

    gw6_snap = _snapshot_signature(db_session, entry_id, 6)
    gw7_snap = _snapshot_signature(db_session, entry_id, 7)
    all_pids = json.loads(gw7_snap[1]) + json.loads(gw7_snap[2])
    gw6_cap, gw6_vc = gw6_snap[3], gw6_snap[4]
    gw7_cap, gw7_vc = gw7_snap[3], gw7_snap[4]

    try:
        # 1. Forced metadata failure must roll back UserPick changes completely
        assert client.post("/api/v1/user-squad/reset-to-confirmed").status_code == 200
        with patch.object(
            UserSquadManager,
            "_record_explicit_local_draft",
            side_effect=RuntimeError("simulated metadata write failure"),
        ):
            with pytest.raises(RuntimeError, match="simulated metadata write failure"):
                mgr.update_user_squad(
                    player_ids=all_pids,
                    bank=squad.bank,
                    free_transfers=squad.free_transfers,
                    active_chip=None,
                    captain_id=gw6_cap,
                    vice_captain_id=gw6_vc,
                    starter_ids=all_pids[:11],
                )

        # UserPick rows must still reflect GW7 confirmed (rollback prevented partial commit)
        after_rollback = client.get("/api/v1/user-squad").json()
        assert after_rollback["is_local_draft"] is False
        assert after_rollback["captain_id"] == gw7_cap
        assert after_rollback["vice_captain_id"] == gw7_vc

        # 2. Simulate first-time concurrent insert race: row is absent when initial query checks,
        # then exists in DB when savepoint flushes INSERT -> raises IntegrityError, rolls back to
        # savepoint without losing UserPick rows, re-fetches, and updates in place.
        db_session.query(SystemSyncState).filter(
            SystemSyncState.key == UserSquadManager.EXPLICIT_DRAFT_STATE_KEY
        ).delete(synchronize_session="fetch")
        db_session.commit()

        # Insert the competing singleton row via a separate session right before the savepoint flush
        other_session = SessionLocal()
        try:
            other_session.add(
                SystemSyncState(
                    key=UserSquadManager.EXPLICIT_DRAFT_STATE_KEY,
                    sync_status="CLEARED",
                    error_message=None,
                )
            )
            other_session.commit()
        finally:
            other_session.close()

        # Force ONLY the initial SELECT inside _record_explicit_local_draft to return None once
        # (reproducing the TOCTOU window where two concurrent sessions both saw rec is None)
        # and verify begin_nested() actually hits IntegrityError and recovers cleanly.
        orig_query = db_session.query
        orig_begin_nested = db_session.begin_nested
        orig_record = UserSquadManager._record_explicit_local_draft
        trace = {"in_record": False, "missed_once": False, "savepoint_used": False}

        class _MissOnceQuery:
            def __init__(self, real_q):
                self._real_q = real_q

            def filter(self, *args, **kwargs):
                self._real_q = self._real_q.filter(*args, **kwargs)
                return self

            def first(self):
                if trace["in_record"] and not trace["missed_once"]:
                    trace["missed_once"] = True
                    return None
                return self._real_q.first()

        def patched_query(*entities, **kwargs):
            q = orig_query(*entities, **kwargs)
            if (
                trace["in_record"]
                and not trace["missed_once"]
                and len(entities) == 1
                and entities[0] is SystemSyncState
            ):
                return _MissOnceQuery(q)
            return q

        def patched_begin_nested(*args, **kwargs):
            trace["savepoint_used"] = True
            return orig_begin_nested(*args, **kwargs)

        def patched_record(self_mgr, *args, **kwargs):
            trace["in_record"] = True
            try:
                return orig_record(self_mgr, *args, **kwargs)
            finally:
                trace["in_record"] = False

        with patch.object(db_session, "query", side_effect=patched_query), \
             patch.object(db_session, "begin_nested", side_effect=patched_begin_nested), \
             patch.object(UserSquadManager, "_record_explicit_local_draft", patched_record):
            mgr.update_user_squad(
                player_ids=all_pids,
                bank=squad.bank,
                free_transfers=squad.free_transfers,
                active_chip=None,
                captain_id=gw6_cap,
                vice_captain_id=gw6_vc,
                starter_ids=all_pids[:11],
            )

        assert trace["missed_once"] is True
        assert trace["savepoint_used"] is True

        # Both the 15 UserPick rows AND the updated explicit-draft marker must be persisted atomically
        after_race = client.get(f"/api/v1/user-squad/gameweek/8").json()
        assert len(after_race["starting_11"]) == 11
        assert len(after_race["bench"]) == 4
        assert after_race["is_local_draft"] is True
        assert after_race["captain_id"] == gw6_cap
        assert after_race["vice_captain_id"] == gw6_vc

        db_session.expire_all()
        rec = (
            db_session.query(SystemSyncState)
            .filter(SystemSyncState.key == UserSquadManager.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        assert rec is not None
        assert rec.sync_status == "SAVED"
        assert mgr._matches_explicit_local_draft(entry_id, 7, all_pids, gw6_cap, gw6_vc) is True
    finally:
        client.post("/api/v1/user-squad/reset-to-confirmed")
