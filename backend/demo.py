"""
Reproducible, isolated synthetic demo CLI and offline data provider for the
FPL Decision Engine.

Usage:
    # 1. Create and seed the dedicated synthetic demo database (refuses to overwrite)
    python -m backend.demo init

    # 2. Explicitly recreate the dedicated synthetic demo database from scratch
    python -m backend.demo init --reset

    # 3. Launch the real FastAPI backend + frontend dashboard in isolated demo mode
    python -m backend.demo serve --port 8000

    # Or initialize if missing and launch in one command:
    python -m backend.demo serve --init --port 8000

Safety guarantees:
- Never reads or modifies fpl_engine.db, data/fpl_database.db, backups/, or .env.
- Never accesses real manager IDs (locked to synthetic Entry 100001).
- Disables all outbound live FPL API calls while FPL_DEMO_MODE=true.
- Reuses tests/fixtures/synthetic_fpl_db.py deterministically without duplicating data.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger("fpl_demo")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DEMO_DB_PATH = os.path.join(PROJECT_ROOT, "demo_data", "fpl_demo_synthetic.db")
DEFAULT_PUBLIC_SNAPSHOT_DB_PATH = os.path.join(PROJECT_ROOT, "demo_data", "fpl_public_snapshot.db")

DEMO_ENTRY_ID = 100001
DEMO_TEAM_NAME = "Synthetic FC"
DEMO_MANAGER_NAME = "Test Manager"

# Clearly reserved fictional identity for the local real-player public-snapshot demo
# (unlinked to any FPL Entry ID; never mistaken for a real FPL manager or synthetic Entry 100001)
PUBLIC_DEMO_TEAM_NAME = "Decision XI"
PUBLIC_DEMO_MANAGER_NAME = "Demo Manager"
PUBLIC_SNAPSHOT_META_KEY = "public_snapshot_meta"
PUBLIC_SNAPSHOT_FRESHNESS_HOURS = 24
PUBLIC_DEMO_FREE_TRANSFERS = 2
PUBLIC_DEMO_REFERENCE_BUDGET = 985  # £98.5m cap so reference squad leaves realistic positive bank <= £100.0m total

_CHIP_API_NAMES = {
    "benchboost": "bboost",
    "triplecaptain": "3xc",
    "wildcard": "wildcard",
    "freehit": "freehit",
    "none": None,
}

# Deterministic synthetic transfer history aligned with Entry 100001's GW1..GW7 snapshots
_DEMO_TRANSFERS: List[Dict[str, Any]] = [
    {"element_in": 268, "element_in_cost": 56, "element_out": 368, "element_out_cost": 69, "entry": DEMO_ENTRY_ID, "event": 6, "time": "2026-10-10T08:29:11Z"},
    {"element_in": 124, "element_in_cost": 59, "element_out": 127, "element_out_cost": 50, "entry": DEMO_ENTRY_ID, "event": 6, "time": "2026-10-10T08:29:11Z"},
    {"element_in": 449, "element_in_cost": 53, "element_out": 112, "element_out_cost": 49, "entry": DEMO_ENTRY_ID, "event": 6, "time": "2026-10-10T08:29:11Z"},
    {"element_in": 112, "element_in_cost": 49, "element_out": 449, "element_out_cost": 51, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-11T19:52:22Z"},
    {"element_in": 109, "element_in_cost": 45, "element_out": 302, "element_out_cost": 40, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-11T19:52:22Z"},
    {"element_in": 449, "element_in_cost": 51, "element_out": 112, "element_out_cost": 49, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-11T12:44:36Z"},
    {"element_in": 302, "element_in_cost": 40, "element_out": 109, "element_out_cost": 45, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-11T12:44:36Z"},
    {"element_in": 304, "element_in_cost": 40, "element_out": 593, "element_out_cost": 45, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:24:21Z"},
    {"element_in": 112, "element_in_cost": 49, "element_out": 504, "element_out_cost": 50, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:24:21Z"},
    {"element_in": 109, "element_in_cost": 45, "element_out": 623, "element_out_cost": 40, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:24:21Z"},
    {"element_in": 12, "element_in_cost": 95, "element_out": 480, "element_out_cost": 79, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:24:21Z"},
    {"element_in": 496, "element_in_cost": 45, "element_out": 1, "element_out_cost": 60, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:24:21Z"},
    {"element_in": 593, "element_in_cost": 45, "element_out": 175, "element_out_cost": 40, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 504, "element_in_cost": 50, "element_out": 173, "element_out_cost": 40, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 127, "element_in_cost": 50, "element_out": 124, "element_out_cost": 55, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 623, "element_in_cost": 40, "element_out": 496, "element_out_cost": 45, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 249, "element_in_cost": 56, "element_out": 346, "element_out_cost": 60, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 480, "element_in_cost": 79, "element_out": 565, "element_out_cost": 56, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 40, "element_in_cost": 76, "element_out": 399, "element_out_cost": 77, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 154, "element_in_cost": 96, "element_out": 426, "element_out_cost": 120, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 334, "element_in_cost": 50, "element_out": 87, "element_out_cost": 45, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 31, "element_in_cost": 44, "element_out": 423, "element_out_cost": 44, "entry": DEMO_ENTRY_ID, "event": 4, "time": "2026-09-09T15:20:51Z"},
    {"element_in": 399, "element_in_cost": 76, "element_out": 427, "element_out_cost": 80, "entry": DEMO_ENTRY_ID, "event": 3, "time": "2026-08-31T08:05:34Z"},
]


def _extract_sqlite_file_path(path_or_url: str) -> str:
    raw = (path_or_url or "").strip()
    if raw.startswith("sqlite:///"):
        file_part = raw[len("sqlite:///"):]
        return os.path.abspath(file_part)
    if "://" in raw:
        raise RuntimeError(
            f"DEMO SAFETY VIOLATION: Demo mode only permits a dedicated local SQLite database path, got: {raw}"
        )
    return os.path.abspath(raw)


def resolve_demo_db_path(explicit_path: Optional[str] = None) -> str:
    """Resolve the dedicated synthetic demo SQLite file path and validate it is not protected."""
    raw = explicit_path or os.getenv("FPL_DEMO_DB_PATH") or DEFAULT_DEMO_DB_PATH
    return assert_safe_demo_db_path(raw)


def assert_safe_demo_db_path(path_or_url: str) -> str:
    """
    Fail fast if a demo database path or DATABASE_URL targets any protected real,
    development, backup, or pytest database file.
    """
    resolved = _extract_sqlite_file_path(path_or_url)
    norm_resolved = os.path.normcase(resolved)
    base_name = os.path.basename(norm_resolved)

    protected_exact = {
        os.path.normcase(os.path.abspath(os.path.join(PROJECT_ROOT, "fpl_engine.db"))),
        os.path.normcase(os.path.abspath(os.path.join(PROJECT_ROOT, "data", "fpl_database.db"))),
    }
    protected_basenames = {"fpl_engine.db", "fpl_database.db", "fpl_engine_test.db"}
    backups_root = os.path.normcase(os.path.abspath(os.path.join(PROJECT_ROOT, "backups")))

    if (
        norm_resolved in protected_exact
        or base_name in protected_basenames
        or norm_resolved == backups_root
        or norm_resolved.startswith(backups_root + os.sep)
    ):
        raise RuntimeError(
            f"DEMO SAFETY VIOLATION: refusing to use protected database path for demo mode: {resolved}"
        )
    return resolved


def assert_safe_demo_entry_id(entry_id: Optional[int]) -> int:
    """Ensure demo mode is strictly locked to synthetic Entry 100001."""
    if entry_id is None:
        return DEMO_ENTRY_ID
    try:
        parsed = int(entry_id)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"DEMO SAFETY VIOLATION: invalid demo FPL_ENTRY_ID: {entry_id!r}") from exc
    if parsed != DEMO_ENTRY_ID:
        raise RuntimeError(
            f"DEMO SAFETY VIOLATION: demo mode only permits synthetic FPL_ENTRY_ID={DEMO_ENTRY_ID}, got {parsed}"
        )
    return parsed


def build_demo_database_url(db_path: str) -> str:
    safe_path = assert_safe_demo_db_path(db_path)
    return f"sqlite:///{safe_path.replace(os.sep, '/')}"


def assert_safe_public_snapshot_db_path(path_or_url: str) -> str:
    """
    Fail fast if a public-snapshot database path targets any protected personal,
    development, backup, pytest, OR synthetic test database file.
    """
    resolved = assert_safe_demo_db_path(path_or_url)
    norm_resolved = os.path.normcase(resolved)
    base_name = os.path.basename(norm_resolved)
    synth_exact = os.path.normcase(os.path.abspath(DEFAULT_DEMO_DB_PATH))
    if norm_resolved == synth_exact or base_name == "fpl_demo_synthetic.db":
        raise RuntimeError(
            f"DEMO SAFETY VIOLATION: refusing to target the synthetic demo database for public-snapshot mode: {resolved}"
        )
    return resolved


def resolve_public_snapshot_db_path(explicit_path: Optional[str] = None) -> str:
    """Resolve the dedicated local public-snapshot SQLite path and validate it is safe."""
    raw = explicit_path or os.getenv("FPL_PUBLIC_SNAPSHOT_DB_PATH") or DEFAULT_PUBLIC_SNAPSHOT_DB_PATH
    return assert_safe_public_snapshot_db_path(raw)


def build_public_snapshot_database_url(db_path: str) -> str:
    safe_path = assert_safe_public_snapshot_db_path(db_path)
    return f"sqlite:///{safe_path.replace(os.sep, '/')}"


def get_public_snapshot_metadata(db) -> Optional[Dict[str, Any]]:
    """
    Read persisted public-snapshot metadata from SystemSyncState (zero schema changes).
    Returns None for normal databases and synthetic demo databases.
    """
    if db is None:
        return None
    try:
        from backend.models import SystemSyncState

        rec = db.query(SystemSyncState).filter(SystemSyncState.key == PUBLIC_SNAPSHOT_META_KEY).first()
        if not rec or rec.sync_status != "PUBLIC_SNAPSHOT":
            return None
        meta = json.loads(rec.error_message or "{}")
        if not isinstance(meta, dict):
            return None
        meta.setdefault("demo_kind", "public_snapshot")
        meta.setdefault("manager_name", PUBLIC_DEMO_MANAGER_NAME)
        meta.setdefault("team_name", PUBLIC_DEMO_TEAM_NAME)
        if rec.last_successful_sync and not meta.get("initialized_at"):
            meta["initialized_at"] = rec.last_successful_sync.isoformat() + "Z"
        return meta
    except Exception:
        return None


def is_public_snapshot_db(db) -> bool:
    """Return True when the active SQLite database is a local real-player public snapshot."""
    return get_public_snapshot_metadata(db) is not None


# ---------------------------------------------------------------------------
# Offline synthetic FPLHistoryService data providers (active ONLY in DEMO_MODE)
# ---------------------------------------------------------------------------

def get_demo_entry_profile(db, entry_id: int) -> Optional[Dict[str, Any]]:
    if int(entry_id) != DEMO_ENTRY_ID:
        return None
    from backend.models import GameweekTeamSnapshot

    latest = (
        db.query(GameweekTeamSnapshot)
        .filter(GameweekTeamSnapshot.fpl_entry_id == DEMO_ENTRY_ID)
        .order_by(GameweekTeamSnapshot.gameweek_id.desc())
        .first()
    )
    first_name, _, last_name = DEMO_MANAGER_NAME.partition(" ")
    return {
        "id": DEMO_ENTRY_ID,
        "name": DEMO_TEAM_NAME,
        "player_first_name": first_name or DEMO_MANAGER_NAME,
        "player_last_name": last_name or "",
        "started_event": 1,
        "current_event": int(latest.gameweek_id) if latest else 7,
        "last_deadline_value": int(latest.team_value) if (latest and latest.team_value) else 1020,
        "last_deadline_bank": int(latest.bank) if (latest and latest.bank is not None) else 0,
        "summary_overall_points": int(latest.overall_points) if (latest and latest.overall_points is not None) else 506,
        "summary_overall_rank": int(latest.overall_rank) if (latest and latest.overall_rank is not None) else 287427,
    }


def get_demo_entry_history(db, entry_id: int) -> Optional[Dict[str, Any]]:
    if int(entry_id) != DEMO_ENTRY_ID:
        return None
    from backend.models import GameweekTeamSnapshot

    snaps = (
        db.query(GameweekTeamSnapshot)
        .filter(GameweekTeamSnapshot.fpl_entry_id == DEMO_ENTRY_ID)
        .order_by(GameweekTeamSnapshot.gameweek_id.asc())
        .all()
    )
    current = []
    chips = []
    for s in snaps:
        chip_api = _CHIP_API_NAMES.get((s.active_chip or "none").lower())
        if chip_api:
            chips.append({"event": int(s.gameweek_id), "name": chip_api})
        current.append({
            "event": int(s.gameweek_id),
            "points": int(s.net_gw_score or 0),
            "total_points": int(s.overall_points or 0),
            "overall_rank": int(s.overall_rank or 0),
            "points_on_bench": 0 if chip_api == "bboost" else int(s.bench_points or 0),
            "event_transfers": int(s.transfers_count or 0),
            "event_transfers_cost": int(s.points_cost or 0),
            "bank": int(s.bank or 0),
            "value": int(s.team_value or 1000),
        })
    return {"current": current, "chips": chips}


def get_demo_entry_transfers(db, entry_id: int) -> List[Dict[str, Any]]:
    if int(entry_id) != DEMO_ENTRY_ID:
        return []
    return [dict(t) for t in _DEMO_TRANSFERS]


def get_demo_entry_picks(db, entry_id: int, gw: int) -> Optional[Dict[str, Any]]:
    if int(entry_id) != DEMO_ENTRY_ID:
        return None
    from backend.models import GameweekTeamSnapshot

    snap = (
        db.query(GameweekTeamSnapshot)
        .filter(
            GameweekTeamSnapshot.fpl_entry_id == DEMO_ENTRY_ID,
            GameweekTeamSnapshot.gameweek_id == int(gw),
        )
        .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
        .first()
    )
    if not snap or not snap.picks_json:
        return None

    picks_list = json.loads(snap.picks_json)
    raw_picks = []
    subs = []
    sub_in_id = None
    sub_out_id = None
    for idx, p in enumerate(picks_list, start=1):
        pos = int(p.get("position_order", idx))
        raw_picks.append({
            "element": int(p["id"]),
            "position": pos,
            "multiplier": int(p.get("multiplier", 1 if pos <= 11 else 0)),
            "is_captain": bool(p.get("is_captain", False)),
            "is_vice_captain": bool(p.get("is_vice_captain", False)),
        })
        if p.get("auto_sub_in"):
            sub_in_id = int(p["id"])
        if p.get("auto_sub_out"):
            sub_out_id = int(p["id"])
    if sub_in_id and sub_out_id:
        subs.append({"event": int(gw), "element_in": sub_in_id, "element_out": sub_out_id})

    chip_api = _CHIP_API_NAMES.get((snap.active_chip or "none").lower())
    entry_history = {
        "event": int(gw),
        "points": int(snap.net_gw_score or 0),
        "total_points": int(snap.overall_points or 0),
        "overall_rank": int(snap.overall_rank or 0),
        "points_on_bench": 0 if chip_api == "bboost" else int(snap.bench_points or 0),
        "event_transfers": int(snap.transfers_count or 0),
        "event_transfers_cost": int(snap.points_cost or 0),
        "bank": int(snap.bank or 0),
        "value": int(snap.team_value or 1000),
    }
    return {
        "active_chip": chip_api,
        "automatic_subs": subs,
        "entry_history": entry_history,
        "picks": raw_picks,
    }


def get_demo_live_elements(db, gw: int) -> Dict[int, Dict[str, Any]]:
    from backend.models import Gameweek, GameweekTeamSnapshot

    gw_obj = db.query(Gameweek).filter(Gameweek.id == int(gw)).first()
    if gw_obj is not None and not gw_obj.finished and not gw_obj.is_current:
        return {}

    snap = (
        db.query(GameweekTeamSnapshot)
        .filter(
            GameweekTeamSnapshot.fpl_entry_id == DEMO_ENTRY_ID,
            GameweekTeamSnapshot.gameweek_id == int(gw),
        )
        .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
        .first()
    )
    if not snap or not snap.picks_json:
        return {}

    live_map: Dict[int, Dict[str, Any]] = {}
    for p in json.loads(snap.picks_json):
        pid = int(p["id"])
        pts = int(p.get("actual_pts", p.get("gw_points", 0)) or 0)
        mins = int(p.get("live_minutes", p.get("minutes", 90 if pts > 0 else 0)) or 0)
        live_map[pid] = {
            "total_points": pts,
            "minutes": mins,
            "goals_scored": 0,
            "assists": 0,
            "clean_sheets": 0,
            "bonus": 0,
            "bps": 0,
            "played": bool(p.get("played", mins > 0 or pts != 0)),
        }
    return live_map


# ---------------------------------------------------------------------------
# Dedicated synthetic demo DB seeding & launcher
# ---------------------------------------------------------------------------

def _polish_demo_metadata(db) -> None:
    """
    Apply demo-only freshness timestamps and relative upcoming GW8..GW15 deadlines
    without modifying tests/fixtures/synthetic_fpl_db.py.
    """
    from backend.models import Fixture, Gameweek, SystemSyncState

    now_utc = datetime.utcnow()
    gw8_deadline = (now_utc + timedelta(days=3)).replace(hour=11, minute=0, second=0, microsecond=0)

    for gw in db.query(Gameweek).order_by(Gameweek.id.asc()).all():
        offset_weeks = gw.id - 8
        gw.deadline_time = gw8_deadline + timedelta(days=offset_weeks * 7)

    for fx in db.query(Fixture).all():
        if fx.event_id is not None:
            offset_weeks = int(fx.event_id) - 8
            fx.kickoff_time = gw8_deadline + timedelta(days=offset_weeks * 7, hours=4 + (fx.id % 3))

    healthy_keys = ("fpl_api", "season_metadata", "player_data", "manager_history", "current_team", "projections")
    for key in healthy_keys:
        rec = db.query(SystemSyncState).filter(SystemSyncState.key == key).first()
        if rec is None:
            rec = SystemSyncState(key=key)
            db.add(rec)
        rec.sync_status = "HEALTHY"
        rec.error_message = None
        rec.last_successful_sync = now_utc
        rec.updated_at = now_utc

    db.commit()


def init_demo_database(
    db_path: Optional[str] = None,
    reset: bool = False,
    run_projections: bool = True,
) -> Dict[str, Any]:
    """
    Create and deterministically seed the dedicated synthetic demo SQLite database.

    - Refuses protected database paths.
    - Refuses to overwrite an existing demo database unless reset=True is explicitly passed.
    - Reuses tests/fixtures/synthetic_fpl_db.py directly (zero data duplication).
    """
    target_path = resolve_demo_db_path(db_path)

    if os.path.exists(target_path):
        if not reset:
            raise FileExistsError(
                f"Demo database already exists at '{target_path}'. "
                "Refusing to overwrite silently. Pass --reset to recreate ONLY the dedicated demo database."
            )
        # Re-validate before deleting demo DB and SQLite sidecar files
        assert_safe_demo_db_path(target_path)
        for ext in ("", "-wal", "-shm", "-journal"):
            sidecar = f"{target_path}{ext}"
            if os.path.exists(sidecar):
                os.remove(sidecar)

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    demo_url = build_demo_database_url(target_path)

    # Set demo env vars cleanly before importing backend.models/ProjectionEngine
    os.environ["FPL_DEMO_MODE"] = "true"
    os.environ["DATABASE_URL"] = demo_url
    os.environ["FPL_ENTRY_ID"] = str(DEMO_ENTRY_ID)
    os.environ["ENABLE_OFFLINE_PRICE_FALLBACK"] = "true"

    from sqlalchemy import create_engine, event as sa_event
    from sqlalchemy.orm import sessionmaker
    from backend.database import Base, ensure_schema_and_deduplicate
    import backend.models  # noqa: F401  Register all ORM tables
    from tests.fixtures.synthetic_fpl_db import seed_synthetic_fpl_database

    demo_engine = create_engine(
        demo_url,
        connect_args={"check_same_thread": False, "timeout": 30.0},
        echo=False,
    )

    @sa_event.listens_for(demo_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=30000;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

    Base.metadata.create_all(bind=demo_engine)
    ensure_schema_and_deduplicate(demo_engine)

    DemoSession = sessionmaker(autocommit=False, autoflush=False, bind=demo_engine)
    db = DemoSession()
    try:
        counts = seed_synthetic_fpl_database(db, run_projections=run_projections)
        _polish_demo_metadata(db)
    finally:
        db.close()
        demo_engine.dispose()

    return {
        "db_path": target_path,
        "database_url": demo_url,
        "fpl_entry_id": DEMO_ENTRY_ID,
        "counts": counts,
    }


def serve_demo(
    db_path: Optional[str] = None,
    host: str = "127.0.0.1",
    port: int = 8000,
    init_if_missing: bool = False,
) -> None:
    """Launch the real FastAPI backend + frontend dashboard against the isolated synthetic demo DB."""
    target_path = resolve_demo_db_path(db_path)

    if not os.path.exists(target_path):
        if init_if_missing:
            print(f"[demo] Initializing dedicated synthetic demo database at {target_path} ...")
            info = init_demo_database(db_path=target_path, reset=False, run_projections=True)
            print(f"[demo] Seeded synthetic demo database: {info['counts']}")
        else:
            raise FileNotFoundError(
                f"Synthetic demo database not found at '{target_path}'. "
                "Run `python -m backend.demo init` first (or pass `--init`)."
            )

    demo_url = build_demo_database_url(target_path)

    # Configure isolated demo environment BEFORE importing backend.main / uvicorn app
    os.environ["FPL_DEMO_MODE"] = "true"
    os.environ["DATABASE_URL"] = demo_url
    os.environ["FPL_ENTRY_ID"] = str(DEMO_ENTRY_ID)
    os.environ["ENABLE_OFFLINE_PRICE_FALLBACK"] = "true"

    print(f"[demo] Launching FPL Decision Engine in ISOLATED SYNTHETIC DEMO MODE")
    print(f"[demo]   Demo DB      : {target_path}")
    print(f"[demo]   Synthetic ID : {DEMO_ENTRY_ID} ({DEMO_TEAM_NAME} / {DEMO_MANAGER_NAME})")
    print(f"[demo]   Live FPL API : DISABLED (100% offline synthetic mode)")
    print(f"[demo]   Dashboard    : http://{host}:{port}/")

    import uvicorn

    uvicorn.run("backend.main:app", host=host, port=port, reload=False)


def validate_fictional_squad(
    db,
    player_ids: List[int],
    starter_ids: List[int],
    captain_id: int,
    vice_captain_id: int,
    budget_limit: int = 1000,
) -> Dict[str, Any]:
    """
    Validate all FPL legality constraints on a 15-player fictional demonstration squad.
    Returns summary dict with total_cost and derived bank, or raises ValueError on violation.
    """
    from backend.models import Player

    pids = [int(pid) for pid in player_ids]
    sids = [int(pid) for pid in starter_ids]
    cap_id = int(captain_id)
    vc_id = int(vice_captain_id)

    if len(pids) != 15 or len(set(pids)) != 15:
        raise ValueError(f"Squad must contain exactly 15 unique players, got {len(pids)} ({len(set(pids))} unique).")
    if len(sids) != 11 or len(set(sids)) != 11 or not set(sids).issubset(set(pids)):
        raise ValueError("Starting XI must contain 11 unique players from the 15-player squad.")
    if cap_id not in sids or vc_id not in sids or cap_id == vc_id:
        raise ValueError("Captain and Vice-Captain must be two distinct players in the Starting XI.")

    players_by_id = {p.id: p for p in db.query(Player).filter(Player.id.in_(pids)).all()}
    if len(players_by_id) != 15:
        missing = sorted(set(pids) - set(players_by_id.keys()))
        raise ValueError(f"Missing players in database for fictional squad: {missing}")

    pos_counts = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
    club_counts: Dict[int, int] = {}
    total_cost = 0
    for pid in pids:
        p = players_by_id[pid]
        pos = str(p.element_type or "").upper()
        if pos not in pos_counts:
            raise ValueError(f"Invalid position {pos!r} for player {p.id}")
        pos_counts[pos] += 1
        club_counts[int(p.team_id)] = club_counts.get(int(p.team_id), 0) + 1
        total_cost += int(p.now_cost or 0)

    required_pos = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
    if pos_counts != required_pos:
        raise ValueError(f"Invalid positional composition {pos_counts}; expected {required_pos}.")

    over_club = {tid: cnt for tid, cnt in club_counts.items() if cnt > 3}
    if over_club:
        raise ValueError(f"Max 3 players per club violated: {over_club}")

    if total_cost > int(budget_limit):
        raise ValueError(
            f"Squad cost £{total_cost / 10.0:.1f}m exceeds £{budget_limit / 10.0:.1f}m budget limit."
        )

    xi_pos = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
    for sid in sids:
        xi_pos[str(players_by_id[sid].element_type).upper()] += 1
    if not (
        xi_pos["GKP"] == 1
        and 3 <= xi_pos["DEF"] <= 5
        and 2 <= xi_pos["MID"] <= 5
        and 1 <= xi_pos["FWD"] <= 3
    ):
        raise ValueError(f"Invalid Starting XI formation: {xi_pos}")

    bank = int(budget_limit) - total_cost
    return {
        "total_cost": total_cost,
        "total_cost_str": f"£{total_cost / 10.0:.1f}m",
        "bank": bank,
        "bank_str": f"£{bank / 10.0:.1f}m",
        "formation": f"{xi_pos['DEF']}-{xi_pos['MID']}-{xi_pos['FWD']}",
        "pos_counts": pos_counts,
        "max_club_count": max(club_counts.values()),
    }


def init_public_snapshot_database(
    db_path: Optional[str] = None,
    reset: bool = False,
    horizon_gws: int = 7,
    bootstrap_data: Optional[Dict[str, Any]] = None,
    fixtures_data: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Initialize a local real-player public FPL snapshot database under demo_data/.

    - Fetches ONLY public FPL endpoints (/bootstrap-static/ and /fixtures/) unless data is injected for tests.
    - NEVER calls /entry/{id}/ or reads personal .env / manager state.
    - Refuses protected database paths (including fpl_engine.db, backups/, and fpl_demo_synthetic.db).
    - Refuses to overwrite an existing snapshot silently unless reset=True.
    - Runs the real ProjectionEngine across the upcoming multi-GW horizon.
    - Builds a validated fictional 15-player reference squad (Decision XI / Demo Manager) using SquadOptimizer MILP.
    - Invents ZERO historical gameweek results, scores, ranks, or chip history.
    """
    target_path = resolve_public_snapshot_db_path(db_path)

    if os.path.exists(target_path):
        if not reset:
            raise FileExistsError(
                f"Public snapshot database already exists at '{target_path}'. "
                "Refusing to overwrite silently. Pass --reset to recreate ONLY the dedicated public-snapshot database."
            )
        assert_safe_public_snapshot_db_path(target_path)
        for ext in ("", "-wal", "-shm", "-journal"):
            sidecar = f"{target_path}{ext}"
            if os.path.exists(sidecar):
                os.remove(sidecar)

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    snap_url = build_public_snapshot_database_url(target_path)

    # Save caller env so initialization never leaks or reads personal manager IDs
    saved_env = {
        k: os.environ.get(k)
        for k in ("FPL_DEMO_MODE", "FPL_DEMO_KIND", "DATABASE_URL", "FPL_ENTRY_ID", "ENABLE_OFFLINE_PRICE_FALLBACK")
    }

    try:
        # Initialization is allowed to hit public FPL endpoints ONLY; never manager endpoints
        os.environ["FPL_DEMO_MODE"] = "false"
        os.environ["FPL_DEMO_KIND"] = "public_snapshot"
        os.environ["DATABASE_URL"] = snap_url
        os.environ.pop("FPL_ENTRY_ID", None)
        os.environ["ENABLE_OFFLINE_PRICE_FALLBACK"] = "true"

        from sqlalchemy import create_engine, event as sa_event
        from sqlalchemy.orm import sessionmaker
        from backend.database import Base, ensure_schema_and_deduplicate
        from backend.ingestion.fpl_api import FPLDataIngestion
        from backend.ingestion.season_state import SeasonStateManager
        from backend.models import Fixture, Gameweek, Player, PlayerProjection, SystemSyncState, Team, UserPick, UserSquad
        from backend.optimizer.squad_optimizer import SquadOptimizer
        from backend.projections.engine import ProjectionEngine

        ingestion = FPLDataIngestion()
        if bootstrap_data is None:
            bootstrap_data = ingestion.fetch_bootstrap_static()
        if fixtures_data is None:
            fixtures_data = ingestion.fetch_fixtures()

        if not bootstrap_data or not bootstrap_data.get("elements") or not bootstrap_data.get("teams"):
            raise RuntimeError("Public FPL bootstrap-static response is missing teams or players.")
        if not fixtures_data:
            raise RuntimeError("Public FPL fixtures response is empty.")

        snap_engine = create_engine(
            snap_url,
            connect_args={"check_same_thread": False, "timeout": 30.0},
            echo=False,
        )

        @sa_event.listens_for(snap_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.close()

        Base.metadata.create_all(bind=snap_engine)
        ensure_schema_and_deduplicate(snap_engine)

        SnapSession = sessionmaker(autocommit=False, autoflush=False, bind=snap_engine)
        db = SnapSession()
        try:
            teams_count = ingestion.sync_teams(db, bootstrap_data.get("teams", []))
            gws_count = ingestion.sync_gameweeks(db, bootstrap_data.get("events", []))
            players_count = ingestion.sync_players(db, bootstrap_data.get("elements", []))
            fixtures_count = ingestion.sync_fixtures(db, fixtures_data)

            # Dynamically resolve current & next actionable gameweek (never hardcoded)
            season_state = SeasonStateManager(db).get_season_state(auto_sync=False)
            confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek
            actionable_gw = season_state.next_actionable_gameweek or 1
            end_gw = min(38, int(actionable_gw) + max(3, int(horizon_gws) - 1))

            # Run real fixture-aware ML/statistical projection pipeline across upcoming GWs
            proj_engine = ProjectionEngine(db)
            proj_count = proj_engine.run_projections(
                start_gw=int(actionable_gw),
                end_gw=int(end_gw),
                source="internal",
                force=True,
            )

            # Generate a realistic, legal fictional reference squad using the real MILP SquadOptimizer
            # Use BALANCED_BENCH with a £98.5m cap so bank (£100.0m - cost) is realistic and positive,
            # and clearly distinct from dynamic £100.0m CURRENT_GW_PLUS_3 Theoretical Optimal runs.
            optimizer = SquadOptimizer(db)
            generation_mode = "BALANCED_BENCH"
            opt_res = optimizer.solve_squad_selection(
                mode=generation_mode,
                current_gw=int(actionable_gw),
                total_budget=PUBLIC_DEMO_REFERENCE_BUDGET,
                max_players_per_team=3,
                projection_source="internal",
            )
            if not opt_res or len(opt_res.get("starting_11", [])) != 11 or len(opt_res.get("bench", [])) != 4:
                generation_mode = "CURRENT_GW_PLUS_3"
                opt_res = optimizer.solve_squad_selection(
                    mode=generation_mode,
                    current_gw=int(actionable_gw),
                    total_budget=1000,
                    max_players_per_team=3,
                    projection_source="internal",
                )
            if not opt_res or len(opt_res.get("starting_11", [])) != 11 or len(opt_res.get("bench", [])) != 4:
                raise RuntimeError("SquadOptimizer failed to generate a legal 15-player fictional demonstration squad.")

            starter_ids = [int(p["id"]) for p in opt_res["starting_11"]]
            bench_ids = [int(p["id"]) for p in opt_res["bench"]]
            ordered_ids = starter_ids + bench_ids
            captain_id = int(opt_res["captain"]["id"]) if opt_res.get("captain") else starter_ids[0]
            vice_captain_id = int(opt_res["vice_captain"]["id"]) if opt_res.get("vice_captain") else starter_ids[1]

            val_info = validate_fictional_squad(
                db=db,
                player_ids=ordered_ids,
                starter_ids=starter_ids,
                captain_id=captain_id,
                vice_captain_id=vice_captain_id,
                budget_limit=1000,
            )

            # Seed fictional UserSquad + UserPick rows (unlinked to any real manager; NO invented snapshots!)
            db.query(UserPick).delete()
            db.query(UserSquad).delete()
            db.flush()

            demo_squad = UserSquad(
                name=PUBLIC_DEMO_TEAM_NAME,
                fpl_entry_id=None,
                bank=int(val_info["bank"]),
                free_transfers=PUBLIC_DEMO_FREE_TRANSFERS,
                active_chip="none",
            )
            db.add(demo_squad)
            db.flush()

            for idx, pid in enumerate(ordered_ids, start=1):
                is_cap = (pid == captain_id)
                is_vc = (pid == vice_captain_id)
                mult = 2 if is_cap else (1 if idx <= 11 else 0)
                db.add(
                    UserPick(
                        squad_id=demo_squad.id,
                        player_id=pid,
                        position=idx,
                        is_captain=is_cap,
                        is_vice_captain=is_vc,
                        multiplier=mult,
                    )
                )

            now_utc = datetime.utcnow()
            for key in ("fpl_api", "season_metadata", "player_data", "projections"):
                rec = db.query(SystemSyncState).filter(SystemSyncState.key == key).first()
                if rec is None:
                    rec = SystemSyncState(key=key)
                    db.add(rec)
                rec.sync_status = "HEALTHY"
                rec.error_message = None
                rec.last_successful_sync = now_utc
                rec.updated_at = now_utc

            persisted_proj_rows = db.query(PlayerProjection).filter(PlayerProjection.source == "internal").count()
            meta_payload = {
                "demo_kind": "public_snapshot",
                "manager_name": PUBLIC_DEMO_MANAGER_NAME,
                "team_name": PUBLIC_DEMO_TEAM_NAME,
                "initialized_at": now_utc.isoformat() + "Z",
                "confirmed_gw": int(confirmed_gw) if confirmed_gw else None,
                "actionable_gw": int(actionable_gw),
                "projection_horizon": [int(actionable_gw), int(end_gw)],
                "reference_squad": {
                    "player_ids": ordered_ids,
                    "starter_ids": starter_ids,
                    "bench_ids": bench_ids,
                    "captain_id": captain_id,
                    "vice_captain_id": vice_captain_id,
                    "total_cost": int(val_info["total_cost"]),
                    "bank": int(val_info["bank"]),
                    "free_transfers": PUBLIC_DEMO_FREE_TRANSFERS,
                    "formation": val_info["formation"],
                    "generation_mode": generation_mode,
                    "solver_status": opt_res.get("solver_status", "OPTIMAL"),
                },
                "counts": {
                    "teams": teams_count,
                    "players": players_count,
                    "gameweeks": gws_count,
                    "fixtures": fixtures_count,
                    "projections": persisted_proj_rows,
                    "user_picks": 15,
                    "snapshots": 0,
                },
            }

            meta_rec = db.query(SystemSyncState).filter(SystemSyncState.key == PUBLIC_SNAPSHOT_META_KEY).first()
            if meta_rec is None:
                meta_rec = SystemSyncState(key=PUBLIC_SNAPSHOT_META_KEY)
                db.add(meta_rec)
            meta_rec.sync_status = "PUBLIC_SNAPSHOT"
            meta_rec.error_message = json.dumps(meta_payload)
            meta_rec.last_successful_sync = now_utc
            meta_rec.updated_at = now_utc

            db.commit()

            return {
                "db_path": target_path,
                "database_url": snap_url,
                "demo_kind": "public_snapshot",
                "manager_name": PUBLIC_DEMO_MANAGER_NAME,
                "team_name": PUBLIC_DEMO_TEAM_NAME,
                "fpl_entry_id": None,
                "confirmed_gw": int(confirmed_gw) if confirmed_gw else None,
                "actionable_gw": int(actionable_gw),
                "projection_horizon": [int(actionable_gw), int(end_gw)],
                "reference_squad": meta_payload["reference_squad"],
                "counts": meta_payload["counts"],
                "projections_computed": proj_count,
            }
        finally:
            db.close()
            snap_engine.dispose()
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def serve_public_snapshot(
    db_path: Optional[str] = None,
    host: str = "127.0.0.1",
    port: int = 8011,
) -> None:
    """
    Launch the real FastAPI backend + frontend dashboard strictly offline against
    the dedicated local real-player public snapshot database.
    """
    target_path = resolve_public_snapshot_db_path(db_path)

    if not os.path.exists(target_path):
        raise FileNotFoundError(
            f"Public snapshot database not found at '{target_path}'. "
            "Run `python -m backend.demo init-public-snapshot` first."
        )

    snap_url = build_public_snapshot_database_url(target_path)

    # Strict offline serving isolation: no .env, no personal entry ID, no outbound FPL API calls
    os.environ["FPL_DEMO_MODE"] = "true"
    os.environ["FPL_DEMO_KIND"] = "public_snapshot"
    os.environ["DATABASE_URL"] = snap_url
    os.environ.pop("FPL_ENTRY_ID", None)
    os.environ["ENABLE_OFFLINE_PRICE_FALLBACK"] = "true"

    print("[demo] Launching FPL Decision Engine in ISOLATED PUBLIC-DATA SNAPSHOT DEMO MODE")
    print(f"[demo]   Snapshot DB  : {target_path}")
    print(f"[demo]   Demo Identity: {PUBLIC_DEMO_TEAM_NAME} ({PUBLIC_DEMO_MANAGER_NAME} — Fictional, Unlinked)")
    print("[demo]   Live FPL API : DISABLED (strict offline serving from local snapshot)")
    print(f"[demo]   Dashboard    : http://{host}:{port}/")

    import uvicorn

    uvicorn.run("backend.main:app", host=host, port=port, reload=False)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.demo",
        description="Isolated demo database initializers (synthetic & local public-snapshot) and offline launchers.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create and seed the dedicated synthetic demo SQLite database.")
    p_init.add_argument("--db-path", default=None, help=f"Demo SQLite path (default: {DEFAULT_DEMO_DB_PATH})")
    p_init.add_argument(
        "--reset",
        action="store_true",
        help="Explicitly delete and recreate an existing dedicated synthetic demo database.",
    )

    p_serve = sub.add_parser("serve", help="Start the real application in isolated demo mode (synthetic by default).")
    p_serve.add_argument("--db-path", default=None, help=f"Demo SQLite path (default: {DEFAULT_DEMO_DB_PATH})")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    p_serve.add_argument(
        "--init",
        action="store_true",
        help="Initialize the synthetic demo database automatically if it does not yet exist (never overwrites).",
    )
    p_serve.add_argument(
        "--public-snapshot",
        action="store_true",
        help="Serve the local real-player public snapshot database instead of the synthetic database.",
    )

    p_pub_init = sub.add_parser(
        "init-public-snapshot",
        help="Fetch public FPL player/fixture data locally, run real projections, and seed the public-snapshot DB.",
    )
    p_pub_init.add_argument(
        "--db-path",
        default=None,
        help=f"Public snapshot SQLite path (default: {DEFAULT_PUBLIC_SNAPSHOT_DB_PATH})",
    )
    p_pub_init.add_argument(
        "--reset",
        action="store_true",
        help="Explicitly delete and recreate an existing public-snapshot database.",
    )
    p_pub_init.add_argument(
        "--horizon",
        type=int,
        default=7,
        help="Number of upcoming gameweeks to project (default: 7).",
    )

    p_pub_serve = sub.add_parser(
        "serve-public-snapshot",
        help="Serve the real application strictly offline against the local public-snapshot database.",
    )
    p_pub_serve.add_argument(
        "--db-path",
        default=None,
        help=f"Public snapshot SQLite path (default: {DEFAULT_PUBLIC_SNAPSHOT_DB_PATH})",
    )
    p_pub_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_pub_serve.add_argument("--port", type=int, default=8011, help="Bind port (default: 8011)")

    args = parser.parse_args(argv)
    if args.command == "init":
        info = init_demo_database(db_path=args.db_path, reset=args.reset, run_projections=True)
        print(f"[demo] Synthetic demo database ready at: {info['db_path']}")
        print(f"[demo] Seeded entities: {info['counts']}")
        return 0
    if args.command == "serve":
        if args.public_snapshot:
            serve_public_snapshot(db_path=args.db_path, host=args.host, port=args.port)
            return 0
        serve_demo(
            db_path=args.db_path,
            host=args.host,
            port=args.port,
            init_if_missing=args.init,
        )
        return 0
    if args.command == "init-public-snapshot":
        info = init_public_snapshot_database(
            db_path=args.db_path,
            reset=args.reset,
            horizon_gws=args.horizon,
        )
        print(f"[demo] Public-data snapshot database ready at: {info['db_path']}")
        print(f"[demo] Fictional identity : {info['team_name']} ({info['manager_name']}, unlinked)")
        print(f"[demo] Gameweek context   : confirmed GW{info['confirmed_gw']} -> planning GW{info['actionable_gw']} (horizon GW{info['projection_horizon'][0]}..GW{info['projection_horizon'][1]})")
        print(f"[demo] Reference squad    : {info['reference_squad']['formation']} | Cost £{info['reference_squad']['total_cost']/10:.1f}m | Bank £{info['reference_squad']['bank']/10:.1f}m | {info['reference_squad']['free_transfers']} FT ({info['reference_squad']['generation_mode']})")
        print(f"[demo] Seeded counts      : {info['counts']}")
        return 0
    if args.command == "serve-public-snapshot":
        serve_public_snapshot(db_path=args.db_path, host=args.host, port=args.port)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
