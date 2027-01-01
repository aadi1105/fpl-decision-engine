import math
import logging
from typing import Dict, Any

logger = logging.getLogger("defcon_predictor")

MODEL_VERSION = "defcon_v1_poisson"

class DEFCONPredictor:
    """Predictor wrapper for 2026/27 DEFCON Probability Poisson Model."""
    def __init__(self):
        self.version = MODEL_VERSION

    def calculate_poisson_probability(self, mean_lambda: float, threshold: int) -> float:
        """Calculate P(X >= threshold) for a Poisson distribution with parameter mean_lambda."""
        if mean_lambda <= 0.0:
            return 0.0

        prob_under_threshold = 0.0
        for k in range(threshold):
            prob_under_threshold += (math.pow(mean_lambda, k) * math.exp(-mean_lambda)) / math.factorial(k)

        prob_at_least_threshold = 1.0 - prob_under_threshold
        return round(min(0.85, max(0.0, prob_at_least_threshold)), 3)

    def predict(self, pdata: Dict[str, Any]) -> Dict[str, Any]:
        """
        Predict 2026/27 unconditional DEFCON hit probability (single minutes exposure scaling):
        - DEF: >= 10 combined Clearances, Blocks, Interceptions, Tackles (CBIT)
        - MID / FWD: >= 12 combined CBIT + Recoveries (CBIRT)

        In official 2026/27 FPL data, `player.defensive_contributions` already includes
        recoveries for MID/FWD (CBIRT), so no redundant recovery add-on is applied.
        Minutes exposure is applied ONCE here (conditional on appearance when p_zero is provided).
        """
        pos = pdata.get("position", "DEF")
        x_mins = max(0.0, float(pdata.get("expected_minutes_v1", 60.0)))
        if x_mins <= 0.0 or pos not in ("DEF", "MID", "FWD"):
            return {
                "defcon_probability": 0.0,
                "model_version": MODEL_VERSION,
                "used_fallback": False
            }

        p_zero = pdata.get("p_zero")
        if p_zero is not None:
            p_play = min(1.0, max(0.0, 1.0 - float(p_zero)))
            if p_play <= 0.0:
                return {
                    "defcon_probability": 0.0,
                    "model_version": MODEL_VERSION,
                    "used_fallback": False
                }
            cond_mins = min(90.0, x_mins / p_play)
        else:
            p_play = 1.0
            cond_mins = min(90.0, x_mins)

        mins_ratio = cond_mins / 90.0
        defcon90 = max(0.0, float(pdata.get("cbit90", 4.0)))
        opp_att_rating = float(pdata.get("opponent_attack_rating", 1000.0))
        cbit_multiplier = min(1.80, max(0.50, opp_att_rating / 1000.0))

        expected_actions = defcon90 * mins_ratio * cbit_multiplier
        threshold = 10 if pos == "DEF" else 12
        cond_prob = self.calculate_poisson_probability(expected_actions, threshold)
        defcon_prob = round(min(0.85, max(0.0, p_play * cond_prob)), 3)

        return {
            "defcon_probability": defcon_prob,
            "model_version": MODEL_VERSION,
            "used_fallback": False
        }
