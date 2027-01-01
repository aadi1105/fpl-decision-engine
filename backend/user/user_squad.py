import json
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import UserSquad, UserPick, Player, Team, ElementType, PlayerProjection, GameweekTeamSnapshot, SystemSyncState
from backend.ingestion.current_state import CurrentGameStateManager

logger = logging.getLogger("user_squad")


class UserSquadManager:
    EXPLICIT_DRAFT_STATE_KEY = "user_squad_explicit_draft"

    def __init__(self, db: Session):
        self.db = db

    def _get_squad_raw(self) -> UserSquad:
        squad = self.db.query(UserSquad).order_by(UserSquad.id.asc()).first()
        if squad is not None:
            return squad

        try:
            with self.db.begin_nested():
                squad = UserSquad(
                    id=1,
                    name="My FPL Team",
                    bank=0,  # £0.0m
                    free_transfers=1,
                    active_chip=None,
                )
                self.db.add(squad)
                self.db.flush()
            self.db.commit()
            self.db.refresh(squad)
            return squad
        except IntegrityError:
            # Another concurrent transaction created the singleton UserSquad(id=1) first.
            squad = self.db.query(UserSquad).order_by(UserSquad.id.asc()).first()
            if squad is None:
                raise
            return squad

    def _lock_user_squad(self, squad_id: Optional[int] = None) -> UserSquad:
        """
        Acquire a row-level FOR UPDATE lock on the parent UserSquad row inside the active
        write transaction before deleting/inserting UserPick rows or updating draft metadata.
        Serializes concurrent writes on PostgreSQL (no-op on SQLite) using a single consistent
        lock order across all squad-writing paths:
            user_squads (FOR UPDATE) -> user_picks -> system_sync_state.
        """
        query = self.db.query(UserSquad)
        if squad_id is not None:
            query = query.filter(UserSquad.id == int(squad_id))
        else:
            query = query.order_by(UserSquad.id.asc())

        locked = query.with_for_update().first()
        if locked is not None:
            return locked

        # Parent UserSquad row does not yet exist: safely create (or fetch) it, then lock it.
        created = self._get_squad_raw()
        locked = (
            self.db.query(UserSquad)
            .filter(UserSquad.id == created.id)
            .with_for_update()
            .first()
        )
        return locked if locked is not None else created

    def get_existing_user_squad(self) -> Optional[UserSquad]:
        """Pure read-only lookup of the existing UserSquad row. Never inserts or commits."""
        return self.db.query(UserSquad).order_by(UserSquad.id.asc()).first()

    def get_or_create_user_squad(self) -> UserSquad:
        """Retrieve existing user squad. Returns empty unconfigured squad if none exists."""
        return self._get_squad_raw()

    def _resolve_safe_squad_name(
        self,
        squad: UserSquad,
        target_entry_id: Optional[int],
        fin_state: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Return manager/team display name without fabricating or leaking another manager's identity.
        """
        if fin_state and fin_state.get("team_name"):
            t_name = fin_state["team_name"]
            m_name = fin_state.get("manager_name")
            return f"{t_name} ({m_name})" if m_name else t_name

        raw_name = (squad.name if squad and squad.name else "My FPL Team").strip() or "My FPL Team"
        # When official profile metadata is unavailable (either unlinked or profile missing for target_entry_id),
        # never inherit a previously synced "Team Name (Manager Name)" attribution from another manager.
        if target_entry_id is not None or (" (" in raw_name and raw_name.endswith(")")):
            return "My FPL Team"
        return raw_name

    @staticmethod
    def _is_strict_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    def _load_explicit_local_draft_payload(self) -> Optional[Dict[str, Any]]:
        """Safely load saved EXPLICIT_DRAFT_STATE_KEY JSON payload if status is SAVED."""
        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        if not rec or rec.sync_status != "SAVED" or not rec.error_message:
            return None
        try:
            payload = json.loads(rec.error_message)
            return payload if isinstance(payload, dict) else None
        except (TypeError, ValueError):
            return None

    def _compute_official_baseline_signature(
        self,
        squad: UserSquad,
        confirmed_gw: Optional[int],
        fin_state: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Compute a deterministic snapshot signature of the latest official/reference squad
        (ordered 15 player IDs, captain, vice-captain, bank, free transfers, confirmed GW)
        used to detect when Actual Squad changes while an Editable Draft is active.
        """
        from backend.demo import get_public_snapshot_metadata

        pub_meta = get_public_snapshot_metadata(self.db)
        if pub_meta and squad.fpl_entry_id is None:
            ref = pub_meta.get("reference_squad") or {}
            ref_pids = [int(pid) for pid in ref.get("player_ids", [])]
            if len(ref_pids) == 15:
                return {
                    "source": "public_demo",
                    "confirmed_gw": int(confirmed_gw) if confirmed_gw else None,
                    "player_ids": ref_pids,
                    "captain_id": int(ref.get("captain_id") or ref_pids[0]),
                    "vice_captain_id": int(ref.get("vice_captain_id") or ref_pids[1]),
                    "bank": int(ref.get("bank", 0) or 0),
                    "free_transfers": int(ref.get("free_transfers", 2) if ref.get("free_transfers") is not None else 2),
                }
            return None

        if squad.fpl_entry_id is None or not confirmed_gw or int(confirmed_gw) < 1:
            return None

        confirmed_snap, reverted_from_fh_gw = self._resolve_effective_confirmed_snapshot(
            entry_id=squad.fpl_entry_id,
            confirmed_gw=confirmed_gw,
        )
        if not confirmed_snap:
            return None

        ordered_pids: List[int] = []
        cap_id: Optional[int] = confirmed_snap.captain_id
        vc_id: Optional[int] = confirmed_snap.vice_captain_id

        if confirmed_snap.picks_json:
            try:
                conf_picks = json.loads(confirmed_snap.picks_json)
                sorted_conf = sorted(conf_picks, key=lambda x: x.get("position_order", x.get("position", 1)))
                ordered_pids = [int(cp.get("id", cp.get("element"))) for cp in sorted_conf]
                cap_id = next((int(cp.get("id", cp.get("element"))) for cp in sorted_conf if cp.get("is_captain")), cap_id)
                vc_id = next((int(cp.get("id", cp.get("element"))) for cp in sorted_conf if cp.get("is_vice_captain")), vc_id)
            except Exception:
                ordered_pids = []

        if len(ordered_pids) != 15:
            try:
                s_ids = [int(pid) for pid in json.loads(confirmed_snap.starting_xi_ids or "[]")]
                b_ids = [int(pid) for pid in json.loads(confirmed_snap.bench_ids or "[]")]
                if len(s_ids) + len(b_ids) == 15:
                    ordered_pids = s_ids + b_ids
            except Exception:
                return None

        if len(ordered_pids) != 15:
            return None

        if reverted_from_fh_gw is not None and confirmed_snap.bank is not None:
            eff_bank = int(confirmed_snap.bank)
        elif fin_state is not None and fin_state.get("last_deadline_bank") is not None:
            eff_bank = int(fin_state["last_deadline_bank"])
        elif confirmed_snap.bank is not None:
            eff_bank = int(confirmed_snap.bank)
        else:
            eff_bank = 0

        raw_fts = fin_state.get("free_transfers") if fin_state else None
        eff_fts = int(raw_fts) if raw_fts is not None else None

        return {
            "source": "confirmed_fpl",
            "fpl_entry_id": int(squad.fpl_entry_id),
            "confirmed_gw": int(confirmed_gw),
            "effective_squad_gw": int(confirmed_snap.gameweek_id),
            "player_ids": ordered_pids,
            "captain_id": int(cap_id) if cap_id is not None else None,
            "vice_captain_id": int(vc_id) if vc_id is not None else None,
            "bank": eff_bank,
            "free_transfers": eff_fts,
        }

    def _record_explicit_local_draft(
        self,
        squad: UserSquad,
        ordered_pids: List[int],
        captain_id: Optional[int],
        vice_captain_id: Optional[int],
        confirmed_gw: Optional[int],
        actionable_gw: Optional[int],
        baseline_official: Optional[Dict[str, Any]] = None,
        replace_baseline: bool = False,
    ) -> None:
        """
        Record metadata for an explicit user-saved upcoming-GW local draft inside the active
        transaction so subsequent reads/syncs do not misclassify it as a stale prior-GW snapshot
        when it happens to match an earlier gameweek's captaincy, ordering, or roster.

        Also preserves the original baseline_official signature captured when the draft started
        so later official-squad changes are detected and surfaced as a stale-draft warning,
        unless `replace_baseline=True` during verified transfer reconciliation.
        """
        now = datetime.utcnow()

        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        preserved_baseline = None
        if not replace_baseline and rec is not None and rec.sync_status == "SAVED" and rec.error_message:
            try:
                existing_payload = json.loads(rec.error_message)
                if isinstance(existing_payload, dict) and isinstance(existing_payload.get("baseline_official"), dict):
                    same_entry = existing_payload.get("fpl_entry_id") == (
                        int(squad.fpl_entry_id) if squad.fpl_entry_id is not None else None
                    )
                    if same_entry:
                        preserved_baseline = existing_payload["baseline_official"]
            except (TypeError, ValueError):
                pass

        payload = {
            "fpl_entry_id": int(squad.fpl_entry_id) if squad.fpl_entry_id is not None else None,
            "confirmed_gw": int(confirmed_gw) if confirmed_gw else None,
            "target_gw": int(actionable_gw) if actionable_gw else None,
            "player_ids": [int(pid) for pid in ordered_pids],
            "captain_id": int(captain_id) if captain_id is not None else None,
            "vice_captain_id": int(vice_captain_id) if vice_captain_id is not None else None,
            "baseline_official": preserved_baseline or baseline_official,
        }
        serialized = json.dumps(payload)

        if rec is not None:
            rec.last_successful_sync = now
            rec.sync_status = "SAVED"
            rec.error_message = serialized
            rec.updated_at = now
            return

        # Flush pending outer-transaction UserPick writes BEFORE opening a savepoint so a
        # savepoint rollback on concurrent first-row insert cannot undo the UserPick rows.
        self.db.flush()
        try:
            with self.db.begin_nested():
                rec = SystemSyncState(
                    key=self.EXPLICIT_DRAFT_STATE_KEY,
                    last_successful_sync=now,
                    sync_status="SAVED",
                    error_message=serialized,
                    updated_at=now,
                )
                self.db.add(rec)
                self.db.flush()
        except IntegrityError:
            # Another concurrent transaction inserted the singleton row first; the savepoint
            # rolled back cleanly, so re-fetch the winning row and update it in place.
            rec = (
                self.db.query(SystemSyncState)
                .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_STATE_KEY)
                .first()
            )
            if rec is None:
                raise
            rec.last_successful_sync = now
            rec.sync_status = "SAVED"
            rec.error_message = serialized
            rec.updated_at = now

    def _clear_explicit_local_draft(self) -> None:
        """Invalidate explicit upcoming-GW draft metadata in place without deleting the singleton row."""
        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        if rec is not None:
            rec.sync_status = "CLEARED"
            rec.error_message = None
            rec.updated_at = datetime.utcnow()

    EXPLICIT_DRAFT_TRANSFER_STACK_KEY = "local_draft_transfer_history"

    def _load_draft_transfer_history(self) -> Dict[str, Any]:
        """Load persisted local draft transfer undo stack, cumulative hit points, and reconciliation audit."""
        default_state = {
            "stack": [],
            "cumulative_hit_pts": 0,
            "transfers": [],
            "reconciled_transfers": [],
            "reconciliation_audit": None,
        }
        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_TRANSFER_STACK_KEY)
            .first()
        )
        if not rec or rec.sync_status != "SAVED" or not rec.error_message:
            return default_state
        try:
            data = json.loads(rec.error_message)
            if isinstance(data, dict) and isinstance(data.get("stack"), list):
                return {
                    "stack": data.get("stack", []),
                    "cumulative_hit_pts": int(data.get("cumulative_hit_pts", 0) or 0),
                    "transfers": data.get("transfers", []) if isinstance(data.get("transfers"), list) else [],
                    "reconciled_transfers": (
                        data.get("reconciled_transfers", [])
                        if isinstance(data.get("reconciled_transfers"), list)
                        else []
                    ),
                    "reconciliation_audit": (
                        data.get("reconciliation_audit")
                        if isinstance(data.get("reconciliation_audit"), dict)
                        else None
                    ),
                }
        except (TypeError, ValueError):
            pass
        return default_state

    def _save_draft_transfer_history(self, history: Dict[str, Any]) -> None:
        """Persist local draft transfer undo stack, cumulative hit points, and reconciliation audit in SystemSyncState."""
        now = datetime.utcnow()
        existing = self._load_draft_transfer_history()
        reconciled_list = (
            history["reconciled_transfers"]
            if "reconciled_transfers" in history and isinstance(history.get("reconciled_transfers"), list)
            else existing.get("reconciled_transfers", [])
        )
        audit_obj = (
            history["reconciliation_audit"]
            if "reconciliation_audit" in history
            else existing.get("reconciliation_audit")
        )
        payload: Dict[str, Any] = {
            "stack": history.get("stack", []),
            "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0) or 0),
            "transfers": history.get("transfers", []),
        }
        if reconciled_list:
            payload["reconciled_transfers"] = reconciled_list[-40:]
        if audit_obj is not None:
            payload["reconciliation_audit"] = audit_obj
        serialized = json.dumps(payload)
        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_TRANSFER_STACK_KEY)
            .first()
        )
        if rec is not None:
            rec.last_successful_sync = now
            rec.sync_status = "SAVED"
            rec.error_message = serialized
            rec.updated_at = now
            return
        self.db.flush()
        try:
            with self.db.begin_nested():
                self.db.add(
                    SystemSyncState(
                        key=self.EXPLICIT_DRAFT_TRANSFER_STACK_KEY,
                        last_successful_sync=now,
                        sync_status="SAVED",
                        error_message=serialized,
                        updated_at=now,
                    )
                )
                self.db.flush()
        except IntegrityError:
            rec = (
                self.db.query(SystemSyncState)
                .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_TRANSFER_STACK_KEY)
                .first()
            )
            if rec is not None:
                rec.last_successful_sync = now
                rec.sync_status = "SAVED"
                rec.error_message = serialized
                rec.updated_at = now

    def _clear_draft_transfer_history(self) -> None:
        """Clear local draft transfer undo stack and cumulative hit counter."""
        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_TRANSFER_STACK_KEY)
            .first()
        )
        if rec is not None:
            rec.sync_status = "CLEARED"
            rec.error_message = None
            rec.updated_at = datetime.utcnow()

    def _reconcile_draft_transfer_history(
        self,
        *,
        squad: UserSquad,
        target_entry_id: int,
        confirmed_gw: int,
        confirmed_pids: List[int],
        effective_fts: int,
        history_svc: Any,
        reverted_from_freehit_gw: Optional[int] = None,
        official_transfers: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Safely reconcile local draft transfer history against authoritative official FPL transfers
        and confirmed GW snapshots.

        Rules:
        - Every local transfer must have an unambiguous target gameweek (explicit `target_gw` on the
          transfer record, or consistent `user_squad_explicit_draft` baseline + stack[0] provenance
          when exactly one GW has elapsed).
        - Prior/current-GW draft transfers (`target_gw <= confirmed_gw`) are marked RECONCILED/CONSUMED
          ONLY when EVERY such pair matches a distinct official confirmed transfer record for that GW
          AND the net player changes are demonstrably incorporated into that GW's official squad
          (never inferred from squad composition alone, and never auto-consumed across Wildcard/Free Hit).
        - Genuine future-GW transfers (`target_gw > confirmed_gw`) remain PENDING/active with FT/hit
          accounting recomputed from authoritative `effective_fts`.
        - If ANY transfer has ambiguous provenance, missing official confirmation, or partial batched-stack
          splitting conflict, nothing is discarded or consumed: status is `CONFLICT_PRESERVED` with full
          audit metadata persisted non-destructively.
        """
        from backend.decision.roll_vs_transfer import RollVsTransferEvaluator

        now_iso = datetime.utcnow().isoformat() + "Z"
        draft_history = self._load_draft_transfer_history()
        active_transfers = list(draft_history.get("transfers", []))
        active_stack = list(draft_history.get("stack", []))
        existing_reconciled = list(draft_history.get("reconciled_transfers", []))

        if not active_transfers:
            return {
                "status": "NO_LOCAL_TRANSFERS",
                "checked_confirmed_gw": int(confirmed_gw),
                "reconciled_count": 0,
                "remaining_pending_count": 0,
                "recomputed_free_transfers": int(effective_fts),
                "recomputed_hit_pts": 0,
                "conflict_reason": None,
                "ambiguous_transfers": [],
                "reconciled_transfers": [],
                "checked_at_utc": now_iso,
            }

        def _valid_gw(raw: Any) -> Optional[int]:
            if raw is None or isinstance(raw, bool):
                return None
            try:
                val = int(raw)
                return val if 1 <= val <= 38 else None
            except (TypeError, ValueError):
                return None

        def _persist_conflict(reason: str, ambiguous: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
            audit = {
                "status": "CONFLICT_PRESERVED",
                "checked_confirmed_gw": int(confirmed_gw),
                "reconciled_count": 0,
                "remaining_pending_count": len(active_transfers),
                "conflict_reason": reason,
                "ambiguous_transfers": ambiguous or [],
                "checked_at_utc": now_iso,
            }
            self._save_draft_transfer_history({
                "stack": active_stack,
                "cumulative_hit_pts": int(draft_history.get("cumulative_hit_pts", 0) or 0),
                "transfers": active_transfers,
                "reconciled_transfers": existing_reconciled,
                "reconciliation_audit": audit,
            })
            return {
                **audit,
                "recomputed_free_transfers": None,
                "recomputed_hit_pts": int(draft_history.get("cumulative_hit_pts", 0) or 0),
                "reconciled_transfers": [],
            }

        # Step A: Determine legacy fallback target GW ONLY when explicit_draft + stack[0] provenance is airtight.
        explicit_payload = self._load_explicit_local_draft_payload()
        inferred_legacy_gw: Optional[int] = None
        if isinstance(explicit_payload, dict) and explicit_payload.get("fpl_entry_id") == int(target_entry_id):
            exp_baseline = explicit_payload.get("baseline_official")
            if isinstance(exp_baseline, dict):
                exp_baseline_gw = _valid_gw(exp_baseline.get("confirmed_gw"))
                exp_target_gw = _valid_gw(explicit_payload.get("target_gw"))
                exp_baseline_pids = exp_baseline.get("player_ids") if isinstance(exp_baseline.get("player_ids"), list) else []
                stack0_pids = (
                    active_stack[0].get("player_ids")
                    if active_stack and isinstance(active_stack[0], dict) and isinstance(active_stack[0].get("player_ids"), list)
                    else []
                )
                baseline_matches_stack0 = (
                    exp_baseline_gw is not None
                    and len(exp_baseline_pids) == 15
                    and len(stack0_pids) == 15
                    and {int(x) for x in exp_baseline_pids} == {int(x) for x in stack0_pids}
                )
                if baseline_matches_stack0:
                    if exp_target_gw is not None and exp_target_gw == exp_baseline_gw + 1:
                        inferred_legacy_gw = exp_target_gw
                    elif int(confirmed_gw) == exp_baseline_gw + 1:
                        inferred_legacy_gw = int(confirmed_gw)

        # Assign target_gw and provenance to every active transfer
        annotated: List[Dict[str, Any]] = []
        ambiguous_items: List[Dict[str, Any]] = []
        for idx, tx in enumerate(active_transfers):
            try:
                out_id = int(tx["player_out_id"])
                in_id = int(tx["player_in_id"])
            except (KeyError, TypeError, ValueError):
                ambiguous_items.append({"index": idx, "reason": "malformed_transfer_record", "transfer": tx})
                continue

            explicit_tx_gw = _valid_gw(tx.get("target_gw"))
            if explicit_tx_gw is not None:
                tx_gw = explicit_tx_gw
                prov = "EXPLICIT_TRANSFER_GW"
            elif inferred_legacy_gw is not None:
                tx_gw = inferred_legacy_gw
                prov = "EXPLICIT_DRAFT_BASELINE"
            else:
                tx_gw = None
                prov = "AMBIGUOUS"
                ambiguous_items.append({
                    "index": idx,
                    "player_out_id": out_id,
                    "player_in_id": in_id,
                    "reason": "missing_or_ambiguous_target_gw",
                })

            annotated.append({
                "index": idx,
                "tx": tx,
                "out_id": out_id,
                "in_id": in_id,
                "target_gw": tx_gw,
                "provenance": prov,
            })

        if ambiguous_items:
            return _persist_conflict(
                "Ambiguous gameweek provenance in local draft transfer history; preserving draft transfers and free-transfer state.",
                ambiguous=ambiguous_items,
            )

        prior_candidates = [item for item in annotated if int(item["target_gw"]) <= int(confirmed_gw)]
        future_pending = [item for item in annotated if int(item["target_gw"]) > int(confirmed_gw)]

        if not prior_candidates:
            # All active transfers are genuinely planned for upcoming GW(s) > confirmed_gw
            return {
                "status": "PENDING_ONLY",
                "checked_confirmed_gw": int(confirmed_gw),
                "reconciled_count": 0,
                "remaining_pending_count": len(future_pending),
                "recomputed_free_transfers": squad.free_transfers,
                "recomputed_hit_pts": int(draft_history.get("cumulative_hit_pts", 0) or 0),
                "conflict_reason": None,
                "ambiguous_transfers": [],
                "reconciled_transfers": [],
                "checked_at_utc": now_iso,
            }

        # Guard undo-stack integrity if partially reconciling a batched multi-transfer plan
        if future_pending and len(active_stack) != len(active_transfers):
            return _persist_conflict(
                "Cannot safely split a batched multi-transfer undo stack across confirmed and upcoming gameweeks; preserving draft history.",
                ambiguous=[{"index": item["index"], "target_gw": item["target_gw"], "reason": "batched_stack_partial_split"} for item in prior_candidates],
            )

        # Guard against Wildcard / Free Hit ambiguity in any candidate GW
        candidate_gws = sorted({int(item["target_gw"]) for item in prior_candidates})
        if reverted_from_freehit_gw is not None and int(reverted_from_freehit_gw) in candidate_gws:
            return _persist_conflict(
                f"Official GW{reverted_from_freehit_gw} used Free Hit; cannot verify individual prior-GW draft transfers automatically. Preserving draft history.",
                ambiguous=[{"target_gw": int(reverted_from_freehit_gw), "reason": "freehit_chip_ambiguity"}],
            )

        try:
            used_chips = history_svc.get_used_chips_history(target_entry_id) or {}
        except Exception:
            used_chips = {}
        chip_ambig_gws = [
            gw for gw in candidate_gws
            if gw in (used_chips.get("wildcard") or []) or gw in (used_chips.get("freehit") or [])
        ]
        if chip_ambig_gws:
            return _persist_conflict(
                f"Official GW{chip_ambig_gws[0]} used a Wildcard/Free Hit chip where individual transfers are not verifiable via official transfer logs; preserving draft history.",
                ambiguous=[{"target_gw": gw, "reason": "wildcard_or_freehit_ambiguity"} for gw in chip_ambig_gws],
            )

        # Step C: Fetch authoritative official confirmed transfers and verify every candidate pair
        if official_transfers is None:
            try:
                official_transfers = history_svc.fetch_fpl_entry_transfers(target_entry_id)
            except Exception:
                official_transfers = []

        if not official_transfers or not isinstance(official_transfers, list):
            return _persist_conflict(
                f"Authoritative official FPL transfers are unavailable to verify prior-GW draft transfers through GW{confirmed_gw}; preserving draft history.",
                ambiguous=[
                    {
                        "index": item["index"],
                        "target_gw": item["target_gw"],
                        "player_out_id": item["out_id"],
                        "player_in_id": item["in_id"],
                        "reason": "official_transfers_unavailable",
                    }
                    for item in prior_candidates
                ],
            )

        # Index official confirmed transfers by event; each official transfer can be matched at most once
        official_by_gw: Dict[int, List[Dict[str, Any]]] = {}
        for off_idx, rec in enumerate(official_transfers):
            if not isinstance(rec, dict):
                continue
            ev = _valid_gw(rec.get("event"))
            if ev is None:
                continue
            try:
                o_out = int(rec["element_out"])
                o_in = int(rec["element_in"])
            except (KeyError, TypeError, ValueError):
                continue
            official_by_gw.setdefault(ev, []).append({
                "off_idx": off_idx,
                "element_out": o_out,
                "element_in": o_in,
                "time": rec.get("time"),
                "matched": False,
            })

        matched_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        unmatched_items: List[Dict[str, Any]] = []
        for item in prior_candidates:
            gw_num = int(item["target_gw"])
            pool = official_by_gw.get(gw_num, [])
            match_rec = next(
                (
                    rec for rec in pool
                    if not rec["matched"]
                    and rec["element_out"] == item["out_id"]
                    and rec["element_in"] == item["in_id"]
                ),
                None,
            )
            if match_rec is None:
                unmatched_items.append({
                    "index": item["index"],
                    "target_gw": gw_num,
                    "player_out_id": item["out_id"],
                    "player_in_id": item["in_id"],
                    "reason": "no_matching_official_transfer",
                })
            else:
                match_rec["matched"] = True
                matched_pairs.append((item, match_rec))

        if unmatched_items:
            return _persist_conflict(
                f"One or more prior-GW draft transfers do not match official confirmed FPL transfers; preserving draft history without modifying free transfers.",
                ambiguous=unmatched_items,
            )

        # Secondary verification: confirm official GW squad demonstrably incorporates net player changes
        def _official_squad_set_for_gw(gw_num: int) -> Optional[set]:
            if int(gw_num) == int(confirmed_gw) and len(confirmed_pids) == 15:
                return {int(pid) for pid in confirmed_pids}
            snap = (
                self.db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.gameweek_id == int(gw_num),
                    GameweekTeamSnapshot.fpl_entry_id == int(target_entry_id),
                )
                .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                .first()
            )
            if snap and snap.picks_json:
                try:
                    raw = json.loads(snap.picks_json)
                    if isinstance(raw, list) and len(raw) == 15:
                        return {int(p["id"] if isinstance(p, dict) else p) for p in raw}
                except Exception:
                    pass
            return None

        incorporation_failures: List[Dict[str, Any]] = []
        for gw_num in candidate_gws:
            gw_squad_set = _official_squad_set_for_gw(gw_num)
            if not gw_squad_set:
                incorporation_failures.append({"target_gw": gw_num, "reason": "official_gw_snapshot_missing"})
                continue
            gw_items = [item for item, _ in matched_pairs if int(item["target_gw"]) == gw_num]
            net_delta: Dict[int, int] = {}
            for item in gw_items:
                net_delta[item["in_id"]] = net_delta.get(item["in_id"], 0) + 1
                net_delta[item["out_id"]] = net_delta.get(item["out_id"], 0) - 1
            for pid, delta in net_delta.items():
                if delta > 0 and pid not in gw_squad_set:
                    incorporation_failures.append({"target_gw": gw_num, "player_id": pid, "reason": "incoming_player_missing_from_official_squad"})
                elif delta < 0 and pid in gw_squad_set:
                    incorporation_failures.append({"target_gw": gw_num, "player_id": pid, "reason": "outgoing_player_still_in_official_squad"})

        if incorporation_failures:
            return _persist_conflict(
                "Matched official transfer pairs did not match confirmed official GW squad composition; preserving draft history.",
                ambiguous=incorporation_failures,
            )

        # Step D: All prior-GW candidates verified! Archive as RECONCILED and preserve any genuine future transfers.
        newly_reconciled: List[Dict[str, Any]] = []
        for item, off_rec in matched_pairs:
            newly_reconciled.append({
                **item["tx"],
                "target_gw": int(item["target_gw"]),
                "status": "RECONCILED",
                "reconciled_gw": int(confirmed_gw),
                "reconciled_at_utc": now_iso,
                "official_transfer_verified": True,
                "official_transfer_time": off_rec.get("time"),
                "gw_provenance": item["provenance"],
            })

        remaining_transfers: List[Dict[str, Any]] = [item["tx"] for item in future_pending]
        if not remaining_transfers:
            new_stack: List[Dict[str, Any]] = []
            recomputed_fts = int(effective_fts)
            recomputed_hit_pts = 0
            status_code = "RECONCILED_ALL"
        else:
            # Recompute FT and hit accounting for genuine upcoming-GW transfers from authoritative effective_fts
            remaining_stack_raw = [dict(active_stack[item["index"]]) for item in future_pending]
            running_fts = int(effective_fts)
            running_hits = 0
            new_stack = []
            for frame in remaining_stack_raw:
                updated_frame = dict(frame)
                updated_frame["free_transfers"] = running_fts
                updated_frame["cumulative_hit_pts"] = running_hits
                new_stack.append(updated_frame)
                step_hit = RollVsTransferEvaluator.compute_transfer_hit_cost(
                    num_transfers=1,
                    free_transfers=running_fts,
                    active_chip=squad.active_chip,
                )
                running_hits += int(step_hit)
                running_fts = RollVsTransferEvaluator.compute_resulting_free_transfers(
                    num_transfers=1,
                    free_transfers=running_fts,
                    active_chip=squad.active_chip,
                    roll_next_gw=False,
                )
            recomputed_fts = int(running_fts)
            recomputed_hit_pts = int(running_hits)
            status_code = "RECONCILED_PARTIAL"

        audit = {
            "status": status_code,
            "checked_confirmed_gw": int(confirmed_gw),
            "reconciled_count": len(newly_reconciled),
            "remaining_pending_count": len(remaining_transfers),
            "conflict_reason": None,
            "ambiguous_transfers": [],
            "checked_at_utc": now_iso,
        }
        self._save_draft_transfer_history({
            "stack": new_stack,
            "cumulative_hit_pts": recomputed_hit_pts,
            "transfers": remaining_transfers,
            "reconciled_transfers": existing_reconciled + newly_reconciled,
            "reconciliation_audit": audit,
        })
        return {
            **audit,
            "recomputed_free_transfers": recomputed_fts,
            "recomputed_hit_pts": recomputed_hit_pts,
            "reconciled_transfers": newly_reconciled,
        }

    def _matches_explicit_local_draft(
        self,
        target_entry_id: Optional[int],
        confirmed_gw: Optional[int],
        current_pids: List[int],
        current_cap: Optional[int],
        current_vc: Optional[int],
    ) -> bool:
        """
        Return True iff the current UserPick rows match a draft explicitly saved by the user
        for the current (fpl_entry_id, confirmed_gw) planning cycle.
        Malformed, missing, or unexpectedly typed metadata always fails closed (False).
        """
        if (
            not self._is_strict_int(target_entry_id)
            or target_entry_id <= 0
            or not self._is_strict_int(confirmed_gw)
            or confirmed_gw <= 0
            or not isinstance(current_pids, list)
            or not current_pids
            or not all(self._is_strict_int(pid) for pid in current_pids)
        ):
            return False
        if current_cap is not None and not self._is_strict_int(current_cap):
            return False
        if current_vc is not None and not self._is_strict_int(current_vc):
            return False

        rec = (
            self.db.query(SystemSyncState)
            .filter(SystemSyncState.key == self.EXPLICIT_DRAFT_STATE_KEY)
            .first()
        )
        if not rec or rec.sync_status != "SAVED" or not rec.error_message:
            return False

        try:
            payload = json.loads(rec.error_message)
        except (TypeError, ValueError):
            logger.warning("Malformed JSON in %s metadata; failing closed.", self.EXPLICIT_DRAFT_STATE_KEY)
            return False

        if not isinstance(payload, dict):
            return False

        stored_entry_id = payload.get("fpl_entry_id")
        stored_confirmed_gw = payload.get("confirmed_gw")
        stored_pids = payload.get("player_ids")
        stored_cap = payload.get("captain_id")
        stored_vc = payload.get("vice_captain_id")

        if (
            not self._is_strict_int(stored_entry_id)
            or stored_entry_id <= 0
            or not self._is_strict_int(stored_confirmed_gw)
            or stored_confirmed_gw <= 0
            or not isinstance(stored_pids, list)
            or not stored_pids
            or not all(self._is_strict_int(pid) for pid in stored_pids)
        ):
            return False
        if stored_cap is not None and not self._is_strict_int(stored_cap):
            return False
        if stored_vc is not None and not self._is_strict_int(stored_vc):
            return False

        return (
            stored_entry_id == target_entry_id
            and stored_confirmed_gw == confirmed_gw
            and stored_pids == current_pids
            and stored_cap == current_cap
            and stored_vc == current_vc
        )

    def _is_stale_prior_gw_squad(
        self,
        target_entry_id: Optional[int],
        confirmed_gw: Optional[int],
        confirmed_pids: List[int],
        current_pids: List[int],
        current_cap: Optional[int],
        current_vc: Optional[int],
    ) -> bool:
        """
        Determine whether UserSquad's current_pids represent a stale squad from a prior
        Gameweek (< confirmed_gw) rather than an active draft for the upcoming Gameweek.
        """
        if not target_entry_id or not confirmed_gw or confirmed_gw <= 1:
            return False
        if not current_pids or not confirmed_pids:
            return False
        if self._matches_explicit_local_draft(
            target_entry_id=target_entry_id,
            confirmed_gw=confirmed_gw,
            current_pids=current_pids,
            current_cap=current_cap,
            current_vc=current_vc,
        ):
            return False
        # Active user-authored local transfer draft must never be silently overwritten by an official sync
        if self._load_draft_transfer_history().get("transfers"):
            return False

        curr_set = set(int(x) for x in current_pids)
        conf_set = set(int(x) for x in confirmed_pids)

        prev_snaps = (
            self.db.query(GameweekTeamSnapshot)
            .filter(
                GameweekTeamSnapshot.fpl_entry_id == int(target_entry_id),
                GameweekTeamSnapshot.gameweek_id < int(confirmed_gw),
            )
            .order_by(GameweekTeamSnapshot.gameweek_id.desc())
            .all()
        )
        for prev_snap in prev_snaps:
            if not prev_snap.picks_json:
                continue
            try:
                prev_picks = json.loads(prev_snap.picks_json)
                prev_snap_pids = {int(p.get("id", p.get("element"))) for p in prev_picks}
                if not prev_snap_pids:
                    continue
                if curr_set != conf_set:
                    # 1. Exact or duplicate-corrupted subset of a prior GW's 15-player roster
                    if curr_set.issubset(prev_snap_pids):
                        return True
                    # 2. Official transfer(s) occurred entering confirmed_gw relative to this prior GW,
                    # and UserSquad still holds the prior GW's transferred-out player(s) without the transferred-in player(s)
                    transferred_out = prev_snap_pids - conf_set
                    transferred_in = conf_set - prev_snap_pids
                    if (
                        transferred_out
                        and transferred_in
                        and len(curr_set & prev_snap_pids) >= 12
                        and transferred_out.issubset(curr_set)
                        and not (transferred_in & curr_set)
                    ):
                        return True
                else:
                    prev_ordered = [
                        int(p.get("id", p.get("element")))
                        for p in sorted(prev_picks, key=lambda x: x.get("position_order", x.get("position", 1)))
                    ]
                    prev_cap = next(
                        (int(p.get("id", p.get("element"))) for p in prev_picks if p.get("is_captain")),
                        None,
                    )
                    prev_vc = next(
                        (int(p.get("id", p.get("element"))) for p in prev_picks if p.get("is_vice_captain")),
                        None,
                    )
                    if (
                        current_pids == prev_ordered
                        and current_cap == prev_cap
                        and current_vc == prev_vc
                    ):
                        return True
            except Exception:
                continue
        return False

    @staticmethod
    def _is_freehit_chip(chip: Optional[str]) -> bool:
        if not chip:
            return False
        return str(chip).strip().lower() in ("freehit", "free_hit")

    def _resolve_effective_confirmed_snapshot(
        self,
        entry_id: Optional[int],
        confirmed_gw: Optional[int],
    ) -> tuple[Optional[GameweekTeamSnapshot], Optional[int]]:
        """
        Resolve the permanent baseline GameweekTeamSnapshot entering the next actionable GW.
        Normally returns (confirmed_gw_snapshot, None).
        If confirmed_gw used the Free Hit chip (a temporary 1-GW squad under FPL rules),
        reverts to the most recent prior non-Free-Hit snapshot and returns
        (reverted_snapshot, freehit_gw).
        """
        if not confirmed_gw or int(confirmed_gw) < 1:
            return None, None

        def _query_snap(gw_num: int) -> Optional[GameweekTeamSnapshot]:
            q = self.db.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.gameweek_id == int(gw_num)
            )
            if entry_id is not None:
                q = q.filter(GameweekTeamSnapshot.fpl_entry_id == int(entry_id))
            else:
                q = q.filter(GameweekTeamSnapshot.fpl_entry_id.is_(None))
            return q.order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc()).first()

        conf_snap = _query_snap(int(confirmed_gw))
        if conf_snap and self._is_freehit_chip(conf_snap.active_chip) and int(confirmed_gw) > 1:
            prev_q = self.db.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.gameweek_id < int(confirmed_gw)
            )
            if entry_id is not None:
                prev_q = prev_q.filter(GameweekTeamSnapshot.fpl_entry_id == int(entry_id))
            else:
                prev_q = prev_q.filter(GameweekTeamSnapshot.fpl_entry_id.is_(None))
            for cand in prev_q.order_by(
                GameweekTeamSnapshot.gameweek_id.desc(),
                GameweekTeamSnapshot.is_final.desc(),
                GameweekTeamSnapshot.id.desc(),
            ).all():
                if not self._is_freehit_chip(cand.active_chip) and cand.picks_json:
                    return cand, int(confirmed_gw)
        return conf_snap, None

    def _resolve_display_picks_read_only(
        self,
        squad: Optional[UserSquad],
        confirmed_gw: Optional[int],
    ) -> List[Any]:
        """
        Pure read-only counterpart to _ensure_valid_draft_from_confirmed_snapshot.
        Performs ZERO DB writes; when an unedited stale/corrupted prior-GW draft is
        detected without a valid explicit draft marker, synthesizes an in-memory pick
        list from the effective permanent confirmed snapshot so GET responses stay
        accurate while remaining strictly read-only.
        """
        if not squad or not getattr(squad, "picks", None):
            return []
        sorted_local = sorted(squad.picks, key=lambda x: x.position)
        if squad.fpl_entry_id is None or not confirmed_gw:
            return sorted_local

        confirmed_snap, freehit_gw = self._resolve_effective_confirmed_snapshot(
            entry_id=int(squad.fpl_entry_id),
            confirmed_gw=int(confirmed_gw),
        )
        if not confirmed_snap or not confirmed_snap.picks_json:
            return sorted_local
        effective_baseline_gw = int(confirmed_snap.gameweek_id)

        try:
            raw_conf = json.loads(confirmed_snap.picks_json)
            if not isinstance(raw_conf, list) or len(raw_conf) != 15:
                return sorted_local
            if all(isinstance(x, int) for x in raw_conf):
                s_ids = set(json.loads(confirmed_snap.starting_xi_ids)) if confirmed_snap.starting_xi_ids else set(raw_conf[:11])
                starters_part = [pid for pid in raw_conf if pid in s_ids]
                bench_part = [pid for pid in raw_conf if pid not in s_ids]
                ordered_conf_pids = [int(pid) for pid in (starters_part + bench_part)]
                conf_cap = int(confirmed_snap.captain_id) if confirmed_snap.captain_id else ordered_conf_pids[0]
                conf_vc = int(confirmed_snap.vice_captain_id) if confirmed_snap.vice_captain_id else ordered_conf_pids[1]
            else:
                sorted_conf = sorted(raw_conf, key=lambda x: int(x.get("position_order", x.get("position", 1))))
                ordered_conf_pids = [int(p.get("id", p.get("element"))) for p in sorted_conf]
                conf_cap = next((int(p.get("id", p.get("element"))) for p in sorted_conf if p.get("is_captain")), ordered_conf_pids[0])
                conf_vc = next((int(p.get("id", p.get("element"))) for p in sorted_conf if p.get("is_vice_captain")), ordered_conf_pids[1])
        except Exception:
            return sorted_local

        if len(ordered_conf_pids) != 15 or len(set(ordered_conf_pids)) != 15:
            return sorted_local

        current_pids = [int(pk.player_id) for pk in sorted_local]
        current_cap = next((int(pk.player_id) for pk in sorted_local if pk.is_captain), None)
        current_vc = next((int(pk.player_id) for pk in sorted_local if pk.is_vice_captain), None)

        is_corrupted = (len(current_pids) != 15 or len(set(current_pids)) != 15)
        is_stale_prev = False
        if not is_corrupted and (current_pids != ordered_conf_pids or current_cap != conf_cap or current_vc != conf_vc):
            if freehit_gw is not None and not self._matches_explicit_local_draft(
                target_entry_id=int(squad.fpl_entry_id),
                confirmed_gw=int(confirmed_gw),
                current_pids=current_pids,
                current_cap=current_cap,
                current_vc=current_vc,
            ):
                fh_snap = (
                    self.db.query(GameweekTeamSnapshot)
                    .filter(
                        GameweekTeamSnapshot.gameweek_id == int(freehit_gw),
                        GameweekTeamSnapshot.fpl_entry_id == int(squad.fpl_entry_id),
                    )
                    .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                    .first()
                )
                if fh_snap and fh_snap.picks_json:
                    try:
                        fh_raw = json.loads(fh_snap.picks_json)
                        fh_pids = {
                            int(x if isinstance(x, int) else x.get("id", x.get("element")))
                            for x in fh_raw
                        }
                        if set(current_pids) == fh_pids and fh_pids != set(ordered_conf_pids):
                            is_stale_prev = True
                    except Exception:
                        pass
            if not is_stale_prev:
                is_stale_prev = self._is_stale_prior_gw_squad(
                    target_entry_id=int(squad.fpl_entry_id),
                    confirmed_gw=effective_baseline_gw,
                    confirmed_pids=ordered_conf_pids,
                    current_pids=current_pids,
                    current_cap=current_cap,
                    current_vc=current_vc,
                )

        if not is_corrupted and not is_stale_prev:
            return sorted_local

        from types import SimpleNamespace
        players_by_id = {
            p.id: p
            for p in self.db.query(Player).filter(Player.id.in_(ordered_conf_pids)).all()
        }
        in_memory_picks = []
        for idx, pid in enumerate(ordered_conf_pids, start=1):
            is_cap = (pid == conf_cap)
            is_vc = (pid == conf_vc)
            mult = 2 if (is_cap and idx <= 11) else (1 if idx <= 11 else 0)
            in_memory_picks.append(
                SimpleNamespace(
                    player_id=pid,
                    player=players_by_id.get(pid),
                    position=idx,
                    is_captain=is_cap,
                    is_vice_captain=is_vc,
                    multiplier=mult,
                )
            )
        return in_memory_picks

    def _ensure_valid_draft_from_confirmed_snapshot(
        self,
        squad: Optional[UserSquad],
        confirmed_gw: Optional[int],
    ) -> None:
        """
        Ensure a configured linked UserSquad is not holding duplicate/corrupted player IDs
        or a stale pre-transfer squad from a gameweek prior to confirmed_gw.
        If corrupted or stale, re-initializes UserPick rows from the effective permanent
        confirmed snapshot (reverting to pre-Free Hit squad if confirmed_gw was a Free Hit).
        """
        if not squad or squad.fpl_entry_id is None or not confirmed_gw or not squad.picks:
            return

        confirmed_snap, freehit_gw = self._resolve_effective_confirmed_snapshot(
            entry_id=int(squad.fpl_entry_id),
            confirmed_gw=int(confirmed_gw),
        )
        if not confirmed_snap or not confirmed_snap.picks_json:
            return
        effective_baseline_gw = int(confirmed_snap.gameweek_id)

        try:
            raw_conf = json.loads(confirmed_snap.picks_json)
            if not isinstance(raw_conf, list) or len(raw_conf) != 15:
                return
            if all(isinstance(x, int) for x in raw_conf):
                s_ids = set(json.loads(confirmed_snap.starting_xi_ids)) if confirmed_snap.starting_xi_ids else set(raw_conf[:11])
                starters_part = [pid for pid in raw_conf if pid in s_ids]
                bench_part = [pid for pid in raw_conf if pid not in s_ids]
                ordered_conf_pids = [int(pid) for pid in (starters_part + bench_part)]
                conf_cap = int(confirmed_snap.captain_id) if confirmed_snap.captain_id else ordered_conf_pids[0]
                conf_vc = int(confirmed_snap.vice_captain_id) if confirmed_snap.vice_captain_id else ordered_conf_pids[1]
            else:
                sorted_conf = sorted(raw_conf, key=lambda x: int(x.get("position_order", x.get("position", 1))))
                ordered_conf_pids = [int(p.get("id", p.get("element"))) for p in sorted_conf]
                conf_cap = next((int(p.get("id", p.get("element"))) for p in sorted_conf if p.get("is_captain")), ordered_conf_pids[0])
                conf_vc = next((int(p.get("id", p.get("element"))) for p in sorted_conf if p.get("is_vice_captain")), ordered_conf_pids[1])
        except Exception:
            return

        if len(ordered_conf_pids) != 15 or len(set(ordered_conf_pids)) != 15:
            return

        sorted_local = sorted(squad.picks, key=lambda x: x.position)
        current_pids = [int(pk.player_id) for pk in sorted_local]
        current_cap = next((int(pk.player_id) for pk in sorted_local if pk.is_captain), None)
        current_vc = next((int(pk.player_id) for pk in sorted_local if pk.is_vice_captain), None)

        is_corrupted = (len(current_pids) != 15 or len(set(current_pids)) != 15)
        is_stale_prev = False
        if not is_corrupted and (current_pids != ordered_conf_pids or current_cap != conf_cap or current_vc != conf_vc):
            # If confirmed_gw was a Free Hit and UserSquad is mistakenly holding the expired
            # temporary Free Hit 15 (without an explicit draft marker), treat it as stale so
            # it reverts cleanly to the permanent pre-Free Hit squad.
            if freehit_gw is not None and not self._matches_explicit_local_draft(
                target_entry_id=int(squad.fpl_entry_id),
                confirmed_gw=int(confirmed_gw),
                current_pids=current_pids,
                current_cap=current_cap,
                current_vc=current_vc,
            ):
                fh_snap = (
                    self.db.query(GameweekTeamSnapshot)
                    .filter(
                        GameweekTeamSnapshot.gameweek_id == int(freehit_gw),
                        GameweekTeamSnapshot.fpl_entry_id == int(squad.fpl_entry_id),
                    )
                    .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                    .first()
                )
                if fh_snap and fh_snap.picks_json:
                    try:
                        fh_raw = json.loads(fh_snap.picks_json)
                        fh_pids = {
                            int(x if isinstance(x, int) else x.get("id", x.get("element")))
                            for x in fh_raw
                        }
                        if set(current_pids) == fh_pids and fh_pids != set(ordered_conf_pids):
                            is_stale_prev = True
                    except Exception:
                        pass
            if not is_stale_prev:
                is_stale_prev = self._is_stale_prior_gw_squad(
                    target_entry_id=int(squad.fpl_entry_id),
                    confirmed_gw=effective_baseline_gw,
                    confirmed_pids=ordered_conf_pids,
                    current_pids=current_pids,
                    current_cap=current_cap,
                    current_vc=current_vc,
                )

        if not is_corrupted and not is_stale_prev:
            return

        try:
            squad = self._lock_user_squad(squad.id)
            self.db.expire(squad, ["picks"])

            # Re-evaluate corruption/staleness under the parent UserSquad lock so a concurrent
            # POST /api/v1/user-squad that just committed a valid explicit draft is never clobbered.
            locked_local = sorted(squad.picks or [], key=lambda x: x.position)
            locked_pids = [int(pk.player_id) for pk in locked_local]
            locked_cap = next((int(pk.player_id) for pk in locked_local if pk.is_captain), None)
            locked_vc = next((int(pk.player_id) for pk in locked_local if pk.is_vice_captain), None)

            locked_corrupted = (len(locked_pids) != 15 or len(set(locked_pids)) != 15)
            locked_stale = False
            if not locked_corrupted and (
                locked_pids != ordered_conf_pids or locked_cap != conf_cap or locked_vc != conf_vc
            ):
                if freehit_gw is not None and not self._matches_explicit_local_draft(
                    target_entry_id=int(squad.fpl_entry_id),
                    confirmed_gw=int(confirmed_gw),
                    current_pids=locked_pids,
                    current_cap=locked_cap,
                    current_vc=locked_vc,
                ):
                    fh_snap = (
                        self.db.query(GameweekTeamSnapshot)
                        .filter(
                            GameweekTeamSnapshot.gameweek_id == int(freehit_gw),
                            GameweekTeamSnapshot.fpl_entry_id == int(squad.fpl_entry_id),
                        )
                        .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                        .first()
                    )
                    if fh_snap and fh_snap.picks_json:
                        try:
                            fh_raw = json.loads(fh_snap.picks_json)
                            fh_pids = {
                                int(x if isinstance(x, int) else x.get("id", x.get("element")))
                                for x in fh_raw
                            }
                            if set(locked_pids) == fh_pids and fh_pids != set(ordered_conf_pids):
                                locked_stale = True
                        except Exception:
                            pass
                if not locked_stale:
                    locked_stale = self._is_stale_prior_gw_squad(
                        target_entry_id=int(squad.fpl_entry_id),
                        confirmed_gw=effective_baseline_gw,
                        confirmed_pids=ordered_conf_pids,
                        current_pids=locked_pids,
                        current_cap=locked_cap,
                        current_vc=locked_vc,
                    )

            if not locked_corrupted and not locked_stale:
                self.db.rollback()
                return

            self.db.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
            self.db.expire(squad, ["picks"])

            for idx, pid in enumerate(ordered_conf_pids, start=1):
                is_cap = (pid == conf_cap)
                is_vc = (pid == conf_vc)
                mult = 2 if is_cap else (1 if idx <= 11 else 0)
                self.db.add(
                    UserPick(
                        squad_id=squad.id,
                        player_id=pid,
                        position=idx,
                        is_captain=is_cap,
                        is_vice_captain=is_vc,
                        multiplier=mult,
                    )
                )

            self._clear_explicit_local_draft()
            self._clear_draft_transfer_history()
            self.db.commit()
        except Exception:
            logger.error(
                "Failed to re-initialize draft from confirmed snapshot; rolling back transaction.",
                exc_info=True,
            )
            self.db.rollback()
            raise
        self.db.refresh(squad)

    def sync_from_confirmed_fpl(
        self,
        entry_id: Optional[int] = None,
        force_overwrite_draft: bool = False
    ) -> Dict[str, Any]:
        """
        Synchronize UserSquad from the latest confirmed official FPL picks and history for entry_id.
        - Never uses fallback/demo entry IDs (1, 99999, 35049) or silently links an unlinked squad to DEFAULT_FPL_ENTRY_ID.
        - If UserSquad currently holds an unlinked or outdated squad, or if force_overwrite_draft=True,
          replaces UserPick rows with the latest confirmed 15-man squad for the target manager.
        - If UserSquad is already linked to entry_id and has local draft edits for the upcoming GW,
          preserves the local draft unless force_overwrite_draft=True.
        """
        from backend.demo import get_public_snapshot_metadata
        from backend.services.fpl_history_service import FPLHistoryService
        from backend.ingestion.season_state import SeasonStateManager

        squad = self._get_squad_raw()
        pub_meta = get_public_snapshot_metadata(self.db)
        if pub_meta and squad.fpl_entry_id is None and entry_id is None:
            ref = pub_meta.get("reference_squad") or {}
            ref_pids = [int(pid) for pid in ref.get("player_ids", [])]
            if len(ref_pids) == 15:
                cap_id = int(ref.get("captain_id") or ref_pids[0])
                vc_id = int(ref.get("vice_captain_id") or ref_pids[1])
                ref_bank = int(ref.get("bank", 0) or 0)
                ref_fts = int(ref.get("free_transfers", 2) if ref.get("free_transfers") is not None else 2)
                try:
                    squad = self._lock_user_squad(squad.id)
                    self.db.expire(squad, ["picks"])
                    if not force_overwrite_draft and len(squad.picks or []) == 15:
                        curr_sorted = sorted(squad.picks, key=lambda x: x.position)
                        curr_pids = [int(pk.player_id) for pk in curr_sorted]
                        curr_cap = next((int(pk.player_id) for pk in curr_sorted if pk.is_captain), None)
                        curr_vc = next((int(pk.player_id) for pk in curr_sorted if pk.is_vice_captain), None)
                        has_local_edits = (
                            curr_pids != ref_pids
                            or curr_cap != cap_id
                            or curr_vc != vc_id
                            or int(squad.bank or 0) != ref_bank
                            or int(squad.free_transfers if squad.free_transfers is not None else 0) != ref_fts
                            or bool(self._load_draft_transfer_history().get("transfers"))
                        )
                        if has_local_edits:
                            self.db.rollback()
                            return {
                                "success": True,
                                "status": "PRESERVED_LOCAL_DRAFT",
                                "fpl_entry_id": None,
                                "bank": squad.bank,
                                "free_transfers": squad.free_transfers,
                                "message": "Local editable draft preserved against updated public demo reference.",
                            }

                    squad.name = pub_meta.get("team_name") or "Decision XI"
                    squad.bank = ref_bank
                    squad.free_transfers = ref_fts
                    squad.active_chip = "none"
                    self.db.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
                    self.db.expire(squad, ["picks"])
                    for idx, pid in enumerate(ref_pids, start=1):
                        is_cap = (pid == cap_id)
                        is_vc = (pid == vc_id)
                        mult = 2 if is_cap else (1 if idx <= 11 else 0)
                        self.db.add(
                            UserPick(
                                squad_id=squad.id,
                                player_id=pid,
                                position=idx,
                                is_captain=is_cap,
                                is_vice_captain=is_vc,
                                multiplier=mult,
                            )
                        )
                    self._clear_explicit_local_draft()
                    self._clear_draft_transfer_history()
                    self.db.commit()
                except Exception:
                    logger.error("Failed to reset public demo draft atomically; rolling back.", exc_info=True)
                    self.db.rollback()
                    raise
                self.db.refresh(squad)
                return {
                    "success": True,
                    "status": "RESET_TO_PUBLIC_DEMO_REFERENCE",
                    "fpl_entry_id": None,
                    "bank": squad.bank,
                    "free_transfers": squad.free_transfers,
                    "message": "Editable draft reset to fictional Decision XI reference squad.",
                }

        target_entry_id = int(entry_id) if entry_id is not None else squad.fpl_entry_id
        if not target_entry_id:
            return {
                "success": False,
                "status": "NO_ENTRY_ID",
                "message": (
                    "No FPL Entry ID configured. Set FPL_ENTRY_ID=<your_fpl_entry_id> in your .env file "
                    "or environment (see .env.example), or pass fpl_entry_id explicitly."
                ),
            }

        history_svc = FPLHistoryService(self.db)
        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek
        if not confirmed_gw or confirmed_gw < 1:
            return {"success": False, "status": "NO_CONFIRMED_GW", "message": "No completed or live Gameweek found."}

        def _load_picks_for_gw(gw_num: int) -> tuple[Optional[Dict[str, Any]], Optional[GameweekTeamSnapshot]]:
            snap = (
                self.db.query(GameweekTeamSnapshot)
                .filter(
                    GameweekTeamSnapshot.gameweek_id == int(gw_num),
                    GameweekTeamSnapshot.fpl_entry_id == int(target_entry_id),
                )
                .order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc())
                .first()
            )
            p_data = history_svc.fetch_fpl_entry_picks(target_entry_id, gw_num)
            if not p_data or "picks" not in p_data or len(p_data["picks"]) != 15:
                if snap:
                    try:
                        s_ids = [int(pid) for pid in json.loads(snap.starting_xi_ids or "[]")]
                        b_ids = [int(pid) for pid in json.loads(snap.bench_ids or "[]")]
                        ordered = s_ids + b_ids
                        if len(ordered) == 15 and len(set(ordered)) == 15:
                            cap_id = int(snap.captain_id) if snap.captain_id is not None else ordered[0]
                            vc_id = int(snap.vice_captain_id) if snap.vice_captain_id is not None else ordered[1]
                            p_data = {
                                "active_chip": snap.active_chip,
                                "entry_history": {"bank": snap.bank} if snap.bank is not None else {},
                                "picks": [
                                    {
                                        "element": pid,
                                        "position": idx,
                                        "is_captain": (pid == cap_id),
                                        "is_vice_captain": (pid == vc_id),
                                        "multiplier": 2 if (pid == cap_id) else (1 if idx <= 11 else 0),
                                    }
                                    for idx, pid in enumerate(ordered, start=1)
                                ],
                            }
                    except Exception:
                        pass
            return p_data, snap

        picks_data, conf_snap = _load_picks_for_gw(confirmed_gw)
        if not picks_data or "picks" not in picks_data or len(picks_data["picks"]) != 15:
            return {
                "success": False,
                "status": "PICKS_UNAVAILABLE",
                "message": f"Could not fetch 15 official picks for Entry {target_entry_id} in GW{confirmed_gw}."
            }

        # Post-Free Hit Squad Reversion:
        # If confirmed_gw used the Free Hit chip, the permanent squad entering confirmed_gw + 1
        # reverts to the most recent prior non-Free-Hit GW squad (and pre-Free-Hit bank).
        reverted_from_freehit_gw: Optional[int] = None
        effective_squad_gw = int(confirmed_gw)
        effective_picks_data = picks_data
        effective_snap = conf_snap
        confirmed_fh_pids_set: Optional[set] = None

        active_chip_confirmed = picks_data.get("active_chip") or (conf_snap.active_chip if conf_snap else None)
        if not self._is_freehit_chip(active_chip_confirmed):
            # Also check official history chips in case picks payload omitted active_chip
            chips_hist = history_svc.get_used_chips_history(target_entry_id)
            if int(confirmed_gw) in chips_hist.get("freehit", []):
                active_chip_confirmed = "freehit"

        if self._is_freehit_chip(active_chip_confirmed) and int(confirmed_gw) > 1:
            confirmed_fh_pids_set = {int(pk["element"]) for pk in picks_data["picks"]}
            for prev_gw in range(int(confirmed_gw) - 1, 0, -1):
                prev_picks, prev_snap = _load_picks_for_gw(prev_gw)
                if not prev_picks or "picks" not in prev_picks or len(prev_picks["picks"]) != 15:
                    continue
                prev_chip = prev_picks.get("active_chip") or (prev_snap.active_chip if prev_snap else None)
                if not self._is_freehit_chip(prev_chip):
                    effective_picks_data = prev_picks
                    effective_snap = prev_snap
                    effective_squad_gw = prev_gw
                    reverted_from_freehit_gw = int(confirmed_gw)
                    break

        confirmed_pids = [int(pk["element"]) for pk in sorted(effective_picks_data["picks"], key=lambda x: x.get("position", 1))]
        fin_state = history_svc.derive_financial_and_transfer_state(
            target_entry_id=target_entry_id,
            squad_player_ids=confirmed_pids
        )

        # When reverted from Free Hit, bank reverts to pre-Free Hit bank if available
        if reverted_from_freehit_gw is not None:
            pre_fh_eh = (effective_picks_data.get("entry_history") or {}) if isinstance(effective_picks_data, dict) else {}
            if pre_fh_eh.get("bank") is not None:
                effective_bank = int(pre_fh_eh["bank"])
            elif effective_snap is not None and effective_snap.bank is not None:
                effective_bank = int(effective_snap.bank)
            else:
                effective_bank = int(fin_state.get("last_deadline_bank", 0) or 0)
        else:
            if fin_state.get("last_deadline_bank") is not None:
                effective_bank = int(fin_state["last_deadline_bank"])
            elif effective_snap is not None and effective_snap.bank is not None:
                effective_bank = int(effective_snap.bank)
            else:
                effective_bank = 0
        raw_fts = fin_state.get("free_transfers")
        effective_fts = int(raw_fts) if raw_fts is not None else 1

        team_name = fin_state.get("team_name")
        manager_name = fin_state.get("manager_name")
        display_name = self._resolve_safe_squad_name(squad, target_entry_id, fin_state)

        # Transactionally lock parent UserSquad row before evaluating draft preservation or
        # replacing UserPick rows, maintaining consistent lock order across all write paths.
        try:
            squad = self._lock_user_squad(squad.id)
            self.db.expire(squad, ["picks"])

            # Check if squad was unlinked, linked to a different entry, empty, or contains duplicate player IDs
            entry_changed = (squad.fpl_entry_id != target_entry_id)
            unique_local_pids = {pk.player_id for pk in (squad.picks or [])}
            has_valid_picks = (len(squad.picks) == 15 and len(unique_local_pids) == 15)

            if not force_overwrite_draft and not entry_changed and has_valid_picks:
                # Check if current local picks match confirmed picks, match a prior GW's official snapshot,
                # or represent a true local draft for the upcoming GW
                sorted_local_picks = sorted(squad.picks, key=lambda x: x.position)
                current_pids = [int(pk.player_id) for pk in sorted_local_picks]
                current_cap = next((int(pk.player_id) for pk in sorted_local_picks if pk.is_captain), None)
                current_vc = next((int(pk.player_id) for pk in sorted_local_picks if pk.is_vice_captain), None)

                sorted_conf_picks = sorted(effective_picks_data["picks"], key=lambda x: x.get("position", 1))
                confirmed_cap = next((int(pk["element"]) for pk in sorted_conf_picks if pk.get("is_captain")), None)
                confirmed_vc = next((int(pk["element"]) for pk in sorted_conf_picks if pk.get("is_vice_captain")), None)

                matches_confirmed = (
                    current_pids == confirmed_pids
                    and current_cap == confirmed_cap
                    and current_vc == confirmed_vc
                )

                # If confirmed_gw was Free Hit and local picks are the expired temporary FH 15
                # (without an explicit draft marker), do NOT preserve it as a draft — revert it.
                is_expired_fh_squad = bool(
                    reverted_from_freehit_gw is not None
                    and confirmed_fh_pids_set is not None
                    and set(current_pids) == confirmed_fh_pids_set
                    and confirmed_fh_pids_set != set(confirmed_pids)
                    and not self._matches_explicit_local_draft(
                        target_entry_id=target_entry_id,
                        confirmed_gw=confirmed_gw,
                        current_pids=current_pids,
                        current_cap=current_cap,
                        current_vc=current_vc,
                    )
                )

                is_prev_gw_official = is_expired_fh_squad or self._is_stale_prior_gw_squad(
                    target_entry_id=target_entry_id,
                    confirmed_gw=effective_squad_gw,
                    confirmed_pids=confirmed_pids,
                    current_pids=current_pids,
                    current_cap=current_cap,
                    current_vc=current_vc,
                )

                is_draft = (not matches_confirmed) and (not is_prev_gw_official)
                if is_draft:
                    # Preserve local draft picks & lineup order unconditionally.
                    # Safely reconcile any completed prior-GW draft transfer stack against official FPL
                    # confirmed transfers before updating free transfers / bank.
                    reconcile_res = self._reconcile_draft_transfer_history(
                        squad=squad,
                        target_entry_id=target_entry_id,
                        confirmed_gw=int(confirmed_gw),
                        confirmed_pids=confirmed_pids,
                        effective_fts=effective_fts,
                        history_svc=history_svc,
                        reverted_from_freehit_gw=reverted_from_freehit_gw,
                    )
                    reconcile_status = reconcile_res["status"]
                    squad.name = display_name

                    if reconcile_status in ("NO_LOCAL_TRANSFERS", "RECONCILED_ALL"):
                        squad.free_transfers = effective_fts
                        if set(current_pids) == set(confirmed_pids):
                            squad.bank = effective_bank
                    elif reconcile_status == "RECONCILED_PARTIAL":
                        if reconcile_res.get("recomputed_free_transfers") is not None:
                            squad.free_transfers = int(reconcile_res["recomputed_free_transfers"])

                    if reconcile_status in ("RECONCILED_ALL", "RECONCILED_PARTIAL"):
                        new_official_baseline = {
                            "source": "confirmed_fpl",
                            "fpl_entry_id": int(target_entry_id),
                            "confirmed_gw": int(confirmed_gw),
                            "effective_squad_gw": int(effective_squad_gw),
                            "player_ids": list(confirmed_pids),
                            "captain_id": confirmed_cap,
                            "vice_captain_id": confirmed_vc,
                            "bank": int(effective_bank),
                            "free_transfers": int(effective_fts),
                        }
                        self._record_explicit_local_draft(
                            squad=squad,
                            ordered_pids=current_pids,
                            captain_id=current_cap,
                            vice_captain_id=current_vc,
                            confirmed_gw=int(confirmed_gw),
                            actionable_gw=int(season_state.next_actionable_gameweek),
                            baseline_official=new_official_baseline,
                            replace_baseline=True,
                        )

                    self.db.commit()
                    msg = (
                        "Local editable draft preserved; completed prior-GW draft transfers reconciled and free transfers updated."
                        if reconcile_status in ("RECONCILED_ALL", "RECONCILED_PARTIAL")
                        else (
                            f"Local editable draft preserved; transfer reconciliation deferred ({reconcile_res.get('conflict_reason')})."
                            if reconcile_status == "CONFLICT_PRESERVED"
                            else "Local editable draft preserved; bank/FTs and confirmed historical snapshots updated."
                        )
                    )
                    return {
                        "success": True,
                        "status": "PRESERVED_LOCAL_DRAFT",
                        "fpl_entry_id": target_entry_id,
                        "confirmed_gw": confirmed_gw,
                        "effective_squad_gw": effective_squad_gw,
                        "reverted_from_freehit_gw": reverted_from_freehit_gw,
                        "bank": squad.bank,
                        "free_transfers": squad.free_transfers,
                        "transfer_reconciliation": reconcile_res,
                        "message": msg,
                    }

            # Before overwriting picks with confirmed official squad (when not force-resetting a draft),
            # archive any verified prior-GW draft transfers so reconciliation history remains auditable.
            reconcile_res_confirmed = None
            if not force_overwrite_draft and not entry_changed:
                reconcile_res_confirmed = self._reconcile_draft_transfer_history(
                    squad=squad,
                    target_entry_id=target_entry_id,
                    confirmed_gw=int(confirmed_gw),
                    confirmed_pids=confirmed_pids,
                    effective_fts=effective_fts,
                    history_svc=history_svc,
                    reverted_from_freehit_gw=reverted_from_freehit_gw,
                )

            squad.fpl_entry_id = target_entry_id
            squad.name = display_name
            squad.bank = effective_bank
            squad.free_transfers = effective_fts
            squad.active_chip = None

            self.db.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
            self.db.expire(squad, ["picks"])

            for pk in sorted(effective_picks_data["picks"], key=lambda x: x.get("position", 1)):
                pos = pk.get("position", 1)
                is_cap = bool(pk.get("is_captain", False))
                is_vc = bool(pk.get("is_vice_captain", False))
                if pos <= 11:
                    mult = 2 if is_cap else 1
                else:
                    mult = 0

                user_pick = UserPick(
                    squad_id=squad.id,
                    player_id=pk["element"],
                    position=pos,
                    is_captain=is_cap,
                    is_vice_captain=is_vc,
                    multiplier=mult
                )
                self.db.add(user_pick)

            self._clear_explicit_local_draft()
            if reconcile_res_confirmed and reconcile_res_confirmed.get("status") == "RECONCILED_ALL":
                # Keep archived reconciled_transfers auditable while active stack is already empty
                pass
            else:
                self._clear_draft_transfer_history()
            self.db.commit()
        except Exception:
            logger.error(
                "Failed to synchronize confirmed FPL squad and clear draft metadata; rolling back transaction.",
                exc_info=True,
            )
            self.db.rollback()
            raise
        self.db.refresh(squad)
        return {
            "success": True,
            "status": "SYNCED_CONFIRMED_FPL",
            "fpl_entry_id": target_entry_id,
            "confirmed_gw": confirmed_gw,
            "effective_squad_gw": effective_squad_gw,
            "reverted_from_freehit_gw": reverted_from_freehit_gw,
            "team_name": team_name,
            "manager_name": manager_name,
            "bank": squad.bank,
            "free_transfers": squad.free_transfers,
            "current_market_value": fin_state.get("current_market_value"),
            "last_deadline_value": fin_state.get("last_deadline_value"),
            "selling_value": fin_state.get("selling_value")
        }

    @staticmethod
    def validate_starting_xi_formation(starter_players: List[Player]) -> None:
        """
        Validate that 11 starting players satisfy official FPL starting XI formation constraints:
        - Exactly 1 Goalkeeper (GKP)
        - Between 3 and 5 Defenders (DEF)
        - Between 2 and 5 Midfielders (MID)
        - Between 1 and 3 Forwards (FWD)
        Raises ValueError with an explicit explanation if any rule is violated.
        """
        if len(starter_players) != 11:
            raise ValueError("Starting XI must contain 11 unique player IDs.")
        counts = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        for p in starter_players:
            pos = str(getattr(p, "element_type", "") or "").upper()
            if pos in counts:
                counts[pos] += 1
        if counts["GKP"] != 1:
            raise ValueError("Invalid formation: Starting XI must have exactly 1 Goalkeeper.")
        if counts["DEF"] < 3:
            raise ValueError("Invalid formation: Starting XI must have at least 3 Defenders.")
        if counts["DEF"] > 5:
            raise ValueError("Invalid formation: Starting XI cannot have more than 5 Defenders.")
        if counts["MID"] < 2:
            raise ValueError("Invalid formation: Starting XI must have at least 2 Midfielders.")
        if counts["MID"] > 5:
            raise ValueError("Invalid formation: Starting XI cannot have more than 5 Midfielders.")
        if counts["FWD"] < 1:
            raise ValueError("Invalid formation: Starting XI must have at least 1 Forward.")
        if counts["FWD"] > 3:
            raise ValueError("Invalid formation: Starting XI cannot have more than 3 Forwards.")

    def update_user_squad(
        self,
        player_ids: List[int],
        bank: int = 0,
        free_transfers: int = 1,
        active_chip: Optional[str] = None,
        captain_id: Optional[int] = None,
        vice_captain_id: Optional[int] = None,
        starter_ids: Optional[List[int]] = None,
        validate_formation: bool = False,
        commit: bool = True,
    ) -> UserSquad:
        """
        Update persistent user squad (local editable draft for next actionable GW)
        with 15 player IDs, starters, captaincy, bank, and chips.
        Does NOT mutate any completed or live GameweekTeamSnapshot.
        """
        if len(player_ids) != 15:
            raise ValueError("User squad must contain exactly 15 player IDs.")
        norm_player_ids = [int(pid) for pid in player_ids]
        if len(set(norm_player_ids)) != 15:
            raise ValueError("User squad must contain 15 unique player IDs (duplicate player detected).")

        # Determine starter ordering if starter_ids specified
        ordered_ids = list(norm_player_ids)
        if starter_ids is not None:
            norm_starters = [int(pid) for pid in starter_ids]
            if len(norm_starters) != 11 or len(set(norm_starters)) != 11:
                raise ValueError("Starting XI must contain 11 unique player IDs.")
            if not set(norm_starters).issubset(set(norm_player_ids)):
                raise ValueError("All 11 starter_ids must belong to the 15-player squad.")
            starter_set = set(norm_starters)
            bench_ids = [pid for pid in norm_player_ids if pid not in starter_set]
            ordered_ids = list(norm_starters) + bench_ids

        squad = self._get_squad_raw()

        # Check whether this is a substitution within an existing squad whose starting XI is already a legal formation
        should_validate_formation = bool(validate_formation)
        if not should_validate_formation and starter_ids is not None and squad.picks and len(squad.picks) == 15:
            existing_pids = {int(pk.player_id) for pk in squad.picks}
            if existing_pids == set(norm_player_ids):
                existing_starters = [
                    pk.player for pk in sorted(squad.picks, key=lambda x: x.position)[:11] if pk.player is not None
                ]
                if len(existing_starters) == 11:
                    try:
                        self.validate_starting_xi_formation(existing_starters)
                        should_validate_formation = True
                    except ValueError:
                        should_validate_formation = False

        if should_validate_formation:
            players_by_id = {
                p.id: p for p in self.db.query(Player).filter(Player.id.in_(ordered_ids[:11])).all()
            }
            starter_objs = [players_by_id[pid] for pid in ordered_ids[:11] if pid in players_by_id]
            self.validate_starting_xi_formation(starter_objs)

        # Resolve planning-cycle gameweek metadata BEFORE opening the write transaction
        # so SeasonStateManager initialization and read queries do not run under a write lock.
        from backend.ingestion.season_state import SeasonStateManager

        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek
        actionable_gw = season_state.next_actionable_gameweek
        baseline_official = self._compute_official_baseline_signature(squad, confirmed_gw)

        starters_11 = ordered_ids[:11]
        cap_id_int = int(captain_id) if captain_id is not None else None
        vc_id_int = int(vice_captain_id) if vice_captain_id is not None else None

        # Ensure captain and vice-captain are valid distinct starters
        if not cap_id_int or cap_id_int not in starters_11:
            cap_id_int = vc_id_int if (vc_id_int and vc_id_int in starters_11) else (starters_11[0] if starters_11 else None)
        if not vc_id_int or vc_id_int not in starters_11 or vc_id_int == cap_id_int:
            vc_id_int = next((pid for pid in starters_11 if pid != cap_id_int), starters_11[1] if len(starters_11) > 1 else cap_id_int)

        captain_id = cap_id_int
        vice_captain_id = vc_id_int

        try:
            # Acquire row-level lock on parent UserSquad row BEFORE deleting/inserting UserPick rows
            # so concurrent PostgreSQL READ COMMITTED saves serialize cleanly and never duplicate picks.
            squad = self._lock_user_squad(squad.id)

            squad.bank = bank
            squad.free_transfers = free_transfers
            squad.active_chip = active_chip

            # Remove old picks
            self.db.query(UserPick).filter(UserPick.squad_id == squad.id).delete(synchronize_session="fetch")
            self.db.expire(squad, ["picks"])

            # Add new picks
            for idx, pid in enumerate(ordered_ids, start=1):
                is_cap = (pid == captain_id)
                is_vc = (pid == vice_captain_id)

                if idx <= 11:
                    mult = 3 if (is_cap and active_chip == "triplecaptain") else (2 if is_cap else 1)
                else:
                    mult = 0  # Bench

                pick = UserPick(
                    squad_id=squad.id,
                    player_id=pid,
                    position=idx,
                    is_captain=is_cap,
                    is_vice_captain=is_vc,
                    multiplier=mult
                )
                self.db.add(pick)

            self._record_explicit_local_draft(
                squad=squad,
                ordered_pids=ordered_ids,
                captain_id=captain_id,
                vice_captain_id=vice_captain_id,
                confirmed_gw=confirmed_gw,
                actionable_gw=actionable_gw,
                baseline_official=baseline_official,
            )

            if commit:
                self.db.commit()
            else:
                self.db.flush()
        except Exception:
            logger.error(
                "Failed to save user squad and explicit draft metadata; rolling back transaction.",
                exc_info=True,
            )
            self.db.rollback()
            raise
        if commit:
            self.db.refresh(squad)
        return squad

    def get_user_squad_dict(
        self,
        current_gw: Optional[int] = None,
        read_only: bool = False,
        allow_external_fetch: bool = True,
    ) -> Dict[str, Any]:
        """
        Format User Squad as a machine-readable dictionary with GW projections,
        confirmed FPL vs local draft distinction, distinct team value fields,
        and FPL AI Team Rating.
        When `read_only=True`, performs zero DB writes/deletes/inserts.
        """
        from backend.ingestion.season_state import SeasonStateManager
        from backend.services.fpl_history_service import FPLHistoryService

        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek
        actionable_gw = season_state.next_actionable_gameweek

        # For projections on UserSquad (My Team planning), evaluate on current_gw if explicitly passed,
        # otherwise use actionable_gw (e.g. GW8 when GW7 is live).
        proj_gw = current_gw if current_gw is not None else actionable_gw

        if read_only:
            squad = self.get_existing_user_squad()
            if squad is None:
                squad = UserSquad(
                    id=0,
                    name="My FPL Team",
                    bank=0,
                    free_transfers=1,
                    active_chip=None,
                )
            display_picks = self._resolve_display_picks_read_only(squad, confirmed_gw)
        else:
            squad = self.get_or_create_user_squad()
            self._ensure_valid_draft_from_confirmed_snapshot(squad, confirmed_gw)
            display_picks = sorted(squad.picks, key=lambda x: x.position)
        history_svc = FPLHistoryService(
            self.db,
            allow_external_fetch=allow_external_fetch,
            read_only=read_only,
        )

        # Compute financial & transfer state if linked to any FPL entry
        squad_pids = [pk.player_id for pk in display_picks]
        fin_state = None
        if squad.fpl_entry_id is not None:
            fin_state = history_svc.derive_financial_and_transfer_state(
                target_entry_id=squad.fpl_entry_id,
                squad_player_ids=squad_pids
            )

        per_player_pricing = fin_state.get("per_player_pricing", {}) if fin_state else {}

        picks_list = []
        current_market_value = 0
        starting_xi_base_xp = 0.0
        captain_bonus_xp = 0.0
        starting_xi_xp = 0.0
        bench_xp = 0.0

        for pick in display_picks:
            p = pick.player
            if not p:
                continue
            current_market_value += p.now_cost

            proj = self.db.query(PlayerProjection).filter(
                PlayerProjection.player_id == p.id,
                PlayerProjection.gameweek_id == proj_gw,
                PlayerProjection.source == "internal"
            ).first()

            gw_xp = round(proj.expected_points, 2) if proj else 0.0
            is_starter = (pick.position <= 11) or (pick.multiplier > 0)

            if is_starter:
                eff_mult = pick.multiplier if pick.multiplier > 0 else 1
                starting_xi_base_xp += gw_xp
                captain_bonus_xp += gw_xp * max(0, eff_mult - 1)
                starting_xi_xp += gw_xp * eff_mult
            else:
                bench_xp += gw_xp

            p_pricing = per_player_pricing.get(p.id, {})
            buy_price = p_pricing.get("purchase_price", p.now_cost)
            sell_price = p_pricing.get("selling_price", p.now_cost)

            picks_list.append({
                "id": p.id,
                "web_name": p.web_name,
                "element_type": p.element_type,
                "position": p.element_type,
                "team_id": p.team_id,
                "team_name": p.team.short_name if p.team else "",
                "now_cost": p.now_cost,
                "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                "purchase_price": buy_price,
                "purchase_price_str": f"£{buy_price / 10.0:.1f}m",
                "selling_price": sell_price,
                "selling_price_str": f"£{sell_price / 10.0:.1f}m",
                "status": p.status,
                "chance_of_playing": p.chance_of_playing_next_round,
                "gw_xp": gw_xp,
                "total_xp": gw_xp,
                "expected_points_gw": gw_xp,
                "gw0_xp": gw_xp,
                "position_order": pick.position,
                "is_starter": is_starter,
                "is_captain": pick.is_captain,
                "is_vice_captain": pick.is_vice_captain,
                "multiplier": pick.multiplier
            })

        # Determine Confirmed FPL Squad vs Local Editable Draft status strictly isolated by squad.fpl_entry_id.
        # If confirmed_gw was a Free Hit, compare against the reverted permanent pre-Free Hit snapshot.
        confirmed_snap, reverted_from_freehit_gw = self._resolve_effective_confirmed_snapshot(
            entry_id=squad.fpl_entry_id,
            confirmed_gw=confirmed_gw,
        )

        is_local_draft = False
        draft_changes = {
            "transfers_in": [],
            "transfers_out": [],
            "lineup_changed": False,
            "captain_changed": False
        }

        from backend.demo import get_public_snapshot_metadata
        pub_meta = get_public_snapshot_metadata(self.db)

        draft_history = self._load_draft_transfer_history()
        draft_transfers_list = draft_history.get("transfers", [])
        draft_hit_pts_val = int(draft_history.get("cumulative_hit_pts", 0))
        can_undo_transfer_val = len(draft_history.get("stack", [])) > 0
        finances_changed = False
        chip_changed = bool(squad.active_chip and str(squad.active_chip).strip().lower() not in ("none", ""))

        if pub_meta and squad.fpl_entry_id is None:
            ref = pub_meta.get("reference_squad") or {}
            ref_pids = [int(pid) for pid in ref.get("player_ids", [])]
            if len(ref_pids) == 15 and len(picks_list) == 15:
                ref_set = set(ref_pids)
                curr_order = [int(cp["id"]) for cp in sorted(picks_list, key=lambda x: x.get("position_order", 1))]
                curr_set = set(curr_order)
                players_lookup = {p.id: p.web_name for p in self.db.query(Player).filter(Player.id.in_(ref_set | curr_set)).all()}
                if ref_set != curr_set:
                    is_local_draft = True
                    draft_changes["transfers_in"] = [players_lookup.get(pid, str(pid)) for pid in curr_order if pid not in ref_set]
                    draft_changes["transfers_out"] = [players_lookup.get(pid, str(pid)) for pid in ref_pids if pid not in curr_set]
                if curr_order != ref_pids:
                    is_local_draft = True
                    draft_changes["lineup_changed"] = True
                curr_cap = next((int(cp["id"]) for cp in picks_list if cp.get("is_captain")), None)
                curr_vc = next((int(cp["id"]) for cp in picks_list if cp.get("is_vice_captain")), None)
                if curr_cap != int(ref.get("captain_id") or 0) or curr_vc != int(ref.get("vice_captain_id") or 0):
                    is_local_draft = True
                    draft_changes["captain_changed"] = True
                ref_bank = int(ref.get("bank", 0) or 0)
                ref_fts = int(ref.get("free_transfers", 2) if ref.get("free_transfers") is not None else 2)
                if int(squad.bank or 0) != ref_bank or int(squad.free_transfers if squad.free_transfers is not None else 0) != ref_fts:
                    is_local_draft = True
                    finances_changed = True
                if chip_changed:
                    is_local_draft = True
        elif confirmed_snap and confirmed_snap.picks_json and confirmed_snap.fpl_entry_id == squad.fpl_entry_id:
            try:
                conf_picks = json.loads(confirmed_snap.picks_json)
                if len(conf_picks) == 15 and len(picks_list) == 15:
                    conf_pids_set = {cp["id"] for cp in conf_picks}
                    curr_pids_set = {cp["id"] for cp in picks_list}
                    if conf_pids_set != curr_pids_set:
                        is_local_draft = True
                        draft_changes["transfers_in"] = [
                            cp["web_name"] for cp in picks_list if cp["id"] not in conf_pids_set
                        ]
                        draft_changes["transfers_out"] = [
                            cp["web_name"] for cp in conf_picks if cp["id"] not in curr_pids_set
                        ]
                    conf_order = [cp["id"] for cp in sorted(conf_picks, key=lambda x: x.get("position_order", 1))]
                    curr_order = [cp["id"] for cp in sorted(picks_list, key=lambda x: x.get("position_order", 1))]
                    if conf_order != curr_order:
                        is_local_draft = True
                        draft_changes["lineup_changed"] = True
                    conf_cap = next((cp["id"] for cp in conf_picks if cp.get("is_captain")), None)
                    curr_cap = next((cp["id"] for cp in picks_list if cp.get("is_captain")), None)
                    conf_vc = next((cp["id"] for cp in conf_picks if cp.get("is_vice_captain")), None)
                    curr_vc = next((cp["id"] for cp in picks_list if cp.get("is_vice_captain")), None)
                    if conf_cap != curr_cap or conf_vc != curr_vc:
                        is_local_draft = True
                        draft_changes["captain_changed"] = True
                    if chip_changed:
                        is_local_draft = True
                    if draft_transfers_list or draft_hit_pts_val > 0:
                        is_local_draft = True
                        finances_changed = True
            except Exception:
                pass
        elif not squad.fpl_entry_id:
            is_local_draft = True

        # Detect whether the official/reference squad has changed since this local draft was created
        current_official_baseline = self._compute_official_baseline_signature(squad, confirmed_gw, fin_state=fin_state)
        explicit_draft_payload = self._load_explicit_local_draft_payload()
        stored_baseline = (
            explicit_draft_payload.get("baseline_official")
            if isinstance(explicit_draft_payload, dict) and isinstance(explicit_draft_payload.get("baseline_official"), dict)
            else None
        )
        draft_based_on_older_official = False
        draft_stale_warning = None
        draft_baseline_confirmed_gw = stored_baseline.get("confirmed_gw") if stored_baseline else None
        latest_official_confirmed_gw = current_official_baseline.get("confirmed_gw") if current_official_baseline else confirmed_gw

        if (is_local_draft or can_undo_transfer_val) and current_official_baseline and stored_baseline:
            # Compare authoritative official fields (ignoring None free_transfers if unpopulated in baseline)
            def _baseline_changed(old_b: Dict[str, Any], new_b: Dict[str, Any]) -> bool:
                for key in ("confirmed_gw", "player_ids", "captain_id", "vice_captain_id", "bank"):
                    if old_b.get(key) != new_b.get(key):
                        return True
                if old_b.get("free_transfers") is not None and new_b.get("free_transfers") is not None:
                    if old_b.get("free_transfers") != new_b.get("free_transfers"):
                        return True
                return False

            if _baseline_changed(stored_baseline, current_official_baseline):
                draft_based_on_older_official = True
                draft_stale_warning = "Your official FPL squad has changed since this draft was created."

        transfers_change_cnt = max(len(draft_transfers_list), len(draft_changes["transfers_in"]))
        extra_change_cnt = (
            (1 if (draft_changes["lineup_changed"] and transfers_change_cnt == 0) else 0)
            + (1 if draft_changes["captain_changed"] else 0)
            + (1 if chip_changed else 0)
            + (1 if (finances_changed and transfers_change_cnt == 0) else 0)
        )
        total_changes_count = transfers_change_cnt + extra_change_cnt
        if is_local_draft and total_changes_count == 0:
            total_changes_count = 1
        draft_change_summary = {
            "transfers_made_count": len(draft_transfers_list),
            "roster_diff_count": len(draft_changes["transfers_in"]),
            "transfers_in": list(draft_changes["transfers_in"]),
            "transfers_out": list(draft_changes["transfers_out"]),
            "lineup_changed": bool(draft_changes["lineup_changed"]),
            "captain_changed": bool(draft_changes["captain_changed"]),
            "finances_changed": bool(finances_changed),
            "chip_changed": bool(chip_changed),
            "draft_hit_pts": draft_hit_pts_val,
            "total_changes_count": total_changes_count,
        }

        squad_source_status = "LOCAL_DRAFT" if is_local_draft else "CONFIRMED_FPL"
        if is_local_draft:
            squad_source_label = f"LOCAL EDITABLE DRAFT (GW{actionable_gw} PLANNING)"
        else:
            squad_source_label = f"CONFIRMED FPL SQUAD (GW{confirmed_gw} OFFICIAL)"

        # Attach additive current-GW fixture metadata for every squad player card
        from backend.services.fixture_display import enrich_player_picks_with_fixtures
        enrich_player_picks_with_fixtures(self.db, picks_list, proj_gw)

        # Calculate transparent FPL AI Team Rating (0-100)
        starters = [p for p in picks_list if p["is_starter"]]
        bench = [p for p in picks_list if not p["is_starter"]]

        starter_raw_sum = sum(p["gw_xp"] for p in starters)
        bench_raw_sum = sum(p["gw_xp"] for p in bench)
        captain_p = next((p for p in starters if p["is_captain"]), None)
        captain_raw_xp = captain_p["gw_xp"] if captain_p else (max((p["gw_xp"] for p in starters), default=0.0))

        xi_score = min(100.0, (starter_raw_sum / 55.0) * 100.0) if len(starters) == 11 else 0.0
        bench_score = min(100.0, (bench_raw_sum / 10.0) * 100.0) if len(bench) == 4 else 0.0
        avail_starters = sum(1 for p in starters if p["status"] == "a" or p["chance_of_playing"] in (None, 100))
        avail_score = (avail_starters / 11.0) * 100.0 if len(starters) == 11 else 0.0
        max_xp_starter = max((p["gw_xp"] for p in starters), default=1.0)
        captain_score = min(100.0, (captain_raw_xp / max(1.0, max_xp_starter)) * 100.0) if starters else 0.0
        fixture_score = min(100.0, (starter_raw_sum / 50.0) * 90.0) if starters else 0.0

        overall_rating = round(
            0.40 * xi_score + 0.15 * bench_score + 0.20 * fixture_score + 0.15 * captain_score + 0.10 * avail_score, 1
        ) if len(picks_list) == 15 else 0.0

        team_rating_breakdown = {
            "overall": overall_rating,
            "starting_xi": round(xi_score, 1),
            "bench": round(bench_score, 1),
            "fixtures": round(fixture_score, 1),
            "captaincy": round(captain_score, 1),
            "availability": round(avail_score, 1)
        }

        cap_obj = next((p for p in starters if p["is_captain"]), None)
        vc_obj = next((p for p in starters if p["is_vice_captain"]), None)

        used_chips_map = history_svc.get_used_chips_map(squad.fpl_entry_id)

        last_deadline_value = (
            fin_state.get("last_deadline_value")
            if fin_state
            else (confirmed_snap.team_value if (confirmed_snap and confirmed_snap.team_value) else current_market_value)
        )
        selling_value = (
            fin_state.get("selling_value")
            if fin_state
            else sum(p.get("selling_price", p["now_cost"]) for p in picks_list)
        )

        safe_squad_name = self._resolve_safe_squad_name(squad, squad.fpl_entry_id, fin_state)
        resolved_manager_name = (
            pub_meta.get("manager_name")
            if (pub_meta and squad.fpl_entry_id is None)
            else (fin_state.get("manager_name") if fin_state else None)
        )
        resolved_team_name = (
            pub_meta.get("team_name")
            if (pub_meta and squad.fpl_entry_id is None)
            else (
                fin_state.get("team_name")
                if (fin_state and fin_state.get("team_name"))
                else (safe_squad_name if squad.fpl_entry_id is None else None)
            )
        )

        return {
            "squad_id": squad.id,
            "squad_kind": "EDITABLE_DRAFT",
            "squad_kind_label": f"EDITABLE PLANNING DRAFT (GW{actionable_gw})",
            "is_read_only": False,
            "is_editable_draft": True,
            "demo_kind": "public_snapshot" if pub_meta else None,
            "fpl_entry_id": squad.fpl_entry_id,
            "name": resolved_team_name or safe_squad_name,
            "manager_name": resolved_manager_name,
            "team_name": resolved_team_name,
            "is_configured": len(squad.picks) == 15,
            "confirmed_gw": confirmed_gw,
            "target_gw": actionable_gw,
            "projection_gw": proj_gw,
            "is_local_draft": is_local_draft,
            "matches_actual_fpl_squad": not is_local_draft,
            "squad_source_status": squad_source_status,
            "squad_source_label": squad_source_label,
            "draft_changes": draft_changes,
            # Three distinct team value fields with clear meanings
            "current_market_value": current_market_value,
            "current_market_value_str": f"£{current_market_value / 10.0:.1f}m",
            "last_deadline_value": last_deadline_value,
            "last_deadline_value_str": f"£{last_deadline_value / 10.0:.1f}m",
            "selling_value": selling_value,
            "selling_value_str": f"£{selling_value / 10.0:.1f}m",
            # Legacy total_cost field preserved for compatibility (equals current_market_value)
            "total_cost": current_market_value,
            "total_cost_str": f"£{current_market_value / 10.0:.1f}m",
            "bank": squad.bank,
            "bank_str": f"£{squad.bank / 10.0:.1f}m",
            "free_transfers": squad.free_transfers,
            "free_transfers_source": fin_state.get("free_transfers_source", "LOCAL") if fin_state else "LOCAL",
            "free_transfers_confidence": fin_state.get("free_transfers_confidence", "LOCAL") if fin_state else "LOCAL",
            "free_transfers_note": fin_state.get("free_transfers_note", "") if fin_state else "",
            "active_chip": squad.active_chip,
            "used_chips_map": used_chips_map,
            "starting_xi_base_xp": round(starting_xi_base_xp, 2),
            "captain_bonus_xp": round(captain_bonus_xp, 2),
            "total_projected_xp": round(starting_xi_xp, 2),
            "starting_xi_xp": round(starting_xi_xp, 2),
            "bench_xp": round(bench_xp, 2),
            "squad_total_xp": round(starting_xi_xp + bench_xp, 2),
            "team_rating": overall_rating,
            "team_rating_breakdown": team_rating_breakdown,
            "starting_11": starters,
            "bench": bench,
            "captain": cap_obj,
            "vice_captain": vc_obj,
            "captain_id": cap_obj["id"] if cap_obj else None,
            "vice_captain_id": vc_obj["id"] if vc_obj else None,
            "draft_transfer_hit_pts": draft_hit_pts_val,
            "draft_transfers_made_count": len(draft_transfers_list),
            "can_undo_draft_transfer": can_undo_transfer_val,
            "last_draft_transfer": (draft_transfers_list or [None])[-1],
            "draft_based_on_older_official": draft_based_on_older_official,
            "draft_stale_warning": draft_stale_warning,
            "draft_baseline_confirmed_gw": draft_baseline_confirmed_gw,
            "latest_official_confirmed_gw": latest_official_confirmed_gw,
            "draft_change_summary": draft_change_summary,
            "reconciled_draft_transfers": draft_history.get("reconciled_transfers", []),
            "draft_transfer_reconciliation": draft_history.get("reconciliation_audit"),
            "picks": picks_list
        }

    def reset_draft_to_latest_official(self, entry_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Atomically reset the local Editable Draft to the latest official confirmed FPL squad
        (or public demo reference squad), restoring all 15 picks, formation, captain/VC,
        official bank balance, official free transfers, clearing draft chips, clearing
        local draft transfer history/hits/undo state, and clearing stale-draft status.
        Never modifies Actual Squad snapshots or submits anything to FPL.
        """
        from backend.ingestion.current_state import CurrentGameStateManager

        sync_res = self.sync_from_confirmed_fpl(entry_id=entry_id, force_overwrite_draft=True)
        if not sync_res.get("success"):
            raise ValueError(sync_res.get("message", "Could not reset draft to latest official squad."))
        gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
        return self.get_user_squad_dict(current_gw=gw)

    def preview_draft_transfer(self, player_out_id: int, player_in_id: int) -> Dict[str, Any]:
        """
        Preview a single player transfer on the local Editable Draft using the authoritative
        DecisionStateEngine (real FPL selling prices, bank, FTs, transfer hit pts, club limit,
        duplicate prevention, positional compatibility, and 15-player squad integrity).
        Never mutates the DB, Actual Squad, or official FPL account.
        """
        from backend.decision.decision_engine import ActionType, DecisionAction, DecisionStateEngine
        from backend.services.fixture_display import enrich_player_picks_with_fixtures

        engine = DecisionStateEngine(self.db)
        base_state = engine.build_decision_state(use_draft=True)
        action = DecisionAction(
            action_type=ActionType.TRANSFER,
            player_out_id=int(player_out_id),
            player_in_id=int(player_in_id),
            description=f"Local draft transfer {player_out_id} -> {player_in_id}",
        )
        hyp = engine.evaluate_hypothetical_action(base_state, action)

        p_out = self.db.query(Player).filter(Player.id == int(player_out_id)).first()
        p_in = self.db.query(Player).filter(Player.id == int(player_in_id)).first()
        target_gw = base_state.target_gameweek

        def _build_player_summary(player_obj: Optional[Player], is_outgoing: bool) -> Optional[Dict[str, Any]]:
            if not player_obj:
                return None
            proj = self.db.query(PlayerProjection).filter(
                PlayerProjection.player_id == player_obj.id,
                PlayerProjection.gameweek_id == target_gw,
                PlayerProjection.source == "internal",
            ).first()
            gw_xp = round(float(proj.expected_points or 0.0), 2) if proj else 0.0
            sell_px = (
                int(base_state.selling_prices.get(player_obj.id, player_obj.now_cost))
                if is_outgoing
                else int(player_obj.now_cost or 0)
            )
            summary = {
                "id": player_obj.id,
                "web_name": player_obj.web_name,
                "position": player_obj.element_type,
                "element_type": player_obj.element_type,
                "team_id": player_obj.team_id,
                "team_name": player_obj.team.short_name if player_obj.team else "",
                "now_cost": int(player_obj.now_cost or 0),
                "now_cost_str": f"£{int(player_obj.now_cost or 0) / 10.0:.1f}m",
                "selling_price": sell_px,
                "selling_price_str": f"£{sell_px / 10.0:.1f}m",
                "gw_xp": gw_xp,
            }
            enrich_player_picks_with_fixtures(self.db, [summary], target_gw)
            return summary

        history = self._load_draft_transfer_history()
        prior_hits = int(history.get("cumulative_hit_pts", 0))
        this_hit = int(hyp.transfer_cost_pts) if hyp.is_legal else 0

        return {
            "is_legal": bool(hyp.is_legal),
            "legality_reason": hyp.legality_reason,
            "target_gw": target_gw,
            "player_out": _build_player_summary(p_out, is_outgoing=True),
            "player_in": _build_player_summary(p_in, is_outgoing=False),
            "current_bank": int(base_state.bank),
            "current_bank_str": f"£{int(base_state.bank) / 10.0:.1f}m",
            "resulting_bank": int(hyp.resulting_bank),
            "resulting_bank_str": f"£{int(hyp.resulting_bank) / 10.0:.1f}m",
            "current_free_transfers": int(base_state.free_transfers),
            "resulting_free_transfers": int(hyp.resulting_free_transfers),
            "transfer_cost_pts": this_hit,
            "prior_draft_hit_pts": prior_hits,
            "cumulative_draft_hit_pts": prior_hits + this_hit,
            "active_chip": base_state.active_chip,
            "resulting_squad_count": len(hyp.resulting_squad_ids),
            "resulting_squad_ids": list(hyp.resulting_squad_ids),
            "resulting_starter_ids": list(hyp.resulting_starter_ids),
            "resulting_captain_id": hyp.resulting_captain_id,
            "resulting_vice_captain_id": hyp.resulting_vice_captain_id,
        }

    def apply_draft_transfer(self, player_out_id: int, player_in_id: int) -> Dict[str, Any]:
        """
        Validate and apply a single transfer to the local Editable Draft only, pushing the prior
        draft snapshot onto the undo stack so the action is cleanly reversible without affecting
        the immutable Actual Squad or official FPL snapshots.
        """
        preview = self.preview_draft_transfer(player_out_id=player_out_id, player_in_id=player_in_id)
        if not preview["is_legal"]:
            raise ValueError(preview["legality_reason"])

        squad = self.get_or_create_user_squad()
        sorted_picks = sorted(squad.picks, key=lambda x: x.position)
        prior_player_ids = [int(pk.player_id) for pk in sorted_picks]
        prior_starter_ids = [int(pk.player_id) for pk in sorted_picks if pk.position <= 11 or pk.multiplier > 0][:11]
        prior_cap = next((int(pk.player_id) for pk in sorted_picks if pk.is_captain), prior_starter_ids[0] if prior_starter_ids else None)
        prior_vc = next((int(pk.player_id) for pk in sorted_picks if pk.is_vice_captain), prior_starter_ids[1] if len(prior_starter_ids) > 1 else None)

        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        tx_target_gw = int(s_state.next_actionable_gameweek)
        tx_baseline_gw = int(s_state.active_gameweek or s_state.last_completed_gameweek or 0) or None

        history = self._load_draft_transfer_history()
        prior_snapshot = {
            "player_ids": prior_player_ids,
            "starter_ids": prior_starter_ids,
            "captain_id": prior_cap,
            "vice_captain_id": prior_vc,
            "bank": int(preview["current_bank"]),
            "free_transfers": int(preview["current_free_transfers"]),
            "active_chip": squad.active_chip,
            "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0)),
            "target_gw": tx_target_gw,
        }

        try:
            self.update_user_squad(
                player_ids=preview["resulting_squad_ids"],
                bank=int(preview["resulting_bank"]),
                free_transfers=int(preview["resulting_free_transfers"]),
                active_chip=squad.active_chip,
                captain_id=preview["resulting_captain_id"],
                vice_captain_id=preview["resulting_vice_captain_id"],
                starter_ids=preview["resulting_starter_ids"],
                validate_formation=True,
                commit=False,
            )

            p_out = preview["player_out"] or {}
            p_in = preview["player_in"] or {}
            transfer_record = {
                "player_out_id": int(player_out_id),
                "player_out_name": p_out.get("web_name", str(player_out_id)),
                "selling_price": p_out.get("selling_price"),
                "selling_price_str": p_out.get("selling_price_str"),
                "player_in_id": int(player_in_id),
                "player_in_name": p_in.get("web_name", str(player_in_id)),
                "buying_price": p_in.get("now_cost"),
                "buying_price_str": p_in.get("now_cost_str"),
                "transfer_cost_pts": int(preview["transfer_cost_pts"]),
                "target_gw": tx_target_gw,
                "baseline_confirmed_gw": tx_baseline_gw,
                "status": "PENDING",
            }
            new_stack = list(history.get("stack", []))[-19:] + [prior_snapshot]
            new_transfers = list(history.get("transfers", []))[-19:] + [transfer_record]
            self._save_draft_transfer_history({
                "stack": new_stack,
                "cumulative_hit_pts": int(preview["cumulative_draft_hit_pts"]),
                "transfers": new_transfers,
            })
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        from backend.ingestion.current_state import CurrentGameStateManager
        gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
        result = self.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)
        result["applied_transfer"] = transfer_record
        return result

    def apply_draft_transfer_plan(
        self,
        transfers: List[Dict[str, int]],
        starter_ids: Optional[List[int]] = None,
        captain_id: Optional[int] = None,
        vice_captain_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Atomically validate and apply a multi-transfer plan (0..K transfers) to the local
        Editable Draft ONLY, enforcing exact FPL selling-price pooled budgets, 2/5/5/3
        composition, max 3/club, FT/hit accounting, and single-step undo reversibility.
        Never modifies Actual Squad or historical GameweekTeamSnapshot records.
        """
        from backend.decision.decision_engine import DecisionStateEngine
        from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
        from backend.ingestion.current_state import CurrentGameStateManager

        squad = self.get_or_create_user_squad()
        sorted_picks = sorted(squad.picks, key=lambda x: x.position)
        prior_player_ids = [int(pk.player_id) for pk in sorted_picks]
        prior_starter_ids = [int(pk.player_id) for pk in sorted_picks if pk.position <= 11 or pk.multiplier > 0][:11]
        prior_cap = next((int(pk.player_id) for pk in sorted_picks if pk.is_captain), prior_starter_ids[0] if prior_starter_ids else None)
        prior_vc = next((int(pk.player_id) for pk in sorted_picks if pk.is_vice_captain), prior_starter_ids[1] if len(prior_starter_ids) > 1 else None)

        d_state = DecisionStateEngine(self.db, read_only=True, allow_external_fetch=False).build_decision_state(
            fpl_entry_id=squad.fpl_entry_id,
            use_draft=True,
        )
        current_ids = list(d_state.current_squad_ids)
        if len(current_ids) != settings.SQUAD_SIZE:
            raise ValueError(f"Current Editable Draft must contain {settings.SQUAD_SIZE} players.")

        # 0-transfer Roll plan: optionally update lineup/captaincy if explicitly provided, else no-op
        if not transfers:
            gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
            res = self.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)
            res["applied_plan"] = {"num_transfers": 0, "transfer_cost_pts": 0, "transfers": []}
            return res

        out_ids = [int(t["player_out_id"]) for t in transfers]
        in_ids = [int(t["player_in_id"]) for t in transfers]
        if len(set(out_ids)) != len(out_ids):
            raise ValueError("Duplicate player_out_id in transfer plan.")
        if len(set(in_ids)) != len(in_ids):
            raise ValueError("Duplicate player_in_id in transfer plan.")
        if set(out_ids) & set(in_ids):
            raise ValueError("A player cannot be both transferred out and transferred in within the same plan.")

        current_set = set(current_ids)
        for oid in out_ids:
            if oid not in current_set:
                raise ValueError(f"Player OUT ID {oid} is not owned in current Editable Draft.")
        for iid in in_ids:
            if iid in current_set:
                raise ValueError(f"Player IN ID {iid} is already owned in current Editable Draft.")

        out_to_in = dict(zip(out_ids, in_ids))
        resulting_squad_ids = [out_to_in.get(pid, pid) for pid in current_ids]
        if len(resulting_squad_ids) != settings.SQUAD_SIZE or len(set(resulting_squad_ids)) != settings.SQUAD_SIZE:
            raise ValueError("Resulting squad must contain 15 unique players.")

        all_involved = list(set(current_ids) | set(in_ids))
        players_map = {int(p.id): p for p in self.db.query(Player).filter(Player.id.in_(all_involved)).all()}
        for pid in set(out_ids) | set(in_ids):
            if pid not in players_map:
                raise ValueError(f"Player ID {pid} not found in database.")

        # Position quota check (2 GKP, 5 DEF, 5 MID, 3 FWD)
        pos_counts: Dict[str, int] = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        team_counts: Dict[int, int] = {}
        for pid in resulting_squad_ids:
            p_obj = players_map[pid]
            pos_counts[str(p_obj.element_type)] = pos_counts.get(str(p_obj.element_type), 0) + 1
            team_counts[int(p_obj.team_id)] = team_counts.get(int(p_obj.team_id), 0) + 1
        expected_quotas = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
        if pos_counts != expected_quotas:
            raise ValueError(f"Invalid squad composition after transfer plan: {pos_counts} (expected {expected_quotas}).")
        for tid, cnt in team_counts.items():
            if cnt > settings.MAX_PLAYERS_PER_TEAM:
                raise ValueError(f"Club limit exceeded: team {tid} has {cnt} players (max {settings.MAX_PLAYERS_PER_TEAM}).")

        # Joint selling-price budget validation
        selling_prices = d_state.selling_prices or {}
        freed_sell = sum(int(selling_prices.get(oid, players_map[oid].now_cost)) for oid in out_ids)
        spent_buy = sum(int(players_map[iid].now_cost or 0) for iid in in_ids)
        resulting_bank = int(d_state.bank) + freed_sell - spent_buy
        if resulting_bank < 0:
            raise ValueError(
                f"Insufficient funds for transfer plan: requires £{spent_buy/10:.1f}m, "
                f"available £{(int(d_state.bank) + freed_sell)/10:.1f}m "
                f"(bank £{int(d_state.bank)/10:.1f}m + selling prices £{freed_sell/10:.1f}m)."
            )

        k = len(transfers)
        hit_pts = RollVsTransferEvaluator.compute_transfer_hit_cost(
            num_transfers=k,
            free_transfers=int(d_state.free_transfers),
            active_chip=squad.active_chip,
        )
        resulting_fts = RollVsTransferEvaluator.compute_resulting_free_transfers(
            num_transfers=k,
            free_transfers=int(d_state.free_transfers),
            active_chip=squad.active_chip,
            roll_next_gw=False,
        )

        # Resolve resulting starters, captain, and vice-captain cleanly
        res_set = set(resulting_squad_ids)
        if starter_ids and len(starter_ids) == 11 and set(int(x) for x in starter_ids).issubset(res_set):
            res_starters = [int(x) for x in starter_ids]
        else:
            res_starters = [out_to_in.get(pid, pid) for pid in prior_starter_ids]

        res_cap = int(captain_id) if (captain_id is not None and int(captain_id) in set(res_starters)) else out_to_in.get(prior_cap, prior_cap)
        if res_cap not in set(res_starters):
            res_cap = res_starters[0]
        res_vc = int(vice_captain_id) if (vice_captain_id is not None and int(vice_captain_id) in set(res_starters) and int(vice_captain_id) != res_cap) else out_to_in.get(prior_vc, prior_vc)
        if res_vc not in set(res_starters) or res_vc == res_cap:
            res_vc = next((pid for pid in res_starters if pid != res_cap), res_starters[0])

        from backend.ingestion.season_state import SeasonStateManager
        s_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        tx_target_gw = int(s_state.next_actionable_gameweek)
        tx_baseline_gw = int(s_state.active_gameweek or s_state.last_completed_gameweek or 0) or None

        history = self._load_draft_transfer_history()
        prior_snapshot = {
            "player_ids": prior_player_ids,
            "starter_ids": prior_starter_ids,
            "captain_id": prior_cap,
            "vice_captain_id": prior_vc,
            "bank": int(d_state.bank),
            "free_transfers": int(d_state.free_transfers),
            "active_chip": squad.active_chip,
            "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0)),
            "target_gw": tx_target_gw,
        }

        plan_transfer_records = []
        for idx, (oid, iid) in enumerate(zip(out_ids, in_ids)):
            p_out = players_map[oid]
            p_in = players_map[iid]
            sp = int(selling_prices.get(oid, p_out.now_cost))
            bp = int(p_in.now_cost or 0)
            plan_transfer_records.append(
                {
                    "player_out_id": oid,
                    "player_out_name": p_out.web_name,
                    "selling_price": sp,
                    "selling_price_str": f"£{sp / 10.0:.1f}m",
                    "player_in_id": iid,
                    "player_in_name": p_in.web_name,
                    "buying_price": bp,
                    "buying_price_str": f"£{bp / 10.0:.1f}m",
                    "transfer_cost_pts": hit_pts if idx == len(out_ids) - 1 else 0,
                    "target_gw": tx_target_gw,
                    "baseline_confirmed_gw": tx_baseline_gw,
                    "status": "PENDING",
                }
            )

        try:
            self.update_user_squad(
                player_ids=resulting_squad_ids,
                bank=resulting_bank,
                free_transfers=resulting_fts,
                active_chip=squad.active_chip,
                captain_id=res_cap,
                vice_captain_id=res_vc,
                starter_ids=res_starters,
                validate_formation=True,
                commit=False,
            )
            new_stack = list(history.get("stack", []))[-19:] + [prior_snapshot]
            new_transfers = (list(history.get("transfers", [])) + plan_transfer_records)[-20:]
            self._save_draft_transfer_history(
                {
                    "stack": new_stack,
                    "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0)) + hit_pts,
                    "transfers": new_transfers,
                }
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
        result = self.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)
        result["applied_plan"] = {
            "num_transfers": k,
            "transfer_cost_pts": hit_pts,
            "resulting_bank": resulting_bank,
            "resulting_free_transfers": resulting_fts,
            "transfers": plan_transfer_records,
        }
        return result

    def apply_draft_lineup_recommendation(
        self,
        starter_ids: List[int],
        bench_ids: List[int],
        captain_id: int,
        vice_captain_id: int,
    ) -> Dict[str, Any]:
        """
        Product Development P2 — Atomically apply a validated Starting XI, Captain,
        Vice-Captain, and exact Bench Order to the local Editable Draft ONLY.

        Enforces:
          - Exact same 15 players as current Editable Draft (no transfers).
          - Legal FPL formation (1 GKP, 3-5 DEF, 2-5 MID, 1-3 FWD).
          - Legal bench (1 GKP in slot 12 + 3 outfield subs in slots 13-15).
          - Distinct captain and vice-captain, both among the 11 starters.
          - Single-step undo reversibility via the existing draft undo stack.
          - Actual Squad and GameweekTeamSnapshot records remain 100% untouched.
        """
        from backend.ingestion.current_state import CurrentGameStateManager

        squad = self.get_or_create_user_squad()
        sorted_picks = sorted(squad.picks, key=lambda x: x.position)
        prior_player_ids = [int(pk.player_id) for pk in sorted_picks]
        if len(prior_player_ids) != settings.SQUAD_SIZE:
            raise ValueError(f"Current Editable Draft must contain {settings.SQUAD_SIZE} players.")

        norm_starters = [int(x) for x in starter_ids]
        norm_bench = [int(x) for x in bench_ids]
        cap_int = int(captain_id)
        vc_int = int(vice_captain_id)

        if len(norm_starters) != 11 or len(set(norm_starters)) != 11:
            raise ValueError("Starting XI must contain exactly 11 unique players.")
        if len(norm_bench) != 4 or len(set(norm_bench)) != 4:
            raise ValueError("Bench must contain exactly 4 unique players.")
        if set(norm_starters) & set(norm_bench):
            raise ValueError("A player cannot appear in both Starting XI and Bench.")
        if set(norm_starters) | set(norm_bench) != set(prior_player_ids):
            raise ValueError("Lineup update must contain the exact same 15 players as the current Editable Draft.")
        if cap_int not in set(norm_starters):
            raise ValueError("Captain must be in the Starting XI.")
        if vc_int not in set(norm_starters):
            raise ValueError("Vice-Captain must be in the Starting XI.")
        if cap_int == vc_int:
            raise ValueError("Captain and Vice-Captain must be different players.")

        players_map = {int(p.id): p for p in self.db.query(Player).filter(Player.id.in_(prior_player_ids)).all()}
        starter_objs = [players_map[pid] for pid in norm_starters if pid in players_map]
        self.validate_starting_xi_formation(starter_objs)

        # Enforce FPL bench goalkeeper rule: bench GKP must occupy slot 12 (bench_ids[0])
        bench_gkps = [pid for pid in norm_bench if players_map[pid].element_type == "GKP"]
        if len(bench_gkps) != 1:
            raise ValueError("Bench must contain exactly 1 goalkeeper.")
        if norm_bench[0] != bench_gkps[0]:
            norm_bench = [bench_gkps[0]] + [pid for pid in norm_bench if pid != bench_gkps[0]]

        prior_starter_ids = [int(pk.player_id) for pk in sorted_picks if pk.position <= 11 or pk.multiplier > 0][:11]
        prior_cap = next((int(pk.player_id) for pk in sorted_picks if pk.is_captain), prior_starter_ids[0])
        prior_vc = next((int(pk.player_id) for pk in sorted_picks if pk.is_vice_captain), prior_starter_ids[1])

        history = self._load_draft_transfer_history()
        prior_snapshot = {
            "player_ids": prior_player_ids,
            "starter_ids": prior_starter_ids,
            "captain_id": prior_cap,
            "vice_captain_id": prior_vc,
            "bank": int(squad.bank or 0),
            "free_transfers": int(squad.free_transfers if squad.free_transfers is not None else 1),
            "active_chip": squad.active_chip,
            "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0)),
        }

        ordered_15 = norm_starters + norm_bench
        try:
            self.update_user_squad(
                player_ids=ordered_15,
                bank=int(squad.bank or 0),
                free_transfers=int(squad.free_transfers if squad.free_transfers is not None else 1),
                active_chip=squad.active_chip,
                captain_id=cap_int,
                vice_captain_id=vc_int,
                starter_ids=norm_starters,
                validate_formation=True,
                commit=False,
            )
            new_stack = list(history.get("stack", []))[-19:] + [prior_snapshot]
            self._save_draft_transfer_history(
                {
                    "stack": new_stack,
                    "cumulative_hit_pts": int(history.get("cumulative_hit_pts", 0)),
                    "transfers": list(history.get("transfers", [])),
                }
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
        result = self.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)
        result["applied_lineup"] = {
            "starter_ids": norm_starters,
            "bench_ids": norm_bench,
            "captain_id": cap_int,
            "vice_captain_id": vc_int,
        }
        return result

    def undo_last_draft_transfer(self) -> Dict[str, Any]:
        """
        Restore the local Editable Draft to the exact state prior to the most recent
        draft transfer without touching Actual Squad or official historical snapshots.
        Atomic single-transaction commit covering picks and transfer undo stack.
        """
        history = self._load_draft_transfer_history()
        stack = list(history.get("stack", []))
        transfers = list(history.get("transfers", []))
        if not stack:
            raise ValueError("No local draft transfer to undo.")

        prev = stack.pop()
        undone_transfer = transfers.pop() if transfers else None

        try:
            self.update_user_squad(
                player_ids=prev["player_ids"],
                bank=int(prev["bank"]),
                free_transfers=int(prev["free_transfers"]),
                active_chip=prev.get("active_chip"),
                captain_id=prev.get("captain_id"),
                vice_captain_id=prev.get("vice_captain_id"),
                starter_ids=prev.get("starter_ids"),
                validate_formation=True,
                commit=False,
            )

            if stack:
                self._save_draft_transfer_history({
                    "stack": stack,
                    "cumulative_hit_pts": int(prev.get("cumulative_hit_pts", 0)),
                    "transfers": transfers,
                })
            elif history.get("reconciled_transfers"):
                self._save_draft_transfer_history({
                    "stack": [],
                    "cumulative_hit_pts": 0,
                    "transfers": [],
                })
            else:
                self._clear_draft_transfer_history()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        from backend.ingestion.current_state import CurrentGameStateManager
        gw = CurrentGameStateManager(self.db).get_actionable_gameweek()
        result = self.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)
        result["undone_transfer"] = undone_transfer
        return result

    def get_official_confirmed_squad_dict(
        self,
        current_gw: Optional[int] = None,
        read_only: bool = False,
        allow_external_fetch: bool = True,
    ) -> Dict[str, Any]:
        """
        Return the immutable, read-only ACTUAL FPL SQUAD (latest confirmed official FPL snapshot, e.g. GW7)
        with next-actionable-GW projections for direct comparison against Editable Draft and Theoretical Optimal.
        Never reflects local draft edits in UserSquad.
        """
        from backend.ingestion.season_state import SeasonStateManager
        from backend.services.fpl_history_service import FPLHistoryService

        season_state = SeasonStateManager(self.db).get_season_state(auto_sync=False)
        confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek
        actionable_gw = season_state.next_actionable_gameweek
        proj_gw = current_gw if current_gw is not None else actionable_gw

        if read_only:
            squad = self.get_existing_user_squad()
            if squad is None:
                squad = UserSquad(
                    id=0,
                    name="My FPL Team",
                    bank=0,
                    free_transfers=1,
                    active_chip=None,
                )
        else:
            squad = self.get_or_create_user_squad()
            self._ensure_valid_draft_from_confirmed_snapshot(squad, confirmed_gw)
        history_svc = FPLHistoryService(
            self.db,
            allow_external_fetch=allow_external_fetch,
            read_only=read_only,
        )

        confirmed_snap, reverted_from_freehit_gw = self._resolve_effective_confirmed_snapshot(
            entry_id=squad.fpl_entry_id,
            confirmed_gw=confirmed_gw,
        )
        raw_confirmed_snap = None
        if reverted_from_freehit_gw is not None:
            raw_q = self.db.query(GameweekTeamSnapshot).filter(
                GameweekTeamSnapshot.gameweek_id == int(reverted_from_freehit_gw)
            )
            if squad.fpl_entry_id is not None:
                raw_q = raw_q.filter(GameweekTeamSnapshot.fpl_entry_id == int(squad.fpl_entry_id))
            else:
                raw_q = raw_q.filter(GameweekTeamSnapshot.fpl_entry_id.is_(None))
            raw_confirmed_snap = raw_q.order_by(GameweekTeamSnapshot.is_final.desc(), GameweekTeamSnapshot.id.desc()).first()

        # Public-data snapshot demo: return the immutable fictional Decision XI reference squad
        from backend.demo import get_public_snapshot_metadata
        pub_meta = get_public_snapshot_metadata(self.db)
        if pub_meta and squad.fpl_entry_id is None:
            ref = pub_meta.get("reference_squad") or {}
            ref_pids = [int(pid) for pid in ref.get("player_ids", [])]
            if len(ref_pids) == 15:
                players_map = {p.id: p for p in self.db.query(Player).filter(Player.id.in_(ref_pids)).all()}
                projs_map = {
                    pr.player_id: round(float(pr.expected_points or 0.0), 2)
                    for pr in self.db.query(PlayerProjection).filter(
                        PlayerProjection.player_id.in_(ref_pids),
                        PlayerProjection.gameweek_id == proj_gw,
                        PlayerProjection.source == "internal",
                    ).all()
                }
                cap_id = int(ref.get("captain_id") or ref_pids[0])
                vc_id = int(ref.get("vice_captain_id") or ref_pids[1])
                ref_picks: List[Dict[str, Any]] = []
                ref_cost = 0
                ref_start_base_xp = 0.0
                ref_cap_bonus_xp = 0.0
                ref_start_xp = 0.0
                ref_bench_xp = 0.0
                for idx, pid in enumerate(ref_pids, start=1):
                    p = players_map.get(pid)
                    if not p:
                        continue
                    is_starter = idx <= 11
                    is_cap = (pid == cap_id)
                    is_vc = (pid == vc_id)
                    mult = 2 if (is_starter and is_cap) else (1 if is_starter else 0)
                    gw_xp = projs_map.get(pid)
                    ref_cost += int(p.now_cost or 0)
                    if is_starter and gw_xp is not None:
                        ref_start_base_xp += gw_xp
                        ref_cap_bonus_xp += gw_xp * max(0, mult - 1)
                        ref_start_xp += gw_xp * mult
                    elif (not is_starter) and gw_xp is not None:
                        ref_bench_xp += gw_xp
                    ref_picks.append({
                        "id": p.id,
                        "web_name": p.web_name,
                        "element_type": p.element_type,
                        "position": p.element_type,
                        "team_id": p.team_id,
                        "team_name": p.team.short_name if p.team else "",
                        "now_cost": p.now_cost,
                        "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
                        "purchase_price": p.now_cost,
                        "purchase_price_str": f"£{p.now_cost / 10.0:.1f}m",
                        "selling_price": p.now_cost,
                        "selling_price_str": f"£{p.now_cost / 10.0:.1f}m",
                        "status": p.status,
                        "chance_of_playing": p.chance_of_playing_next_round,
                        "gw_xp": gw_xp,
                        "total_xp": gw_xp,
                        "expected_points_gw": gw_xp,
                        "gw0_xp": gw_xp,
                        "position_order": idx,
                        "is_starter": is_starter,
                        "is_captain": is_cap,
                        "is_vice_captain": is_vc,
                        "multiplier": mult,
                    })
                from backend.services.fixture_display import enrich_player_picks_with_fixtures
                enrich_player_picks_with_fixtures(self.db, ref_picks, proj_gw)
                ref_starters = [pk for pk in ref_picks if pk["is_starter"]]
                ref_bench = [pk for pk in ref_picks if not pk["is_starter"]]
                ref_bank = int(ref.get("bank", max(0, 1000 - ref_cost)))
                ref_fts = int(ref.get("free_transfers", 2))
                team_label = pub_meta.get("team_name") or "Decision XI"
                mgr_label = pub_meta.get("manager_name") or "Demo Manager"
                return {
                    "squad_kind": "DEMO_REFERENCE_SQUAD",
                    "squad_kind_label": f"DEMO REFERENCE SQUAD ({team_label} — FICTIONAL)",
                    "demo_kind": "public_snapshot",
                    "is_read_only": True,
                    "is_editable_draft": False,
                    "is_local_draft": False,
                    "fpl_entry_id": None,
                    "name": team_label,
                    "manager_name": mgr_label,
                    "team_name": team_label,
                    "confirmed_gw": confirmed_gw,
                    "target_gw": actionable_gw,
                    "projection_gw": proj_gw,
                    "squad_source_status": "DEMO_REFERENCE",
                    "squad_source_label": f"Fictional Demo Reference ({team_label})",
                    "current_market_value": ref_cost,
                    "current_market_value_str": f"£{ref_cost / 10.0:.1f}m",
                    "last_deadline_value": ref_cost,
                    "last_deadline_value_str": f"£{ref_cost / 10.0:.1f}m",
                    "selling_value": ref_cost,
                    "selling_value_str": f"£{ref_cost / 10.0:.1f}m",
                    "total_cost": ref_cost,
                    "total_cost_str": f"£{ref_cost / 10.0:.1f}m",
                    "bank": ref_bank,
                    "bank_str": f"£{ref_bank / 10.0:.1f}m",
                    "free_transfers": ref_fts,
                    "active_chip": "none",
                    "starting_xi_base_xp": round(ref_start_base_xp, 2),
                    "captain_bonus_xp": round(ref_cap_bonus_xp, 2),
                    "total_projected_xp": round(ref_start_xp, 2),
                    "starting_xi_xp": round(ref_start_xp, 2),
                    "bench_xp": round(ref_bench_xp, 2),
                    "squad_total_xp": round(ref_start_xp + ref_bench_xp, 2),
                    "starting_11": ref_starters,
                    "bench": ref_bench,
                    "captain": next((pk for pk in ref_starters if pk["is_captain"]), None),
                    "vice_captain": next((pk for pk in ref_starters if pk["is_vice_captain"]), None),
                    "captain_id": cap_id,
                    "vice_captain_id": vc_id,
                    "picks": ref_picks,
                }

        # If no confirmed snapshot exists in DB (e.g. unit test without snapshots), fall back to UserSquad
        if not confirmed_snap or not confirmed_snap.picks_json:
            fallback_dict = self.get_user_squad_dict(
                current_gw=proj_gw,
                read_only=read_only,
                allow_external_fetch=allow_external_fetch,
            )
            fallback_dict["squad_kind"] = "ACTUAL_FPL_SQUAD"
            fallback_dict["squad_kind_label"] = f"ACTUAL FPL SQUAD (GW{confirmed_gw or 1} OFFICIAL — READ-ONLY)"
            fallback_dict["is_read_only"] = True
            fallback_dict["is_editable_draft"] = False
            fallback_dict["is_local_draft"] = False
            return fallback_dict

        conf_picks_raw = json.loads(confirmed_snap.picks_json)
        players_map = {p.id: p for p in self.db.query(Player).all()}
        conf_pids = [cp["id"] for cp in conf_picks_raw]

        fin_state = None
        target_entry = confirmed_snap.fpl_entry_id if confirmed_snap is not None else squad.fpl_entry_id
        if target_entry is not None:
            fin_state = history_svc.derive_financial_and_transfer_state(
                target_entry_id=target_entry,
                squad_player_ids=conf_pids
            )
        per_player_pricing = fin_state.get("per_player_pricing", {}) if fin_state else {}

        picks_list = []
        current_market_value = 0
        starting_xi_base_xp = 0.0
        captain_bonus_xp = 0.0
        starting_xi_xp = 0.0
        bench_xp = 0.0

        for idx, cp in enumerate(sorted(conf_picks_raw, key=lambda x: x.get("position_order", 1)), start=1):
            pid = cp["id"]
            p = players_map.get(pid)
            now_cost = p.now_cost if p else cp.get("now_cost", 0)
            current_market_value += now_cost

            proj = self.db.query(PlayerProjection).filter(
                PlayerProjection.player_id == pid,
                PlayerProjection.gameweek_id == proj_gw,
                PlayerProjection.source == "internal"
            ).first()
            gw_xp = round(proj.expected_points, 2) if proj else 0.0

            is_starter = bool(cp.get("is_starter", idx <= 11))
            is_cap = bool(cp.get("is_captain", False))
            is_vc = bool(cp.get("is_vice_captain", False))
            # For evaluating standard starting XI xP in the upcoming GW, normal captain = 2x
            std_mult = 2 if (is_starter and is_cap) else (1 if is_starter else 0)

            if is_starter:
                starting_xi_base_xp += gw_xp
                captain_bonus_xp += gw_xp * max(0, std_mult - 1)
                starting_xi_xp += gw_xp * std_mult
            else:
                bench_xp += gw_xp

            p_pricing = per_player_pricing.get(pid, {})
            buy_price = p_pricing.get("purchase_price", now_cost)
            sell_price = p_pricing.get("selling_price", now_cost)

            picks_list.append({
                "id": pid,
                "web_name": p.web_name if p else cp.get("web_name", ""),
                "element_type": p.element_type if p else cp.get("position", "MID"),
                "position": p.element_type if p else cp.get("position", "MID"),
                "team_id": p.team_id if p else cp.get("team_id"),
                "team_name": (p.team.short_name if (p and p.team) else cp.get("team_name", "")),
                "now_cost": now_cost,
                "now_cost_str": f"£{now_cost / 10.0:.1f}m",
                "purchase_price": buy_price,
                "purchase_price_str": f"£{buy_price / 10.0:.1f}m",
                "selling_price": sell_price,
                "selling_price_str": f"£{sell_price / 10.0:.1f}m",
                "status": p.status if p else "a",
                "chance_of_playing": p.chance_of_playing_next_round if p else 100,
                "gw_xp": gw_xp,
                "total_xp": gw_xp,
                "expected_points_gw": gw_xp,
                "gw0_xp": gw_xp,
                "actual_pts": cp.get("actual_pts"),
                "position_order": cp.get("position_order", idx),
                "is_starter": is_starter,
                "is_captain": is_cap,
                "is_vice_captain": is_vc,
                "multiplier": cp.get("multiplier", std_mult)
            })

        from backend.services.fixture_display import enrich_player_picks_with_fixtures
        enrich_player_picks_with_fixtures(self.db, picks_list, proj_gw)

        starters = [p for p in picks_list if p["is_starter"]]
        bench = [p for p in picks_list if not p["is_starter"]]
        cap_obj = next((p for p in starters if p["is_captain"]), None)
        vc_obj = next((p for p in starters if p["is_vice_captain"]), None)

        last_deadline_value = (
            fin_state.get("last_deadline_value")
            if fin_state
            else (confirmed_snap.team_value or current_market_value)
        )
        selling_value = (
            fin_state.get("selling_value")
            if fin_state
            else sum(p.get("selling_price", p["now_cost"]) for p in picks_list)
        )
        bank_val = confirmed_snap.bank if confirmed_snap.bank is not None else (fin_state.get("last_deadline_bank", 0) if fin_state else 0)
        fts_val = fin_state.get("free_transfers", squad.free_transfers or 1) if fin_state else (squad.free_transfers or 1)

        safe_squad_name = self._resolve_safe_squad_name(squad, target_entry, fin_state)
        resolved_team_name = (
            fin_state.get("team_name")
            if (fin_state and fin_state.get("team_name"))
            else (safe_squad_name if target_entry is None else None)
        )

        score_snap = raw_confirmed_snap if raw_confirmed_snap is not None else confirmed_snap
        effective_label = (
            f"ACTUAL FPL SQUAD (REVERTED FROM GW{reverted_from_freehit_gw} FREE HIT TO GW{confirmed_snap.gameweek_id} BASE — READ-ONLY)"
            if reverted_from_freehit_gw is not None
            else f"ACTUAL FPL SQUAD (GW{confirmed_gw} OFFICIAL — READ-ONLY)"
        )

        return {
            "squad_kind": "ACTUAL_FPL_SQUAD",
            "squad_kind_label": effective_label,
            "is_read_only": True,
            "is_editable_draft": False,
            "is_local_draft": False,
            "fpl_entry_id": target_entry,
            "name": safe_squad_name,
            "manager_name": fin_state.get("manager_name") if fin_state else None,
            "team_name": resolved_team_name,
            "confirmed_gw": confirmed_gw,
            "effective_squad_gw": confirmed_snap.gameweek_id,
            "reverted_from_freehit_gw": reverted_from_freehit_gw,
            "target_gw": actionable_gw,
            "projection_gw": proj_gw,
            "squad_source_status": "CONFIRMED_FPL",
            "squad_source_label": effective_label,
            "current_market_value": current_market_value,
            "current_market_value_str": f"£{current_market_value / 10.0:.1f}m",
            "last_deadline_value": last_deadline_value,
            "last_deadline_value_str": f"£{last_deadline_value / 10.0:.1f}m",
            "selling_value": selling_value,
            "selling_value_str": f"£{selling_value / 10.0:.1f}m",
            "total_cost": current_market_value,
            "total_cost_str": f"£{current_market_value / 10.0:.1f}m",
            "bank": bank_val,
            "bank_str": f"£{bank_val / 10.0:.1f}m",
            "free_transfers": fts_val,
            "active_chip": score_snap.active_chip,
            "net_gw_score": score_snap.net_gw_score,
            "overall_points": score_snap.overall_points,
            "overall_rank": score_snap.overall_rank,
            "starting_xi_base_xp": round(starting_xi_base_xp, 2),
            "captain_bonus_xp": round(captain_bonus_xp, 2),
            "total_projected_xp": round(starting_xi_xp, 2),
            "starting_xi_xp": round(starting_xi_xp, 2),
            "bench_xp": round(bench_xp, 2),
            "squad_total_xp": round(starting_xi_xp + bench_xp, 2),
            "starting_11": starters,
            "bench": bench,
            "captain": cap_obj,
            "vice_captain": vc_obj,
            "captain_id": cap_obj["id"] if cap_obj else None,
            "vice_captain_id": vc_obj["id"] if vc_obj else None,
            "picks": picks_list
        }

    def compare_with_optimal_squad(self, optimal_result: Dict[str, Any], current_gw: int = 1) -> Dict[str, Any]:
        """
        Compare user's Editable Draft Squad AND Actual Official FPL Squad vs Theoretical Optimal Squad.
        Returns KEEP, TRANSFER IN, TRANSFER OUT, BENCH CHANGE tags and differential stats.
        """
        my_squad = self.get_user_squad_dict(current_gw=current_gw)
        actual_fpl_squad = self.get_official_confirmed_squad_dict(current_gw=current_gw)

        my_pids = {p["id"]: p for p in my_squad["picks"]}
        opt_starting = {p["id"]: p for p in optimal_result.get("starting_11", [])}
        opt_bench = {p["id"]: p for p in optimal_result.get("bench", [])}
        opt_all = {**opt_starting, **opt_bench}

        transfers_out = []
        transfers_in = []
        keeps = []
        bench_changes = []

        for pid, my_p in my_pids.items():
            if pid not in opt_all:
                transfers_out.append({
                    "action": "TRANSFER OUT",
                    "id": pid,
                    "web_name": my_p["web_name"],
                    "element_type": my_p["element_type"],
                    "team_name": my_p["team_name"],
                    "now_cost": my_p["now_cost"],
                    "now_cost_str": my_p["now_cost_str"],
                    "gw_xp": my_p["gw_xp"]
                })
            else:
                my_starter = my_p["is_starter"]
                opt_starter = (pid in opt_starting)
                if my_starter != opt_starter:
                    bench_changes.append({
                        "action": "BENCH CHANGE",
                        "id": pid,
                        "web_name": my_p["web_name"],
                        "element_type": my_p["element_type"],
                        "from_starter": my_starter,
                        "to_starter": opt_starter,
                        "gw_xp": my_p["gw_xp"]
                    })
                else:
                    keeps.append({
                        "action": "KEEP",
                        "id": pid,
                        "web_name": my_p["web_name"],
                        "element_type": my_p["element_type"],
                        "gw_xp": my_p["gw_xp"]
                    })

        for pid, opt_p in opt_all.items():
            if pid not in my_pids:
                transfers_in.append({
                    "action": "TRANSFER IN",
                    "id": pid,
                    "web_name": opt_p["web_name"],
                    "element_type": opt_p["element_type"],
                    "team_name": opt_p["team_name"],
                    "now_cost": opt_p.get("now_cost", 0),
                    "now_cost_str": opt_p.get("now_cost_str", "£0.0m"),
                    "gw_xp": opt_p.get("gw0_xp", opt_p.get("gw_xp", 0.0))
                })

        # Calculate Best Legal Single Transfer (1 FT) from User's Squad
        best_transfer = None
        best_gain = 0.0

        user_bank = my_squad.get("bank", 0)
        all_players = self.db.query(Player).all()
        teams_map = {t.id: t.short_name for t in self.db.query(Team).all()}
        my_club_counts = {}
        for p in my_squad["picks"]:
            club = p["team_name"]
            my_club_counts[club] = my_club_counts.get(club, 0) + 1

        projs_map = {
            pr.player_id: pr.expected_points
            for pr in self.db.query(PlayerProjection).filter(
                PlayerProjection.gameweek_id == current_gw,
                PlayerProjection.source == "internal"
            ).all()
        }

        for out_p in my_squad["picks"]:
            out_club = out_p["team_name"]
            sell_val = out_p.get("selling_price", out_p["now_cost"])
            for buy_cand in all_players:
                if buy_cand.id in my_pids:
                    continue
                if buy_cand.element_type != out_p["element_type"]:
                    continue

                # Check budget affordability: buy_cost - sell_val <= user_bank
                cost_diff = buy_cand.now_cost - sell_val
                if cost_diff > user_bank:
                    continue

                # Check club limit (max 3)
                cand_club = teams_map.get(buy_cand.team_id, "UNK")
                current_club_cnt = my_club_counts.get(cand_club, 0)
                new_club_cnt = current_club_cnt if cand_club == out_club else current_club_cnt + 1
                if new_club_cnt > 3:
                    continue

                buy_xp = projs_map.get(buy_cand.id, 0.0)
                xp_diff = round(buy_xp - out_p["gw_xp"], 2)
                if xp_diff > best_gain:
                    best_gain = xp_diff
                    best_transfer = {
                        "sell": {
                            "id": out_p["id"],
                            "web_name": out_p["web_name"],
                            "position": out_p["element_type"],
                            "team_name": out_p["team_name"],
                            "now_cost_str": out_p["now_cost_str"],
                            "gw_xp": out_p["gw_xp"]
                        },
                        "buy": {
                            "id": buy_cand.id,
                            "web_name": buy_cand.web_name,
                            "position": buy_cand.element_type,
                            "team_name": cand_club,
                            "now_cost_str": f"£{buy_cand.now_cost / 10.0:.1f}m",
                            "gw_xp": round(buy_xp, 2)
                        },
                        "bank_after_str": f"£{(user_bank - cost_diff) / 10.0:.1f}m",
                        "gw_xp_gain": xp_diff,
                        "is_financially_legal": True,
                        "reason": (
                            f"Replacing {out_p['web_name']} ({out_p['now_cost_str']}) with "
                            f"{buy_cand.web_name} (£{buy_cand.now_cost / 10.0:.1f}m) yields "
                            f"+{xp_diff:.2f} xP gain within available £{user_bank / 10.0:.1f}m bank."
                        )
                    }

        opt_starting_xp = optimal_result.get("current_gw_starting_xi_xp", 0.0)
        opt_cap_bonus = optimal_result.get("captain_contribution_xp", 0.0)
        opt_total_xi_xp = optimal_result.get("total_current_gw_xp", round(opt_starting_xp + opt_cap_bonus, 2))
        actual_xi_xp = actual_fpl_squad.get("starting_xi_xp", 0.0)
        draft_xi_xp = my_squad.get("starting_xi_xp", 0.0)

        return {
            "current_gw": current_gw,
            "my_squad_cost_str": my_squad["total_cost_str"],
            "my_squad_bank_str": my_squad["bank_str"],
            "optimal_squad_cost_str": optimal_result.get("total_cost_str", "N/A"),
            "actual_fpl_squad_starting_xp": actual_xi_xp,
            "actual_fpl_squad_gw": actual_fpl_squad.get("confirmed_gw"),
            "editable_draft_starting_xp": draft_xi_xp,
            "editable_draft_is_modified": my_squad.get("is_local_draft", False),
            "editable_draft_changes": my_squad.get("draft_changes", {}),
            "my_squad_starting_xp": draft_xi_xp,
            "optimal_squad_starting_xp": opt_starting_xp,
            "optimal_squad_total_xi_xp": opt_total_xi_xp,
            "xp_gain": round(opt_starting_xp - draft_xi_xp, 2),
            "xp_gain_with_captain_vs_draft": round(opt_total_xi_xp - draft_xi_xp, 2),
            "xp_gain_with_captain_vs_actual": round(opt_total_xi_xp - actual_xi_xp, 2),
            "draft_vs_actual_xp_delta": round(draft_xi_xp - actual_xi_xp, 2),
            "actionable_1ft_recommendation": best_transfer,
            "recommended_transfer": best_transfer,
            "transfers_required_count": len(transfers_out),
            "transfers_out": transfers_out,
            "transfers_in": transfers_in,
            "keeps_count": len(keeps),
            "bench_changes": best_transfer and bench_changes or bench_changes
        }
