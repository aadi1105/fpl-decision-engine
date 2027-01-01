"""
Focused tests for STRONG_XI_DUMP_BENCH Stage 2 bench utility correction and
diagnostic endpoint total_budget propagation.

All tests run strictly in isolation (in-memory SQLite or read-only URI mode).
No live database writes, no projection refresh, no service restarts.
"""
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import Team, Player, PlayerProjection, Fixture
from backend.optimizer.squad_optimizer import (
    SquadOptimizer,
    _compute_static_xi_slot_activation_probs,
)


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, Session()


def _seed_controlled_pool(
    db,
    *,
    xi_cost_scale: float = 1.0,
    gk_starter_p_zero: float = 0.05,
    formation_target: str = "4-4-2",
    include_expensive_inferior_decoy: bool = False,
):
    """
    Create a clean, deterministic 40-player pool across 10 teams so every squad constraint
    (2 GKP, 5 DEF, 5 MID, 3 FWD, <= 3/club) is cleanly testable without club-cap noise.
    Returns (player_play_probs, named_ids).
    """
    teams = []
    for tid in range(1, 11):
        t = Team(id=tid, name=f"Team{tid}", short_name=f"T{tid:02d}")
        db.add(t)
        teams.append(t)
    db.flush()

    for gw in [18, 19, 20, 21]:
        for idx in range(0, 10, 2):
            db.add(
                Fixture(
                    id=gw * 100 + idx,
                    event_id=gw,
                    team_h_id=idx + 1,
                    team_a_id=idx + 2,
                    team_h_difficulty=3,
                    team_a_difficulty=3,
                    finished=False,
                )
            )
    db.flush()

    pid = 1
    probs = {}
    named = {}

    def add_player(name, pos, team_id, cost, xps, xm, p_zero):
        nonlocal pid
        p = Player(
            id=pid,
            web_name=name,
            first_name=name,
            second_name=name,
            element_type=pos,
            team_id=team_id,
            now_cost=int(cost),
            status="a",
            chance_of_playing_next_round=100,
        )
        db.add(p)
        for gw, xp in zip([18, 19, 20, 21], xps):
            db.add(
                PlayerProjection(
                    player_id=pid,
                    gameweek_id=gw,
                    source="internal",
                    expected_points=float(xp),
                    expected_minutes=float(xm),
                )
            )
        p_play = max(0.0, min(1.0, 1.0 - float(p_zero)))
        probs[pid] = {
            "p_play": p_play,
            "p_start": p_play,
            "p_60_plus": p_play,
            "p_zero": float(p_zero),
        }
        named[name] = pid
        pid += 1

    # Top starting XI targets (1 GKP + 10 outfield according to formation_target)
    form_counts = {"4-4-2": (4, 4, 2), "3-5-2": (3, 5, 2)}[formation_target]
    n_def, n_mid, n_fwd = form_counts

    add_player("GK_STARTER", "GKP", 1, int(50 * xi_cost_scale), [4.5, 4.5, 4.5, 4.5], 90.0, gk_starter_p_zero)
    for i in range(n_def):
        add_player(
            f"DEF_XI_{i+1}", "DEF", (i % 8) + 1, int(55 * xi_cost_scale),
            [5.20 - 0.02 * i] * 4, 85.0, 0.08,
        )
    for i in range(n_mid):
        xp_val = 7.0 if i == 0 else (5.50 - 0.02 * i)
        add_player(f"MID_XI_{i+1}", "MID", ((i + 3) % 8) + 1, int(85 * xi_cost_scale), [xp_val] * 4, 86.0, 0.06)
    for i in range(n_fwd):
        add_player(
            f"FWD_XI_{i+1}", "FWD", ((i + 6) % 8) + 1, int(90 * xi_cost_scale),
            [6.0 - 0.05 * i] * 4, 85.0, 0.06,
        )

    # Bench GKP options: dead fodder (£3.8m, 0.0 xP), solid backup (£4.8m, 3.6 xP), overpriced inferior (£6.5m, 3.2 xP)
    add_player("GK_FODDER", "GKP", 2, 38, [0.0, 0.0, 0.0, 0.0], 0.0, 1.0)
    add_player("GK_PLAYABLE", "GKP", 9, 48, [3.6, 3.6, 3.6, 3.6], 88.0, 0.04)
    add_player("GK_OVERPRICED_WEAK", "GKP", 10, 65, [3.2, 3.2, 3.2, 3.2], 88.0, 0.04)

    # Cheap fodder bench outfielders (needed to make tight budgets feasible)
    for pos, team_base in [("DEF", 1), ("MID", 4), ("FWD", 7)]:
        for k in range(3):
            add_player(f"{pos}_FODDER_{k+1}", pos, ((team_base + k) % 10) + 1, 38, [0.0, 0.0, 0.0, 0.0], 0.0, 1.0)

    # Strong playable bench options (strictly below XI starters so Stage 1 XI never changes)
    add_player("DEF_BENCH_GOOD", "DEF", 9, 48, [4.1, 4.1, 4.1, 4.1], 84.0, 0.06)
    add_player("DEF_BENCH_MID", "DEF", 10, 42, [3.1, 3.1, 3.1, 3.1], 80.0, 0.08)
    add_player("MID_BENCH_GOOD", "MID", 9, 52, [3.8, 3.8, 3.8, 3.8], 82.0, 0.06)
    add_player("FWD_BENCH_GOOD", "FWD", 10, 54, [4.3, 4.3, 4.3, 4.3], 83.0, 0.06)

    if include_expensive_inferior_decoy:
        add_player("FWD_DECOY_EXPENSIVE", "FWD", 8, 95, [3.9, 3.9, 3.9, 3.9], 85.0, 0.06)
        add_player("DEF_DECOY_EXPENSIVE", "DEF", 7, 85, [3.5, 3.5, 3.5, 3.5], 85.0, 0.06)

    db.commit()
    return probs, named


# 1. Stage 1 Invariance — Starting XI & Captain Never Sacrificed for Bench
def test_1_stage1_invariance_xi_and_captain_never_sacrificed():
    eng, db = _make_memory_db()
    try:
        probs, named = _seed_controlled_pool(db)
        # Add a slightly cheaper XI-downgrade forward (5.05 xP vs 5.14+ XI starters, £4.5m cheaper than FWD_XI)
        # that would unlock huge bench upgrades under a tight budget if Stage 1 weren't locked.
        db.add(
            Player(
                id=999,
                web_name="FWD_CHEAP_DOWNGRADE",
                first_name="FWD",
                second_name="DOWN",
                element_type="FWD",
                team_id=8,
                now_cost=45,
                status="a",
                chance_of_playing_next_round=100,
            )
        )
        for gw in [18, 19, 20, 21]:
            db.add(PlayerProjection(player_id=999, gameweek_id=gw, source="internal", expected_points=5.05, expected_minutes=85.0))
        probs[999] = {"p_play": 0.94, "p_start": 0.94, "p_60_plus": 0.90, "p_zero": 0.06}
        db.commit()

        opt = SquadOptimizer(db)
        # Tight budget that JUST fits full optimal XI + 4 fodder (£79.0m + £15.2m = £94.2m)
        r_tight = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=942, player_play_probs=probs
        )
        # Generous budget (£102.0m) that fits optimal XI + best bench
        r_loose = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs
        )

        # Stage 1 Z1*, Starting XI, and Captain MUST be 100% identical across both budgets
        assert r_tight["stage1_objective_value"] == pytest.approx(r_loose["stage1_objective_value"], abs=1e-4)
        assert {p["id"] for p in r_tight["starting_11"]} == {p["id"] for p in r_loose["starting_11"]}
        assert r_tight["captain"]["id"] == r_loose["captain"]["id"] == named["MID_XI_1"]
        assert 999 not in {p["id"] for p in r_tight["starting_11"]}
    finally:
        db.close()
        eng.dispose()


# 2. Stage 2 Bench Utility Improvement Over Dead Fodder
def test_2_stage2_maximizes_bench_contingency_utility():
    eng, db = _make_memory_db()
    try:
        probs, named = _seed_controlled_pool(db)
        opt = SquadOptimizer(db)
        r_tight = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=942, player_play_probs=probs
        )
        r_102 = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs
        )

        # With surplus budget, Stage 2 replaces dead fodder with all 4 playable bench options
        bench_names = [b["web_name"] for b in r_102["bench"]]
        assert set(bench_names) == {"GK_PLAYABLE", "FWD_BENCH_GOOD", "DEF_BENCH_GOOD", "MID_BENCH_GOOD"}
        assert r_102["gw0_auto_sub_xp"] > r_tight["gw0_auto_sub_xp"] + 1.5
        assert r_102["weighted_auto_sub_xp"] > r_tight["weighted_auto_sub_xp"] + 1.5
        assert r_102["gw0_gk_auto_sub_xp"] == pytest.approx(0.05 * 3.6, abs=1e-3)
    finally:
        db.close()
        eng.dispose()


# 3. Substitution Order & Formation Legality (3-5-2 Forces DEF Cover, Blocks 6th MID)
def test_3_substitution_order_and_formation_legality():
    eng, db = _make_memory_db()
    try:
        probs, named = _seed_controlled_pool(db, formation_target="3-5-2")
        opt = SquadOptimizer(db)
        res = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs
        )
        assert res["formation"] == "3-5-2"
        assert [b["bench_slot"] for b in res["bench"]] == ["GK", "SUB_1", "SUB_2", "SUB_3"]

        # Verify activation probability helper respects 3-5-2 formation legality:
        # In 3-5-2, losing a DEF forces a DEF sub, and MID is at max (5) so a bench MID cannot sub for DEF/FWD.
        xi_players = db.query(Player).filter(Player.id.in_([d["id"] for d in res["starting_11"]])).all()
        p_by_gw = {p.id: {g: probs[p.id] for g in [18, 19, 20, 21]} for p in xi_players}
        act = _compute_static_xi_slot_activation_probs(xi_players, [18, 19, 20, 21], p_by_gw)
        g18 = act[18]
        assert g18["DEF"]["sub1"] > g18["DEF"]["sub2"] > g18["DEF"]["sub3"] > 0.0
        # DEF can legally replace ANY missing starter in 3-5-2, whereas MID is capped at 5
        assert g18["DEF"]["sub1"] > g18["MID"]["sub1"]
        # Ordered outfield bench puts highest EV-when-activated first (FWD_BENCH_GOOD=4.3 or DEF_BENCH_GOOD=4.1)
        out_bench = [b["web_name"] for b in res["bench"] if b["element_type"] != "GKP"]
        assert out_bench[0] in ("FWD_BENCH_GOOD", "DEF_BENCH_GOOD")
    finally:
        db.close()
        eng.dispose()


# 4. Goalkeeper Backup Handled Separately & Respects Starting GK p_zero
def test_4_goalkeeper_backup_separate_and_respects_p_zero():
    eng, db = _make_memory_db()
    try:
        probs_zero, named = _seed_controlled_pool(db, gk_starter_p_zero=0.0)
        opt = SquadOptimizer(db)
        r_gk_certain = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs_zero
        )
        # When starting GK has p_zero == 0.0, backup GK auto-sub EV is strictly 0.0 ->
        # lexicographic cost tie-break selects cheapest backup GK (£3.8m) instead of wasting £1.0m!
        gk_b_zero = next(b for b in r_gk_certain["bench"] if b["element_type"] == "GKP")
        assert gk_b_zero["web_name"] == "GK_FODDER"
        assert r_gk_certain["gw0_gk_auto_sub_xp"] == 0.0

        # When starting GK has genuine non-appearance risk (p_zero = 0.25), Stage 2 upgrades backup GK!
        probs_risk = {k: dict(v) for k, v in probs_zero.items()}
        probs_risk[named["GK_STARTER"]] = {"p_play": 0.75, "p_start": 0.75, "p_60_plus": 0.75, "p_zero": 0.25}
        r_gk_risk = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs_risk
        )
        gk_b_risk = next(b for b in r_gk_risk["bench"] if b["element_type"] == "GKP")
        assert gk_b_risk["web_name"] == "GK_PLAYABLE"
        assert r_gk_risk["gw0_gk_auto_sub_xp"] == pytest.approx(0.25 * 3.6, abs=1e-3)
    finally:
        db.close()
        eng.dispose()


# 5. Budget Ceiling, Natural Spending Stop & No Wasteful Spend on Inferior High-Priced Players
def test_5_natural_spend_stop_and_no_wasteful_spending():
    eng, db = _make_memory_db()
    try:
        probs, _ = _seed_controlled_pool(db, include_expensive_inferior_decoy=True)
        opt = SquadOptimizer(db)
        res = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1200, player_play_probs=probs
        )
        bench_names = {b["web_name"] for b in res["bench"]}
        # Must NEVER pick expensive inferior decoys even with £20m+ free bank!
        assert "GK_OVERPRICED_WEAK" not in bench_names
        assert "FWD_DECOY_EXPENSIVE" not in bench_names
        assert "DEF_DECOY_EXPENSIVE" not in bench_names
        assert bench_names == {"GK_PLAYABLE", "FWD_BENCH_GOOD", "DEF_BENCH_GOOD", "MID_BENCH_GOOD"}
        # Spending stops naturally leaving unspent bank once optimal bench is reached
        assert res["total_cost"] < 1020
        assert res["bank"] > 180
    finally:
        db.close()
        eng.dispose()


# 6. Auto-Sub EV Separated from Planned XI Points & Static XI Preserved (No Balanced Rotation)
def test_6_autosub_separate_from_planned_xi_and_static_xi_preserved():
    eng, db = _make_memory_db()
    try:
        probs, _ = _seed_controlled_pool(db)
        opt = SquadOptimizer(db)
        res = opt.solve_squad_selection(
            mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020, player_play_probs=probs
        )
        # Static XI: no balanced_squad_plan attached
        assert res["balanced_squad_plan"] is None
        # Planned XI xP excludes bench & auto-sub EV
        exact_xi_sum = round(sum(p["gw0_xp"] for p in res["starting_11"]), 2)
        assert res["current_gw_starting_xi_xp"] == pytest.approx(exact_xi_sum, abs=1e-2)
        assert res["gw0_auto_sub_xp"] > 0.0
        assert res["gw0_auto_sub_xp"] == pytest.approx(
            res["gw0_gk_auto_sub_xp"] + res["gw0_outfield_auto_sub_xp"], abs=2e-3
        )
        # Full FPL legality: 15 unique, 2/5/5/3, <= 3/club
        sq = res["starting_11"] + res["bench"]
        assert len(sq) == 15 and len({p["id"] for p in sq}) == 15
        pos_counts = {pos: sum(1 for p in sq if p["element_type"] == pos) for pos in ("GKP", "DEF", "MID", "FWD")}
        assert pos_counts == {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
        club_counts = {}
        for p in sq:
            club_counts[p["team_id"]] = club_counts.get(p["team_id"], 0) + 1
        assert max(club_counts.values()) <= 3
    finally:
        db.close()
        eng.dispose()


# 7. Diagnostic Endpoints Propagate & Validate total_budget (Default 1000, Custom 1020, Bounds 950..1050)
def test_7_diagnostic_endpoints_propagate_and_validate_total_budget():
    from backend.main import app, get_db

    db_path = Path("fpl_engine.db").resolve()
    if not db_path.exists() or db_path.stat().st_size == 0:
        pytest.skip("Requires private local GW18 fpl_engine.db snapshot (excluded from public release)")
    ro_engine = create_engine(
        f"sqlite:///file:{db_path.as_posix()}?mode=ro&uri=true",
        connect_args={"uri": True, "check_same_thread": False},
    )
    RoSession = sessionmaker(autocommit=False, autoflush=False, bind=ro_engine)

    def _override_get_db():
        s = RoSession()
        try:
            yield s
        finally:
            s.close()

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)

        # (a) /api/v1/optimize/debug default omitted => £100.0m
        r_def = client.get("/api/v1/optimize/debug?mode=STRONG_XI_DUMP_BENCH&current_gw=18")
        assert r_def.status_code == 200
        d_def = r_def.json()
        assert d_def["total_budget_str"] == "£100.0m"
        assert d_def["optimization_result"]["total_budget"] == 1000

        # (b) /api/v1/optimize/debug explicit total_budget=1020 => £102.0m
        r_102 = client.get("/api/v1/optimize/debug?mode=STRONG_XI_DUMP_BENCH&current_gw=18&total_budget=1020")
        assert r_102.status_code == 200
        d_102 = r_102.json()
        assert d_102["total_budget_str"] == "£102.0m"
        assert d_102["optimization_result"]["total_budget"] == 1020
        assert d_102["optimization_result"]["total_cost"] == 1020

        # (c) /api/v1/optimize/debug out-of-bounds rejected (422)
        assert client.get("/api/v1/optimize/debug?mode=STRONG_XI_DUMP_BENCH&total_budget=940").status_code == 422
        assert client.get("/api/v1/optimize/debug?mode=STRONG_XI_DUMP_BENCH&total_budget=1060").status_code == 422

        # (d) /api/v1/diagnostics/why-not/{player_query} default omitted vs explicit 1020 + bounds validation
        w_def = client.get("/api/v1/diagnostics/why-not/Gabriel?mode=STRONG_XI_DUMP_BENCH")
        assert w_def.status_code == 200
        wd_def = w_def.json()
        assert wd_def["total_budget"] == 1000
        assert wd_def["counterfactual_analysis"]["baseline_result"]["total_budget"] == 1000

        w_102 = client.get("/api/v1/diagnostics/why-not/Gabriel?mode=STRONG_XI_DUMP_BENCH&total_budget=1020")
        assert w_102.status_code == 200
        wd_102 = w_102.json()
        assert wd_102["total_budget"] == 1020
        assert wd_102["counterfactual_analysis"]["baseline_result"]["total_budget"] == 1020
        assert "£102.0m" in (wd_102["non_selection_reason"] or "")

        assert client.get("/api/v1/diagnostics/why-not/Gabriel?mode=STRONG_XI_DUMP_BENCH&total_budget=940").status_code == 422
        assert client.get("/api/v1/diagnostics/why-not/Gabriel?mode=STRONG_XI_DUMP_BENCH&total_budget=1060").status_code == 422
    finally:
        if prev_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = prev_override
        ro_engine.dispose()


# 8. Live GW18 Serving Snapshot Read-Only Verification (£102.0m & £105.0m)
def test_8_live_gw18_serving_snapshot_readonly_verification():
    db_path = Path("fpl_engine.db").resolve()
    if not db_path.exists() or db_path.stat().st_size == 0:
        pytest.skip("Requires private local GW18 fpl_engine.db snapshot (excluded from public release)")
    ro_engine = create_engine(
        f"sqlite:///file:{db_path.as_posix()}?mode=ro&uri=true",
        connect_args={"uri": True, "check_same_thread": False},
    )
    db = sessionmaker(autocommit=False, autoflush=False, bind=ro_engine)()
    try:
        opt = SquadOptimizer(db)
        r102 = opt.solve_squad_selection(mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1020)
        r105 = opt.solve_squad_selection(mode="STRONG_XI_DUMP_BENCH", current_gw=18, total_budget=1050)

        # Active W3-A/Wave 2 serving snapshot verified
        assert r102["probability_run_id"] == "2026-27_gw18_serving_f9d6c91abe"
        assert r102["solver_status"] == "OPTIMAL"

        # Stage 1 Z1*, Starting XI, and Captain 100% invariant vs pre-fix Strong XI
        assert r102["stage1_objective_value"] == pytest.approx(58.913, abs=1e-4)
        assert r102["current_gw_starting_xi_xp"] == pytest.approx(52.48, abs=1e-2)
        assert r102["captain"]["web_name"] == "Haaland"
        assert r102["captain_contribution_xp"] == pytest.approx(6.01, abs=1e-2)

        # Stage 2 upgrades bench contingency utility dramatically vs original (0.948 GW18 / 0.95 4-GW)
        assert r102["gw0_auto_sub_xp"] > 2.30
        assert r102["weighted_auto_sub_xp"] > 2.40
        assert r102["gw0_gk_auto_sub_xp"] > 0.10
        assert [b["bench_slot"] for b in r102["bench"]] == ["GK", "SUB_1", "SUB_2", "SUB_3"]
        assert r102["balanced_squad_plan"] is None

        # Spending stops naturally when no further useful bench upgrade fits (£105.0m -> £104.8m, £0.2m bank)
        assert r105["stage1_objective_value"] == pytest.approx(58.913, abs=1e-4)
        assert r105["total_cost"] == 1048
        assert r105["bank"] == 2
    finally:
        db.close()
        ro_engine.dispose()
