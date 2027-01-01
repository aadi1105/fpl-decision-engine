import os
import pickle
import json
import logging
import math
import threading
import uuid
import hashlib
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from datetime import datetime

_PROJECTION_RUN_LOCK = threading.RLock()

from backend.config import settings
from backend.models import (
    Player,
    Team,
    Fixture,
    Gameweek,
    PlayerProjection,
    PredictionRun,
    PlayerFixturePrediction,
    ElementType,
)
from backend.projections.team_ratings import TeamRatingCalculator, DEFAULT_LEAGUE_AVG_GOALS
from backend.ml.minutes_predictor import MinutesPredictor, coerce_coherent_minutes_probs
from backend.ml.xg_predictor import XGPredictor
from backend.ml.xa_predictor import XAPredictor
from backend.ml.cs_predictor import CSPredictor
from backend.ml.defcon_predictor import DEFCONPredictor
from backend.ml.reconciled_minutes import reconcile_club_fixture_minutes
from backend.projections.rolling_features import RollingMinutesFeatureBuilder

logger = logging.getLogger("projection_engine")
logging.basicConfig(level=logging.INFO)

# Frozen Phase 4B.3 validated Empirical-Bayes Goalkeeper Saves parameters (deterministic; no artifact changes)
GK_EB_PRIOR_SAVES_PER_90 = 3.1064
GK_EB_PRIOR_MINS = 1800.0
GK_EB_STRENGTH_GAMMA = 0.5
ANALYTICAL_CS_MODEL_VERSION = "analytical_team_poisson_v1"
ATTACKING_MODEL_VERSION = "eb_attacking_v2_single_fixture"
CALIBRATION_POLICY_VERSION = "wave2_single_stage_eb_no_unmapped_archetype_ratios"
SERVING_SNAPSHOT_RUN_TYPE = "PRODUCTION_SERVING_SNAPSHOT"
SERVING_SNAPSHOT_VALIDITY_TIER = "SERVING_RUNTIME_SNAPSHOT"

# Wave 2 (R-03) Empirical-Bayes Attacking & Bonus priors (validated against Phase 4B.3 & 2026/27 actuals)
EB_ATTACK_PRIOR_MINS = 270.0        # Season-level EB shrinkage weight (3 full matches: strong small-sample guard without over-compressing 1,400m starters)
EB_ATTACK_RECENT_WEIGHT = 0.15      # Phase 4B.3 tuned recent L5 weight (domain_b_attacking_*_metrics.json)
EB_BONUS_PRIOR_MINS = 450.0         # 5-match shrinkage weight for bonus/90 stability

POSITION_PRIOR_XG90 = {
    "GKP": 0.000,
    "DEF": 0.055,
    "MID": 0.165,
    "FWD": 0.440,
}
# FPL awards assists for penalties won, rebounds, and forced own-goals absent from Opta xA
# (2026/27 GW1-16 actuals: 405 FPL assists vs 296.8 Opta xA = 1.365x overall).
POSITION_PRIOR_FPL_A90 = {
    "GKP": 0.002,
    "DEF": 0.068,
    "MID": 0.165,
    "FWD": 0.155,
}
FPL_ASSIST_CONVERSION = {
    "GKP": 1.00,
    "DEF": 1.20,
    "MID": 1.25,
    "FWD": 1.75,
}
POSITION_PRIOR_BONUS90 = {
    "GKP": 0.27,
    "DEF": 0.17,
    "MID": 0.32,
    "FWD": 0.65,
}


def inspect_calibration_metadata(meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Audit expected_xp_calibrated_v2.json schema, domain mapping, and provenance before use.
    The legacy JSON maps 5 bespoke archetype labels ('Central Midfielder', 'Elite Striker',
    etc.) with extreme ratios (0.679x-2.096x) that do not map to Player.element_type
    (GKP/DEF/MID/FWD) and were fitted to compensate for fabricated rolling features.
    Therefore unmapped archetype ratios are explicitly NOT applied blindly.
    """
    if not isinstance(meta, dict):
        return {
            "loaded": False,
            "applied_archetype_ratios": False,
            "policy": CALIBRATION_POLICY_VERSION,
            "reason": "no_calibration_metadata",
        }
    role_ratios = meta.get("role_ratios") if isinstance(meta.get("role_ratios"), dict) else {}
    valid_positions = {e.value for e in ElementType}
    keys = set(role_ratios.keys())
    maps_to_positions = bool(keys) and keys.issubset(valid_positions)
    return {
        "loaded": True,
        "model_version": meta.get("model_version"),
        "creation_timestamp": meta.get("creation_timestamp"),
        "role_keys": sorted(keys),
        "maps_to_element_type": maps_to_positions,
        "applied_archetype_ratios": False,
        "policy": CALIBRATION_POLICY_VERSION,
        "reason": (
            "unmapped_archetype_keys_not_applied"
            if not maps_to_positions
            else "single_stage_eb_used"
        ),
    }


def calculate_eb_attacking_rates(
    player: Player,
    roll_feats: Dict[str, Any],
    pos: str,
    gw_offset: int = 0,
) -> Dict[str, Any]:
    """
    Compute Empirical-Bayes shrunk per-90 attacking rates (xG/90 and FPL Assist/90)
    using genuine chronological rolling actuals where available and valid, without ever
    fabricating rolling statistics from season totals.
    """
    if pos == ElementType.GKP.value:
        return {
            "xg_rate_90": 0.0,
            "xa_rate_90": POSITION_PRIOR_FPL_A90["GKP"],
            "used_genuine_rolling_xg": bool(roll_feats.get("has_rolling_xg_actuals")),
            "used_genuine_rolling_xa": bool(roll_feats.get("has_rolling_xa_actuals")),
            "recent_weight_xg": 0.0,
            "recent_weight_xa": 0.0,
        }

    prior_xg = POSITION_PRIOR_XG90.get(pos, 0.12)
    prior_a = POSITION_PRIOR_FPL_A90.get(pos, 0.10)
    assist_conv = FPL_ASSIST_CONVERSION.get(pos, 1.25)

    used_actuals = bool(roll_feats.get("used_actuals_log"))
    season_mins = float(
        roll_feats.get("season_mins_prior", 0.0)
        if used_actuals
        else (player.minutes or 0.0)
    )

    # Observed season xG/90 & G/90 from genuine actuals when available, else player totals
    if used_actuals and roll_feats.get("xg_90_season") is not None and season_mins > 0.0:
        obs_xg90_raw = float(roll_feats["xg_90_season"])
        obs_g90_raw = float(roll_feats.get("goals_90_season") or 0.0)
        obs_xg90 = (0.75 * obs_xg90_raw) + (0.25 * obs_g90_raw)
    elif season_mins > 0.0:
        factor = 90.0 / season_mins
        obs_xg90_raw = float(player.expected_goals or 0.0) * factor
        obs_g90_raw = float(player.goals_scored or 0) * factor
        obs_xg90 = (0.75 * obs_xg90_raw) + (0.25 * obs_g90_raw)
    else:
        obs_xg90 = prior_xg

    # Observed season FPL Assist/90: combine Opta xA (converted to FPL assist scale) & actual FPL assists
    if used_actuals and roll_feats.get("xa_90_season") is not None and season_mins > 0.0:
        obs_xa90_raw = float(roll_feats["xa_90_season"])
        obs_a90_raw = float(roll_feats.get("assists_90_season") or 0.0)
        obs_fpl_a90 = (0.65 * (obs_xa90_raw * assist_conv)) + (0.35 * obs_a90_raw)
    elif season_mins > 0.0:
        factor = 90.0 / season_mins
        obs_xa90_raw = float(player.expected_assists or 0.0) * factor
        obs_a90_raw = float(player.assists or 0) * factor
        obs_fpl_a90 = (0.65 * (obs_xa90_raw * assist_conv)) + (0.35 * obs_a90_raw)
    else:
        obs_fpl_a90 = prior_a

    # Season Empirical-Bayes shrinkage toward position prior
    if season_mins > 0.0:
        eb_xg90 = (obs_xg90 * season_mins + prior_xg * EB_ATTACK_PRIOR_MINS) / (season_mins + EB_ATTACK_PRIOR_MINS)
        eb_a90 = (obs_fpl_a90 * season_mins + prior_a * EB_ATTACK_PRIOR_MINS) / (season_mins + EB_ATTACK_PRIOR_MINS)
    else:
        eb_xg90 = prior_xg
        eb_a90 = prior_a

    # Blend genuine rolling L5 xG/xA ONLY when genuine rolling actuals exist (decays smoothly over future GWs)
    mins_l5 = float(roll_feats.get("minutes_last_5", 0.0) or 0.0)
    decay_gw = 0.55 ** max(0, int(gw_offset))
    xg_90_5 = roll_feats.get("xg_90_5")
    xa_90_5 = roll_feats.get("xa_90_5")

    w_l5_xg = 0.0
    if bool(roll_feats.get("has_rolling_xg_actuals")) and xg_90_5 is not None and mins_l5 > 0.0:
        w_l5_xg = EB_ATTACK_RECENT_WEIGHT * min(1.0, mins_l5 / 360.0) * decay_gw
        rate_xg90 = ((1.0 - w_l5_xg) * eb_xg90) + (w_l5_xg * float(xg_90_5))
    else:
        rate_xg90 = eb_xg90

    w_l5_xa = 0.0
    if bool(roll_feats.get("has_rolling_xa_actuals")) and xa_90_5 is not None and mins_l5 > 0.0:
        w_l5_xa = EB_ATTACK_RECENT_WEIGHT * min(1.0, mins_l5 / 360.0) * decay_gw
        rate_a90 = ((1.0 - w_l5_xa) * eb_a90) + (w_l5_xa * (float(xa_90_5) * assist_conv))
    else:
        rate_a90 = eb_a90

    return {
        "xg_rate_90": round(min(2.2, max(0.0, rate_xg90)), 4),
        "xa_rate_90": round(min(1.5, max(0.0, rate_a90)), 4),
        "used_genuine_rolling_xg": bool(w_l5_xg > 0.0),
        "used_genuine_rolling_xa": bool(w_l5_xa > 0.0),
        "recent_weight_xg": round(w_l5_xg, 4),
        "recent_weight_xa": round(w_l5_xa, 4),
    }


def calculate_eb_bonus_xp(
    player: Player,
    roll_feats: Dict[str, Any],
    pos: str,
    mins_ratio: float,
    goals_xp: float,
    assists_xp: float,
    cs_xp: float,
    saves_xp: float,
) -> float:
    """
    Empirical-Bayes Bonus expected points:
    Combines shrunk observed bonus/90 (70%, scaled by minutes exposure) with
    fixture-adjusted expected match returns (30%), addressing the 0.40x underprediction
    of bonus points while remaining directly observable and bounded.
    """
    if mins_ratio <= 0.0:
        return 0.0
    prior_b90 = POSITION_PRIOR_BONUS90.get(pos, 0.25)
    used_actuals = bool(roll_feats.get("used_actuals_log"))
    season_mins = float(
        roll_feats.get("season_mins_prior", 0.0)
        if used_actuals
        else (player.minutes or 0.0)
    )
    if used_actuals and roll_feats.get("bonus_90_season") is not None and season_mins > 0.0:
        obs_b90 = float(roll_feats["bonus_90_season"])
    elif season_mins > 0.0:
        obs_b90 = float(player.bonus or 0) * (90.0 / season_mins)
    else:
        obs_b90 = prior_b90

    if season_mins > 0.0:
        eb_b90 = (obs_b90 * season_mins + prior_b90 * EB_BONUS_PRIOR_MINS) / (season_mins + EB_BONUS_PRIOR_MINS)
    else:
        eb_b90 = prior_b90

    return_bonus = (goals_xp * 0.22) + (assists_xp * 0.18) + (cs_xp * 0.12) + (saves_xp * 0.18)
    bonus_xp = (0.70 * eb_b90 * mins_ratio) + (0.30 * return_bonus)
    return min(2.20, max(0.0, bonus_xp))


def exact_poisson_gc_penalty(
    lambda_opp_goals: float,
    expected_minutes: float,
    p_zero: float = 0.0,
) -> float:
    """
    Exact expected FPL goals-conceded penalty (-1 pt per 2 goals conceded while on the pitch)
    for GKP/DEF under Poisson(lambda_on_pitch):
        E[floor(GA / 2)] = (lam / 2) - (1 - exp(-2 * lam)) / 4
    Conditioned on appearance probability p_play = 1 - p_zero and conditional pitch exposure
    m_cond = min(90, expected_minutes / p_play), so partial-match players are never charged
    a full-match penalty.
    """
    x_mins = max(0.0, float(expected_minutes or 0.0))
    lam_match = max(0.0, float(lambda_opp_goals or 0.0))
    if x_mins <= 0.0 or lam_match <= 0.0:
        return 0.0

    p_play = min(1.0, max(0.0, 1.0 - float(p_zero or 0.0)))
    if p_play <= 0.0:
        return 0.0

    m_cond = min(90.0, x_mins / p_play)
    lam_on_pitch = lam_match * (m_cond / 90.0)
    expected_two_goal_buckets = (lam_on_pitch / 2.0) - (1.0 - math.exp(-2.0 * lam_on_pitch)) / 4.0
    return -p_play * max(0.0, expected_two_goal_buckets)


def exact_poisson_save_points(lam_saves: float) -> float:
    """
    Exact FPL save points E[floor(S / 3)] for S ~ Poisson(lam_saves),
    (+1 point for every 3 saves), summed cleanly over k=0..25.
    """
    lam = min(20.0, max(0.0, float(lam_saves or 0.0)))
    if lam <= 0.0:
        return 0.0

    exp_neg_lam = math.exp(-lam)
    term = exp_neg_lam  # k = 0 PMF
    total = 0.0
    for k in range(1, 26):
        term *= lam / k
        pts = k // 3
        if pts > 0:
            total += term * pts
    return total


def calculate_gk_eb_saves_xp(
    player: Player,
    expected_minutes: float,
    p_zero: float,
    opp_att_rating: float,
    team_def_rating: float,
) -> float:
    """
    Deterministic Phase 4B.3 Empirical-Bayes Poisson goalkeeper saves model:
    - Shrinks observed saves/90 toward league prior (3.1064 saves/90, prior_mins=1800)
    - Scales by opponent attack vs own team defence ((opp_att / team_def)^0.5, clamped [0.65, 1.65])
    - Scales by conditional minutes exposure on pitch and evaluates exact E[floor(S / 3)]
    """
    x_mins = max(0.0, float(expected_minutes or 0.0))
    if x_mins <= 0.0:
        return 0.0

    p_play = min(1.0, max(0.0, 1.0 - float(p_zero or 0.0)))
    if p_play <= 0.0:
        return 0.0

    tot_mins = float(player.minutes or 0)
    if tot_mins > 0.0:
        obs_saves_90 = (float(player.saves or 0) * 90.0) / tot_mins
        shrunk_saves_90 = (
            (obs_saves_90 * tot_mins) + (GK_EB_PRIOR_SAVES_PER_90 * GK_EB_PRIOR_MINS)
        ) / (tot_mins + GK_EB_PRIOR_MINS)
    else:
        shrunk_saves_90 = GK_EB_PRIOR_SAVES_PER_90

    oa = min(1600.0, max(600.0, float(opp_att_rating or 1000.0)))
    td = min(1600.0, max(600.0, float(team_def_rating or 1000.0)))
    saves_mult = min(1.65, max(0.65, (oa / td) ** GK_EB_STRENGTH_GAMMA))
    eb_saves_90 = min(8.0, max(0.5, shrunk_saves_90 * saves_mult))

    m_cond = min(90.0, x_mins / p_play)
    lam_saves_on_pitch = eb_saves_90 * (m_cond / 90.0)
    return p_play * exact_poisson_save_points(lam_saves_on_pitch)


PRICE_TIER_DEFAULTS = {
    ElementType.GKP.value: {
        "xg90": 0.0, "xa90": 0.0, "saves90": 3.2, "bps90": 14.0, "cbit90": 0.0
    },
    ElementType.DEF.value: {
        "high": {"xg90": 0.08, "xa90": 0.15, "bps90": 20.0, "cbit90": 6.5},  # > £6.0m
        "mid":  {"xg90": 0.05, "xa90": 0.08, "bps90": 16.0, "cbit90": 7.0},  # £5.0m - £5.5m
        "low":  {"xg90": 0.02, "xa90": 0.03, "bps90": 12.0, "cbit90": 6.0}   # < £5.0m
    },
    ElementType.MID.value: {
        "high": {"xg90": 0.42, "xa90": 0.32, "bps90": 24.0, "cbit90": 3.5},  # > £9.0m
        "mid":  {"xg90": 0.25, "xa90": 0.20, "bps90": 18.0, "cbit90": 4.0},  # £6.5m - £8.5m
        "low":  {"xg90": 0.12, "xa90": 0.10, "bps90": 14.0, "cbit90": 4.5}   # < £6.5m
    },
    ElementType.FWD.value: {
        "high": {"xg90": 0.65, "xa90": 0.22, "bps90": 26.0, "cbit90": 1.5},  # > £9.0m
        "mid":  {"xg90": 0.38, "xa90": 0.15, "bps90": 18.0, "cbit90": 2.0},  # £6.5m - £8.5m
        "low":  {"xg90": 0.22, "xa90": 0.08, "bps90": 14.0, "cbit90": 2.5}   # < £6.5m
    }
}

class ProjectionEngine:
    _SHARED_MODELS: Optional[Dict[str, Any]] = None

    @classmethod
    def _get_shared_models(cls) -> Dict[str, Any]:
        if cls._SHARED_MODELS is None:
            cs_calibrator = None
            calibration_meta = None
            cs_cal_path = os.path.join(os.path.dirname(__file__), "..", "ml", "models", "cs_calibration_v1.pkl")
            meta_v2_path = os.path.join(os.path.dirname(__file__), "..", "ml", "models", "expected_xp_calibrated_v2.json")
            meta_v1_path = os.path.join(os.path.dirname(__file__), "..", "ml", "models", "expected_xp_calibrated_v1.json")

            if os.path.exists(cs_cal_path):
                try:
                    with open(cs_cal_path, "rb") as f:
                        cs_calibrator = pickle.load(f)
                    logger.info("Successfully loaded Clean Sheet Calibration model.")
                except Exception as e:
                    logger.warning(f"Failed to load CS calibration model: {e}")

            if os.path.exists(meta_v2_path):
                try:
                    with open(meta_v2_path, "r") as f:
                        calibration_meta = json.load(f)
                    logger.info("Successfully loaded expected_xp_calibrated_v2 metadata.")
                except Exception as e:
                    logger.warning(f"Failed to load v2 calibration metadata: {e}")
            elif os.path.exists(meta_v1_path):
                try:
                    with open(meta_v1_path, "r") as f:
                        calibration_meta = json.load(f)
                    logger.info("Successfully loaded expected_xp_calibrated_v1 metadata.")
                except Exception as e:
                    logger.warning(f"Failed to load v1 calibration metadata: {e}")

            cls._SHARED_MODELS = {
                "minutes_predictor": MinutesPredictor(),
                "xg_predictor": XGPredictor(),
                "xa_predictor": XAPredictor(),
                "cs_predictor": CSPredictor(),
                "defcon_predictor": DEFCONPredictor(),
                "cs_calibrator": cs_calibrator,
                "calibration_meta": calibration_meta,
            }
        return cls._SHARED_MODELS

    def __init__(
        self,
        db: Session,
        use_ml_minutes: bool = True,
        use_ml_xg: bool = True,
        use_ml_xa: bool = True,
        use_ml_cs: bool = True,
        use_ml_defcon: bool = True,
        reconciliation_method: str = "uncertainty_weighted",
    ):
        self.db = db
        self.use_ml_minutes = use_ml_minutes
        self.use_ml_xg = use_ml_xg
        self.use_ml_xa = use_ml_xa
        self.use_ml_cs = use_ml_cs
        self.use_ml_defcon = use_ml_defcon
        self.reconciliation_method = reconciliation_method
        shared = self._get_shared_models()
        self.minutes_predictor = shared["minutes_predictor"]
        self.xg_predictor = shared["xg_predictor"]
        self.xa_predictor = shared["xa_predictor"]
        self.cs_predictor = shared["cs_predictor"]
        self.defcon_predictor = shared["defcon_predictor"]
        self.cs_calibrator = shared["cs_calibrator"]
        self.calibration_meta = shared["calibration_meta"]
        self.calibration_audit = inspect_calibration_metadata(self.calibration_meta)
        self._top_gkp_by_team: Optional[Dict[int, int]] = None
        self.rolling_feature_builder = RollingMinutesFeatureBuilder(db)
        self._club_roster_cache: Optional[Dict[int, List[Player]]] = None
        self._club_minutes_cache: Dict[tuple, Dict[int, Dict[str, Any]]] = {}
        self._league_avg_goals_cache: Optional[float] = None

    def _get_verified_league_avg_goals(self) -> float:
        """
        Compute mean goals per team-match from completed, data-checked current-season
        fixtures (cached per ProjectionEngine instance). Falls back to 1.40 if unavailable.
        """
        if self._league_avg_goals_cache is not None:
            return self._league_avg_goals_cache
        try:
            rows = (
                self.db.query(Fixture.team_h_score, Fixture.team_a_score)
                .join(Gameweek, Gameweek.id == Fixture.event_id)
                .filter(
                    Gameweek.finished == True,  # noqa: E712
                    Gameweek.data_checked == True,  # noqa: E712
                    Fixture.finished == True,  # noqa: E712
                    Fixture.team_h_score.isnot(None),
                    Fixture.team_a_score.isnot(None),
                )
                .all()
            )
            if rows:
                total_goals = sum(float(h) + float(a) for h, a in rows)
                avg_g = total_goals / (2.0 * len(rows))
                self._league_avg_goals_cache = min(2.20, max(0.80, avg_g))
            else:
                self._league_avg_goals_cache = DEFAULT_LEAGUE_AVG_GOALS
        except Exception:
            self._league_avg_goals_cache = DEFAULT_LEAGUE_AVG_GOALS
        return self._league_avg_goals_cache

    def calculate_expected_minutes(self, player: Player) -> float:
        """Calculate deterministic baseline expected minutes incorporating availability and sample size."""
        if player.status in ["i", "u", "s", "n"]:
            return 0.0

        chance = player.chance_of_playing_next_round
        if chance is not None and chance <= 0:
            return 0.0

        chance_factor = 1.0 if chance is None else (chance / 100.0)

        if player.status == "d" and chance is None:
            chance_factor = 0.5

        tot_mins = float(player.minutes or 0)

        if tot_mins >= 90:
            # Estimate actual matches played based on starts and sub appearances
            starts = float(getattr(player, 'starts', 0) or 0)
            if starts > 0:
                sub_mins = max(0.0, tot_mins - (starts * 75.0))
                sub_apps = sub_mins / 25.0
                est_games = max(1.0, starts + sub_apps)
            else:
                est_games = max(1.0, tot_mins / 82.0)

            per_app_mins = min(90.0, max(15.0, tot_mins / est_games))
            # Shrink low-total-minute players toward rotation minutes so bench subs aren't treated as 80-min starters
            sample_w = min(1.0, tot_mins / 360.0)
            rotation_prior = min(90.0, tot_mins / 6.0)
            avg_mins = (sample_w * per_app_mins) + ((1.0 - sample_w) * rotation_prior)
        else:
            # Conservative position-based starting baseline for 0 or low minutes (never price-driven)
            pos_no_evidence_mins = {
                "GKP": 10.0,
                "DEF": 16.0,
                "MID": 15.0,
                "FWD": 14.0,
            }
            base_no_ev = pos_no_evidence_mins.get(str(player.element_type or "MID").upper(), 15.0)
            if tot_mins > 0:
                starts = float(getattr(player, 'starts', 0) or 0)
                w_sub = min(1.0, tot_mins / 90.0)
                obs_low_mins = min(45.0, max(base_no_ev, tot_mins if starts > 0 else (tot_mins * 0.5 + base_no_ev * 0.5)))
                avg_mins = (w_sub * obs_low_mins) + ((1.0 - w_sub) * base_no_ev)
            else:
                avg_mins = base_no_ev

        expected_mins = avg_mins * chance_factor
        return round(min(90.0, max(0.0, expected_mins)), 1)

    def calculate_defcon_probability(self, cbit_match: float) -> float:
        """Poisson probability model for 2026/27 DEFCON rules."""
        if cbit_match <= 0.0:
            return 0.0

        prob_under_10 = 0.0
        for k in range(10):
            prob_under_10 += (math.pow(cbit_match, k) * math.exp(-cbit_match)) / math.factorial(k)

        prob_10_plus = 1.0 - prob_under_10
        return round(min(0.85, max(0.0, prob_10_plus)), 3)

    def get_player_per_90_metrics(self, player: Player) -> Dict[str, float]:
        """Extract or derive per-90 underlying metrics with Empirical Bayes small-sample shrinkage."""
        pos = player.element_type
        cost = player.now_cost

        if cost >= 90 if pos in ["MID", "FWD"] else cost >= 60:
            tier = "high"
        elif cost >= 65 if pos in ["MID", "FWD"] else cost >= 50:
            tier = "mid"
        else:
            tier = "low"

        defaults = PRICE_TIER_DEFAULTS.get(pos, {})
        if pos != ElementType.GKP.value:
            defaults = defaults.get(tier, {})

        prior_xg90 = float(defaults.get("xg90", 0.05))
        prior_xa90 = float(defaults.get("xa90", 0.05))
        prior_saves90 = float(defaults.get("saves90", 0.0))
        prior_bps90 = float(defaults.get("bps90", 15.0))
        prior_cbit90 = float(defaults.get("cbit90", 4.0))

        tot_mins = float(player.minutes or 0)
        if tot_mins > 0:
            # Empirical Bayes shrinkage weight (M0 = 360 mins = 4 full matches)
            w_eb = tot_mins / (tot_mins + 360.0)
            factor = 90.0 / tot_mins

            # Blend underlying xG/xA (75%) with actual goals/assists conversion (25%)
            raw_xg = float(player.expected_goals or 0.0)
            raw_g = float(player.goals_scored or 0)
            eff_xg = (0.75 * raw_xg + 0.25 * raw_g) if raw_g > 0 else raw_xg

            raw_xa = float(player.expected_assists or 0.0)
            raw_a = float(player.assists or 0)
            eff_xa = (0.75 * raw_xa + 0.25 * raw_a) if raw_a > 0 else raw_xa

            obs_xg90 = eff_xg * factor
            obs_xa90 = eff_xa * factor
            obs_bps90 = float(player.bps or 0) * factor
            obs_saves90 = (float(player.saves or 0) * factor) if (pos == ElementType.GKP.value and (player.saves or 0) > 0) else prior_saves90
            obs_cbit90 = (float(player.defensive_contributions or 0) * factor) if (player.defensive_contributions or 0) > 0 else prior_cbit90

            return {
                "xg90": round((w_eb * obs_xg90) + ((1.0 - w_eb) * prior_xg90), 3),
                "xa90": round((w_eb * obs_xa90) + ((1.0 - w_eb) * prior_xa90), 3),
                "saves90": round((w_eb * obs_saves90) + ((1.0 - w_eb) * prior_saves90), 2),
                "bps90": round((w_eb * obs_bps90) + ((1.0 - w_eb) * prior_bps90), 2),
                "cbit90": round((w_eb * obs_cbit90) + ((1.0 - w_eb) * prior_cbit90), 2)
            }
        else:
            return {
                "xg90": prior_xg90,
                "xa90": prior_xa90,
                "saves90": prior_saves90,
                "bps90": prior_bps90,
                "cbit90": prior_cbit90
            }

    def _get_club_roster(self, team_id: int) -> List[Player]:
        if self._club_roster_cache is None:
            self._club_roster_cache = {}
            for p in self.db.query(Player).all():
                if p.team_id is not None:
                    self._club_roster_cache.setdefault(int(p.team_id), []).append(p)
        return self._club_roster_cache.get(int(team_id), [])

    def _compute_availability_factors(self, player: Player, gw_offset: int) -> tuple:
        chance = player.chance_of_playing_next_round
        if player.status in ["i", "u", "s", "n"] or (chance is not None and chance <= 0):
            base_chance_factor = 0.0
        elif chance is not None and chance < 100:
            base_chance_factor = chance / 100.0
        elif player.status == "d":
            base_chance_factor = 0.50
        else:
            base_chance_factor = 1.0

        if gw_offset > 0 and player.status == "d" and base_chance_factor > 0.0:
            eff_chance_factor = min(1.0, base_chance_factor + (0.22 * gw_offset))
        else:
            eff_chance_factor = base_chance_factor
        return base_chance_factor, eff_chance_factor

    def _compute_unconstrained_player_minutes(
        self,
        player: Player,
        fixture: Optional[Fixture],
        is_home: bool,
        diff: int,
        team_att_rating: float,
        team_def_rating: float,
        opp_att_rating: float,
        opp_def_rating: float,
        gw_offset: int,
    ) -> Dict[str, Any]:
        pos = player.element_type
        base_chance_factor, eff_chance_factor = self._compute_availability_factors(player, gw_offset)
        roll_feats = self.rolling_feature_builder.build_features(player, fixture=fixture)

        if roll_feats.get("used_actuals_log"):
            baseline_xMins = round(min(90.0, max(0.0, float(roll_feats["average_minutes_last_5"]) * eff_chance_factor)), 1)
        else:
            baseline_xMins = self.calculate_expected_minutes(player)

        pdata = {
            "price": player.now_cost / 10.0,
            "fixture_difficulty": diff,
            "team_attack_rating": team_att_rating,
            "team_defence_rating": team_def_rating,
            "opponent_attack_rating": opp_att_rating,
            "opponent_defence_rating": opp_def_rating,
            "home_away_is_home": 1.0 if is_home else 0.0,
            "minutes_last_1": roll_feats["minutes_last_1"],
            "minutes_last_3": roll_feats["minutes_last_3"],
            "minutes_last_5": roll_feats["minutes_last_5"],
            "minutes_last_10": roll_feats["minutes_last_10"],
            "starts_last_1": roll_feats["starts_last_1"],
            "starts_last_3": roll_feats["starts_last_3"],
            "starts_last_5": roll_feats["starts_last_5"],
            "starts_last_10": roll_feats["starts_last_10"],
            "appearances_last_5": roll_feats["appearances_last_5"],
            "bench_appearances_last_5": roll_feats["bench_appearances_last_5"],
            "unused_substitute_last_5": roll_feats["unused_substitute_last_5"],
            "average_minutes_last_5": roll_feats["average_minutes_last_5"],
            "average_minutes_last_10": roll_feats["average_minutes_last_10"],
            "days_since_last_match": roll_feats["days_since_last_match"],
            "matches_in_previous_14_days": roll_feats["matches_in_previous_14_days"],
            "matches_in_previous_21_days": roll_feats["matches_in_previous_21_days"],
            "fixture_congestion": roll_feats["fixture_congestion"],
            "pos_DEF": 1.0 if pos == "DEF" else 0.0,
            "pos_MID": 1.0 if pos == "MID" else 0.0,
            "pos_FWD": 1.0 if pos == "FWD" else 0.0,
            "used_actuals_log": bool(roll_feats.get("used_actuals_log", False)),
            "n_prior_matches": roll_feats.get("n_prior_matches"),
        }

        tot_mins = float(player.minutes or 0)
        if eff_chance_factor <= 0.0:
            ml_pred = {
                "expected_minutes": 0.0,
                "model_version": "expected_minutes_v1_lgbm",
                "p_start": 0.0,
                "p_60_plus": 0.0,
                "p_zero": 1.0,
                "used_fallback": False,
            }
            x_mins = 0.0
        else:
            ml_pred = self.minutes_predictor.predict(pdata)
            if self.use_ml_minutes and not ml_pred["used_fallback"]:
                if roll_feats.get("used_actuals_log"):
                    healthy_mins = float(ml_pred["expected_minutes"])
                else:
                    unscaled_baseline_mins = (baseline_xMins / base_chance_factor) if base_chance_factor > 0.0 else 0.0
                    sample_w = min(1.0, tot_mins / 360.0) if tot_mins > 0 else 0.25
                    healthy_mins = (sample_w * float(ml_pred["expected_minutes"])) + ((1.0 - sample_w) * unscaled_baseline_mins)
                x_mins = round(min(90.0, max(0.0, healthy_mins * eff_chance_factor)), 1)
            elif self.use_ml_minutes and roll_feats.get("used_actuals_log"):
                # Deterministic expected_minutes_baseline_v1 fallback with observed-match
                # actuals preserves genuine cold-start position priors (n_prior_matches == 0)
                # while matching observed 5-match averages for established players.
                healthy_mins = float(ml_pred["expected_minutes"])
                x_mins = round(min(90.0, max(0.0, healthy_mins * eff_chance_factor)), 1)
            else:
                unscaled_baseline_mins = (baseline_xMins / base_chance_factor) if base_chance_factor > 0.0 else 0.0
                x_mins = round(min(90.0, max(0.0, unscaled_baseline_mins * eff_chance_factor)), 1)

        # Backup GKP zero-out when a clear primary starter exists on the club
        if pos == "GKP" and player.team_id and eff_chance_factor > 0.0:
            if self._top_gkp_by_team is None:
                all_gkps = self.db.query(Player).filter(Player.element_type == "GKP").all()
                by_t: Dict[int, List[Player]] = {}
                for g in all_gkps:
                    if g.team_id:
                        by_t.setdefault(g.team_id, []).append(g)
                self._top_gkp_by_team = {
                    tid: max(
                        glist,
                        key=lambda g: (
                            float(g.minutes or 0),
                            int(getattr(g, "starts", 0) or 0),
                            int(g.total_points or 0),
                            -int(g.id or 0),
                        ),
                    ).id
                    for tid, glist in by_t.items()
                    if len(glist) > 1 and max(float(g.minutes or 0) for g in glist) > 0
                }
            top_gkp_id = self._top_gkp_by_team.get(player.team_id)
            if top_gkp_id is not None:
                if player.id != top_gkp_id:
                    # Only zero backup if they have no recent starts in the last 3 matches
                    if not (roll_feats.get("used_actuals_log") and roll_feats.get("starts_last_3", 0.0) >= 1.0):
                        x_mins = 0.0
                else:
                    x_mins = round(max(x_mins, 85.0 * eff_chance_factor), 1)

        eff_p_start, eff_p_60_plus, eff_p_zero = coerce_coherent_minutes_probs(
            float(ml_pred["p_start"]) * eff_chance_factor,
            float(ml_pred["p_60_plus"]) * eff_chance_factor,
            1.0 - (1.0 - float(ml_pred["p_zero"])) * eff_chance_factor,
            x_mins,
            decimals=3,
        )

        return {
            "player_id": player.id,
            "team_id": player.team_id,
            "fixture_id": fixture.id if fixture is not None else 0,
            "position": pos,
            "expected_minutes": x_mins,
            "expected_minutes_unconstrained": x_mins,
            "p_start": eff_p_start,
            "p_60_plus": eff_p_60_plus,
            "p_zero": eff_p_zero,
            "baseline_xMins": baseline_xMins,
            "ml_pred": ml_pred,
            "roll_feats": roll_feats,
            "eff_chance_factor": eff_chance_factor,
            "used_reconciliation": False,
        }

    def _get_reconciled_club_fixture_minutes(
        self,
        player: Player,
        fixture: Optional[Fixture],
        is_home: bool,
        opp_team: Optional[Team],
        diff: int,
        team_att_rating: float,
        team_def_rating: float,
        opp_att_rating: float,
        opp_def_rating: float,
        gw_offset: int,
    ) -> Dict[str, Any]:
        if player.team_id is None or self.reconciliation_method == "none":
            return self._compute_unconstrained_player_minutes(
                player, fixture, is_home, diff,
                team_att_rating, team_def_rating, opp_att_rating, opp_def_rating, gw_offset,
            )

        fx_id = fixture.id if fixture is not None else 0
        cache_key = (int(player.team_id), int(fx_id), int(gw_offset), bool(is_home))
        cached = self._club_minutes_cache.get(cache_key)
        if cached is None:
            roster = self._get_club_roster(int(player.team_id))
            entries = [
                self._compute_unconstrained_player_minutes(
                    rp, fixture, is_home, diff,
                    team_att_rating, team_def_rating, opp_att_rating, opp_def_rating, gw_offset,
                )
                for rp in roster
            ]
            if entries:
                reconcile_club_fixture_minutes(entries, method=self.reconciliation_method)
            cached = {e["player_id"]: e for e in entries}
            self._club_minutes_cache[cache_key] = cached

        if player.id not in cached:
            # Ephemeral / unsaved synthetic Player object (e.g. unit tests): reconcile cleanly alongside club roster without mutating cached roster
            roster = list(self._get_club_roster(int(player.team_id))) + [player]
            entries = [
                self._compute_unconstrained_player_minutes(
                    rp, fixture, is_home, diff,
                    team_att_rating, team_def_rating, opp_att_rating, opp_def_rating, gw_offset,
                )
                for rp in roster
            ]
            reconcile_club_fixture_minutes(entries, method=self.reconciliation_method)
            return next(e for e in entries if e["player_id"] == player.id)

        return cached[player.id]

    def calculate_player_xp_breakdown(
        self,
        player: Player,
        fixture: Optional[Fixture] = None,
        is_home: bool = True,
        opp_team: Optional[Team] = None,
        gw_offset: int = 0
    ) -> Dict[str, Any]:
        """Calculate complete component breakdown for a player in a specific fixture."""
        # Strict Current-Club Fixture Validation Check (Hard Failure on Mismatch)
        if fixture is not None:
            if player.team_id != fixture.team_h_id and player.team_id != fixture.team_a_id:
                raise ValueError(
                    f"CRITICAL FIXTURE VALIDATION FAILURE: Player '{player.web_name}' (team_id={player.team_id}) "
                    f"is assigned fixture ID={fixture.id} between team_h_id={fixture.team_h_id} and team_a_id={fixture.team_a_id}. "
                    f"Player's current team does not participate in this fixture."
                )

        pos = player.element_type
        metrics = self.get_player_per_90_metrics(player)
        # Fix inverted FDR: team_h_difficulty is difficulty for Home team; team_a_difficulty is for Away team
        diff = (fixture.team_h_difficulty if is_home else fixture.team_a_difficulty) if fixture else 3

        # Team Strength Ratings
        player_team = player.team
        raw_team_att = (player_team.strength_attack_home if is_home else player_team.strength_attack_away) if player_team else 1000.0
        team_att_rating = raw_team_att if raw_team_att and raw_team_att > 0 else 1000.0

        raw_team_def = (player_team.strength_defence_home if is_home else player_team.strength_defence_away) if player_team else 1000.0
        team_def_rating = raw_team_def if raw_team_def and raw_team_def > 0 else 1000.0

        raw_opp_att = (opp_team.strength_attack_away if is_home else opp_team.strength_attack_home) if opp_team else 1000.0
        opp_att_rating = raw_opp_att if raw_opp_att and raw_opp_att > 0 else 1000.0

        raw_opp_def = (opp_team.strength_defence_away if is_home else opp_team.strength_defence_home) if opp_team else 1000.0
        opp_def_rating = raw_opp_def if raw_opp_def and raw_opp_def > 0 else 1000.0

        home_factor = 1.05 if is_home else 0.95
        team_att_factor = (team_att_rating / 1000.0) ** 0.30
        att_multiplier = min(1.50, max(0.60, ((1000.0 / opp_def_rating) ** 0.45) * team_att_factor * home_factor))
        cs_ratio = min(2.50, max(0.40, (team_def_rating / opp_att_rating) * home_factor))
        # Analytical Team Poisson: home/away split is encoded directly in team_def_rating & opp_att_rating
        league_avg_goals = self._get_verified_league_avg_goals()
        lambda_opp_goals = min(4.50, max(0.15, league_avg_goals * (opp_att_rating / max(1.0, team_def_rating))))
        poisson_cs_prob = round(min(0.75, max(0.03, math.exp(-lambda_opp_goals))), 3)
        cs_prob = poisson_cs_prob
        opp_short_name = opp_team.short_name if opp_team else "OPP"

        # Club-fixture reconciled ML minutes + genuine rolling features (shared across batch & single-player paths)
        mins_info = self._get_reconciled_club_fixture_minutes(
            player=player,
            fixture=fixture,
            is_home=is_home,
            opp_team=opp_team,
            diff=diff,
            team_att_rating=team_att_rating,
            team_def_rating=team_def_rating,
            opp_att_rating=opp_att_rating,
            opp_def_rating=opp_def_rating,
            gw_offset=gw_offset,
        )
        baseline_xMins = mins_info["baseline_xMins"]
        ml_pred = mins_info["ml_pred"]
        roll_feats = mins_info["roll_feats"]
        eff_chance_factor = mins_info["eff_chance_factor"]
        x_mins = float(mins_info["expected_minutes"])
        x_mins_unconstrained = float(mins_info["expected_minutes_unconstrained"])
        used_reconciliation = bool(mins_info["used_reconciliation"])
        eff_p_start = float(mins_info["p_start"])
        eff_p_60_plus = float(mins_info["p_60_plus"])
        eff_p_zero = float(mins_info["p_zero"])
        tot_mins = float(player.minutes or 0)

        mins_ratio = min(1.0, max(0.0, x_mins / 90.0))

        if x_mins <= 0.0:
            return {
                "web_name": player.web_name,
                "position": pos,
                "price": player.now_cost / 10.0,
                "price_str": f"£{player.now_cost / 10.0:.1f}m",
                "opponent": f"{opp_short_name} ({'H' if is_home else 'A'})",
                "is_home": is_home,
                "opp_short_name": opp_short_name,
                "fixture_difficulty": diff,
                "team_attack_rating": round(team_att_rating, 1),
                "team_defence_rating": round(team_def_rating, 1),
                "opp_attack_rating": round(opp_att_rating, 1),
                "opp_defence_rating": round(opp_def_rating, 1),
                "fixture_attack_modifier": round(att_multiplier, 3),
                "fixture_defence_modifier": round(cs_ratio, 3),
                "form_factor": 1.0,
                "expected_minutes_baseline": baseline_xMins,
                "expected_minutes_ml": ml_pred["expected_minutes"],
                "model_version": ml_pred["model_version"],
                "p_start": 0.0,
                "p_60_plus": 0.0,
                "p_zero": 1.0,
                "used_fallback": ml_pred["used_fallback"],
                "xMins": 0.0,
                "xg_match": 0.0,
                "xa_match": 0.0,
                "xg_rate_90": 0.0,
                "xa_rate_90": 0.0,
                "xg_model_version": ATTACKING_MODEL_VERSION,
                "xa_model_version": ATTACKING_MODEL_VERSION,
                "calibration_policy": CALIBRATION_POLICY_VERSION,
                "cs_model_version": ANALYTICAL_CS_MODEL_VERSION,
                "used_cs_fallback": False,
                "defcon_model_version": self.defcon_predictor.version,
                "cs_prob": cs_prob,
                "cal_cs_prob": cs_prob,
                "defcon_prob": 0.0,
                "appearance_xp": 0.0,
                "goals_xp": 0.0,
                "assists_xp": 0.0,
                "cs_xp": 0.0,
                "defcon_xp": 0.0,
                "saves_xp": 0.0,
                "bonus_xp": 0.0,
                "cards_xp": 0.0,
                "gc_penalty_xp": 0.0,
                "raw_xp": 0.0,
                "calibrated_xp": 0.0,
                "adjustment": 0.0,
                "total_xp": 0.0,
                "xp_per_m": 0.0
            }

        # Continuous FPL appearance expectation: 1 pt for playing (>0 mins) + 1 extra pt for >=60 mins
        appearance_xp = (1.0 - eff_p_zero) + eff_p_60_plus

        # Wave 2 (R-03): Genuine rolling + Empirical-Bayes attacking rates with ONE fixture adjustment (att_multiplier).
        # Never fabricate rolling xG/xA from season totals, and never stack form/FDR/hardcoded multipliers.
        eb_att = calculate_eb_attacking_rates(player=player, roll_feats=roll_feats, pos=pos, gw_offset=gw_offset)
        baseline_xg = eb_att["xg_rate_90"] * mins_ratio * att_multiplier
        baseline_xa = eb_att["xa_rate_90"] * mins_ratio * att_multiplier

        # Pass ONLY genuine rolling actuals (or None when unavailable) to ML diagnostic wrappers
        season_mins_prior = float(
            roll_feats.get("season_mins_prior", 0.0)
            if roll_feats.get("used_actuals_log")
            else (player.minutes or 0.0)
        )
        xg_pdata = {
            "price": player.now_cost / 10.0,
            "fixture_difficulty": diff,
            "team_attack_rating": team_att_rating,
            "team_defence_rating": team_def_rating,
            "opponent_attack_rating": opp_att_rating,
            "opponent_defence_rating": opp_def_rating,
            "expected_minutes_v1": x_mins,
            "p_start": eff_p_start,
            "p_60_plus": eff_p_60_plus,
            "p_zero": eff_p_zero,
            "minutes_last_1": roll_feats["minutes_last_1"],
            "minutes_last_5": roll_feats["minutes_last_5"],
            "starts_last_5": roll_feats["starts_last_5"],
            "goals_last_1": roll_feats.get("goals_last_1"),
            "goals_last_3": roll_feats.get("goals_last_3"),
            "goals_last_5": roll_feats.get("goals_last_5"),
            "goals_last_10": roll_feats.get("goals_last_10"),
            "xg_last_1": roll_feats.get("xg_last_1"),
            "xg_last_3": roll_feats.get("xg_last_3"),
            "xg_last_5": roll_feats.get("xg_last_5"),
            "xg_last_10": roll_feats.get("xg_last_10"),
            "xg_per_90_last_5": roll_feats.get("xg_90_5"),
            "tot_mins_prior": season_mins_prior,
            "xg_90_3": roll_feats.get("xg_90_3"),
            "xg_90_5": roll_feats.get("xg_90_5"),
            "xg_90_10": roll_feats.get("xg_90_10"),
            "xg_90_career": roll_feats.get("xg_90_season") if roll_feats.get("xg_90_season") is not None else eb_att["xg_rate_90"],
            "position": pos,
            "home_away_is_home": 1.0 if is_home else 0.0,
        }
        xg_pred = self.xg_predictor.predict(xg_pdata)

        xa_pdata = {
            "price": player.now_cost / 10.0,
            "fixture_difficulty": diff,
            "team_attack_rating": team_att_rating,
            "team_defence_rating": team_def_rating,
            "opponent_attack_rating": opp_att_rating,
            "opponent_defence_rating": opp_def_rating,
            "expected_minutes_v1": x_mins,
            "p_start": eff_p_start,
            "p_60_plus": eff_p_60_plus,
            "p_zero": eff_p_zero,
            "minutes_last_1": roll_feats["minutes_last_1"],
            "minutes_last_5": roll_feats["minutes_last_5"],
            "starts_last_5": roll_feats["starts_last_5"],
            "assists_last_1": roll_feats.get("assists_last_1"),
            "assists_last_3": roll_feats.get("assists_last_3"),
            "assists_last_5": roll_feats.get("assists_last_5"),
            "assists_last_10": roll_feats.get("assists_last_10"),
            "xa_last_1": roll_feats.get("xa_last_1"),
            "xa_last_3": roll_feats.get("xa_last_3"),
            "xa_last_5": roll_feats.get("xa_last_5"),
            "xa_last_10": roll_feats.get("xa_last_10"),
            "xa_per_90_last_5": roll_feats.get("xa_90_5"),
            "tot_mins_prior": season_mins_prior,
            "xa_90_3": roll_feats.get("xa_90_3"),
            "xa_90_5": roll_feats.get("xa_90_5"),
            "xa_90_10": roll_feats.get("xa_90_10"),
            "xa_90_career": roll_feats.get("xa_90_season") if roll_feats.get("xa_90_season") is not None else eb_att["xa_rate_90"],
            "position": pos,
            "home_away_is_home": 1.0 if is_home else 0.0,
            "xg_v1_lgbm_pred": xg_pred["expected_goals"],
        }
        xa_pred = self.xa_predictor.predict(xa_pdata)

        # Single-stage Empirical-Bayes fixture-adjusted xG and FPL xA (eliminates uncalibrated GKP/DEF ML floor & stacked multipliers)
        xg_match = round(max(0.0, baseline_xg), 3)
        xa_match = round(max(0.0, baseline_xa), 3)

        # Analytical Team Poisson Clean Sheet probability (removes broken cs_v1_lgbm & cs_calibration_v1 blend)
        cs_prob = poisson_cs_prob
        cs_model_version = ANALYTICAL_CS_MODEL_VERSION
        used_cs_fallback = False

        # Analytical Poisson DEFCON Prediction (2026/27 Rules; single minutes scaling, no redundant recovery add-on)
        defcon_pdata = {
            "position": pos,
            "expected_minutes_v1": x_mins,
            "p_zero": eff_p_zero,
            "cbit90": metrics.get("cbit90", 4.0),
            "opponent_attack_rating": opp_att_rating
        }
        defcon_pred = self.defcon_predictor.predict(defcon_pdata)
        defcon_prob = defcon_pred["defcon_probability"]

        goal_val = 6.0 if pos in [ElementType.DEF.value, ElementType.GKP.value] else (5.0 if pos == ElementType.MID.value else 4.0)
        assist_val = 3.0

        goals_xp = xg_match * goal_val
        assists_xp = xa_match * assist_val

        # Clean Sheet Points (2026/27 FPL Rules: requires >= 60 minutes played -> weight by eff_p_60_plus)
        if pos in [ElementType.GKP.value, ElementType.DEF.value]:
            cs_xp = cs_prob * 4.0 * eff_p_60_plus
        elif pos == ElementType.MID.value:
            cs_xp = cs_prob * 1.0 * eff_p_60_plus
        else:
            cs_xp = 0.0

        # DEFCON Points (2026/27 FPL Rules: +2 points per match; defcon_prob already includes single minutes exposure)
        defcon_xp = defcon_prob * settings.DEFCON_POINTS

        # Goalkeeper Saves Points (Deterministic Phase 4B.3 Empirical-Bayes Poisson E[floor(S / 3)])
        saves_xp = 0.0
        if pos == ElementType.GKP.value:
            saves_xp = calculate_gk_eb_saves_xp(
                player=player,
                expected_minutes=x_mins,
                p_zero=eff_p_zero,
                opp_att_rating=opp_att_rating,
                team_def_rating=team_def_rating,
            )

        # Exact FPL Goals-Conceded Penalty (-1 pt per 2 goals conceded while on pitch; GKP & DEF only)
        if pos in [ElementType.GKP.value, ElementType.DEF.value]:
            gc_penalty_xp = exact_poisson_gc_penalty(
                lambda_opp_goals=lambda_opp_goals,
                expected_minutes=x_mins,
                p_zero=eff_p_zero,
            )
        else:
            gc_penalty_xp = 0.0

        # Empirical-Bayes Bonus Points (replaces 0.40x under-predicting BPS heuristic)
        bonus_xp = calculate_eb_bonus_xp(
            player=player,
            roll_feats=roll_feats,
            pos=pos,
            mins_ratio=mins_ratio,
            goals_xp=goals_xp,
            assists_xp=assists_xp,
            cs_xp=cs_xp,
            saves_xp=saves_xp,
        )

        # Cards Risk
        cards_xp = -0.10 * mins_ratio

        raw_total = appearance_xp + goals_xp + assists_xp + cs_xp + defcon_xp + saves_xp + bonus_xp + cards_xp
        raw_xp = max(0.0, round(raw_total, 2))

        # Diagnostic Recent Form indicator (observational only; NOT stacked on top of attacking projections)
        if tot_mins >= 90:
            est_season_games = max(1.0, tot_mins / 82.0)
            season_ppg = float(player.total_points or 0) / est_season_games
            has_real_form = (player.form is not None) and (float(player.form) > 0.0 or (player.total_points or 0) < 25)
            rec_form = float(player.form) if has_real_form else season_ppg
            ref_ppg = 0.55 * season_ppg + 0.45 * 4.2
            raw_form_ratio = (rec_form + 4.5) / (max(2.5, ref_ppg) + 4.5)
            w_form = min(0.48, tot_mins / 600.0)
            base_form_factor = min(1.18, max(0.80, 1.0 + w_form * (raw_form_ratio - 1.0)))
            decay_gw = 0.55 ** max(0, gw_offset)
            form_factor = 1.0 + (base_form_factor - 1.0) * decay_gw
        else:
            form_factor = 1.0

        # Single-stage coherent aggregation: every observable component sums directly to total_xp.
        # Unmapped archetype ratios in expected_xp_calibrated_v2.json are intentionally NOT blindly applied.
        cal_cs = cs_prob
        calibrated_xp = max(0.0, round(raw_total + gc_penalty_xp, 2))
        total_xp = calibrated_xp
        adjustment = round(calibrated_xp - raw_xp, 2)

        return {
            "web_name": player.web_name,
            "position": pos,
            "price": player.now_cost / 10.0,
            "price_str": f"£{player.now_cost / 10.0:.1f}m",
            "opponent": f"{opp_short_name} ({'H' if is_home else 'A'})",
            "is_home": is_home,
            "opp_short_name": opp_short_name,
            "fixture_difficulty": diff,
            "team_attack_rating": round(team_att_rating, 1),
            "team_defence_rating": round(team_def_rating, 1),
            "opp_attack_rating": round(opp_att_rating, 1),
            "opp_defence_rating": round(opp_def_rating, 1),
            "fixture_attack_modifier": round(att_multiplier, 3),
            "fixture_defence_modifier": round(cs_ratio, 3),
            "form_factor": round(form_factor, 3),
            "expected_minutes_baseline": baseline_xMins,
            "expected_minutes_ml": ml_pred["expected_minutes"],
            "expected_minutes_unconstrained": x_mins_unconstrained,
            "used_reconciliation": used_reconciliation,
            "model_version": ml_pred["model_version"],
            "p_start": eff_p_start,
            "p_60_plus": eff_p_60_plus,
            "p_zero": eff_p_zero,
            "used_fallback": ml_pred["used_fallback"],
            "xg_baseline": round(baseline_xg, 3),
            "xg_ml": round(xg_pred["expected_goals"], 3),
            "xg_rate_90": eb_att["xg_rate_90"],
            "xg_model_version": ATTACKING_MODEL_VERSION,
            "used_xg_fallback": xg_pred["used_fallback"],
            "xa_baseline": round(baseline_xa, 3),
            "xa_ml": round(xa_pred["expected_assists"], 3),
            "xa_rate_90": eb_att["xa_rate_90"],
            "xa_model_version": ATTACKING_MODEL_VERSION,
            "used_xa_fallback": xa_pred["used_fallback"],
            "used_genuine_rolling_xg": eb_att["used_genuine_rolling_xg"],
            "used_genuine_rolling_xa": eb_att["used_genuine_rolling_xa"],
            "calibration_policy": CALIBRATION_POLICY_VERSION,
            "cs_model_version": cs_model_version,
            "used_cs_fallback": used_cs_fallback,
            "defcon_model_version": defcon_pred["model_version"],
            "xMins": x_mins,
            "xg_match": round(xg_match, 3),
            "xa_match": round(xa_match, 3),
            "cs_prob": cs_prob,
            "cal_cs_prob": round(cal_cs, 3),
            "defcon_prob": defcon_prob,
            "appearance_xp": round(appearance_xp, 2),
            "goals_xp": round(goals_xp, 2),
            "assists_xp": round(assists_xp, 2),
            "cs_xp": round(cs_xp, 2),
            "defcon_xp": round(defcon_xp, 2),
            "saves_xp": round(saves_xp, 2),
            "bonus_xp": round(bonus_xp, 2),
            "cards_xp": round(cards_xp, 2),
            "gc_penalty_xp": round(gc_penalty_xp, 2),
            "raw_xp": raw_xp,
            "calibrated_xp": calibrated_xp,
            "adjustment": adjustment,
            "total_xp": total_xp,
            "xp_per_m": round(total_xp / max(4.0, player.now_cost / 10.0), 2)
        }

    def get_anchor_gameweek(self, reference_gw: Optional[int] = None) -> int:
        """
        Resolve the canonical horizon anchor gameweek (anchor_gw) where gw_offset == 0.
        If persisted projections have a recorded anchor covering reference_gw, use that anchor;
        otherwise fall back to the authoritative next_actionable_gameweek.
        """
        from backend.models import SystemSyncState
        from backend.ingestion.season_state import SeasonStateManager

        actionable_gw = SeasonStateManager(self.db).get_season_state(auto_sync=False).next_actionable_gameweek
        anchor_rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == "projections_anchor").first()
        if anchor_rec and anchor_rec.sync_status == "HEALTHY" and anchor_rec.error_message and ":" in anchor_rec.error_message:
            try:
                p_start_str, p_end_str = anchor_rec.error_message.split(":", 1)
                p_start, p_end = int(p_start_str), int(p_end_str)
                if reference_gw is None or (p_start <= int(reference_gw) <= p_end):
                    return p_start
            except ValueError:
                pass

        if reference_gw is not None and int(reference_gw) < actionable_gw:
            return int(reference_gw)
        return actionable_gw

    def resolve_gw_offset(self, gw_id: int, anchor_gw: Optional[int] = None) -> int:
        """
        Canonical gameweek offset convention:
        gw_offset = max(0, gw_id - anchor_gw)
        - Offset 0 is the anchor gameweek (full current form weight, 0.55**0 = 1.0).
        - Offset k > 0 is k gameweeks ahead of anchor_gw (form decay 0.55**k toward 1.0).
        """
        resolved_anchor = anchor_gw if anchor_gw is not None else self.get_anchor_gameweek(reference_gw=gw_id)
        return max(0, int(gw_id) - int(resolved_anchor))

    def _upsert_sync_state(
        self,
        key: str,
        sync_status: str,
        error_message: Optional[str],
        synced_at: datetime,
    ) -> None:
        """
        Safely insert or update a singleton SystemSyncState row inside the active
        transaction, recovering cleanly from concurrent first-time INSERT races via
        a nested savepoint (compatible with both SQLite and PostgreSQL).
        """
        from sqlalchemy.exc import IntegrityError
        from backend.models import SystemSyncState

        rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == key).first()
        if rec is not None:
            rec.sync_status = sync_status
            rec.error_message = error_message
            rec.last_successful_sync = synced_at
            return

        # Flush any pending outer-transaction writes before opening the savepoint so a
        # savepoint rollback on concurrent first-row insert cannot undo them.
        self.db.flush()
        try:
            with self.db.begin_nested():
                rec = SystemSyncState(
                    key=key,
                    sync_status=sync_status,
                    error_message=error_message,
                    last_successful_sync=synced_at,
                )
                self.db.add(rec)
                self.db.flush()
        except IntegrityError:
            rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == key).first()
            if rec is None:
                raise
            rec.sync_status = sync_status
            rec.error_message = error_message
            rec.last_successful_sync = synced_at

    def _are_persisted_projections_consistent(
        self,
        start_gw: int,
        end_gw: int,
        source: str = "internal",
        persist_anchor: bool = False,
    ) -> bool:
        """
        Verify that persisted PlayerProjection rows for [start_gw, end_gw] were generated
        with anchor_gw == start_gw (gw_offset=0 at start_gw) and reflect current player availability/form.
        Strictly read-only by default (`persist_anchor=False`) so GET/read paths never mutate DB state.
        """
        from backend.models import SystemSyncState

        anchor_rec = self.db.query(SystemSyncState).filter(SystemSyncState.key == "projections_anchor").first()
        if anchor_rec and anchor_rec.sync_status == "HEALTHY" and anchor_rec.error_message and ":" in anchor_rec.error_message:
            try:
                p_start_str, p_end_str = anchor_rec.error_message.split(":", 1)
                p_start, p_end = int(p_start_str), int(p_end_str)
                if p_start != int(start_gw) or p_end < int(end_gw):
                    return False
            except ValueError:
                return False

        # Ensure no unavailable player has non-zero expected_points or expected_minutes at start_gw
        stale_unavail = (
            self.db.query(PlayerProjection)
            .join(Player, Player.id == PlayerProjection.player_id)
            .filter(
                PlayerProjection.gameweek_id == start_gw,
                PlayerProjection.source == source,
                (Player.status.in_(["i", "u", "s", "n"])) | (Player.chance_of_playing_next_round == 0),
                (PlayerProjection.expected_points > 0.0) | (PlayerProjection.expected_minutes > 0.0),
            )
            .first()
        )
        if stale_unavail is not None:
            return False

        # Spot-check a high-minutes active player with non-neutral form at start_gw (gw_offset=0) and end_gw
        sample_player = (
            self.db.query(Player)
            .filter(Player.status == "a", Player.minutes >= 270)
            .order_by(Player.total_points.desc(), Player.minutes.desc())
            .first()
        )
        if sample_player is not None:
            teams_map = {t.id: t for t in self.db.query(Team).all()}
            for check_gw in ({start_gw, end_gw}):
                fixtures = self.db.query(Fixture).filter(
                    Fixture.event_id == check_gw,
                    (Fixture.team_h_id == sample_player.team_id) | (Fixture.team_a_id == sample_player.team_id),
                ).all()
                if fixtures:
                    exp_mins = 0.0
                    exp_pts = 0.0
                    offset = max(0, int(check_gw) - int(start_gw))
                    for f in fixtures:
                        is_h = (f.team_h_id == sample_player.team_id)
                        opp_t = teams_map.get(f.team_a_id if is_h else f.team_h_id)
                        bd = self.calculate_player_xp_breakdown(sample_player, f, is_h, opp_t, gw_offset=offset)
                        exp_mins += bd["xMins"]
                        exp_pts += bd["total_xp"]
                    persisted = (
                        self.db.query(PlayerProjection)
                        .filter(
                            PlayerProjection.player_id == sample_player.id,
                            PlayerProjection.gameweek_id == check_gw,
                            PlayerProjection.source == source,
                        )
                        .first()
                    )
                    if not persisted:
                        return False
                    if round(persisted.expected_points, 2) != round(exp_pts, 2) or round(persisted.expected_minutes, 1) != round(exp_mins, 1):
                        return False

        if source == "internal":
            # Ensure a finalized current-anchor probability snapshot exists if any PredictionRun is present
            any_run = self.db.query(PredictionRun.run_id).first()
            if any_run is not None:
                fresh_run = (
                    self.db.query(PredictionRun.run_id)
                    .filter(
                        PredictionRun.is_finalized == True,  # noqa: E712
                        PredictionRun.anchor_gw == int(start_gw),
                        PredictionRun.end_gw >= int(end_gw),
                    )
                    .first()
                )
                if fresh_run is None:
                    return False

        if persist_anchor and not anchor_rec:
            with _PROJECTION_RUN_LOCK:
                try:
                    self._upsert_sync_state(
                        key="projections_anchor",
                        sync_status="HEALTHY",
                        error_message=f"{start_gw}:{end_gw}",
                        synced_at=datetime.utcnow(),
                    )
                    self.db.commit()
                except Exception:
                    self.db.rollback()
                    raise

        return True

    def run_projections(self, start_gw: int = 1, end_gw: int = 8, source: str = "internal", force: bool = False) -> int:
        """Generate and store fixture-specific base projections for all players across specified gameweeks."""
        with _PROJECTION_RUN_LOCK:
            return self._run_projections_locked(start_gw=start_gw, end_gw=end_gw, source=source, force=force)

    def _run_projections_locked(self, start_gw: int = 1, end_gw: int = 8, source: str = "internal", force: bool = False) -> int:
        from backend.models import SystemSyncState
        players = self.db.query(Player).all()
        expected_total = len(players) * (end_gw - start_gw + 1)

        if not force and expected_total > 0:
            # Check whether player_data sync is newer than projections sync or projections are marked STALE
            p_sync = self.db.query(SystemSyncState).filter(SystemSyncState.key == "player_data").first()
            proj_sync = self.db.query(SystemSyncState).filter(SystemSyncState.key == "projections").first()
            projections_stale = False
            if proj_sync and proj_sync.sync_status != "HEALTHY":
                projections_stale = True
            elif p_sync and p_sync.last_successful_sync and (
                not proj_sync or not proj_sync.last_successful_sync or p_sync.last_successful_sync > proj_sync.last_successful_sync
            ):
                projections_stale = True

            if not projections_stale:
                existing_count = self.db.query(PlayerProjection).filter(
                    PlayerProjection.gameweek_id >= start_gw,
                    PlayerProjection.gameweek_id <= end_gw,
                    PlayerProjection.source == source
                ).count()
                if existing_count >= expected_total and self._are_persisted_projections_consistent(start_gw, end_gw, source=source):
                    logger.info(f"Reusing {existing_count} existing pre-calculated projection records for GW{start_gw} to GW{end_gw}.")
                    return existing_count

        logger.info(f"Updating team ratings before running projections...")
        rating_calc = TeamRatingCalculator(self.db)
        rating_calc.calculate_and_update_team_ratings()
        self._club_minutes_cache.clear()
        self._club_roster_cache = None
        self._league_avg_goals_cache = None

        logger.info(f"Running team-strength fixture projection engine for GW{start_gw} to GW{end_gw} (Source: {source})")
        teams_map = {t.id: t for t in self.db.query(Team).all()}
        existing_gw_ids = {
            int(r[0])
            for r in self.db.query(Gameweek.id)
            .filter(Gameweek.id >= start_gw, Gameweek.id <= end_gw)
            .all()
        }

        # Bulk fetch existing projections to avoid 2400 individual DB queries & flushes
        existing_projs = {
            (p.player_id, p.gameweek_id, p.source): p
            for p in self.db.query(PlayerProjection).filter(
                PlayerProjection.gameweek_id >= start_gw,
                PlayerProjection.gameweek_id <= end_gw,
                PlayerProjection.source == source
            ).all()
        }

        saved_count = 0
        serving_pfp_payloads: List[Dict[str, Any]] = []
        collect_serving_pfp = (source == "internal") and all(
            gw_id in existing_gw_ids for gw_id in range(start_gw, end_gw + 1)
        )

        for gw_id in range(start_gw, end_gw + 1):
            gw_offset = self.resolve_gw_offset(gw_id, anchor_gw=start_gw)
            fixtures = self.db.query(Fixture).filter(Fixture.event_id == gw_id).all()

            team_fixture_map: Dict[int, List[tuple]] = {}
            for f in fixtures:
                if f.team_h_id not in team_fixture_map:
                    team_fixture_map[f.team_h_id] = []
                team_fixture_map[f.team_h_id].append((f, True, teams_map.get(f.team_a_id)))

                if f.team_a_id not in team_fixture_map:
                    team_fixture_map[f.team_a_id] = []
                team_fixture_map[f.team_a_id].append((f, False, teams_map.get(f.team_h_id)))

            for player in players:
                player_fixtures = team_fixture_map.get(player.team_id, [])

                if not player_fixtures:
                    total_xMins = 0.0
                    total_xP = 0.0
                    if collect_serving_pfp:
                        serving_pfp_payloads.append(
                            {
                                "player": player,
                                "gw_id": gw_id,
                                "gw_offset": gw_offset,
                                "fixture": None,
                                "is_home": None,
                                "is_dgw": False,
                                "bd": None,
                            }
                        )
                else:
                    total_xMins = 0.0
                    total_xP = 0.0
                    is_dgw = len(player_fixtures) > 1
                    for f, is_home, opp_team in player_fixtures:
                        res = self.calculate_player_xp_breakdown(
                            player, f, is_home, opp_team, gw_offset=gw_offset
                        )
                        total_xMins += res["xMins"]
                        total_xP += res["total_xp"]
                        if collect_serving_pfp:
                            serving_pfp_payloads.append(
                                {
                                    "player": player,
                                    "gw_id": gw_id,
                                    "gw_offset": gw_offset,
                                    "fixture": f,
                                    "is_home": is_home,
                                    "is_dgw": is_dgw,
                                    "bd": res,
                                }
                            )

                key = (player.id, gw_id, source)
                proj = existing_projs.get(key)

                if not proj:
                    proj = PlayerProjection(
                        player_id=player.id,
                        gameweek_id=gw_id,
                        source=source
                    )
                    self.db.add(proj)
                    existing_projs[key] = proj

                proj.expected_minutes = round(total_xMins, 1)
                proj.expected_points = round(total_xP, 2)
                proj.updated_at = datetime.utcnow()
                saved_count += 1

        now_utc = datetime.utcnow()
        if collect_serving_pfp and serving_pfp_payloads:
            self._persist_serving_probability_snapshot(
                start_gw=start_gw,
                end_gw=end_gw,
                payloads=serving_pfp_payloads,
                now_utc=now_utc,
            )

        self._upsert_sync_state(
            key="projections",
            sync_status="HEALTHY",
            error_message=None,
            synced_at=now_utc,
        )
        self._upsert_sync_state(
            key="projections_anchor",
            sync_status="HEALTHY",
            error_message=f"{start_gw}:{end_gw}",
            synced_at=now_utc,
        )

        self.db.commit()
        logger.info(f"Successfully updated {saved_count} projection records across GW{start_gw}-{end_gw} (anchor_gw={start_gw}).")
        return saved_count

    def _persist_serving_probability_snapshot(
        self,
        start_gw: int,
        end_gw: int,
        payloads: List[Dict[str, Any]],
        now_utc: datetime,
        season: str = "2026-27",
    ) -> str:
        """
        Persist current-gameweek fixture probabilities (p_start, p_60_plus, p_zero) and
        component outputs in append-only prediction_runs + player_fixture_predictions as a
        non-canonical PRODUCTION_SERVING_SNAPSHOT (isolated from VERIFIED_PRE_DEADLINE
        evaluation archives; zero schema migrations required).
        """
        run_id = f"{season}_gw{start_gw:02d}_serving_{uuid.uuid4().hex[:10]}"
        gw_obj = self.db.query(Gameweek).filter(Gameweek.id == start_gw).first()
        deadline_utc = gw_obj.deadline_time if gw_obj else None

        cfg_obj = {
            "anchor_gw": int(start_gw),
            "end_gw": int(end_gw),
            "season": season,
            "wave": "p5b_wave3a",
            "minutes_model": "expected_minutes_v1_w3a_observed_evidence",
            "cs_model": ANALYTICAL_CS_MODEL_VERSION,
            "attacking_model": ATTACKING_MODEL_VERSION,
            "calibration_policy": CALIBRATION_POLICY_VERSION,
        }
        cfg_json = json.dumps(cfg_obj, sort_keys=True)
        cfg_sha = hashlib.sha256(cfg_json.encode("utf-8")).hexdigest()

        run = PredictionRun(
            run_id=run_id,
            season=season,
            anchor_gw=int(start_gw),
            end_gw=int(end_gw),
            run_type=SERVING_SNAPSHOT_RUN_TYPE,
            validity_tier=SERVING_SNAPSHOT_VALIDITY_TIER,
            is_canonical_champion=False,
            is_verified_pre_deadline=False,
            is_finalized=False,
            created_at_utc=now_utc,
            gw_deadline_utc=deadline_utc,
            finalized_at_utc=None,
            rows_written=0,
            model_version=settings.MODEL_VERSION,
            calibration_version="p5b_wave3a_w3a_minutes_eb_attack_def_saves",
            model_artifacts_sha256_json="{}",
            source_fingerprint_sha256="",
            git_commit_sha=None,
            git_dirty=True,
            config_sha256=cfg_sha,
            config_json=cfg_json,
            notes="Serving runtime probability & component snapshot generated by ProjectionEngine.run_projections.",
        )
        self.db.add(run)
        self.db.flush()

        pfp_rows: List[PlayerFixturePrediction] = []
        seen_keys = set()
        for item in payloads:
            p = item["player"]
            gw_id = int(item["gw_id"])
            gw_offset = int(item["gw_offset"])
            fx = item["fixture"]
            is_home = item["is_home"]
            is_dgw = bool(item["is_dgw"])
            bd = item["bd"]

            fx_id = int(fx.id) if fx is not None else 0
            pk = (int(p.id), gw_id, fx_id)
            if pk in seen_keys:
                continue
            seen_keys.add(pk)

            if fx is None or bd is None:
                pfp_rows.append(
                    PlayerFixturePrediction(
                        run_id=run_id,
                        player_id=int(p.id),
                        gameweek_id=gw_id,
                        fixture_id=0,
                        season=season,
                        horizon_offset=gw_offset,
                        team_id=int(p.team_id),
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
                )
            else:
                opp_id = int(fx.team_a_id if is_home else fx.team_h_id)
                fdr = fx.team_h_difficulty if is_home else fx.team_a_difficulty
                pfp_rows.append(
                    PlayerFixturePrediction(
                        run_id=run_id,
                        player_id=int(p.id),
                        gameweek_id=gw_id,
                        fixture_id=fx_id,
                        season=season,
                        horizon_offset=gw_offset,
                        team_id=int(p.team_id),
                        opponent_team_id=opp_id,
                        is_home=bool(is_home),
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
                        feature_snapshot_hash=cfg_sha[:16],
                    )
                )

        self.db.bulk_save_objects(pfp_rows)
        run.rows_written = len(pfp_rows)
        run.finalized_at_utc = now_utc
        run.is_finalized = True
        return run_id
