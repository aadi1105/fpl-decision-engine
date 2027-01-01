import os
import pickle
import logging
import numpy as np
import pandas as pd
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger("minutes_predictor")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_MODEL_DIR = os.path.abspath(os.path.join(_PROJECT_ROOT, "models"))
MODEL_DIR = os.getenv("FPL_MODELS_DIR") or DEFAULT_MODEL_DIR
FEATURE_COLS = [
    'price', 'fixture_difficulty',
    'team_attack_rating', 'team_defence_rating',
    'opponent_attack_rating', 'opponent_defence_rating',
    'home_away_is_home',
    'minutes_last_1', 'minutes_last_3', 'minutes_last_5', 'minutes_last_10',
    'starts_last_1', 'starts_last_3', 'starts_last_5', 'starts_last_10',
    'appearances_last_5', 'bench_appearances_last_5', 'unused_substitute_last_5',
    'average_minutes_last_5', 'average_minutes_last_10',
    'days_since_last_match', 'matches_in_previous_14_days', 'matches_in_previous_21_days',
    'fixture_congestion',
    'pos_DEF', 'pos_MID', 'pos_FWD'
]

# Neutral constant used for the legacy 'price' feature column in serialized LightGBM models
# so player price never influences raw ML starting-probability or expected-minutes outputs.
NEUTRAL_PRICE_FEATURE = 5.0

# Conservative position-aware priors (expected_minutes, p_start, p_60_plus, p_zero)
# used ONLY for genuine cold starts with insufficient observed club-match history.
POSITION_NO_EVIDENCE_PRIORS: Dict[str, Tuple[float, float, float, float]] = {
    "GKP": (10.0, 0.08, 0.06, 0.85),
    "DEF": (16.0, 0.14, 0.09, 0.68),
    "MID": (15.0, 0.12, 0.07, 0.70),
    "FWD": (14.0, 0.11, 0.06, 0.72),
}


def coerce_coherent_minutes_probs(
    p_start: float,
    p_60_plus: float,
    p_zero: float,
    expected_minutes: float,
    decimals: int = 3,
) -> Tuple[float, float, float]:
    """
    Enforce exact bounds and probabilistic coherence post-rounding:
      - If expected_minutes <= 0.0 -> (0.0, 0.0, 1.0)
      - 0.0 <= p_start, p_60_plus, p_zero <= 1.0
      - p_start + p_zero <= 1.0
      - p_60_plus <= 1.0 - p_zero
    """
    if float(expected_minutes) <= 0.0:
        return 0.0, 0.0, 1.0

    ps = max(0.0, min(1.0, float(p_start)))
    pz = max(0.0, min(1.0, float(p_zero)))
    tot = ps + pz
    if tot > 1.0:
        ps = ps / tot
        pz = pz / tot
    p60 = max(0.0, min(1.0 - pz, float(p_60_plus)))

    ps_r = round(ps, decimals)
    pz_r = round(pz, decimals)
    if ps_r + pz_r > 1.0:
        pz_r = round(max(0.0, 1.0 - ps_r), decimals)
    p60_r = round(min(p60, max(0.0, 1.0 - pz_r)), decimals)
    return ps_r, p60_r, pz_r


class MinutesPredictor:
    """
    Production Inference Wrapper for Expected Minutes & Availability ML Models.
    Includes safe automatic fallback to deterministic baseline if models fail.
    """
    def __init__(self, model_dir: Optional[str] = None):
        self.model_dir = model_dir if model_dir is not None else (os.getenv("FPL_MODELS_DIR") or DEFAULT_MODEL_DIR)
        self.m_start = None
        self.m_mins = None
        self.m_60 = None
        self.m_0 = None
        self.is_loaded = False
        self._load_models()

    def _load_models(self):
        try:
            v2_path = os.path.join(self.model_dir, "expected_minutes_v2.pkl")
            p_start_path = os.path.join(self.model_dir, "minutes_start_v1.pkl")
            p_mins_path = os.path.join(self.model_dir, "minutes_regression_v1.pkl")
            p_60_path = os.path.join(self.model_dir, "minutes_60plus_v1.pkl")
            p_0_path = os.path.join(self.model_dir, "minutes_zero_v1.pkl")

            if os.path.exists(v2_path) and os.path.exists(p_start_path) and os.path.exists(p_mins_path):
                with open(v2_path, "rb") as f: self.v2_cfg = pickle.load(f)
                with open(p_start_path, "rb") as f: self.m_start = pickle.load(f)
                with open(p_mins_path, "rb") as f: self.m_mins = pickle.load(f)
                with open(p_60_path, "rb") as f: self.m_60 = pickle.load(f)
                with open(p_0_path, "rb") as f: self.m_0 = pickle.load(f)
                self.is_loaded = True
                self.model_version = "expected_minutes_v2"
                logger.info("Successfully loaded Expected Minutes v2 production model.")
            elif (os.path.exists(p_start_path) and os.path.exists(p_mins_path) and
                os.path.exists(p_60_path) and os.path.exists(p_0_path)):
                with open(p_start_path, "rb") as f: self.m_start = pickle.load(f)
                with open(p_mins_path, "rb") as f: self.m_mins = pickle.load(f)
                with open(p_60_path, "rb") as f: self.m_60 = pickle.load(f)
                with open(p_0_path, "rb") as f: self.m_0 = pickle.load(f)
                self.is_loaded = True
                self.model_version = "expected_minutes_v1"
                logger.info("Successfully loaded Expected Minutes v1 model.")
            else:
                logger.warning("ML model pickle files missing. Fallback enabled.")
            if self.is_loaded:
                for m in (self.m_start, self.m_mins, self.m_60, self.m_0):
                    if m is not None:
                        try:
                            m.set_params(n_jobs=1)
                        except Exception:
                            pass
        except Exception as e:
            logger.error(f"Failed to load ML models: {e}. Fallback enabled.")
            self.is_loaded = False

    @staticmethod
    def _resolve_position_key(pdata: Dict[str, Any]) -> str:
        """Resolve player position from explicit position string or one-hot flags."""
        pos_str = str(pdata.get("position", pdata.get("element_type", "")) or "").upper()
        if pos_str in POSITION_NO_EVIDENCE_PRIORS:
            return pos_str
        if float(pdata.get("pos_DEF", 0.0) or 0.0) > 0.0:
            return "DEF"
        if float(pdata.get("pos_MID", 0.0) or 0.0) > 0.0:
            return "MID"
        if float(pdata.get("pos_FWD", 0.0) or 0.0) > 0.0:
            return "FWD"
        return "GKP"

    def _compute_role_evidence_and_priors(
        self, pdata: Dict[str, Any]
    ) -> Tuple[float, float, float, float, float]:
        """
        Compute observed-match evidence weight w_evidence in [0.0, 1.0] and conservative,
        non-price role/position priors (prior_mins, prior_p_start, prior_p_60, prior_p_zero).

        Wave 3A (R-02): Evidence strength is derived from OBSERVED prior club matches,
        not appearances alone. An unused substitute in an observed match is genuine
        non-appearance evidence rather than a cold start; POSITION_NO_EVIDENCE_PRIORS
        are retained strictly for genuine cold starts (<5 observed matches).
        Price is never used as a source of starting-probability or expected-minutes evidence.
        """
        mins_last_5 = max(0.0, float(pdata.get("minutes_last_5", 0.0) or 0.0))
        starts_last_5 = max(0.0, float(pdata.get("starts_last_5", 0.0) or 0.0))
        apps_last_5 = max(starts_last_5, float(pdata.get("appearances_last_5", starts_last_5) or 0.0))
        unused_last_5 = max(0.0, float(pdata.get("unused_substitute_last_5", 0.0) or 0.0))

        used_actuals_log = pdata.get("used_actuals_log")
        n_prior_matches = pdata.get("n_prior_matches")
        if n_prior_matches is not None and used_actuals_log is not False:
            sample_games = min(5.0, max(0.0, float(n_prior_matches)))
        elif used_actuals_log is False:
            # Cold-start DB without player_fixture_actuals: keep conservative appearance-based shrinkage
            sample_games = min(5.0, max(apps_last_5, starts_last_5, mins_last_5 / 90.0))
        else:
            # Direct call / batch call without explicit n_prior_matches: count observed matches
            # (appearances + unused substitutes) so observed non-appearances are not treated as cold starts
            sample_games = min(5.0, max(apps_last_5 + unused_last_5, starts_last_5, mins_last_5 / 90.0))

        w_evidence = sample_games / 5.0

        pos_key = self._resolve_position_key(pdata)
        base_mins, base_p_start, base_p_60, base_p_zero = POSITION_NO_EVIDENCE_PRIORS[pos_key]

        # Incorporate extended 6-10 GW playing history when available (without touching price)
        mins_last_10 = max(mins_last_5, float(pdata.get("minutes_last_10", mins_last_5) or 0.0))
        starts_last_10 = max(starts_last_5, float(pdata.get("starts_last_10", starts_last_5) or 0.0))
        prior_window_starts = min(5.0, max(0.0, starts_last_10 - starts_last_5))
        prior_window_mins = min(450.0, max(0.0, mins_last_10 - mins_last_5))
        extra_sample_10 = min(5.0, max(prior_window_starts, prior_window_mins / 90.0))

        if extra_sample_10 > 0.0:
            w_hist = min(0.35, extra_sample_10 / 10.0)
            hist_p_start = float(np.clip(prior_window_starts / 5.0, base_p_start, 0.85))
            hist_mins = float(np.clip(prior_window_mins / 5.0, base_mins, 80.0))
            hist_p_60 = float(np.clip(hist_p_start * 0.85, base_p_60, hist_p_start))
            hist_p_zero = float(np.clip(1.0 - max(hist_p_start, extra_sample_10 / 5.0), 0.10, base_p_zero))

            prior_mins = (1.0 - w_hist) * base_mins + (w_hist * hist_mins)
            prior_p_start = (1.0 - w_hist) * base_p_start + (w_hist * hist_p_start)
            prior_p_60 = (1.0 - w_hist) * base_p_60 + (w_hist * hist_p_60)
            prior_p_zero = (1.0 - w_hist) * base_p_zero + (w_hist * hist_p_zero)
        else:
            prior_mins, prior_p_start, prior_p_60, prior_p_zero = (
                base_mins,
                base_p_start,
                base_p_60,
                base_p_zero,
            )

        return w_evidence, prior_mins, prior_p_start, prior_p_60, prior_p_zero

    def get_fallback_prediction(self, pdata: Dict[str, Any]) -> Dict[str, Any]:
        """Compute deterministic baseline availability predictions as fallback."""
        mins_last_5 = max(0.0, float(pdata.get("minutes_last_5", pdata.get("average_minutes_last_5", 0.0) * 5.0) or 0.0))
        starts_last_5 = max(0.0, float(pdata.get("starts_last_5", 0.0) or 0.0))
        apps_last_5 = max(starts_last_5, float(pdata.get("appearances_last_5", starts_last_5) or 0.0))
        unused = max(0.0, float(pdata.get("unused_substitute_last_5", 0.0) or 0.0))

        w_evidence, prior_mins, prior_p_start, prior_p_60, prior_p_zero = (
            self._compute_role_evidence_and_priors(pdata)
        )
        observed_games = max(1.0, w_evidence * 5.0)

        p_start = float(np.clip((w_evidence * (starts_last_5 / 5.0)) + ((1.0 - w_evidence) * prior_p_start), 0.05, 0.95))
        p_60 = float(np.clip((w_evidence * (starts_last_5 / 5.0)) + ((1.0 - w_evidence) * prior_p_60), 0.05, 0.95))
        p_0 = float(np.clip((w_evidence * (unused / 5.0)) + ((1.0 - w_evidence) * prior_p_zero), 0.05, 0.95))

        if w_evidence <= 0.0 and "average_minutes_last_5" in pdata and float(pdata["average_minutes_last_5"] or 0.0) > 0.0:
            avg_mins = float(pdata["average_minutes_last_5"])
        else:
            avg_mins = (w_evidence * (mins_last_5 / observed_games)) + ((1.0 - w_evidence) * prior_mins)

        exp_mins = round(min(90.0, max(0.0, avg_mins)), 1)
        p_start, p_60, p_0 = coerce_coherent_minutes_probs(p_start, p_60, p_0, exp_mins, decimals=3)

        return {
            "expected_minutes": exp_mins,
            "p_start": p_start,
            "p_60_plus": p_60,
            "p_zero": p_0,
            "model_version": "expected_minutes_baseline_v1",
            "used_fallback": True
        }

    def _apply_role_evidence_shrinkage(
        self,
        raw_mins: float,
        raw_p_start: float,
        raw_p_60: float,
        raw_p_0: float,
        pdata: Dict[str, Any]
    ) -> Tuple[float, float, float, float]:
        """
        Empirical Role Evidence Shrinkage:
        Shrinks raw ML predictions towards a conservative, position-and-history-aware
        prior when recent current-club role evidence is sparse. Never uses player price.
        """
        w_evidence, prior_mins, prior_p_start, prior_p_60, prior_p_zero = (
            self._compute_role_evidence_and_priors(pdata)
        )

        calibrated_mins = (w_evidence * raw_mins) + ((1.0 - w_evidence) * prior_mins)
        calibrated_p_start = (w_evidence * raw_p_start) + ((1.0 - w_evidence) * prior_p_start)
        calibrated_p_60 = (w_evidence * raw_p_60) + ((1.0 - w_evidence) * prior_p_60)
        calibrated_p_zero = (w_evidence * raw_p_0) + ((1.0 - w_evidence) * prior_p_zero)

        return calibrated_mins, calibrated_p_start, calibrated_p_60, calibrated_p_zero

    def predict(self, pdata: Dict[str, Any]) -> Dict[str, Any]:
        """Predict expected minutes and availability probabilities using ML models or fallback."""
        if not self.is_loaded:
            return self.get_fallback_prediction(pdata)

        try:
            w_evidence, prior_mins, prior_p_start, prior_p_60, prior_p_zero = (
                self._compute_role_evidence_and_priors(pdata)
            )
            if w_evidence <= 0.0:
                exp_mins = round(min(90.0, max(0.0, prior_mins)), 1)
                p_start, p_60, p_0 = coerce_coherent_minutes_probs(
                    prior_p_start, prior_p_60, prior_p_zero, exp_mins, decimals=3
                )
                return {
                    "expected_minutes": exp_mins,
                    "p_start": p_start,
                    "p_60_plus": p_60,
                    "p_zero": p_0,
                    "model_version": "expected_minutes_v1",
                    "used_fallback": False,
                }

            # Construct feature DataFrame with smart rolling feature imputation
            mins_5 = float(pdata.get("minutes_last_5", pdata.get("average_minutes_last_5", 0.0) * 5.0))
            starts_5 = float(pdata.get("starts_last_5", 0.0))
            apps_5 = float(pdata.get("appearances_last_5", starts_5))

            feat_dict = {}
            for col in FEATURE_COLS:
                if col == 'price':
                    feat_dict[col] = [NEUTRAL_PRICE_FEATURE]
                elif col in pdata:
                    feat_dict[col] = [float(pdata[col])]
                elif col == 'minutes_last_1':
                    feat_dict[col] = [float(min(90.0, pdata.get('average_minutes_last_5', mins_5 / max(1.0, apps_5))))]
                elif col == 'minutes_last_3':
                    feat_dict[col] = [float(min(270.0, mins_5 * 0.6))]
                elif col == 'minutes_last_10':
                    feat_dict[col] = [float(mins_5 * 2.0)]
                elif col == 'starts_last_1':
                    feat_dict[col] = [1.0 if starts_5 >= 1.0 else 0.0]
                elif col == 'starts_last_3':
                    feat_dict[col] = [float(min(3.0, starts_5 * 0.6))]
                elif col == 'starts_last_10':
                    feat_dict[col] = [float(starts_5 * 2.0)]
                elif col == 'average_minutes_last_5':
                    feat_dict[col] = [float(mins_5 / max(1.0, apps_5)) if apps_5 > 0 else 0.0]
                elif col == 'average_minutes_last_10':
                    feat_dict[col] = [float(mins_5 / max(1.0, apps_5)) if apps_5 > 0 else 0.0]
                elif col == 'appearances_last_5':
                    feat_dict[col] = [apps_5]
                elif col == 'minutes_last_5':
                    feat_dict[col] = [mins_5]
                elif col == 'starts_last_5':
                    feat_dict[col] = [starts_5]
                else:
                    feat_dict[col] = [0.0]

            df_feat = pd.DataFrame(feat_dict)

            # Predict raw ML outcomes
            raw_p_start = float(np.clip(self.m_start.predict_proba(df_feat)[:, 1][0], 0.0, 1.0))
            raw_mins = float(np.clip(self.m_mins.predict(df_feat)[0], 0.0, 90.0))
            raw_p_60 = float(np.clip(self.m_60.predict_proba(df_feat)[:, 1][0], 0.0, 1.0))
            raw_p_0 = float(np.clip(self.m_0.predict_proba(df_feat)[:, 1][0], 0.0, 1.0))

            # Apply Observed-Match Evidence Shrinkage (w_evidence == 1.0 when >=5 observed matches)
            exp_mins, p_start, p_60, p_0 = self._apply_role_evidence_shrinkage(
                raw_mins, raw_p_start, raw_p_60, raw_p_0, pdata
            )
            exp_mins_r = round(min(90.0, max(0.0, exp_mins)), 1)
            p_start_r, p_60_r, p_0_r = coerce_coherent_minutes_probs(
                p_start, p_60, p_0, exp_mins_r, decimals=3
            )

            return {
                "expected_minutes": exp_mins_r,
                "p_start": p_start_r,
                "p_60_plus": p_60_r,
                "p_zero": p_0_r,
                "model_version": "expected_minutes_v1",
                "used_fallback": False
            }
        except Exception as e:
            logger.error(f"Inference error for player data: {e}. Utilizing fallback.")
            return self.get_fallback_prediction(pdata)

    def predict_batch(self, df: pd.DataFrame) -> pd.DataFrame:
        """Vectorized batch prediction of expected minutes & availability for a DataFrame."""
        if not self.is_loaded:
            df_res = df.copy()
            exp_mins_list = []
            p_start_list = []
            p_60_list = []
            p_0_list = []
            for _, row in df_res.iterrows():
                row_dict = row.to_dict()
                fb = self.get_fallback_prediction(row_dict)
                exp_mins_list.append(fb["expected_minutes"])
                p_start_list.append(fb["p_start"])
                p_60_list.append(fb["p_60_plus"])
                p_0_list.append(fb["p_zero"])
            df_res["expected_minutes_v1"] = exp_mins_list
            df_res["p_start"] = p_start_list
            df_res["p_60_plus"] = p_60_list
            df_res["p_zero"] = p_0_list
            return df_res

        df_res = df.copy()
        feat_df = pd.DataFrame(index=df_res.index)
        for c in FEATURE_COLS:
            if c == 'price':
                feat_df[c] = NEUTRAL_PRICE_FEATURE
            elif c in df_res.columns:
                feat_df[c] = df_res[c].astype(float)
            elif c == 'home_away_is_home':
                home_series = df_res['home_away'] if 'home_away' in df_res.columns else pd.Series(['H'] * len(df_res), index=df_res.index)
                feat_df[c] = (home_series == 'H').astype(float)
            elif c.startswith('pos_'):
                pos_target = c.replace('pos_', '')
                pos_series = df_res['position'] if 'position' in df_res.columns else pd.Series(['MID'] * len(df_res), index=df_res.index)
                feat_df[c] = (pos_series == pos_target).astype(float)
            else:
                feat_df[c] = 0.0

        p_start_raw = np.clip(self.m_start.predict_proba(feat_df)[:, 1], 0.0, 1.0)
        mins_raw = np.clip(self.m_mins.predict(feat_df), 0.0, 90.0)
        p_60_raw = np.clip(self.m_60.predict_proba(feat_df)[:, 1], 0.0, 1.0)
        p_0_raw = np.clip(self.m_0.predict_proba(feat_df)[:, 1], 0.0, 1.0)

        # Apply unified Role Evidence Shrinkage across batch rows (never using price)
        exp_mins_list = []
        p_start_list = []
        p_60_list = []
        p_0_list = []
        for idx, (_, row) in enumerate(df_res.iterrows()):
            row_dict = row.to_dict()
            for pos_col in ("pos_DEF", "pos_MID", "pos_FWD"):
                if pos_col not in row_dict and pos_col in feat_df.columns:
                    row_dict[pos_col] = float(feat_df.iloc[idx][pos_col])
            c_mins, c_start, c_60, c_0 = self._apply_role_evidence_shrinkage(
                float(mins_raw[idx]),
                float(p_start_raw[idx]),
                float(p_60_raw[idx]),
                float(p_0_raw[idx]),
                row_dict,
            )
            c_mins_r = round(min(90.0, max(0.0, c_mins)), 2)
            c_start_r, c_60_r, c_0_r = coerce_coherent_minutes_probs(
                c_start, c_60, c_0, c_mins_r, decimals=4
            )
            exp_mins_list.append(c_mins_r)
            p_start_list.append(c_start_r)
            p_60_list.append(c_60_r)
            p_0_list.append(c_0_r)

        df_res["expected_minutes_v1"] = exp_mins_list
        df_res["p_start"] = p_start_list
        df_res["p_60_plus"] = p_60_list
        df_res["p_zero"] = p_0_list

        return df_res
