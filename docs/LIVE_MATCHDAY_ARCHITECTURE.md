# Live Matchday Architecture (P1–P3)

This document details the live gameweek state detection (P1), shared
single-flight automatic live matchday refresher (P2), and provisional bonus /
BPS presentation pipeline (P3).

![Sync Write Path vs Zero-Write Live Data Flow](diagrams/sync-vs-live-data-flow.svg)

---

## 1. Core Design Guarantee: Zero Database Writes

Live matchday polling is **100% in-memory and strictly read-only** with respect
to SQLite:

- Never writes to `fpl_engine.db` or any SQLite table.
- Never ingests live or provisional points into `player_fixture_actuals`.
- Never triggers `POST /api/v1/season/sync` or regenerates projections.
- Never overwrites official squad snapshots (`gameweek_team_snapshots`) or the
  local editable draft (`user_squads`, `user_picks`).

---

## 2. Authoritative Live State & Mini-League Alignment (P1)

- **`SeasonState.is_live` (`backend/ingestion/season_state.py`):** Derived from
  authoritative gameweek state (`active_gameweek is not None and status == "GAMEWEEK_LIVE"`),
  emitted cleanly in `GET /api/v1/season/state` and consumed identically by the
  top navigation live indicator and the Mini-League strategy engine.
- **Mini-League Alignment (`backend/decision/mini_league_strategy.py`, `backend/services/mini_league_client.py`):**
  - Derives each rival's picks gameweek from their authoritative FPL entry
    profile `current_event` when valid, ensuring standings and rival picks refer
    to the same gameweek and emitting a warning when official and local GW
    metadata disagree.
  - Selects `TTL_RIVAL_PICKS_LIVE = 120s` (2 min) during live gameweeks vs
    `TTL_RIVAL_PICKS_SETTLED = 1800s` (30 min) once settled, with honest
    `STALE_FALLBACK` on upstream errors.

---

## 3. Shared Single-Flight Refresher & Adaptive Cadence (P2)

Implemented in [`backend/services/live_matchday_refresher.py`](../backend/services/live_matchday_refresher.py)
and wired into `GET /api/v1/fpl/live/{gw}` and `GET /api/v1/user-squad/gameweek/{gw}`.

### 3.1 Combined Atomic Fetch & Single-Flight Coalescing
- Upstream feeds `/event/{gw}/live/` and `/fixtures/?event={gw}` are fetched
  **together** and normalized into one consistent `LiveMatchdaySnapshot` per GW.
- A per-gameweek lock and in-flight `threading.Event` map guarantee that
  multiple simultaneous frontend requests share **one** upstream refresh
  (preventing thundering-herd requests against FPL).

### 3.2 Adaptive Refresh Cadence (`compute_adaptive_cadence`)
Refresh intervals are computed dynamically from live fixture statuses and
kickoff timestamps:

| Refresh Window | Trigger Condition | Backend Cache TTL | Recommended Frontend Poll |
| --- | --- | --- | --- |
| `ACTIVE_MATCH` | Any fixture is `LIVE`, or next kickoff is `<= 120s` away | `50s` | `60s` |
| `FINISHED_PROVISIONAL` | Recent post-match provisional bonus wait (`<= 45 min` after nominal `105 min` match duration) or no future matches remain | `150s` (capped at `KO - 120s`) | `150s` (capped at `KO - 120s`) |
| `BETWEEN_MATCHES_PROVISIONAL` | Older provisional fixture waiting for finalisation while later matches remain | `600s` (10 min heartbeat, capped at `KO - 120s`) | `600s` |
| `BETWEEN_MATCHES` | No live or provisional fixtures; future `NOT_STARTED` matches remain | Sleeps until `KO - 120s` (capped at `3600s` per tick) | Same as TTL |
| `ALL_FINISHED` | Every non-postponed fixture has official `finished = True` | `3600s` | `None` (stops live polling) |

Frontend TanStack Query hooks (`web/src/features/my-team/hooks/useMyTeamQueries.ts`)
follow `recommended_poll_seconds` automatically and pause background polling
whenever the browser tab is hidden (`refetchIntervalInBackground: false`).

### 3.3 Failure Handling & Backoff
- Parses HTTP `Retry-After` headers (both delta-seconds and HTTP-date formats)
  on `429` / `5xx` responses.
- Applies exponential backoff (`BASE_BACKOFF_SECONDS = 30s`, capped at
  `MAX_BACKOFF_SECONDS = 600s`) on repeated upstream errors or timeouts.
- Never overwrites a good cached snapshot with an empty or error payload; serves
  the last valid snapshot with `live_data_stale = True`, `fetched_at_utc`, and
  `upstream_error` so the UI displays a subtle stale-data indicator.

---

## 4. Fixture Status & Player Scoring Semantics

`classify_fixture_status()` enforces a canonical 5-state fixture model
(plus `BLANK` for clubs without a fixture in the GW):

- `NOT_STARTED`: Scheduled kickoff has not begun.
- `LIVE`: Fixture started (`started=True`, `minutes > 0`, or non-null score) and
  not yet finished.
- `FINISHED_PROVISIONAL`: Official `finished_provisional=True` and `finished=False`.
- `FINISHED`: Official `finished=True` **only**.
- `POSTPONED`: Unstarted fixture with `kickoff_time_utc is None`.

Player point states remain unambiguous:
- **Unstarted (`NOT_STARTED`):** `actual_pts = null`, `played = false` (pending, never `0`).
- **Unused substitute during active match (`PENDING_SUB`):** Remains pending
  while the match is live rather than being classified as a finished 0-point
  appearance.
- **Genuine zero-point appearance:** `actual_pts = 0`, `played = true`,
  `live_minutes > 0`.
- **Final DNP:** `0` minutes after official fixture completion.

---

## 5. Provisional Bonus, BPS Estimation & Double-Gameweek Safety (P3)

Implemented in `parse_live_elements_payload()` and
`enrich_live_elements_with_provisional_bonus()`:

1. **Zero Double-Counting:** Official FPL `stats.total_points` already includes
   `stats.bonus` whenever official live bonus is posted. The engine **never**
   mutates `total_points` and never adds bonus twice.
2. **Separate Explicit Fields:** Exposes `official_live_bonus`,
   `estimated_provisional_bonus`, `live_bps`, `bonus_included_in_total`,
   `bonus_source` (`CONFIRMED` | `OFFICIAL_LIVE` | `BPS_ESTIMATE` | `PENDING` |
   `NONE`), `is_provisional`, and `bonus_confirmed`.
3. **BPS Tie-Breaking (`estimate_bps_provisional_bonus`):** For `LIVE` or
   `FINISHED_PROVISIONAL` fixtures where official bonus is not yet posted and
   complete fixture-wide BPS data exists (`>= 2` players with positive BPS),
   computes non-additive provisional estimates following official FPL rules:
   - Standard top 3: `3 / 2 / 1`
   - 2-way tie for 1st: both `3`, next `1` (no `2`)
   - 3+-way tie for 1st: all tied `3` (no `2` or `1`)
   - Single 1st, 2+-way tie for 2nd: 1st `3`, all tied 2nd `2` (no `1`)
   - Single 1st & 2nd, tie for 3rd: `3`, `2`, all tied 3rd `1`
   - Missing or incomplete BPS returns `None` (never invents estimates).
4. **Finalized Fixtures Untouched:** Once `status == "FINISHED"`, estimates are
   never recalculated or retained (`bonus_source = "CONFIRMED"`).
5. **Double-Gameweek (DGW) Safety:** Estimates are tracked independently per
   fixture (`fixture_estimated_bonus[fx_id]`) and summed only across unfinalized
   fixtures lacking official bonus. Official bonus posted for Fixture A never
   suppresses a legitimate BPS estimate for a still-unfinalized Fixture B in the
   same gameweek.
