# Projection Methodology

This document explains how expected points (`xP`) and expected minutes (`xMins`)
are computed in [`backend/projections/engine.py`](../backend/projections/engine.py)
and supporting modules under `backend/projections/` and `backend/ml/`.

> **Public Release Disclosure — Pretrained LightGBM Weights Not Bundled:**
> Pretrained LightGBM `.pkl` binaries (`minutes_start_v1.pkl`,
> `minutes_60plus_v1.pkl`, `minutes_zero_v1.pkl`, `minutes_regression_v1.pkl`)
> are **not included** in this public repository because redistribution rights
> for the underlying third-party historical FPL training datasets and derived
> weight artifacts have not been established. Out of the box, the public release
> runs the complete first-party pipeline using the deterministic
> `expected_minutes_baseline_v1` fallback, club-fixture minutes reconciliation,
> Empirical-Bayes attacking/bonus/saves models, and Analytical Team Poisson
> defence/DEFCON models. See [`models/README.md`](../models/README.md) and
> [`DATA_SOURCES.md`](../DATA_SOURCES.md).

---

## 1. Pipeline Overview

![C4 Level 3 — Projection & ML Components](diagrams/c4-l3-projection-ml-components.svg)

For every player and every scheduled fixture in the target horizon, the engine
computes a deterministic 9-component expected-points breakdown and aggregates
blank (`0` fixtures), single (`1` fixture), and double (`2+` fixtures) gameweeks.

---

## 2. Team Strength Ratings (`backend/projections/team_ratings.py`)

`TeamRatingCalculator` derives home and away attacking and defensive ratings on
a `1000.0` league-average scale (higher = stronger attack; higher = stronger
defence / fewer goals conceded):

1. Aggregates `GF` and `GA` strictly from verified completed fixtures where
   `Gameweek.finished = True`, `Gameweek.data_checked = True`, and
   `Fixture.finished = True`.
2. Applies Empirical-Bayes shrinkage toward verified league average goals per
   team-match (`DEFAULT_LEAGUE_AVG_GOALS = 1.40`) using prior weight
   `EB_PRIOR_MATCHES = 8.0`:
   - `shrunk_gf = (GF + 8 * league_avg) / (GP + 8)`
   - `shrunk_ga = (GA + 8 * league_avg) / (GP + 8)`
   - `base_att = 1000 * (shrunk_gf / league_avg)`
   - `base_def = 1000 * (league_avg / max(0.35, shrunk_ga))`
3. Encodes venue split directly (`+5%` Home, `-5%` Away) and clamps ratings to
   `[600.0, 1600.0]`.
4. Cold-start fallback (fewer than 2 checked fixtures): falls back to
   player-level xG/xGA aggregation, then official FPL team strength, then
   `1000.0` baseline.

---

## 3. Chronological Feature Engineering (`backend/projections/rolling_features.py`)

`RollingMinutesFeatureBuilder` computes rolling L1, L3, L5, and L10 player
minutes, starts, appearances, unused-substitute counts, fixture congestion
(14-day / 21-day match counts), and observed per-90 xG/xA/bonus rates strictly
from `player_fixture_actuals` filtered by `kickoff_time_utc < cutoff_utc`.
Rolling statistics are never fabricated from season totals when match logs are
absent.

---

## 4. Minutes Prediction, Evidence Shrinkage & Club-Fixture Reconciliation

### 4.1 Four-Model LightGBM Interface & Deterministic Fallback (`backend/ml/minutes_predictor.py`)
- **Feature Vector (`FEATURE_COLS`, 27 columns):** fixture difficulty, team and
  opponent ratings, home/away flag, rolling L1/L3/L5/L10 minutes & starts, L5
  appearances/bench/unused-sub counts, days since last match, congestion, and
  position one-hot flags. The legacy `price` slot is hard-locked to
  `NEUTRAL_PRICE_FEATURE = 5.0` so player price never biases playing-time
  estimates.
- **When local `.pkl` weights are supplied:** Loads `minutes_start_v1.pkl`,
  `minutes_60plus_v1.pkl`, `minutes_zero_v1.pkl`, and `minutes_regression_v1.pkl`
  with `n_jobs=1` and applies observed-match evidence shrinkage (`w_evidence =
  min(5, n_prior_matches) / 5.0`) toward conservative position priors
  (`POSITION_NO_EVIDENCE_PRIORS`). Unused-substitute appearances in observed
  club matches count as genuine non-appearance evidence rather than cold starts.
- **Public Release Default (`expected_minutes_baseline_v1`):** When `.pkl`
  weights are absent, `get_fallback_prediction()` deterministically blends
  unweighted observed-match 5-game minutes (`minutes_last_5 / observed_games`),
  starts, and unused-substitute rates with the same observed-match evidence
  weight `w_evidence` and position priors (`POSITION_NO_EVIDENCE_PRIORS` for
  genuine `n_prior_matches == 0` cold starts). Both single-row `predict()` and
  DataFrame `predict_batch()` share this exact deterministic fallback path.
  Note that non-linear recency interactions (such as discounting a 4/5 starter
  who was benched for a cameo in the most recent match) are specific to locally
  supplied LightGBM weights and are not fabricated by the linear baseline.
- **Probabilistic Coherence (`coerce_coherent_minutes_probs`):** Enforces
  `0 <= p_start, p_60_plus, p_zero <= 1`, `p_start + p_zero <= 1.0`, and
  `p_60_plus <= 1.0 - p_zero` post-rounding.

### 4.2 Club-Fixture Physical Reconciliation (`backend/ml/reconciled_minutes.py`)
Unconstrained player minutes across a club's roster can exceed physical match
limits. `reconcile_club_fixture_minutes()` enforces physical club-fixture caps
via uncertainty-weighted waterfill reduction (`method="uncertainty_weighted"`):
- **Goalkeeper pool:** `sum(xMins) <= 90.0` and `sum(p_start) <= 1.0`.
- **Outfield pool (DEF + MID + FWD combined):** `sum(xMins) <= 900.0` and
  `sum(p_start) <= 10.0`.
- Fringe/rotation players with higher uncertainty (`1 - p_start`) absorb excess
  reduction before nailed 90-minute starters.

---

## 5. Component Expected-Points Models

All component models operate per fixture using reconciled `(xMins, p_start,
p_60_plus, p_zero)` and `mins_ratio = xMins / 90.0`:

1. **Appearance Points:**
   `appearance_xp = (1.0 - p_zero) + p_60_plus`
   *(1 pt for any appearance + 1 extra pt for reaching 60+ minutes).*
2. **Empirical-Bayes Attacking (`eb_attacking_v2_single_fixture`):**
   - Blends observed season xG/90 (`75%`) + actual G/90 (`25%`) and shrinks
     toward `POSITION_PRIOR_XG90` (`GKP: 0.000`, `DEF: 0.055`, `MID: 0.165`,
     `FWD: 0.440`) with `EB_ATTACK_PRIOR_MINS = 270.0`.
   - Converts Opta xA/90 to FPL assist scale (`FPL_ASSIST_CONVERSION`:
     `GKP: 1.00`, `DEF: 1.20`, `MID: 1.25`, `FWD: 1.75`), blends `65%` converted
     xA/90 + `35%` actual A/90, and shrinks toward `POSITION_PRIOR_FPL_A90`.
   - Blends genuine rolling L5 xG/xA with max weight `0.15`, decaying by
     `0.55 ** gw_offset` across future gameweeks.
   - Applies **one** bounded fixture attack multiplier (`[0.60, 1.50]`) based on
     opponent defence, own attack, and home/away factor; multiplies by FPL goal
     values (`6` GKP/DEF, `5` MID, `4` FWD) and assist value (`3`).
3. **Analytical Team Poisson Clean Sheets (`analytical_team_poisson_v1`):**
   - Expected opponent goals `lambda_opp = clamp(league_avg_goals * (opp_att / team_def), 0.15, 4.50)`.
   - Clean sheet probability `cs_prob = clamp(exp(-lambda_opp), 0.03, 0.75)`.
   - `cs_xp = cs_prob * pos_cs_pts * p_60_plus` (`4` pts GKP/DEF, `1` pt MID, `0` FWD).
4. **Exact Poisson Goals-Conceded Penalty (`exact_poisson_gc_penalty`):**
   - For GKP/DEF only, evaluates exact `E[floor(GA / 2)] = (lam / 2) - (1 - exp(-2 * lam)) / 4`
     at conditional on-pitch exposure `m_cond = min(90, xMins / p_play)` and
     weights by `p_play = 1 - p_zero`.
5. **Empirical-Bayes Poisson Goalkeeper Saves (`calculate_gk_eb_saves_xp`):**
   - Shrinks observed GKP saves/90 toward `3.1064` (`prior_mins = 1800`), scales
     by `(opp_att / team_def)^0.5` clamped to `[0.65, 1.65]`, and computes exact
     `p_play * E[floor(S / 3)]` over `S ~ Poisson(lam_saves_on_pitch)`.
6. **2026/27 Analytical Poisson DEFCON (`defcon_v1_poisson`, `backend/ml/defcon_predictor.py`):**
   - Models defensive action counts as Poisson scaled by conditional on-pitch
     minutes and opponent attack (`[0.50, 1.80]`).
   - Thresholds: `>= 10` CBIT for `DEF`, `>= 12` CBIRT for `MID`/`FWD`
     (`+2` pts per match, probability capped at `0.85`).
7. **Empirical-Bayes Bonus (`calculate_eb_bonus_xp`):**
   - Combines shrunk season bonus/90 (`70%`, `EB_BONUS_PRIOR_MINS = 450`,
     scaled by `mins_ratio`) with expected match-return bonus (`30%`, weighted
     sum of `goals_xp`, `assists_xp`, `cs_xp`, `saves_xp`), capped at `2.20` pts.
8. **Expected Cards Penalty:** Expected yellow (`-1`) and red (`-3`) card rates
   scaled by minutes exposure.

---

## 6. Calibration Policy, Aggregation & Archival

- **Single-Stage Wave 2 Policy (`wave2_single_stage_eb_no_unmapped_archetype_ratios`):**
  `expected_xp_calibrated_v2.json` is retained and audited by
  `inspect_calibration_metadata()`, which explicitly verifies that its legacy
  bespoke archetype keys do not map to `Player.element_type` and therefore does
  **not** apply stacked post-hoc multipliers. `calibrated_xp` equals the direct
  calibrated sum of the 9 components.
- **BGW / SGW / DGW Aggregation:** For each `(player, gw)`, fixture breakdowns
  are summed across all fixtures played by the player's club in that gameweek
  (`0.0` xP and `fixture_id = 0` archive row for Blank GWs; additive sum across
  both matches for Double GWs).
- **Archive & Validation:** Every `run_projections()` call persists an immutable
  `PredictionRun` + `PlayerFixturePrediction` snapshot. Post-GW evaluation
  joins archived pre-deadline predictions against finalized
  `player_fixture_actuals` without mutating either table. No out-of-sample
  accuracy claims or live-season benchmarks are asserted for the public
  fallback configuration without running local evaluation on user-fetched data.

---

## 7. Uncertainty & Known Limitations

- **Minutes Uncertainty Without Pretrained Weights:** The public fallback relies
  on recent rolling starts/minutes and position priors rather than non-linear
  tree interactions (e.g., congestion + opponent strength + rotation history).
- **Point Estimates vs Full Distributions:** Downstream `xP` outputs are
  expected values; risk metrics in Lineup Intelligence are derived directly from
  model `(p_start, p_60_plus, p_zero)` and Poisson return probabilities rather
  than fabricated Monte Carlo percentile bands.
- **Injury / Press-Conference Latency:** Availability relies on FPL's
  `status` and `chance_of_playing_next_round` fields refreshed during manual sync.
