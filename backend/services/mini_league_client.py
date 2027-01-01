"""
Product Development P4 — Read-Only Official FPL Classic Mini-League API Client.

Fetches public read-only classic mini-league memberships, standings pages, rival GW picks,
and rival histories from the official FPL API with:
  - Thread-safe in-memory TTL caching (minimizes repeat requests and avoids rate limits).
  - Honest stale-cache fallback on HTTP 429 / 5xx / timeout / offline errors.
  - Strictly read-only public GET requests (never modifies any FPL account).
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.config import settings

logger = logging.getLogger("mini_league_client")

_ML_CACHE: Dict[str, Tuple[float, str, Any]] = {}
_ML_CACHE_LOCK = threading.RLock()

TTL_ENTRY_PROFILE = 300.0        # 5 min
TTL_LEAGUE_STANDINGS = 180.0     # 3 min
TTL_RIVAL_PICKS_LIVE = 120.0     # 2 min
TTL_RIVAL_PICKS_SETTLED = 1800.0 # 30 min
TTL_RIVAL_HISTORY = 900.0        # 15 min


def clear_mini_league_cache() -> None:
    """Clear the in-memory mini-league cache (primarily for tests / explicit refresh)."""
    with _ML_CACHE_LOCK:
        _ML_CACHE.clear()


class MiniLeagueAPIClient:
    """
    Resilient read-only HTTP client for official FPL classic mini-league endpoints.
    Returns structured tuples: `(data, status, fetched_at_utc, error_message)` where
    `status` is one of `"LIVE"`, `"CACHED"`, `"STALE_FALLBACK"`, `"UNAVAILABLE"`.
    """

    def __init__(
        self,
        base_url: str = settings.FPL_API_BASE_URL,
        allow_external_fetch: bool = True,
        timeout_seconds: float = 12.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.allow_external_fetch = bool(allow_external_fetch)
        self.timeout_seconds = float(timeout_seconds)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
            }
        )

    def _get_json(
        self,
        cache_key: str,
        path: str,
        ttl: float,
        force_refresh: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str, Optional[str], Optional[str]]:
        now = time.time()
        stale_entry: Optional[Tuple[float, str, Any]] = None

        with _ML_CACHE_LOCK:
            cached = _ML_CACHE.get(cache_key)
            if cached is not None:
                ts, fetched_iso, payload = cached
                if not force_refresh and (now - ts) < ttl:
                    return payload, "CACHED", fetched_iso, None
                stale_entry = cached

        if settings.DEMO_MODE or not self.allow_external_fetch:
            if stale_entry is not None:
                return stale_entry[2], "STALE_FALLBACK", stale_entry[1], "External FPL API fetch disabled; showing cached snapshot."
            reason = (
                "Live FPL API requests are disabled in synthetic demo mode."
                if settings.DEMO_MODE
                else "External FPL API fetch disabled."
            )
            return None, "UNAVAILABLE", None, reason

        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            resp = self.session.get(url, timeout=self.timeout_seconds)
            if resp.status_code == 429:
                raise requests.HTTPError("Rate limited (HTTP 429) by FPL API.", response=resp)
            if resp.status_code == 404:
                return None, "UNAVAILABLE", None, f"Resource not found on FPL API ({path})."
            resp.raise_for_status()
            payload = resp.json()
            fetched_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with _ML_CACHE_LOCK:
                _ML_CACHE[cache_key] = (time.time(), fetched_iso, payload)
            return payload, "LIVE", fetched_iso, None
        except Exception as exc:
            logger.warning("FPL mini-league GET failed for %s: %s", path, exc)
            if stale_entry is not None:
                return (
                    stale_entry[2],
                    "STALE_FALLBACK",
                    stale_entry[1],
                    f"Live FPL API unavailable ({exc}); using cached snapshot from {stale_entry[1]}.",
                )
            return None, "UNAVAILABLE", None, f"FPL API unavailable: {exc}"

    def get_entry_profile(
        self,
        entry_id: int,
        force_refresh: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str, Optional[str], Optional[str]]:
        return self._get_json(
            cache_key=f"entry_profile_{int(entry_id)}",
            path=f"entry/{int(entry_id)}/",
            ttl=TTL_ENTRY_PROFILE,
            force_refresh=force_refresh,
        )

    def get_classic_standings(
        self,
        league_id: int,
        page: int = 1,
        force_refresh: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str, Optional[str], Optional[str]]:
        page_num = max(1, int(page))
        return self._get_json(
            cache_key=f"classic_standings_{int(league_id)}_p{page_num}",
            path=f"leagues-classic/{int(league_id)}/standings/?page_standings={page_num}",
            ttl=TTL_LEAGUE_STANDINGS,
            force_refresh=force_refresh,
        )

    def get_entry_gw_picks(
        self,
        entry_id: int,
        gw: int,
        is_live_gw: bool = False,
        force_refresh: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str, Optional[str], Optional[str]]:
        ttl = TTL_RIVAL_PICKS_LIVE if is_live_gw else TTL_RIVAL_PICKS_SETTLED
        return self._get_json(
            cache_key=f"entry_picks_{int(entry_id)}_gw{int(gw)}",
            path=f"entry/{int(entry_id)}/event/{int(gw)}/picks/",
            ttl=ttl,
            force_refresh=force_refresh,
        )

    def get_entry_history(
        self,
        entry_id: int,
        force_refresh: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str, Optional[str], Optional[str]]:
        return self._get_json(
            cache_key=f"entry_history_{int(entry_id)}",
            path=f"entry/{int(entry_id)}/history/",
            ttl=TTL_RIVAL_HISTORY,
            force_refresh=force_refresh,
        )
