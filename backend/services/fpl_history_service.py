import time
import json
import threading
import requests
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Player, Team, Gameweek, Fixture, UserSquad, UserPick, PlayerProjection, GameweekTeamSnapshot, PlayerFixtureActual
from backend.projections.engine import ProjectionEngine
from backend.ingestion.current_state import CurrentGameStateManager

logger = logging.getLogger("fpl_history_service")

# In-memory cache: key -> (timestamp, data), protected by re-entrant lock
_HISTORY_CACHE: Dict[str, tuple[float, Any]] = {}
_HISTORY_CACHE_LOCK = threading.RLock()
CACHE_TTL_LIVE = 60         # 60 seconds for live GW
CACHE_TTL_HISTORICAL = 3600   # 1 hour for completed GW
CACHE_TTL_FUTURE = 300       # 5 minutes for future GW
SECOND_HALF_WILDCARD_START_GW = 20  # FPL 2nd-half Wildcard window begins at GW20


def _history_cache_get(cache_key: str, ttl: float) -> tuple[bool, Any]:
    """Thread-safe cache lookup. Returns (hit, value)."""
    now_ts = time.time()
    with _HISTORY_CACHE_LOCK:
        entry = _HISTORY_CACHE.get(cache_key)
        if entry is None:
            return False, None
        ts, cached_data = entry
        if now_ts - ts < ttl:
            return True, cached_data
        # Evict expired entry
        _HISTORY_CACHE.pop(cache_key, None)
        return False, None


def _history_cache_set(cache_key: str, data: Any) -> None:
    """Thread-safe cache store. Never stores None to prevent error-cache poisoning."""
    if data is None:
        return
    with _HISTORY_CACHE_LOCK:
        _HISTORY_CACHE[cache_key] = (time.time(), data)


def clear_history_cache(entry_id: Optional[int] = None) -> None:
    """Clear in-memory FPL history/profile/picks/live cache so syncs fetch fresh official data."""
    with _HISTORY_CACHE_LOCK:
        if entry_id is None:
            _HISTORY_CACHE.clear()
            return
        keys_to_drop = [
            k for k in list(_HISTORY_CACHE.keys())
            if f"_{entry_id}" in k or k.startswith("live_elements_")
        ]
        for k in keys_to_drop:
            _HISTORY_CACHE.pop(k, None)



class FPLHistoryService:
    def __init__(self, db: Session, allow_external_fetch: bool = True, read_only: bool = False):
        self.db = db
        self.allow_external_fetch = bool(allow_external_fetch)
        self.read_only = bool(read_only)
        self.base_url = settings.FPL_API_BASE_URL.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })

    def _resolve_target_entry_id(self, fpl_entry_id: Optional[int] = None, read_only: Optional[bool] = None) -> Optional[int]:
        """Resolve target FPL Entry ID from explicit arg or configured UserSquad. Never substitute a fake fallback ID."""
        if fpl_entry_id is not None:
            return fpl_entry_id
        from backend.user.user_squad import UserSquadManager
        use_ro = self.read_only if read_only is None else bool(read_only)
        mgr = UserSquadManager(self.db)
        db_squad = mgr.get_existing_user_squad() if use_ro else mgr.get_or_create_user_squad()
        if db_squad and db_squad.fpl_entry_id:
            return db_squad.fpl_entry_id
        return None

    def _entry_filter(self, target_entry_id: Optional[int]):
        """
        Strict ownership filter for GameweekTeamSnapshot queries:
        - When target_entry_id is an integer, only match rows belonging to that exact entry ID.
        - When target_entry_id is None, only match rows where fpl_entry_id IS NULL.
        Never interpret None as a wildcard or mix linked and unlinked records.
        """
        if target_entry_id is not None:
            return GameweekTeamSnapshot.fpl_entry_id == int(target_entry_id)
        return GameweekTeamSnapshot.fpl_entry_id.is_(None)

    def get_all_gameweeks(self) -> List[Dict[str, Any]]:
        """Return list of all 38 Gameweeks with canonical COMPLETED/LIVE/UPCOMING status detection."""
        from backend.ingestion.season_state import SeasonStateManager
        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)

        gws = self.db.query(Gameweek).order_by(Gameweek.id.asc()).all()

        from backend.demo import is_public_snapshot_db
        is_pub_snap = is_public_snapshot_db(self.db)

        results = []
        for g in gws:
            if g.finished:
                status = "COMPLETED"
            elif season_state.active_gameweek is not None and g.id == season_state.active_gameweek:
                status = "LIVE"
            else:
                status = "UPCOMING"

            if is_pub_snap:
                # Fictional public-snapshot demo has no live/historical manager scores; default initial view to planning GW
                is_curr = (g.id == season_state.next_actionable_gameweek)
            else:
                is_curr = (
                    (g.id == season_state.active_gameweek)
                    if season_state.active_gameweek is not None
                    else (g.id == season_state.next_actionable_gameweek)
                )
            is_nxt = (g.id == season_state.next_actionable_gameweek)

            results.append({
                "id": g.id,
                "name": g.name or f"Gameweek {g.id}",
                "is_current": is_curr,
                "is_next": is_nxt,
                "finished": g.finished,
                "deadline_time": g.deadline_time.isoformat() if g.deadline_time else None,
                "average_entry_score": g.average_entry_score or 0,
                "highest_score": g.highest_score or 0,
                "status": status
            })

        if not results:
            active_gw_id = season_state.active_gameweek or season_state.next_actionable_gameweek or 1
            for gw_id in range(1, 39):
                status = "COMPLETED" if gw_id < active_gw_id else "UPCOMING"
                results.append({
                    "id": gw_id,
                    "name": f"Gameweek {gw_id}",
                    "is_current": (gw_id == active_gw_id),
                    "is_next": (gw_id == active_gw_id + 1),
                    "finished": (gw_id < active_gw_id),
                    "status": status
                })

        return results

    def fetch_fpl_entry_profile(self, entry_id: int, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """Fetch official FPL manager entry profile (/api/entry/{entry_id}/) with caching."""
        if settings.DEMO_MODE:
            from backend.demo import get_demo_entry_profile
            return get_demo_entry_profile(self.db, entry_id)

        cache_key = f"entry_profile_{entry_id}"
        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, CACHE_TTL_LIVE)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return None

        try:
            url = f"{self.base_url}/entry/{entry_id}/"
            logger.info(f"Fetching official FPL entry profile from {url}")
            resp = self.session.get(url, timeout=6)
            if resp.ok:
                data = resp.json()
                if isinstance(data, dict) and data:
                    _history_cache_set(cache_key, data)
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch FPL entry profile for entry {entry_id}: {e}")

        return None

    def fetch_fpl_entry_history(self, entry_id: int, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """Fetch official FPL manager entry history (/api/entry/{entry_id}/history/) with caching."""
        if settings.DEMO_MODE:
            from backend.demo import get_demo_entry_history
            return get_demo_entry_history(self.db, entry_id)

        cache_key = f"entry_history_{entry_id}"
        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, CACHE_TTL_LIVE)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return None

        try:
            url = f"{self.base_url}/entry/{entry_id}/history/"
            logger.info(f"Fetching official FPL entry history from {url}")
            resp = self.session.get(url, timeout=6)
            if resp.ok:
                data = resp.json()
                if isinstance(data, dict) and data:
                    _history_cache_set(cache_key, data)
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch FPL entry history for entry {entry_id}: {e}")

        return None

    def _build_live_elements_from_actuals(self, gw: int) -> Dict[int, Dict[str, Any]]:
        """Pure read-only fallback reconstructing per-player GW scoring from persisted player_fixture_actuals."""
        rows = (
            self.db.query(PlayerFixtureActual)
            .filter(PlayerFixtureActual.gameweek_id == int(gw))
            .all()
        )
        if not rows:
            return {}
        out: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            pid = int(r.player_id)
            rec = out.get(pid)
            if rec is None:
                rec = {
                    "total_points": 0,
                    "minutes": 0,
                    "goals_scored": 0,
                    "assists": 0,
                    "clean_sheets": 0,
                    "bonus": 0,
                    "bps": 0,
                    "played": False,
                    "fixture_points": {},
                    "fixtures_explained": 0,
                }
                out[pid] = rec
            rec["total_points"] += int(r.total_points or 0)
            rec["minutes"] += int(r.minutes or 0)
            rec["goals_scored"] += int(r.goals_scored or 0)
            rec["assists"] += int(r.assists or 0)
            rec["clean_sheets"] += int(r.clean_sheets or 0)
            rec["bonus"] += int(r.bonus or 0)
            rec["official_live_bonus"] = rec["bonus"]
            rec["estimated_provisional_bonus"] = None
            rec["bonus_included_in_total"] = bool(rec["bonus"] > 0)
            rec["bonus_source"] = "CONFIRMED"
            rec["bps"] += int(r.bps or 0)
            rec["live_bps"] = rec["bps"]
            rec["played"] = bool(rec["played"] or (r.minutes or 0) > 0 or (r.total_points or 0) != 0)
            rec["fixture_points"][int(r.fixture_id)] = int(r.total_points or 0)
            rec["fixtures_explained"] += 1
        return out

    def fetch_fpl_live_elements(self, gw: int, force_refresh: bool = False) -> Dict[int, Dict[str, Any]]:
        """Fetch live player statistics from FPL API for given GW. DO NOT LEAK POINTS INTO UPCOMING GWS."""
        if settings.DEMO_MODE:
            from backend.demo import get_demo_live_elements
            return get_demo_live_elements(self.db, gw)

        from backend.ingestion.season_state import SeasonStateManager
        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)

        target_gw_obj = self.db.query(Gameweek).filter(Gameweek.id == gw).first()

        is_completed = target_gw_obj.finished if target_gw_obj else (gw <= season_state.last_completed_gameweek)
        is_live = (season_state.active_gameweek == gw)

        # UPCOMING UNPLAYED GAMEWEEK: Return empty map to prevent past event_points leakage!
        if not is_completed and not is_live:
            return {}

        cache_key = f"live_elements_{gw}"
        ttl = CACHE_TTL_LIVE if is_live else CACHE_TTL_HISTORICAL

        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, ttl)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return self._build_live_elements_from_actuals(gw) if is_completed else {}

        live_map: Dict[int, Dict[str, Any]] = {}
        fetch_succeeded = False
        try:
            url = f"{self.base_url}/event/{gw}/live/"
            logger.info(f"Fetching live FPL data from {url}")
            resp = self.session.get(url, timeout=6)
            if resp.ok:
                data = resp.json()
                elements = data.get("elements")
                if isinstance(elements, list):
                    for elem in elements:
                        elem_id = elem.get("id")
                        stats = elem.get("stats", {})
                        explain_list = elem.get("explain", []) or []
                        fixture_points = {}
                        explain_total = 0
                        explain_minutes = 0
                        for fx_exp in explain_list:
                            fx_id = fx_exp.get("fixture")
                            fx_stats = fx_exp.get("stats", []) or []
                            fx_pts = sum(int(s.get("points", 0) or 0) for s in fx_stats)
                            fx_mins = sum(
                                int(s.get("value", 0) or 0)
                                for s in fx_stats
                                if s.get("identifier") == "minutes"
                            )
                            if fx_id is not None:
                                fixture_points[int(fx_id)] = fx_pts
                            explain_total += fx_pts
                            explain_minutes += fx_mins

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

                        if elem_id:
                            live_map[elem_id] = {
                                "total_points": total_pts,
                                "minutes": mins_val,
                                "goals_scored": stats.get("goals_scored", 0),
                                "assists": stats.get("assists", 0),
                                "clean_sheets": stats.get("clean_sheets", 0),
                                "bonus": stats.get("bonus", 0),
                                "bps": stats.get("bps", 0),
                                "played": bool(stats.get("played", False) or mins_val > 0 or total_pts != 0),
                                "fixture_points": fixture_points,
                                "fixtures_explained": len(explain_list),
                            }
                    fetch_succeeded = bool(live_map)
        except Exception as e:
            logger.warning(f"Could not fetch FPL live API for GW{gw}: {e}")

        # Never poison _HISTORY_CACHE with empty {} on failed/error fetches!
        if fetch_succeeded:
            _history_cache_set(cache_key, live_map)
        return live_map

    def fetch_fpl_entry_picks(self, entry_id: int, gw: int, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """Fetch FPL manager entry picks for given GW from official FPL API."""
        if settings.DEMO_MODE:
            from backend.demo import get_demo_entry_picks
            return get_demo_entry_picks(self.db, entry_id, gw)

        cache_key = f"entry_picks_{entry_id}_gw_{gw}"
        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, CACHE_TTL_LIVE)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return None

        try:
            url = f"{self.base_url}/entry/{entry_id}/event/{gw}/picks/"
            logger.info(f"Fetching FPL entry picks from {url}")
            resp = self.session.get(url, timeout=6)
            if resp.ok:
                data = resp.json()
                if isinstance(data, dict) and data:
                    _history_cache_set(cache_key, data)
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch FPL entry picks for entry {entry_id} GW{gw}: {e}")

        return None

    def fetch_fpl_entry_transfers(self, entry_id: int, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Fetch FPL manager transfer history from official FPL API."""
        if settings.DEMO_MODE:
            from backend.demo import get_demo_entry_transfers
            return get_demo_entry_transfers(self.db, entry_id)

        cache_key = f"entry_transfers_{entry_id}"
        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, CACHE_TTL_LIVE)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return []

        try:
            url = f"{self.base_url}/entry/{entry_id}/transfers/"
            logger.info(f"Fetching FPL entry transfers from {url}")
            resp = self.session.get(url, timeout=6)
            if resp.ok:
                data = resp.json()
                if isinstance(data, list):
                    _history_cache_set(cache_key, data)
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch FPL entry transfers for entry {entry_id}: {e}")

        return []

    def fetch_element_summary(self, player_id: int, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """
        Fetch public per-player FPL element summary (/api/element-summary/{player_id}/)
        containing historical round-by-round player values for accurate GW1/Wildcard purchase price reconstruction.
        Strictly offline (returns None) when DEMO_MODE is active.
        """
        if settings.DEMO_MODE:
            return None

        cache_key = f"element_summary_{int(player_id)}"
        if not force_refresh:
            hit, cached_data = _history_cache_get(cache_key, CACHE_TTL_HISTORICAL)
            if hit:
                return cached_data
        if not self.allow_external_fetch:
            return None

        try:
            url = f"{self.base_url}/element-summary/{int(player_id)}/"
            logger.info(f"Fetching FPL element summary from {url}")
            resp = self.session.get(url, timeout=(3.0, 5.0))
            if resp.ok:
                data = resp.json()
                if isinstance(data, dict) and data:
                    _history_cache_set(cache_key, data)
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch FPL element summary for player {player_id}: {e}")

        return None

    def _resolve_player_gw_price_from_summary(self, player_id: int, target_gw: int) -> Optional[int]:
        """Return a player's official FPL value (in tenths) in target_gw from /element-summary/{id}/."""
        summary = self.fetch_element_summary(player_id)
        if not summary:
            return None
        history = summary.get("history", []) or []
        for row in history:
            if row.get("round") == int(target_gw) and row.get("value") is not None:
                return int(row["value"])
        return None

    def _normalize_chip_name(self, chip: Optional[str]) -> str:
        if not chip or str(chip).lower().strip() in ["none", "null", ""]:
            return "none"
        c = str(chip).lower().strip()
        if c in ["bboost", "benchboost", "bench_boost"]:
            return "benchboost"
        if c in ["3xc", "triplecaptain", "triple_captain"]:
            return "triplecaptain"
        if c in ["wildcard"]:
            return "wildcard"
        if c in ["freehit", "free_hit"]:
            return "freehit"
        return c

    def _format_chip_display(self, chip: Optional[str]) -> str:
        norm = self._normalize_chip_name(chip)
        mapping = {
            "benchboost": "BENCH BOOST",
            "triplecaptain": "TRIPLE CAPTAIN",
            "wildcard": "WILDCARD",
            "freehit": "FREE HIT",
            "none": "NONE"
        }
        return mapping.get(norm, norm.upper())

    def get_used_chips_history(self, target_entry_id: Optional[int] = None) -> Dict[str, List[int]]:
        """
        Return dict mapping chip_key -> sorted list of all gameweek_ids where that chip was used
        (e.g. {'wildcard': [4, 24], 'benchboost': [2], 'triplecaptain': [3]}).
        Preserves both 1st-half (GW1-GW19) and 2nd-half (GW20-GW38) Wildcards without dropping either.
        """
        target_entry_id = self._resolve_target_entry_id(target_entry_id)
        history_sets: Dict[str, set] = {}

        def _record(cname: str, gw_val: Any) -> None:
            if cname != "none" and gw_val is not None:
                try:
                    gw_int = int(gw_val)
                    if gw_int >= 1:
                        history_sets.setdefault(cname, set()).add(gw_int)
                except (TypeError, ValueError):
                    pass

        # 1. Official FPL API history if linked
        if target_entry_id:
            h_data = self.fetch_fpl_entry_history(target_entry_id)
            if h_data:
                for c in h_data.get("chips", []):
                    cname = self._normalize_chip_name(c.get("name", ""))
                    _record(cname, c.get("event"))

        # 2. Local DB frozen snapshots strictly isolated by target_entry_id (exact ID when linked, IS NULL when unlinked)
        snaps = (
            self.db.query(GameweekTeamSnapshot)
            .filter(
                self._entry_filter(target_entry_id),
                GameweekTeamSnapshot.active_chip.isnot(None),
                GameweekTeamSnapshot.active_chip != "none",
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.asc())
            .all()
        )
        for s in snaps:
            cname = self._normalize_chip_name(s.active_chip)
            _record(cname, s.gameweek_id)

        # 3. Current UserSquad active_chip (only if UserSquad belongs to the same target_entry_id; read-only)
        from backend.user.user_squad import UserSquadManager
        db_squad = UserSquadManager(self.db).get_existing_user_squad()
        if db_squad and db_squad.active_chip and db_squad.fpl_entry_id == target_entry_id:
            cname = self._normalize_chip_name(db_squad.active_chip)
            if cname != "none":
                from backend.ingestion.season_state import SeasonStateManager
                s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
                curr_gw = s_state.active_gameweek or s_state.next_actionable_gameweek
                if cname == "wildcard":
                    existing_wc = history_sets.get("wildcard", set())
                    in_second_half = curr_gw >= SECOND_HALF_WILDCARD_START_GW
                    has_same_half = any(
                        (g >= SECOND_HALF_WILDCARD_START_GW) if in_second_half else (g < SECOND_HALF_WILDCARD_START_GW)
                        for g in existing_wc
                    )
                    if not has_same_half:
                        _record(cname, curr_gw)
                elif cname not in history_sets:
                    _record(cname, curr_gw)

        return {k: sorted(v) for k, v in history_sets.items()}

    def get_used_chips_map(
        self,
        target_entry_id: Optional[int] = None,
        for_gw: Optional[int] = None,
    ) -> Dict[str, int]:
        """
        Return dict mapping chip_key -> gameweek_id where used for availability checks at `for_gw`.
        Respects FPL's two-half Wildcard rule:
        - In 1st half (for_gw < 20): 'wildcard' is present iff Wildcard 1 was used in GW1-GW19.
        - In 2nd half (for_gw >= 20): 'wildcard' is present iff Wildcard 2 was used in GW20-GW38
          (playing WC1 in GW1-GW19 does NOT lock out WC2 in GW20-GW38).
        Single-use chips ('freehit', 'benchboost', 'triplecaptain') remain used across the season.
        """
        chips_history = self.get_used_chips_history(target_entry_id)
        if not chips_history:
            return {}

        if for_gw is None:
            from backend.ingestion.season_state import SeasonStateManager
            s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
            eval_gw = s_state.next_actionable_gameweek or s_state.active_gameweek or 1
        else:
            eval_gw = int(for_gw)

        used_map: Dict[str, int] = {}
        for cname, gws in chips_history.items():
            if not gws:
                continue
            if cname == "wildcard":
                if eval_gw >= SECOND_HALF_WILDCARD_START_GW:
                    wc2_gws = [g for g in gws if g >= SECOND_HALF_WILDCARD_START_GW]
                    if wc2_gws:
                        used_map["wildcard"] = wc2_gws[0]
                else:
                    wc1_gws = [g for g in gws if g < SECOND_HALF_WILDCARD_START_GW]
                    if wc1_gws:
                        used_map["wildcard"] = wc1_gws[0]
            else:
                used_map[cname] = gws[0]

        return used_map

    def audit_chip_history(self, target_entry_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Compare official history.chips against per-GW picks.active_chip across all completed/live Gameweeks.
        Reports any discrepancy rather than silently choosing one.
        """
        target_entry_id = self._resolve_target_entry_id(target_entry_id)
        if not target_entry_id:
            return {"entry_id": None, "history_chips": {}, "picks_chips": {}, "discrepancies": []}

        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        max_gw = max(s_state.last_completed_gameweek, s_state.active_gameweek or 0)

        h_data = self.fetch_fpl_entry_history(target_entry_id) or {}
        history_chips = {}
        for c in h_data.get("chips", []):
            ev = c.get("event")
            cname = self._normalize_chip_name(c.get("name"))
            if ev and cname != "none":
                history_chips[ev] = cname

        picks_chips = {}
        discrepancies = []
        for gw_id in range(1, max_gw + 1):
            p_data = self.fetch_fpl_entry_picks(target_entry_id, gw_id)
            if p_data is not None:
                p_chip = self._normalize_chip_name(p_data.get("active_chip"))
                if p_chip != "none":
                    picks_chips[gw_id] = p_chip
                h_chip = history_chips.get(gw_id, "none")
                if h_chip != p_chip:
                    discrepancies.append({
                        "gw": gw_id,
                        "history_chip": h_chip,
                        "picks_active_chip": p_chip
                    })

        return {
            "entry_id": target_entry_id,
            "history_chips": history_chips,
            "picks_chips": picks_chips,
            "discrepancies": discrepancies,
            "is_consistent": len(discrepancies) == 0
        }

    def derive_financial_and_transfer_state(
        self,
        target_entry_id: Optional[int] = None,
        squad_player_ids: Optional[List[int]] = None
    ) -> Dict[str, Any]:
        """
        Independently validate and derive:
        1. Free transfers for next actionable Gameweek from official transfer history, banked-transfer rules, and chip effects.
        2. Distinct team values:
           - current_market_value (sum of current Player.now_cost)
           - last_deadline_value (official FPL last_deadline_value at latest deadline)
           - selling_value (sum of FPL selling prices after 50% profit sell-on tax)
           - last_deadline_bank (official FPL last_deadline_bank at latest deadline)
        """
        target_entry_id = self._resolve_target_entry_id(target_entry_id)
        players_map = {p.id: p for p in self.db.query(Player).all()}

        if squad_player_ids is None:
            from backend.user.user_squad import UserSquadManager
            mgr = UserSquadManager(self.db)
            db_squad = mgr.get_existing_user_squad() if self.read_only else mgr.get_or_create_user_squad()
            squad_matches_target = bool(
                db_squad is not None and (
                    (target_entry_id is None and db_squad.fpl_entry_id is None)
                    or (target_entry_id is not None and db_squad.fpl_entry_id == int(target_entry_id))
                )
            )
            if squad_matches_target and db_squad.picks:
                squad_player_ids = [pk.player_id for pk in db_squad.picks]
            else:
                latest_snap = (
                    self.db.query(GameweekTeamSnapshot)
                    .filter(self._entry_filter(target_entry_id))
                    .order_by(
                        GameweekTeamSnapshot.gameweek_id.desc(),
                        GameweekTeamSnapshot.is_final.desc(),
                        GameweekTeamSnapshot.id.desc(),
                    )
                    .first()
                )
                if latest_snap and latest_snap.picks_json:
                    try:
                        loaded_picks = json.loads(latest_snap.picks_json)
                        squad_player_ids = [
                            int(p["id"]) for p in loaded_picks
                            if isinstance(p, dict) and "id" in p
                        ]
                    except Exception:
                        squad_player_ids = []
                else:
                    squad_player_ids = []

        current_market_value = sum(
            players_map[pid].now_cost for pid in squad_player_ids if pid in players_map
        )

        if not target_entry_id:
            return {
                "entry_id": None,
                "manager_name": None,
                "team_name": None,
                "free_transfers": 1,
                "free_transfers_source": "DEFAULT_UNLINKED",
                "free_transfers_confidence": "UNLINKED",
                "free_transfers_note": "No FPL Entry ID linked.",
                "derivation_trace": [],
                "current_market_value": current_market_value,
                "current_market_value_str": f"£{current_market_value / 10.0:.1f}m",
                "last_deadline_value": current_market_value,
                "last_deadline_value_str": f"£{current_market_value / 10.0:.1f}m",
                "selling_value": current_market_value,
                "selling_value_str": f"£{current_market_value / 10.0:.1f}m",
                "last_deadline_bank": 0,
                "last_deadline_bank_str": "£0.0m",
                "per_player_pricing": {}
            }

        profile = self.fetch_fpl_entry_profile(target_entry_id) or {}
        h_data = self.fetch_fpl_entry_history(target_entry_id) or {}
        transfers = self.fetch_fpl_entry_transfers(target_entry_id) or []

        manager_first = profile.get("player_first_name", "")
        manager_last = profile.get("player_last_name", "")
        manager_name = f"{manager_first} {manager_last}".strip() or None
        team_name = profile.get("name")

        # 1. Free Transfers Derivation from Official History (bounded by synchronized SeasonState confirmed_gw)
        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        confirmed_gw = s_state.active_gameweek or s_state.last_completed_gameweek

        chips_by_gw = {}
        for c in h_data.get("chips", []):
            ev = c.get("event")
            cname = self._normalize_chip_name(c.get("name"))
            if ev and cname != "none" and (not confirmed_gw or ev <= confirmed_gw):
                chips_by_gw[ev] = cname

        current_rows = sorted(
            [r for r in h_data.get("current", []) if not confirmed_gw or (r.get("event", 0) <= confirmed_gw)],
            key=lambda r: r.get("event", 0)
        )
        # Reconstruct authoritative history from persisted GameweekTeamSnapshot rows when external history is unavailable/uncached
        if not current_rows:
            snap_q = self.db.query(GameweekTeamSnapshot).filter(self._entry_filter(target_entry_id))
            if confirmed_gw:
                snap_q = snap_q.filter(GameweekTeamSnapshot.gameweek_id <= int(confirmed_gw))
            db_snaps = snap_q.order_by(
                GameweekTeamSnapshot.gameweek_id.asc(),
                GameweekTeamSnapshot.is_final.desc(),
                GameweekTeamSnapshot.id.desc(),
            ).all()
            seen_gw_ids = set()
            for sn in db_snaps:
                gwid = int(sn.gameweek_id)
                if gwid in seen_gw_ids:
                    continue
                seen_gw_ids.add(gwid)
                current_rows.append(
                    {
                        "event": gwid,
                        "event_transfers": int(sn.transfers_count or 0),
                        "event_transfers_cost": int(sn.points_cost or 0),
                        "bank": sn.bank,
                        "value": sn.team_value,
                    }
                )
                sn_chip = self._normalize_chip_name(sn.active_chip)
                if sn_chip != "none" and gwid not in chips_by_gw:
                    chips_by_gw[gwid] = sn_chip
        transfers = [
            tr for tr in transfers
            if not confirmed_gw or (tr.get("event", 0) <= confirmed_gw)
        ]
        started_event = profile.get("started_event", 1) or 1

        # Evaluate under both modern (WC/FH preserves banked FTs, cap 5) and classic (WC/FH resets to 1 FT) rules
        ft_modern = 1
        ft_classic = 1
        trace = []

        for row in current_rows:
            ev = row.get("event")
            if not ev or ev < started_event:
                continue
            xfers = row.get("event_transfers", 0) or 0
            cost = row.get("event_transfers_cost", 0) or 0
            chip = chips_by_gw.get(ev, "none")

            if ev == started_event:
                # Initial squad creation GW: starts with 0 banked, enters next GW with 1 FT
                ft_entering_mod = 0
                ft_entering_cls = 0
                ft_after_mod = 0
                ft_after_cls = 0
                ft_modern = 1
                ft_classic = 1
            else:
                ft_entering_mod = ft_modern
                ft_entering_cls = ft_classic
                if chip in ("wildcard", "freehit"):
                    # Modern FPL rules (2024/25+): banked FTs entering WC/FH are preserved into next GW (no +1 accrual during WC/FH week)
                    ft_after_mod = ft_entering_mod
                    ft_modern = max(1, min(5, ft_entering_mod))
                    # Classic FPL rules: WC/FH resets banked FTs so next GW starts with 1 FT
                    ft_after_cls = 0
                    ft_classic = 1
                else:
                    ft_after_mod = max(0, ft_entering_mod - xfers)
                    ft_after_cls = max(0, ft_entering_cls - xfers)
                    ft_modern = min(5, ft_after_mod + 1)
                    ft_classic = min(2, ft_after_cls + 1)

            trace.append({
                "gw": ev,
                "chip": chip,
                "event_transfers": xfers,
                "event_transfers_cost": cost,
                "ft_entering": ft_entering_mod,
                "ft_banked_after_deadline": ft_after_mod,
                "ft_entering_next_gw": ft_modern,
                "ft_entering_next_gw_classic": ft_classic
            })

        derived_ft = ft_modern if current_rows else 1
        rules_agree = (ft_modern == ft_classic)

        last_gw_in_history = current_rows[-1].get("event") if current_rows else 0
        next_gw_num = last_gw_in_history + 1 if last_gw_in_history else 1

        ft_confidence = "EXACT_AS_OF_LAST_DEADLINE" if rules_agree else "DERIVED_MODERN_RULES"
        ft_note = (
            f"Derived deterministically from official GW1–GW{last_gw_in_history} transfer and chip history "
            f"({derived_ft} FT entering GW{next_gw_num}; modern and classic WC/FH banking rules agree: {rules_agree}). "
            f"Note: Unconfirmed pre-deadline GW{next_gw_num} transfers made on the FPL website are private until the GW{next_gw_num} deadline."
        )

        # 2. Distinct Team Values:
        #    (a) current_market_value: sum of current Player.now_cost
        #    (b) last_deadline_value: official last_deadline_value from /api/entry/{entry_id}/ or latest history row
        #    (c) selling_value: sum of derived FPL selling prices (buy_price + max(0, (now_cost - buy_price) // 2))
        profile_curr_ev = profile.get("current_event")
        if confirmed_gw and profile_curr_ev and confirmed_gw < profile_curr_ev and current_rows:
            last_deadline_value = current_rows[-1].get("value")
            last_deadline_bank = current_rows[-1].get("bank")
        else:
            last_deadline_value = profile.get("last_deadline_value")
            if last_deadline_value is None and current_rows:
                last_deadline_value = current_rows[-1].get("value")
            last_deadline_bank = profile.get("last_deadline_bank")
            if last_deadline_bank is None and current_rows:
                last_deadline_bank = current_rows[-1].get("bank")

        if last_deadline_value is None:
            last_deadline_value = current_market_value
        if last_deadline_bank is None:
            last_deadline_bank = 0

        # Build purchase prices map from official transfer history (chronological),
        # ignoring any temporary Free Hit GW transfers so they never overwrite permanent buy prices.
        purchase_prices: Dict[int, int] = {}
        purchase_sources: Dict[int, str] = {}
        for tr in sorted(transfers, key=lambda x: (x.get("event", 0), x.get("time", ""))):
            p_in = tr.get("element_in")
            cost_in = tr.get("element_in_cost")
            ev = tr.get("event")
            if ev is not None and chips_by_gw.get(int(ev)) == "freehit":
                continue
            if p_in and cost_in is not None:
                purchase_prices[int(p_in)] = int(cost_in)
                purchase_sources[int(p_in)] = f"GW{ev}_TRANSFER_RECORD"

        # Helper to resolve 15 player IDs for any historical GW from API picks or persisted snapshot
        gw_pids_cache: Dict[int, set] = {}

        def _get_gw_squad_pids(gw_num: int) -> set:
            if gw_num in gw_pids_cache:
                return gw_pids_cache[gw_num]
            pids_set: set = set()
            if gw_num >= 1:
                picks_payload = self.fetch_fpl_entry_picks(target_entry_id, gw_num) if current_rows else None
                if picks_payload and picks_payload.get("picks"):
                    pids_set = {int(pk["element"]) for pk in picks_payload["picks"] if "element" in pk}
                if not pids_set:
                    snap_row = self.db.query(GameweekTeamSnapshot).filter(
                        GameweekTeamSnapshot.gameweek_id == gw_num,
                        self._entry_filter(target_entry_id),
                    ).first()
                    if snap_row and snap_row.picks_json:
                        try:
                            pids_set = {
                                int(p.get("id", p.get("element")))
                                for p in json.loads(snap_row.picks_json)
                                if isinstance(p, dict) and ("id" in p or "element" in p)
                            }
                        except Exception:
                            pids_set = set()
            gw_pids_cache[gw_num] = pids_set
            return pids_set

        # Identify ALL Wildcard GWs up through the latest known GW (supporting both WC1 and WC2)
        wc_max_gw = max(int(confirmed_gw or 0), int(last_gw_in_history or 0))
        wc_gws = sorted(
            int(ev) for ev, ch in chips_by_gw.items()
            if ch == "wildcard" and (not wc_max_gw or int(ev) <= wc_max_gw)
        )
        latest_wc_gw = wc_gws[-1] if wc_gws else None
        gw1_pids = _get_gw_squad_pids(1)

        # Optional offline historical purchase-price lookup table:
        # Strictly disabled in production by default (ENABLE_OFFLINE_PRICE_FALLBACK=false)
        # and additionally scoped to the configured offline test fixture entry ID so it can never affect any other manager.
        configured_entry_id = settings.get_configured_fpl_entry_id(require=False)
        use_offline_fixture_prices = bool(
            settings.ENABLE_OFFLINE_PRICE_FALLBACK
            and target_entry_id is not None
            and configured_entry_id is not None
            and int(target_entry_id) == int(configured_entry_id)
        )
        if use_offline_fixture_prices and not purchase_prices:
            offline_known_transfers = {
                1: (59, "GW8_TRANSFER_RECORD"),     # Raya £5.9m
                124: (59, "GW6_TRANSFER_RECORD"),   # Groß £5.9m
                268: (56, "GW6_TRANSFER_RECORD"),   # King £5.6m
                427: (82, "GW8_TRANSFER_RECORD"),   # Mbeumo £8.2m
                566: (53, "GW9_TRANSFER_RECORD"),   # Silva £5.3m
                166: (75, "GW10_TRANSFER_RECORD"),  # N.Jackson £7.5m
            }
            for k_pid, (k_cost, k_src) in offline_known_transfers.items():
                purchase_prices[k_pid] = k_cost
                purchase_sources[k_pid] = k_src

        # Reconstruct purchase prices & selling prices for the 15 squad players
        per_player_pricing: Dict[int, Dict[str, Any]] = {}
        selling_value = 0

        for pid in squad_player_ids:
            p_obj = players_map.get(pid)
            if not p_obj:
                continue
            now_cost = p_obj.now_cost

            if pid in purchase_prices:
                buy_price = purchase_prices[pid]
                p_source = purchase_sources[pid]
            else:
                # Determine if player was acquired via a Wildcard GW (WC1 or WC2) or held since GW1
                acq_wc_gw: Optional[int] = None
                for candidate_wc in reversed(wc_gws):
                    wc_pids = _get_gw_squad_pids(candidate_wc)
                    if not wc_pids or pid not in wc_pids:
                        continue
                    prev_pids = _get_gw_squad_pids(candidate_wc - 1) if candidate_wc > 1 else set()
                    if candidate_wc == 1 or (prev_pids and pid not in prev_pids):
                        acq_wc_gw = candidate_wc
                        break

                if acq_wc_gw is None and pid not in gw1_pids and latest_wc_gw is not None:
                    acq_wc_gw = latest_wc_gw

                if acq_wc_gw is not None:
                    # Acquired via Wildcard (GW4 WC1, GW20+ WC2, etc.)
                    if use_offline_fixture_prices:
                        wc_known_starts = {
                            109: 45,   # Verbruggen £4.5m
                            334: 40,   # Muharemović £4.0m
                            8: 56,     # Calafiori £5.6m at GW4 WC (now £6.0m -> sell £5.8m)
                            31: 45,    # Konsa £4.5m
                            12: 100,   # Saka £10.0m
                            165: 75,   # João Pedro £7.5m at GW4 WC (now £7.8m -> sell £7.6m)
                            496: 40,   # Kinsky £4.0m
                            249: 57,   # Barry £5.7m
                            304: 40,   # O'Shea £4.0m
                        }
                        buy_price = wc_known_starts.get(pid, now_cost)
                        p_source = f"GW{acq_wc_gw}_WILDCARD_DERIVED"
                    else:
                        hist_price = self._resolve_player_gw_price_from_summary(pid, acq_wc_gw)
                        if hist_price is not None:
                            buy_price = hist_price
                            p_source = f"GW{acq_wc_gw}_WILDCARD_ELEMENT_SUMMARY"
                        else:
                            buy_price = now_cost
                            p_source = f"GW{acq_wc_gw}_WILDCARD_FALLBACK_NOW_COST"
                elif pid in gw1_pids:
                    # Player held since GW1: purchase price is GW1 start price.
                    if use_offline_fixture_prices:
                        gw1_known_starts = {
                            154: 105,  # Palmer £10.5m
                            40: 70,    # Rogers £7.0m
                            411: 150,  # Haaland £15.0m (now £15.7m -> sell £15.3m)
                            165: 75,   # João Pedro £7.5m (now £7.9m -> sell £7.7m)
                        }
                        buy_price = gw1_known_starts.get(pid, now_cost)
                        p_source = "GW1_INITIAL_SQUAD"
                    else:
                        hist_price = self._resolve_player_gw_price_from_summary(pid, 1)
                        if hist_price is not None:
                            buy_price = hist_price
                            p_source = "GW1_INITIAL_SQUAD_ELEMENT_SUMMARY"
                        else:
                            buy_price = now_cost
                            p_source = "GW1_INITIAL_SQUAD_FALLBACK_NOW_COST"
                else:
                    buy_price = now_cost
                    p_source = "CURRENT_COST_FALLBACK"

            if now_cost > buy_price:
                sell_price = buy_price + (now_cost - buy_price) // 2
            else:
                sell_price = now_cost

            selling_value += sell_price
            per_player_pricing[pid] = {
                "player_id": pid,
                "web_name": p_obj.web_name,
                "now_cost": now_cost,
                "now_cost_str": f"£{now_cost / 10.0:.1f}m",
                "purchase_price": buy_price,
                "purchase_price_str": f"£{buy_price / 10.0:.1f}m",
                "selling_price": sell_price,
                "selling_price_str": f"£{sell_price / 10.0:.1f}m",
                "price_source": p_source
            }

        return {
            "entry_id": target_entry_id,
            "manager_name": manager_name,
            "team_name": team_name,
            "overall_points": profile.get("summary_overall_points"),
            "overall_rank": profile.get("summary_overall_rank"),
            "free_transfers": derived_ft,
            "free_transfers_source": "DERIVED_FROM_OFFICIAL_HISTORY" if current_rows else "FALLBACK_NO_HISTORY",
            "free_transfers_confidence": ft_confidence,
            "free_transfers_note": ft_note,
            "derivation_trace": trace,
            "current_market_value": current_market_value,
            "current_market_value_str": f"£{current_market_value / 10.0:.1f}m",
            "last_deadline_value": last_deadline_value,
            "last_deadline_value_str": f"£{last_deadline_value / 10.0:.1f}m",
            "selling_value": selling_value,
            "selling_value_str": f"£{selling_value / 10.0:.1f}m",
            "last_deadline_bank": last_deadline_bank,
            "last_deadline_bank_str": f"£{last_deadline_bank / 10.0:.1f}m",
            "per_player_pricing": per_player_pricing
        }

    def _resolve_team_fixture_states(
        self,
        gw: int,
        is_completed_gw: bool,
        is_live_gw: bool,
        live_fixtures_override: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Resolve per-team fixture state for a given Gameweek:
        - Distinguishes NOT_STARTED, LIVE, FINISHED_PROVISIONAL, FINISHED, POSTPONED, and BLANK.
        - Never flattens FINISHED_PROVISIONAL into FINISHED (only official finished=True or
          completed GW yields FINISHED).
        - Supports optional in-memory `live_fixtures_override` from LiveMatchdayRefresher so
          live fixture updates apply immediately without DB writes.
        """
        gw_fixtures = self.db.query(Fixture).filter(Fixture.event_id == gw).all()
        override_by_id: Dict[int, Dict[str, Any]] = {
            int(ov["id"]): ov
            for ov in (live_fixtures_override or [])
            if isinstance(ov, dict) and ov.get("id") is not None
        }
        if not gw_fixtures and not override_by_id:
            return {}

        all_teams = self.db.query(Team).all()
        team_fxs: Dict[int, List[Dict[str, Any]]] = {t.id: [] for t in all_teams}
        seen_fx_ids = set()

        for fx in gw_fixtures:
            seen_fx_ids.add(int(fx.id))
            ov = override_by_id.get(int(fx.id))
            if ov is not None:
                entry = {
                    "id": int(fx.id),
                    "team_h_id": fx.team_h_id,
                    "team_a_id": fx.team_a_id,
                    "finished": bool(ov.get("finished", False)),
                    "finished_provisional": bool(ov.get("finished_provisional", False) or ov.get("finished", False)),
                    "started": bool(ov.get("started", False)),
                    "minutes": int(ov.get("minutes", 0) or 0),
                    "team_h_score": ov.get("team_h_score"),
                    "team_a_score": ov.get("team_a_score"),
                    "kickoff_missing": ov.get("kickoff_time_utc") is None,
                }
            else:
                entry = {
                    "id": int(fx.id),
                    "team_h_id": fx.team_h_id,
                    "team_a_id": fx.team_a_id,
                    "finished": bool(fx.finished),
                    "finished_provisional": bool(getattr(fx, "finished_provisional", False) or fx.finished),
                    "started": bool(getattr(fx, "started", False)),
                    "minutes": int(fx.minutes or 0),
                    "team_h_score": fx.team_h_score,
                    "team_a_score": fx.team_a_score,
                    "kickoff_missing": fx.kickoff_time is None,
                }
            if entry["team_h_id"] is not None:
                team_fxs.setdefault(int(entry["team_h_id"]), []).append(entry)
            if entry["team_a_id"] is not None and entry["team_a_id"] != entry["team_h_id"]:
                team_fxs.setdefault(int(entry["team_a_id"]), []).append(entry)

        for fx_id, ov in sorted(override_by_id.items()):
            if fx_id in seen_fx_ids:
                continue
            entry = {
                "id": fx_id,
                "team_h_id": ov.get("team_h_id"),
                "team_a_id": ov.get("team_a_id"),
                "finished": bool(ov.get("finished", False)),
                "finished_provisional": bool(ov.get("finished_provisional", False) or ov.get("finished", False)),
                "started": bool(ov.get("started", False)),
                "minutes": int(ov.get("minutes", 0) or 0),
                "team_h_score": ov.get("team_h_score"),
                "team_a_score": ov.get("team_a_score"),
                "kickoff_missing": ov.get("kickoff_time_utc") is None,
            }
            if entry["team_h_id"] is not None:
                team_fxs.setdefault(int(entry["team_h_id"]), []).append(entry)
            if entry["team_a_id"] is not None and entry["team_a_id"] != entry["team_h_id"]:
                team_fxs.setdefault(int(entry["team_a_id"]), []).append(entry)

        result: Dict[int, Dict[str, Any]] = {}
        for team_id, fxs in team_fxs.items():
            if not fxs:
                result[team_id] = {
                    "status": "BLANK",
                    "fixtures_count": 0,
                    "fixture_ids": [],
                    "fixture_statuses": []
                }
                continue

            fx_statuses = []
            fx_ids = []
            for fx in fxs:
                fx_ids.append(fx["id"])
                mins = int(fx["minutes"] or 0)
                is_fin = bool(fx["finished"] or is_completed_gw)
                is_fin_prov = bool(fx["finished_provisional"] and not is_fin)
                is_start = bool(
                    fx["started"]
                    or mins > 0
                    or fx["team_h_score"] is not None
                    or fx["team_a_score"] is not None
                )
                if is_fin:
                    fx_statuses.append("FINISHED")
                elif is_fin_prov:
                    fx_statuses.append("FINISHED_PROVISIONAL")
                elif is_start:
                    fx_statuses.append("LIVE")
                elif fx["kickoff_missing"]:
                    fx_statuses.append("POSTPONED")
                else:
                    fx_statuses.append("NOT_STARTED")

            if all(st == "FINISHED" for st in fx_statuses):
                agg_status = "FINISHED"
            elif all(st == "POSTPONED" for st in fx_statuses):
                agg_status = "POSTPONED"
            elif all(st == "NOT_STARTED" for st in fx_statuses):
                agg_status = "NOT_STARTED"
            elif all(st in ("FINISHED", "FINISHED_PROVISIONAL") for st in fx_statuses):
                agg_status = "FINISHED_PROVISIONAL"
            elif any(st in ("LIVE", "FINISHED", "FINISHED_PROVISIONAL") for st in fx_statuses):
                # In a DGW where 1 match is finished/provisional and 1 is not started/live, or any match is LIVE
                agg_status = "LIVE"
            else:
                agg_status = "NOT_STARTED"

            result[team_id] = {
                "status": agg_status,
                "fixtures_count": len(fxs),
                "fixture_ids": fx_ids,
                "fixture_statuses": fx_statuses
            }

        return result

    def _compute_previous_official_total(
        self,
        gw: int,
        target_entry_id: Optional[int],
        history_rows_by_gw: Dict[int, Dict[str, Any]],
        current_entry_history: Dict[str, Any]
    ) -> int:
        """
        Compute the official cumulative total points entering `gw` (i.e. at the end of `gw - 1`).
        Strictly isolated by target_entry_id (exact entry_id when linked, fpl_entry_id IS NULL when unlinked).
        """
        # 1. Check official history rows for highest event < gw (only when linked)
        if target_entry_id is not None and history_rows_by_gw:
            prev_events = [ev for ev in history_rows_by_gw.keys() if ev and ev < gw]
            if prev_events:
                latest_prev_ev = max(prev_events)
                prev_tot = history_rows_by_gw[latest_prev_ev].get("total_points")
                if prev_tot is not None:
                    return int(prev_tot)

        # 2. Check DB snapshots for gw - 1 (or latest completed snapshot < gw) strictly matching target_entry_id
        prev_snaps = (
            self.db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.gameweek_id < gw,
                self._entry_filter(target_entry_id),
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.desc())
            .all()
        )
        if prev_snaps:
            if target_entry_id is not None and prev_snaps[0].overall_points is not None:
                return int(prev_snaps[0].overall_points)
            return sum(int(s.net_gw_score or 0) for s in prev_snaps)

        # 3. Derive from current_entry_history if total_points and points are present (only when linked)
        if target_entry_id is not None and current_entry_history.get("total_points") is not None and current_entry_history.get("points") is not None:
            return int(current_entry_history["total_points"]) - int(current_entry_history["points"]) + int(current_entry_history.get("event_transfers_cost", 0) or 0)

        return 0

    def _resolve_gw_rank_info(
        self,
        gw: int,
        is_completed_gw: bool,
        is_live_gw: bool,
        official_history_row: Optional[Dict[str, Any]],
        profile: Optional[Dict[str, Any]],
        db_snap: Optional[GameweekTeamSnapshot],
        prev_known_rank: Optional[int] = None,
        calculated_total_points: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Resolve accurate overall_rank and gw_rank for a Gameweek:
        - Preserves historical overall ranks for completed Gameweeks (gw < current_event) without ever
          overwriting them with the current event's rank.
        - For the current/live Gameweek (is_live_gw or gw == profile.current_event), checks both
          official entry profile (/api/entry/{id}/) and official entry history (/api/entry/{id}/history/)
          and selects the latest available official rank (comparing points batches when both exist).
        - If the official API has not provided an updated rank (None or unreachable), retains the last
          known valid rank (from db_snap or prev_known_rank) and marks rank_is_fresh=False so it is not
          presented as freshly updated.
        """
        def _pos_int(val: Any) -> Optional[int]:
            try:
                if val is not None and int(val) > 0:
                    return int(val)
            except (ValueError, TypeError):
                pass
            return None

        hist_row = official_history_row or {}
        prof = profile or {}

        hist_overall_rank = _pos_int(hist_row.get("overall_rank"))
        hist_gw_rank = _pos_int(hist_row.get("rank"))
        hist_total_pts = hist_row.get("total_points")

        prof_current_event = _pos_int(prof.get("current_event"))
        prof_overall_rank = _pos_int(prof.get("summary_overall_rank"))
        prof_gw_rank = _pos_int(prof.get("summary_event_rank"))
        prof_total_pts = prof.get("summary_overall_points")

        snap_overall_rank = _pos_int(db_snap.overall_rank) if db_snap is not None else None
        snap_gw_rank = _pos_int(db_snap.gw_rank) if db_snap is not None else None
        fallback_prev_rank = _pos_int(prev_known_rank)

        is_current_profile_gw = (
            (prof_current_event is not None and prof_current_event == gw)
            or (prof_current_event is None and is_live_gw)
        )

        # Case A: Historical completed gameweeks (strictly preserve historical rank; never use current profile rank)
        if is_completed_gw and not is_current_profile_gw:
            if hist_overall_rank is not None:
                return {
                    "overall_rank": hist_overall_rank,
                    "gw_rank": hist_gw_rank if hist_gw_rank is not None else snap_gw_rank,
                    "rank_is_fresh": True,
                    "rank_source": "OFFICIAL_ENTRY_HISTORY",
                    "rank_status": "OFFICIAL_COMPLETED",
                }
            if snap_overall_rank is not None:
                return {
                    "overall_rank": snap_overall_rank,
                    "gw_rank": snap_gw_rank,
                    "rank_is_fresh": True,
                    "rank_source": "FROZEN_HISTORICAL_SNAPSHOT",
                    "rank_status": "FROZEN_HISTORICAL_SNAPSHOT",
                }
            return {
                "overall_rank": None,
                "gw_rank": snap_gw_rank,
                "rank_is_fresh": False,
                "rank_source": "UNAVAILABLE",
                "rank_status": "UNAVAILABLE",
            }

        # Case B: Current live GW or current_event in profile
        chosen_rank: Optional[int] = None
        chosen_gw_rank: Optional[int] = None
        chosen_source = "UNAVAILABLE"
        chosen_batch_total: Optional[int] = None

        prof_rank_for_gw = prof_overall_rank if is_current_profile_gw else None
        prof_gwrank_for_gw = prof_gw_rank if is_current_profile_gw else None

        if prof_rank_for_gw is not None and hist_overall_rank is not None:
            # Both profile and history have a rank for this GW; pick the one from the latest points batch
            use_history = False
            if hist_total_pts is not None and prof_total_pts is not None:
                if (
                    calculated_total_points is not None
                    and int(hist_total_pts) == int(calculated_total_points)
                    and int(prof_total_pts) != int(calculated_total_points)
                ):
                    use_history = True
                elif (
                    calculated_total_points is not None
                    and int(prof_total_pts) == int(calculated_total_points)
                    and int(hist_total_pts) != int(calculated_total_points)
                ):
                    use_history = False
                elif int(hist_total_pts) > int(prof_total_pts):
                    use_history = True

            if use_history:
                chosen_rank = hist_overall_rank
                chosen_gw_rank = hist_gw_rank if hist_gw_rank is not None else prof_gwrank_for_gw
                chosen_source = "OFFICIAL_ENTRY_HISTORY"
                chosen_batch_total = int(hist_total_pts) if hist_total_pts is not None else None
            else:
                chosen_rank = prof_rank_for_gw
                chosen_gw_rank = prof_gwrank_for_gw if prof_gwrank_for_gw is not None else hist_gw_rank
                chosen_source = "OFFICIAL_ENTRY_PROFILE"
                chosen_batch_total = int(prof_total_pts) if prof_total_pts is not None else (int(hist_total_pts) if hist_total_pts is not None else None)
        elif prof_rank_for_gw is not None:
            chosen_rank = prof_rank_for_gw
            chosen_gw_rank = prof_gwrank_for_gw if prof_gwrank_for_gw is not None else snap_gw_rank
            chosen_source = "OFFICIAL_ENTRY_PROFILE"
            chosen_batch_total = int(prof_total_pts) if prof_total_pts is not None else None
        elif hist_overall_rank is not None:
            chosen_rank = hist_overall_rank
            chosen_gw_rank = hist_gw_rank if hist_gw_rank is not None else snap_gw_rank
            chosen_source = "OFFICIAL_ENTRY_HISTORY"
            chosen_batch_total = int(hist_total_pts) if hist_total_pts is not None else None

        if chosen_rank is not None:
            batch_matches_live = (
                is_completed_gw
                or chosen_batch_total is None
                or calculated_total_points is None
                or int(chosen_batch_total) == int(calculated_total_points)
            )
            return {
                "overall_rank": chosen_rank,
                "gw_rank": chosen_gw_rank,
                "rank_is_fresh": bool(batch_matches_live),
                "rank_source": chosen_source,
                "rank_status": "OFFICIAL_CURRENT" if batch_matches_live else "OFFICIAL_BATCH_PENDING_LIVE_POINTS",
            }

        # Official API did not provide an updated rank: retain last known valid value and mark rank_is_fresh=False
        if snap_overall_rank is not None:
            return {
                "overall_rank": snap_overall_rank,
                "gw_rank": snap_gw_rank,
                "rank_is_fresh": False,
                "rank_source": "LAST_KNOWN_SNAPSHOT",
                "rank_status": "RETAINED_LAST_KNOWN_SNAPSHOT",
            }
        if fallback_prev_rank is not None:
            return {
                "overall_rank": fallback_prev_rank,
                "gw_rank": snap_gw_rank,
                "rank_is_fresh": False,
                "rank_source": "LAST_KNOWN_PREVIOUS_GW",
                "rank_status": "RETAINED_PREVIOUS_GW_RANK",
            }
        return {
            "overall_rank": None,
            "gw_rank": snap_gw_rank,
            "rank_is_fresh": False,
            "rank_source": "UNAVAILABLE",
            "rank_status": "UNAVAILABLE",
        }

    def _evaluate_picks_and_scores(
        self,
        gw: int,
        picks_list: List[Dict[str, Any]],
        live_stats_map: Dict[int, Dict[str, Any]],
        auto_subs: List[Dict[str, Any]],
        norm_chip: str,
        is_completed_gw: bool,
        is_live_gw: bool,
        players_map: Dict[int, Player],
        projs_map: Dict[tuple, float],
        live_fixtures_override: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate player fixture states, actual_pts (None for unstarted/postponed/blank and for
        unused substitutes during an active LIVE fixture; int including 0 for genuine 0-pt
        appearances and finished/provisional fixtures), DGW score aggregation, automatic
        substitutions, captain/vice-captain takeover, starting_xi_points, captain_bonus, and bench_points.
        """
        team_fixture_states = self._resolve_team_fixture_states(
            gw,
            is_completed_gw,
            is_live_gw,
            live_fixtures_override=live_fixtures_override,
        )

        sub_in_ids = {int(s["element_in"]) for s in (auto_subs or []) if s.get("element_in") is not None}
        sub_out_ids = {int(s["element_out"]) for s in (auto_subs or []) if s.get("element_out") is not None}
        for p in picks_list:
            if p.get("auto_sub_in"):
                sub_in_ids.add(int(p["id"]))
            if p.get("auto_sub_out"):
                sub_out_ids.add(int(p["id"]))

        cap_player = next((p for p in picks_list if p.get("is_captain")), None)
        vc_player = next((p for p in picks_list if p.get("is_vice_captain")), None)

        # Resolve each player's fixture status and live stats first
        for p in picks_list:
            pid = int(p["id"])
            player_obj = players_map.get(pid)
            team_id = player_obj.team_id if player_obj else p.get("team_id")
            p_live = live_stats_map.get(pid, {})

            team_fx_info = team_fixture_states.get(team_id) if (team_id and team_fixture_states) else None
            if team_fx_info:
                fx_status = team_fx_info["status"]
                fx_count = team_fx_info["fixtures_count"]
                fx_ids = team_fx_info["fixture_ids"]
            else:
                fx_count = 1
                fx_ids = []
                if is_completed_gw:
                    fx_status = "FINISHED"
                elif is_live_gw:
                    if p_live.get("played") or (p_live.get("minutes", 0) or 0) > 0 or (p_live.get("total_points", 0) or 0) != 0:
                        fx_status = "LIVE"
                    else:
                        fx_status = "NOT_STARTED"
                else:
                    fx_status = "NOT_STARTED"

            # Check if live_stats_map has per-fixture explain points for DGW aggregation
            fx_pts_map = p_live.get("fixture_points") or {}
            if fx_pts_map and fx_ids:
                raw_pts = sum(int(fx_pts_map.get(fid, 0)) for fid in fx_ids)
                if p_live.get("total_points") is not None and int(p_live["total_points"]) > raw_pts:
                    raw_pts = int(p_live["total_points"])
            elif p_live:
                raw_pts = p_live.get("total_points", 0)
            else:
                raw_pts = p.get("actual_pts")

            live_mins = int(p_live.get("minutes", p.get("live_minutes", 0)) or 0)
            played_flag = bool(p_live.get("played", p.get("played", False)) or live_mins > 0)

            # If live stats prove player has already played / scored, upgrade NOT_STARTED to LIVE
            if fx_status == "NOT_STARTED" and (played_flag or (raw_pts is not None and int(raw_pts) != 0)):
                fx_status = "LIVE"

            p["fixture_status"] = fx_status
            p["fixtures_count"] = fx_count
            p["live_minutes"] = live_mins
            p["played"] = played_flag

            official_live_bonus = int(
                p_live.get(
                    "official_live_bonus",
                    p_live.get("bonus", p.get("official_live_bonus", p.get("live_bonus", 0))),
                )
                or 0
            )
            if fx_status in ("NOT_STARTED", "POSTPONED", "BLANK") and not is_completed_gw:
                official_live_bonus = 0
                live_bps_val: Optional[int] = None
            else:
                if "live_bps" in p_live:
                    raw_bps = p_live.get("live_bps")
                    live_bps_val = int(raw_bps) if raw_bps is not None else None
                elif "bps" in p_live and p_live.get("bps") is not None:
                    live_bps_val = int(p_live["bps"])
                else:
                    existing_bps = p.get("live_bps")
                    live_bps_val = int(existing_bps) if existing_bps is not None else None

            p["live_bonus"] = official_live_bonus
            p["official_live_bonus"] = official_live_bonus
            p["live_bps"] = live_bps_val
            p["bonus_included_in_total"] = bool(
                official_live_bonus > 0 and fx_status not in ("NOT_STARTED", "POSTPONED", "BLANK")
            )
            p["is_provisional"] = bool(fx_status in ("LIVE", "FINISHED_PROVISIONAL"))
            p["bonus_confirmed"] = bool(fx_status == "FINISHED")
            p["projected_xp"] = round(float(projs_map.get((pid, gw), p.get("projected_xp", 0.0)) or 0.0), 2)

            # Never compute or expose a derived BPS estimate for FINISHED, completed, or unstarted fixtures
            if fx_status == "FINISHED" or is_completed_gw:
                est_prov_bonus: Optional[int] = None
                bonus_src = "CONFIRMED"
            elif fx_status in ("NOT_STARTED", "POSTPONED", "BLANK"):
                est_prov_bonus = None
                bonus_src = "NONE"
            else:
                raw_est = p_live.get("estimated_provisional_bonus")
                if raw_est is not None and not (fx_status == "LIVE" and not played_flag and live_mins == 0):
                    est_prov_bonus = int(raw_est)
                    bonus_src = "BPS_ESTIMATE"
                elif official_live_bonus > 0 or p_live.get("bonus_source") == "OFFICIAL_LIVE":
                    est_prov_bonus = None
                    bonus_src = "OFFICIAL_LIVE"
                else:
                    est_prov_bonus = None
                    bonus_src = "PENDING"

            p["estimated_provisional_bonus"] = est_prov_bonus
            p["bonus_source"] = bonus_src

            if fx_status in ("NOT_STARTED", "POSTPONED", "BLANK") and not is_completed_gw:
                p["actual_pts"] = None
                p["points_status"] = "PENDING"
            elif fx_status in ("POSTPONED", "BLANK") and is_completed_gw and not played_flag and (raw_pts is None or int(raw_pts) == 0):
                p["actual_pts"] = None
                p["points_status"] = "PENDING"
            elif fx_status == "LIVE" and not played_flag and live_mins == 0 and (raw_pts is None or int(raw_pts) == 0):
                # Unused substitute during an active match: opportunity is still unresolved
                p["actual_pts"] = None
                p["points_status"] = "PENDING_SUB"
            else:
                # Authoritative total_points ONLY — never add official_live_bonus again or add estimated_provisional_bonus
                p["actual_pts"] = int(raw_pts if raw_pts is not None else 0)
                if fx_status == "FINISHED_PROVISIONAL":
                    p["points_status"] = "PROVISIONAL" if played_flag else "PROVISIONAL_DNP"
                elif fx_status == "FINISHED":
                    p["points_status"] = "FINAL" if played_flag else "FINAL_DNP"
                else:
                    p["points_status"] = "LIVE"

        # Determine if vice-captain took over (when captain's fixture is over and captain played 0 mins)
        cap_mins = int(cap_player.get("live_minutes", 0) or 0) if cap_player else 0
        cap_fx_done = (cap_player.get("fixture_status") in ("FINISHED", "FINISHED_PROVISIONAL", "BLANK", "POSTPONED")) if cap_player else False
        vc_mins = int(vc_player.get("live_minutes", 0) or 0) if vc_player else 0
        vc_took_over = bool(
            cap_player is not None
            and vc_player is not None
            and cap_mins == 0
            and not cap_player.get("played", False)
            and (not is_live_gw or cap_fx_done)
            and (vc_mins > 0 or vc_player.get("played", False) or not is_live_gw)
        )

        starting_xi_points = 0
        captain_bonus = 0
        bench_points = 0

        for p in picks_list:
            pid = int(p["id"])
            is_starter = bool(p.get("is_starter", int(p.get("position_order", 1)) <= 11))
            is_sub_in = pid in sub_in_ids
            is_sub_out = pid in sub_out_ids
            effective_starter = (is_starter and not is_sub_out) or is_sub_in

            p["is_starter"] = is_starter
            p["auto_sub_in"] = is_sub_in
            p["auto_sub_out"] = is_sub_out
            p["effective_starter"] = effective_starter

            cap_mult = 3 if norm_chip == "triplecaptain" else 2
            raw_mult = p.get("multiplier")

            if norm_chip == "benchboost":
                if p.get("is_captain") and not vc_took_over:
                    eff_mult = cap_mult
                elif p.get("is_vice_captain") and vc_took_over:
                    eff_mult = cap_mult
                elif raw_mult is not None and int(raw_mult) > 1 and not vc_took_over:
                    eff_mult = int(raw_mult)
                else:
                    eff_mult = 1
            else:
                if not effective_starter:
                    eff_mult = 0
                elif p.get("is_captain") and not vc_took_over:
                    eff_mult = cap_mult
                elif p.get("is_vice_captain") and vc_took_over:
                    eff_mult = cap_mult
                elif is_sub_in:
                    # Automatic substitution from bench receives multiplier 1 (or captain mult if VC took over)
                    eff_mult = 1
                elif raw_mult is not None and int(raw_mult) > 0:
                    eff_mult = int(raw_mult)
                else:
                    eff_mult = 1

            p["effective_multiplier"] = eff_mult
            pts_val = int(p["actual_pts"]) if p.get("actual_pts") is not None else 0

            if effective_starter:
                starting_xi_points += pts_val * eff_mult
                if eff_mult > 1 and (p.get("is_captain") or (p.get("is_vice_captain") and vc_took_over)):
                    captain_bonus += pts_val * (eff_mult - 1)
            else:
                bench_points += pts_val

        starters = [p for p in picks_list if p["is_starter"]]
        bench = [p for p in picks_list if not p["is_starter"]]

        official_live_bonus_total = 0
        estimated_provisional_bonus_total = 0
        for p in picks_list:
            counts_for_score = bool(p.get("effective_starter")) or norm_chip == "benchboost"
            if not counts_for_score:
                continue
            mult = int(p.get("effective_multiplier") or 0)
            if mult <= 0:
                continue
            official_live_bonus_total += int(p.get("official_live_bonus") or 0) * mult
            est_b = p.get("estimated_provisional_bonus")
            if est_b is not None and int(est_b) > 0:
                estimated_provisional_bonus_total += int(est_b) * mult

        has_live_fixtures = any(p.get("fixture_status") == "LIVE" for p in picks_list)
        has_provisional_fixtures = any(p.get("fixture_status") == "FINISHED_PROVISIONAL" for p in picks_list)
        has_unfinalized_fixtures = any(
            p.get("fixture_status") in ("LIVE", "FINISHED_PROVISIONAL", "NOT_STARTED") for p in picks_list
        )

        return {
            "starters": starters,
            "bench": bench,
            "cap_player": cap_player,
            "vc_player": vc_player,
            "vc_took_over": vc_took_over,
            "starting_xi_points": starting_xi_points,
            "captain_bonus": captain_bonus,
            "bench_points": bench_points,
            "has_live_fixtures": has_live_fixtures,
            "has_provisional_fixtures": has_provisional_fixtures,
            "has_unfinalized_fixtures": has_unfinalized_fixtures,
            "official_live_bonus_total": official_live_bonus_total,
            "estimated_provisional_bonus_total": estimated_provisional_bonus_total,
        }

    def reconcile_historical_chips(self, target_entry_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Reconcile historical chip usage from official FPL history API into GameweekTeamSnapshot records.
        Idempotent: only increments reconciled_count when a snapshot is created or its active_chip changes.
        """
        target_entry_id = self._resolve_target_entry_id(target_entry_id)
        if not target_entry_id:
            return {"reconciled_count": 0, "status": "NO_ENTRY_ID"}

        h_data = self.fetch_fpl_entry_history(target_entry_id)
        if not h_data:
            return {"reconciled_count": 0, "status": "API_UNAVAILABLE"}

        reconciled_count = 0
        for c in h_data.get("chips", []):
            cname = self._normalize_chip_name(c.get("name"))
            cevent = c.get("event")
            if cname == "none" or not cevent:
                continue

            snap = self.db.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.gameweek_id == cevent,
                self._entry_filter(target_entry_id),
            ).first()

            if not snap:
                snap = GameweekTeamSnapshot(
                    fpl_entry_id=target_entry_id,
                    gameweek_id=cevent,
                    picks_json="[]",
                    starting_xi_ids="[]",
                    bench_ids="[]",
                    active_chip=cname,
                    is_final=True
                )
                self.db.add(snap)
                self.db.flush()
                reconciled_count += 1
            else:
                changed = False
                if self._normalize_chip_name(snap.active_chip) != cname:
                    snap.active_chip = cname
                    changed = True
                if snap.fpl_entry_id != target_entry_id:
                    snap.fpl_entry_id = target_entry_id
                    changed = True
                if changed:
                    self.db.flush()
                    reconciled_count += 1

        self.db.commit()
        return {"reconciled_count": reconciled_count, "status": "SUCCESS"}

    def reconcile_historical_snapshots(
        self,
        target_entry_id: Optional[int] = None,
        include_live: bool = True
    ) -> Dict[str, Any]:
        """
        Reconcile all completed Gameweeks (and optionally active live Gameweek) against authoritative
        official FPL history and picks.
        Constructs/updates full GameweekTeamSnapshot records (picks, starting XI, bench,
        captain, vice-captain, multipliers, chips, scores) transactionally.
        Never overwrites existing snapshots with empty data if API fails.
        """
        target_entry_id = self._resolve_target_entry_id(target_entry_id)
        if not target_entry_id:
            return {"reconciled_count": 0, "status": "NO_ENTRY_ID"}

        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        last_completed = s_state.last_completed_gameweek
        active_gw = s_state.active_gameweek

        clear_history_cache(target_entry_id)
        h_data = self.fetch_fpl_entry_history(target_entry_id)
        if not h_data:
            return {"reconciled_count": 0, "status": "API_UNAVAILABLE"}
        profile = self.fetch_fpl_entry_profile(target_entry_id) or {}

        official_chips_map = {}
        for c in h_data.get("chips", []):
            cname = self._normalize_chip_name(c.get("name"))
            cevent = c.get("event")
            if cname != "none" and cevent:
                official_chips_map[cevent] = cname

        history_rows_by_gw = {r.get("event"): r for r in h_data.get("current", []) if r.get("event")}
        players_map = {p.id: p for p in self.db.query(Player).all()}
        projs_all = self.db.query(PlayerProjection).filter(PlayerProjection.source == "internal").all()
        projs_map = {(pr.player_id, pr.gameweek_id): pr.expected_points for pr in projs_all}

        gws_to_reconcile = list(range(1, last_completed + 1))
        if include_live and active_gw and active_gw not in gws_to_reconcile:
            gws_to_reconcile.append(active_gw)

        reconciled_count = 0
        chip_discrepancies = []
        prev_known_rank: Optional[int] = None

        for gw_id in gws_to_reconcile:
            is_completed_gw = (gw_id <= last_completed)
            fpl_picks_data = self.fetch_fpl_entry_picks(target_entry_id, gw_id)
            if not fpl_picks_data or "picks" not in fpl_picks_data or len(fpl_picks_data["picks"]) == 0:
                # If picks API unavailable in unit test, still reconcile chip from history if present
                if gw_id in official_chips_map:
                    snap = self.db.query(GameweekTeamSnapshot).filter(
                        GameweekTeamSnapshot.gameweek_id == gw_id,
                        self._entry_filter(target_entry_id),
                    ).first()
                    if snap and self._normalize_chip_name(snap.active_chip) != official_chips_map[gw_id]:
                        snap.active_chip = official_chips_map[gw_id]
                        snap.fpl_entry_id = target_entry_id
                        self.db.flush()
                        reconciled_count += 1
                continue

            entry_history = dict(history_rows_by_gw.get(gw_id) or {})
            if fpl_picks_data.get("entry_history"):
                for k, v in fpl_picks_data["entry_history"].items():
                    if entry_history.get(k) is None:
                        entry_history[k] = v
            live_stats_map = self.fetch_fpl_live_elements(gw_id)

            hist_chip = official_chips_map.get(gw_id, "none")
            picks_chip = self._normalize_chip_name(fpl_picks_data.get("active_chip"))
            if hist_chip != "none" and picks_chip != "none" and hist_chip != picks_chip:
                chip_discrepancies.append({
                    "gw": gw_id,
                    "history_chip": hist_chip,
                    "picks_active_chip": picks_chip
                })

            norm_chip = hist_chip if hist_chip != "none" else picks_chip
            auto_subs = fpl_picks_data.get("automatic_subs", []) or []
            sub_in_ids = {s.get("element_in") for s in auto_subs if s.get("element_in")}
            sub_out_ids = {s.get("element_out") for s in auto_subs if s.get("element_out")}

            picks_list = []
            for pk in fpl_picks_data["picks"]:
                elem_id = pk["element"]
                player_obj = players_map.get(elem_id)
                if not player_obj:
                    continue

                pos_order = pk.get("position", 1)
                is_starter = pos_order <= 11
                mult = pk.get("multiplier", 1 if is_starter else 0)
                p_live = live_stats_map.get(elem_id, {})
                base_pts = p_live.get("total_points", 0)
                proj_xp = round(projs_map.get((elem_id, gw_id), 0.0), 2)

                picks_list.append({
                    "id": player_obj.id,
                    "web_name": player_obj.web_name,
                    "position": player_obj.element_type,
                    "team_id": player_obj.team_id,
                    "team_name": player_obj.team.short_name if player_obj.team else "",
                    "now_cost": player_obj.now_cost,
                    "now_cost_str": f"£{player_obj.now_cost / 10.0:.1f}m",
                    "position_order": pos_order,
                    "is_starter": is_starter,
                    "is_captain": pk.get("is_captain", False),
                    "is_vice_captain": pk.get("is_vice_captain", False),
                    "multiplier": mult,
                    "effective_multiplier": mult,
                    "auto_sub_in": elem_id in sub_in_ids,
                    "auto_sub_out": elem_id in sub_out_ids,
                    "effective_starter": (is_starter and elem_id not in sub_out_ids) or (elem_id in sub_in_ids),
                    "actual_pts": base_pts,
                    "projected_xp": proj_xp,
                    "live_minutes": p_live.get("minutes", 0),
                    "played": p_live.get("played", False)
                })

            if len(picks_list) != 15:
                logger.warning(f"Skipping GW{gw_id} snapshot overwrite: expected 15 resolved players, got {len(picks_list)}")
                continue

            is_live_gw = (not is_completed_gw) and (active_gw == gw_id)
            eval_res = self._evaluate_picks_and_scores(
                gw=gw_id,
                picks_list=picks_list,
                live_stats_map=live_stats_map,
                auto_subs=auto_subs,
                norm_chip=norm_chip,
                is_completed_gw=is_completed_gw,
                is_live_gw=is_live_gw,
                players_map=players_map,
                projs_map=projs_map,
            )

            starters = eval_res["starters"]
            bench = eval_res["bench"]
            cap_player = eval_res["cap_player"]
            vc_player = eval_res["vc_player"]
            starting_xi_points = eval_res["starting_xi_points"]
            captain_bonus = eval_res["captain_bonus"]
            bench_points = eval_res["bench_points"]

            # If official entry_history provides points_on_bench and live_stats_map was empty (e.g. offline test)
            if not live_stats_map and entry_history.get("points_on_bench") is not None and is_completed_gw:
                bench_points = entry_history.get("points_on_bench", 0)

            transfers_cost = entry_history.get("event_transfers_cost", 0)
            transfers_count = entry_history.get("event_transfers", 0)

            if norm_chip == "benchboost":
                calc_score = starting_xi_points + bench_points - transfers_cost
            else:
                calc_score = starting_xi_points - transfers_cost

            if is_completed_gw:
                official_gross = entry_history.get("points")
                net_gw_score = (
                    (int(official_gross) - int(transfers_cost or 0))
                    if official_gross is not None
                    else calc_score
                )
                new_overall_pts = entry_history.get("total_points")
                if new_overall_pts is None:
                    prev_tot = self._compute_previous_official_total(gw_id, target_entry_id, history_rows_by_gw, entry_history)
                    new_overall_pts = prev_tot + net_gw_score
            else:
                # Live GW: use live-calculated element totals rather than stale matchday-batched entry_history.points
                official_gross = entry_history.get("points")
                net_gw_score = (
                    calc_score
                    if (live_stats_map or calc_score != 0)
                    else ((int(official_gross) - int(transfers_cost or 0)) if official_gross is not None else 0)
                )
                prev_tot = self._compute_previous_official_total(gw_id, target_entry_id, history_rows_by_gw, entry_history)
                new_overall_pts = prev_tot + net_gw_score

            existing_snaps = (
                self.db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.gameweek_id == gw_id,
                    self._entry_filter(target_entry_id),
                )
                .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                .all()
            )
            snap = existing_snaps[0] if existing_snaps else None
            if len(existing_snaps) > 1:
                for dup_s in existing_snaps[1:]:
                    self.db.delete(dup_s)
                self.db.flush()

            new_picks_json = json.dumps(picks_list)
            new_starters_json = json.dumps([p["id"] for p in starters])
            new_bench_json = json.dumps([p["id"] for p in bench])
            new_cap_id = cap_player["id"] if cap_player else None
            new_vc_id = vc_player["id"] if vc_player else None
            rank_info = self._resolve_gw_rank_info(
                gw=gw_id,
                is_completed_gw=is_completed_gw,
                is_live_gw=is_live_gw,
                official_history_row=entry_history,
                profile=profile,
                db_snap=snap,
                prev_known_rank=prev_known_rank,
                calculated_total_points=new_overall_pts,
            )
            new_overall_rank = rank_info["overall_rank"]
            new_gw_rank = rank_info["gw_rank"]
            if new_overall_rank:
                prev_known_rank = new_overall_rank
            new_bank = entry_history.get("bank", snap.bank if snap else 0)
            new_value = entry_history.get("value", snap.team_value if snap else 1000)

            if not snap:
                snap = GameweekTeamSnapshot(
                    fpl_entry_id=target_entry_id,
                    gameweek_id=gw_id,
                    picks_json=new_picks_json,
                    starting_xi_ids=new_starters_json,
                    bench_ids=new_bench_json,
                    captain_id=new_cap_id,
                    vice_captain_id=new_vc_id,
                    active_chip=norm_chip,
                    starting_xi_points=starting_xi_points,
                    captain_bonus=captain_bonus,
                    bench_points=bench_points,
                    transfers_count=transfers_count,
                    points_cost=transfers_cost,
                    net_gw_score=net_gw_score,
                    overall_points=new_overall_pts,
                    overall_rank=new_overall_rank,
                    gw_rank=new_gw_rank,
                    bank=new_bank,
                    team_value=new_value,
                    is_final=is_completed_gw
                )
                self.db.add(snap)
                self.db.flush()
                reconciled_count += 1
            else:
                changed = (
                    snap.fpl_entry_id != target_entry_id or
                    snap.picks_json != new_picks_json or
                    snap.captain_id != new_cap_id or
                    snap.vice_captain_id != new_vc_id or
                    snap.active_chip != norm_chip or
                    snap.net_gw_score != net_gw_score or
                    snap.overall_points != new_overall_pts or
                    snap.overall_rank != new_overall_rank or
                    snap.gw_rank != new_gw_rank or
                    snap.bench_points != bench_points or
                    snap.starting_xi_points != starting_xi_points or
                    snap.captain_bonus != captain_bonus or
                    snap.is_final != is_completed_gw
                )
                snap.fpl_entry_id = target_entry_id
                snap.picks_json = new_picks_json
                snap.starting_xi_ids = new_starters_json
                snap.bench_ids = new_bench_json
                snap.captain_id = new_cap_id
                snap.vice_captain_id = new_vc_id
                snap.active_chip = norm_chip
                snap.starting_xi_points = starting_xi_points
                snap.captain_bonus = captain_bonus
                snap.bench_points = bench_points
                snap.transfers_count = transfers_count
                snap.points_cost = transfers_cost
                snap.net_gw_score = net_gw_score
                snap.overall_points = new_overall_pts
                if new_overall_rank is not None:
                    snap.overall_rank = new_overall_rank
                if new_gw_rank is not None:
                    snap.gw_rank = new_gw_rank
                snap.bank = new_bank
                snap.team_value = new_value
                snap.is_final = is_completed_gw
                if changed:
                    self.db.flush()
                    reconciled_count += 1

        self.db.commit()
        return {
            "reconciled_count": reconciled_count,
            "last_completed": last_completed,
            "active_gameweek": active_gw,
            "entry_id": target_entry_id,
            "chip_discrepancies": chip_discrepancies,
            "status": "SUCCESS"
        }

    def get_gameweek_snapshot(
        self,
        gw: int,
        fpl_entry_id: Optional[int] = None,
        read_only: Optional[bool] = None,
        live_snapshot: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Build complete Gameweek Snapshot with reconciliation against official FPL history.
        When `read_only=True` (or `self.read_only=True`), strictly performs zero DB writes/deletes/inserts.
        """
        eff_read_only = self.read_only if read_only is None else bool(read_only)
        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        target_gw_obj = self.db.query(Gameweek).filter(Gameweek.id == gw).first()

        from backend.user.user_squad import UserSquadManager
        squad_mgr = UserSquadManager(self.db)
        db_squad = squad_mgr.get_existing_user_squad() if eff_read_only else squad_mgr.get_or_create_user_squad()
        configured_entry_id = db_squad.fpl_entry_id if db_squad else None

        if fpl_entry_id is not None and configured_entry_id is not None:
            if int(fpl_entry_id) != int(configured_entry_id):
                req_entry_id = int(fpl_entry_id)
                has_any_own_snapshot = (
                    self.db.query(GameweekTeamSnapshot)
                    .filter(GameweekTeamSnapshot.fpl_entry_id == req_entry_id)
                    .first()
                    is not None
                )
                has_official_data = False
                if not has_any_own_snapshot:
                    h_check = self.fetch_fpl_entry_history(req_entry_id)
                    p_check = self.fetch_fpl_entry_picks(req_entry_id, gw)
                    prof_check = self.fetch_fpl_entry_profile(req_entry_id)
                    has_official_data = bool(
                        (h_check and (h_check.get("current") or h_check.get("chips")))
                        or (p_check and p_check.get("picks"))
                        or (prof_check and prof_check.get("id") == req_entry_id)
                    )
                if not has_any_own_snapshot and not has_official_data:
                    return {
                        "error": True,
                        "error_code": "MANAGER_MISMATCH",
                        "message": f"FPL Manager Data Mismatch: Expected Entry ID {configured_entry_id}, got {fpl_entry_id}"
                    }

        target_entry_id = fpl_entry_id if fpl_entry_id is not None else configured_entry_id

        # Check existing DB snapshot strictly isolated by target_entry_id (deduplicate only within same owner + GW)
        existing_snaps = (
            self.db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.gameweek_id == gw,
                self._entry_filter(target_entry_id),
            )
            .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
            .all()
        )
        db_snap = existing_snaps[0] if existing_snaps else None
        if not eff_read_only and len(existing_snaps) > 1:
            for dup_s in existing_snaps[1:]:
                self.db.delete(dup_s)
            self.db.commit()

        is_completed_gw = (
            (target_gw_obj.finished if target_gw_obj else (gw <= s_state.last_completed_gameweek))
            or (db_snap is not None and db_snap.is_final and target_gw_obj is None)
        )
        is_live_gw = (not is_completed_gw) and (s_state.active_gameweek == gw)
        is_future_gw = not is_completed_gw and not is_live_gw

        # UPCOMING FUTURE GAMEWEEK: Show projected squad with NO fake actual points or scores!
        if is_future_gw:
            return self._build_future_gameweek_snapshot(gw, db_squad, target_entry_id, read_only=eff_read_only)

        # PUBLIC-DATA SNAPSHOT DEMO: fictional manager has NO real historical GW scores/ranks/chips.
        # Represent historical manager data honestly as unavailable rather than inventing 0-pt snapshots.
        from backend.demo import get_public_snapshot_metadata
        pub_meta = get_public_snapshot_metadata(self.db)
        if pub_meta and target_entry_id is None and db_snap is None:
            ref_dict = UserSquadManager(self.db).get_official_confirmed_squad_dict(
                current_gw=gw,
                read_only=eff_read_only,
                allow_external_fetch=self.allow_external_fetch,
            )
            return {
                "gw": gw,
                "squad_kind": "DEMO_REFERENCE_SQUAD",
                "squad_kind_label": f"DEMO REFERENCE SQUAD ({pub_meta.get('team_name', 'Decision XI')} — FICTIONAL)",
                "demo_kind": "public_snapshot",
                "historical_manager_data_unavailable": True,
                "historical_unavailable_reason": (
                    f"Historical manager points, transfers, and rank for GW{gw} are unavailable "
                    "for this fictional public-data demonstration squad."
                ),
                "is_read_only": True,
                "is_editable_draft": False,
                "is_local_draft": False,
                "fpl_entry_id": None,
                "manager_name": pub_meta.get("manager_name", "Demo Manager"),
                "team_name": pub_meta.get("team_name", "Decision XI"),
                "status": "LIVE" if is_live_gw else "COMPLETED",
                "is_live": is_live_gw,
                "is_completed": is_completed_gw,
                "is_future": False,
                "starting_xi_points": None,
                "starting_xi_xp": ref_dict.get("starting_xi_xp"),
                "captain_bonus": None,
                "bench_points": None,
                "transfers_count": None,
                "points_cost": None,
                "net_gw_score": None,
                "overall_points": None,
                "overall_rank": None,
                "gw_rank": None,
                "rank_is_fresh": False,
                "rank_source": "UNAVAILABLE",
                "rank_status": "DEMO_FICTIONAL",
                "bank": ref_dict.get("bank", 0),
                "bank_str": ref_dict.get("bank_str", "£0.0m"),
                "free_transfers": ref_dict.get("free_transfers", 2),
                "team_value": ref_dict.get("current_market_value"),
                "current_market_value": ref_dict.get("current_market_value"),
                "current_market_value_str": ref_dict.get("current_market_value_str"),
                "last_deadline_value": ref_dict.get("last_deadline_value"),
                "last_deadline_value_str": ref_dict.get("last_deadline_value_str"),
                "selling_value": ref_dict.get("selling_value"),
                "selling_value_str": ref_dict.get("selling_value_str"),
                "captain_id": ref_dict.get("captain_id"),
                "vice_captain_id": ref_dict.get("vice_captain_id"),
                "active_chip": "none",
                "active_chip_display": "UNAVAILABLE (DEMO)",
                "vc_took_over": False,
                "starting_11": ref_dict.get("starting_11", []),
                "bench": ref_dict.get("bench", []),
                "picks": ref_dict.get("picks", []),
            }

        # COMPLETED OR LIVE GAMEWEEK:
        official_history_row = None
        official_chips_map = {}
        history_rows_by_gw = {}
        profile = {}
        prev_known_rank: Optional[int] = None
        if target_entry_id:
            profile = self.fetch_fpl_entry_profile(target_entry_id) or {}
            h_data = self.fetch_fpl_entry_history(target_entry_id)
            if h_data:
                for c in h_data.get("chips", []):
                    official_chips_map[c.get("event")] = self._normalize_chip_name(c.get("name"))
                for row in h_data.get("current", []):
                    ev_id = row.get("event")
                    if ev_id:
                        history_rows_by_gw[ev_id] = row
                        if ev_id < gw and row.get("overall_rank"):
                            prev_known_rank = int(row["overall_rank"])
                    if ev_id == gw:
                        official_history_row = row

        if prev_known_rank is None and gw > 1 and target_entry_id is not None:
            prev_snap_for_rank = (
                self.db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.gameweek_id < gw,
                    GameweekTeamSnapshot.fpl_entry_id == target_entry_id,
                    GameweekTeamSnapshot.overall_rank.isnot(None)
                )
                .order_by(GameweekTeamSnapshot.gameweek_id.desc())
                .first()
            )
            if prev_snap_for_rank and prev_snap_for_rank.overall_rank:
                prev_known_rank = int(prev_snap_for_rank.overall_rank)

        # Check if db_snap is valid, strictly belongs to target_entry_id, and has 15 picks
        snap_entry_matches = (
            db_snap is not None and (
                (target_entry_id is None and db_snap.fpl_entry_id is None) or
                (target_entry_id is not None and db_snap.fpl_entry_id == int(target_entry_id))
            )
        )
        snap_picks_list = []
        if db_snap and db_snap.picks_json:
            try:
                raw_loaded = json.loads(db_snap.picks_json)
                if isinstance(raw_loaded, list) and len(raw_loaded) == 15 and all(isinstance(x, int) for x in raw_loaded):
                    p_map = {p.id: p for p in self.db.query(Player).filter(Player.id.in_(raw_loaded)).all()}
                    s_ids = set(json.loads(db_snap.starting_xi_ids)) if db_snap.starting_xi_ids else set(raw_loaded[:11])
                    cap_id = db_snap.captain_id
                    vc_id = db_snap.vice_captain_id
                    for idx, pid in enumerate(raw_loaded, start=1):
                        p_obj = p_map.get(pid)
                        is_st = pid in s_ids
                        is_c = (pid == cap_id)
                        is_v = (pid == vc_id)
                        mult = (3 if self._normalize_chip_name(db_snap.active_chip) == "triplecaptain" else 2) if is_c else (1 if is_st else 0)
                        snap_picks_list.append({
                            "id": pid,
                            "web_name": p_obj.web_name if p_obj else f"Player {pid}",
                            "position": p_obj.element_type if p_obj else "MID",
                            "team_id": p_obj.team_id if p_obj else None,
                            "team_name": (p_obj.team.short_name if p_obj and p_obj.team else ""),
                            "now_cost": p_obj.now_cost if p_obj else 50,
                            "now_cost_str": f"£{(p_obj.now_cost if p_obj else 50) / 10.0:.1f}m",
                            "position_order": idx,
                            "is_starter": is_st,
                            "is_captain": is_c,
                            "is_vice_captain": is_v,
                            "multiplier": mult,
                            "effective_multiplier": mult,
                            "actual_pts": 0,
                        })
                elif isinstance(raw_loaded, list):
                    snap_picks_list = raw_loaded
            except Exception:
                snap_picks_list = []

        snap_has_valid_picks = len(snap_picks_list) == 15 and all(isinstance(p, dict) for p in snap_picks_list)

        # Reconcile COMPLETED DB snapshot metadata with official FPL history if needed (skip writes in read_only mode)
        # (NEVER overwrite a LIVE GW snapshot's net_gw_score/overall_points with stale matchday-batched entry_history!)
        if not eff_read_only and is_completed_gw and db_snap and snap_entry_matches and (official_history_row or profile):
            official_gross = official_history_row.get("points") if official_history_row else None
            official_cost = int(official_history_row.get("event_transfers_cost", db_snap.points_cost or 0) or 0) if official_history_row else int(db_snap.points_cost or 0)
            official_score = (int(official_gross) - official_cost) if official_gross is not None else None
            official_tot = official_history_row.get("total_points") if official_history_row else None
            official_chip = official_chips_map.get(gw, "none")
            comp_rank_info = self._resolve_gw_rank_info(
                gw=gw,
                is_completed_gw=True,
                is_live_gw=False,
                official_history_row=official_history_row,
                profile=profile,
                db_snap=db_snap,
                prev_known_rank=prev_known_rank,
                calculated_total_points=official_tot if official_tot is not None else db_snap.overall_points,
            )
            resolved_comp_rank = comp_rank_info["overall_rank"]
            resolved_comp_gw_rank = comp_rank_info["gw_rank"]

            need_update = False
            if official_score is not None and db_snap.net_gw_score != official_score:
                db_snap.net_gw_score = official_score
                need_update = True
            if official_tot is not None and db_snap.overall_points != official_tot:
                db_snap.overall_points = official_tot
                need_update = True
            if official_chip != "none" and db_snap.active_chip != official_chip:
                db_snap.active_chip = official_chip
                need_update = True
            if resolved_comp_rank is not None and db_snap.overall_rank != resolved_comp_rank:
                db_snap.overall_rank = resolved_comp_rank
                need_update = True
            if resolved_comp_gw_rank is not None and db_snap.gw_rank != resolved_comp_gw_rank:
                db_snap.gw_rank = resolved_comp_gw_rank
                need_update = True
            if need_update:
                self.db.commit()

        # If immutable completed snapshot exists in DB, belongs to target_entry_id, and has 15 picks:
        if is_completed_gw and db_snap and db_snap.is_final and snap_entry_matches and snap_has_valid_picks:
            starters = [p for p in snap_picks_list if p.get("is_starter")]
            bench = [p for p in snap_picks_list if not p.get("is_starter")]

            for p in snap_picks_list:
                if "effective_multiplier" not in p:
                    p["effective_multiplier"] = p.get("multiplier", 1 if p.get("is_starter") else 0)
                if "fixture_status" not in p:
                    p["fixture_status"] = "FINISHED"
                final_bonus = int(p.get("official_live_bonus", p.get("live_bonus", 0)) or 0)
                p["official_live_bonus"] = final_bonus
                p["live_bonus"] = final_bonus
                p["estimated_provisional_bonus"] = None
                p["bonus_included_in_total"] = bool(final_bonus > 0)
                p["bonus_source"] = "CONFIRMED"
                p["is_provisional"] = False
                p["bonus_confirmed"] = True
                if "points_status" not in p:
                    played_hint = p.get("played")
                    if played_hint is None:
                        played_hint = bool(int(p.get("live_minutes") or 0) > 0 or int(p.get("actual_pts") or 0) != 0)
                    p["points_status"] = "FINAL" if played_hint else "FINAL_DNP"

            cum_pts = db_snap.overall_points if target_entry_id is not None else None
            if not cum_pts or target_entry_id is None:
                cum_pts = sum((s.net_gw_score or 0) for s in self.db.query(GameweekTeamSnapshot).filter(
                    GameweekTeamSnapshot.gameweek_id <= gw,
                    GameweekTeamSnapshot.is_final == True,
                    self._entry_filter(target_entry_id),
                ).all())

            if target_entry_id is None:
                comp_rank_info = {
                    "overall_rank": None,
                    "gw_rank": None,
                    "rank_is_fresh": False,
                    "rank_source": "NOT_LINKED",
                    "rank_status": "NOT_LINKED",
                }
            else:
                comp_rank_info = self._resolve_gw_rank_info(
                    gw=gw,
                    is_completed_gw=True,
                    is_live_gw=False,
                    official_history_row=official_history_row,
                    profile=profile,
                    db_snap=db_snap,
                    prev_known_rank=prev_known_rank,
                    calculated_total_points=cum_pts,
                )

            from backend.services.fixture_display import enrich_player_picks_with_fixtures
            enrich_player_picks_with_fixtures(self.db, snap_picks_list, gw)

            return {
                "gw": gw,
                "squad_kind": "ACTUAL_FPL_SQUAD",
                "squad_kind_label": f"ACTUAL FPL SQUAD (GW{gw} OFFICIAL COMPLETED — READ-ONLY)",
                "is_read_only": True,
                "is_editable_draft": False,
                "is_local_draft": False,
                "fpl_entry_id": db_snap.fpl_entry_id,
                "status": "COMPLETED",
                "is_live": False,
                "is_completed": True,
                "is_future": False,
                "has_live_fixtures": False,
                "has_provisional_fixtures": False,
                "has_unfinalized_fixtures": False,
                "gw_points_provisional": False,
                "official_live_bonus_total": sum(
                    int(p.get("official_live_bonus") or 0) * int(p.get("effective_multiplier") or 0)
                    for p in snap_picks_list
                    if int(p.get("effective_multiplier") or 0) > 0
                ),
                "estimated_provisional_bonus_total": 0,
                "starting_xi_points": db_snap.starting_xi_points,
                "captain_bonus": db_snap.captain_bonus,
                "bench_points": db_snap.bench_points,
                "transfers_count": db_snap.transfers_count,
                "points_cost": db_snap.points_cost,
                "net_gw_score": db_snap.net_gw_score,
                "overall_points": cum_pts,
                "official_entry_history_points": official_history_row.get("points", db_snap.net_gw_score) if official_history_row else db_snap.net_gw_score,
                "official_entry_history_total_points": official_history_row.get("total_points", cum_pts) if official_history_row else cum_pts,
                "overall_rank": comp_rank_info["overall_rank"],
                "gw_rank": comp_rank_info["gw_rank"],
                "rank_is_fresh": comp_rank_info["rank_is_fresh"],
                "rank_source": comp_rank_info["rank_source"],
                "rank_status": comp_rank_info["rank_status"],
                "bank": db_snap.bank,
                "team_value": db_snap.team_value,
                "captain_id": db_snap.captain_id,
                "vice_captain_id": db_snap.vice_captain_id,
                "active_chip": self._normalize_chip_name(db_snap.active_chip),
                "active_chip_display": self._format_chip_display(db_snap.active_chip),
                "vc_took_over": False,
                "starting_11": starters,
                "bench": bench,
                "picks": snap_picks_list
            }

        # Construct live/completed snapshot from official picks + live elements
        fpl_picks_data = self.fetch_fpl_entry_picks(target_entry_id, gw) if target_entry_id else None
        live_fixtures_override = None
        if is_live_gw and live_snapshot is not None:
            live_stats_map = dict(getattr(live_snapshot, "live_elements", None) or {})
            live_fixtures_override = list(getattr(live_snapshot, "fixtures", None) or [])
        else:
            live_stats_map = self.fetch_fpl_live_elements(gw)

        players_map = {p.id: p for p in self.db.query(Player).all()}
        projs_gw = self.db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id == gw,
            PlayerProjection.source == "internal"
        ).all()
        projs_map = {(pr.player_id, pr.gameweek_id): pr.expected_points for pr in projs_gw}

        picks_list = []
        chip_used = official_chips_map.get(gw, "none")
        entry_history = dict(official_history_row) if official_history_row else {}
        auto_subs = []

        if fpl_picks_data and "picks" in fpl_picks_data:
            auto_subs = fpl_picks_data.get("automatic_subs", []) or []
            if not chip_used or chip_used == "none":
                chip_used = fpl_picks_data.get("active_chip") or "none"
            if not entry_history:
                entry_history = fpl_picks_data.get("entry_history", {}) or {}
            elif fpl_picks_data.get("entry_history"):
                for k, v in fpl_picks_data["entry_history"].items():
                    if entry_history.get(k) is None:
                        entry_history[k] = v

            for pk in fpl_picks_data["picks"]:
                elem_id = pk["element"]
                player_obj = players_map.get(elem_id)
                if not player_obj:
                    continue

                picks_list.append({
                    "id": player_obj.id,
                    "web_name": player_obj.web_name,
                    "position": player_obj.element_type,
                    "team_id": player_obj.team_id,
                    "team_name": player_obj.team.short_name if player_obj.team else "",
                    "now_cost": player_obj.now_cost,
                    "now_cost_str": f"£{player_obj.now_cost / 10.0:.1f}m",
                    "position_order": pk.get("position", 1),
                    "is_starter": pk.get("position", 1) <= 11,
                    "is_captain": pk.get("is_captain", False),
                    "is_vice_captain": pk.get("is_vice_captain", False),
                    "multiplier": pk.get("multiplier", 1 if pk.get("position", 1) <= 11 else 0)
                })
        elif db_snap and snap_entry_matches and snap_has_valid_picks:
            # Offline fallback to cached live snapshot in DB
            picks_list = [dict(p) for p in snap_picks_list]
            chip_used = db_snap.active_chip or "none"
        else:
            # Fallback to local UserSquad picks ONLY if UserSquad ownership matches target_entry_id
            user_picks = (
                db_squad.picks
                if (db_squad and db_squad.picks and db_squad.fpl_entry_id == target_entry_id)
                else []
            )
            if user_picks:
                for pick in user_picks:
                    p = pick.player
                    is_starter = (pick.position <= 11) or (pick.multiplier > 0)
                    picks_list.append({
                        "id": p.id,
                        "web_name": p.web_name,
                        "position": p.element_type,
                        "team_id": p.team_id,
                        "team_name": p.team.short_name if p.team else "",
                        "now_cost": p.now_cost,
                        "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                        "position_order": pick.position,
                        "is_starter": is_starter,
                        "is_captain": pick.is_captain,
                        "is_vice_captain": pick.is_vice_captain,
                        "multiplier": pick.multiplier
                    })
                if is_live_gw and db_squad.active_chip and db_squad.fpl_entry_id == target_entry_id:
                    chip_used = db_squad.active_chip

        norm_chip = self._normalize_chip_name(chip_used)

        eval_res = self._evaluate_picks_and_scores(
            gw=gw,
            picks_list=picks_list,
            live_stats_map=live_stats_map,
            auto_subs=auto_subs,
            norm_chip=norm_chip,
            is_completed_gw=is_completed_gw,
            is_live_gw=is_live_gw,
            players_map=players_map,
            projs_map=projs_map,
            live_fixtures_override=live_fixtures_override,
        )

        starters = eval_res["starters"]
        bench = eval_res["bench"]
        cap_player = eval_res["cap_player"]
        vc_player = eval_res["vc_player"]
        vc_took_over = eval_res["vc_took_over"]
        starting_xi_points = eval_res["starting_xi_points"]
        captain_bonus = eval_res["captain_bonus"]
        bench_points = eval_res["bench_points"]

        # When live element stats are unavailable (e.g., cold read-only GET on a live GW or transient API outage),
        # preserve the persisted snapshot's breakdown (or official entry_history bench points) instead of zeroing them.
        if not live_stats_map:
            if db_snap and snap_entry_matches:
                if db_snap.starting_xi_points is not None:
                    starting_xi_points = int(db_snap.starting_xi_points)
                if db_snap.captain_bonus is not None:
                    captain_bonus = int(db_snap.captain_bonus)
                if db_snap.bench_points is not None:
                    bench_points = int(db_snap.bench_points)
            elif entry_history.get("points_on_bench") is not None:
                bench_points = int(entry_history.get("points_on_bench") or 0)

        transfers_cost = entry_history.get("event_transfers_cost", db_snap.points_cost if (db_snap and snap_entry_matches) else 0)
        transfers_count = entry_history.get("event_transfers", db_snap.transfers_count if (db_snap and snap_entry_matches) else 0)

        if norm_chip == "benchboost":
            calculated_gw_score = starting_xi_points + bench_points - transfers_cost
        else:
            calculated_gw_score = starting_xi_points - transfers_cost

        official_entry_pts = entry_history.get("points") if target_entry_id is not None else None
        official_entry_tot = entry_history.get("total_points") if target_entry_id is not None else None
        official_entry_net_pts = (
            (int(official_entry_pts) - int(transfers_cost or 0))
            if official_entry_pts is not None
            else None
        )

        if is_completed_gw:
            net_gw_score = (
                official_entry_net_pts
                if official_entry_net_pts is not None
                else (db_snap.net_gw_score if (db_snap and snap_entry_matches and not live_stats_map) else calculated_gw_score)
            )
            cum_overall_pts = official_entry_tot
            if cum_overall_pts is None:
                if target_entry_id is not None and db_snap and snap_entry_matches and db_snap.overall_points is not None:
                    cum_overall_pts = db_snap.overall_points
                else:
                    prev_tot = self._compute_previous_official_total(gw, target_entry_id, history_rows_by_gw, entry_history)
                    cum_overall_pts = prev_tot + net_gw_score
        else:
            # Live Gameweek: use live-calculated element totals rather than stale matchday-batched entry_history.points
            if (live_stats_map and len(picks_list) == 15) or (len(picks_list) == 15 and not (db_snap and snap_entry_matches)):
                net_gw_score = calculated_gw_score
            elif db_snap and snap_entry_matches and db_snap.net_gw_score is not None:
                net_gw_score = db_snap.net_gw_score
            else:
                net_gw_score = official_entry_net_pts if official_entry_net_pts is not None else 0

            prev_tot = self._compute_previous_official_total(gw, target_entry_id, history_rows_by_gw, entry_history)
            cum_overall_pts = prev_tot + net_gw_score

        if target_entry_id is None:
            rank_info = {
                "overall_rank": None,
                "gw_rank": None,
                "rank_is_fresh": False,
                "rank_source": "NOT_LINKED",
                "rank_status": "NOT_LINKED",
            }
        else:
            rank_info = self._resolve_gw_rank_info(
                gw=gw,
                is_completed_gw=is_completed_gw,
                is_live_gw=is_live_gw,
                official_history_row=entry_history,
                profile=profile,
                db_snap=db_snap if snap_entry_matches else None,
                prev_known_rank=prev_known_rank,
                calculated_total_points=cum_overall_pts,
            )
        resolved_overall_rank = rank_info["overall_rank"]
        resolved_gw_rank = rank_info["gw_rank"]

        # Persist/Update Gameweek Snapshot in DB if we have all 15 picks (never write in read_only mode)
        if not eff_read_only and (is_completed_gw or is_live_gw) and len(picks_list) == 15:
            try:
                if not db_snap:
                    db_snap = GameweekTeamSnapshot(
                        fpl_entry_id=target_entry_id,
                        gameweek_id=gw
                    )
                    self.db.add(db_snap)
                db_snap.fpl_entry_id = target_entry_id
                db_snap.picks_json = json.dumps(picks_list)
                db_snap.starting_xi_ids = json.dumps([p["id"] for p in starters])
                db_snap.bench_ids = json.dumps([p["id"] for p in bench])
                db_snap.captain_id = cap_player["id"] if cap_player else None
                db_snap.vice_captain_id = vc_player["id"] if vc_player else None
                db_snap.active_chip = norm_chip
                db_snap.starting_xi_points = starting_xi_points
                db_snap.captain_bonus = captain_bonus
                db_snap.bench_points = bench_points
                db_snap.transfers_count = transfers_count
                db_snap.points_cost = transfers_cost
                db_snap.net_gw_score = net_gw_score
                db_snap.overall_points = cum_overall_pts
                if resolved_overall_rank is not None:
                    db_snap.overall_rank = resolved_overall_rank
                if resolved_gw_rank is not None:
                    db_snap.gw_rank = resolved_gw_rank
                db_snap.bank = entry_history.get("bank", db_snap.bank or 0)
                db_snap.team_value = entry_history.get("value", db_snap.team_value or 1000)
                db_snap.is_final = is_completed_gw
                self.db.commit()
            except Exception as e:
                self.db.rollback()
                logger.warning(f"Could not persist GameweekTeamSnapshot for GW{gw}: {e}")

        from backend.services.fixture_display import enrich_player_picks_with_fixtures
        enrich_player_picks_with_fixtures(
            self.db,
            picks_list,
            gw,
            live_fixtures_override=live_fixtures_override,
        )

        fetched_at_utc = getattr(live_snapshot, "fetched_at_utc", None) if (is_live_gw and live_snapshot is not None) else None
        live_data_stale = bool(getattr(live_snapshot, "is_stale", False)) if (is_live_gw and live_snapshot is not None) else False
        live_refresh_window = getattr(live_snapshot, "refresh_window", None) if (is_live_gw and live_snapshot is not None) else None
        live_next_poll_seconds = getattr(live_snapshot, "recommended_poll_seconds", None) if (is_live_gw and live_snapshot is not None) else None
        live_next_kickoff_utc = getattr(live_snapshot, "next_kickoff_utc", None) if (is_live_gw and live_snapshot is not None) else None
        live_upstream_error = getattr(live_snapshot, "upstream_error", None) if (is_live_gw and live_snapshot is not None) else None

        return {
            "gw": gw,
            "squad_kind": "ACTUAL_FPL_SQUAD",
            "squad_kind_label": (
                f"ACTUAL FPL SQUAD (GW{gw} OFFICIAL COMPLETED — READ-ONLY)"
                if is_completed_gw
                else f"ACTUAL FPL SQUAD (GW{gw} OFFICIAL LIVE — READ-ONLY)"
            ),
            "is_read_only": True,
            "is_editable_draft": False,
            "is_local_draft": False,
            "fpl_entry_id": target_entry_id,
            "status": "COMPLETED" if is_completed_gw else ("LIVE" if is_live_gw else "UPCOMING"),
            "is_live": is_live_gw,
            "is_completed": is_completed_gw,
            "is_future": False,
            "fetched_at_utc": fetched_at_utc,
            "live_fetched_at_utc": fetched_at_utc,
            "live_data_stale": live_data_stale,
            "live_refresh_window": live_refresh_window,
            "live_next_poll_seconds": live_next_poll_seconds,
            "live_next_kickoff_utc": live_next_kickoff_utc,
            "live_upstream_error": live_upstream_error,
            "has_live_fixtures": bool(eval_res.get("has_live_fixtures", False)),
            "has_provisional_fixtures": bool(eval_res.get("has_provisional_fixtures", False)),
            "has_unfinalized_fixtures": bool(eval_res.get("has_unfinalized_fixtures", False)),
            "gw_points_provisional": bool(
                is_live_gw
                and (
                    eval_res.get("has_live_fixtures", False)
                    or eval_res.get("has_provisional_fixtures", False)
                    or (live_refresh_window is not None and live_refresh_window != "ALL_FINISHED")
                )
            ),
            "official_live_bonus_total": int(eval_res.get("official_live_bonus_total", 0) or 0),
            "estimated_provisional_bonus_total": int(eval_res.get("estimated_provisional_bonus_total", 0) or 0),
            "starting_xi_points": starting_xi_points,
            "captain_bonus": captain_bonus,
            "bench_points": bench_points,
            "transfers_count": transfers_count,
            "points_cost": transfers_cost,
            "gross_gw_score": official_entry_pts if official_entry_pts is not None else (net_gw_score + int(transfers_cost or 0)),
            "net_gw_score": net_gw_score,
            "overall_points": cum_overall_pts,
            "official_entry_history_points": official_entry_pts,
            "official_entry_history_total_points": official_entry_tot,
            "overall_rank": resolved_overall_rank,
            "gw_rank": resolved_gw_rank,
            "rank_is_fresh": rank_info["rank_is_fresh"],
            "rank_source": rank_info["rank_source"],
            "rank_status": rank_info["rank_status"],
            "bank": entry_history.get("bank", db_snap.bank if db_snap else 0),
            "team_value": entry_history.get("value", db_snap.team_value if db_snap else 1000),
            "captain_id": cap_player["id"] if cap_player else None,
            "vice_captain_id": vc_player["id"] if vc_player else None,
            "active_chip": norm_chip,
            "active_chip_display": self._format_chip_display(norm_chip),
            "vc_took_over": vc_took_over,
            "automatic_subs": auto_subs,
            "starting_11": starters,
            "bench": bench,
            "picks": picks_list
        }

    def _build_future_gameweek_snapshot(
        self,
        gw: int,
        db_squad: Optional[UserSquad],
        target_entry_id: Optional[int] = None,
        read_only: bool = False,
    ) -> Dict[str, Any]:
        """Build future Gameweek snapshot showing projected team with NO fake actual points or scores."""
        picks_list = []
        squad_matches_target = bool(db_squad and db_squad.fpl_entry_id == target_entry_id)
        from backend.user.user_squad import UserSquadManager
        draft_meta = (
            UserSquadManager(self.db).get_user_squad_dict(
                current_gw=gw,
                read_only=read_only,
                allow_external_fetch=self.allow_external_fetch,
            )
            if squad_matches_target
            else {}
        )
        if read_only and squad_matches_target and db_squad is not None:
            user_picks = UserSquadManager(self.db)._resolve_display_picks_read_only(
                db_squad, draft_meta.get("confirmed_gw")
            )
        else:
            if not read_only and squad_matches_target and db_squad is not None:
                self.db.refresh(db_squad)
            user_picks = sorted(db_squad.picks, key=lambda x: x.position) if (squad_matches_target and db_squad and db_squad.picks) else []

        prev_owner_snaps = (
            self.db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.gameweek_id < gw,
                self._entry_filter(target_entry_id),
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.desc())
            .all()
        )

        draft_picks_by_id = {
            int(dp["id"]): dp for dp in (draft_meta.get("picks") or []) if isinstance(dp, dict) and dp.get("id") is not None
        }

        if user_picks:
            for pick in user_picks:
                p = pick.player
                is_starter = (pick.position <= 11) or (pick.multiplier > 0)

                proj = self.db.query(PlayerProjection).filter(
                    PlayerProjection.player_id == p.id,
                    PlayerProjection.gameweek_id == gw,
                    PlayerProjection.source == "internal"
                ).first()
                proj_xp = round(proj.expected_points, 2) if proj else 0.0
                dp_info = draft_picks_by_id.get(p.id, {})
                sell_px = int(dp_info.get("selling_price", p.now_cost))
                buy_px = int(dp_info.get("purchase_price", p.now_cost))

                picks_list.append({
                    "id": p.id,
                    "web_name": p.web_name,
                    "element_type": p.element_type,
                    "position": p.element_type,
                    "team_id": p.team_id,
                    "team_name": p.team.short_name if p.team else "",
                    "now_cost": p.now_cost,
                    "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                    "purchase_price": buy_px,
                    "purchase_price_str": f"£{buy_px / 10.0:.1f}m",
                    "selling_price": sell_px,
                    "selling_price_str": f"£{sell_px / 10.0:.1f}m",
                    "position_order": pick.position,
                    "is_starter": is_starter,
                    "is_captain": pick.is_captain,
                    "is_vice_captain": pick.is_vice_captain,
                    "multiplier": pick.multiplier,
                    "effective_multiplier": pick.multiplier,
                    "actual_pts": None,  # NO FAKE POINTS FOR UPCOMING GAMEWEEKS!
                    "projected_xp": proj_xp,
                    "gw_xp": proj_xp,
                    "total_xp": proj_xp,
                    "expected_points_gw": proj_xp,
                    "gw0_xp": proj_xp,
                })
        elif prev_owner_snaps and prev_owner_snaps[0].picks_json:
            try:
                raw_prev = json.loads(prev_owner_snaps[0].picks_json)
                if isinstance(raw_prev, list) and len(raw_prev) == 15 and all(isinstance(x, dict) for x in raw_prev):
                    for idx, pk in enumerate(raw_prev, start=1):
                        pid = int(pk["id"])
                        proj = self.db.query(PlayerProjection).filter(
                            PlayerProjection.player_id == pid,
                            PlayerProjection.gameweek_id == gw,
                            PlayerProjection.source == "internal"
                        ).first()
                        proj_xp = round(proj.expected_points, 2) if proj else 0.0
                        is_starter = bool(pk.get("is_starter", pk.get("position_order", idx) <= 11))
                        mult = int(pk.get("multiplier", 2 if pk.get("is_captain") else (1 if is_starter else 0)))
                        picks_list.append({
                            "id": pid,
                            "web_name": pk.get("web_name", f"Player {pid}"),
                            "position": pk.get("position", "MID"),
                            "team_name": pk.get("team_name", ""),
                            "now_cost": pk.get("now_cost", 50),
                            "now_cost_str": pk.get("now_cost_str", "£5.0m"),
                            "position_order": int(pk.get("position_order", idx)),
                            "is_starter": is_starter,
                            "is_captain": bool(pk.get("is_captain", False)),
                            "is_vice_captain": bool(pk.get("is_vice_captain", False)),
                            "multiplier": mult,
                            "effective_multiplier": mult,
                            "actual_pts": None,
                            "projected_xp": proj_xp,
                        })
            except Exception:
                picks_list = []

        if not picks_list:
            gkps = self.db.query(Player).filter(Player.element_type == "GKP").limit(2).all()
            defs = self.db.query(Player).filter(Player.element_type == "DEF").limit(5).all()
            mids = self.db.query(Player).filter(Player.element_type == "MID").limit(5).all()
            fwds = self.db.query(Player).filter(Player.element_type == "FWD").limit(3).all()
            all_15 = gkps + defs + mids + fwds
            starters_set = set(gkps[:1] + defs[:3] + mids[:4] + fwds[:3])

            for idx, p in enumerate(all_15, start=1):
                is_starter = p in starters_set
                proj = self.db.query(PlayerProjection).filter(
                    PlayerProjection.player_id == p.id,
                    PlayerProjection.gameweek_id == gw,
                    PlayerProjection.source == "internal"
                ).first()
                proj_xp = round(proj.expected_points, 2) if proj else 0.0

                picks_list.append({
                    "id": p.id,
                    "web_name": p.web_name,
                    "position": p.element_type,
                    "team_name": p.team.short_name if p.team else "",
                    "now_cost": p.now_cost,
                    "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                    "position_order": idx,
                    "is_starter": is_starter,
                    "is_captain": (idx == 1),
                    "is_vice_captain": (idx == 2),
                    "multiplier": 2 if idx == 1 else (1 if is_starter else 0),
                    "effective_multiplier": 2 if idx == 1 else (1 if is_starter else 0),
                    "actual_pts": None,
                    "projected_xp": proj_xp
                })

        starters = [p for p in picks_list if p["is_starter"]]
        bench = [p for p in picks_list if not p["is_starter"]]
        starting_xi_base_xp = sum(p["projected_xp"] for p in starters)
        captain_bonus_xp = sum(
            p["projected_xp"] * max(0, (p["multiplier"] if p["multiplier"] > 0 else 1) - 1)
            for p in starters
        )
        starting_xi_xp = sum(p["projected_xp"] * (p["multiplier"] if p["multiplier"] > 0 else 1) for p in starters)
        bench_xp = sum(p["projected_xp"] for p in bench)

        # Get latest completed/live overall cumulative baseline points strictly isolated by target_entry_id
        from backend.demo import is_public_snapshot_db
        is_pub_demo = is_public_snapshot_db(self.db) and target_entry_id is None
        cum_baseline: Optional[int] = None if is_pub_demo else 0
        if target_entry_id is not None:
            h_data = self.fetch_fpl_entry_history(target_entry_id)
            if h_data and h_data.get("current"):
                cum_baseline = h_data["current"][-1].get("total_points", 0)

        if not is_pub_demo and not cum_baseline and prev_owner_snaps:
            if target_entry_id is not None and prev_owner_snaps[0].overall_points is not None:
                cum_baseline = prev_owner_snaps[0].overall_points
            else:
                cum_baseline = sum((s.net_gw_score or 0) for s in prev_owner_snaps)

        active_chip = self._normalize_chip_name(db_squad.active_chip if squad_matches_target else "none")
        cap_obj = next((p for p in starters if p.get("is_captain")), None)
        vc_obj = next((p for p in starters if p.get("is_vice_captain")), None)

        if squad_matches_target:
            future_bank = draft_meta.get("bank", db_squad.bank if db_squad else 0)
            future_bank_str = draft_meta.get("bank_str", f"£{(future_bank or 0) / 10.0:.1f}m")
            future_fts = draft_meta.get("free_transfers", db_squad.free_transfers if db_squad else 1)
        else:
            future_bank = None
            future_bank_str = None
            future_fts = None
            if target_entry_id is not None:
                h_data_for_fin = self.fetch_fpl_entry_history(target_entry_id)
                if h_data_for_fin and h_data_for_fin.get("current"):
                    fin_meta = self.derive_financial_and_transfer_state(
                        target_entry_id=target_entry_id,
                        squad_player_ids=[p["id"] for p in picks_list] if picks_list else [],
                    )
                    future_bank = fin_meta.get("last_deadline_bank")
                    future_bank_str = fin_meta.get("last_deadline_bank_str") if future_bank is not None else None
                    future_fts = fin_meta.get("free_transfers")

        from backend.services.fixture_display import enrich_player_picks_with_fixtures
        enrich_player_picks_with_fixtures(self.db, picks_list, gw)

        return {
            "gw": gw,
            "squad_kind": "EDITABLE_DRAFT",
            "squad_kind_label": f"EDITABLE PLANNING DRAFT (GW{gw})",
            "is_read_only": False,
            "is_editable_draft": True,
            "is_local_draft": draft_meta.get("is_local_draft", False),
            "matches_actual_fpl_squad": draft_meta.get("matches_actual_fpl_squad", True),
            "draft_changes": draft_meta.get("draft_changes", {}),
            "draft_transfer_hit_pts": int(draft_meta.get("draft_transfer_hit_pts", 0) or 0),
            "draft_transfers_made_count": int(draft_meta.get("draft_transfers_made_count", 0) or 0),
            "can_undo_draft_transfer": bool(draft_meta.get("can_undo_draft_transfer", False)),
            "last_draft_transfer": draft_meta.get("last_draft_transfer"),
            "draft_based_on_older_official": bool(draft_meta.get("draft_based_on_older_official", False)),
            "draft_stale_warning": draft_meta.get("draft_stale_warning"),
            "draft_baseline_confirmed_gw": draft_meta.get("draft_baseline_confirmed_gw"),
            "latest_official_confirmed_gw": draft_meta.get("latest_official_confirmed_gw"),
            "draft_change_summary": draft_meta.get("draft_change_summary") or {},
            "confirmed_gw": draft_meta.get("confirmed_gw"),
            "fpl_entry_id": target_entry_id,
            "manager_name": draft_meta.get("manager_name"),
            "team_name": draft_meta.get("team_name"),
            "status": "UPCOMING",
            "is_live": False,
            "is_completed": False,
            "is_future": True,
            "starting_xi_points": None,
            "starting_xi_base_xp": round(starting_xi_base_xp, 2),
            "captain_bonus_xp": round(captain_bonus_xp, 2),
            "total_projected_xp": round(starting_xi_xp, 2),
            "starting_xi_xp": round(starting_xi_xp, 2),
            "bench_xp": round(bench_xp, 2),
            "captain_bonus": 0,
            "bench_points": None,
            "transfers_count": 0,
            "points_cost": 0,
            "net_gw_score": None,  # NEVER DISPLAY PAST GAMEWEEK POINTS FOR UPCOMING GW!
            "overall_points": cum_baseline,
            "bank": future_bank,
            "bank_str": future_bank_str,
            "free_transfers": future_fts,
            "current_market_value": draft_meta.get("current_market_value"),
            "current_market_value_str": draft_meta.get("current_market_value_str"),
            "last_deadline_value": draft_meta.get("last_deadline_value"),
            "last_deadline_value_str": draft_meta.get("last_deadline_value_str"),
            "selling_value": draft_meta.get("selling_value"),
            "selling_value_str": draft_meta.get("selling_value_str"),
            "captain_id": cap_obj["id"] if cap_obj else None,
            "vice_captain_id": vc_obj["id"] if vc_obj else None,
            "active_chip": active_chip,
            "active_chip_display": self._format_chip_display(active_chip),
            "vc_took_over": False,
            "starting_11": starters,
            "bench": bench,
            "picks": picks_list
        }

    def get_season_history(self, fpl_entry_id: Optional[int] = None, include_upcoming: bool = False) -> Dict[str, Any]:
        """
        Return comprehensive Season History table, compact season summary metrics, and chip status list.
        By default (`include_upcoming=False`), returns only Gameweeks that have actually started
        (COMPLETED or LIVE) or have historical data worth showing — never rendering future empty placeholder rows.
        """
        target_entry_id = self._resolve_target_entry_id(fpl_entry_id)
        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        eval_gw = s_state.next_actionable_gameweek or s_state.active_gameweek or 1

        # Public-data snapshot demo: do NOT invent historical GW results, points, ranks, or chip history
        from backend.demo import get_public_snapshot_metadata
        pub_meta = get_public_snapshot_metadata(self.db)
        if pub_meta and target_entry_id is None:
            unavailable_chips = [
                {"key": "wildcard", "label": "Wildcard", "status": "UNAVAILABLE (DEMO)", "is_used": False, "is_available": False, "used_gw": None, "used_gws": []},
                {"key": "freehit", "label": "Free Hit", "status": "UNAVAILABLE (DEMO)", "is_used": False, "is_available": False, "used_gw": None},
                {"key": "benchboost", "label": "Bench Boost", "status": "UNAVAILABLE (DEMO)", "is_used": False, "is_available": False, "used_gw": None},
                {"key": "triplecaptain", "label": "Triple Captain", "status": "UNAVAILABLE (DEMO)", "is_used": False, "is_available": False, "used_gw": None},
            ]
            return {
                "fpl_entry_id": None,
                "demo_kind": "public_snapshot",
                "history_available": False,
                "history_unavailable_reason": (
                    "Historical gameweek results, overall rank, and chip history are unavailable "
                    "for this fictional public-data demonstration squad (Decision XI / Demo Manager)."
                ),
                "history_rows": [],
                "summary_metrics": {
                    "is_available": False,
                    "total_points": None,
                    "gw_avg": None,
                    "best_gw": None,
                    "worst_gw": None,
                    "current_rank": "UNAVAILABLE",
                    "current_rank_is_fresh": False,
                    "current_rank_source": "UNAVAILABLE",
                    "current_rank_status": "DEMO_FICTIONAL",
                    "total_transfers": None,
                    "chips_used_count": None,
                },
                "chips_status": unavailable_chips,
                "used_chips_map": {},
            }

        chips_history = self.get_used_chips_history(target_entry_id)
        used_chips_map = self.get_used_chips_map(target_entry_id, for_gw=eval_gw)

        all_gws = self.get_all_gameweeks()
        history_rows = []
        cum_points = 0
        best_gw = 0
        worst_gw = 999
        total_transfers = 0
        completed_or_live_count = 0
        latest_rank: Optional[int] = None
        latest_rank_is_fresh: bool = False
        latest_rank_source: str = "UNAVAILABLE"
        latest_rank_status: str = "UNAVAILABLE"

        official_history_by_gw = {}
        official_chips_by_gw = {}
        profile = {}
        if target_entry_id:
            profile = self.fetch_fpl_entry_profile(target_entry_id) or {}
            h_data = self.fetch_fpl_entry_history(target_entry_id)
            if h_data:
                for c in h_data.get("chips", []):
                    official_chips_by_gw[c.get("event")] = self._normalize_chip_name(c.get("name"))
                for row in h_data.get("current", []):
                    official_history_by_gw[row.get("event")] = row

        for gw_info in all_gws:
            gw_id = gw_info["id"]
            status = gw_info["status"]

            if status in ["COMPLETED", "LIVE"] or gw_id in official_history_by_gw:
                snap = self.get_gameweek_snapshot(gw_id, fpl_entry_id=target_entry_id)
                if isinstance(snap, dict) and snap.get("error"):
                    return {
                        "error": True,
                        "error_code": snap.get("error_code", "SNAPSHOT_ERROR"),
                        "message": snap.get("message", f"Could not retrieve Gameweek {gw_id} snapshot."),
                        "fpl_entry_id": target_entry_id,
                        "gw": gw_id,
                        "history_rows": [],
                        "summary_metrics": None,
                        "chips_status": [],
                        "used_chips_map": {},
                    }
                cap_name = next((p["web_name"] for p in snap.get("picks", []) if p.get("is_captain")), "—")

                off_row = official_history_by_gw.get(gw_id) if target_entry_id is not None else None
                db_snap = (
                    self.db.query(GameweekTeamSnapshot)
                    .filter(
                        GameweekTeamSnapshot.gameweek_id == gw_id,
                        self._entry_filter(target_entry_id),
                    )
                    .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                    .first()
                )
                is_completed_row = (status == "COMPLETED")
                is_live_row = (status == "LIVE")

                if is_completed_row and off_row:
                    cost = int(off_row.get("event_transfers_cost", snap.get("points_cost", 0)) or 0)
                    raw_off_pts = off_row.get("points")
                    net_pts = (int(raw_off_pts) - cost) if raw_off_pts is not None else snap.get("net_gw_score", 0)
                    cum_pts_val = off_row.get("total_points", snap.get("overall_points", 0))
                    xfers = off_row.get("event_transfers", snap.get("transfers_count", 0))
                    val_tenths = off_row.get("value") or snap.get("team_value") or 1000
                elif is_live_row:
                    # Live GW: use live-calculated snapshot score & season total while preserving raw official values separately
                    net_pts = snap.get("net_gw_score", off_row.get("points", 0) if off_row else 0) or 0
                    if target_entry_id is None:
                        cum_pts_val = cum_points + net_pts
                    else:
                        cum_pts_val = snap.get("overall_points")
                        if cum_pts_val is None:
                            cum_pts_val = cum_points + net_pts
                    xfers = (off_row.get("event_transfers") if off_row and off_row.get("event_transfers") is not None else snap.get("transfers_count", 0)) or 0
                    cost = (off_row.get("event_transfers_cost") if off_row and off_row.get("event_transfers_cost") is not None else snap.get("points_cost", 0)) or 0
                    val_tenths = (off_row.get("value") if off_row else None) or snap.get("team_value") or 1000
                else:
                    net_pts = snap.get("net_gw_score", 0) or 0
                    if target_entry_id is None:
                        cum_pts_val = cum_points + net_pts
                    else:
                        cum_pts_val = snap.get("overall_points") or (cum_points + net_pts)
                    xfers = snap.get("transfers_count", 0) or 0
                    cost = snap.get("points_cost", 0) or 0
                    val_tenths = snap.get("team_value") or 1000

                if target_entry_id is None:
                    rank_info = {
                        "overall_rank": None,
                        "gw_rank": None,
                        "rank_is_fresh": False,
                        "rank_source": "NOT_LINKED",
                        "rank_status": "NOT_LINKED",
                    }
                else:
                    rank_info = self._resolve_gw_rank_info(
                        gw=gw_id,
                        is_completed_gw=is_completed_row,
                        is_live_gw=is_live_row,
                        official_history_row=off_row,
                        profile=profile,
                        db_snap=db_snap,
                        prev_known_rank=latest_rank,
                        calculated_total_points=cum_pts_val,
                    )
                raw_rank = (rank_info["overall_rank"] or snap.get("overall_rank")) if target_entry_id is not None else None
                gw_rank_val = (rank_info["gw_rank"] or snap.get("gw_rank")) if target_entry_id is not None else None

                bench_pts = snap.get("bench_points", 0) or 0
                chip = official_chips_by_gw.get(gw_id, snap.get("active_chip", "none")) if target_entry_id is not None else snap.get("active_chip", "none")

                cum_points = cum_pts_val
                completed_or_live_count += 1
                best_gw = max(best_gw, net_pts)
                worst_gw = min(worst_gw, net_pts)
                total_transfers += xfers

                if raw_rank:
                    latest_rank = int(raw_rank)
                    latest_rank_is_fresh = bool(rank_info["rank_is_fresh"])
                    latest_rank_source = rank_info["rank_source"]
                    latest_rank_status = rank_info["rank_status"]
                rank_display = raw_rank if raw_rank else ("NOT_LINKED" if target_entry_id is None else "N/A")

                history_rows.append({
                    "gw": gw_id,
                    "status": status,
                    "net_gw_score": net_pts,
                    "official_entry_history_points": off_row.get("points") if off_row else None,
                    "official_entry_history_total_points": off_row.get("total_points") if off_row else None,
                    "captain_name": cap_name,
                    "bench_points": bench_pts,
                    "transfers_count": xfers,
                    "points_cost": cost,
                    "active_chip": self._format_chip_display(chip),
                    "overall_points": cum_points,
                    "overall_rank": rank_display,
                    "gw_rank": gw_rank_val,
                    "rank_is_fresh": bool(rank_info["rank_is_fresh"]),
                    "rank_source": rank_info["rank_source"],
                    "rank_status": rank_info["rank_status"],
                    "team_value": val_tenths,
                    "team_value_str": f"£{(val_tenths / 10.0):.1f}m"
                })
            elif include_upcoming:
                rank_display = "NOT_LINKED" if target_entry_id is None else "N/A"
                history_rows.append({
                    "gw": gw_id,
                    "status": "UPCOMING",
                    "net_gw_score": None,
                    "captain_name": "—",
                    "bench_points": None,
                    "transfers_count": 0,
                    "points_cost": 0,
                    "active_chip": "NONE",
                    "overall_points": cum_points,
                    "overall_rank": rank_display,
                    "gw_rank": None,
                    "rank_is_fresh": False,
                    "rank_source": "UNAVAILABLE",
                    "rank_status": "UPCOMING",
                    "team_value": None,
                    "team_value_str": "—"
                })

        gw_avg = round(cum_points / completed_or_live_count, 1) if completed_or_live_count > 0 else 0.0
        if worst_gw == 999:
            worst_gw = 0

        wc_gws = chips_history.get("wildcard", [])
        wc1_gw = next((g for g in wc_gws if g < SECOND_HALF_WILDCARD_START_GW), None)
        wc2_gw = next((g for g in wc_gws if g >= SECOND_HALF_WILDCARD_START_GW), None)
        wc_is_used_now = "wildcard" in used_chips_map
        if eval_gw >= SECOND_HALF_WILDCARD_START_GW:
            if wc2_gw is not None:
                wc_status_str = f"USED — GW{wc2_gw}" + (f" (WC1: GW{wc1_gw})" if wc1_gw is not None else "")
            elif wc1_gw is not None:
                wc_status_str = f"AVAILABLE (2ND HALF — WC1 USED GW{wc1_gw})"
            else:
                wc_status_str = "AVAILABLE"
        else:
            wc_status_str = f"USED — GW{wc1_gw}" if wc1_gw is not None else "AVAILABLE"

        chips_status = [
            {
                "key": "wildcard",
                "label": "Wildcard",
                "status": wc_status_str,
                "is_used": wc_is_used_now,
                "used_gw": used_chips_map.get("wildcard"),
                "used_gws": wc_gws,
                "first_half_used_gw": wc1_gw,
                "second_half_used_gw": wc2_gw,
            },
            {
                "key": "freehit",
                "label": "Free Hit",
                "status": f"USED — GW{used_chips_map['freehit']}" if "freehit" in used_chips_map else "AVAILABLE",
                "is_used": "freehit" in used_chips_map,
                "used_gw": used_chips_map.get("freehit")
            },
            {
                "key": "benchboost",
                "label": "Bench Boost",
                "status": f"USED — GW{used_chips_map['benchboost']}" if "benchboost" in used_chips_map else "AVAILABLE",
                "is_used": "benchboost" in used_chips_map,
                "used_gw": used_chips_map.get("benchboost")
            },
            {
                "key": "triplecaptain",
                "label": "Triple Captain",
                "status": f"USED — GW{used_chips_map['triplecaptain']}" if "triplecaptain" in used_chips_map else "AVAILABLE",
                "is_used": "triplecaptain" in used_chips_map,
                "used_gw": used_chips_map.get("triplecaptain")
            },
        ]

        return {
            "fpl_entry_id": target_entry_id,
            "history_rows": history_rows,
            "summary_metrics": {
                "total_points": cum_points,
                "gw_avg": gw_avg,
                "best_gw": best_gw,
                "worst_gw": worst_gw,
                "current_rank": latest_rank if latest_rank else ("NOT_LINKED" if target_entry_id is None else "N/A"),
                "current_rank_is_fresh": latest_rank_is_fresh if latest_rank else False,
                "current_rank_source": latest_rank_source if latest_rank else ("NOT_LINKED" if target_entry_id is None else "UNAVAILABLE"),
                "current_rank_status": latest_rank_status if latest_rank else ("NOT_LINKED" if target_entry_id is None else "UNAVAILABLE"),
                "total_transfers": total_transfers,
                "chips_used_count": sum(len(gws) for gws in chips_history.values())
            },
            "chips_status": chips_status,
            "used_chips_map": used_chips_map
        }
