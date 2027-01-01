import logging
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base
from backend.config import settings

logger = logging.getLogger("fpl_database")

# Configure SQLite vs PostgreSQL connect args
connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args["check_same_thread"] = False
    connect_args["timeout"] = 30.0  # 30s busy_timeout

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    echo=False
)

if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=30000;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()


def ensure_schema_and_deduplicate(target_engine=None) -> int:
    """
    Safely migrate SQLite schema (fixtures.started, fixtures.finished_provisional)
    and deduplicate gameweek_team_snapshots before enforcing uix_entry_gw_snapshot.
    Returns the number of duplicate snapshot rows removed.
    """
    eng = target_engine or engine
    removed_duplicates = 0
    if not str(eng.url).startswith("sqlite"):
        return removed_duplicates

    with eng.begin() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table';")
            ).fetchall()
        }

        if "fixtures" in tables:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(fixtures);")).fetchall()
            }
            if "started" not in cols:
                conn.execute(text("ALTER TABLE fixtures ADD COLUMN started BOOLEAN DEFAULT 0;"))
            if "finished_provisional" not in cols:
                conn.execute(text("ALTER TABLE fixtures ADD COLUMN finished_provisional BOOLEAN DEFAULT 0;"))

            conn.execute(
                text(
                    "UPDATE fixtures SET started = 1 "
                    "WHERE COALESCE(started, 0) = 0 AND (COALESCE(minutes, 0) > 0 OR COALESCE(finished, 0) = 1 OR team_h_score IS NOT NULL);"
                )
            )
            conn.execute(
                text(
                    "UPDATE fixtures SET finished_provisional = 1 "
                    "WHERE COALESCE(finished_provisional, 0) = 0 AND COALESCE(finished, 0) = 1;"
                )
            )

        if "gameweek_team_snapshots" in tables:
            # Find duplicate (fpl_entry_id, gameweek_id) pairs and keep the best row (is_final DESC, id DESC)
            dup_groups = conn.execute(
                text(
                    "SELECT fpl_entry_id, gameweek_id, COUNT(*) AS cnt "
                    "FROM gameweek_team_snapshots "
                    "GROUP BY fpl_entry_id, gameweek_id "
                    "HAVING COUNT(*) > 1;"
                )
            ).fetchall()

            for eid, gw_id, _ in dup_groups:
                if eid is None:
                    rows = conn.execute(
                        text(
                            "SELECT id FROM gameweek_team_snapshots "
                            "WHERE fpl_entry_id IS NULL AND gameweek_id = :gw "
                            "ORDER BY COALESCE(is_final, 0) DESC, id DESC;"
                        ),
                        {"gw": gw_id},
                    ).fetchall()
                else:
                    rows = conn.execute(
                        text(
                            "SELECT id FROM gameweek_team_snapshots "
                            "WHERE fpl_entry_id = :eid AND gameweek_id = :gw "
                            "ORDER BY COALESCE(is_final, 0) DESC, id DESC;"
                        ),
                        {"eid": eid, "gw": gw_id},
                    ).fetchall()

                ids_to_delete = [r[0] for r in rows[1:]]
                for del_id in ids_to_delete:
                    conn.execute(
                        text("DELETE FROM gameweek_team_snapshots WHERE id = :id;"),
                        {"id": del_id},
                    )
                    removed_duplicates += 1

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uix_entry_gw_snapshot "
                    "ON gameweek_team_snapshots (fpl_entry_id, gameweek_id);"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uix_unlinked_gw_snapshot "
                    "ON gameweek_team_snapshots (gameweek_id) "
                    "WHERE fpl_entry_id IS NULL;"
                )
            )

        if "user_picks" in tables:
            # Remove any legacy duplicate (squad_id, player_id) or (squad_id, position) rows before enforcing uniqueness
            conn.execute(
                text(
                    "DELETE FROM user_picks WHERE id NOT IN ("
                    "SELECT MAX(id) FROM user_picks GROUP BY squad_id, player_id);"
                )
            )
            conn.execute(
                text(
                    "DELETE FROM user_picks WHERE id NOT IN ("
                    "SELECT MAX(id) FROM user_picks GROUP BY squad_id, position);"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uix_user_pick_squad_player "
                    "ON user_picks (squad_id, player_id);"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uix_user_pick_squad_position "
                    "ON user_picks (squad_id, position);"
                )
            )

        # Additive Phase 3D schema migration: players.starts + immutable archive & actuals tables
        if "players" in tables:
            p_cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(players);")).fetchall()
            }
            if "starts" not in p_cols:
                conn.execute(text("ALTER TABLE players ADD COLUMN starts INTEGER DEFAULT NULL;"))

    # Create any newly added SQLAlchemy tables (additive only; never alters/drops existing tables)
    import backend.models  # noqa: F401
    Base.metadata.create_all(bind=eng)

    # Install SQLite immutability triggers and canonical champion uniqueness index
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uix_canonical_champion_per_gw "
                "ON prediction_runs (season, anchor_gw) "
                "WHERE is_canonical_champion = 1;"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_pfp_immutable_update "
                "BEFORE UPDATE ON player_fixture_predictions "
                "BEGIN "
                "    SELECT RAISE(ABORT, 'player_fixture_predictions is immutable'); "
                "END;"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_pfp_immutable_delete "
                "BEFORE DELETE ON player_fixture_predictions "
                "BEGIN "
                "    SELECT RAISE(ABORT, 'player_fixture_predictions is immutable'); "
                "END;"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_pr_finalized_immutable_update "
                "BEFORE UPDATE ON prediction_runs "
                "WHEN OLD.is_finalized = 1 "
                "BEGIN "
                "    SELECT RAISE(ABORT, 'finalized prediction_runs row is immutable'); "
                "END;"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_pr_finalized_immutable_delete "
                "BEFORE DELETE ON prediction_runs "
                "WHEN OLD.is_finalized = 1 "
                "BEGIN "
                "    SELECT RAISE(ABORT, 'finalized prediction_runs row cannot be deleted'); "
                "END;"
            )
        )

    return removed_duplicates


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        try:
            db.rollback()
        except Exception:
            pass
        db.close()
