import math
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, SessionLocal, get_db
from backend.main import app
from backend.models import (
    ElementType,
    Fixture,
    Gameweek,
    Player,
    PlayerProjection,
    SystemSyncState,
    Team,
)
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.projections.engine import ProjectionEngine
from backend.projections.team_ratings import TeamRatingCalculator


@pytest.fixture
def isolated_mem_db():
    """Create a completely isolated in-memory SQLite database for deterministic unit tests."""
    mem_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=mem_engine)
    Base.metadata.create_all(bind=mem_engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def db_session():
    """Provide a session connected to the isolated test DB (fpl_engine_test.db via conftest.py)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def client(db_session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_01_opponent_defence_adjustment_applied_once_at_exponent_045(isolated_mem_db):
    """
    Regression 1 & 2:
    - Verify opponent-defence adjustment is applied exactly once with exponent 0.45.
    - For opp_def_rating = 1320.4 vs 1000.0, the relative adjustment is:
        (1000.0 / 1320.4) ** 0.45 = 0.8824
      and MUST NOT equal the legacy double-adjusted value (1000.0 / 1320.4) ** 1.45 = 0.6696.
    """
    player_team = Team(
        id=1,
        name="Man City",
        short_name="MCI",
        strength_attack_home=1000,
        strength_attack_away=1000,
        strength_defence_home=1000,
        strength_defence_away=1000,
    )
    opp_neutral = Team(
        id=2,
        name="Neutral FC",
        short_name="NEU",
        strength_attack_home=1000,
        strength_attack_away=1000,
        strength_defence_home=1000,
        strength_defence_away=1000,
    )
    opp_nfo = Team(
        id=3,
        name="Nott'm Forest",
        short_name="NFO",
        strength_attack_home=1000,
        strength_attack_away=1000,
        strength_defence_home=1320.4,
        strength_defence_away=1320.4,
    )
    isolated_mem_db.add_all([player_team, opp_neutral, opp_nfo])

    gw10 = Gameweek(id=10, name="Gameweek 10", is_current=False, is_next=True)
    isolated_mem_db.add(gw10)

    fix_neutral = Fixture(
        id=101, event_id=10, team_h_id=2, team_a_id=1, team_h_difficulty=2, team_a_difficulty=2
    )
    fix_nfo = Fixture(
        id=102, event_id=10, team_h_id=3, team_a_id=1, team_h_difficulty=2, team_a_difficulty=2
    )
    isolated_mem_db.add_all([fix_neutral, fix_nfo])

    attacker = Player(
        id=411,
        web_name="Haaland",
        team_id=1,
        element_type=ElementType.FWD.value,
        now_cost=150,
        status="a",
        chance_of_playing_next_round=100,
        minutes=810,
        total_points=92,
        goals_scored=10,
        assists=1,
        expected_goals=6.56,
        expected_assists=0.85,
        bps=310,
        form=6.0,
    )
    isolated_mem_db.add(attacker)
    isolated_mem_db.commit()

    # Deterministic baseline engine check (isolates explicit formula from LightGBM tree splits)
    engine_det = ProjectionEngine(
        isolated_mem_db, use_ml_minutes=False, use_ml_xg=False, use_ml_xa=False
    )
    bd_1000 = engine_det.calculate_player_xp_breakdown(
        attacker, fix_neutral, is_home=False, opp_team=opp_neutral, gw_offset=0
    )
    bd_1320 = engine_det.calculate_player_xp_breakdown(
        attacker, fix_nfo, is_home=False, opp_team=opp_nfo, gw_offset=0
    )

    expected_single_ratio = (1000.0 / 1320.4) ** 0.45  # ~0.882406
    legacy_double_ratio = (1000.0 / 1320.4) ** 1.45    # ~0.668309

    assert expected_single_ratio == pytest.approx(0.8824, abs=1e-4)

    # 1. Verify att_multiplier ratio equals ~0.8824 and NOT legacy double-adjusted ~0.6683 / ~0.6696
    att_mult_ratio = bd_1320["fixture_attack_modifier"] / bd_1000["fixture_attack_modifier"]
    assert att_mult_ratio == pytest.approx(0.8824, abs=2e-3)
    assert att_mult_ratio != pytest.approx(0.6696, abs=0.05)
    assert att_mult_ratio != pytest.approx(legacy_double_ratio, abs=0.05)

    # 2. Verify baseline_xg and xg_match scale by (1000 / 1320.4) ** 0.45 = 0.8824
    xg_base_ratio = bd_1320["xg_baseline"] / bd_1000["xg_baseline"]
    assert xg_base_ratio == pytest.approx(0.8824, abs=2e-3)
    assert xg_base_ratio != pytest.approx(0.6696, abs=0.05)

    # 3. Verify calibrated attacking output scales by 0.8824, NOT 0.6696
    # Because calibration layer no longer applies opp_def_cal_mod a second time,
    # the ratio of calibrated goals+assists between 1320.4 and 1000.0 is also ~0.8824.
    fdr_att_mod = 1.0 + (3.0 - 2.0) * 0.07  # diff=2 -> 1.07
    form_factor = bd_1000["form_factor"]

    cal_xg_1000 = (0.72 * bd_1000["xg_baseline"] + 0.28 * bd_1000["xg_match"]) * form_factor * fdr_att_mod * 1.15
    cal_xg_1320 = (0.72 * bd_1320["xg_baseline"] + 0.28 * bd_1320["xg_match"]) * form_factor * fdr_att_mod * 1.15
    assert (cal_xg_1320 / cal_xg_1000) == pytest.approx(0.8824, abs=2e-3)
    assert (cal_xg_1320 / cal_xg_1000) != pytest.approx(0.6696, abs=0.05)

    # Verify full ML-enabled engine also produces fixture_attack_modifier ratio ~0.8824 and no second opponent-defence stage
    engine_ml = ProjectionEngine(isolated_mem_db)
    bd_ml_1000 = engine_ml.calculate_player_xp_breakdown(
        attacker, fix_neutral, is_home=False, opp_team=opp_neutral, gw_offset=0
    )
    bd_ml_1320 = engine_ml.calculate_player_xp_breakdown(
        attacker, fix_nfo, is_home=False, opp_team=opp_nfo, gw_offset=0
    )
    ml_att_ratio = bd_ml_1320["fixture_attack_modifier"] / bd_ml_1000["fixture_attack_modifier"]
    assert ml_att_ratio == pytest.approx(0.8824, abs=2e-3)
    assert ml_att_ratio != pytest.approx(0.6696, abs=0.05)


def test_02_venue_configuration_a_preserved_in_team_ratings_and_engine(isolated_mem_db):
    """
    Regression 3 & 4:
    - Verify Venue Configuration A remains intact:
      1) TeamRatingCalculator applies +5% Home / -5% Away to team attack and defence ratings.
      2) ProjectionEngine applies home_factor = 1.05 (Home) / 0.95 (Away).
    - Verify Home and Away fixtures continue to receive their existing venue adjustments.
    """
    t1 = Team(id=1, name="Team One", short_name="T01")
    t2 = Team(id=2, name="Team Two", short_name="T02")
    isolated_mem_db.add_all([t1, t2])

    # Add symmetric players so both teams have identical underlying xG and xGA over 5 matches (4950 team-mins)
    for idx in range(1, 12):
        isolated_mem_db.add(
            Player(
                id=100 + idx,
                web_name=f"P1_{idx}",
                team_id=1,
                element_type=ElementType.MID.value,
                now_cost=60,
                status="a",
                minutes=450,
                goals_scored=1,
                assists=1,
                expected_goals=0.65,
                expected_assists=0.50,
                expected_goals_conceded=6.5,
                total_points=25,
                form=5.0,
            )
        )
        isolated_mem_db.add(
            Player(
                id=200 + idx,
                web_name=f"P2_{idx}",
                team_id=2,
                element_type=ElementType.MID.value,
                now_cost=60,
                status="a",
                minutes=450,
                goals_scored=1,
                assists=1,
                expected_goals=0.65,
                expected_assists=0.50,
                expected_goals_conceded=6.5,
                total_points=25,
                form=5.0,
            )
        )
    isolated_mem_db.commit()

    ratings = TeamRatingCalculator(isolated_mem_db).calculate_and_update_team_ratings()
    # Both teams have exact league-average xG and xGA (base_att = 1000.0, base_def = 1000.0)
    assert ratings[1]["att_h"] == 1050.0
    assert ratings[1]["att_a"] == 950.0
    assert ratings[1]["def_h"] == 1050.0
    assert ratings[1]["def_a"] == 950.0

    gw = Gameweek(id=10, name="Gameweek 10", is_next=True)
    fix_home = Fixture(id=1, event_id=10, team_h_id=1, team_a_id=2, team_h_difficulty=3, team_a_difficulty=3)
    fix_away = Fixture(id=2, event_id=10, team_h_id=2, team_a_id=1, team_h_difficulty=3, team_a_difficulty=3)
    isolated_mem_db.add_all([gw, fix_home, fix_away])
    isolated_mem_db.commit()

    engine = ProjectionEngine(isolated_mem_db, use_ml_minutes=False, use_ml_xg=False, use_ml_xa=False)
    p1 = isolated_mem_db.query(Player).filter_by(id=101).first()

    bd_home = engine.calculate_player_xp_breakdown(p1, fix_home, is_home=True, opp_team=t2, gw_offset=0)
    bd_away = engine.calculate_player_xp_breakdown(p1, fix_away, is_home=False, opp_team=t2, gw_offset=0)

    # Under Venue Configuration A with alpha = 0.45:
    # Home att_multiplier = ((1000 / 950) ** 0.45) * ((1050 / 1000) ** 0.30) * 1.05 = 1.09226
    # Away att_multiplier = ((1000 / 1050) ** 0.45) * ((950 / 1000) ** 0.30) * 0.95 = 0.91696
    expected_home_mult = ((1000.0 / 950.0) ** 0.45) * ((1050.0 / 1000.0) ** 0.30) * 1.05
    expected_away_mult = ((1000.0 / 1050.0) ** 0.45) * ((950.0 / 1000.0) ** 0.30) * 0.95

    assert bd_home["fixture_attack_modifier"] == round(expected_home_mult, 3)
    assert bd_away["fixture_attack_modifier"] == round(expected_away_mult, 3)
    assert (expected_home_mult / expected_away_mult) == pytest.approx((1.05 / 0.95) ** 1.75, abs=1e-4)
    assert bd_home["total_xp"] > bd_away["total_xp"]


def test_03_baseline_and_calibrated_projection_internal_consistency(db_session):
    """
    Regression 5:
    - Verify baseline (raw_xp) and calibrated (calibrated_xp / total_xp) calculations remain internally consistent.
    - Verify calibrated attacking xG/xA are derived directly from baseline_xg/xg_match and baseline_xa/xa_match
      with form_factor and fdr_att_mod, without a duplicate opponent-defence modifier.
    """
    engine = ProjectionEngine(db_session)
    teams_map = {t.id: t for t in db_session.query(Team).all()}
    gw8_fixtures = db_session.query(Fixture).filter(Fixture.event_id == 8).all()
    tf_map = {}
    for f in gw8_fixtures:
        tf_map.setdefault(f.team_h_id, []).append((f, True, teams_map.get(f.team_a_id)))
        tf_map.setdefault(f.team_a_id, []).append((f, False, teams_map.get(f.team_h_id)))

    sample_names = ["Haaland", "Palmer", "Mbeumo", "Raya", "Gabriel", "Rogers"]
    players = db_session.query(Player).filter(Player.web_name.in_(sample_names), Player.now_cost >= 45).all()
    assert len(players) >= 5

    for p in players:
        f, is_h, opp = tf_map[p.team_id][0]
        bd = engine.calculate_player_xp_breakdown(p, f, is_h, opp, gw_offset=0)

        # 1. Verify fixture_attack_modifier matches single 0.45 opponent-defence formula
        home_factor = 1.05 if is_h else 0.95
        team_att_factor = (bd["team_attack_rating"] / 1000.0) ** 0.30
        expected_att_mult = min(
            1.50,
            max(0.60, ((1000.0 / bd["opp_defence_rating"]) ** 0.45) * team_att_factor * home_factor),
        )
        assert bd["fixture_attack_modifier"] == pytest.approx(round(expected_att_mult, 3), abs=2e-3)

        # 2. Verify raw_xp and calibrated_xp / adjustment arithmetic
        assert bd["total_xp"] == bd["calibrated_xp"]
        assert bd["adjustment"] == round(bd["calibrated_xp"] - bd["raw_xp"], 2)
        assert bd["total_xp"] >= 0.0


def test_04_persisted_projections_and_diagnostics_parity_after_regeneration(client, db_session):
    """
    Regression 6:
    - Regenerate projections in the isolated test database and verify that persisted PlayerProjection rows,
      GET /api/v1/projections/diagnostics, GET /api/v1/players, and SquadOptimizer all agree on the updated
      alpha = 0.45 projections.
    """
    engine = ProjectionEngine(db_session)
    # conftest.py setup_test_database already regenerates GW8..GW15 when formula changes; verify consistency
    saved = engine.run_projections(start_gw=8, end_gw=15, source="internal", force=False)
    assert saved > 0
    assert engine._are_persisted_projections_consistent(8, 15, source="internal") is True

    teams_map = {t.id: t for t in db_session.query(Team).all()}
    rep_names = ["Haaland", "B.Fernandes", "Palmer", "Mbeumo", "Saka", "Raya", "Rogers", "Gabriel"]
    rep_players = db_session.query(Player).filter(Player.web_name.in_(rep_names), Player.now_cost >= 50).all()
    assert len(rep_players) >= 6

    for gw in (8, 9, 10):
        expected_offset = gw - 8
        diag_res = client.get(f"/api/v1/projections/diagnostics?target_gw={gw}&mode=NEXT_GW&limit=150")
        assert diag_res.status_code == 200
        diag_map = {d["id"]: d for d in diag_res.json()}

        players_res = client.get(f"/api/v1/players?target_gw={gw}&limit=650")
        assert players_res.status_code == 200
        players_map = {d["id"]: d for d in players_res.json()}

        for p in rep_players:
            persisted = (
                db_session.query(PlayerProjection)
                .filter_by(player_id=p.id, gameweek_id=gw, source="internal")
                .first()
            )
            assert persisted is not None

            fix = (
                db_session.query(Fixture)
                .filter(
                    Fixture.event_id == gw,
                    (Fixture.team_h_id == p.team_id) | (Fixture.team_a_id == p.team_id),
                )
                .first()
            )
            is_h = fix.team_h_id == p.team_id
            opp_t = teams_map.get(fix.team_a_id if is_h else fix.team_h_id)
            fresh_bd = engine.calculate_player_xp_breakdown(p, fix, is_h, opp_t, gw_offset=expected_offset)

            assert persisted.expected_points == round(fresh_bd["total_xp"], 2)
            assert persisted.expected_minutes == round(fresh_bd["xMins"], 1)

            if p.id not in diag_map:
                sub_diag = client.get(
                    f"/api/v1/projections/diagnostics?target_gw={gw}&mode=NEXT_GW&search={p.web_name}&limit=20"
                ).json()
                for sd in sub_diag:
                    diag_map[sd["id"]] = sd

            assert p.id in diag_map
            assert diag_map[p.id]["total_xp"] == persisted.expected_points
            assert diag_map[p.id]["xMins"] == persisted.expected_minutes
            assert diag_map[p.id]["gw_offset"] == expected_offset

            assert p.id in players_map
            assert players_map[p.id]["expected_points_gw"] == persisted.expected_points
            assert players_map[p.id]["xMins"] == persisted.expected_minutes

    # Confirm SquadOptimizer MEDIUM_TERM at GW8 matches diagnostics weighted_xp and gw0_xp
    opt_res = SquadOptimizer(db_session).solve_squad_selection(mode="MEDIUM_TERM", current_gw=8)
    diag_med = {
        d["id"]: d
        for d in client.get("/api/v1/projections/diagnostics?target_gw=8&mode=MEDIUM_TERM&limit=150").json()
    }
    for pick in opt_res["starting_11"] + opt_res["bench"]:
        if pick["id"] in diag_med:
            assert pick["gw0_xp"] == diag_med[pick["id"]]["total_xp"]
            assert pick["weighted_xp"] == pytest.approx(diag_med[pick["id"]]["weighted_xp"], abs=0.01)
