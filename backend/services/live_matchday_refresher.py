"""
P2 — Shared Single-Flight Live Matchday Refresher (strictly in-memory, zero DB writes).

Refreshes official FPL live player points (`GET /event/{gw}/live/`) and live fixture states
(`GET /fixtures/?event={gw}`) together into a single consistent in-memory snapshot per Gameweek.

Key guarantees:
  - Single-flight coalescing per GW: concurrent GETs share one upstream fetch (zero thundering herd).
  - Adaptive refresh cadence derived from fixture states & kickoff times:
      * ACTIVE_MATCH (live fixture or <= 2 min before kickoff): 50s backend TTL, 60s frontend poll.
      * FINISHED_PROVISIONAL (recent post-match bonus wait): 150s backend TTL, 150s frontend poll.
      * BETWEEN_MATCHES_PROVISIONAL (provisional fixture awaiting finalization while next kickoff is far):
        600s (10 min) heartbeat, waking up ~2 min before next kickoff.
      * BETWEEN_MATCHES (no active or provisional fixtures; future kickoffs remain): sleeps until ~2 min
        before next kickoff (no continuous polling).
      * ALL_FINISHED (every non-postponed fixture has official finished=True): stops live polling
        (`recommended_poll_seconds = None`), handing off finalized-GW detection to P5 season sync.
  - Resilient failure handling: respects HTTP 429 + Retry-After, applies exponential backoff on
    repeated 429/5xx/timeouts, never overwrites a valid cached snapshot with an empty/error response,
    and serves last-known snapshot with `is_stale = True`.
  - Purely in-memory: NEVER writes to SQLite, NEVER touches player_fixture_actuals, NEVER triggers
    full POST /api/v1/season/sync.
"""
from __future__ import annotations

import email.utils
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Fixture

logger = logging.getLogger("live_matchday_refresher")

# Adaptive cadence constants (seconds)
TTL_ACTIVE_MATCH_SECONDS = 50
POLL_ACTIVE_MATCH_SECONDS = 60

TTL_FINISHED_PROVISIONAL_SECONDS = 150
POLL_FINISHED_PROVISIONAL_SECONDS = 150

TTL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS = 600
POLL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS = 600

PRE_KICKOFF_RESUME_LEAD_SECONDS = 120          # Resume normal polling 2 min before next kickoff
RECENT_PROVISIONAL_WINDOW_SECONDS = 45 * 60    # 45 min after ~105m match duration = active bonus wait
MATCH_NOMINAL_DURATION_SECONDS = 105 * 60
MAX_BETWEEN_SLEEP_SECONDS = 3600               # Cap single frontend sleep timer at 60m (wakes earlier near KO)
TTL_ALL_FINISHED_SECONDS = 3600

# Backoff constants (seconds)
BASE_BACKOFF_SECONDS = 30.0
MAX_BACKOFF_SECONDS = 600.0
INFLIGHT_WAIT_TIMEOUT_SECONDS = 20.0


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return _to_naive_utc(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return _to_naive_utc(parsed)
    except ValueError:
        return None


def parse_retry_after_seconds(header_value: Optional[str], now_utc: Optional[datetime] = None) -> Optional[float]:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date) into non-negative seconds."""
    if not header_value or not str(header_value).strip():
        return None
    raw = str(header_value).strip()
    try:
        val = float(raw)
        return max(0.0, val)
    except ValueError:
        pass
    try:
        target_dt = email.utils.parsedate_to_datetime(raw)
        if target_dt is None:
            return None
        target_naive = _to_naive_utc(target_dt)
        ref = _to_naive_utc(now_utc) or datetime.utcnow()
        if target_naive is None:
            return None
        return max(0.0, (target_naive - ref).total_seconds())
    except Exception:
        return None


def classify_fixture_status(
    *,
    started: bool,
    finished: bool,
    finished_provisional: bool,
    minutes: int,
    team_h_score: Optional[int],
    team_a_score: Optional[int],
    kickoff_time_utc: Optional[datetime],
) -> str:
    """
    Canonical 5-state fixture classification:
      - FINISHED             : official finished == True ONLY
      - FINISHED_PROVISIONAL : official finished_provisional == True and finished == False
      - LIVE                 : started / minutes > 0 / non-null score (not finished/provisional)
      - POSTPONED            : unstarted with kickoff_time_utc is None
      - NOT_STARTED          : scheduled future kickoff, not yet started
    """
    if finished:
        return "FINISHED"
    if finished_provisional:
        return "FINISHED_PROVISIONAL"
    if started or minutes > 0 or team_h_score is not None or team_a_score is not None:
        return "LIVE"
    if kickoff_time_utc is None:
        return "POSTPONED"
    return "NOT_STARTED"


def _extract_fixture_stat_map(raw: Dict[str, Any], identifier: str) -> Dict[int, int]:
    """Extract {element_id: int_value} from raw FPL fixture stats array for `identifier`."""
    stats = raw.get("stats")
    if not isinstance(stats, list):
        return {}
    out: Dict[int, int] = {}
    for entry in stats:
        if not isinstance(entry, dict) or entry.get("identifier") != identifier:
            continue
        for side in ("h", "a"):
            side_rows = entry.get(side)
            if not isinstance(side_rows, list):
                continue
            for row in side_rows:
                if not isinstance(row, dict):
                    continue
                elem = row.get("element")
                val = row.get("value")
                if elem is None or val is None:
                    continue
                try:
                    out[int(elem)] = int(val)
                except (TypeError, ValueError):
                    continue
    return out


def estimate_bps_provisional_bonus(
    bps_by_element: Optional[Dict[int, int]],
    *,
    min_positive_players: int = 2,
) -> Optional[Dict[int, int]]:
    """
    Estimate provisional FPL bonus (3/2/1) for a SINGLE fixture from match-wide BPS scores,
    strictly following official FPL tie-breaking rules:
      - Standard top 3:            1st -> 3, 2nd -> 2, 3rd -> 1
      - 2-way tie for 1st:         both -> 3, next -> 1 (no 2 awarded)
      - 3+-way tie for 1st:        all tied -> 3 (no 2 or 1 awarded)
      - Single 1st, 2+-way 2nd:    1st -> 3, all tied 2nd -> 2 (no 1 awarded)
      - Single 1st, 2nd, tie 3rd:  1st -> 3, 2nd -> 2, all tied 3rd -> 1

    Returns None when BPS data is missing, empty, or incomplete (< `min_positive_players`
    with positive BPS) so callers never invent a bonus estimate from missing/partial BPS.
    When complete, returns {element_id: bonus_pts} for every element present in `bps_by_element`
    (3/2/1 for top-3 positions, 0 for others).
    """
    if not isinstance(bps_by_element, dict) or not bps_by_element:
        return None

    clean_bps: Dict[int, int] = {}
    for eid, val in bps_by_element.items():
        if val is None:
            continue
        try:
            clean_bps[int(eid)] = int(val)
        except (TypeError, ValueError):
            continue

    positive_entries = {eid: val for eid, val in clean_bps.items() if val > 0}
    if len(positive_entries) < int(min_positive_players):
        return None

    groups: Dict[int, List[int]] = {}
    for eid, val in positive_entries.items():
        groups.setdefault(val, []).append(eid)

    allocation: Dict[int, int] = {eid: 0 for eid in clean_bps}
    slots_used = 0
    for score in sorted(groups.keys(), reverse=True):
        if slots_used >= 3:
            break
        award = 3 - slots_used
        tied_eids = groups[score]
        for eid in tied_eids:
            allocation[eid] = award
        slots_used += len(tied_eids)

    return allocation


def normalize_upstream_fixture(raw: Dict[str, Any], fallback_gw: int) -> Dict[str, Any]:
    """Normalize a raw FPL /fixtures/?event={gw} dict into canonical read-only fixture structure."""
    ko_dt = _parse_iso_utc(raw.get("kickoff_time"))
    finished_flag = bool(raw.get("finished", False))
    finished_prov_flag = bool(raw.get("finished_provisional", False) or finished_flag)
    minutes_val = int(raw.get("minutes", 0) or 0)
    h_score = raw.get("team_h_score")
    a_score = raw.get("team_a_score")
    started_flag = bool(
        raw.get("started", False)
        or finished_flag
        or finished_prov_flag
        or minutes_val > 0
        or h_score is not None
        or a_score is not None
    )
    status = classify_fixture_status(
        started=started_flag,
        finished=finished_flag,
        finished_provisional=finished_prov_flag,
        minutes=minutes_val,
        team_h_score=h_score,
        team_a_score=a_score,
        kickoff_time_utc=ko_dt,
    )
    bps_by_element = _extract_fixture_stat_map(raw, "bps")
    official_bonus_by_element = _extract_fixture_stat_map(raw, "bonus")
    ev_raw = raw.get("event")
    return {
        "id": int(raw["id"]),
        "event_id": int(ev_raw) if ev_raw is not None else int(fallback_gw),
        "team_h_id": int(raw["team_h"]) if raw.get("team_h") is not None else None,
        "team_a_id": int(raw["team_a"]) if raw.get("team_a") is not None else None,
        "team_h_score": int(h_score) if h_score is not None else None,
        "team_a_score": int(a_score) if a_score is not None else None,
        "team_h_difficulty": int(raw.get("team_h_difficulty") or 3),
        "team_a_difficulty": int(raw.get("team_a_difficulty") or 3),
        "started": started_flag,
        "finished": finished_flag,
        "finished_provisional": finished_prov_flag,
        "minutes": minutes_val,
        "kickoff_time_utc": (ko_dt.isoformat() + "Z") if ko_dt is not None else None,
        "status": status,
        "bps_by_element": bps_by_element,
        "official_bonus_by_element": official_bonus_by_element,
    }


def normalize_db_fixture(fx: Fixture) -> Dict[str, Any]:
    """Convert a SQLAlchemy Fixture row into the exact same canonical dict without mutating DB."""
    ko_dt = _to_naive_utc(fx.kickoff_time)
    finished_flag = bool(fx.finished)
    finished_prov_flag = bool(getattr(fx, "finished_provisional", False) or finished_flag)
    minutes_val = int(fx.minutes or 0)
    started_flag = bool(
        getattr(fx, "started", False)
        or finished_flag
        or finished_prov_flag
        or minutes_val > 0
        or fx.team_h_score is not None
        or fx.team_a_score is not None
    )
    status = classify_fixture_status(
        started=started_flag,
        finished=finished_flag,
        finished_provisional=finished_prov_flag,
        minutes=minutes_val,
        team_h_score=fx.team_h_score,
        team_a_score=fx.team_a_score,
        kickoff_time_utc=ko_dt,
    )
    return {
        "id": int(fx.id),
        "event_id": int(fx.event_id) if fx.event_id is not None else None,
        "team_h_id": int(fx.team_h_id) if fx.team_h_id is not None else None,
        "team_a_id": int(fx.team_a_id) if fx.team_a_id is not None else None,
        "team_h_score": int(fx.team_h_score) if fx.team_h_score is not None else None,
        "team_a_score": int(fx.team_a_score) if fx.team_a_score is not None else None,
        "team_h_difficulty": int(fx.team_h_difficulty or 3),
        "team_a_difficulty": int(fx.team_a_difficulty or 3),
        "started": started_flag,
        "finished": finished_flag,
        "finished_provisional": finished_prov_flag,
        "minutes": minutes_val,
        "kickoff_time_utc": (ko_dt.isoformat() + "Z") if ko_dt is not None else None,
        "status": status,
    }


def parse_live_elements_payload(data: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Parse official FPL /event/{gw}/live/ payload into canonical per-player live dict."""
    elements = data.get("elements")
    if not isinstance(elements, list):
        raise ValueError("Invalid FPL live payload: 'elements' list missing.")

    live_map: Dict[int, Dict[str, Any]] = {}
    for elem in elements:
        elem_id = elem.get("id")
        if elem_id is None:
            continue
        stats = elem.get("stats") or {}
        explain_list = elem.get("explain") or []

        fixture_points: Dict[int, int] = {}
        fixture_bonus: Dict[int, int] = {}
        explain_total = 0
        explain_minutes = 0
        explain_bonus_total = 0
        bonus_in_explain = False
        for fx_exp in explain_list:
            fx_id = fx_exp.get("fixture")
            fx_stats = fx_exp.get("stats") or []
            fx_pts = sum(int(s.get("points", 0) or 0) for s in fx_stats)
            fx_mins = sum(
                int(s.get("value", 0) or 0)
                for s in fx_stats
                if s.get("identifier") == "minutes"
            )
            fx_bon = sum(
                int(s.get("points", 0) or 0)
                for s in fx_stats
                if s.get("identifier") == "bonus"
            )
            if fx_bon > 0:
                bonus_in_explain = True
            if fx_id is not None:
                fixture_points[int(fx_id)] = fx_pts
                fixture_bonus[int(fx_id)] = fx_bon
            explain_total += fx_pts
            explain_minutes += fx_mins
            explain_bonus_total += fx_bon

        raw_total = stats.get("total_points")
        if raw_total is None or (raw_total == 0 and explain_total != 0):
            total_pts = explain_total
        else:
            total_pts = int(raw_total)

        raw_mins = stats.get("minutes")
        if raw_mins is None or (raw_mins == 0 and explain_minutes > 0):
            mins_val = explain_minutes
        else:
            mins_val = int(raw_mins or 0)

        official_bonus = int(stats.get("bonus", 0) or 0)
        if official_bonus == 0 and explain_bonus_total > 0:
            official_bonus = explain_bonus_total

        raw_bps = stats.get("bps")
        bps_val = int(raw_bps) if raw_bps is not None else None

        # Official FPL total_points ALWAYS includes stats.bonus whenever bonus > 0 (never add twice).
        bonus_included = bool(official_bonus > 0)

        live_map[int(elem_id)] = {
            "total_points": total_pts,
            "minutes": mins_val,
            "goals_scored": int(stats.get("goals_scored", 0) or 0),
            "assists": int(stats.get("assists", 0) or 0),
            "clean_sheets": int(stats.get("clean_sheets", 0) or 0),
            "bonus": official_bonus,
            "official_live_bonus": official_bonus,
            "estimated_provisional_bonus": None,
            "bonus_included_in_total": bonus_included,
            "bonus_source": "OFFICIAL_LIVE" if official_bonus > 0 else "PENDING",
            "bps": bps_val if bps_val is not None else 0,
            "live_bps": bps_val,
            "played": bool(mins_val > 0 or total_pts != 0),
            "fixture_points": fixture_points,
            "fixture_bonus": fixture_bonus,
            "fixtures_explained": len(explain_list),
            "bonus_in_explain": bonus_in_explain,
        }
    return live_map


def enrich_live_elements_with_provisional_bonus(
    live_elements: Dict[int, Dict[str, Any]],
    fixtures: List[Dict[str, Any]],
) -> Dict[int, Dict[str, Any]]:
    """
    Combine per-fixture official bonus & BPS leaderboards with parsed live elements:
      - NEVER mutates `total_points` (authoritative current FPL score; zero double-counting).
      - For FINISHED fixtures (official finished=True): marks confirmed, NEVER estimates from BPS.
      - For LIVE or FINISHED_PROVISIONAL fixtures:
          * If official fixture bonus is already posted (non-empty official_bonus_by_element or
            explain/stats bonus > 0 for that fixture), marks `bonus_source = "OFFICIAL_LIVE"` and
            leaves `estimated_provisional_bonus = None` (already included in `total_points`).
          * Otherwise, if fixture-wide BPS data is complete, computes official-tie-rule BPS
            provisional bonus estimates and exposes them strictly in `estimated_provisional_bonus`
            with `bonus_source = "BPS_ESTIMATE"` (never added to `total_points`).
          * If BPS data is missing or incomplete, leaves `estimated_provisional_bonus = None`.
    """
    if not live_elements or not fixtures:
        return live_elements

    # Pre-index per-fixture explain bonus AND all fixtures each element participates in across the GW.
    # This ensures official bonus posted for Fixture A can NEVER suppress a BPS estimate for Fixture B
    # in a Double Gameweek (even if Fixture B is not yet present in `explain`).
    fx_has_explain_bonus: Dict[int, bool] = {}
    elem_fixture_ids: Dict[int, set[int]] = {}
    for eid, el in live_elements.items():
        eid_int = int(eid)
        fx_bon = el.get("fixture_bonus") or {}
        for fid, bval in fx_bon.items():
            fid_int = int(fid)
            elem_fixture_ids.setdefault(eid_int, set()).add(fid_int)
            if int(bval or 0) > 0:
                fx_has_explain_bonus[fid_int] = True
        for fid in (el.get("fixture_points") or {}).keys():
            elem_fixture_ids.setdefault(eid_int, set()).add(int(fid))

    for fx in fixtures:
        fx_id = int(fx["id"])
        for raw_eid in (fx.get("official_bonus_by_element") or {}).keys():
            elem_fixture_ids.setdefault(int(raw_eid), set()).add(fx_id)
        for raw_eid in (fx.get("bps_by_element") or {}).keys():
            elem_fixture_ids.setdefault(int(raw_eid), set()).add(fx_id)

    # Track per-element fixture bonus metadata independently per fixture across single or double gameweeks
    elem_est_bonus_by_fx: Dict[int, Dict[int, int]] = {}
    elem_has_official_live: Dict[int, bool] = {}
    elem_has_unconfirmed_fx: Dict[int, bool] = {}
    elem_all_fx_finished: Dict[int, bool] = {}

    for fx in fixtures:
        fx_id = int(fx["id"])
        status = str(fx.get("status") or "NOT_STARTED").upper()
        official_fx_bonus = {
            int(k): int(v) for k, v in (fx.get("official_bonus_by_element") or {}).items()
        }
        bps_by_elem = {
            int(k): int(v)
            for k, v in (fx.get("bps_by_element") or {}).items()
            if v is not None
        }

        fx_eids = set(official_fx_bonus.keys()) | set(bps_by_elem.keys())
        for eid, el in live_elements.items():
            if fx_id in (el.get("fixture_points") or {}):
                fx_eids.add(int(eid))

        if status == "FINISHED":
            # Finalized fixtures NEVER produce or retain BPS estimates
            for eid in fx_eids:
                elem_all_fx_finished[eid] = elem_all_fx_finished.get(eid, True)
            continue

        if status not in ("LIVE", "FINISHED_PROVISIONAL"):
            continue

        for eid in fx_eids:
            elem_all_fx_finished[eid] = False
            elem_has_unconfirmed_fx[eid] = True

        # Check whether official bonus has already been published for THIS specific fixture
        any_official_for_fx = bool(official_fx_bonus) or fx_has_explain_bonus.get(fx_id, False)
        if not any_official_for_fx:
            # Fallback for payloads lacking fixture.stats["bonus"] / explain["bonus"]:
            # ONLY trust event-level stats.bonus > 0 if the element belongs EXCLUSIVELY to this fx_id.
            for eid in fx_eids:
                el = live_elements.get(eid)
                if not el or int(el.get("official_live_bonus", el.get("bonus", 0)) or 0) <= 0:
                    continue
                known_fxs = elem_fixture_ids.get(eid, set())
                explain_fxs = {int(fid) for fid in (el.get("fixture_points") or {}).keys()}
                if known_fxs == {fx_id} and (not explain_fxs or explain_fxs == {fx_id}):
                    any_official_for_fx = True
                    break

        if any_official_for_fx:
            for eid in fx_eids:
                elem_has_official_live[eid] = True
            continue

        # Official bonus is not yet posted for THIS LIVE / FINISHED_PROVISIONAL fixture ->
        # derive non-additive BPS estimate independently from THIS fixture's BPS leaderboard only.
        est_map = estimate_bps_provisional_bonus(bps_by_elem)
        if est_map is None:
            continue

        for eid, est_val in est_map.items():
            elem_est_bonus_by_fx.setdefault(eid, {})[fx_id] = int(est_val)

    for eid, el in live_elements.items():
        eid_int = int(eid)
        official_b = int(el.get("official_live_bonus", el.get("bonus", 0)) or 0)
        el["official_live_bonus"] = official_b
        el["bonus"] = official_b
        el["bonus_included_in_total"] = bool(official_b > 0)

        per_fx_est = elem_est_bonus_by_fx.get(eid_int, {})
        el["fixture_estimated_bonus"] = dict(per_fx_est)

        if elem_all_fx_finished.get(eid_int, False) and not elem_has_unconfirmed_fx.get(eid_int, False):
            el["estimated_provisional_bonus"] = None
            el["fixture_estimated_bonus"] = {}
            el["bonus_source"] = "CONFIRMED"
        elif per_fx_est:
            el["estimated_provisional_bonus"] = sum(per_fx_est.values())
            el["bonus_source"] = "BPS_ESTIMATE"
        elif official_b > 0 or elem_has_official_live.get(eid_int, False):
            el["estimated_provisional_bonus"] = None
            el["bonus_source"] = "OFFICIAL_LIVE"
        elif elem_has_unconfirmed_fx.get(eid_int, False):
            el["estimated_provisional_bonus"] = None
            el["bonus_source"] = "PENDING"
        else:
            el["estimated_provisional_bonus"] = None
            el["bonus_source"] = "NONE"

    return live_elements


def compute_adaptive_cadence(
    fixtures: List[Dict[str, Any]],
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Determine the adaptive refresh window, backend cache TTL, and recommended frontend poll
    interval purely from fixture statuses and kickoff times.
    """
    ref_now = _to_naive_utc(now_utc) or datetime.utcnow()
    if not fixtures:
        return {
            "refresh_window": "NO_FIXTURES",
            "cache_ttl_seconds": TTL_ACTIVE_MATCH_SECONDS,
            "recommended_poll_seconds": POLL_ACTIVE_MATCH_SECONDS,
            "next_kickoff_utc": None,
        }

    statuses = [str(f.get("status") or "NOT_STARTED").upper() for f in fixtures]
    any_live = any(st == "LIVE" for st in statuses)
    provisional_fxs = [f for f, st in zip(fixtures, statuses) if st == "FINISHED_PROVISIONAL"]
    any_provisional = bool(provisional_fxs)

    not_started_kos: List[datetime] = []
    for f, st in zip(fixtures, statuses):
        if st == "NOT_STARTED":
            ko = _parse_iso_utc(f.get("kickoff_time_utc"))
            if ko is not None:
                not_started_kos.append(ko)

    next_ko = min(not_started_kos) if not_started_kos else None
    next_ko_iso = (next_ko.isoformat() + "Z") if next_ko is not None else None
    seconds_to_next_ko = (next_ko - ref_now).total_seconds() if next_ko is not None else None

    imminent_or_overdue_ko = (
        seconds_to_next_ko is not None
        and seconds_to_next_ko <= PRE_KICKOFF_RESUME_LEAD_SECONDS
    )

    # 1. Active match window: live fixture in play OR within 2 minutes of next kickoff
    if any_live or imminent_or_overdue_ko:
        return {
            "refresh_window": "ACTIVE_MATCH",
            "cache_ttl_seconds": TTL_ACTIVE_MATCH_SECONDS,
            "recommended_poll_seconds": POLL_ACTIVE_MATCH_SECONDS,
            "next_kickoff_utc": next_ko_iso,
        }

    # 2. All non-postponed fixtures are officially FINISHED -> stop live polling (hand over to P5 season sync)
    any_not_started = any(st == "NOT_STARTED" for st in statuses)
    if not any_provisional and not any_not_started:
        return {
            "refresh_window": "ALL_FINISHED",
            "cache_ttl_seconds": TTL_ALL_FINISHED_SECONDS,
            "recommended_poll_seconds": None,
            "next_kickoff_utc": None,
        }

    # Helper to cap sleep interval so polling resumes ~2 min before next kickoff
    def _cap_before_next_ko(default_seconds: int) -> int:
        if seconds_to_next_ko is None:
            return default_seconds
        until_resume = max(POLL_ACTIVE_MATCH_SECONDS, int(seconds_to_next_ko - PRE_KICKOFF_RESUME_LEAD_SECONDS))
        return min(default_seconds, until_resume)

    # 3. Finished-provisional fixtures awaiting bonus / official finalization
    if any_provisional:
        # Distinguish immediate post-match provisional bonus window (~2-3 min) from overnight/between-day
        # provisional heartbeat (~10 min) when more fixtures remain later in the GW.
        recent_provisional = False
        for fx in provisional_fxs:
            ko = _parse_iso_utc(fx.get("kickoff_time_utc"))
            if ko is None:
                recent_provisional = True
                break
            elapsed_since_est_ft = (ref_now - ko).total_seconds() - MATCH_NOMINAL_DURATION_SECONDS
            if elapsed_since_est_ft <= RECENT_PROVISIONAL_WINDOW_SECONDS:
                recent_provisional = True
                break

        if recent_provisional or not any_not_started:
            ttl_sec = _cap_before_next_ko(TTL_FINISHED_PROVISIONAL_SECONDS)
            poll_sec = _cap_before_next_ko(POLL_FINISHED_PROVISIONAL_SECONDS)
            return {
                "refresh_window": "FINISHED_PROVISIONAL",
                "cache_ttl_seconds": ttl_sec,
                "recommended_poll_seconds": poll_sec,
                "next_kickoff_utc": next_ko_iso,
            }

        ttl_sec = _cap_before_next_ko(TTL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS)
        poll_sec = _cap_before_next_ko(POLL_BETWEEN_PROVISIONAL_HEARTBEAT_SECONDS)
        return {
            "refresh_window": "BETWEEN_MATCHES_PROVISIONAL",
            "cache_ttl_seconds": ttl_sec,
            "recommended_poll_seconds": poll_sec,
            "next_kickoff_utc": next_ko_iso,
        }

    # 4. Pure between-matches window: no active or provisional fixtures, only future NOT_STARTED matches
    sleep_sec = _cap_before_next_ko(MAX_BETWEEN_SLEEP_SECONDS)
    return {
        "refresh_window": "BETWEEN_MATCHES",
        "cache_ttl_seconds": sleep_sec,
        "recommended_poll_seconds": sleep_sec,
        "next_kickoff_utc": next_ko_iso,
    }


@dataclass
class LiveMatchdaySnapshot:
    gameweek: int
    live_elements: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    fixtures: List[Dict[str, Any]] = field(default_factory=list)
    fetched_at_utc: Optional[str] = None
    fetched_at_mono: float = 0.0
    is_stale: bool = False
    refresh_window: str = "NO_FIXTURES"
    cache_ttl_seconds: int = TTL_ACTIVE_MATCH_SECONDS
    recommended_poll_seconds: Optional[int] = POLL_ACTIVE_MATCH_SECONDS
    next_kickoff_utc: Optional[str] = None
    upstream_error: Optional[str] = None
    consecutive_failures: int = 0
    backoff_until_mono: float = 0.0
    has_upstream_data: bool = False

    def to_api_dict(self) -> Dict[str, Any]:
        return {
            "gameweek": self.gameweek,
            "elements": self.live_elements,
            "fixtures": self.fixtures,
            "fetched_at_utc": self.fetched_at_utc,
            "live_data_stale": self.is_stale,
            "refresh_window": self.refresh_window,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "recommended_poll_seconds": self.recommended_poll_seconds,
            "next_kickoff_utc": self.next_kickoff_utc,
            "upstream_error": self.upstream_error,
        }


class _UpstreamHTTPError(RuntimeError):
    def __init__(self, message: str, status_code: Optional[int] = None, retry_after_seconds: Optional[float] = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


class LiveMatchdayRefresher:
    """
    Thread-safe, single-flight in-memory live matchday refresher for FastAPI.
    Coalesces concurrent requests per GW so only one upstream refresh executes at a time.
    """

    def __init__(
        self,
        base_url: str = settings.FPL_API_BASE_URL,
        timeout_seconds: float = 10.0,
        clock_mono: Callable[[], float] = time.monotonic,
        clock_utc: Callable[[], datetime] = datetime.utcnow,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = float(timeout_seconds)
        self._clock_mono = clock_mono
        self._clock_utc = clock_utc

        self._state_lock = threading.Lock()
        self._snapshots: Dict[int, LiveMatchdaySnapshot] = {}
        self._inflight: Dict[int, threading.Event] = {}

        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        })

    def clear(self, gw: Optional[int] = None) -> None:
        with self._state_lock:
            if gw is None:
                self._snapshots.clear()
            else:
                self._snapshots.pop(int(gw), None)

    def _get_json(self, path: str, now_utc: datetime) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            resp = self._session.get(url, timeout=self.timeout_seconds)
        except Exception as exc:
            raise _UpstreamHTTPError(f"Network/timeout fetching {path}: {exc}") from exc

        retry_after = parse_retry_after_seconds(resp.headers.get("Retry-After"), now_utc=now_utc)
        if resp.status_code == 429:
            raise _UpstreamHTTPError(
                f"Rate limited (HTTP 429) fetching {path}",
                status_code=429,
                retry_after_seconds=retry_after,
            )
        if resp.status_code >= 500:
            raise _UpstreamHTTPError(
                f"Upstream server error (HTTP {resp.status_code}) fetching {path}",
                status_code=resp.status_code,
                retry_after_seconds=retry_after,
            )
        if not resp.ok:
            raise _UpstreamHTTPError(
                f"Unexpected HTTP {resp.status_code} fetching {path}",
                status_code=resp.status_code,
            )
        try:
            return resp.json()
        except Exception as exc:
            raise _UpstreamHTTPError(f"Invalid JSON from {path}: {exc}") from exc

    def _fetch_combined_upstream(
        self,
        gw: int,
        now_utc: datetime,
    ) -> Tuple[Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
        """Fetch /event/{gw}/live/ and /fixtures/?event={gw} together as one consistent unit."""
        live_raw = self._get_json(f"event/{int(gw)}/live/", now_utc=now_utc)
        fixtures_raw = self._get_json(f"fixtures/?event={int(gw)}", now_utc=now_utc)

        if not isinstance(live_raw, dict):
            raise _UpstreamHTTPError(f"Malformed live payload for GW{gw}")
        if not isinstance(fixtures_raw, list):
            raise _UpstreamHTTPError(f"Malformed fixtures payload for GW{gw}")

        live_elements = parse_live_elements_payload(live_raw)
        if not live_elements:
            raise _UpstreamHTTPError(f"Empty live elements payload for GW{gw}")

        norm_fixtures = [
            normalize_upstream_fixture(f, fallback_gw=gw)
            for f in fixtures_raw
            if isinstance(f, dict) and f.get("id") is not None
        ]
        live_elements = enrich_live_elements_with_provisional_bonus(live_elements, norm_fixtures)
        return live_elements, norm_fixtures

    @staticmethod
    def _load_db_seed_fixtures(db: Optional[Session], gw: int) -> List[Dict[str, Any]]:
        if db is None:
            return []
        try:
            rows = (
                db.query(Fixture)
                .filter(Fixture.event_id == int(gw))
                .order_by(Fixture.id.asc())
                .all()
            )
            return [normalize_db_fixture(r) for r in rows]
        except Exception:
            return []

    def _recompute_snapshot_cadence(
        self,
        snap: LiveMatchdaySnapshot,
        fallback_fixtures: List[Dict[str, Any]],
        now_utc: datetime,
    ) -> LiveMatchdaySnapshot:
        eff_fixtures = snap.fixtures if snap.fixtures else fallback_fixtures
        cadence = compute_adaptive_cadence(eff_fixtures, now_utc=now_utc)
        return LiveMatchdaySnapshot(
            gameweek=snap.gameweek,
            live_elements=snap.live_elements,
            fixtures=eff_fixtures,
            fetched_at_utc=snap.fetched_at_utc,
            fetched_at_mono=snap.fetched_at_mono,
            is_stale=snap.is_stale,
            refresh_window=cadence["refresh_window"],
            cache_ttl_seconds=cadence["cache_ttl_seconds"],
            recommended_poll_seconds=cadence["recommended_poll_seconds"],
            next_kickoff_utc=cadence["next_kickoff_utc"],
            upstream_error=snap.upstream_error,
            consecutive_failures=snap.consecutive_failures,
            backoff_until_mono=snap.backoff_until_mono,
            has_upstream_data=snap.has_upstream_data,
        )

    def get_live_snapshot(
        self,
        gw: int,
        db: Optional[Session] = None,
        *,
        force_refresh: bool = False,
        allow_external_fetch: bool = True,
    ) -> LiveMatchdaySnapshot:
        """
        Return the latest consistent live snapshot for `gw`, refreshing upstream ONLY when due
        and coalescing concurrent requests via per-GW single-flight coordination.
        """
        gw_num = int(gw)
        seed_fixtures = self._load_db_seed_fixtures(db, gw_num)

        while True:
            now_mono = float(self._clock_mono())
            now_utc = _to_naive_utc(self._clock_utc()) or datetime.utcnow()
            wait_event: Optional[threading.Event] = None
            is_leader = False

            with self._state_lock:
                existing = self._snapshots.get(gw_num)
                if existing is not None:
                    eff_fixtures = existing.fixtures if existing.fixtures else seed_fixtures
                    cadence = compute_adaptive_cadence(eff_fixtures, now_utc=now_utc)
                    ttl = int(cadence["cache_ttl_seconds"])
                    age = now_mono - existing.fetched_at_mono

                    # 1. Fresh valid cache hit (unless force_refresh requested)
                    if (
                        not force_refresh
                        and existing.has_upstream_data
                        and not existing.is_stale
                        and age < ttl
                    ):
                        return self._recompute_snapshot_cadence(existing, seed_fixtures, now_utc)

                    # 2. Active backoff / Retry-After window (unless explicit force_refresh)
                    if not force_refresh and now_mono < existing.backoff_until_mono:
                        stale_view = self._recompute_snapshot_cadence(existing, seed_fixtures, now_utc)
                        stale_view.is_stale = True
                        return stale_view

                # 3. External fetching disabled or DEMO_MODE -> return cached or seed-only view
                if settings.DEMO_MODE or not allow_external_fetch:
                    if existing is not None:
                        return self._recompute_snapshot_cadence(existing, seed_fixtures, now_utc)
                    cadence = compute_adaptive_cadence(seed_fixtures, now_utc=now_utc)
                    return LiveMatchdaySnapshot(
                        gameweek=gw_num,
                        live_elements={},
                        fixtures=seed_fixtures,
                        fetched_at_utc=None,
                        fetched_at_mono=0.0,
                        is_stale=True,
                        refresh_window=cadence["refresh_window"],
                        cache_ttl_seconds=cadence["cache_ttl_seconds"],
                        recommended_poll_seconds=cadence["recommended_poll_seconds"],
                        next_kickoff_utc=cadence["next_kickoff_utc"],
                        upstream_error="External live fetch disabled.",
                        has_upstream_data=False,
                    )

                # 4. Single-flight check: join an in-progress refresh or become the leader
                inflight = self._inflight.get(gw_num)
                if inflight is not None:
                    wait_event = inflight
                else:
                    leader_event = threading.Event()
                    self._inflight[gw_num] = leader_event
                    is_leader = True

            # Follower waits outside lock for the sole leader to finish
            if not is_leader and wait_event is not None:
                wait_event.wait(timeout=INFLIGHT_WAIT_TIMEOUT_SECONDS)
                with self._state_lock:
                    updated = self._snapshots.get(gw_num)
                    if updated is not None:
                        ref_now = _to_naive_utc(self._clock_utc()) or datetime.utcnow()
                        return self._recompute_snapshot_cadence(updated, seed_fixtures, ref_now)
                # Edge case: leader finished without storing anything; re-check once
                force_refresh = False
                continue

            # Leader performs the single combined upstream fetch outside _state_lock
            try:
                live_elements, norm_fixtures = self._fetch_combined_upstream(gw_num, now_utc=now_utc)
                done_mono = float(self._clock_mono())
                done_utc = _to_naive_utc(self._clock_utc()) or datetime.utcnow()
                fetched_iso = done_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                eff_fixtures = norm_fixtures if norm_fixtures else seed_fixtures
                cadence = compute_adaptive_cadence(eff_fixtures, now_utc=done_utc)

                snap = LiveMatchdaySnapshot(
                    gameweek=gw_num,
                    live_elements=live_elements,
                    fixtures=eff_fixtures,
                    fetched_at_utc=fetched_iso,
                    fetched_at_mono=done_mono,
                    is_stale=False,
                    refresh_window=cadence["refresh_window"],
                    cache_ttl_seconds=cadence["cache_ttl_seconds"],
                    recommended_poll_seconds=cadence["recommended_poll_seconds"],
                    next_kickoff_utc=cadence["next_kickoff_utc"],
                    upstream_error=None,
                    consecutive_failures=0,
                    backoff_until_mono=0.0,
                    has_upstream_data=True,
                )
                with self._state_lock:
                    self._snapshots[gw_num] = snap
                return snap

            except Exception as exc:
                fail_mono = float(self._clock_mono())
                fail_utc = _to_naive_utc(self._clock_utc()) or datetime.utcnow()
                retry_after = getattr(exc, "retry_after_seconds", None)
                err_msg = str(exc)
                logger.warning("Live matchday refresh failed for GW%s: %s", gw_num, err_msg)

                with self._state_lock:
                    prev = self._snapshots.get(gw_num)
                    failures = (prev.consecutive_failures if prev is not None else 0) + 1
                    exp_backoff = min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * (2 ** (failures - 1)))
                    wait_sec = max(exp_backoff, float(retry_after)) if retry_after is not None else exp_backoff
                    backoff_until = fail_mono + wait_sec

                    if prev is not None and prev.has_upstream_data:
                        # Preserve last known good snapshot; mark stale and apply backoff
                        eff_fixtures = prev.fixtures if prev.fixtures else seed_fixtures
                        cadence = compute_adaptive_cadence(eff_fixtures, now_utc=fail_utc)
                        stale_snap = LiveMatchdaySnapshot(
                            gameweek=gw_num,
                            live_elements=prev.live_elements,
                            fixtures=eff_fixtures,
                            fetched_at_utc=prev.fetched_at_utc,
                            fetched_at_mono=prev.fetched_at_mono,
                            is_stale=True,
                            refresh_window=cadence["refresh_window"],
                            cache_ttl_seconds=cadence["cache_ttl_seconds"],
                            recommended_poll_seconds=max(
                                int(cadence["recommended_poll_seconds"] or POLL_ACTIVE_MATCH_SECONDS),
                                int(round(wait_sec)),
                            )
                            if cadence["recommended_poll_seconds"] is not None
                            else None,
                            next_kickoff_utc=cadence["next_kickoff_utc"],
                            upstream_error=err_msg,
                            consecutive_failures=failures,
                            backoff_until_mono=backoff_until,
                            has_upstream_data=True,
                        )
                        self._snapshots[gw_num] = stale_snap
                        return stale_snap

                    # No prior good snapshot exists yet -> store backoff metadata without caching empty data as valid
                    cadence = compute_adaptive_cadence(seed_fixtures, now_utc=fail_utc)
                    empty_fail = LiveMatchdaySnapshot(
                        gameweek=gw_num,
                        live_elements={},
                        fixtures=seed_fixtures,
                        fetched_at_utc=None,
                        fetched_at_mono=0.0,
                        is_stale=True,
                        refresh_window=cadence["refresh_window"],
                        cache_ttl_seconds=cadence["cache_ttl_seconds"],
                        recommended_poll_seconds=max(
                            int(cadence["recommended_poll_seconds"] or POLL_ACTIVE_MATCH_SECONDS),
                            int(round(wait_sec)),
                        )
                        if cadence["recommended_poll_seconds"] is not None
                        else None,
                        next_kickoff_utc=cadence["next_kickoff_utc"],
                        upstream_error=err_msg,
                        consecutive_failures=failures,
                        backoff_until_mono=backoff_until,
                        has_upstream_data=False,
                    )
                    self._snapshots[gw_num] = empty_fail
                    return empty_fail

            finally:
                with self._state_lock:
                    ev = self._inflight.pop(gw_num, None)
                    if ev is not None:
                        ev.set()


_SHARED_LIVE_REFRESHER = LiveMatchdayRefresher()


def get_live_matchday_refresher() -> LiveMatchdayRefresher:
    """Return the process-wide shared single-flight LiveMatchdayRefresher instance."""
    return _SHARED_LIVE_REFRESHER


def clear_live_matchday_cache(gw: Optional[int] = None) -> None:
    """Clear the shared in-memory live matchday cache (used by tests and manual full syncs)."""
    _SHARED_LIVE_REFRESHER.clear(gw=gw)
