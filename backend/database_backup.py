import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Iterable, Optional

PERSONAL_SQUAD_TABLES = (
    "user_squads",
    "user_picks",
    "gameweek_team_snapshots",
)

CORE_PARITY_TABLES = (
    "teams",
    "players",
    "gameweeks",
    "fixtures",
    "player_projections",
    "user_squads",
    "user_picks",
    "gameweek_team_snapshots",
)


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_tables_readonly(db_path: Path, tables: Iterable[str] = PERSONAL_SQUAD_TABLES) -> Dict[str, Any]:
    """Compute deterministic SHA-256 hashes and row counts for selected tables using read-only SQLite URI."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        existing = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        out: Dict[str, Any] = {}
        for tbl in tables:
            if tbl not in existing:
                out[tbl] = {"exists": False, "row_count": 0, "sha256": None}
                continue
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({tbl});").fetchall()]
            order_col = "id" if "id" in cols else cols[0]
            rows = con.execute(f"SELECT * FROM {tbl} ORDER BY {order_col};").fetchall()
            h = hashlib.sha256()
            h.update(json.dumps(cols).encode("utf-8"))
            for row in rows:
                h.update(json.dumps(list(row), default=str, ensure_ascii=False).encode("utf-8"))
                h.update(b"\n")
            out[tbl] = {
                "exists": True,
                "row_count": len(rows),
                "sha256": h.hexdigest(),
            }
        return out
    finally:
        con.close()


def create_verified_backup(
    source_db: Path,
    dest_db: Path,
    parity_tables: Iterable[str] = CORE_PARITY_TABLES,
) -> Dict[str, Any]:
    """
    Create an atomic, WAL-safe SQLite online backup using sqlite3.Connection.backup()
    reading source_db strictly via mode=ro URI, then verify PRAGMA integrity_check
    and table row-count / personal-squad SHA-256 parity.
    """
    source_db = Path(source_db).resolve()
    dest_db = Path(dest_db).resolve()
    if source_db == dest_db:
        raise ValueError("Refusing to back up a SQLite database onto itself.")
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    if dest_db.exists():
        dest_db.unlink()

    src_con = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
    dst_con = sqlite3.connect(str(dest_db))
    try:
        src_con.backup(dst_con)
        dst_con.commit()
    finally:
        dst_con.close()
        src_con.close()

    # Verify integrity on destination
    chk_con = sqlite3.connect(f"file:{dest_db}?mode=ro", uri=True)
    try:
        integrity = chk_con.execute("PRAGMA integrity_check;").fetchone()[0]
    finally:
        chk_con.close()

    if str(integrity).lower() != "ok":
        raise RuntimeError(f"SQLite backup integrity_check failed: {integrity}")

    src_hashes = hash_tables_readonly(source_db, parity_tables)
    dst_hashes = hash_tables_readonly(dest_db, parity_tables)

    mismatches = {}
    for tbl in parity_tables:
        if src_hashes[tbl]["row_count"] != dst_hashes[tbl]["row_count"]:
            mismatches[tbl] = {
                "src_rows": src_hashes[tbl]["row_count"],
                "dst_rows": dst_hashes[tbl]["row_count"],
            }
        elif tbl in PERSONAL_SQUAD_TABLES and src_hashes[tbl]["sha256"] != dst_hashes[tbl]["sha256"]:
            mismatches[tbl] = {
                "src_sha256": src_hashes[tbl]["sha256"],
                "dst_sha256": dst_hashes[tbl]["sha256"],
            }

    if mismatches:
        raise RuntimeError(f"Backup parity check failed: {mismatches}")

    return {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_db": str(source_db),
        "dest_db": str(dest_db),
        "dest_size_bytes": dest_db.stat().st_size,
        "dest_sha256": compute_file_sha256(dest_db),
        "integrity_check": integrity,
        "table_parity": {t: dst_hashes[t]["row_count"] for t in parity_tables},
        "personal_squad_hashes": {t: dst_hashes[t]["sha256"] for t in PERSONAL_SQUAD_TABLES},
    }


def verify_personal_squad_unchanged(
    db_path: Path,
    baseline_hashes: Dict[str, Optional[str]],
) -> Dict[str, Any]:
    """Verify personal squad tables have not changed compared to baseline SHA-256 hashes."""
    current = hash_tables_readonly(db_path, PERSONAL_SQUAD_TABLES)
    diffs = {}
    for tbl in PERSONAL_SQUAD_TABLES:
        expected = baseline_hashes.get(tbl)
        actual = current[tbl]["sha256"]
        if expected != actual:
            diffs[tbl] = {"expected": expected, "actual": actual}
    return {
        "unchanged": len(diffs) == 0,
        "diffs": diffs,
        "current_hashes": {t: current[t]["sha256"] for t in PERSONAL_SQUAD_TABLES},
    }
