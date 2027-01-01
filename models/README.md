# Model Assets Directory (`models/`)

This directory is the default discovery location (`DEFAULT_MODEL_DIR = <repo>/models`,
overridable via the `FPL_MODELS_DIR` environment variable) for optional
serialized LightGBM minutes-prediction artifacts consumed by
[`backend/ml/minutes_predictor.py`](../backend/ml/minutes_predictor.py).

---

## Why Pretrained Weights Are Not Bundled

**No pretrained `.pkl` model binaries are included in this public release.**

During private development, four LightGBM minutes models were trained offline on
historical FPL match archives. Because redistribution rights for the underlying
third-party football datasets—and derived model weight artifacts trained on
them—have not been established, those `.pkl` binaries are intentionally
excluded from this repository.

All first-party inference wrappers, chronological rolling-feature builders,
club-fixture minutes reconciliation (`backend/ml/reconciled_minutes.py`),
Empirical-Bayes models, and Analytical Poisson models **are** included in full.

---

## The Four Optional LightGBM Serving Models

When present in `models/` (or `FPL_MODELS_DIR`), `MinutesPredictor._load_models()`
loads the following four scikit-learn-compatible LightGBM estimator pickles and
forces single-threaded inference (`n_jobs=1`) for deterministic FastAPI latency:

| Expected Filename | Task | Output Field | Role in Pipeline |
| --- | --- | --- | --- |
| `minutes_start_v1.pkl` | Binary classification (`predict_proba`) | `p_start` | Probability the player starts the fixture |
| `minutes_60plus_v1.pkl` | Binary classification (`predict_proba`) | `p_60_plus` | Probability the player reaches `>= 60` minutes (appearance +2 pt and CS eligibility) |
| `minutes_zero_v1.pkl` | Binary classification (`predict_proba`) | `p_zero` | Probability the player plays `0` minutes (used in auto-sub & conditional exposure math) |
| `minutes_regression_v1.pkl` | Regression (`predict`) | `expected_minutes` | Unconstrained expected minutes in `[0, 90]` |

Optional metadata config: `expected_minutes_v2.pkl` (if present alongside the
four LightGBM models, labels `model_version = "expected_minutes_v2"`; otherwise
`"expected_minutes_v1"`).

Each model consumes the `27` feature columns defined in `FEATURE_COLS`
(`backend/ml/minutes_predictor.py`), with the legacy `price` column locked to a
neutral constant (`NEUTRAL_PRICE_FEATURE = 5.0`) so player price never biases
minutes or starting probabilities. Raw LightGBM outputs are then shrunk toward
position-aware priors via observed-match evidence weighting (`w_evidence =
min(5, n_prior_matches) / 5.0`), enforced for probabilistic coherence
(`p_start + p_zero <= 1.0`, `p_60_plus <= 1.0 - p_zero`), and finally reconciled
at the club-fixture level (`GKP <= 90 mins / 1 start`, `Outfield <= 900 mins /
10 starts`).

---

## Deterministic Public-Release Fallback (`expected_minutes_baseline_v1`)

When any of the four `.pkl` files is missing (the default state of this public
repository), `MinutesPredictor`:

1. Logs a non-fatal warning (`ML model pickle files missing. Fallback enabled.`)
   and sets `self.is_loaded = False`.
2. Routes every prediction through `MinutesPredictor.get_fallback_prediction()`,
   tagged with `"model_version": "expected_minutes_baseline_v1"` and
   `"used_fallback": True`.
3. Computes deterministic expected minutes and coherent `(p_start, p_60_plus,
   p_zero)` directly from observed prior-5-match starts, minutes, appearances,
   unused-substitute counts, and conservative position-aware cold-start priors
   (`POSITION_NO_EVIDENCE_PRIORS`).
4. Passes those outputs into the exact same downstream pipeline:
   - Club-fixture uncertainty-weighted reconciliation (`reconciled_minutes.py`)
   - Empirical-Bayes attacking (`eb_attacking_v2_single_fixture`), bonus, and GK saves
   - Analytical Team Poisson clean sheets (`analytical_team_poisson_v1`),
     goals-conceded penalty, and 2026/27 DEFCON probability (`defcon_v1_poisson`)
   - Immutable fixture-level prediction archive and OR-Tools MILP optimisation

---

## Discovery & Local Override

To use your own locally trained LightGBM artifacts matching `FEATURE_COLS`:

1. Place `minutes_start_v1.pkl`, `minutes_60plus_v1.pkl`,
   `minutes_zero_v1.pkl`, and `minutes_regression_v1.pkl` either directly inside
   `models/` (note: `models/*.pkl` is ignored by `.gitignore`) or in a custom
   directory pointed to by `FPL_MODELS_DIR=/path/to/your/models`.
2. Restart the FastAPI server; `MinutesPredictor` automatically detects all
   four files at startup and switches from `expected_minutes_baseline_v1` to
   `expected_minutes_v1` (or `expected_minutes_v2` if `expected_minutes_v2.pkl`
   is also present).
3. Note that `backend/ml/models/expected_xp_calibrated_v2.json` is retained
   strictly as an auditable metadata record inspected by
   `inspect_calibration_metadata()`; its legacy archetype ratios are explicitly
   not applied by the Wave 2 single-stage Empirical-Bayes policy.
