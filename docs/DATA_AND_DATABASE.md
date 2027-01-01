# Data Model & Database Design

The persistence layer uses **SQLAlchemy 2.x** with **SQLite in WAL mode** by
default (`fpl_engine.db`) and optional PostgreSQL support via `DATABASE_URL`.
All 12 tables are defined in [`backend/models.py`](../backend/models.py) and
managed by [`backend/database.py`](../backend/database.py).

---

## 1. SQLite Concurrency & Safety Configuration

When `DATABASE_URL` starts with `sqlite`, `backend/database.py` applies the
following connection arguments and per-connection `PRAGMA` settings on every
connect event:

- `check_same_thread = False` and `timeout = 30.0` (SQLAlchemy connect args)
- `PRAGMA journal_mode=WAL;` — allows concurrent readers during sync writes
- `PRAGMA busy_timeout=30000;` — 30-second lock wait before raising busy errors
- `PRAGMA synchronous=NORMAL;` — WAL-safe durability/performance balance
- `PRAGMA foreign_keys=ON;` — enforces referential integrity across foreign keys

Every FastAPI `get_db()` dependency rolls back uncommitted state on teardown and
closes the session cleanly.

---

## 2. Complete Table Inventory (All 12 Tables)

### Core Reference & Season Data

| # | Table | Primary Key | Key Foreign Keys | Key Constraints / Indexes | Purpose |
| --- | --- | --- | --- | --- | --- |
| 1 | `teams` | `id` (FPL team ID) | — | `ix_teams_id` | 20 clubs with official and Empirical-Bayes home/away attack & defence ratings (`strength_attack_*`, `strength_defence_*`). |
| 2 | `players` | `id` (FPL element ID) | `team_id -> teams.id` | `ix_players_id`, `ix_players_web_name` | Current player metadata, price in tenths (`now_cost`), availability (`status`, `chance_of_playing_next_round`), cumulative season stats, `starts`, `expected_goals`, `expected_assists`, and 2026/27 `defensive_contributions`. |
| 3 | `gameweeks` | `id` (1–38) | — | `ix_gameweeks_id` | Official GW deadlines, average/highest scores, and progression flags (`is_previous`, `is_current`, `is_next`, `finished`, `data_checked`). |
| 4 | `fixtures` | `id` (FPL fixture ID) | `event_id -> gameweeks.id`, `team_h_id -> teams.id`, `team_a_id -> teams.id` | `ix_fixtures_id` | Schedule, kickoff UTC, scores, FDR (`team_h_difficulty`, `team_a_difficulty`), and status flags (`started`, `finished`, `finished_provisional`, `minutes`). |
| 5 | `system_sync_state` | `id` | — | `UNIQUE(key)` | Tracks per-component sync health (`fpl_api`, `season_metadata`, `player_data`, `fixture_actuals`, `manager_history`, `current_team`, `projections`) plus local draft metadata keys. |

### Manager Squad, Draft & Official History

| # | Table | Primary Key | Key Foreign Keys | Key Constraints / Indexes | Purpose |
| --- | --- | --- | --- | --- | --- |
| 6 | `user_squads` | `id` | — | `ix_user_squads_id` | Singleton local editable draft squad state: linked `fpl_entry_id`, `bank` (tenths), `free_transfers`, and draft `active_chip`. |
| 7 | `user_picks` | `id` | `squad_id -> user_squads.id`, `player_id -> players.id` | `uix_user_pick_squad_player(squad_id, player_id)`, `uix_user_pick_squad_position(squad_id, position)`, `CHECK(position >= 1 AND position <= 15)` | Ordered 15-player editable draft lineup (`position` 1–11 starters, 12–15 bench), captain, vice-captain, and multiplier. |
| 8 | `gameweek_team_snapshots` | `id` | `gameweek_id -> gameweeks.id` | `uix_entry_gw_snapshot(fpl_entry_id, gameweek_id)`, partial `uix_unlinked_gw_snapshot(gameweek_id) WHERE fpl_entry_id IS NULL` | Official confirmed GW team snapshots (`picks_json`, `starting_xi_ids`, `bench_ids`, captain/VC, active chip, points breakdown, transfers/hits, rank, bank, team value, `is_final`). |

### Projections, Immutable Forecast Archive & Observed Actuals

| # | Table | Primary Key | Key Foreign Keys | Key Constraints / Indexes | Purpose |
| --- | --- | --- | --- | --- | --- |
| 9 | `player_projections` | `id` | `player_id -> players.id`, `gameweek_id -> gameweeks.id` | `uix_player_gw_source(player_id, gameweek_id, source)` | Latest serving GW-level `expected_minutes` and `expected_points` per player/GW/source (fast query table for UI & optimiser). |
| 10 | `prediction_runs` | `run_id` (`VARCHAR(64)`) | — | Partial unique `uix_canonical_champion_per_gw(season, anchor_gw) WHERE is_canonical_champion = 1` | Append-only metadata for each projection run (`season`, `anchor_gw`, `end_gw`, `run_type`, `validity_tier`, `is_finalized`, `model_version`, `calibration_version`, SHA-256 hashes of config/artifacts/source, `rows_written`). |
| 11 | `player_fixture_predictions` | `(run_id, player_id, gameweek_id, fixture_id)` | `run_id -> prediction_runs.run_id`, `player_id -> players.id`, `gameweek_id -> gameweeks.id` | `ix_pfp_season_gw_player`, `ix_pfp_run_horizon` | Immutable fixture-level forecast breakdown (`fixture_id = 0` for Blank GWs): snapshot price/status, `p_start`, `p_60_plus`, `p_zero`, unconstrained & reconciled `expected_minutes`, `expected_goals`, `expected_assists`, `cs_probability`, all 9 xP components, `raw_xp`, `calibrated_xp`. |
| 12 | `player_fixture_actuals` | `(season, player_id, fixture_id)` | `player_id -> players.id`, `gameweek_id -> gameweeks.id` | `ix_pfa_player_kickoff(season, player_id, kickoff_time_utc)`, `ix_pfa_season_gw_team(season, gameweek_id, team_id)` | Finalized per-fixture observed match log (including `0`-minute rostered rows for club matches), used for leakage-free rolling features (`kickoff_time_utc < cutoff`) and post-GW forecast evaluation. |

---

## 3. Immutable Prediction Archive & SQLite Triggers

`ensure_schema_and_deduplicate()` in [`backend/database.py`](../backend/database.py)
installs four SQLite triggers and one partial unique index to enforce strict
append-only auditability:

1. `trg_pfp_immutable_update` — `BEFORE UPDATE ON player_fixture_predictions`: raises `ABORT ('player_fixture_predictions is immutable')`.
2. `trg_pfp_immutable_delete` — `BEFORE DELETE ON player_fixture_predictions`: raises `ABORT ('player_fixture_predictions is immutable')`.
3. `trg_pr_finalized_immutable_update` — `BEFORE UPDATE ON prediction_runs WHEN OLD.is_finalized = 1`: raises `ABORT ('finalized prediction_runs row is immutable')`.
4. `trg_pr_finalized_immutable_delete` — `BEFORE DELETE ON prediction_runs WHEN OLD.is_finalized = 1`: raises `ABORT ('finalized prediction_runs row cannot be deleted')`.
5. `uix_canonical_champion_per_gw` — `UNIQUE INDEX ON prediction_runs (season, anchor_gw) WHERE is_canonical_champion = 1`: guarantees at most one canonical pre-deadline champion forecast per `(season, anchor_gw)`.

---

## 4. Actuals vs Projections Separation

| Dimension | Forecasts (`player_fixture_predictions` / `player_projections`) | Finalized Actuals (`player_fixture_actuals`) | Live Matchday Scores (`LiveMatchdayRefresher`) |
| --- | --- | --- | --- |
| **Storage** | Persisted in SQLite (immutable archive + serving table) | Persisted in SQLite | **In-memory only** (never persisted) |
| **Eligibility** | Generated before or for upcoming/active GWs | Written **only** after `Gameweek.finished = True` and `Gameweek.data_checked = True` | Live or provisional fixtures during active GW |
| **Mutability** | Archive rows immutable once written | Idempotent upsert only on verified completed GWs | Overwritten in RAM on next successful upstream poll |
| **Downstream Use** | MILP optimisation, planner, UI xP | Chronological rolling features (`kickoff_time_utc < cutoff`) and Model Audit joins | Live My Team scoreboard & player cards |

---

## 5. Editable Draft vs Official Picks Separation

- **Official Confirmed Picks (`gameweek_team_snapshots`):** One authoritative row
  per `(fpl_entry_id, gameweek_id)` refreshed from `/entry/{id}/event/{gw}/picks/`.
  Historical gameweek snapshots are never mutated by draft edits.
- **Local Editable Draft (`user_squads` + `user_picks`):** Represents the
  manager's working plan for `next_actionable_gameweek`. Draft transfers,
  substitutions, captaincy changes, and applied transfer plans modify only the
  local draft.
- **Safe Reconciliation (P1):** When `UserSquadManager.sync_from_confirmed_fpl(force_overwrite_draft=False)`
  runs after an official deadline passes, it checks local draft transfer history
  against official `/entry/{id}/transfers/` records:
  - Verified prior-GW transfers already executed in the official squad are
    archived as `RECONCILED` and the authoritative free-transfer count is
    restored without overwriting the draft's lineup/bench order.
  - Genuine unconfirmed future transfers and any ambiguous transfer history are
    preserved rather than discarded.

---

## 6. Database Backups & Demo Isolation

- **WAL-Safe Backup Utility:** [`backend/database_backup.py`](../backend/database_backup.py)
  uses SQLite's online backup API (`sqlite3.Connection.backup`) to produce
  consistent backups without stopping readers.
- **Synthetic Demo Isolation:** [`backend/demo.py`](../backend/demo.py) enforces
  hard path guards (`assert_safe_demo_db_path()`) that refuse to open
  `fpl_engine.db`, `fpl_database.db`, `fpl_engine_test.db`, or anything inside
  `backups/`.
