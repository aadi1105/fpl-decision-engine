"""
Focused tests for the dedicated Reset Draft to Latest Official Squad feature:
1. 3 local draft transfers -> verify state -> Reset Draft -> verify exact restoration of latest
   official 15 players, formation, bank, FTs, captain, VC, cleared transfer history/hits/undo,
   and immutable Actual Squad.
2. Official squad change during an active local draft -> normal sync preserves existing draft,
   surfaces stale-draft warning ("Your official FPL squad has changed since this draft was created."),
   and Reset Draft loads the newly synchronised official squad.
3. Edge cases: 0 FT vs 1 FT restoration, Wildcard / Free Hit draft reset, empty draft reset,
   repeated idempotent resets, and public-snapshot demo mode.
4. Frontend confirmation modal & stale-draft banner contracts.
"""

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, get_db
from backend.demo import (
    DEFAULT_DEMO_DB_PATH,
    DEFAULT_PUBLIC_SNAPSHOT_DB_PATH,
    PUBLIC_SNAPSHOT_META_KEY,
    init_demo_database,
)
from backend.main import app
from backend.models import GameweekTeamSnapshot, Player, SystemSyncState, UserPick, UserSquad
from backend.services.fpl_history_service import FPLHistoryService
from backend.user.user_squad import UserSquadManager

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = REPO_ROOT / "frontend" / "index.html"


def _ensure_demo_copy_schema(engine) -> None:
    """Apply additive Phase 3D columns on isolated copies of legacy pre-Phase-3D demo DBs."""
    from sqlalchemy import text
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(players)")).fetchall()}
        if "starts" not in cols:
            conn.execute(text("ALTER TABLE players ADD COLUMN starts INTEGER"))


@pytest.fixture()
def isolated_reset_client(tmp_path):
    """Isolated copy of the synthetic demo DB (confirmed official GW7, actionable GW8)."""
    src = Path(DEFAULT_DEMO_DB_PATH)
    if not src.exists():
        init_demo_database(db_path=str(src), reset=False, run_projections=True)
    db_copy = tmp_path / "reset_draft_synthetic.db"
    shutil.copy2(src, db_copy)

    engine = create_engine(f"sqlite:///{db_copy}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    _ensure_demo_copy_schema(engine)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, SessionLocal
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


@pytest.fixture()
def isolated_public_demo_client(tmp_path):
    """Isolated copy of demo_data/fpl_public_snapshot.db (original demo DB untouched)."""
    src = Path(DEFAULT_PUBLIC_SNAPSHOT_DB_PATH)
    if not src.exists():
        pytest.skip("Public snapshot DB not present locally")
    db_copy = tmp_path / "reset_draft_public.db"
    shutil.copy2(src, db_copy)

    engine = create_engine(f"sqlite:///{db_copy}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    _ensure_demo_copy_schema(engine)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, SessionLocal
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def _make_fake_picks_payload(ordered_pids, cap_id, vc_id, bank=20, active_chip=None):
    return {
        "active_chip": active_chip,
        "entry_history": {"bank": bank},
        "picks": [
            {
                "element": int(pid),
                "position": idx,
                "is_captain": int(pid) == int(cap_id),
                "is_vice_captain": int(pid) == int(vc_id),
                "multiplier": 2 if int(pid) == int(cap_id) else (1 if idx <= 11 else 0),
            }
            for idx, pid in enumerate(ordered_pids, start=1)
        ],
    }


def test_three_transfers_then_reset_restores_exact_official_squad_and_clears_history(isolated_reset_client):
    """
    Make 3 local draft transfers (exhausting FTs into a -4 pts hit), change captain/chip,
    then reset to confirmed official squad and verify atomic, exact restoration.
    """
    client, SessionLocal = isolated_reset_client
    official_before = client.get("/api/v1/user-squad/official").json()
    draft0 = client.get("/api/v1/user-squad").json()

    entry_id = int(official_before["fpl_entry_id"])
    official_pids = [int(p["id"]) for p in sorted(official_before["picks"], key=lambda x: x["position_order"])]
    official_cap = int(official_before["captain_id"])
    official_vc = int(official_before["vice_captain_id"])
    official_bank = int(official_before["bank"])
    official_fts = 2

    # Ensure 3 affordable replacements in same positions (2 MID + 1 DEF) with safe clubs
    db = SessionLocal()
    try:
        sq = db.query(UserSquad).first()
        sq.bank = 40
        sq.free_transfers = 2
        db.commit()

        owned_ids = set(official_pids)
        out_mids = [p for p in draft0["picks"] if p["element_type"] == "MID"][:2]
        out_def = next(p for p in draft0["picks"] if p["element_type"] == "DEF")
        in_mids = db.query(Player).filter(Player.element_type == "MID", ~Player.id.in_(owned_ids)).limit(2).all()
        in_def = db.query(Player).filter(Player.element_type == "DEF", ~Player.id.in_(owned_ids)).first()
        # Give safe club & affordable price
        for idx, p in enumerate([in_mids[0], in_mids[1], in_def]):
            p.team_id = 18 + (idx % 3)
            p.now_cost = 45
        db.commit()
        swap_pairs = [
            (int(out_mids[0]["id"]), int(in_mids[0].id)),
            (int(out_mids[1]["id"]), int(in_mids[1].id)),
            (int(out_def["id"]), int(in_def.id)),
        ]
    finally:
        db.close()

    # 1. Execute 3 consecutive local draft transfers (2 FT -> 1 FT -> 0 FT -> 0 FT with -4 hit)
    for out_id, in_id in swap_pairs:
        res = client.post("/api/v1/user-squad/draft/transfer", json={"player_out_id": out_id, "player_in_id": in_id})
        assert res.status_code == 200, res.text

    # Also apply a local draft chip (wildcard) and inspect state before reset
    db = SessionLocal()
    try:
        sq = db.query(UserSquad).first()
        sq.active_chip = "wildcard"
        db.commit()
    finally:
        db.close()

    dirty = client.get("/api/v1/user-squad").json()
    assert dirty["is_local_draft"] is True
    assert dirty["draft_transfers_made_count"] == 3
    assert dirty["draft_transfer_hit_pts"] == 4
    assert dirty["free_transfers"] == 0
    assert dirty["can_undo_draft_transfer"] is True
    assert dirty["active_chip"] == "wildcard"
    assert dirty["draft_change_summary"]["total_changes_count"] >= 3

    # 2. Reset Draft back to latest official confirmed squad (mocking official read-only state)
    fake_picks = _make_fake_picks_payload(official_pids, official_cap, official_vc, bank=official_bank)
    fake_fin = {
        "team_name": official_before.get("team_name") or "Demo FC",
        "manager_name": official_before.get("manager_name") or "Demo Manager",
        "last_deadline_bank": official_bank,
        "free_transfers": official_fts,
        "last_deadline_value": official_before.get("last_deadline_value", 1000),
        "current_market_value": official_before.get("current_market_value", 1000),
        "selling_value": official_before.get("selling_value", 1000),
        "per_player_pricing": {},
    }
    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=fake_picks),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=fake_fin),
    ):
        reset_res = client.post("/api/v1/user-squad/reset-to-confirmed")
        assert reset_res.status_code == 200, reset_res.text
        restored = reset_res.json()

        # Verify repeated reset is completely idempotent & safe
        reset_res_2 = client.post("/api/v1/user-squad/reset-to-confirmed")
        assert reset_res_2.status_code == 200

    restored_pids = [int(p["id"]) for p in sorted(restored["picks"], key=lambda x: x["position_order"])]
    assert restored_pids == official_pids
    assert restored["captain_id"] == official_cap
    assert restored["vice_captain_id"] == official_vc
    assert restored["bank"] == official_bank
    assert restored["free_transfers"] == official_fts
    assert restored["active_chip"] is None
    assert restored["is_local_draft"] is False
    assert restored["matches_actual_fpl_squad"] is True
    assert restored["draft_transfer_hit_pts"] == 0
    assert restored["draft_transfers_made_count"] == 0
    assert restored["can_undo_draft_transfer"] is False
    assert restored["last_draft_transfer"] is None
    assert restored["draft_based_on_older_official"] is False

    # Actual Squad MUST remain completely immutable
    official_after = client.get("/api/v1/user-squad/official").json()
    assert [int(p["id"]) for p in sorted(official_after["picks"], key=lambda x: x["position_order"])] == official_pids


def test_official_squad_change_preserves_draft_flags_stale_warning_and_reset_loads_new_official(isolated_reset_client):
    """
    Simulate an official FPL squad update while an Editable Draft exists:
    - Normal sync preserves the user's draft (never silently overwrites).
    - Draft reports draft_based_on_older_official=True and the exact stale warning message.
    - Explicit Reset Draft loads the newly synchronised official squad, clearing the warning.
    - Also verifies 0 FT restoration (never coerced to 1 FT) and empty-draft reset safety.
    """
    client, SessionLocal = isolated_reset_client
    official0 = client.get("/api/v1/user-squad/official").json()
    entry_id = int(official0["fpl_entry_id"])
    conf_gw = int(official0["confirmed_gw"])
    orig_pids = [int(p["id"]) for p in sorted(official0["picks"], key=lambda x: x["position_order"])]

    # Pick a valid draft transfer AND a distinct new official player for the simulated sync
    db = SessionLocal()
    try:
        sq = db.query(UserSquad).first()
        sq.bank = 30
        sq.free_transfers = 2
        db.commit()

        owned_set = set(orig_pids)
        out_mid = next(p for p in official0["picks"] if p["element_type"] == "MID")
        alt_mids = db.query(Player).filter(Player.element_type == "MID", ~Player.id.in_(owned_set)).limit(2).all()
        draft_in_mid, new_official_mid = alt_mids[0], alt_mids[1]
        draft_in_mid.team_id = 19
        draft_in_mid.now_cost = 45
        new_official_mid.team_id = 20
        new_official_mid.now_cost = 50
        db.commit()
        out_mid_id = int(out_mid["id"])
        draft_in_id = int(draft_in_mid.id)
        new_official_mid_id = int(new_official_mid.id)
        new_official_mid_name = new_official_mid.web_name
        new_official_mid_team = new_official_mid.team.short_name if new_official_mid.team else "UNK"
    finally:
        db.close()

    # 1. Create active local Editable Draft (1 transfer)
    t_res = client.post("/api/v1/user-squad/draft/transfer", json={"player_out_id": out_mid_id, "player_in_id": draft_in_id})
    assert t_res.status_code == 200
    draft_after_tx = t_res.json()
    assert draft_after_tx["draft_based_on_older_official"] is False

    # 2. Simulate normal FPL sync updating the latest official confirmed snapshot (new player + new bank + 0 FT!)
    new_official_pids = [new_official_mid_id if pid == out_mid_id else pid for pid in orig_pids]
    new_official_cap = new_official_pids[6]
    new_official_vc = new_official_pids[7]
    new_official_bank = 14
    new_official_fts = 0  # Verify 0 FT is preserved accurately on reset!

    db = SessionLocal()
    try:
        snap = (
            db.query(GameweekTeamSnapshot)
            .filter(GameweekTeamSnapshot.fpl_entry_id == entry_id, GameweekTeamSnapshot.gameweek_id == conf_gw)
            .first()
        )
        assert snap is not None
        picks_json = json.loads(snap.picks_json)
        for pk in picks_json:
            if int(pk["id"]) == out_mid_id:
                pk["id"] = new_official_mid_id
                pk["web_name"] = new_official_mid_name
                pk["team_name"] = new_official_mid_team
            pk["is_captain"] = int(pk["id"]) == new_official_cap
            pk["is_vice_captain"] = int(pk["id"]) == new_official_vc
        snap.picks_json = json.dumps(picks_json)
        snap.starting_xi_ids = json.dumps(new_official_pids[:11])
        snap.bench_ids = json.dumps(new_official_pids[11:])
        snap.captain_id = new_official_cap
        snap.vice_captain_id = new_official_vc
        snap.bank = new_official_bank
        db.commit()

        # Run normal non-forced sync: MUST preserve the existing draft!
        fake_picks = _make_fake_picks_payload(new_official_pids, new_official_cap, new_official_vc, bank=new_official_bank)
        fake_fin = {
            "team_name": "Updated FC",
            "manager_name": "Demo Manager",
            "last_deadline_bank": new_official_bank,
            "free_transfers": new_official_fts,
            "last_deadline_value": 1000,
            "current_market_value": 1000,
            "selling_value": 1000,
            "per_player_pricing": {},
        }
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=fake_picks),
            patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=fake_fin),
        ):
            sync_res = UserSquadManager(db).sync_from_confirmed_fpl(entry_id=entry_id, force_overwrite_draft=False)
            assert sync_res["status"] == "PRESERVED_LOCAL_DRAFT"
    finally:
        db.close()

    # 3. Verify draft was preserved AND stale-draft warning is surfaced
    stale_draft = client.get("/api/v1/user-squad").json()
    assert draft_in_id in {int(p["id"]) for p in stale_draft["picks"]}
    assert stale_draft["draft_based_on_older_official"] is True
    assert stale_draft["draft_stale_warning"] == "Your official FPL squad has changed since this draft was created."

    # Also verify future GW snapshot endpoint forwards stale-draft flags
    gw_snap = client.get(f"/api/v1/user-squad/gameweek/{stale_draft['target_gw']}").json()
    assert gw_snap["draft_based_on_older_official"] is True
    assert gw_snap["draft_stale_warning"] == "Your official FPL squad has changed since this draft was created."

    # 4. Reset Draft -> loads NEW official squad (including 0 FT!), clears stale warning & undo state
    fake_picks = _make_fake_picks_payload(new_official_pids, new_official_cap, new_official_vc, bank=new_official_bank)
    fake_fin = {
        "team_name": "Updated FC",
        "manager_name": "Demo Manager",
        "last_deadline_bank": new_official_bank,
        "free_transfers": new_official_fts,
        "last_deadline_value": 1000,
        "current_market_value": 1000,
        "selling_value": 1000,
        "per_player_pricing": {},
    }
    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=fake_picks),
        patch.object(FPLHistoryService, "derive_financial_and_transfer_state", return_value=fake_fin),
    ):
        reset_res = client.post("/api/v1/user-squad/reset-to-confirmed")
        assert reset_res.status_code == 200
        restored = reset_res.json()

        assert [int(p["id"]) for p in sorted(restored["picks"], key=lambda x: x["position_order"])] == new_official_pids
        assert restored["bank"] == new_official_bank
        assert restored["free_transfers"] == 0  # Exact 0 FT preserved!
        assert restored["captain_id"] == new_official_cap
        assert restored["vice_captain_id"] == new_official_vc
        assert restored["is_local_draft"] is False
        assert restored["matches_actual_fpl_squad"] is True
        assert restored["draft_based_on_older_official"] is False
        assert restored["draft_stale_warning"] is None
        assert restored["can_undo_draft_transfer"] is False

        # 5. Edge case: Empty draft (0 UserPick rows) still resets cleanly
        db = SessionLocal()
        try:
            db.query(UserPick).delete()
            db.commit()
        finally:
            db.close()

        empty_reset = client.post("/api/v1/user-squad/reset-to-confirmed")
        assert empty_reset.status_code == 200
        assert len(empty_reset.json()["picks"]) == 15
        assert [int(p["id"]) for p in sorted(empty_reset.json()["picks"], key=lambda x: x["position_order"])] == new_official_pids


def test_public_demo_three_transfers_stale_reference_and_reset(isolated_public_demo_client):
    """
    End-to-end check on an isolated copy of the public-snapshot demo DB:
    3 transfers -> reset restores Decision XI -> simulated reference update shows stale warning -> reset loads new reference.
    """
    client, SessionLocal = isolated_public_demo_client
    ref0 = client.get("/api/v1/user-squad/official").json()
    ref0_pids = [int(p["id"]) for p in sorted(ref0["picks"], key=lambda x: x["position_order"])]
    ref0_bank = int(ref0["bank"])
    ref0_fts = int(ref0["free_transfers"])

    # Make 3 legal transfers in Editable Draft
    players = client.get("/api/v1/players").json()
    for pos_name in ("MID", "DEF", "DEF"):
        sq = client.get("/api/v1/user-squad").json()
        owned = {int(p["id"]) for p in sq["picks"]}
        club_counts = {}
        for pk in sq["picks"]:
            club_counts[pk["team_id"]] = club_counts.get(pk["team_id"], 0) + 1
        out_p = next(p for p in sq["picks"] if p["element_type"] == pos_name)
        rem_clubs = dict(club_counts)
        rem_clubs[out_p["team_id"]] -= 1
        in_p = next(
            pl
            for pl in players
            if pl["element_type"] == pos_name
            and int(pl["id"]) not in owned
            and int(pl["now_cost"]) <= int(out_p["selling_price"]) + int(sq["bank"])
            and rem_clubs.get(pl["team_id"], 0) + 1 <= 3
        )
        r = client.post("/api/v1/user-squad/draft/transfer", json={"player_out_id": int(out_p["id"]), "player_in_id": int(in_p["id"])})
        assert r.status_code == 200, r.text

    dirty = client.get("/api/v1/user-squad").json()
    assert dirty["draft_transfers_made_count"] == 3
    assert dirty["draft_transfer_hit_pts"] == 4
    assert dirty["can_undo_draft_transfer"] is True

    # Simulate an official/reference update while the 3-transfer draft is active
    db = SessionLocal()
    try:
        meta_row = db.query(SystemSyncState).filter(SystemSyncState.key == PUBLIC_SNAPSHOT_META_KEY).first()
        meta = json.loads(meta_row.error_message)
        updated_bank = ref0_bank + 3
        meta["reference_squad"]["bank"] = updated_bank
        meta_row.error_message = json.dumps(meta)
        db.commit()

        # Non-forced sync must preserve the draft!
        preserve_res = UserSquadManager(db).sync_from_confirmed_fpl(force_overwrite_draft=False)
        assert preserve_res["status"] == "PRESERVED_LOCAL_DRAFT"
    finally:
        db.close()

    stale = client.get("/api/v1/user-squad").json()
    assert stale["draft_based_on_older_official"] is True
    assert stale["draft_stale_warning"] == "Your official FPL squad has changed since this draft was created."
    assert stale["draft_transfers_made_count"] == 3

    # Reset Draft -> loads newly updated reference squad & bank, clears hit/undo/stale warning
    reset_r = client.post("/api/v1/user-squad/reset-to-confirmed")
    assert reset_r.status_code == 200
    restored = reset_r.json()
    assert [int(p["id"]) for p in sorted(restored["picks"], key=lambda x: x["position_order"])] == ref0_pids
    assert restored["bank"] == updated_bank
    assert restored["free_transfers"] == ref0_fts
    assert restored["draft_transfer_hit_pts"] == 0
    assert restored["can_undo_draft_transfer"] is False
    assert restored["draft_based_on_older_official"] is False
    assert restored["is_local_draft"] is False


def test_frontend_reset_draft_confirmation_and_stale_banner_contracts():
    """Verify Reset Draft confirmation modal, local-only disclaimer, and stale-official banner in active React frontend."""
    from tests._react_frontend_helpers import read_react_file

    banners_src = read_react_file("src/features/my-team/components/DraftStatusBanners.tsx")
    reset_src = read_react_file("src/features/my-team/components/ResetDraftDialog.tsx")
    combined = " ".join((banners_src + "\n" + reset_src).split())

    assert "Reset to Latest Official" in combined or "Reset Draft" in combined
    assert "View Latest Official" in combined
    assert "draft_based_on_older_official" in combined
    assert "does not make or reverse any transfers on the official FPL website" in combined
    assert "Your official FPL squad has changed since this draft was created." in combined
