import hashlib
import json
import logging
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import (
    Fixture,
    Gameweek,
    Player,
    PlayerFixtureActual,
    PlayerFixturePrediction,
    PredictionRun,
    Team,
)

logger = logging.getLogger("prediction_archive")

VALID_RUN_TYPES = {
    "PRE_DEADLINE_EARLY_BASELINE",
    "PRE_DEADLINE_BACKUP_T24H",
    "PRE_DEADLINE_CANONICAL_T2H",
    "SHADOW_CHALLENGER",
    "POST_DEADLINE_SNAPSHOT",
    "OFFLINE_WALKFORWARD",
}

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_ARTIFACT_DIRS = (
    PROJECT_ROOT / "models",
    PROJECT_ROOT / "backend" / "ml" / "models",
)
SOURCE_FINGERPRINT_DIRS = (
    PROJECT_ROOT / "backend" / "projections",
    PROJECT_ROOT / "backend" / "ml",
    PROJECT_ROOT / "backend" / "optimizer",
)


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def compute_model_artifacts_sha256() -> Dict[str, str]:
    """Compute SHA-256 hashes of all model and calibration artifacts on disk."""
    hashes: Dict[str, str] = {}
    for base in MODEL_ARTIFACT_DIRS:
        if not base.exists():
            continue
        for fpath in sorted(base.glob("*")):
            if not fpath.is_file():
                continue
            if fpath.suffix.lower() not in (".pkl", ".json", ".joblib", ".txt"):
                continue
            rel = str(fpath.relative_to(PROJECT_ROOT)).replace("\\", "/")
            h = hashlib.sha256()
            with open(fpath, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            hashes[rel] = h.hexdigest()
    return hashes


def compute_source_fingerprint_sha256() -> str:
    """
    Deterministic SHA-256 over the actual projection, ML, and optimizer Python source
    files on disk so uncommitted working-tree modifications are always captured.
    """
    h = hashlib.sha256()
    files: List[Path] = []
    for base in SOURCE_FINGERPRINT_DIRS:
        if base.exists():
            files.extend(sorted(p for p in base.rglob("*.py") if p.is_file()))
    for fpath in sorted(set(files)):
        rel = str(fpath.relative_to(PROJECT_ROOT)).replace("\\", "/")
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(fpath.read_bytes())
        h.update(b"\n")
    return h.hexdigest()


def resolve_git_provenance() -> Tuple[Optional[str], bool]:
    """Return (HEAD commit sha or None, is_working_tree_dirty)."""
    try:
        sha = subprocess.check_output(
            ["git", "-c", f"safe.directory={str(PROJECT_ROOT).replace(chr(92), '/')}", "rev-parse", "HEAD"],
            cwd=str(PROJECT_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        status = subprocess.check_output(
            ["git", "-c", f"safe.directory={str(PROJECT_ROOT).replace(chr(92), '/')}", "status", "--porcelain"],
            cwd=str(PROJECT_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return sha, bool(status)
    except Exception:
        return None, True


class PredictionArchiveService:
    """
    Append-only pre-deadline prediction archive and strict anti-leakage evaluation loader.

    Guarantees:
    - Both prediction_runs (once finalized) and player_fixture_predictions are immutable via DB triggers.
    - Explicit distinction between T-24h backup, T-2h canonical champion, shadow challenger,
      post-deadline debug snapshots, and offline walk-forward runs.
    - At most one canonical champion forecast per (season, anchor_gw) via partial unique index.
    - Full provenance: model artifact SHA-256s, working-tree source fingerprint, git SHA + dirty flag, config SHA-256.
    """

    def __init__(self, db: Session, season: str = "2026-27"):
        self.db = db
        self.season = season

    def capture_snapshot(
        self,
        anchor_gw: int,
        end_gw: Optional[int] = None,
        run_type: str = "PRE_DEADLINE_CANONICAL_T2H",
        as_of_utc: Optional[datetime] = None,
        config_metadata: Optional[Dict[str, Any]] = None,
        calibration_version: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> PredictionRun:
        if run_type not in VALID_RUN_TYPES:
            raise ValueError(f"Unsupported run_type={run_type!r}. Must be one of {sorted(VALID_RUN_TYPES)}.")

        from backend.projections.engine import ProjectionEngine

        resolved_end_gw = min(38, end_gw if end_gw is not None else anchor_gw + 6)
        now_utc = _to_naive_utc(as_of_utc) or datetime.utcnow()

        gw_obj = self.db.query(Gameweek).filter(Gameweek.id == anchor_gw).first()
        deadline_utc = _to_naive_utc(gw_obj.deadline_time) if gw_obj else None

        anchor_fixtures = self.db.query(Fixture).filter(Fixture.event_id == anchor_gw).all()
        any_fixture_started = any(bool(f.started or f.finished) for f in anchor_fixtures)

        if run_type == "OFFLINE_WALKFORWARD":
            is_pre_deadline = True
            validity_tier = "OFFLINE_WALKFORWARD"
            is_canonical = False
        else:
            is_pre_deadline = bool(
                deadline_utc is not None
                and now_utc < deadline_utc
                and not any_fixture_started
            )
            if is_pre_deadline:
                validity_tier = "VERIFIED_PRE_DEADLINE"
                is_canonical = (run_type == "PRE_DEADLINE_CANONICAL_T2H")
            else:
                validity_tier = "POST_DEADLINE_SNAPSHOT"
                is_canonical = False
                if run_type in ("PRE_DEADLINE_EARLY_BASELINE", "PRE_DEADLINE_CANONICAL_T2H", "PRE_DEADLINE_BACKUP_T24H"):
                    logger.warning(
                        f"Snapshot for GW{anchor_gw} captured at {now_utc} >= deadline {deadline_utc} "
                        f"(or fixture started={any_fixture_started}); quarantining as POST_DEADLINE_SNAPSHOT."
                    )

        # Fail fast if a canonical champion already exists for (season, anchor_gw)
        if is_canonical:
            existing_canon = (
                self.db.query(PredictionRun)
                .filter(
                    PredictionRun.season == self.season,
                    PredictionRun.anchor_gw == anchor_gw,
                    PredictionRun.is_canonical_champion == True,  # noqa: E712
                )
                .first()
            )
            if existing_canon is not None:
                raise ValueError(
                    f"Canonical champion forecast already finalized for {self.season} GW{anchor_gw} "
                    f"(run_id={existing_canon.run_id}). Use SHADOW_CHALLENGER or PRE_DEADLINE_BACKUP_T24H."
                )

        artifacts_sha = compute_model_artifacts_sha256()
        source_fp = compute_source_fingerprint_sha256()
        git_sha, git_dirty = resolve_git_provenance()

        cfg_obj = dict(config_metadata or {})
        cfg_obj.setdefault("anchor_gw", anchor_gw)
        cfg_obj.setdefault("end_gw", resolved_end_gw)
        cfg_obj.setdefault("season", self.season)
        cfg_json = json.dumps(cfg_obj, sort_keys=True, default=str)
        cfg_sha = hashlib.sha256(cfg_json.encode("utf-8")).hexdigest()

        run_id = f"{self.season}_gw{anchor_gw:02d}_{run_type.lower()}_{uuid.uuid4().hex[:10]}"
        run = PredictionRun(
            run_id=run_id,
            season=self.season,
            anchor_gw=anchor_gw,
            end_gw=resolved_end_gw,
            run_type=run_type,
            validity_tier=validity_tier,
            is_canonical_champion=is_canonical,
            is_verified_pre_deadline=is_pre_deadline,
            is_finalized=False,
            created_at_utc=now_utc,
            gw_deadline_utc=deadline_utc,
            model_version=settings.MODEL_VERSION,
            calibration_version=calibration_version or "phase3d_v1",
            model_artifacts_sha256_json=json.dumps(artifacts_sha, sort_keys=True),
            source_fingerprint_sha256=source_fp,
            git_commit_sha=git_sha,
            git_dirty=git_dirty,
            config_sha256=cfg_sha,
            config_json=cfg_json,
            notes=notes,
        )
        self.db.add(run)
        self.db.flush()

        engine = ProjectionEngine(self.db)
        players = self.db.query(Player).all()
        teams_map = {t.id: t for t in self.db.query(Team).all()}

        rows_written = 0
        for gw_id in range(anchor_gw, resolved_end_gw + 1):
            gw_offset = max(0, gw_id - anchor_gw)
            fixtures = self.db.query(Fixture).filter(Fixture.event_id == gw_id).all()
            team_fxs: Dict[int, List[Tuple[Fixture, bool, Optional[Team]]]] = {}
            for f in fixtures:
                team_fxs.setdefault(f.team_h_id, []).append((f, True, teams_map.get(f.team_a_id)))
                team_fxs.setdefault(f.team_a_id, []).append((f, False, teams_map.get(f.team_h_id)))

            for p in players:
                p_fxs = team_fxs.get(p.team_id, [])
                if not p_fxs:
                    # Explicit Blank Gameweek row (fixture_id = 0)
                    row = PlayerFixturePrediction(
                        run_id=run_id,
                        player_id=p.id,
                        gameweek_id=gw_id,
                        fixture_id=0,
                        season=self.season,
                        horizon_offset=gw_offset,
                        team_id=p.team_id,
                        opponent_team_id=None,
                        is_home=None,
                        is_dgw_game=False,
                        fdr=None,
                        now_cost_at_snapshot=int(p.now_cost or 0),
                        status_at_snapshot=str(p.status or "a"),
                        chance_of_playing_at_snapshot=p.chance_of_playing_next_round,
                        season_mins_at_snapshot=int(p.minutes or 0),
                        p_start=0.0,
                        p_60_plus=0.0,
                        p_zero=1.0,
                        expected_minutes_unconstrained=0.0,
                        expected_minutes=0.0,
                        expected_goals=0.0,
                        expected_assists=0.0,
                        cs_probability=0.0,
                        appearance_xp=0.0,
                        goals_xp=0.0,
                        assists_xp=0.0,
                        cs_xp=0.0,
                        defcon_xp=0.0,
                        saves_xp=0.0,
                        bonus_xp=0.0,
                        cards_xp=0.0,
                        gc_penalty_xp=0.0,
                        raw_xp=0.0,
                        calibrated_xp=0.0,
                        form_factor=1.0,
                        feature_snapshot_hash="bgw",
                    )
                    self.db.add(row)
                    rows_written += 1
                    continue

                is_dgw = len(p_fxs) > 1
                for fx, is_home, opp_team in p_fxs:
                    bd = engine.calculate_player_xp_breakdown(
                        p, fx, is_home, opp_team, gw_offset=gw_offset
                    )
                    feat_payload = {
                        "player_id": p.id,
                        "fixture_id": fx.id,
                        "xMins": bd.get("xMins", 0.0),
                        "p_start": bd.get("p_start", 0.0),
                        "p_60_plus": bd.get("p_60_plus", 0.0),
                        "p_zero": bd.get("p_zero", 1.0),
                        "form_factor": bd.get("form_factor", 1.0),
                        "season_mins": int(p.minutes or 0),
                    }
                    feat_hash = hashlib.sha256(
                        json.dumps(feat_payload, sort_keys=True).encode("utf-8")
                    ).hexdigest()

                    opp_id = fx.team_a_id if is_home else fx.team_h_id
                    fdr = fx.team_h_difficulty if is_home else fx.team_a_difficulty

                    row = PlayerFixturePrediction(
                        run_id=run_id,
                        player_id=p.id,
                        gameweek_id=gw_id,
                        fixture_id=fx.id,
                        season=self.season,
                        horizon_offset=gw_offset,
                        team_id=p.team_id,
                        opponent_team_id=opp_id,
                        is_home=is_home,
                        is_dgw_game=is_dgw,
                        fdr=int(fdr) if fdr is not None else None,
                        now_cost_at_snapshot=int(p.now_cost or 0),
                        status_at_snapshot=str(p.status or "a"),
                        chance_of_playing_at_snapshot=p.chance_of_playing_next_round,
                        season_mins_at_snapshot=int(p.minutes or 0),
                        p_start=float(bd.get("p_start", 0.0)),
                        p_60_plus=float(bd.get("p_60_plus", 0.0)),
                        p_zero=float(bd.get("p_zero", 1.0)),
                        expected_minutes_unconstrained=float(
                            bd.get("expected_minutes_unconstrained", bd.get("expected_minutes_ml", bd.get("xMins", 0.0)))
                        ),
                        expected_minutes=float(bd.get("xMins", 0.0)),
                        expected_goals=float(bd.get("xg_match", 0.0)),
                        expected_assists=float(bd.get("xa_match", 0.0)),
                        cs_probability=float(bd.get("cal_cs_prob", bd.get("cs_prob", 0.0))),
                        appearance_xp=float(bd.get("appearance_xp", 0.0)),
                        goals_xp=float(bd.get("goals_xp", 0.0)),
                        assists_xp=float(bd.get("assists_xp", 0.0)),
                        cs_xp=float(bd.get("cs_xp", 0.0)),
                        defcon_xp=float(bd.get("defcon_xp", 0.0)),
                        saves_xp=float(bd.get("saves_xp", 0.0)),
                        bonus_xp=float(bd.get("bonus_xp", 0.0)),
                        cards_xp=float(bd.get("cards_xp", 0.0)),
                        gc_penalty_xp=float(bd.get("gc_penalty_xp", 0.0)),
                        raw_xp=float(bd.get("raw_xp", 0.0)),
                        calibrated_xp=float(bd.get("calibrated_xp", bd.get("total_xp", 0.0))),
                        form_factor=float(bd.get("form_factor", 1.0)),
                        feature_snapshot_hash=feat_hash,
                    )
                    self.db.add(row)
                    rows_written += 1

        # Finalize the run — once committed with is_finalized=True, DB triggers forbid UPDATE/DELETE forever.
        finalized_ts = _to_naive_utc(as_of_utc) if as_of_utc is not None else datetime.utcnow()
        run.rows_written = rows_written
        run.finalized_at_utc = finalized_ts
        if deadline_utc is not None and finalized_ts >= deadline_utc:
            run.is_verified_pre_deadline = False
            run.is_canonical_champion = False
            run.validity_tier = "POST_DEADLINE_SNAPSHOT"
        run.is_finalized = True
        self.db.commit()
        self.db.refresh(run)
        return run

    def get_verified_evaluation_rows(
        self,
        canonical_only: bool = True,
        max_horizon: int = 0,
        gameweeks: Optional[List[int]] = None,
        require_finalized_actuals: bool = True,
        matched_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Return ONLY verified pre-deadline archived predictions joined non-destructively
        to player_fixture_actuals on (season, gameweek_id, player_id, fixture_id).

        Integrity guarantees (AUD-007):
        - Post-deadline runs (created_at_utc >= gw_deadline_utc OR finalized_at_utc >= gw_deadline_utc)
          are strictly excluded at SQL level.
        - Including `gameweek_id` in the join prevents postponed fixtures (e.g., GW15 -> GW25)
          from ever being silently scored against a later gameweek's actuals.
        - When `require_finalized_actuals=True`, actual matches are accepted ONLY if the fixture
          is finished in the same gameweek, the gameweek is finished and data_checked, and the
          actual row carries a finalized_at_utc timestamp. Incomplete/postponed/unfinalized matches
          are explicitly classified and rejected from `has_actual=True`.
        """
        q = (
            self.db.query(PredictionRun, PlayerFixturePrediction, PlayerFixtureActual, Fixture, Gameweek)
            .join(PlayerFixturePrediction, PlayerFixturePrediction.run_id == PredictionRun.run_id)
            .outerjoin(
                PlayerFixtureActual,
                (PlayerFixtureActual.season == PlayerFixturePrediction.season)
                & (PlayerFixtureActual.gameweek_id == PlayerFixturePrediction.gameweek_id)
                & (PlayerFixtureActual.player_id == PlayerFixturePrediction.player_id)
                & (PlayerFixtureActual.fixture_id == PlayerFixturePrediction.fixture_id),
            )
            .outerjoin(
                Fixture,
                Fixture.id == PlayerFixturePrediction.fixture_id,
            )
            .outerjoin(
                Gameweek,
                Gameweek.id == PlayerFixturePrediction.gameweek_id,
            )
            .filter(
                PredictionRun.season == self.season,
                PredictionRun.is_finalized == True,  # noqa: E712
                PredictionRun.is_verified_pre_deadline == True,  # noqa: E712
                PredictionRun.validity_tier == "VERIFIED_PRE_DEADLINE",
                PredictionRun.gw_deadline_utc.isnot(None),
                PredictionRun.created_at_utc < PredictionRun.gw_deadline_utc,
                (
                    PredictionRun.finalized_at_utc.is_(None)
                    | (PredictionRun.finalized_at_utc < PredictionRun.gw_deadline_utc)
                ),
                PlayerFixturePrediction.horizon_offset <= max_horizon,
            )
        )
        if canonical_only:
            q = q.filter(PredictionRun.is_canonical_champion == True)  # noqa: E712
        if gameweeks:
            q = q.filter(PlayerFixturePrediction.gameweek_id.in_(gameweeks))

        out: List[Dict[str, Any]] = []
        for run, pred, act, fx_obj, gw_obj in q.all():
            is_bgw = int(pred.fixture_id) == 0
            fx_moved_or_postponed = (
                not is_bgw
                and (
                    fx_obj is None
                    or fx_obj.event_id is None
                    or int(fx_obj.event_id) != int(pred.gameweek_id)
                )
            )
            actual_is_finalized = bool(
                act is not None
                and act.finalized_at_utc is not None
                and int(act.gameweek_id) == int(pred.gameweek_id)
                and fx_obj is not None
                and bool(fx_obj.finished)
                and fx_obj.event_id is not None
                and int(fx_obj.event_id) == int(pred.gameweek_id)
                and gw_obj is not None
                and bool(gw_obj.finished)
                and bool(gw_obj.data_checked)
            )

            if is_bgw:
                eval_status = "BGW_NO_FIXTURE"
                valid_actual = None
            elif fx_moved_or_postponed:
                eval_status = "POSTPONED_OR_MOVED"
                valid_actual = None
            elif act is None:
                eval_status = "MISSING_ACTUAL"
                valid_actual = None
            elif require_finalized_actuals and not actual_is_finalized:
                eval_status = "UNFINALIZED_ACTUAL"
                valid_actual = None
            else:
                eval_status = "FINALIZED_MATCH" if actual_is_finalized else "PROVISIONAL_MATCH"
                valid_actual = act

            if matched_only and valid_actual is None:
                continue

            out.append(
                {
                    "run_id": run.run_id,
                    "run_type": run.run_type,
                    "anchor_gw": run.anchor_gw,
                    "gameweek_id": pred.gameweek_id,
                    "fixture_id": pred.fixture_id,
                    "horizon_offset": pred.horizon_offset,
                    "player_id": pred.player_id,
                    "pred_xmins": pred.expected_minutes,
                    "pred_p_start": pred.p_start,
                    "pred_p_60_plus": pred.p_60_plus,
                    "pred_p_zero": pred.p_zero,
                    "pred_raw_xp": pred.raw_xp,
                    "pred_calibrated_xp": pred.calibrated_xp,
                    "evaluation_status": eval_status,
                    "has_actual": valid_actual is not None,
                    "actual_gameweek_id": valid_actual.gameweek_id if valid_actual else None,
                    "actual_is_finalized": actual_is_finalized if valid_actual else False,
                    "actual_minutes": valid_actual.minutes if valid_actual else None,
                    "actual_started": valid_actual.started if valid_actual else None,
                    "actual_played_60_plus": valid_actual.played_60_plus if valid_actual else None,
                    "actual_total_points": valid_actual.total_points if valid_actual else None,
                }
            )
        return out
