# FPL Decision Engine

An open-source, full-stack decision-support and live matchday tracking engine
for **Fantasy Premier League (FPL)** built with **FastAPI**, **React 19**,
**SQLAlchemy / SQLite (WAL)**, **Statistical / LightGBM Projection Pipelines**,
and **Google OR-Tools MILP Optimisation**.

> **Important Public-Release Disclosure:** Pretrained LightGBM minutes model
> binaries (`models/minutes_*_v1.pkl`) and third-party historical FPL datasets
> are **not bundled** in this public repository because redistribution rights
> for the underlying third-party football training data have not been
> established. The complete first-party inference pipeline, deterministic
> minutes fallback (`expected_minutes_baseline_v1`), club-fixture minutes
> reconciliation, Empirical-Bayes and Analytical Poisson projection models,
> OR-Tools MILP solvers, P1–P3 live matchday refresher, and isolated synthetic
> demo mode work out of the box. See [`models/README.md`](models/README.md) and
> [`DATA_SOURCES.md`](DATA_SOURCES.md).

---

## 1. What It Is & The Problem It Solves

Managing an FPL squad over a 38-gameweek season involves coupled decisions under
strict combinatorial rules: budget and exact selling-price rules, 3-per-club
limits, 8 legal starting formations, ordered automatic-substitution waterfalls,
banked free transfers vs `-4` hit trade-offs, chip timing, mini-league rank
posture, and real-time matchday scoring where provisional bonus and unused
substitutes are frequently misrepresented.

**FPL Decision Engine** brings these workflows into one self-hosted system with:

- **Strict separation** between official confirmed FPL picks and a local
  editable draft workspace (syncing official FPL data never overwrites your
  planned draft transfers or lineup order).
- **Zero-write live matchday tracking** that updates live player points,
  fixture states, and provisional bonus/BPS estimates in memory without
  polluting finalized historical actuals or locking SQLite.
- **Exact mathematical optimisation** via Google OR-Tools MILP instead of
  greedy heuristics.
- **Auditability by design** via append-only, SQLite trigger-enforced immutable
  fixture-level prediction archives.

**Target Users & Intended Use:** Analytical FPL managers, sports-analytics
practitioners, and software engineers evaluating a production-structured
full-stack Python + TypeScript optimisation and forecasting architecture. The
application uses strictly **read-only public FPL API endpoints** and never asks
for FPL passwords, session cookies, or account write permissions.

---

## 2. Five Application Workspaces

| Workspace | Purpose | Demo Screenshot |
| --- | --- | --- |
| **My Team** | Toggle between **Official Confirmed Squad** and **Editable Draft**; inspect live matchday scores with adaptive polling and P3 provisional bonus/BPS indicators; run **Lineup Intelligence** (optimal XI, 6-permutation auto-sub bench ordering, captaincy risk/upside) and the **Multi-Transfer Planner**; apply or undo draft transfers safely. | [my-team.png](docs/screenshots/my-team.png) |
| **Squad Optimizer** | Solve optimal 15-player squads using Google OR-Tools MILP across 5 strategies (`CURRENT_GW_ONLY`, `CURRENT_GW_PLUS_3`, `LONG_TERM`, two-stage `STRONG_XI_DUMP_BENCH`, `BALANCED_BENCH`), Bench Boost mode, custom horizon weights, locks/bans, counterfactuals, and 3-squad comparisons. | [optimizer.png](docs/screenshots/optimizer.png) |
| **Mini-League Strategy** | Track classic mini-leagues with GW-aligned rival picks, live (`120s`) vs settled (`1800s`) TTL caching, `AUTO` / `DEFENSIVE` / `AGGRESSIVE` rank posture, effective ownership, captaincy threats, and differential targets. | [mini-league.png](docs/screenshots/mini-league.png) |
| **Player Explorer** | Search and filter all players by position, price, fixture runway, and multi-GW expected points, alongside current-GW projection leaders and per-player component breakdowns. | [player-explorer.png](docs/screenshots/player-explorer.png) |
| **Model Audit** | Inspect per-component expected-points diagnostics, known-player benchmarks, role competition / consensus sanity checks, and calibration metadata. | [model-audit.png](docs/screenshots/model-audit.png) |

### Preview (Isolated Synthetic Demo Mode)

![My Team Workspace — Synthetic Demo Mode](docs/screenshots/my-team.png)

![Squad Optimizer Workspace — OR-Tools MILP](docs/screenshots/optimizer.png)

---

## 3. Verified Technology Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, SQLite (WAL mode; optional PostgreSQL via `DATABASE_URL`).
- **Statistical & ML Engine:** NumPy, Pandas, SciPy, scikit-learn, LightGBM inference interface (`MinutesPredictor` + deterministic `expected_minutes_baseline_v1` fallback), Empirical-Bayes attacking/bonus/saves, Analytical Team Poisson clean sheets/goals conceded/2026–27 DEFCON.
- **Optimisation:** Google OR-Tools (`ortools.linear_solver.pywraplp` CBC/SCIP MILP).
- **Frontend:** React 19, TypeScript 5.8, Vite 6.2, TanStack Query v5, Zod v4, Tailwind CSS v4, Radix UI, Lucide Icons, 100% self-hosted **SIL OFL 1.1** fonts (**Space Grotesk**, **Space Mono**, **Fraunces**) and original procedural club kit SVGs.
- **Testing & Packaging:** Pytest, HTTPX, Vitest, Testing Library, Playwright, multi-stage Docker (`node:22-slim` + `python:3.11-slim`).
- **No Production LLM / Generative AI:** Zero LLMs, generative AI SDKs, or autonomous agents run in production.

---

## 4. Architecture Overview

Editable draw.io XML sources for all five diagrams live in
[`docs/diagrams/src/`](docs/diagrams/src/).

### C4 Level 1 — System Context
![C4 Level 1 — System Context](docs/diagrams/c4-l1-system-context.svg)

### C4 Level 2 — Container Architecture
![C4 Level 2 — Container Architecture](docs/diagrams/c4-l2-container-architecture.svg)

### Sync Write Path vs Zero-Write Live Data Flow
![Sync Write Path vs Zero-Write Live Data Flow](docs/diagrams/sync-vs-live-data-flow.svg)

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for C4 Level 3 component
diagrams (Projection/ML and Optimisation/Decision) and architectural decision
records.

---

## 5. Projection, Optimisation & Live Matchday Summary

### Projection & Machine Learning ([`docs/PROJECTION_METHODOLOGY.md`](docs/PROJECTION_METHODOLOGY.md))
- **Private Development vs Public Release Configuration:**
  - *Private development workflow:* Uses four offline-trained LightGBM minutes
    models (`minutes_start_v1.pkl`, `minutes_60plus_v1.pkl`,
    `minutes_zero_v1.pkl`, `minutes_regression_v1.pkl`) loaded from `models/`.
  - *Publicly reproducible release (default):* Pretrained `.pkl` binaries are
    not bundled; `MinutesPredictor` automatically falls back to deterministic
    `expected_minutes_baseline_v1` using observed prior-5-match rolling actuals
    and conservative position priors, with the legacy `price` slot locked to a
    neutral constant so price never biases minutes.
- Both configurations share identical downstream stages: club-fixture physical
  minutes reconciliation (`GKP <= 90m / 1 start`, `Outfield <= 900m / 10 starts`),
  Empirical-Bayes team ratings (`prior = 8` checked matches), single-stage
  Empirical-Bayes attacking & bonus, Analytical Team Poisson clean sheets &
  goals-conceded penalties, Empirical-Bayes Poisson GK saves, and 2026/27
  Poisson DEFCON (`DEF >= 10 CBIT`, `MID/FWD >= 12 CBIRT`).

### Mathematical Optimisation ([`docs/OPTIMIZATION_METHODOLOGY.md`](docs/OPTIMIZATION_METHODOLOGY.md))
- **Two-Stage Lexicographic Strong XI:** Stage 1 maximizes Starting XI +
  Captain (`Z1*`); Stage 2 locks `Z1*` and maximizes exact formation-constrained
  automatic-substitution bench utility with a `-1e-6 xP / £0.1m` cost tie-break.
- **Joint Multi-Transfer Planner (`0..K` transfers):** Optimizes simultaneous
  transfers against exact FPL selling-price budgets, `-4` hit costs,
  Wildcard/Free Hit rules, and banked free-transfer flexibility.
- **Lineup Intelligence:** Exact evaluation of all 8 legal FPL formations and
  all 6 outfield substitute permutations via exact auto-sub waterfall EV.

### Zero-Write Live Matchday Pipeline ([`docs/LIVE_MATCHDAY_ARCHITECTURE.md`](docs/LIVE_MATCHDAY_ARCHITECTURE.md))
- Single-flight per-GW `LiveMatchdayRefresher` fetches `/event/{gw}/live/` and
  `/fixtures/?event={gw}` atomically in memory with adaptive cadence (`50s`
  active TTL / `60s` frontend poll, `150s` provisional window, `600s`
  heartbeat, sleep until `KO - 2m`, stop on `ALL_FINISHED`) and pauses polling
  when the browser tab is hidden.
- Preserves `NOT_STARTED`, `LIVE`, `FINISHED_PROVISIONAL`, `FINISHED`, and
  `POSTPONED` semantics; distinguishes pending unused subs from genuine 0-point
  appearances; computes DGW-safe per-fixture BPS provisional bonus estimates
  without ever double-counting or mutating official `total_points`.

### Database & Persistence ([`docs/DATA_AND_DATABASE.md`](docs/DATA_AND_DATABASE.md))
- **12 SQLAlchemy tables** in SQLite WAL mode (`busy_timeout=30000`,
  `foreign_keys=ON`) with optional PostgreSQL support.
- Four SQLite triggers enforce strict immutability on
  `player_fixture_predictions` and finalized `prediction_runs`.

---

## 6. Quickstart & Synthetic Demo Mode

### Option A — Instant Isolated Synthetic Demo (Zero FPL API, Zero Personal Data)
```bash
python -m venv .venv
# Activate .venv, then:
pip install -r requirements.txt
cd web && npm ci && npm run build && cd ..

# Creates demo_data/fpl_demo_synthetic.db (Entry 100001 "Synthetic FC") and launches on :8000
python -m backend.demo serve --init --port 8000
```
Open `http://127.0.0.1:8000` (Swagger API docs at `http://127.0.0.1:8000/docs`).

### Option B — Local Mode with Your Own Public FPL Entry ID
```bash
cp .env.example .env
# Edit .env and set FPL_ENTRY_ID=<your_public_entry_id>
python -m backend.init_db
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
Click **Sync FPL** in the top navigation bar to perform an initial read-only
sync from the public FPL API.

### Option C — Docker Compose
```bash
cp .env.example .env   # optional: set FPL_ENTRY_ID
docker compose up --build
```
The multi-stage [`Dockerfile`](Dockerfile) builds and tests the React SPA in
`node:22-slim`, then serves it from a non-root `python:3.11-slim` container on
`http://localhost:8000` with a persistent `/app/data` SQLite volume.

---

## 7. Testing

```bash
# Backend tests (all isolated on temporary SQLite DBs; zero live FPL calls)
pip install -r requirements-dev.txt
pytest -v

# Frontend typecheck, unit/component tests, lint, and production build
cd web
npm run typecheck
npm run test
npm run lint
npm run build
```

See [`docs/DEVELOPMENT_AND_TESTING.md`](docs/DEVELOPMENT_AND_TESTING.md) for
focused suites and Playwright E2E instructions.

---

## 8. Documentation Pack

| Document | Contents |
| --- | --- |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System design, all 5 embedded C4 & data-flow diagrams, runtime paths, ADRs |
| [`docs/DATA_AND_DATABASE.md`](docs/DATA_AND_DATABASE.md) | All 12 tables, FKs, indexes, WAL config, immutability triggers, draft vs official |
| [`docs/PROJECTION_METHODOLOGY.md`](docs/PROJECTION_METHODOLOGY.md) | Team ratings, chronological features, W3-A minutes + fallback, EB & Poisson models |
| [`docs/OPTIMIZATION_METHODOLOGY.md`](docs/OPTIMIZATION_METHODOLOGY.md) | OR-Tools MILP, two-stage Strong XI, Balanced Squad, auto-sub waterfall, transfers & chips |
| [`docs/LIVE_MATCHDAY_ARCHITECTURE.md`](docs/LIVE_MATCHDAY_ARCHITECTURE.md) | P1/P2/P3 live state, single-flight cache, adaptive polling, BPS/DGW rules, zero-write guarantee |
| [`docs/API_REFERENCE.md`](docs/API_REFERENCE.md) | OpenAPI-validated catalogue of all 46 REST endpoints (+ 3 SPA routes = 49 total) |
| [`docs/FRONTEND_ARCHITECTURE.md`](docs/FRONTEND_ARCHITECTURE.md) | React 19 SPA, 5 workspaces, TanStack Query, Zod contracts, OFL typography |
| [`docs/DEVELOPMENT_AND_TESTING.md`](docs/DEVELOPMENT_AND_TESTING.md) | Prerequisites, local & Docker setup, demo CLI, pytest/Vitest/Playwright |
| [`docs/LIMITATIONS_AND_ROADMAP.md`](docs/LIMITATIONS_AND_ROADMAP.md) | Honest limitations (unbundled weights, manual sync, SQLite single-process, BPS uncertainty) & roadmap |
| [`models/README.md`](models/README.md) | Optional LightGBM discovery, why weights are omitted, deterministic fallback details |

---

## 9. Known Limitations

- Pretrained LightGBM `.pkl` weights are not bundled; the public release runs
  with the deterministic `expected_minutes_baseline_v1` fallback unless you
  supply locally trained compatible models in `models/`.
- Full season metadata, completed actuals ingestion, and projection
  regeneration are manually triggered via **Sync FPL** (automatic polling is
  strictly for zero-write in-memory live matchday updates).
- Default SQLite + process-local caches target single-process deployments.
- Live BPS provisional bonus estimates are indicative only until FPL confirms
  official `finished=True` fixture status.

---

## 10. Licence, Third-Party Notices & Non-Affiliation

- **First-Party Code & Documentation:** Licensed under the **MIT License**
  (`Copyright (c) 2027 aadi1105`; see [`LICENSE`](LICENSE)).
- **Third-Party Dependencies & Bundled Fonts:** All third-party Python/npm
  packages and self-hosted SIL OFL 1.1 web fonts retain their own licences and
  copyright notices; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and
  [`web/src/assets/fonts/OFL-1.1.txt`](web/src/assets/fonts/OFL-1.1.txt).
- **Data & Non-Affiliation:** Live FPL data fetched at runtime belongs to its
  respective owners; see [`DATA_SOURCES.md`](DATA_SOURCES.md). This project is
  an independent open-source software project and is not affiliated with,
  endorsed by, or sponsored by the Premier League or Fantasy Premier League.
