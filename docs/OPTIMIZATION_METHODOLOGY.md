# Optimisation Methodology

Mathematical squad selection, multi-transfer planning, and tactical lineup
optimisation are implemented in [`backend/optimizer/squad_optimizer.py`](../backend/optimizer/squad_optimizer.py),
[`backend/decision/multi_transfer_planner.py`](../backend/decision/multi_transfer_planner.py),
[`backend/decision/roll_vs_transfer.py`](../backend/decision/roll_vs_transfer.py),
and [`backend/decision/lineup_intelligence.py`](../backend/decision/lineup_intelligence.py).

![C4 Level 3 — Optimisation & Decision Components](diagrams/c4-l3-optimization-decision-components.svg)

---

## 1. Solver Engine & Execution Model

- **Solver:** Google OR-Tools `pywraplp` Mixed-Integer Linear Programming (MILP)
  backend (`CBC` / `SCIP`).
- **Time Limits:** Configurable `time_limit_seconds` (default `15.0s`, split
  `70%` Stage 1 / `30%` Stage 2 for two-stage lexicographic solves).
- **Async Job Execution:** Long-running wildcard/squad optimisation requests can
  execute asynchronously via `POST /api/v1/optimize/job` managed by
  `OptimizationProgressManager` (`backend/optimizer/progress_manager.py`) and
  polled via `/optimize/status/{job_id}` and `/optimize/result/{job_id}`.

---

## 2. Hard FPL Legality Constraints

Every MILP formulation strictly enforces official Fantasy Premier League rules:

- **Squad Size & Positional Quotas:** Exactly `15` players — `2 GKP`, `5 DEF`,
  `5 MID`, `3 FWD`.
- **Club Limit:** At most `3` players from any single Premier League club.
- **Budget:** Total squad cost `<= total_budget` (default `1000` tenths =
  `£100.0m` for fresh squad solves; exact FPL selling-price pooled budget +
  bank for transfer plans).
- **Starting XI Formation Limits (All 8 Legal Formations):**
  - Exactly `11` starters (`1 GKP`, `3–5 DEF`, `2–5 MID`, `1–3 FWD`).
  - Valid outfield shapes: `3-4-3`, `3-5-2`, `4-3-3`, `4-4-2`, `4-5-1`,
    `5-2-3`, `5-3-2`, `5-4-1`.
- **Captaincy:** Exactly `1` captain chosen from the Starting XI (`c_i <= s_i`),
  scoring an additional `+1x` GW0 expected points.
- **Locks & Bans:** Supports explicit `locked_player_ids` and
  `banned_player_ids` for counterfactual analysis (`/api/v1/optimize/counterfactual`).

---

## 3. Squad Optimisation Strategies & Horizon Weights

`SquadOptimizer.solve_squad_selection()` supports five active UI strategies
(plus custom user-supplied horizon weights normalized to sum to `1.0`):

| Strategy Mode | Horizon | Default GW Weights | Bench Valuation |
| --- | --- | --- | --- |
| `CURRENT_GW_ONLY` | 1 GW | `[1.00]` | `0.0` in Stage 1; Stage 2 bench utility |
| `CURRENT_GW_PLUS_3` | 4 GWs | `[0.55, 0.20, 0.15, 0.10]` | Modest playing-weighted bench (`lambda = 0.08`) |
| `LONG_TERM` | 7 GWs | `[0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05]` | Playing-weighted bench (`lambda = 0.10`) |
| `STRONG_XI_DUMP_BENCH` | 4 GWs | `[0.70, 0.15, 0.10, 0.05]` | **Two-stage lexicographic** (see Section 4) |
| `BALANCED_BENCH` | 4 GWs | `[0.45, 0.25, 0.15, 0.15]` | Auto-sub coverage + soft/hard playing cover (`lambda = 0.15`) |

---

## 4. Two-Stage Lexicographic Strong XI vs Balanced Squad

### 4.1 Strong XI (`STRONG_XI_DUMP_BENCH`)
- **Stage 1 (Primary Optimum `Z1*`):** Maximizes weighted Starting XI expected
  points plus GW0 captaincy with **zero** bench weight so every available
  pound can strengthen the Starting XI.
- **Stage 2 (Bench Auto-Sub Optimisation with `Z1*` Locked):** Holds the Stage 1
  Starting XI + Captain optimum fixed and computes exact formation-constrained
  slot activation probabilities (`_compute_static_xi_slot_activation_probs()`):
  - `alpha_g(GK) = p_zero(starting_gkp, g)`
  - Outfield `alpha_g(sub_k, pos)` for `k in {1, 2, 3}` derived from exact
    1-missing and 2-missing starter events, Poisson-Binomial `>= 3` tail mass,
    legal formation requirements, and waterfall cascade rate (`0.12`).
  - Maximizes horizon-weighted expected automatic-substitution bench utility,
    with a tiny lexicographic cost tie-break (`-1e-6 xP` per `£0.1m`) that
    prefers cheaper bench enablers only among equal-utility benches.

### 4.2 Balanced Squad (`BALANCED_BENCH`)
- Values Starting XI + Captain jointly with auto-sub bench coverage
  (`DEFAULT_BALANCED_BENCH_LAMBDA = 0.15`) and configurable bench playing cover
  (`soft` default penalty `0.85`, `hard`, or `none`; cover thresholds
  `xMins >= 50.0` or `p_start >= 0.50`) so bench depth is traded explicitly
  against XI upgrades within the single-stage budget.

### 4.3 Bench Boost Distinction (`is_bench_boost=True`)
- When Bench Boost is active, all `15` squad players count at `1.0x` weight
  (plus captain bonus) instead of `11` starters + auto-sub bench utility.
- Dashboard scorecards distinguish planned-XI + auto-sub metrics from raw
  15-player sums (kept as Bench Boost reference figures).

---

## 5. Joint Multi-Transfer Planner & Chip Semantics

`MultiTransferPlanner` (`backend/decision/multi_transfer_planner.py`) jointly
solves `0..K` simultaneous transfers in a single MILP rather than greedily
chaining single transfers:

- **Selling-Price Budget Pool:** Grounded in `DecisionStateEngine`, which
  computes exact FPL selling prices (50% profit-retention rule rounded down to
  `£0.1m`) from official transfer and snapshot history.
- **Horizons (GW0-Equivalent Decay Scale):**
  - `NEXT_GW` (1 GW): `[1.00]` (`ft_horizon_scale = 0.0`)
  - `SHORT_TERM` (2 GWs): `[1.00, 0.85]` (`ft_horizon_scale = 0.55`)
  - `MEDIUM_TERM` (4 GWs, default): `[1.00, 0.85, 0.72, 0.61]` (`ft_horizon_scale = 1.00`)
- **Hit & Chip Accounting:** Deducts `-4` points per paid transfer above
  available free transfers; sets transfer cost to `0` under active `wildcard` or
  `freehit` chips; separates **Gross xP Gain**, **Hit Cost**, **Net xP Gain**,
  and **FT Flexibility Value** (diminishing value weights `(1.00, 0.75, 0.56, 0.42)`
  for banked transfers).
- **Roll vs Transfer (`roll_vs_transfer.py`):** Evaluates holding vs transferring
  in read-only mode without mutating the user's draft or official squad.

---

## 6. Lineup Intelligence & Automatic-Substitution Waterfall

`LineupIntelligenceEngine` (`backend/decision/lineup_intelligence.py`) operates
strictly on the manager's existing 15-player squad (Official or Editable Draft):

1. Evaluates all `8` legal FPL formations to find the optimal Starting XI.
2. Fixes the backup goalkeeper at bench slot `12` (covers starting GKP `p_zero`
   only).
3. Evaluates all `6` (`3!`) permutations of the 3 outfield substitutes using
   exact `_compute_auto_sub_ev()`:
   - Enumerates all `2^3 = 8` bench appearance outcomes and exact `0`, `1`, and
     `2`-missing-starter events (safely isolating `p_zero == 1.0` guaranteed
     absences).
   - Enforces official FPL sequential bench priority while ensuring every
     substitution leaves remaining slots fillable into a legal formation.
4. Ranks Captain and Vice-Captain candidates separately using model-derived
   minutes risk, floor, and attacking upside decomposition.
