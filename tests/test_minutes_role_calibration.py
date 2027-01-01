import pytest
import pandas as pd
import numpy as np
from backend.database import SessionLocal
from backend.ml.minutes_predictor import MinutesPredictor


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def test_price_not_proxy_for_starting():
    """Verify that a high/mid price player without playing evidence does NOT receive high P(start)."""
    predictor = MinutesPredictor()

    # Player with high price £6.0m but 0 playing evidence
    pdata_sparse = {
        'price': 6.0,
        'fixture_difficulty': 3,
        'team_attack_rating': 1200.0,
        'team_defence_rating': 1200.0,
        'opponent_attack_rating': 1000.0,
        'opponent_defence_rating': 1000.0,
        'home_away_is_home': 1.0,
        'minutes_last_5': 0.0,
        'starts_last_5': 0.0,
        'appearances_last_5': 0.0,
        'average_minutes_last_5': 0.0,
        'pos_MID': 1.0
    }

    res = predictor.predict(pdata_sparse)
    assert res['p_start'] <= 0.25, f"Expected P(start) <= 0.25 for 0 evidence, got {res['p_start']}"
    assert res['expected_minutes'] <= 35.0, f"Expected xMins <= 35.0 for 0 evidence, got {res['expected_minutes']}"

def test_established_starters_retain_high_minutes():
    """Verify that established starters with full playing evidence retain >70 xMins and high P(start)."""
    predictor = MinutesPredictor()

    pdata_starter = {
        'price': 15.0,
        'fixture_difficulty': 2,
        'team_attack_rating': 1300.0,
        'team_defence_rating': 1200.0,
        'opponent_attack_rating': 900.0,
        'opponent_defence_rating': 900.0,
        'home_away_is_home': 1.0,
        'minutes_last_1': 90.0,
        'minutes_last_3': 270.0,
        'minutes_last_5': 450.0,
        'minutes_last_10': 900.0,
        'starts_last_1': 1.0,
        'starts_last_3': 3.0,
        'starts_last_5': 5.0,
        'starts_last_10': 10.0,
        'appearances_last_5': 5.0,
        'average_minutes_last_5': 90.0,
        'pos_FWD': 1.0
    }

    res = predictor.predict(pdata_starter)
    assert res['p_start'] >= 0.70, f"Expected P(start) >= 0.70 for starter, got {res['p_start']}"
    assert res['expected_minutes'] >= 65.0, f"Expected xMins >= 65.0 for starter, got {res['expected_minutes']}"

def test_role_evidence_shrinkage_gradient():
    """Verify that role evidence weight smooths monotonically as playing sample increases."""
    predictor = MinutesPredictor()

    xMins_list = []
    for apps in [0.0, 1.0, 3.0, 5.0]:
        pdata = {
            'price': 5.5,
            'fixture_difficulty': 3,
            'team_attack_rating': 1100.0,
            'team_defence_rating': 1100.0,
            'opponent_attack_rating': 1000.0,
            'opponent_defence_rating': 1000.0,
            'home_away_is_home': 1.0,
            'minutes_last_1': 75.0 if apps > 0 else 0.0,
            'minutes_last_3': min(270.0, apps * 75.0),
            'minutes_last_5': apps * 75.0,
            'starts_last_1': 1.0 if apps > 0 else 0.0,
            'starts_last_3': min(3.0, apps),
            'starts_last_5': apps,
            'appearances_last_5': apps,
            'average_minutes_last_5': 75.0 if apps > 0 else 0.0,
            'pos_MID': 1.0
        }
        res = predictor.predict(pdata)
        xMins_list.append(res['expected_minutes'])

    # Check strict monotonic increase as playing evidence increases
    for i in range(len(xMins_list) - 1):
        assert xMins_list[i] < xMins_list[i+1], f"Expected monotonic increase, got {xMins_list}"

def test_vectorized_batch_predict_shrinkage():
    """Verify vectorized predict_batch applies identical shrinkage rules."""
    predictor = MinutesPredictor()

    df = pd.DataFrame([
        {
            'player_id': 1,
            'price': 5.5,
            'appearances_last_5': 0.0,
            'minutes_last_5': 0.0,
            'starts_last_5': 0.0,
            'average_minutes_last_5': 0.0,
            'pos_MID': 1.0
        },
        {
            'player_id': 2,
            'price': 5.5,
            'appearances_last_5': 5.0,
            'minutes_last_1': 90.0,
            'minutes_last_3': 270.0,
            'minutes_last_5': 450.0,
            'starts_last_1': 1.0,
            'starts_last_3': 3.0,
            'starts_last_5': 5.0,
            'average_minutes_last_5': 90.0,
            'pos_MID': 1.0
        }
    ])

    res_df = predictor.predict_batch(df)
    assert res_df.loc[0, 'expected_minutes_v1'] <= 35.0
    assert res_df.loc[1, 'expected_minutes_v1'] >= 35.0


def test_zero_appearances_and_zero_minutes_price_invariance():
    """
    Regression 1: Zero appearances and zero minutes — increasing price alone must NEVER
    increase starting probability or expected minutes across predict() and predict_batch().
    """
    predictor = MinutesPredictor()
    prices = [4.0, 4.5, 5.5, 6.5, 7.5, 9.0, 11.5, 14.5]

    for pos_col in ["pos_GKP", "pos_DEF", "pos_MID", "pos_FWD"]:
        single_p_starts = []
        single_mins = []
        batch_rows = []
        for idx, price in enumerate(prices):
            pdata = {
                "price": price,
                "fixture_difficulty": 3,
                "team_attack_rating": 1150.0,
                "team_defence_rating": 1150.0,
                "opponent_attack_rating": 1100.0,
                "opponent_defence_rating": 1100.0,
                "home_away_is_home": 1.0,
                "minutes_last_1": 0.0,
                "minutes_last_3": 0.0,
                "minutes_last_5": 0.0,
                "minutes_last_10": 0.0,
                "starts_last_1": 0.0,
                "starts_last_3": 0.0,
                "starts_last_5": 0.0,
                "starts_last_10": 0.0,
                "appearances_last_5": 0.0,
                "bench_appearances_last_5": 0.0,
                "unused_substitute_last_5": 5.0,
                "average_minutes_last_5": 0.0,
                "average_minutes_last_10": 0.0,
                "pos_DEF": 1.0 if pos_col == "pos_DEF" else 0.0,
                "pos_MID": 1.0 if pos_col == "pos_MID" else 0.0,
                "pos_FWD": 1.0 if pos_col == "pos_FWD" else 0.0,
            }
            res = predictor.predict(pdata)
            assert res["p_start"] <= 0.20, f"Zero-evidence {pos_col} at £{price}m got inflated p_start={res['p_start']}"
            assert res["expected_minutes"] <= 20.0, f"Zero-evidence {pos_col} at £{price}m got inflated xMins={res['expected_minutes']}"
            single_p_starts.append(res["p_start"])
            single_mins.append(res["expected_minutes"])

            row_copy = dict(pdata)
            row_copy["player_id"] = idx + 1
            batch_rows.append(row_copy)

        assert len(set(single_p_starts)) == 1, f"p_start varied with price for zero-evidence {pos_col}: {single_p_starts}"
        assert len(set(single_mins)) == 1, f"expected_minutes varied with price for zero-evidence {pos_col}: {single_mins}"

        batch_df = predictor.predict_batch(pd.DataFrame(batch_rows))
        assert batch_df["p_start"].nunique() == 1, f"predict_batch p_start varied with price for {pos_col}: {batch_df['p_start'].tolist()}"
        assert batch_df["expected_minutes_v1"].nunique() == 1, f"predict_batch xMins varied with price for {pos_col}: {batch_df['expected_minutes_v1'].tolist()}"


def test_identical_football_evidence_at_different_prices_equal_probabilities():
    """
    Regression 2: Identical football evidence at different prices must yield equal
    starting probabilities and expected minutes across zero, limited, and full samples.
    """
    predictor = MinutesPredictor()
    prices = [4.0, 5.0, 6.0, 7.5, 9.5, 13.0]

    profiles = [
        # Limited sample: 2 starts, 160 mins in last 5
        {
            "minutes_last_1": 80.0,
            "minutes_last_3": 160.0,
            "minutes_last_5": 160.0,
            "minutes_last_10": 240.0,
            "starts_last_1": 1.0,
            "starts_last_3": 2.0,
            "starts_last_5": 2.0,
            "starts_last_10": 3.0,
            "appearances_last_5": 2.0,
            "bench_appearances_last_5": 0.0,
            "unused_substitute_last_5": 3.0,
            "average_minutes_last_5": 80.0,
            "average_minutes_last_10": 80.0,
            "pos_DEF": 0.0,
            "pos_MID": 1.0,
            "pos_FWD": 0.0,
        },
        # Bench cameo sample: 0 starts, 3 sub apps, 45 mins in last 5
        {
            "minutes_last_1": 15.0,
            "minutes_last_3": 30.0,
            "minutes_last_5": 45.0,
            "minutes_last_10": 60.0,
            "starts_last_1": 0.0,
            "starts_last_3": 0.0,
            "starts_last_5": 0.0,
            "starts_last_10": 0.0,
            "appearances_last_5": 3.0,
            "bench_appearances_last_5": 3.0,
            "unused_substitute_last_5": 2.0,
            "average_minutes_last_5": 15.0,
            "average_minutes_last_10": 15.0,
            "pos_DEF": 0.0,
            "pos_MID": 0.0,
            "pos_FWD": 1.0,
        },
        # Full starter sample: 5 starts, 450 mins in last 5
        {
            "minutes_last_1": 90.0,
            "minutes_last_3": 270.0,
            "minutes_last_5": 450.0,
            "minutes_last_10": 900.0,
            "starts_last_1": 1.0,
            "starts_last_3": 3.0,
            "starts_last_5": 5.0,
            "starts_last_10": 10.0,
            "appearances_last_5": 5.0,
            "bench_appearances_last_5": 0.0,
            "unused_substitute_last_5": 0.0,
            "average_minutes_last_5": 90.0,
            "average_minutes_last_10": 90.0,
            "pos_DEF": 1.0,
            "pos_MID": 0.0,
            "pos_FWD": 0.0,
        },
    ]

    for profile in profiles:
        preds = []
        batch_rows = []
        for price in prices:
            pdata = {
                "price": price,
                "fixture_difficulty": 3,
                "team_attack_rating": 1200.0,
                "team_defence_rating": 1180.0,
                "opponent_attack_rating": 1100.0,
                "opponent_defence_rating": 1120.0,
                "home_away_is_home": 1.0,
                "days_since_last_match": 7.0,
                "matches_in_previous_14_days": 2.0,
                "matches_in_previous_21_days": 3.0,
                "fixture_congestion": 0.0,
                **profile,
            }
            preds.append(predictor.predict(pdata))
            batch_rows.append(pdata)

        first = preds[0]
        for other in preds[1:]:
            assert other["p_start"] == first["p_start"]
            assert other["p_60_plus"] == first["p_60_plus"]
            assert other["p_zero"] == first["p_zero"]
            assert other["expected_minutes"] == first["expected_minutes"]

        batch_df = predictor.predict_batch(pd.DataFrame(batch_rows))
        assert batch_df["p_start"].nunique() == 1
        assert batch_df["p_60_plus"].nunique() == 1
        assert batch_df["p_zero"].nunique() == 1
        assert batch_df["expected_minutes_v1"].nunique() == 1


def test_role_and_history_differentiation_without_price():
    """
    Regression 3 & 4: Players are differentiated by legitimate football evidence
    (position role, extended 6-10 GW starts/minutes, bench cameo vs starter) rather than
    arbitrarily receiving a single flat probability or relying on price.
    """
    predictor = MinutesPredictor()

    # Different positions with 0 recent appearances have distinct conservative role priors
    pos_p_starts = {}
    for pos, flags in [
        ("GKP", {"pos_DEF": 0.0, "pos_MID": 0.0, "pos_FWD": 0.0}),
        ("DEF", {"pos_DEF": 1.0, "pos_MID": 0.0, "pos_FWD": 0.0}),
        ("MID", {"pos_DEF": 0.0, "pos_MID": 1.0, "pos_FWD": 0.0}),
        ("FWD", {"pos_DEF": 0.0, "pos_MID": 0.0, "pos_FWD": 1.0}),
    ]:
        res = predictor.predict({"price": 5.0, "minutes_last_5": 0.0, "starts_last_5": 0.0, "appearances_last_5": 0.0, **flags})
        pos_p_starts[pos] = res["p_start"]

    assert len(set(pos_p_starts.values())) == 4, f"Expected distinct positional priors, got {pos_p_starts}"

    # Player with 0 appearances in last 5 GWs but 4 starts / 360 mins in GWs 6-10
    # receives higher conservative prior than a player with 0 appearances across all 10 GWs
    no_hist = predictor.predict({
        "price": 5.0,
        "minutes_last_5": 0.0,
        "minutes_last_10": 0.0,
        "starts_last_5": 0.0,
        "starts_last_10": 0.0,
        "appearances_last_5": 0.0,
        "pos_MID": 1.0,
    })
    with_hist_10 = predictor.predict({
        "price": 5.0,
        "minutes_last_5": 0.0,
        "minutes_last_10": 360.0,
        "starts_last_5": 0.0,
        "starts_last_10": 4.0,
        "appearances_last_5": 0.0,
        "pos_MID": 1.0,
    })
    assert with_hist_10["p_start"] > no_hist["p_start"]
    assert with_hist_10["expected_minutes"] > no_hist["expected_minutes"]


def test_missing_or_incomplete_data_returns_safe_conservative_estimate():
    """
    Regression 5: Missing or incomplete data returns a safe, explainable conservative
    estimate without manufacturing evidence from price (both ML and fallback modes).
    """
    predictor = MinutesPredictor()

    res_empty = predictor.predict({})
    res_high_price_only = predictor.predict({"price": 13.5})
    res_low_price_only = predictor.predict({"price": 4.0})

    assert res_empty["p_start"] <= 0.20
    assert res_empty["expected_minutes"] <= 20.0
    assert res_high_price_only["p_start"] == res_low_price_only["p_start"] == res_empty["p_start"]
    assert res_high_price_only["expected_minutes"] == res_low_price_only["expected_minutes"] == res_empty["expected_minutes"]

    # Also verify fallback mode directly
    fb_high = predictor.get_fallback_prediction({"price": 13.5, "pos_MID": 1.0})
    fb_low = predictor.get_fallback_prediction({"price": 4.0, "pos_MID": 1.0})
    assert fb_high["p_start"] == fb_low["p_start"] <= 0.20
    assert fb_high["expected_minutes"] == fb_low["expected_minutes"] <= 20.0


def test_downstream_expected_minutes_and_xp_propagation(db):
    """
    Regression 6: Confirm that corrected starting probability and expected minutes
    propagate into ProjectionEngine.calculate_expected_minutes() and calculate_player_xp_breakdown()
    so price alone never inflates a zero-minute player's xMins or appearance xP.
    """
    from backend.projections.engine import ProjectionEngine
    from backend.models import Player, Fixture, Team

    engine = ProjectionEngine(db)
    team_h = db.query(Team).filter(Team.id == 1).first()
    team_a = db.query(Team).filter(Team.id == 2).first()
    fixture = Fixture(
        id=999901,
        event_id=8,
        team_h_id=team_h.id if team_h else 1,
        team_a_id=team_a.id if team_a else 2,
        team_h_difficulty=3,
        team_a_difficulty=3,
    )

    cheap_zero = Player(
        id=999901,
        web_name="CheapZero",
        element_type="MID",
        team_id=fixture.team_h_id,
        now_cost=45,
        minutes=0,
        status="a",
        chance_of_playing_next_round=100,
        expected_goals=0.0,
        expected_assists=0.0,
        goals_scored=0,
        assists=0,
        bps=0,
        defensive_contributions=0,
    )
    expensive_zero = Player(
        id=999902,
        web_name="ExpensiveZero",
        element_type="MID",
        team_id=fixture.team_h_id,
        now_cost=105,
        minutes=0,
        status="a",
        chance_of_playing_next_round=100,
        expected_goals=0.0,
        expected_assists=0.0,
        goals_scored=0,
        assists=0,
        bps=0,
        defensive_contributions=0,
    )

    base_cheap = engine.calculate_expected_minutes(cheap_zero)
    base_expensive = engine.calculate_expected_minutes(expensive_zero)
    assert base_cheap == base_expensive <= 20.0

    bd_cheap = engine.calculate_player_xp_breakdown(cheap_zero, fixture, True, team_a, gw_offset=0)
    bd_expensive = engine.calculate_player_xp_breakdown(expensive_zero, fixture, True, team_a, gw_offset=0)

    assert bd_cheap["p_start"] == bd_expensive["p_start"] <= 0.20
    assert bd_cheap["p_60_plus"] == bd_expensive["p_60_plus"] <= 0.15
    assert bd_cheap["p_zero"] == bd_expensive["p_zero"] >= 0.60
    assert bd_cheap["xMins"] == bd_expensive["xMins"] <= 20.0
    assert bd_cheap["appearance_xp"] == bd_expensive["appearance_xp"]
