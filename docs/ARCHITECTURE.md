# System Architecture

This document describes the verified runtime architecture, execution paths, and
key engineering decisions of the **FPL Decision Engine**.

---

## 1. Architectural Overview

The FPL Decision Engine is a single-host, full-stack decision-support system for
Fantasy Premier League (FPL). It combines:

- **Backend API & Computation Host:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy
  2.x, SQLite (WAL mode; optional PostgreSQL via `DATABASE_URL`).
- **Statistical & ML Projection Pipeline:** Chronological rolling actuals
  features, Empirical-Bayes team strength and attacking/bonus/saves shrinkage,
  Analytical Team Poisson clean sheets and goals-conceded penalties, 2026/27
  Poisson DEFCON probabilities, and a four-model LightGBM minutes interface with
  an automatic deterministic baseline fallback (`expected_minutes_baseline_v1`).
- **Mathematical Optimisation:** Google OR-Tools (`pywraplp` CBC/SCIP) Mixed-
  Integer Linear Programming (MILP) for 15-player squad optimisation and joint
  multi-transfer planning, paired with exact combinatorial lineup and auto-sub
  waterfall evaluation.
- **Zero-Write Live Matchday Layer (P1–P3):** Single-flight, adaptive-cadence
  in-memory polling over official live player points and fixture states,
  enriched with per-fixture provisional bonus/BPS estimation without ever
  writing to the database.
- **Frontend SPA:** React 19, TypeScript, Vite, TanStack Query, Zod runtime
  schema validation, and Tailwind CSS v4 with 100% self-hosted SIL OFL 1.1
  typography and procedural club kit SVGs.

No LLM, generative AI SDK, or autonomous agent executes in the production
runtime.

---

## 2. C4 Architecture Diagrams

Editable draw.io XML sources live in [`docs/diagrams/src/`](diagrams/src/).

### Level 1 — System Context

![C4 Level 1 — System Context](diagrams/c4-l1-system-context.svg)

*Source:* [`docs/diagrams/src/c4-l1-system-context.drawio`](diagrams/src/c4-l1-system-context.drawio)

### Level 2 — Container Architecture

![C4 Level 2 — Container Architecture](diagrams/c4-l2-container-architecture.svg)

*Source:* [`docs/diagrams/src/c4-l2-container-architecture.drawio`](diagrams/src/c4-l2-container-architecture.drawio)

### Level 3 — Projection & ML Components

![C4 Level 3 — Projection & ML Components](diagrams/c4-l3-projection-ml-components.svg)

*Source:* [`docs/diagrams/src/c4-l3-projection-ml-components.drawio`](diagrams/src/c4-l3-projection-ml-components.drawio)

### Level 3 — Optimisation & Decision Components

![C4 Level 3 — Optimisation & Decision Components](diagrams/c4-l3-optimization-decision-components.svg)

*Source:* [`docs/diagrams/src/c4-l3-optimization-decision-components.drawio`](diagrams/src/c4-l3-optimization-decision-components.drawio)

### Sync Write Path vs Zero-Write Live Data Flow

![Sync Write Path vs Zero-Write Live Data Flow](diagrams/sync-vs-live-data-flow.svg)

*Source:* [`docs/diagrams/src/sync-vs-live-data-flow.drawio`](diagrams/src/sync-vs-live-data-flow.drawio)

---

## 3. Verified Runtime Execution Paths

### 3.1 Application Entry Points
- **Standard Server:** `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`
  - Mounts `web/dist/` (or `web/public/static/`) and serves the React SPA on `/`
    and `/{full_path:path}` alongside `46` OpenAPI REST endpoints.
  - Startup runs additive schema/trigger verification via
    `ensure_schema_and_deduplicate()` in `backend/database.py`.
- **Database Initialisation:** `python -m backend.init_db` creates all 12
  SQLAlchemy tables; FastAPI startup (`ensure_schema_and_deduplicate()` in
  `backend/database.py`) installs the 4 SQLite immutability triggers and
  canonical uniqueness indexes.
- **Isolated Synthetic Demo Mode:** `python -m backend.demo serve --init --port 8000`
  - Sets `FPL_DEMO_MODE=true`, locks `FPL_ENTRY_ID=100001`, targets
    `demo_data/fpl_demo_synthetic.db`, refuses to touch `fpl_engine.db` or
    `.env`, and disables all outbound FPL API requests.

### 3.2 Manual Write Path (`POST /api/v1/season/sync`)
1. Acquires process-wide `_SEASON_SYNC_LOCK` (`threading.RLock` with 2-second
   deduplication window) inside `SeasonStateManager`.
2. Fetches `/bootstrap-static/`, `/fixtures/`, and configured manager endpoints
   via `FPLDataIngestion`.
3. Ingests finalized, `data_checked=True` gameweek actuals into
   `player_fixture_actuals` (`ActualsIngestion`) — never live/provisional rows.
4. Recomputes Empirical-Bayes team attack/defence ratings (`TeamRatingCalculator`).
5. Runs `ProjectionEngine.run_projections()` across the active horizon, writing
   serving rows to `player_projections` and an append-only snapshot to
   `prediction_runs` + `player_fixture_predictions`.
6. Updates `gameweek_team_snapshots` and runs P1 transfer reconciliation via
   `UserSquadManager.sync_from_confirmed_fpl(force_overwrite_draft=False)`,
   preserving local editable draft selections and lineup order.

### 3.3 Read-Only Serving & Live Matchday Path (`GET /api/v1/*`)
- All `GET` endpoints strictly enforce zero database writes and zero DDL.
- Live scoring endpoints (`GET /api/v1/fpl/live/{gw}` and
  `GET /api/v1/user-squad/gameweek/{gw}`) delegate to the process-wide
  `LiveMatchdayRefresher` singleton, which coalesces concurrent upstream fetches
  per gameweek and overlays enriched live points and fixture states in memory.

---

## 4. Major Architectural Decisions

| Decision | Choice Made | Rationale |
| --- | --- | --- |
| **Write vs Live Isolation** | Manual `POST /api/v1/season/sync` writes SQLite; automatic live polling is 100% in-memory. | Prevents SQLite write-lock contention during matchdays, keeps provisional live points out of `player_fixture_actuals`, and prevents unintended projection churn. |
| **Official vs Editable Draft Split** | `gameweek_team_snapshots` stores official confirmed GW picks; `user_squads`/`user_picks` stores the local editable draft. | Managers can experiment with transfers, lineups, and captaincy freely without corrupting historical snapshots or having official syncs overwrite draft work. |
| **Immutable Forecast Archive** | SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers on `player_fixture_predictions` and finalized `prediction_runs`. | Enables honest post-GW forecast verification and guarantees historical pre-deadline predictions cannot be retroactively altered. |
| **Unbundled Pretrained Weights** | First-party inference code + deterministic `expected_minutes_baseline_v1` fallback included; 4 LightGBM `.pkl` weights excluded from public repo. | Avoids redistributing weights derived from third-party datasets whose redistribution rights are unverified while keeping the entire application reproducible. |
| **Single-Host Static Serving** | FastAPI serves built `web/dist/` directly in production/Docker; Vite dev proxy used only in local frontend development. | Simplifies deployment to one container/process with zero reverse-proxy overhead. |
| **Zero-Auth Public FPL API** | Read-only public GET endpoints only; no FPL passwords or session cookies. | Eliminates credential storage risk and ensures the engine can never mutate a user's live FPL account. |
