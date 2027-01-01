# Development, Local Setup & Testing

This guide covers local installation, Docker deployment, isolated synthetic
demo mode, and running the backend and frontend test suites.

---

## 1. Prerequisites

- **Python:** `3.11+` (tested on Python 3.11)
- **Node.js & npm:** `Node 22+` (matches `Dockerfile` Stage 1 `node:22-slim`)
- **Docker (optional):** Docker Engine + Docker Compose v2

---

## 2. Local Installation & Quickstart

### 2.1 Backend Setup
```bash
# Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# Install runtime and dev/test dependencies
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Configure environment variables (optional FPL_ENTRY_ID for your own team)
cp .env.example .env

# Initialise all 12 SQLAlchemy tables (SQLite immutability triggers are installed automatically on FastAPI startup)
python -m backend.init_db
```

### 2.2 Frontend Setup & Production Bundle
```bash
cd web
npm ci
npm run build   # runs TypeScript typecheck + Vite build into web/dist/
cd ..
```

### 2.3 Run the Application
- **Single-host production-style server (FastAPI serves `web/dist/`):**
  ```bash
  python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
  ```
  Open `http://127.0.0.1:8000` (Swagger UI at `http://127.0.0.1:8000/docs`).
- **Frontend HMR development server (optional, proxies `/api` to port `8000`):**
  ```bash
  cd web && npm run dev
  ```

---

## 3. Environment Variables (`.env.example`)

| Variable | Default | Description |
| --- | --- | --- |
| `FPL_ENTRY_ID` | *(unset)* | Your public positive integer FPL manager entry ID (required for syncing your own squad and history; leave unset for unlinked mode). |
| `DATABASE_URL` | `sqlite:///./fpl_engine.db` | SQLAlchemy DB URL (SQLite default; optional PostgreSQL URL supported). |
| `FPL_API_BASE_URL` | `https://fantasy.premierleague.com/api` | Official public FPL API base URL. |
| `FPL_MODELS_DIR` | `./models` | Optional directory for locally trained LightGBM minutes `.pkl` artifacts (fallback runs automatically if empty). |
| `FPL_DEMO_MODE` | `false` | Set `true` (or use `python -m backend.demo serve`) to run in isolated synthetic demo mode. |
| `ENABLE_OFFLINE_PRICE_FALLBACK` | `false` | Keep `false` in normal use; automatically enabled in synthetic demo mode. |

---

## 4. Isolated Synthetic Demo Mode (Zero FPL API / Zero Personal Data)

Run the full FastAPI backend + React dashboard on deterministic synthetic data
(Entry `100001` — "Synthetic FC") without making any outbound network calls or
touching `fpl_engine.db`:

```bash
# Build frontend once if web/dist/ is not yet present
cd web && npm ci && npm run build && cd ..

# Seed demo_data/fpl_demo_synthetic.db if missing and start on port 8000
python -m backend.demo serve --init --port 8000

# Recreate the synthetic demo database cleanly from scratch:
python -m backend.demo init --reset
```

---

## 5. Docker Deployment

[`Dockerfile`](../Dockerfile) builds the React bundle in `node:22-slim` (running
`npm run typecheck && npm run test && npm run build`) and copies the compiled
`web/dist/` into a non-root `python:3.11-slim` runtime image with `libgomp1`
and a persistent SQLite volume (`/app/data`).

```bash
# Optional: set FPL_ENTRY_ID in .env first
docker compose up --build
```

The application is exposed on `http://localhost:8000` (override port with
`APP_PORT=8080`). Health checks poll `GET /health` every 30 seconds.

To launch the built container directly in isolated synthetic demo mode (zero
FPL API calls, zero personal data):

```bash
docker run --rm -p 8000:8000 fpl-decision-engine \
  python -m backend.demo serve --init --host 0.0.0.0 --port 8000
```

---

## 6. Testing & Verification Commands

### Backend (`pytest`)
All retained tests run against disposable temporary SQLite databases and
synthetic fixtures—they never mutate production databases or make live FPL API
calls. In a clean public checkout without optional `.pkl` weights or private
local DB snapshots, the curated suite runs `201 passed, 0 failed, 6 skipped`
(`1` LightGBM-specific non-linear rotation test, `4` private GW18 snapshot
regression tests, and `1` local public-snapshot demo test):

```bash
# Run all curated backend tests
pytest -v

# Run focused feature suites (P1/P2/P3 live matchday, Wave 2/W3-A, P4 mini-league, demo safety)
pytest -v \
  tests/test_phase4a_data_safety_and_ingestion.py \
  tests/test_p5b_wave2_attacking_and_constraints.py \
  tests/test_p5b_wave3a_production_minutes.py \
  tests/test_p1_live_state_minileague_ft_reconciliation.py \
  tests/test_p2_live_matchday_refresher.py \
  tests/test_p3_provisional_bonus_and_bps.py \
  tests/test_p4_mini_league_strategy.py \
  tests/test_synthetic_demo_mode.py
```

### Frontend (`Vitest`, `TypeScript`, `ESLint`, `Playwright`)
```bash
cd web

# TypeScript static check
npm run typecheck

# Unit & component tests (Vitest + Testing Library)
npm run test

# ESLint check
npm run lint

# Production bundle verification
npm run build

# End-to-end Playwright specs (run against synthetic demo mode on port 8000)
# Install Chromium once with `npx playwright install chromium`, or pass PLAYWRIGHT_CHANNEL=msedge
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 npm run test:e2e
```

### Continuous Integration (`.github/workflows/ci.yml`)
GitHub Actions runs three jobs automatically on pushes to `main` and pull requests
with zero personal FPL credentials or bundled `.pkl` weights:
1. **Backend (`ubuntu-latest`, Python 3.11):** installs dependencies, verifies
   `backend.init_db`, and runs the curated `pytest` suite in fallback mode.
2. **Frontend (`ubuntu-latest`, Node 22):** runs `npm ci`, `typecheck`,
   `Vitest`, `ESLint`, and `vite build`.
3. **Docker Smoke (`ubuntu-latest`, Docker Engine):** builds `Dockerfile`
   without publishing, starts the container in isolated synthetic demo mode,
   and verifies `/health`, frontend + Space Grotesk WOFF2 serving, fallback
   diagnostics, and an `OPTIMAL` OR-Tools squad solve.
