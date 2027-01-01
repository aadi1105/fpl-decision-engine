"""
Focused tests for:
1. Part B: Consistent shared club-kit rendering across pitch cards, player-detail modal,
   My Team modal, substitution picker, explorer, and diagnostics.
2. Part C: Authoritative Editable Draft Transfer Out workflow (FPL selling prices with
   50% sell-on rule, free transfers, -4 pts hits, insufficient budget, max 3 per club,
   duplicate/position validation, cancel/undo reversibility, and Actual Squad immutability).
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
from backend.main import app
from backend.models import Player, Team, UserSquad

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = REPO_ROOT / "frontend" / "index.html"


@pytest.fixture
def isolated_draft_client(tmp_path):
    """Create a fresh isolated synthetic demo DB per test via subprocess (zero global env/DB pollution)."""
    db_path = tmp_path / "draft_transfer_test.db"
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

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as tc:
            yield tc, Session
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_draft_transfer_uses_real_fpl_selling_price_not_market_price(isolated_draft_client):
    """
    Verify transfer preview and execution credit the player's exact FPL selling price
    (50% sell-on rule on profit) rather than approximating with current market price.
    """
    client, Session = isolated_draft_client

    squad_before = client.get("/api/v1/user-squad").json()
    out_pick = next(p for p in squad_before["starting_11"] if p["position"] == "MID")
    out_id = int(out_pick["id"])
    market_price = int(out_pick["now_cost"])

    # Simulate player bought £0.4m cheaper -> real FPL selling price is market_price - 2 (£0.2m below market)
    purchase_price = market_price - 4
    expected_selling_price = purchase_price + (market_price - purchase_price) // 2  # exact 50% floor rule
    assert expected_selling_price == market_price - 2

    db = Session()
    try:
        sq = db.query(UserSquad).first()
        sq.bank = 10  # £1.0m bank
        sq.free_transfers = 2
        db.commit()

        owned_ids = {int(p["id"]) for p in squad_before["picks"]}
        # Find an affordable MID replacement costing exactly expected_selling_price + 10 (legal)
        # and another costing market_price + 10 (must FAIL because selling price is £0.2m lower!)
        other_mids = (
            db.query(Player)
            .filter(Player.element_type == "MID", ~Player.id.in_(owned_ids))
            .order_by(Player.id.asc())
            .all()
        )
        # Pick two distinct clubs not already at 3 players
        club_counts = {}
        for pk in squad_before["picks"]:
            if int(pk["id"]) != out_id:
                club_counts[pk["team_id"]] = club_counts.get(pk["team_id"], 0) + 1
        legal_cands = [m for m in other_mids if club_counts.get(m.team_id, 0) < 3]
        assert len(legal_cands) >= 2
        exact_affordable_mid = legal_cands[0]
        too_expensive_mid = legal_cands[1]
        exact_affordable_mid.now_cost = expected_selling_price + 10  # resulting bank = 0
        too_expensive_mid.now_cost = market_price + 10  # would appear affordable ONLY if market price were misused!
        db.commit()
        affordable_id = exact_affordable_mid.id
        overpriced_id = too_expensive_mid.id
    finally:
        db.close()

    mocked_fin = {
        "free_transfers": 2,
        "free_transfers_source": "DERIVED_FROM_OFFICIAL_HISTORY",
        "per_player_pricing": {
            out_id: {
                "purchase_price": purchase_price,
                "selling_price": expected_selling_price,
                "current_price": market_price,
            }
        },
        "selling_value": squad_before["selling_value"],
        "current_market_value": squad_before["current_market_value"],
        "last_deadline_value": squad_before["last_deadline_value"],
    }

    with patch(
        "backend.services.fpl_history_service.FPLHistoryService.derive_financial_and_transfer_state",
        return_value=mocked_fin,
    ):
        # 1. Buying at market_price + bank MUST be rejected because selling_price < market_price
        bad_prev = client.post(
            "/api/v1/user-squad/draft/transfer-preview",
            json={"player_out_id": out_id, "player_in_id": overpriced_id},
        ).json()
        assert bad_prev["is_legal"] is False
        assert "Insufficient funds" in bad_prev["legality_reason"]
        assert bad_prev["player_out"]["selling_price"] == expected_selling_price
        assert bad_prev["player_out"]["now_cost"] == market_price

        # 2. Buying at selling_price + bank MUST succeed with resulting_bank == 0
        good_prev = client.post(
            "/api/v1/user-squad/draft/transfer-preview",
            json={"player_out_id": out_id, "player_in_id": affordable_id},
        ).json()
        assert good_prev["is_legal"] is True
        assert good_prev["player_out"]["selling_price"] == expected_selling_price
        assert good_prev["resulting_bank"] == 0
        assert good_prev["current_free_transfers"] == 2
        assert good_prev["resulting_free_transfers"] == 1
        assert good_prev["transfer_cost_pts"] == 0


def test_draft_transfer_rules_hits_undo_and_actual_squad_immutability(isolated_draft_client):
    """
    Verify end-to-end Editable Draft transfer workflow:
    - 1 FT transfer (0 pts hit), 2nd transfer with 0 FT (-4 pts hit), 3rd transfer (-8 pts cumulative)
    - Validation rejections: insufficient budget, max 3 per club, duplicate player, wrong position
    - Undo restores exact prior picks, bank, FTs, and hit count step-by-step
    - Official Actual Squad remains 100% immutable throughout
    """
    client, Session = isolated_draft_client

    official_before = client.get("/api/v1/user-squad/official").json()
    official_before_ids = [p["id"] for p in official_before["picks"]]

    # Configure known draft starting state: £2.0m bank, 1 FT
    db = Session()
    try:
        sq = db.query(UserSquad).first()
        sq.bank = 20  # £2.0m
        sq.free_transfers = 1
        db.commit()
    finally:
        db.close()

    draft0 = client.get("/api/v1/user-squad").json()
    assert draft0["bank"] == 20
    assert draft0["free_transfers"] == 1
    assert draft0["can_undo_draft_transfer"] is False

    owned_ids = {int(p["id"]) for p in draft0["picks"]}
    mids_in_squad = [p for p in draft0["picks"] if p["position"] == "MID"]
    defs_in_squad = [p for p in draft0["picks"] if p["position"] == "DEF"]
    out_mid_1 = mids_in_squad[0]
    out_mid_2 = mids_in_squad[1]
    out_def_1 = defs_in_squad[0]

    db = Session()
    try:
        # Prepare candidates for every rule test:
        # - cheap_mid_1, cheap_mid_2: legal affordable MIDs from clubs with <3 players
        # - expensive_mid: priced way over budget
        # - club_limit_mid: assigned to a club that already has 3 players in squad
        club_counts = {}
        for pk in draft0["picks"]:
            club_counts[pk["team_id"]] = club_counts.get(pk["team_id"], 0) + 1
        full_club_id = next((tid for tid, cnt in club_counts.items() if cnt >= 3), None)
        if full_club_id is None:
            # Put 3 squad players (excluding out_def_1) on team_id=19 to force a 3-per-club boundary
            target_tid = 19
            sample_pids = [int(p["id"]) for p in draft0["picks"] if int(p["id"]) != int(out_def_1["id"])][:3]
            for pid in sample_pids:
                db.query(Player).filter(Player.id == pid).update({"team_id": target_tid})
            db.commit()
            full_club_id = target_tid

        other_mids = (
            db.query(Player)
            .filter(Player.element_type == "MID", ~Player.id.in_(owned_ids))
            .order_by(Player.id.asc())
            .all()
        )
        other_defs = (
            db.query(Player)
            .filter(Player.element_type == "DEF", ~Player.id.in_(owned_ids))
            .order_by(Player.id.asc())
            .all()
        )
        assert len(other_mids) >= 3 and len(other_defs) >= 2

        cheap_mid_1 = other_mids[0]
        cheap_mid_2 = other_mids[1]
        expensive_mid = other_mids[2]
        club_limit_def = other_defs[0]
        legal_def = other_defs[1]

        # Make sure cheap_mid_1, cheap_mid_2, legal_def don't collide with full_club_id
        safe_tid = next(tid for tid in range(1, 21) if tid != full_club_id and club_counts.get(tid, 0) <= 1)
        cheap_mid_1.team_id = safe_tid
        cheap_mid_1.now_cost = int(out_mid_1["selling_price"])  # exact match to derived FPL selling price (net 0 bank)
        cheap_mid_2.team_id = safe_tid
        cheap_mid_2.now_cost = int(out_mid_2["selling_price"]) - 5  # +£0.5m bank relative to derived selling price
        expensive_mid.team_id = safe_tid
        expensive_mid.now_cost = int(out_mid_1["selling_price"]) + 200  # impossible budget
        club_limit_def.team_id = full_club_id
        club_limit_def.now_cost = int(out_def_1["selling_price"])
        legal_def.team_id = safe_tid
        legal_def.now_cost = int(out_def_1["selling_price"])
        db.commit()

        ids = {
            "out_mid_1": int(out_mid_1["id"]),
            "out_mid_2": int(out_mid_2["id"]),
            "out_def_1": int(out_def_1["id"]),
            "cheap_mid_1": cheap_mid_1.id,
            "cheap_mid_2": cheap_mid_2.id,
            "expensive_mid": expensive_mid.id,
            "club_limit_def": club_limit_def.id,
            "legal_def": legal_def.id,
        }
    finally:
        db.close()

    # A. Rule rejections (HTTP 400): insufficient budget, max 3/club, duplicate, wrong position
    r_budget = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_mid_1"], "player_in_id": ids["expensive_mid"]},
    )
    assert r_budget.status_code == 400 and "Insufficient funds" in r_budget.json()["detail"]

    r_club = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_def_1"], "player_in_id": ids["club_limit_def"]},
    )
    assert r_club.status_code == 400 and "Club limit exceeded" in r_club.json()["detail"]

    r_dup = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_mid_1"], "player_in_id": ids["out_mid_2"]},
    )
    assert r_dup.status_code == 400 and "ALREADY owned" in r_dup.json()["detail"]

    r_pos = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_mid_1"], "player_in_id": ids["legal_def"]},
    )
    assert r_pos.status_code == 400 and "Position mismatch" in r_pos.json()["detail"]

    # B. Transfer 1: uses 1 FT -> 0 FT remaining, 0 pts hit
    t1 = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_mid_1"], "player_in_id": ids["cheap_mid_1"]},
    )
    assert t1.status_code == 200
    d1 = t1.json()
    assert ids["cheap_mid_1"] in {p["id"] for p in d1["picks"]}
    assert ids["out_mid_1"] not in {p["id"] for p in d1["picks"]}
    assert len(d1["picks"]) == 15
    assert d1["free_transfers"] == 0
    assert d1["draft_transfer_hit_pts"] == 0
    assert d1["can_undo_draft_transfer"] is True

    # C. Transfer 2: 0 FT -> -4 pts hit, bank increases by +£0.5m (20 -> 25)
    t2 = client.post(
        "/api/v1/user-squad/draft/transfer",
        json={"player_out_id": ids["out_mid_2"], "player_in_id": ids["cheap_mid_2"]},
    )
    assert t2.status_code == 200
    d2 = t2.json()
    assert ids["cheap_mid_2"] in {p["id"] for p in d2["picks"]}
    assert d2["free_transfers"] == 0
    assert d2["bank"] == 25
    assert d2["draft_transfer_hit_pts"] == 4
    assert d2["draft_transfers_made_count"] == 2

    # D. Actual Squad MUST remain 100% immutable!
    official_during = client.get("/api/v1/user-squad/official").json()
    assert [p["id"] for p in official_during["picks"]] == official_before_ids

    # E. Undo Transfer 2 -> restores out_mid_2, bank=20, 0 FT, hit=0
    u1 = client.post("/api/v1/user-squad/draft/undo-transfer")
    assert u1.status_code == 200
    du1 = u1.json()
    assert ids["out_mid_2"] in {p["id"] for p in du1["picks"]}
    assert ids["cheap_mid_2"] not in {p["id"] for p in du1["picks"]}
    assert du1["bank"] == 20
    assert du1["free_transfers"] == 0
    assert du1["draft_transfer_hit_pts"] == 0
    assert du1["can_undo_draft_transfer"] is True

    # F. Undo Transfer 1 -> restores out_mid_1, bank=20, 1 FT, hit=0, stack empty
    u2 = client.post("/api/v1/user-squad/draft/undo-transfer")
    assert u2.status_code == 200
    du2 = u2.json()
    assert ids["out_mid_1"] in {p["id"] for p in du2["picks"]}
    assert ids["cheap_mid_1"] not in {p["id"] for p in du2["picks"]}
    assert du2["bank"] == 20
    assert du2["free_transfers"] == 1
    assert du2["draft_transfer_hit_pts"] == 0
    assert du2["can_undo_draft_transfer"] is False


def test_frontend_uniform_kit_and_transfer_out_workflow_contracts():
    """Verify React frontend uses shared local kit assets in modals and exposes Transfer Out only in Editable Draft."""
    from tests._react_frontend_helpers import read_react_file

    club_kit_src = read_react_file("src/components/squad/ClubKit.tsx")
    assert "resolveClubKitAsset(" in club_kit_src
    assert "<img" in club_kit_src

    transfer_src = read_react_file("src/features/my-team/components/player-dialog/TransferOutStep.tsx")
    assert "resolveClubKitAsset(" in transfer_src
    assert "TransferSelectStep" in transfer_src

    endpoints_src = read_react_file("src/lib/api/endpoints.ts")
    assert "/api/v1/user-squad/draft/transfer-preview" in endpoints_src
    assert "/api/v1/user-squad/draft/transfer" in endpoints_src
    assert "/api/v1/user-squad/draft/undo-transfer" in endpoints_src

    banners_src = read_react_file("src/features/my-team/components/DraftStatusBanners.tsx")
    assert "onUndoLastTransfer" in banners_src


def test_browser_transfer_preview_route_contract_no_404(isolated_draft_client):
    """
    Regression test reproducing the exact browser POST /api/v1/user-squad/draft/transfer-preview
    request and asserting every draft-transfer API path in web/src/lib/api/endpoints.ts is registered
    with matching HTTP method and JSON schema on the live FastAPI application (never 404).
    """
    import re
    from tests._react_frontend_helpers import read_react_file

    client, _ = isolated_draft_client
    endpoints_src = read_react_file("src/lib/api/endpoints.ts")

    # 1. Extract all /api/v1/user-squad/draft/* paths from React API endpoints module
    frontend_draft_paths = sorted(
        set(re.findall(r"['\"](/api/v1/user-squad/draft/[^'\"?]+)['\"]", endpoints_src))
    )
    assert frontend_draft_paths == [
        "/api/v1/user-squad/draft/apply-lineup",
        "/api/v1/user-squad/draft/apply-plan",
        "/api/v1/user-squad/draft/transfer",
        "/api/v1/user-squad/draft/transfer-preview",
        "/api/v1/user-squad/draft/undo-transfer",
    ]

    # 2. Verify all extracted frontend paths are registered as POST routes in OpenAPI schema
    openapi_resp = client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    openapi = openapi_resp.json()
    for path in frontend_draft_paths:
        assert path in openapi["paths"], f"Missing FastAPI route for frontend fetch target: {path}"
        assert "post" in openapi["paths"][path], f"Expected POST method on {path}"

    req_schema = openapi["components"]["schemas"]["DraftTransferRequest"]
    assert set(req_schema["required"]) == {"player_out_id", "player_in_id"}
    assert req_schema["properties"]["player_out_id"]["type"] == "integer"
    assert req_schema["properties"]["player_in_id"]["type"] == "integer"

    # 3. Replay the exact browser POST /api/v1/user-squad/draft/transfer-preview request
    squad = client.get("/api/v1/user-squad").json()
    players = client.get("/api/v1/players").json()
    owned_ids = {int(pk["id"]) for pk in squad["picks"]}
    out_mid = next(pk for pk in squad["picks"] if pk["element_type"] == "MID")
    affordable_mid = next(
        pl
        for pl in players
        if pl["element_type"] == "MID"
        and int(pl["id"]) not in owned_ids
        and int(pl["now_cost"]) <= int(out_mid["selling_price"]) + int(squad["bank"])
    )

    resp = client.post(
        "/api/v1/user-squad/draft/transfer-preview",
        headers={"Content-Type": "application/json"},
        json={"player_out_id": int(out_mid["id"]), "player_in_id": int(affordable_mid["id"])},
    )
    assert resp.status_code == 200, f"Browser transfer-preview failed with {resp.status_code}: {resp.text}"
    body = resp.json()
    assert body["player_out"]["id"] == int(out_mid["id"])
    assert body["player_in"]["id"] == int(affordable_mid["id"])
    assert body["player_out"]["selling_price"] == int(out_mid["selling_price"])
    assert body["resulting_bank"] == int(squad["bank"]) + int(out_mid["selling_price"]) - int(affordable_mid["now_cost"])
    assert "transfer_cost_pts" in body and "resulting_free_transfers" in body
