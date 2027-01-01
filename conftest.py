import json
import os
import shutil
import socket
import sqlite3
import tempfile
from urllib.parse import urlsplit
from unittest.mock import patch
import pytest

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")

try:
    import lightgbm
    _orig_lgbm_booster_predict = lightgbm.basic.Booster.predict

    def _single_thread_lgbm_booster_predict(self, data, *args, **kwargs):
        kwargs.setdefault("num_threads", 1)
        return _orig_lgbm_booster_predict(self, data, *args, **kwargs)

    lightgbm.basic.Booster.predict = _single_thread_lgbm_booster_predict
except Exception:
    pass


def _install_socketless_testclient_if_loopback_blocked() -> None:
    """
    If running in a restricted sandbox where Windows loopback socketpair() is blocked
    (WinError 10013), patch Starlette's _TestClientTransport.handle_request to step
    the ASGI app coroutine synchronously in-thread without socketpair().
    """
    lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lsock.bind(("127.0.0.1", 0))
        lsock.listen(1)
        csock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        csock.settimeout(0.1)
        try:
            csock.connect(lsock.getsockname())
            return  # Loopback works normally; use standard TestClient untouched
        except OSError:
            pass
        finally:
            csock.close()
    except OSError:
        pass
    finally:
        lsock.close()

    import math
    import anyio
    import anyio._core._tasks
    import anyio.to_thread
    import httpx
    import starlette.testclient

    _no_event_loop_exc = getattr(anyio, "NoEventLoopError", RuntimeError)

    class _SyncCancelScope:
        """
        Minimal CancelScope stand-in used strictly during synchronous coro.send(None)
        stepping inside _handle_request_sync() when loopback sockets are blocked.

        Safe in this fallback because there is no concurrent event loop or async task
        cancellation during single-threaded stepping; FastAPI 0.165+ uses
        CancelScope(shield=True) in contextmanager_in_threadpool to protect sync
        generator dependency teardown (e.g. Depends(get_db)). __exit__ always returns
        False so exceptions propagate unchanged.
        """

        def __init__(self, *, deadline: float = math.inf, shield: bool = False):
            self.deadline = deadline
            self.shield = shield
            self.cancel_called = False
            self.cancelled_caught = False

        def cancel(self, reason=None) -> None:
            self.cancel_called = True

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
            return False

    async def _sync_run_sync(func, *args, abandon_on_cancel=False, cancellable=False, limiter=None):
        return func(*args)

    anyio.to_thread.run_sync = _sync_run_sync

    def _handle_request_sync(self, request: httpx.Request) -> httpx.Response:
        split = urlsplit(str(request.url))
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": split.scheme or "http",
            "path": split.path or "/",
            "raw_path": (split.path or "/").encode("ascii"),
            "query_string": (split.query or "").encode("ascii"),
            "root_path": self.root_path,
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in request.headers.items()],
            "client": self.client,
            "server": (split.hostname or "testserver", split.port or (443 if split.scheme == "https" else 80)),
            "state": self.app_state.copy(),
            "extensions": {"http.response.debug": {}},
        }
        body = request.read()
        req_sent = False
        resp_status = 200
        resp_headers = []
        resp_body = bytearray()

        async def receive():
            nonlocal req_sent
            if not req_sent:
                req_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal resp_status, resp_headers
            if message["type"] == "http.response.start":
                resp_status = message["status"]
                resp_headers = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message.get("headers", [])]
            elif message["type"] == "http.response.body":
                resp_body.extend(message.get("body", b""))

        orig_cancel_scope_new_desc = anyio._core._tasks.CancelScope.__dict__["__new__"]
        orig_cancel_scope_new = anyio._core._tasks.CancelScope.__new__

        def _sync_cancel_scope_new(cls, *, deadline: float = math.inf, shield: bool = False):
            try:
                return orig_cancel_scope_new(cls, deadline=deadline, shield=shield)
            except _no_event_loop_exc:
                return _SyncCancelScope(deadline=deadline, shield=shield)

        anyio._core._tasks.CancelScope.__new__ = staticmethod(_sync_cancel_scope_new)
        try:
            coro = self.app(scope, receive, send)
            try:
                while True:
                    coro.send(None)
            except StopIteration:
                pass
        finally:
            anyio._core._tasks.CancelScope.__new__ = orig_cancel_scope_new_desc
        return httpx.Response(status_code=resp_status, headers=resp_headers, content=bytes(resp_body), request=request)

    starlette.testclient._TestClientTransport.handle_request = _handle_request_sync
    starlette.testclient.TestClient.__enter__ = lambda self: self
    starlette.testclient.TestClient.__exit__ = lambda self, *args: self.close()


_install_socketless_testclient_if_loopback_blocked()

_CREATED_TEMP_DIR: str | None = None


def _assert_not_production_db(db_path: str) -> None:
    """Fail fast if a test DB path or DATABASE_URL ever targets a real local database."""
    resolved = os.path.normcase(os.path.abspath(db_path))
    forbidden_paths = {
        os.path.normcase(os.path.abspath("fpl_engine.db")),
        os.path.normcase(os.path.abspath(os.path.join("data", "fpl_database.db"))),
    }
    if resolved in forbidden_paths or os.path.basename(resolved) == "fpl_engine.db":
        raise RuntimeError(
            f"TEST SAFETY VIOLATION: refusing to run tests against production database path: {resolved}"
        )


def _resolve_writable_test_db_path() -> str:
    global _CREATED_TEMP_DIR
    env_path = os.environ.get("FPL_TEST_DB_PATH")
    if env_path:
        _assert_not_production_db(env_path)
        return env_path
    _CREATED_TEMP_DIR = tempfile.mkdtemp(prefix="fpl_pytest_")
    db_path = os.path.join(_CREATED_TEMP_DIR, "fpl_engine_test.db")
    _assert_not_production_db(db_path)
    return db_path


_TEST_DB_PATH = _resolve_writable_test_db_path()

# Force DATABASE_URL environment variable to use an isolated test database BEFORE app imports
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.replace(os.sep, '/')}"

_FIXTURE_DB = "backups/db_backup_20261019_123804/fpl_engine_gw7_fixture.db"
_USE_BACKUP_FIXTURE = (
    os.environ.get("FPL_TEST_USE_BACKUP_FIXTURE", "").strip().lower() in ("1", "true", "yes")
    and os.path.exists(_FIXTURE_DB)
)
_EXPECTED_ENTRY_ID = 100001

# Explicitly configure FPL_ENTRY_ID and ENABLE_OFFLINE_PRICE_FALLBACK for the isolated pytest fixture environment
os.environ.setdefault("FPL_ENTRY_ID", str(_EXPECTED_ENTRY_ID))
os.environ.setdefault("ENABLE_OFFLINE_PRICE_FALLBACK", "true")

_GW7_MOCK_PROFILE = {
    "id": _EXPECTED_ENTRY_ID,
    "name": "Synthetic FC",
    "player_first_name": "Test",
    "player_last_name": "Manager",
    "started_event": 1,
    "current_event": 7,
    "last_deadline_value": 1020,
    "last_deadline_bank": 0,
    "summary_overall_points": 506,
    "summary_overall_rank": 287427,
}

_GW7_MOCK_HISTORY = {
    "current": [
        {"event": 1, "points": 54, "total_points": 54, "overall_rank": 3208418, "points_on_bench": 20, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000},
        {"event": 2, "points": 141, "total_points": 195, "overall_rank": 22851, "points_on_bench": 0, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1003},
        {"event": 3, "points": 48, "total_points": 243, "overall_rank": 62776, "points_on_bench": 14, "event_transfers": 1, "event_transfers_cost": 0, "bank": 4, "value": 1007},
        {"event": 4, "points": 80, "total_points": 323, "overall_rank": 129877, "points_on_bench": 18, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1008},
        {"event": 5, "points": 42, "total_points": 365, "overall_rank": 273018, "points_on_bench": 16, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1011},
        {"event": 6, "points": 73, "total_points": 438, "overall_rank": 241342, "points_on_bench": 18, "event_transfers": 3, "event_transfers_cost": 0, "bank": 0, "value": 1014},
        {"event": 7, "points": 68, "total_points": 506, "overall_rank": 287427, "points_on_bench": 11, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1020},
    ],
    "chips": [
        {"event": 2, "name": "bboost"},
        {"event": 3, "name": "3xc"},
        {"event": 4, "name": "wildcard"},
    ],
}

_GW7_MOCK_TRANSFERS = [
    {"element_in": 268, "element_in_cost": 56, "element_out": 368, "element_out_cost": 69, "entry": 100001, "event": 6, "time": "2026-10-10T08:29:11.130547Z"},
    {"element_in": 124, "element_in_cost": 59, "element_out": 127, "element_out_cost": 50, "entry": 100001, "event": 6, "time": "2026-10-10T08:29:11.130341Z"},
    {"element_in": 449, "element_in_cost": 53, "element_out": 112, "element_out_cost": 49, "entry": 100001, "event": 6, "time": "2026-10-10T08:29:11.125973Z"},
    {"element_in": 112, "element_in_cost": 49, "element_out": 449, "element_out_cost": 51, "entry": 100001, "event": 4, "time": "2026-09-11T19:52:22.291398Z"},
    {"element_in": 109, "element_in_cost": 45, "element_out": 302, "element_out_cost": 40, "entry": 100001, "event": 4, "time": "2026-09-11T19:52:22.290898Z"},
    {"element_in": 449, "element_in_cost": 51, "element_out": 112, "element_out_cost": 49, "entry": 100001, "event": 4, "time": "2026-09-11T12:44:36.057710Z"},
    {"element_in": 302, "element_in_cost": 40, "element_out": 109, "element_out_cost": 45, "entry": 100001, "event": 4, "time": "2026-09-11T12:44:36.057406Z"},
    {"element_in": 304, "element_in_cost": 40, "element_out": 593, "element_out_cost": 45, "entry": 100001, "event": 4, "time": "2026-09-09T15:24:21.943043Z"},
    {"element_in": 112, "element_in_cost": 49, "element_out": 504, "element_out_cost": 50, "entry": 100001, "event": 4, "time": "2026-09-09T15:24:21.942816Z"},
    {"element_in": 109, "element_in_cost": 45, "element_out": 623, "element_out_cost": 40, "entry": 100001, "event": 4, "time": "2026-09-09T15:24:21.942213Z"},
    {"element_in": 12, "element_in_cost": 95, "element_out": 480, "element_out_cost": 79, "entry": 100001, "event": 4, "time": "2026-09-09T15:24:21.941995Z"},
    {"element_in": 496, "element_in_cost": 45, "element_out": 1, "element_out_cost": 60, "entry": 100001, "event": 4, "time": "2026-09-09T15:24:21.941705Z"},
    {"element_in": 593, "element_in_cost": 45, "element_out": 175, "element_out_cost": 40, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.033491Z"},
    {"element_in": 504, "element_in_cost": 50, "element_out": 173, "element_out_cost": 40, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.033283Z"},
    {"element_in": 127, "element_in_cost": 50, "element_out": 124, "element_out_cost": 55, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.033069Z"},
    {"element_in": 623, "element_in_cost": 40, "element_out": 496, "element_out_cost": 45, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.032855Z"},
    {"element_in": 249, "element_in_cost": 56, "element_out": 346, "element_out_cost": 60, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.032644Z"},
    {"element_in": 480, "element_in_cost": 79, "element_out": 565, "element_out_cost": 56, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.032427Z"},
    {"element_in": 40, "element_in_cost": 76, "element_out": 399, "element_out_cost": 77, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.032140Z"},
    {"element_in": 154, "element_in_cost": 96, "element_out": 426, "element_out_cost": 120, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.031735Z"},
    {"element_in": 334, "element_in_cost": 50, "element_out": 87, "element_out_cost": 45, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.031317Z"},
    {"element_in": 31, "element_in_cost": 44, "element_out": 423, "element_out_cost": 44, "entry": 100001, "event": 4, "time": "2026-09-09T15:20:51.030805Z"},
    {"element_in": 399, "element_in_cost": 76, "element_out": 427, "element_out_cost": 80, "entry": 100001, "event": 3, "time": "2026-08-31T08:05:34.389178Z"},
]


def _seed_gw7_user_squad(db_path: str = _TEST_DB_PATH) -> None:
    """Seed user_squads and user_picks in the test DB from the official GW7 GameweekTeamSnapshot."""
    if not os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE gameweek_team_snapshots SET fpl_entry_id = ? WHERE fpl_entry_id IS NOT NULL;",
            (_EXPECTED_ENTRY_ID,),
        )
        for optional_tbl in ("manager_gameweek_history", "transfer_transactions"):
            try:
                conn.execute(
                    f"UPDATE {optional_tbl} SET fpl_entry_id = ? WHERE fpl_entry_id IS NOT NULL;",
                    (_EXPECTED_ENTRY_ID,),
                )
            except sqlite3.OperationalError:
                pass
        row = conn.execute(
            "SELECT fpl_entry_id, picks_json, bank FROM gameweek_team_snapshots WHERE gameweek_id = 7 LIMIT 1;"
        ).fetchone()
        conn.execute("DELETE FROM user_picks;")
        conn.execute("DELETE FROM user_squads;")
        if row and row[1]:
            entry_id = _EXPECTED_ENTRY_ID
            picks_list = json.loads(row[1])
            bank_val = row[2] if row[2] is not None else 0
            conn.execute(
                "INSERT INTO user_squads (id, fpl_entry_id, name, bank, free_transfers, active_chip) VALUES (?, ?, ?, ?, ?, NULL);",
                (1, entry_id, "Synthetic FC (Test Manager)", bank_val, 2),
            )
            for idx, p in enumerate(sorted(picks_list, key=lambda x: x.get("position_order", 1)), start=1):
                pos = int(p.get("position_order", idx))
                is_cap = 1 if p.get("is_captain") else 0
                is_vc = 1 if p.get("is_vice_captain") else 0
                mult = 2 if is_cap else (1 if pos <= 11 else 0)
                conn.execute(
                    "INSERT INTO user_picks (squad_id, player_id, position, is_captain, is_vice_captain, multiplier) VALUES (1, ?, ?, ?, ?, ?);",
                    (int(p["id"]), pos, is_cap, is_vc, mult),
                )
        else:
            conn.execute(
                "INSERT INTO user_squads (id, name, bank, free_transfers, active_chip) VALUES (1, 'My FPL Team', 0, 1, NULL);"
            )
        conn.commit()
    finally:
        conn.close()


# Initialize isolated test DB BEFORE building snapshot caches.
# Default: deterministic synthetic fixture (zero backup DB or production DB dependency).
# Optional explicit opt-in: FPL_TEST_USE_BACKUP_FIXTURE=1 copies _FIXTURE_DB read-only.
# NEVER fall back to fpl_engine.db.
for ext in ("", "-wal", "-shm", "-journal"):
    if os.path.exists(f"{_TEST_DB_PATH}{ext}"):
        try:
            os.remove(f"{_TEST_DB_PATH}{ext}")
        except Exception:
            pass

if _USE_BACKUP_FIXTURE:
    src_conn = sqlite3.connect(f"file:{_FIXTURE_DB}?immutable=1", uri=True)
    conn = sqlite3.connect(_TEST_DB_PATH)
    src_conn.backup(conn)
    src_conn.close()
    conn.close()
    _seed_gw7_user_squad(_TEST_DB_PATH)

from backend.database import Base, engine, SessionLocal, ensure_schema_and_deduplicate
import backend.models  # Register all models with Base.metadata
from backend.models import GameweekTeamSnapshot
from backend.services.fpl_history_service import FPLHistoryService

# Explicit runtime safety check that SQLAlchemy engine is NOT bound to fpl_engine.db
if "fpl_engine_test.db" not in str(engine.url) and ":memory:" not in str(engine.url):
    raise RuntimeError(f"TEST SAFETY VIOLATION: SQLAlchemy engine bound to unexpected URL: {engine.url}")

Base.metadata.create_all(bind=engine)
ensure_schema_and_deduplicate(engine)

if not _USE_BACKUP_FIXTURE:
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database
    _init_db = SessionLocal()
    try:
        seed_synthetic_fpl_database(_init_db, run_projections=True)
    finally:
        _init_db.close()


def _build_gw7_snapshot_payloads():
    cached_picks = {}
    cached_live = {}
    db = SessionLocal()
    try:
        snaps = (
            db.query(GameweekTeamSnapshot)
            .filter(GameweekTeamSnapshot.gameweek_id.between(1, 7))
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        )
        chip_api_names = {"benchboost": "bboost", "triplecaptain": "3xc", "wildcard": "wildcard", "none": None}
        for s in snaps:
            gw = s.gameweek_id
            p_list = json.loads(s.picks_json)
            raw_picks = []
            live_elems = {}
            subs = []
            sub_in_id = None
            sub_out_id = None
            for idx, p in enumerate(p_list, start=1):
                pos = int(p.get("position_order", idx))
                pts = int(p.get("actual_pts", p.get("gw_points", 0)))
                mins = int(p.get("live_minutes", p.get("minutes", 90 if pts > 0 else 0)))
                raw_picks.append({
                    "element": int(p["id"]),
                    "position": pos,
                    "multiplier": int(p.get("multiplier", 1 if pos <= 11 else 0)),
                    "is_captain": bool(p.get("is_captain", False)),
                    "is_vice_captain": bool(p.get("is_vice_captain", False)),
                })
                live_elems[int(p["id"])] = {
                    "total_points": pts,
                    "minutes": mins,
                    "goals_scored": 0,
                    "assists": 0,
                    "clean_sheets": 0,
                    "bonus": 0,
                    "bps": 0,
                    "played": bool(p.get("played", mins > 0)),
                }
                if p.get("auto_sub_in"):
                    sub_in_id = int(p["id"])
                if p.get("auto_sub_out"):
                    sub_out_id = int(p["id"])
            if sub_in_id and sub_out_id:
                subs.append({"event": gw, "element_in": sub_in_id, "element_out": sub_out_id})

            hist_row = next((r for r in _GW7_MOCK_HISTORY["current"] if r["event"] == gw), {})
            cached_picks[gw] = {
                "active_chip": chip_api_names.get(s.active_chip, None),
                "automatic_subs": subs,
                "entry_history": hist_row,
                "picks": raw_picks,
            }
            cached_live[gw] = live_elems
    except Exception:
        pass
    finally:
        db.close()
    return cached_picks, cached_live


_CACHED_GW7_PICKS, _CACHED_GW7_LIVE = _build_gw7_snapshot_payloads()

_GOLDEN_STATE = {}
_FAST_DELETE_ORDER = ("user_picks", "user_squads", "gameweek_team_snapshots", "system_sync_state", "gameweeks")
_FAST_INSERT_ORDER = ("gameweeks", "system_sync_state", "gameweek_team_snapshots", "user_squads", "user_picks")
_CHECKED_TABLES = ("player_projections", "players", "fixtures")


def _capture_golden_state(db_path: str = _TEST_DB_PATH) -> None:
    """Capture a golden in-memory snapshot of test DB tables after initial projection seeding."""
    if not os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    try:
        for tbl in _FAST_INSERT_ORDER + _CHECKED_TABLES:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl});").fetchall()]
            if cols:
                col_list = ", ".join(cols)
                placeholders = ", ".join(["?"] * len(cols))
                rows = conn.execute(f"SELECT {col_list} FROM {tbl};").fetchall()
                _GOLDEN_STATE[tbl] = (col_list, placeholders, rows)
    finally:
        conn.close()


def _restore_golden_state(db_path: str = _TEST_DB_PATH) -> None:
    """Restore test DB tables to the golden baseline state and clear in-memory caches."""
    try:
        from backend.services.fpl_history_service import clear_history_cache
        clear_history_cache()
    except Exception:
        pass
    try:
        from backend.main import invalidate_diagnostics_cache
        invalidate_diagnostics_cache()
    except Exception:
        pass

    if not _GOLDEN_STATE or not os.path.exists(db_path):
        return

    conn = sqlite3.connect(db_path)
    try:
        for tbl in _FAST_DELETE_ORDER:
            if tbl in _GOLDEN_STATE:
                conn.execute(f"DELETE FROM {tbl};")
        for tbl in _FAST_INSERT_ORDER:
            if tbl in _GOLDEN_STATE:
                col_list, placeholders, rows = _GOLDEN_STATE[tbl]
                if rows:
                    conn.executemany(f"INSERT INTO {tbl} ({col_list}) VALUES ({placeholders});", rows)
        for tbl in _CHECKED_TABLES:
            if tbl in _GOLDEN_STATE:
                col_list, placeholders, rows = _GOLDEN_STATE[tbl]
                curr_rows = conn.execute(f"SELECT {col_list} FROM {tbl};").fetchall()
                if curr_rows != rows:
                    conn.execute(f"DELETE FROM {tbl};")
                    if rows:
                        conn.executemany(f"INSERT INTO {tbl} ({col_list}) VALUES ({placeholders});", rows)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    """Ensure tests run on an isolated test database and NEVER touch production fpl_engine.db."""
    _assert_not_production_db(_TEST_DB_PATH)
    Base.metadata.create_all(bind=engine)
    ensure_schema_and_deduplicate(engine)
    if _USE_BACKUP_FIXTURE:
        db = SessionLocal()
        try:
            from backend.projections.engine import ProjectionEngine
            ProjectionEngine(db).run_projections(start_gw=8, end_gw=15, source="internal", force=False)
        finally:
            db.close()
        _seed_gw7_user_squad(_TEST_DB_PATH)
    _capture_golden_state(_TEST_DB_PATH)
    yield

    try:
        engine.dispose()
    except Exception:
        pass
    for ext in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(f"{_TEST_DB_PATH}{ext}"):
            try:
                os.remove(f"{_TEST_DB_PATH}{ext}")
            except Exception:
                pass
    if _CREATED_TEMP_DIR and os.path.isdir(_CREATED_TEMP_DIR):
        shutil.rmtree(_CREATED_TEMP_DIR, ignore_errors=True)


def _mock_fetch_fpl_entry_picks(entry_id: int, gw: int, force_refresh: bool = False):
    import time
    from backend.services.fpl_history_service import _HISTORY_CACHE
    cache_key = f"entry_picks_{entry_id}_gw_{gw}"
    if entry_id == _EXPECTED_ENTRY_ID and gw in _CACHED_GW7_PICKS:
        data = json.loads(json.dumps(_CACHED_GW7_PICKS[gw]))
        _HISTORY_CACHE[cache_key] = (time.time(), data)
        return data
    _HISTORY_CACHE[cache_key] = (time.time(), None)
    return None


@pytest.fixture(scope="module", autouse=True)
def reset_test_db_and_mock_fpl_api():
    """
    Before each test module:
    - Restore test DB to the golden GW7 baseline state so modules are isolated.
    - Mock external FPLHistoryService HTTP calls for Entry 100001 deterministically offline.
    """
    _restore_golden_state(_TEST_DB_PATH)
    with (
        patch.object(
            FPLHistoryService,
            "fetch_fpl_entry_profile",
            side_effect=lambda entry_id, force_refresh=False: dict(_GW7_MOCK_PROFILE) if entry_id == _EXPECTED_ENTRY_ID else None,
        ),
        patch.object(
            FPLHistoryService,
            "fetch_fpl_entry_history",
            side_effect=lambda entry_id, force_refresh=False: json.loads(json.dumps(_GW7_MOCK_HISTORY)) if entry_id == _EXPECTED_ENTRY_ID else None,
        ),
        patch.object(
            FPLHistoryService,
            "fetch_fpl_entry_transfers",
            side_effect=lambda entry_id, force_refresh=False: list(_GW7_MOCK_TRANSFERS) if entry_id == _EXPECTED_ENTRY_ID else [],
        ),
        patch.object(
            FPLHistoryService,
            "fetch_fpl_entry_picks",
            side_effect=_mock_fetch_fpl_entry_picks,
        ),
    ):
        yield
    _restore_golden_state(_TEST_DB_PATH)


@pytest.fixture(scope="function", autouse=True)
def isolate_each_test_db_state():
    """Ensure every individual test starts and ends with isolated, predictable database and cache state."""
    _restore_golden_state(_TEST_DB_PATH)
    yield
    _restore_golden_state(_TEST_DB_PATH)
