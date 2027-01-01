"""
Focused tests for:
1. Optimizer diagnostics horizon headers, GW-column alignment, and stale-request protection.
2. Consistent projected-points & captain-bonus conventions across My Team,
   Theoretical Optimal, and Roll-vs-Transfer recommendation endpoints and UI.
"""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import get_db
from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
from backend.main import app
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.services.fpl_history_service import FPLHistoryService
from backend.user.user_squad import UserSquadManager


REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = REPO_ROOT / "frontend" / "index.html"


@pytest.fixture(scope="module")
def isolated_demo_db(tmp_path_factory):
    """Build an isolated synthetic demo SQLite DB in a subprocess so global pytest DB/env state is untouched."""
    db_path = tmp_path_factory.mktemp("ui_correctness_demo") / "demo_ui_correctness.db"
    subprocess.run(
        [sys.executable, "-m", "backend.demo", "init", "--db-path", str(db_path), "--reset"],
        cwd=str(REPO_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    yield Session
    engine.dispose()


@pytest.fixture
def db_session(isolated_demo_db):
    session = isolated_demo_db()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(isolated_demo_db):
    def _override_get_db():
        db = isolated_demo_db()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as tc:
            yield tc
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_diagnostics_horizon_gws_and_column_alignment(client):
    """Diagnostics endpoint returns authoritative horizon_gws and GW-keyed values aligned per mode."""
    # 1. Next-GW (1-GW horizon)
    res_1gw = client.get("/api/v1/projections/diagnostics?mode=CURRENT_GW_ONLY&target_gw=8&limit=10")
    assert res_1gw.status_code == 200
    rows_1gw = res_1gw.json()
    assert len(rows_1gw) > 0
    sample_1gw = rows_1gw[0]
    assert sample_1gw["horizon_gws"] == [8]
    assert sample_1gw["optimization_mode"] == "CURRENT_GW_ONLY"
    assert sample_1gw["gw8_xp"] == sample_1gw["gw0_xp"] == sample_1gw["total_xp"]
    assert sample_1gw["gw8_opponent"] == sample_1gw["gw0_opponent"]

    # 2. Medium-Term (4-GW horizon)
    res_4gw = client.get("/api/v1/projections/diagnostics?mode=CURRENT_GW_PLUS_3&target_gw=8&limit=10")
    assert res_4gw.status_code == 200
    rows_4gw = res_4gw.json()
    assert len(rows_4gw) > 0
    sample_4gw = rows_4gw[0]
    assert sample_4gw["horizon_gws"] == [8, 9, 10, 11]
    for idx, gw in enumerate(sample_4gw["horizon_gws"]):
        assert f"gw{gw}_xp" in sample_4gw
        assert f"gw{gw}_opponent" in sample_4gw
        assert sample_4gw[f"gw{gw}_xp"] == sample_4gw[f"gw{idx}_xp"]
        assert sample_4gw[f"gw{gw}_opponent"] == sample_4gw[f"gw{idx}_opponent"]

    # 3. Long-Term (7-GW horizon)
    res_7gw = client.get("/api/v1/projections/diagnostics?mode=LONG_TERM&target_gw=8&limit=10")
    assert res_7gw.status_code == 200
    rows_7gw = res_7gw.json()
    assert len(rows_7gw) > 0
    sample_7gw = rows_7gw[0]
    assert sample_7gw["horizon_gws"] == [8, 9, 10, 11, 12, 13, 14]
    for idx, gw in enumerate(sample_7gw["horizon_gws"]):
        assert sample_7gw[f"gw{gw}_xp"] == sample_7gw[f"gw{idx}_xp"]
        assert sample_7gw[f"gw{gw}_opponent"] == sample_7gw[f"gw{idx}_opponent"]

    # 4. End-of-season clipping (GW37 -> [37, 38], never GW39/GW40)
    res_eos = client.get("/api/v1/projections/diagnostics?mode=CURRENT_GW_PLUS_3&target_gw=37&limit=5")
    assert res_eos.status_code == 200
    rows_eos = res_eos.json()
    assert len(rows_eos) > 0
    assert rows_eos[0]["horizon_gws"] == [37, 38]


def test_projected_score_and_captain_bonus_conventions(db_session):
    """
    Verify exact, consistent projected-score arithmetic across:
    - UserSquadManager (Editable Draft & Official Confirmed)
    - FPLHistoryService (Upcoming GW snapshot)
    - SquadOptimizer (Theoretical Optimal MILP)
    - RollVsTransferEvaluator (Horizon XI + Captain)
    """
    # 1. UserSquadManager — Editable Draft
    usm = UserSquadManager(db_session)
    draft = usm.get_user_squad_dict(current_gw=8)
    starters = draft["starting_11"]
    bench = draft["bench"]
    expected_base = round(sum(p["gw_xp"] for p in starters), 2)
    expected_cap = round(
        sum(p["gw_xp"] * max(0, (p["multiplier"] or 1) - 1) for p in starters), 2
    )
    expected_total = round(expected_base + expected_cap, 2)
    expected_bench = round(sum(p["gw_xp"] for p in bench), 2)

    assert draft["starting_xi_base_xp"] == pytest.approx(expected_base, abs=0.02)
    assert draft["captain_bonus_xp"] == pytest.approx(expected_cap, abs=0.02)
    assert draft["total_projected_xp"] == pytest.approx(expected_total, abs=0.02)
    assert draft["starting_xi_xp"] == pytest.approx(expected_total, abs=0.02)
    assert draft["bench_xp"] == pytest.approx(expected_bench, abs=0.02)
    assert draft["squad_total_xp"] == pytest.approx(expected_total + expected_bench, abs=0.02)

    # 2. UserSquadManager — Official Confirmed
    official = usm.get_official_confirmed_squad_dict(current_gw=8)
    off_starters = official["starting_11"]
    off_base = round(sum(p["gw_xp"] for p in off_starters), 2)
    off_cap_player = next(p for p in off_starters if p["is_captain"])
    off_cap = round(off_cap_player["gw_xp"], 2)
    assert official["starting_xi_base_xp"] == pytest.approx(off_base, abs=0.02)
    assert official["captain_bonus_xp"] == pytest.approx(off_cap, abs=0.02)
    assert official["total_projected_xp"] == pytest.approx(off_base + off_cap, abs=0.02)
    assert official["starting_xi_xp"] == official["total_projected_xp"]

    # 3. FPLHistoryService — Future GW8 Snapshot
    with patch("backend.services.fpl_history_service.FPLHistoryService.fetch_fpl_entry_history", return_value=None):
        hs = FPLHistoryService(db_session)
        snap = hs.get_gameweek_snapshot(8)
    assert snap["is_future"] is True
    assert snap["starting_xi_base_xp"] == pytest.approx(expected_base, abs=0.02)
    assert snap["captain_bonus_xp"] == pytest.approx(expected_cap, abs=0.02)
    assert snap["total_projected_xp"] == pytest.approx(expected_total, abs=0.02)
    assert snap["starting_xi_xp"] == snap["total_projected_xp"]
    assert snap["bench_xp"] == pytest.approx(expected_bench, abs=0.02)

    # 4. SquadOptimizer — Base XI + Captain Bonus = Total Current GW xP
    opt = SquadOptimizer(db_session)
    opt_res = opt.solve_squad_selection(mode="CURRENT_GW_PLUS_3", current_gw=8, total_budget=1000)
    opt_base = round(sum(p["gw0_xp"] for p in opt_res["starting_11"]), 2)
    opt_cap = round(opt_res["captain"]["gw0_xp"], 2)
    assert opt_res["current_gw_starting_xi_xp"] == pytest.approx(opt_base, abs=0.02)
    assert opt_res["captain_contribution_xp"] == pytest.approx(opt_cap, abs=0.02)
    assert opt_res["total_current_gw_xp"] == pytest.approx(opt_base + opt_cap, abs=0.02)

    # 5. RollVsTransferEvaluator — Horizon-weighted XI + Captain (Net)
    rvt = RollVsTransferEvaluator(db_session)
    rvt_res = rvt.evaluate_roll_vs_transfer(target_gw=8, mode="MEDIUM_TERM", use_draft=True)
    rb = rvt_res["roll_baseline"]
    assert rb["transfer_cost_pts"] == 0
    assert rb["net_projected_xp"] == rb["projected_starting_xi_xp"]
    assert rb["immediate_gw_xp"] >= expected_total - 0.05  # Re-optimized lineup/captain is >= current draft lineup
    for cand in rvt_res["ranked_transfers"][:5]:
        assert cand["net_projected_xp"] == pytest.approx(
            cand["projected_starting_xi_xp"] - cand["transfer_cost_pts"], abs=0.02
        )
        assert cand["delta_vs_roll"] == pytest.approx(
            cand["net_projected_xp"] - rb["net_projected_xp"], abs=0.02
        )


def test_frontend_diagnostics_headers_and_score_label_contracts():
    """Verify React frontend removes hardcoded GW8-GW11 headers, guards against races, and uses consistent score labels."""
    from tests._react_frontend_helpers import read_react_file

    diag_src = read_react_file("src/features/optimizer/components/HorizonDiagnosticsPanel.tsx")
    for stale_gw in ("GW8", "GW9", "GW10", "GW11"):
        assert stale_gw not in diag_src, f"Hardcoded {stale_gw} must not appear in HorizonDiagnosticsPanel"
    assert "computeHorizonGwsForMode" in diag_src

    hooks_src = read_react_file("src/features/optimizer/hooks/useOptimizerQueries.ts")
    assert "AbortController" in hooks_src
    assert "signal" in hooks_src

    scoreboard_src = read_react_file("src/features/my-team/components/ScoreboardStrip.tsx")
    assert "XP (INCL. CAP)" in scoreboard_src
    assert "BENCH XP" in scoreboard_src or "Bench (Excl. XI)" in scoreboard_src
    assert "Base XI" in scoreboard_src

    opt_metrics_src = read_react_file("src/features/optimizer/components/OptimizerMetricsGrid.tsx")
    assert "Base XI" in opt_metrics_src
    assert "15-Player Weighted Score" in opt_metrics_src
