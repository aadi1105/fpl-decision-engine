# Data Sources, Model Provenance & Non-Affiliation

This document explains where runtime data originates, what data is and is not
included in this repository, and why pretrained LightGBM model weights are
excluded from the initial public release.

---

## 1. Official Public FPL API (Runtime Data — User-Fetched Only)

When run in standard (non-demo) mode, the application makes strictly **read-only
HTTP GET requests** to public Fantasy Premier League endpoints hosted at
`https://fantasy.premierleague.com/api` (configurable via `FPL_API_BASE_URL`):

- `/bootstrap-static/` — players, clubs, gameweek metadata, and season totals.
- `/fixtures/` and `/fixtures/?event={gw}` — schedule, FDR, scores, match status, and fixture-level stats (including official bonus and BPS).
- `/event/{gw}/live/` — live per-player points, minutes, bonus, BPS, and explain breakdowns.
- `/entry/{entry_id}/`, `/entry/{entry_id}/history/`, `/entry/{entry_id}/transfers/`, `/entry/{entry_id}/event/{gw}/picks/` — public manager profile, season history, transfer ledger, and confirmed GW picks.
- `/leagues-classic/{league_id}/standings/` — public classic mini-league standings pages.

**Ownership & Terms:**
- All data returned by the FPL API belongs to its respective rights holders
  (the Premier League / Fantasy Premier League).
- This repository **does not** bundle, mirror, cache, or sublicense any
  official FPL database dumps, historical CSV exports, or personal manager data.
- Users are solely responsible for complying with the Fantasy Premier League
  terms of service and respecting upstream rate limits when syncing locally.
- The application never asks for FPL account passwords, session cookies, or
  authentication tokens and never submits transfers or team changes to FPL.

---

## 2. Synthetic Demo Data (Included — First-Party)

To allow immediate local exploration, screenshots, and CI testing without live
API access or personal FPL IDs, the repository includes a deterministic
synthetic dataset generator:

- [`tests/fixtures/synthetic_fpl_db.py`](tests/fixtures/synthetic_fpl_db.py)
- [`backend/demo.py`](backend/demo.py)

All clubs, players, fixtures, match logs, mini-league rivals, and Entry
`100001` ("Synthetic FC" / "Test Manager") generated in synthetic demo mode are
100% synthetic first-party test fixtures. No real personal FPL manager IDs,
private mini-league IDs, or private databases are included.

---

## 3. Historical Datasets & Pretrained LightGBM Weights (Excluded)

During private development and model validation, historical multi-season FPL
CSV archives (including community-compiled archives such as
`vaastav/Fantasy-Premier-League`, whose own licence explicitly disclaims
ownership of underlying Premier League and Understat data) were used offline
to train four LightGBM minutes-prediction models (`minutes_start_v1.pkl`,
`minutes_60plus_v1.pkl`, `minutes_zero_v1.pkl`, `minutes_regression_v1.pkl`).

**Why pretrained `.pkl` weights and historical CSVs are excluded from this
public release:**
1. Redistribution rights for the underlying third-party Premier League / FPL
   training datasets—and by extension for serialized model weights derived from
   them—have not been established.
2. This project makes no unsupported redistribution claims over third-party
   football datasets or derived weight artifacts.

**What IS included and reproducible out of the box:**
- Complete first-party inference, feature-engineering, club-fixture minutes
  reconciliation, Empirical-Bayes attacking/bonus/saves, and Analytical Poisson
  clean-sheet/goals-conceded/DEFCON code.
- Automatic deterministic fallback (`expected_minutes_baseline_v1`) in
  [`backend/ml/minutes_predictor.py`](backend/ml/minutes_predictor.py) whenever
  the optional LightGBM `.pkl` files are absent from `models/`.
- Full OR-Tools MILP squad optimisation, multi-transfer planning, lineup
  intelligence, mini-league strategy, and P1–P3 live matchday polling.

See [`models/README.md`](models/README.md) for exact file-discovery paths and
optional local model loading behaviour.

---

## 4. Non-Affiliation & Trademark Notice

"Premier League", "Fantasy Premier League", "FPL", and all football club and
player names are trademarks or intellectual property of their respective
owners. **FPL Decision Engine** is an independent open-source engineering
portfolio project and is not affiliated with, endorsed by, or sponsored by the
Premier League or Fantasy Premier League.
