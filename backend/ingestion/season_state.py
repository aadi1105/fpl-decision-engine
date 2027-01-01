import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Gameweek, SystemSyncState, UserSquad, PlayerProjection
from backend.ingestion.fpl_api import FPLDataIngestion

logger = logging.getLogger("season_state")
logging.basicConfig(level=logging.INFO)

# Single-flight lock and completion timestamp to prevent concurrent duplicate syncs
_SEASON_SYNC_LOCK = threading.RLock()
_LAST_SYNC_COMPLETED_MONO: float = 0.0
_SYNC_COALESCE_WINDOW_SECONDS: float = 2.0


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize any datetime (naive or timezone-aware) to naive UTC for safe comparison."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@dataclass
class SeasonState:
    season: str
    last_completed_gameweek: int
    active_gameweek: Optional[int]
    next_actionable_gameweek: int
    next_upcoming_gameweek: int
    status: str
    deadline: Optional[str]
    last_successful_sync: Optional[str]
    data_fresh: bool
    sync_status: str
    error_message: Optional[str] = None
    fpl_entry_id: Optional[int] = None
    confirmed_gameweek: Optional[int] = None
    sync_components: Dict[str, Any] = field(default_factory=dict)
    demo_mode: bool = False
    demo_kind: Optional[str] = None
    snapshot_stale: bool = False

    @property
    def is_live(self) -> bool:
        """Authoritative live-gameweek indicator derived from active GW and canonical status."""
        return bool(self.active_gameweek is not None and self.status == "GAMEWEEK_LIVE")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "season": self.season,
            "last_completed_gameweek": self.last_completed_gameweek,
            "active_gameweek": self.active_gameweek,
            "next_actionable_gameweek": self.next_actionable_gameweek,
            "next_upcoming_gameweek": self.next_upcoming_gameweek,
            "confirmed_gameweek": self.confirmed_gameweek,
            "fpl_entry_id": self.fpl_entry_id,
            "status": self.status,
            "is_live": self.is_live,
            "deadline": self.deadline,
            "last_successful_sync": self.last_successful_sync,
            "data_fresh": self.data_fresh,
            "sync_status": self.sync_status,
            "error_message": self.error_message,
            "sync_components": self.sync_components,
            "demo_mode": self.demo_mode,
            "demo_kind": self.demo_kind,
            "snapshot_stale": self.snapshot_stale,
        }


class SeasonStateManager:
    """
    Authoritative single source of truth for current FPL season state,
    gameweek progression, sync execution, and data freshness.
    """
    def __init__(self, db: Session):
        self.db = db

    def _upsert_sync_component(self, key: str, status: str, error_msg: Optional[str] = None, success: bool = True):
        rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == key).first()
        if not rec:
            rec = SystemSyncState(key=key)
            self.db.add(rec)
        if success:
            rec.last_successful_sync = datetime.utcnow()
        rec.sync_status = status
        rec.error_message = error_msg
        self.db.flush()

    def get_sync_components_status(self) -> Dict[str, Any]:
        keys = ["season_metadata", "player_data", "fixture_actuals", "manager_history", "current_team", "projections"]
        recs = {
            r.key: r
            for r in self.db.query(SystemSyncState).filter(SystemSyncState.key.in_(keys)).all()
        }
        out = {}
        for k in keys:
            r = recs.get(k)
            if r:
                out[k] = {
                    "status": r.sync_status,
                    "last_successful_sync": (r.last_successful_sync.isoformat() + "Z") if r.last_successful_sync else None,
                    "error_message": r.error_message
                }
            else:
                out[k] = {
                    "status": "UNKNOWN",
                    "last_successful_sync": None,
                    "error_message": None
                }
        return out

    def sync_fpl_data_if_stale(
        self,
        force_refresh: bool = False,
        max_age_seconds: int = 300,
        entry_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Check sync freshness and trigger FPL API sync if force_refresh is True
        or if last sync is older than max_age_seconds.
        Tracks separate statuses for season_metadata, player_data, manager_history, current_team, and projections.
        Never reports a failed manager sync as a healthy full sync when an entry ID is configured.
        """
        from backend.config import settings
        if settings.DEMO_MODE:
            return {
                "success": True,
                "skipped": True,
                "demo_mode": True,
                "message": "Live FPL API sync is disabled in synthetic demo mode.",
            }

        wait_started_mono = time.monotonic()
        with _SEASON_SYNC_LOCK:
            return self._sync_fpl_data_if_stale_locked(
                force_refresh=force_refresh,
                max_age_seconds=max_age_seconds,
                entry_id=entry_id,
                wait_started_mono=wait_started_mono,
            )

    def _sync_fpl_data_if_stale_locked(
        self,
        force_refresh: bool = False,
        max_age_seconds: int = 300,
        entry_id: Optional[int] = None,
        wait_started_mono: Optional[float] = None,
    ) -> Dict[str, Any]:
        global _LAST_SYNC_COMPLETED_MONO

        # If another concurrent caller just completed a sync while we waited for _SEASON_SYNC_LOCK,
        # coalesce idempotently instead of executing a duplicate sync back-to-back.
        if (
            wait_started_mono is not None
            and _LAST_SYNC_COMPLETED_MONO >= wait_started_mono
            and (time.monotonic() - _LAST_SYNC_COMPLETED_MONO) <= _SYNC_COALESCE_WINDOW_SECONDS
        ):
            self.db.expire_all()
            return {"success": True, "skipped": True, "deduplicated": True}

        self.db.expire_all()
        sync_rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
        if not sync_rec:
            sync_rec = SystemSyncState(key="fpl_api", sync_status="UNINITIALIZED")
            self.db.add(sync_rec)
            self.db.commit()
            self.db.refresh(sync_rec)

        now = datetime.utcnow()
        last_sync_naive = _to_naive_utc(sync_rec.last_successful_sync)
        needs_sync = force_refresh or (last_sync_naive is None) or (sync_rec.sync_status != "HEALTHY")
        if not needs_sync and last_sync_naive:
            age = (now - last_sync_naive).total_seconds()
            if age > max_age_seconds:
                needs_sync = True

        if needs_sync:
            try:
                ingestion = FPLDataIngestion()
                results = ingestion.sync_all(self.db)
                self._upsert_sync_component("season_metadata", "HEALTHY", None, success=True)
                self._upsert_sync_component("player_data", "HEALTHY", None, success=True)

                # Incremental post-GW per-fixture actual match-log ingestion (non-fatal; never clobbers players.starts)
                try:
                    from backend.ingestion.actuals_ingestion import FixtureActualsIngestionService
                    act_res = FixtureActualsIngestionService(self.db).sync_completed_gameweeks(
                        update_player_starts_from_actuals=False
                    )
                    results["fixture_actuals"] = act_res
                    self._upsert_sync_component("fixture_actuals", "HEALTHY", None, success=True)
                except Exception as act_err:
                    logger.warning(f"Incremental fixture actuals sync skipped/failed: {act_err}")
                    self._upsert_sync_component("fixture_actuals", "STALE", str(act_err), success=False)

                from backend.services.fpl_history_service import FPLHistoryService, clear_history_cache
                from backend.services.live_matchday_refresher import clear_live_matchday_cache
                from backend.services.mini_league_client import clear_mini_league_cache
                from backend.user.user_squad import UserSquadManager

                clear_history_cache()
                clear_mini_league_cache()
                clear_live_matchday_cache()
                squad = self.db.query(UserSquad).first()

                # Safe FPL_ENTRY_ID onboarding precedence:
                # 1. Explicit entry_id argument (explicit manager bind/sync).
                # 2. Existing persisted UserSquad.fpl_entry_id (authoritative; never silently overwritten by .env).
                # 3. Configured settings.FPL_ENTRY_ID ONLY when bootstrapping a fresh unlinked DB with no custom picks
                #    (preserves unlinked sandbox isolation when a user has saved custom unlinked picks).
                # 4. Otherwise remain unlinked (target_entry_id = None).
                bootstrap_entry_id = None
                if entry_id is not None:
                    target_entry_id = int(entry_id)
                elif squad is not None and squad.fpl_entry_id is not None:
                    target_entry_id = int(squad.fpl_entry_id)
                else:
                    has_unlinked_custom_picks = bool(squad is not None and squad.picks and len(squad.picks) > 0)
                    configured_id = settings.get_configured_fpl_entry_id(require=False)
                    if not has_unlinked_custom_picks and configured_id is not None:
                        target_entry_id = int(configured_id)
                        bootstrap_entry_id = target_entry_id
                    else:
                        target_entry_id = None

                manager_sync_ok = True
                manager_err = None

                if target_entry_id:
                    hist_svc = FPLHistoryService(self.db)
                    chip_res = hist_svc.reconcile_historical_chips(target_entry_id=target_entry_id)
                    snap_res = hist_svc.reconcile_historical_snapshots(target_entry_id=target_entry_id, include_live=True)
                    if snap_res.get("status") == "API_UNAVAILABLE" or chip_res.get("status") == "API_UNAVAILABLE":
                        manager_sync_ok = False
                        manager_err = f"Manager history API unavailable for entry {target_entry_id}"
                        self._upsert_sync_component("manager_history", "STALE", manager_err, success=False)
                    else:
                        self._upsert_sync_component("manager_history", "HEALTHY", None, success=True)

                    if (
                        entry_id is not None
                        or bootstrap_entry_id is not None
                        or (squad is not None and squad.fpl_entry_id == target_entry_id)
                    ):
                        team_res = UserSquadManager(self.db).sync_from_confirmed_fpl(
                            entry_id=target_entry_id,
                            force_overwrite_draft=False
                        )
                        if team_res.get("success"):
                            self._upsert_sync_component("current_team", "HEALTHY", None, success=True)
                        else:
                            manager_sync_ok = False
                            manager_err = team_res.get("message", "Current team sync failed")
                            self._upsert_sync_component("current_team", "STALE", manager_err, success=False)

                if manager_sync_ok:
                    sync_rec.last_successful_sync = datetime.utcnow()
                    sync_rec.sync_status = "HEALTHY"
                    sync_rec.error_message = None
                else:
                    # Do NOT advance last_successful_sync on partial failure so retries are not suppressed
                    sync_rec.sync_status = "PARTIAL_SYNC (Manager Sync Failed)"
                    sync_rec.error_message = manager_err

                self.db.commit()

                # Single authoritative projection refresh per full sync
                projections_ok = True
                projections_err = None
                try:
                    from backend.projections.engine import ProjectionEngine
                    current_state = self.get_season_state(auto_sync=False)
                    act_gw = current_state.next_actionable_gameweek
                    proj_cnt = ProjectionEngine(self.db).run_projections(
                        start_gw=act_gw,
                        end_gw=min(38, act_gw + 7),
                        source="internal",
                        force=True
                    )
                    results["projections"] = proj_cnt
                    self._upsert_sync_component("projections", "HEALTHY", None, success=True)
                    self.db.commit()
                except Exception as proj_err:
                    projections_ok = False
                    projections_err = str(proj_err)
                    results["projections"] = 0
                    logger.warning(f"Post-sync projection refresh failed: {proj_err}")
                    self._upsert_sync_component("projections", "STALE", projections_err, success=False)
                    if manager_sync_ok:
                        sync_rec.sync_status = "PARTIAL_SYNC (Projections Failed)"
                        sync_rec.error_message = projections_err
                    self.db.commit()

                overall_ok = bool(manager_sync_ok and projections_ok)
                if overall_ok:
                    _LAST_SYNC_COMPLETED_MONO = time.monotonic()
                combined_err = manager_err or projections_err
                logger.info(f"Refreshed FPL data (success={overall_ok}): {results}")
                return {
                    "success": overall_ok,
                    "results": results,
                    "projections_ok": projections_ok,
                    "error": combined_err,
                }

            except Exception as e:
                logger.warning(f"FPL API sync failed: {e}. Falling back to cached DB state.")
                self.db.rollback()
                sync_rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
                if not sync_rec:
                    sync_rec = SystemSyncState(key="fpl_api", sync_status="STALE (API Offline)")
                    self.db.add(sync_rec)
                self._upsert_sync_component("season_metadata", "STALE (API Offline)", str(e), success=False)
                self._upsert_sync_component("player_data", "STALE (API Offline)", str(e), success=False)
                sync_rec.sync_status = "STALE (API Offline)"
                sync_rec.error_message = str(e)
                self.db.commit()
                return {"success": False, "error": str(e)}

        return {"success": True, "skipped": True}

    def get_season_state(
        self,
        auto_sync: bool = False,
        force_refresh: bool = False,
        max_age_seconds: int = 300
    ) -> SeasonState:
        """
        Derive single authoritative SeasonState dynamically from DB & official FPL event metadata.
        Pure read-only by default (`auto_sync=False`). Intentional syncs must pass `auto_sync=True`
        or invoke `sync_fpl_data_if_stale()` via an explicit POST endpoint.
        """
        if auto_sync:
            self.sync_fpl_data_if_stale(force_refresh=force_refresh, max_age_seconds=max_age_seconds)

        sync_rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == "fpl_api").first()
        last_sync_naive = _to_naive_utc(sync_rec.last_successful_sync) if sync_rec else None
        last_sync_iso = last_sync_naive.isoformat() + "Z" if last_sync_naive else None

        now = datetime.utcnow()
        data_fresh = False
        if sync_rec and last_sync_naive:
            age = (now - last_sync_naive).total_seconds()
            data_fresh = (age <= max_age_seconds and sync_rec.sync_status == "HEALTHY")

        sync_status = sync_rec.sync_status if sync_rec else "UNKNOWN"
        error_msg = sync_rec.error_message if sync_rec else None

        from backend.config import settings
        from backend.demo import PUBLIC_SNAPSHOT_FRESHNESS_HOURS, is_public_snapshot_db

        demo_mode_active = bool(settings.DEMO_MODE)
        is_pub_snap = is_public_snapshot_db(self.db)
        demo_kind: Optional[str] = None
        snapshot_stale = False
        if demo_mode_active:
            if is_pub_snap:
                demo_kind = "public_snapshot"
                if sync_rec and sync_rec.sync_status in ("HEALTHY", "SUCCESS"):
                    error_msg = None
            else:
                demo_kind = "synthetic"
                if sync_rec and sync_rec.sync_status in ("HEALTHY", "SUCCESS"):
                    data_fresh = True
                    sync_status = "HEALTHY (SYNTHETIC DEMO)"
                    error_msg = None
        elif is_pub_snap:
            demo_kind = "public_snapshot"

        squad = self.db.query(UserSquad).first()
        fpl_entry_id = squad.fpl_entry_id if squad else None
        sync_components = self.get_sync_components_status()

        gws: List[Gameweek] = self.db.query(Gameweek).order_by(Gameweek.id.asc()).all()
        if not gws:
            return SeasonState(
                season="2026/27",
                last_completed_gameweek=0,
                active_gameweek=None,
                next_actionable_gameweek=1,
                next_upcoming_gameweek=1,
                status="PRE_SEASON",
                deadline=None,
                last_successful_sync=last_sync_iso,
                data_fresh=data_fresh,
                sync_status=sync_status,
                error_message=error_msg,
                fpl_entry_id=fpl_entry_id,
                confirmed_gameweek=None,
                sync_components=sync_components
            )

        # 1. Determine last completed GW
        completed_gws = [g for g in gws if g.finished]
        last_completed_gw = max([g.id for g in completed_gws], default=0)

        # 2. Determine active live GW from authoritative FPL event metadata (finished, is_current, deadline_time)
        active_gw: Optional[int] = None
        for g in gws:
            dl_naive = _to_naive_utc(g.deadline_time)
            if not g.finished and g.is_current and dl_naive and now >= dl_naive:
                active_gw = g.id
                break

        # 3. Determine next actionable GW using authoritative is_next / unfinished metadata
        if active_gw is not None:
            next_actionable_gw = min(38, active_gw + 1)
        else:
            next_flagged_unfinished = next((g for g in gws if not g.finished and g.is_next), None)
            first_unfinished = next_flagged_unfinished or next((g for g in gws if not g.finished), None)
            if first_unfinished:
                next_actionable_gw = first_unfinished.id
            elif last_completed_gw > 0:
                next_actionable_gw = min(38, last_completed_gw + 1)
            else:
                next_actionable_gw = 1

        next_upcoming_gw = next_actionable_gw
        confirmed_gw = active_gw if active_gw is not None else (last_completed_gw if last_completed_gw > 0 else None)

        # 4. Determine status
        first_dl_naive = _to_naive_utc(gws[0].deadline_time)
        if last_completed_gw == 38:
            status = "POST_SEASON"
        elif last_completed_gw == 0 and active_gw is None and (first_dl_naive and now < first_dl_naive):
            status = "PRE_SEASON"
        elif active_gw is not None:
            status = "GAMEWEEK_LIVE"
        else:
            status = "BETWEEN_GAMEWEEKS"

        # 5. Deadline for next actionable GW
        target_gw_obj = next((g for g in gws if g.id == next_actionable_gw), None)
        target_dl_naive = _to_naive_utc(target_gw_obj.deadline_time) if target_gw_obj else None
        deadline_str = target_dl_naive.isoformat() + "Z" if target_dl_naive else None

        if demo_mode_active and demo_kind == "public_snapshot":
            age_exceeded = (
                last_sync_naive is None
                or (now - last_sync_naive).total_seconds() > (PUBLIC_SNAPSHOT_FRESHNESS_HOURS * 3600)
            )
            deadline_passed = bool(target_dl_naive is not None and now >= target_dl_naive)
            snapshot_stale = bool(age_exceeded or deadline_passed)
            data_fresh = not snapshot_stale
            sync_status = "STALE SNAPSHOT (PUBLIC DEMO)" if snapshot_stale else "PUBLIC DATA DEMO"

        return SeasonState(
            season="2026/27",
            last_completed_gameweek=last_completed_gw,
            active_gameweek=active_gw,
            next_actionable_gameweek=next_actionable_gw,
            next_upcoming_gameweek=next_upcoming_gw,
            status=status,
            deadline=deadline_str,
            last_successful_sync=last_sync_iso,
            data_fresh=data_fresh,
            sync_status=sync_status,
            error_message=error_msg,
            fpl_entry_id=fpl_entry_id,
            confirmed_gameweek=confirmed_gw,
            sync_components=sync_components,
            demo_mode=demo_mode_active,
            demo_kind=demo_kind,
            snapshot_stale=snapshot_stale,
        )
