# Known Limitations & Roadmap

This document provides an honest engineering account of current system
limitations—explicitly separating the publicly reproducible release from
private development experiments—and outlines planned future work.

---

## 1. Current Limitations

### 1.1 Pretrained LightGBM Weights Excluded in Public Release
- The four LightGBM minutes `.pkl` binaries (`minutes_start_v1.pkl`,
  `minutes_60plus_v1.pkl`, `minutes_zero_v1.pkl`, `minutes_regression_v1.pkl`)
  are **not bundled** in this repository because redistribution rights for the
  underlying third-party historical FPL training data have not been established.
- Out of the box, the public release uses the deterministic
  `expected_minutes_baseline_v1` fallback (`backend/ml/minutes_predictor.py`).
  While fully coherent and club-fixture reconciled, the deterministic baseline
  does not capture non-linear tree interactions between fixture congestion,
  opponent strength, and deep rotation history that locally trained LightGBM
  weights can learn.

### 1.2 Manual Season Synchronisation Only
- Automatic polling is intentionally limited to **in-memory live matchday
  scoring** (P2/P3). Full season metadata refresh, completed-gameweek actuals
  ingestion, team-rating recalculation, and projection regeneration still
  require the user to press **Sync FPL** (`POST /api/v1/season/sync`).
- Once all fixtures in a live gameweek reach `ALL_FINISHED`, the live poller
  stops (`recommended_poll_seconds = None`) and waits for a manual sync to
  advance the local season state into the next gameweek.

### 1.3 SQLite Single-Host Concurrency & In-Memory Caches
- Default persistence uses local SQLite in WAL mode (`busy_timeout=30000`) with
  process-local `threading.RLock` coordination (`_SEASON_SYNC_LOCK`,
  `LiveMatchdayRefresher`, `MiniLeagueAPIClient`).
- This design is well-suited to single-process local or single-container
  deployments, but does not share live caches or sync locks across multiple
  Uvicorn worker processes (`--workers > 1`) or distributed replicas without
  switching to PostgreSQL + external shared caching (e.g., Redis).

### 1.4 Provisional Bonus & BPS Uncertainty
- During `LIVE` and `FINISHED_PROVISIONAL` fixtures, BPS-based bonus estimates
  are strictly derived from the official fixture BPS leaderboard at the moment
  of polling. Opta post-match data reviews frequently adjust BPS values before
  official `finished=True` finalisation, so estimated provisional bonus can
  change before confirmation. Estimates are therefore labelled as estimates and
  never added to `total_points` or written to `player_fixture_actuals`.

### 1.5 No Multi-User Authentication & Read-Only FPL Integration
- The engine assumes a single local operator and performs read-only public FPL
  API requests only. It cannot submit transfers, lineup changes, or chip
  activations directly to Fantasy Premier League.

### 1.6 Upstream FPL API Rate Limits & Availability
- Heavy manual syncing or large mini-league rival inspections are subject to
  official FPL API rate limiting (HTTP `429`) and matchday latency. Single-
  flight coalescing, TTL caches, `Retry-After` parsing, and stale-cache
  fallbacks mitigate—but cannot eliminate—upstream outages.

### 1.7 Dashboard Scorecard Metric Alignment (Tracked Defect)
- Across optimiser comparison views, Strong XI and Balanced Squad scorecards
  historically diverged in how raw 15-player sums vs planned-XI + auto-sub
  weighted horizon xP were summarised. Standardising both cards around
  planned-XI + auto-sub metrics (while keeping raw 15-player sums explicitly
  labelled for Bench Boost reference) is tracked on the roadmap.

---

## 2. Roadmap

| Priority | Initiative | Scope |
| --- | --- | --- |
| **P4 (UI Consistency)** | Unified Optimiser Scorecard Metrics | Align Strong XI and Balanced scorecards on planned-XI + auto-sub horizon xP, with 15-player sums separated strictly as Bench Boost reference metrics. |
| **P5 (Automation)** | Lightweight Automatic Season-State Sync | Detect gameweek state transitions (deadline lock, `ALL_FINISHED` -> `data_checked=True`) via lightweight metadata checks on startup/focus without overwriting editable drafts or regenerating projections unnecessarily. |
| **ML Reproducibility** | Open Local Training Pipeline Guide | Document a clean, user-run local training script so operators who supply their own authorised historical datasets can generate compatible `models/minutes_*_v1.pkl` artifacts locally. |
| **Optimisation** | Multi-Week Dynamic Transfer Trajectory | Extend `MultiTransferPlanner` from single-deadline `0..K` joint solves to rolling multi-GW transfer paths (`GW+0`, `GW+1`, `GW+2`) with banked-FT path optimisation and chip-window scheduling. |
| **Deployment** | Multi-Worker / PostgreSQL Hardening | Add optional Redis-backed shared live cache and Alembic migrations for multi-worker PostgreSQL deployments. |
