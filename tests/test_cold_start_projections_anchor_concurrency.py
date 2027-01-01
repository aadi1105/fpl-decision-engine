"""
Focused regression tests for the cold-start `projections_anchor` race in
backend/projections/engine.py.

Reproduces and verifies the fix for concurrent first-time initialization where
simultaneous cold-start requests (e.g. /api/v1/players, /api/v1/players/explorer,
/api/v1/projections/diagnostics) previously collided on UNIQUE(system_sync_state.key)
when inserting `projections_anchor` and returned HTTP 500.
"""

import threading
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.ingestion.season_state import SeasonStateManager
from backend.main import app
from backend.models import PlayerProjection, SystemSyncState
from backend.projections.engine import ProjectionEngine


def _resolve_gw_range():
    db = SessionLocal()
    try:
        state = SeasonStateManager(db).get_season_state(auto_sync=False)
        start_gw = state.next_actionable_gameweek
        end_gw = min(38, start_gw + 6)
        return start_gw, end_gw
    finally:
        db.close()


def test_concurrent_projections_consistency_check_never_collides_on_projections_anchor():
    """
    Repeatedly exercise concurrent first-time _are_persisted_projections_consistent() calls
    when `projections_anchor` does not yet exist in system_sync_state (10 rounds x 3 threads).
    Previously failed immediately with IntegrityError: UNIQUE constraint failed: system_sync_state.key.
    """
    start_gw, end_gw = _resolve_gw_range()

    for rnd in range(1, 11):
        db = SessionLocal()
        try:
            db.query(SystemSyncState).filter(
                SystemSyncState.key == "projections_anchor"
            ).delete(synchronize_session="fetch")
            db.commit()
        finally:
            db.close()

        barrier = threading.Barrier(3, timeout=15)
        results = {}
        errors = {}

        def worker(label: str):
            sess = SessionLocal()
            try:
                eng = ProjectionEngine(sess)
                # Mirror real request flow that performs an early read before consistency check
                _ = sess.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
                barrier.wait()
                results[label] = eng._are_persisted_projections_consistent(
                    start_gw, end_gw, source="internal", persist_anchor=True
                )
            except Exception as exc:
                errors[label] = f"{type(exc).__name__}: {exc}"
            finally:
                sess.close()

        threads = [threading.Thread(target=worker, args=(f"T{i}",)) for i in range(1, 4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        assert not errors, f"Round {rnd} raised errors on concurrent projections_anchor init: {errors}"
        assert results == {"T1": True, "T2": True, "T3": True}, f"Round {rnd} unexpected results: {results}"

        check_db = SessionLocal()
        try:
            rows = check_db.query(SystemSyncState).filter(
                SystemSyncState.key == "projections_anchor"
            ).all()
            assert len(rows) == 1
            assert rows[0].sync_status == "HEALTHY"
            assert rows[0].error_message == f"{start_gw}:{end_gw}"
        finally:
            check_db.close()


def test_concurrent_cold_start_http_endpoints_do_not_500_on_projections_anchor():
    """
    Simulate browser cold-start burst hitting /api/v1/players, /api/v1/players/explorer,
    and /api/v1/projections/diagnostics concurrently when `projections_anchor` is absent
    (5 repeated rounds). All requests must succeed with HTTP 200 and produce 1 anchor row.
    """
    start_gw, end_gw = _resolve_gw_range()

    endpoints = [
        ("players", f"/api/v1/players?target_gw={start_gw}&limit=25"),
        ("explorer", f"/api/v1/players/explorer?target_gw={start_gw}&limit=25"),
        ("diagnostics", f"/api/v1/projections/diagnostics?target_gw={start_gw}&limit=25"),
    ]

    for rnd in range(1, 6):
        db = SessionLocal()
        try:
            db.query(SystemSyncState).filter(
                SystemSyncState.key == "projections_anchor"
            ).delete(synchronize_session="fetch")
            db.commit()
        finally:
            db.close()

        barrier = threading.Barrier(len(endpoints), timeout=20)
        statuses = {}
        errors = {}

        def http_worker(label: str, path: str):
            try:
                with TestClient(app) as client:
                    barrier.wait()
                    resp = client.get(path)
                    statuses[label] = resp.status_code
                    if resp.status_code != 200:
                        errors[label] = resp.text[:300]
            except Exception as exc:
                errors[label] = f"{type(exc).__name__}: {exc}"

        threads = [threading.Thread(target=http_worker, args=(lbl, path)) for lbl, path in endpoints]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert not errors, f"Cold-start HTTP round {rnd} errors: {errors}"
        assert statuses == {"players": 200, "explorer": 200, "diagnostics": 200}, (
            f"Cold-start HTTP round {rnd} statuses: {statuses}"
        )

        check_db = SessionLocal()
        try:
            rows = check_db.query(SystemSyncState).filter(
                SystemSyncState.key == "projections_anchor"
            ).all()
            # Phase 4A (AUD-008): GET endpoints are strictly read-only and must never write projections_anchor
            assert len(rows) == 0
        finally:
            check_db.close()


def test_upsert_sync_state_recovers_from_cross_session_integrity_error_via_savepoint():
    """
    Verify _upsert_sync_state() recovers cleanly from a cross-session/multi-worker
    IntegrityError on UNIQUE(system_sync_state.key) via begin_nested() savepoint rollback
    and updates the winning row in place without aborting the outer transaction.
    """
    start_gw, end_gw = _resolve_gw_range()

    db = SessionLocal()
    try:
        db.query(SystemSyncState).filter(
            SystemSyncState.key == "projections_anchor"
        ).delete(synchronize_session="fetch")
        db.commit()

        # Competing session inserts the singleton row first (simulating cross-process / PG race)
        other = SessionLocal()
        try:
            other_rec = SystemSyncState(
                key="projections_anchor",
                sync_status="STALE",
                error_message="1:7",
                last_successful_sync=datetime.utcnow(),
            )
            other.add(other_rec)
            other.commit()
            winning_id = other_rec.id
        finally:
            other.close()

        # Force the initial SELECT inside _upsert_sync_state to return None once
        orig_query = db.query
        orig_begin_nested = db.begin_nested
        trace = {"missed_once": False, "savepoint_used": False}

        class _MissOnceQuery:
            def __init__(self, real_q):
                self._real_q = real_q

            def filter(self, *args, **kwargs):
                self._real_q = self._real_q.filter(*args, **kwargs)
                return self

            def first(self):
                if not trace["missed_once"]:
                    trace["missed_once"] = True
                    return None
                return self._real_q.first()

        def patched_query(*entities, **kwargs):
            q = orig_query(*entities, **kwargs)
            if not trace["missed_once"] and len(entities) == 1 and entities[0] is SystemSyncState:
                return _MissOnceQuery(q)
            return q

        def patched_begin_nested(*args, **kwargs):
            trace["savepoint_used"] = True
            return orig_begin_nested(*args, **kwargs)

        eng = ProjectionEngine(db)
        with patch.object(db, "query", side_effect=patched_query), \
             patch.object(db, "begin_nested", side_effect=patched_begin_nested):
            eng._upsert_sync_state(
                key="projections_anchor",
                sync_status="HEALTHY",
                error_message=f"{start_gw}:{end_gw}",
                synced_at=datetime.utcnow(),
            )
            db.commit()

        assert trace["missed_once"] is True
        assert trace["savepoint_used"] is True

        db.expire_all()
        rows = db.query(SystemSyncState).filter(
            SystemSyncState.key == "projections_anchor"
        ).all()
        assert len(rows) == 1
        assert rows[0].id == winning_id
        assert rows[0].sync_status == "HEALTHY"
        assert rows[0].error_message == f"{start_gw}:{end_gw}"
    finally:
        db.close()


def test_concurrent_cold_start_run_projections_from_empty_projection_table():
    """
    Verify concurrent run_projections() calls from a completely cold projection state
    (no PlayerProjection rows, no `projections` or `projections_anchor` rows) succeed cleanly.
    """
    start_gw, end_gw = _resolve_gw_range()

    db = SessionLocal()
    try:
        db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id >= start_gw,
            PlayerProjection.gameweek_id <= end_gw,
            PlayerProjection.source == "internal",
        ).delete(synchronize_session="fetch")
        db.query(SystemSyncState).filter(
            SystemSyncState.key.in_(["projections", "projections_anchor"])
        ).delete(synchronize_session="fetch")
        db.commit()
    finally:
        db.close()

    barrier = threading.Barrier(2, timeout=20)
    counts = {}
    errors = {}

    def run_worker(label: str):
        sess = SessionLocal()
        try:
            barrier.wait()
            counts[label] = ProjectionEngine(sess).run_projections(
                start_gw=start_gw,
                end_gw=end_gw,
                source="internal",
                force=False,
            )
        except Exception as exc:
            errors[label] = f"{type(exc).__name__}: {exc}"
        finally:
            sess.close()

    t1 = threading.Thread(target=run_worker, args=("P1",))
    t2 = threading.Thread(target=run_worker, args=("P2",))
    t1.start()
    t2.start()
    t1.join(timeout=60)
    t2.join(timeout=60)

    assert not errors, f"Concurrent cold-start run_projections errors: {errors}"
    assert counts["P1"] > 0 and counts["P1"] == counts["P2"]

    check_db = SessionLocal()
    try:
        for key in ("projections", "projections_anchor"):
            rows = check_db.query(SystemSyncState).filter(SystemSyncState.key == key).all()
            assert len(rows) == 1
            assert rows[0].sync_status == "HEALTHY"
    finally:
        check_db.close()
