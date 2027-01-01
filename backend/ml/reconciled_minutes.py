import logging
from typing import Any, Dict, List

logger = logging.getLogger("reconciled_minutes")

# Empirically calibrated physical club-fixture invariants from 3,040 Premier League
# club-fixtures (2022-23 through 2025-26):
# - GKP minutes:      mean=89.99, p05..p95=90.0; GKP starts: p10..p95=1.0
# - Outfield minutes: mean=895.18, p50=897.0, p95=900.0; Outfield starts: p10..p95=10.0
# Fantasy-position caps (DEF<=360, MID<=450, FWD<=270) are intentionally NOT used because
# real Premier League clubs exceed 360 FPL-DEF mins in 38.55% of matches and 450 FPL-MID
# mins in 25.49% of matches.
CLUB_GKP_MINUTES_CAP = 90.0
CLUB_GKP_STARTS_CAP = 1.0
CLUB_OUTFIELD_MINUTES_CAP = 900.0
CLUB_OUTFIELD_STARTS_CAP = 10.0


def _waterfill_cap_reduce(
    values: List[float],
    weights: List[float],
    cap: float,
    max_iters: int = 12,
) -> List[float]:
    """
    Reduce non-negative `values` so sum(values) <= cap, distributing reductions
    proportionally to `weights` (higher weight = absorbs more reduction) while
    clamping every element cleanly to >= 0.0.
    """
    out = [max(0.0, float(v)) for v in values]
    total = sum(out)
    if total <= cap + 1e-9 or total <= 0.0:
        return out

    w = [max(0.0, float(wt)) for wt in weights]
    for _ in range(max_iters):
        excess = sum(out) - cap
        if excess <= 1e-6:
            break
        active_idx = [i for i, v in enumerate(out) if v > 1e-9]
        if not active_idx:
            break
        w_sum = sum(w[i] for i in active_idx)
        if w_sum <= 1e-9:
            # Fallback to uniform proportional over remaining positive values
            rem_sum = sum(out[i] for i in active_idx)
            scale = cap / rem_sum if rem_sum > 0 else 0.0
            for i in active_idx:
                out[i] *= scale
            break
        for i in active_idx:
            out[i] = max(0.0, out[i] - excess * (w[i] / w_sum))

    # Final exact numerical safety clamp if floating drift > 1e-4
    final_sum = sum(out)
    if final_sum > cap and final_sum > 0.0:
        scale = cap / final_sum
        out = [v * scale for v in out]
    return out


def _reconcile_pool(
    group: List[Dict[str, Any]],
    mins_cap: float,
    starts_cap: float,
    method: str,
) -> None:
    if not group or method == "none":
        for p in group:
            p.setdefault("expected_minutes_unconstrained", float(p.get("expected_minutes", 0.0)))
            p.setdefault("used_reconciliation", False)
        return

    for p in group:
        orig_m = max(0.0, min(90.0, float(p.get("expected_minutes", 0.0))))
        p["expected_minutes_unconstrained"] = round(orig_m, 1)
        p["used_reconciliation"] = False

    orig_mins = [max(0.0, min(90.0, float(p.get("expected_minutes", 0.0)))) for p in group]
    orig_p_start = [max(0.0, min(1.0, float(p.get("p_start", 0.0)))) for p in group]
    orig_p_60 = [max(0.0, min(1.0, float(p.get("p_60_plus", 0.0)))) for p in group]
    orig_p_zero = [max(0.0, min(1.0, float(p.get("p_zero", 1.0)))) for p in group]

    mins_exceeded = sum(orig_mins) > mins_cap + 1e-6
    starts_exceeded = sum(orig_p_start) > starts_cap + 1e-6

    if not mins_exceeded and not starts_exceeded:
        return

    if method == "proportional":
        mins_weights = list(orig_mins)
        start_weights = list(orig_p_start)
    elif method == "uncertainty_weighted":
        # Lower p_start / higher rotation uncertainty absorbs excess first so fringe youth
        # players cannot erode nailed 90-minute starters.
        mins_weights = [
            m * max(0.05, (1.0 - ps) + 0.10 * (1.0 - p60))
            for m, ps, p60 in zip(orig_mins, orig_p_start, orig_p_60)
        ]
        start_weights = [
            ps * max(0.05, (1.0 - ps) + 0.10 * (1.0 - p60))
            for ps, p60 in zip(orig_p_start, orig_p_60)
        ]
    else:
        raise ValueError(f"Unknown reconciliation method: {method!r}")

    new_mins = _waterfill_cap_reduce(orig_mins, mins_weights, mins_cap) if mins_exceeded else list(orig_mins)
    new_p_start = _waterfill_cap_reduce(orig_p_start, start_weights, starts_cap) if starts_exceeded else list(orig_p_start)

    # Guarantee post-rounding sums never exceed physical caps (floor-safe rounding to 1dp)
    rounded_mins = [round(min(90.0, max(0.0, m)), 1) for m in new_mins]
    while sum(rounded_mins) > mins_cap + 1e-9:
        # Trim 0.1 from highest-weight positive entry
        idx = max(
            (i for i, v in enumerate(rounded_mins) if v >= 0.1),
            key=lambda i: (mins_weights[i], rounded_mins[i]),
            default=None,
        )
        if idx is None:
            break
        rounded_mins[idx] = round(max(0.0, rounded_mins[idx] - 0.1), 1)

    rounded_starts = [round(min(1.0, max(0.0, ps)), 3) for ps in new_p_start]
    while sum(rounded_starts) > starts_cap + 1e-9:
        idx = max(
            (i for i, v in enumerate(rounded_starts) if v >= 0.001),
            key=lambda i: (start_weights[i], rounded_starts[i]),
            default=None,
        )
        if idx is None:
            break
        rounded_starts[idx] = round(max(0.0, rounded_starts[idx] - 0.001), 3)

    for i, p in enumerate(group):
        old_m = orig_mins[i]
        nm = rounded_mins[i]
        nps = rounded_starts[i]
        scale_m = (nm / old_m) if old_m > 1e-6 else 0.0

        # Keep p_60_plus and p_zero probabilistically coherent after scaling
        np60 = min(1.0, max(0.0, orig_p_60[i] * scale_m))
        np60 = min(np60, min(1.0, nps + 0.08))
        if nm <= 0.0:
            nps = 0.0
            np60 = 0.0
            np0 = 1.0
        else:
            p_play_old = max(0.0, 1.0 - orig_p_zero[i])
            p_play_new = min(1.0, max(nps, np60, p_play_old * min(1.0, max(scale_m, nm / max(20.0, old_m)))))
            np0 = max(0.0, min(1.0 - nps, 1.0 - np60, 1.0 - p_play_new))

        nps_r = round(nps, 3)
        np0_r = round(np0, 3)
        if nps_r + np0_r > 1.0:
            np0_r = round(max(0.0, 1.0 - nps_r), 3)
        np60_r = round(min(np60, max(0.0, 1.0 - np0_r)), 3)

        p["expected_minutes"] = nm
        p["p_start"] = nps_r
        p["p_60_plus"] = np60_r
        p["p_zero"] = np0_r
        p["used_reconciliation"] = True


def reconcile_club_fixture_minutes(
    player_data_list: List[Dict[str, Any]],
    method: str = "uncertainty_weighted",
    gkp_minutes_cap: float = CLUB_GKP_MINUTES_CAP,
    outfield_minutes_cap: float = CLUB_OUTFIELD_MINUTES_CAP,
    gkp_starts_cap: float = CLUB_GKP_STARTS_CAP,
    outfield_starts_cap: float = CLUB_OUTFIELD_STARTS_CAP,
) -> List[Dict[str, Any]]:
    """
    Reconcile predicted minutes and starting probabilities across each club-fixture
    using true football/FPL physical invariants:
      - GKP pool:      sum(xMins) <= 90.0,  sum(p_start) <= 1.0
      - Outfield pool: sum(xMins) <= 900.0, sum(p_start) <= 10.0  (DEF + MID + FWD combined)
    """
    club_gkp: Dict[Any, List[Dict[str, Any]]] = {}
    club_outfield: Dict[Any, List[Dict[str, Any]]] = {}

    for pdata in player_data_list:
        club_key = (pdata.get("team_id"), pdata.get("fixture_id", 0))
        pos = str(pdata.get("position") or pdata.get("element_type") or "MID").upper()
        if pos in ("GKP", "GK"):
            club_gkp.setdefault(club_key, []).append(pdata)
        else:
            club_outfield.setdefault(club_key, []).append(pdata)

    for group in club_gkp.values():
        _reconcile_pool(group, gkp_minutes_cap, gkp_starts_cap, method=method)

    for group in club_outfield.values():
        _reconcile_pool(group, outfield_minutes_cap, outfield_starts_cap, method=method)

    return player_data_list


def reconcile_squad_minutes(
    player_data_list: List[Dict[str, Any]],
    method: str = "uncertainty_weighted",
) -> List[Dict[str, Any]]:
    """Backwards-compatible alias delegating to club-fixture reconciliation."""
    return reconcile_club_fixture_minutes(player_data_list, method=method)
