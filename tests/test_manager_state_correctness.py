import json
from unittest.mock import patch

import pytest

from backend.database import SessionLocal
from backend.decision.decision_engine import DecisionStateEngine
from backend.models import Gameweek, GameweekTeamSnapshot, Player, UserPick, UserSquad
from backend.services.fpl_history_service import (
    FPLHistoryService,
    SECOND_HALF_WILDCARD_START_GW,
    clear_history_cache,
)
from backend.user.user_squad import UserSquadManager


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _make_snapshot_picks(db_session, pids, cap_id, vc_id, mult_cap=2):
    players = {p.id: p for p in db_session.query(Player).filter(Player.id.in_(pids)).all()}
    out = []
    for idx, pid in enumerate(pids, start=1):
        p = players[pid]
        is_starter = idx <= 11
        is_cap = pid == cap_id
        is_vc = pid == vc_id
        out.append(
            {
                "id": pid,
                "web_name": p.web_name,
                "position": p.element_type,
                "team_name": p.team.short_name if p.team else "",
                "now_cost": p.now_cost,
                "position_order": idx,
                "is_starter": is_starter,
                "is_captain": is_cap,
                "is_vice_captain": is_vc,
                "multiplier": mult_cap if is_cap else (1 if is_starter else 0),
                "actual_pts": 5 if is_starter else 2,
            }
        )
    return out


def _pick_15_ids(db_session, offset=0):
    by_pos = {"GKP": [], "DEF": [], "MID": [], "FWD": []}
    for p in db_session.query(Player).order_by(Player.id.asc()).all():
        if p.element_type in by_pos:
            by_pos[p.element_type].append(p.id)
    # Valid 1-4-4-2 starters + 1 GKP + 1 DEF + 1 MID + 1 FWD bench
    gk = by_pos["GKP"][offset : offset + 2]
    df = by_pos["DEF"][offset : offset + 5]
    md = by_pos["MID"][offset : offset + 5]
    fw = by_pos["FWD"][offset : offset + 3]
    starters = [gk[0]] + df[:4] + md[:4] + fw[:2]
    bench = [gk[1], df[4], md[4], fw[2]]
    return starters + bench


def _set_gw_state(db_session, completed_through: int, live_gw=None):
    existing_ids = {g.id for g in db_session.query(Gameweek).all()}
    needed_max = max(completed_through + 1, (live_gw or 0) + 1)
    for gw_id in range(1, needed_max + 1):
        if gw_id not in existing_ids:
            db_session.add(Gameweek(id=gw_id, name=f"Gameweek {gw_id}"))
    db_session.flush()
    for g in db_session.query(Gameweek).all():
        g.finished = g.id <= completed_through
        g.data_checked = g.id <= completed_through
        g.is_previous = g.id == completed_through
        if live_gw is not None:
            g.is_current = g.id == live_gw
            g.is_next = g.id == live_gw + 1
        else:
            g.is_current = False
            g.is_next = g.id == completed_through + 1
    db_session.commit()


def _seed_freehit_scenario(db_session, entry_id=777001):
    """
    Seed GW6 (permanent squad A, bank=12) and GW7 (Free Hit temporary squad B, bank=1),
    with GW1..GW7 completed and GW8 upcoming.
    """
    clear_history_cache()
    _set_gw_state(db_session, completed_through=7, live_gw=None)

    perm_pids = _pick_15_ids(db_session, offset=0)
    fh_pids = _pick_15_ids(db_session, offset=1)
    assert set(perm_pids) != set(fh_pids)

    perm_cap, perm_vc = perm_pids[9], perm_pids[10]
    fh_cap, fh_vc = fh_pids[9], fh_pids[10]

    db_session.query(GameweekTeamSnapshot).filter(
        GameweekTeamSnapshot.fpl_entry_id == entry_id
    ).delete()

    perm_picks_json = json.dumps(_make_snapshot_picks(db_session, perm_pids, perm_cap, perm_vc))
    fh_picks_json = json.dumps(_make_snapshot_picks(db_session, fh_pids, fh_cap, fh_vc))

    snap6 = GameweekTeamSnapshot(
        fpl_entry_id=entry_id,
        gameweek_id=6,
        starting_xi_ids=json.dumps(perm_pids[:11]),
        bench_ids=json.dumps(perm_pids[11:]),
        captain_id=perm_cap,
        vice_captain_id=perm_vc,
        active_chip="none",
        starting_xi_points=62,
        captain_bonus=10,
        bench_points=8,
        transfers_count=0,
        points_cost=0,
        net_gw_score=62,
        overall_points=400,
        overall_rank=150000,
        bank=12,
        team_value=1015,
        is_final=True,
        picks_json=perm_picks_json,
    )
    snap7 = GameweekTeamSnapshot(
        fpl_entry_id=entry_id,
        gameweek_id=7,
        starting_xi_ids=json.dumps(fh_pids[:11]),
        bench_ids=json.dumps(fh_pids[11:]),
        captain_id=fh_cap,
        vice_captain_id=fh_vc,
        active_chip="freehit",
        starting_xi_points=78,
        captain_bonus=14,
        bench_points=6,
        transfers_count=0,
        points_cost=0,
        net_gw_score=78,
        overall_points=478,
        overall_rank=110000,
        bank=1,
        team_value=1010,
        is_final=True,
        picks_json=fh_picks_json,
    )
    db_session.add_all([snap6, snap7])

    squad = UserSquadManager(db_session).get_or_create_user_squad()
    squad.fpl_entry_id = entry_id
    squad.bank = 1
    squad.free_transfers = 1
    db_session.query(UserPick).filter(UserPick.squad_id == squad.id).delete()
    # Initially seed UserPick with the expired Free Hit 15 to verify reversion!
    for idx, pid in enumerate(fh_pids, start=1):
        db_session.add(
            UserPick(
                squad_id=squad.id,
                player_id=pid,
                position=idx,
                is_captain=(pid == fh_cap),
                is_vice_captain=(pid == fh_vc),
                multiplier=2 if pid == fh_cap else (1 if idx <= 11 else 0),
            )
        )
    db_session.commit()
    return {
        "entry_id": entry_id,
        "perm_pids": perm_pids,
        "fh_pids": fh_pids,
        "perm_cap": perm_cap,
        "perm_vc": perm_vc,
        "fh_cap": fh_cap,
        "fh_vc": fh_vc,
    }


def _mock_picks_payload(pids, cap_id, vc_id, active_chip=None, bank=0):
    return {
        "active_chip": active_chip,
        "entry_history": {"bank": bank, "value": 1015, "points": 60, "total_points": 450},
        "picks": [
            {
                "element": pid,
                "position": idx,
                "is_captain": (pid == cap_id),
                "is_vice_captain": (pid == vc_id),
                "multiplier": 2 if pid == cap_id else (1 if idx <= 11 else 0),
            }
            for idx, pid in enumerate(pids, start=1)
        ],
    }


# ---------------------------------------------------------------------------
# 1. Post-Free Hit Squad Reversion
# ---------------------------------------------------------------------------

def test_post_freehit_sync_reverts_to_pre_fh_permanent_squad_and_bank(db_session):
    ctx = _seed_freehit_scenario(db_session)
    entry_id = ctx["entry_id"]

    fake_history = {
        "current": [
            {"event": gw, "event_transfers": 0, "event_transfers_cost": 0, "bank": 12 if gw < 7 else 1, "value": 1015}
            for gw in range(1, 8)
        ],
        "chips": [{"name": "freehit", "event": 7}],
    }
    fake_profile = {
        "name": "FH Test FC",
        "player_first_name": "Alex",
        "player_last_name": "Manager",
        "current_event": 7,
        "last_deadline_bank": 1,
        "last_deadline_value": 1010,
    }

    def fake_fetch_picks(self, eid, gw, force_refresh=False):
        if gw == 7:
            return _mock_picks_payload(ctx["fh_pids"], ctx["fh_cap"], ctx["fh_vc"], active_chip="freehit", bank=1)
        if gw == 6:
            return _mock_picks_payload(ctx["perm_pids"], ctx["perm_cap"], ctx["perm_vc"], active_chip=None, bank=12)
        return None

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", fake_fetch_picks),
        patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=fake_profile),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(FPLHistoryService, "fetch_element_summary", return_value=None),
    ):
        mgr = UserSquadManager(db_session)
        res = mgr.sync_from_confirmed_fpl(entry_id=entry_id, force_overwrite_draft=False)

    assert res["success"] is True
    assert res["status"] == "SYNCED_CONFIRMED_FPL"
    assert res["reverted_from_freehit_gw"] == 7
    assert res["effective_squad_gw"] == 6

    squad = db_session.query(UserSquad).first()
    synced_pids = [pk.player_id for pk in sorted(squad.picks, key=lambda x: x.position)]
    assert synced_pids == ctx["perm_pids"]
    assert squad.bank == 12  # Reverted to pre-FH GW6 bank (£1.2m), not temporary FH GW7 bank (£0.1m)
    assert squad.free_transfers == 5  # Banked FTs preserved across Free Hit (max 5)


def test_post_freehit_official_squad_and_decision_engine_revert_while_gw7_history_stays_fh(db_session):
    ctx = _seed_freehit_scenario(db_session)
    entry_id = ctx["entry_id"]

    fake_history = {
        "current": [
            {"event": gw, "event_transfers": 0, "event_transfers_cost": 0, "bank": 12 if gw < 7 else 1, "value": 1015}
            for gw in range(1, 8)
        ],
        "chips": [{"name": "freehit", "event": 7}],
    }

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value={"current_event": 7, "last_deadline_bank": 1}),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=None),
        patch.object(FPLHistoryService, "fetch_element_summary", return_value=None),
    ):
        # 1. Official confirmed squad entering GW8 must revert to GW6 permanent 15
        mgr = UserSquadManager(db_session)
        official = mgr.get_official_confirmed_squad_dict(current_gw=8)
        official_pids = [p["id"] for p in official["picks"]]
        assert official_pids == ctx["perm_pids"]
        assert official["reverted_from_freehit_gw"] == 7
        assert official["effective_squad_gw"] == 6
        assert official["bank"] == 12

        # 2. DecisionStateEngine (use_draft=False) must evaluate GW8 off the permanent GW6 15 + GW6 bank
        dec_state = DecisionStateEngine(db_session).build_decision_state(
            fpl_entry_id=entry_id,
            target_gw=8,
            use_draft=False,
        )
        assert dec_state.current_squad_ids == ctx["perm_pids"]
        assert dec_state.bank == 12

        # 3. Historical GW7 snapshot must STILL preserve the actual GW7 Free Hit 15
        hist_svc = FPLHistoryService(db_session)
        gw7_view = hist_svc.get_gameweek_snapshot(gw=7, fpl_entry_id=entry_id)
        gw7_pids = [p["id"] for p in gw7_view["picks"]]
        assert set(gw7_pids) == set(ctx["fh_pids"])
        assert gw7_view["active_chip"] == "freehit"


def test_post_freehit_repair_reverts_expired_fh_picks_without_explicit_draft(db_session):
    ctx = _seed_freehit_scenario(db_session)
    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    # Initially holds expired FH picks (no explicit draft marker)
    assert [pk.player_id for pk in sorted(squad.picks, key=lambda x: x.position)] == ctx["fh_pids"]

    mgr._ensure_valid_draft_from_confirmed_snapshot(squad, confirmed_gw=7)
    db_session.refresh(squad)
    assert [pk.player_id for pk in sorted(squad.picks, key=lambda x: x.position)] == ctx["perm_pids"]


def test_freehit_transfers_excluded_from_purchase_prices(db_session):
    clear_history_cache()
    _set_gw_state(db_session, completed_through=7, live_gw=None)
    p = db_session.query(Player).first()
    p.now_cost = 100  # £10.0m
    db_session.commit()

    fake_history = {
        "current": [{"event": gw, "event_transfers": 0, "event_transfers_cost": 0, "bank": 5, "value": 1000} for gw in range(1, 8)],
        "chips": [{"name": "freehit", "event": 7}],
    }
    # Permanent transfer in GW5 at 90 (£9.0m), followed by a Free Hit GW7 entry at 100 (£10.0m) that must be ignored
    fake_transfers = [
        {"element_in": p.id, "element_in_cost": 90, "element_out": 999999, "element_out_cost": 90, "event": 5, "time": "2026-09-20T10:00:00Z"},
        {"element_in": p.id, "element_in_cost": 100, "element_out": 999998, "element_out_cost": 100, "event": 7, "time": "2026-10-10T10:00:00Z"},
    ]
    svc = FPLHistoryService(db_session)
    with (
        patch.object(svc, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(svc, "fetch_fpl_entry_profile", return_value={"current_event": 7, "last_deadline_bank": 5}),
        patch.object(svc, "fetch_fpl_entry_transfers", return_value=fake_transfers),
        patch.object(svc, "fetch_fpl_entry_picks", return_value=None),
        patch.object(svc, "fetch_element_summary", return_value=None),
    ):
        fin = svc.derive_financial_and_transfer_state(target_entry_id=777002, squad_player_ids=[p.id])

    pricing = fin["per_player_pricing"][p.id]
    assert pricing["purchase_price"] == 90
    assert pricing["selling_price"] == 95  # 90 + (100 - 90) // 2
    assert pricing["price_source"] == "GW5_TRANSFER_RECORD"


# ---------------------------------------------------------------------------
# 2. Selling-Price Reconstruction (GW1, WC1, WC2 via /element-summary/)
# ---------------------------------------------------------------------------

def test_gw1_and_wildcard_selling_prices_reconstructed_via_element_summary_with_50pct_tax(db_session, monkeypatch):
    clear_history_cache()
    monkeypatch.setenv("ENABLE_OFFLINE_PRICE_FALLBACK", "false")
    monkeypatch.delenv("FPL_DEMO_MODE", raising=False)
    _set_gw_state(db_session, completed_through=23, live_gw=None)

    players = db_session.query(Player).order_by(Player.id.asc()).limit(4).all()
    p_gw1, p_wc1, p_wc2, p_drop = players
    p_gw1.now_cost = 157   # GW1 buy 150 -> rise +7 -> sell 153
    p_wc1.now_cost = 60    # GW4 WC1 buy 56 -> rise +4 -> sell 58
    p_wc2.now_cost = 85    # GW22 WC2 buy 80 -> rise +5 -> sell 82
    p_drop.now_cost = 72   # GW1 buy 75 -> drop -3 -> sell 72
    db_session.commit()

    fake_history = {
        "current": [{"event": gw, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000} for gw in range(1, 24)],
        "chips": [
            {"name": "wildcard", "event": 4},
            {"name": "wildcard", "event": 22},
        ],
    }

    def fake_picks(eid, gw, force_refresh=False):
        if gw == 1:
            return {"picks": [{"element": p_gw1.id}, {"element": p_drop.id}]}
        if gw == 3:
            return {"picks": [{"element": p_gw1.id}, {"element": p_drop.id}]}
        if gw == 4:
            return {"picks": [{"element": p_gw1.id}, {"element": p_drop.id}, {"element": p_wc1.id}]}
        if gw == 21:
            return {"picks": [{"element": p_gw1.id}, {"element": p_drop.id}, {"element": p_wc1.id}]}
        if gw == 22:
            return {"picks": [{"element": p_gw1.id}, {"element": p_drop.id}, {"element": p_wc1.id}, {"element": p_wc2.id}]}
        return None

    def fake_summary(pid, force_refresh=False):
        if pid == p_gw1.id:
            return {"history": [{"round": 1, "value": 150}]}
        if pid == p_wc1.id:
            return {"history": [{"round": 1, "value": 55}, {"round": 4, "value": 56}]}
        if pid == p_wc2.id:
            return {"history": [{"round": 1, "value": 78}, {"round": 22, "value": 80}]}
        if pid == p_drop.id:
            return {"history": [{"round": 1, "value": 75}]}
        return None

    svc = FPLHistoryService(db_session)
    with (
        patch.object(svc, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(svc, "fetch_fpl_entry_profile", return_value={"current_event": 23, "last_deadline_bank": 0}),
        patch.object(svc, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(svc, "fetch_fpl_entry_picks", side_effect=fake_picks),
        patch.object(svc, "fetch_element_summary", side_effect=fake_summary),
    ):
        fin = svc.derive_financial_and_transfer_state(
            target_entry_id=777003,
            squad_player_ids=[p_gw1.id, p_wc1.id, p_wc2.id, p_drop.id],
        )

    pr = fin["per_player_pricing"]
    assert pr[p_gw1.id]["purchase_price"] == 150
    assert pr[p_gw1.id]["selling_price"] == 153
    assert pr[p_gw1.id]["price_source"] == "GW1_INITIAL_SQUAD_ELEMENT_SUMMARY"

    assert pr[p_wc1.id]["purchase_price"] == 56
    assert pr[p_wc1.id]["selling_price"] == 58
    assert pr[p_wc1.id]["price_source"] == "GW4_WILDCARD_ELEMENT_SUMMARY"

    assert pr[p_wc2.id]["purchase_price"] == 80
    assert pr[p_wc2.id]["selling_price"] == 82
    assert pr[p_wc2.id]["price_source"] == "GW22_WILDCARD_ELEMENT_SUMMARY"

    assert pr[p_drop.id]["purchase_price"] == 75
    assert pr[p_drop.id]["selling_price"] == 72
    assert pr[p_drop.id]["price_source"] == "GW1_INITIAL_SQUAD_ELEMENT_SUMMARY"
    assert fin["selling_value"] == 153 + 58 + 82 + 72


def test_element_summary_disabled_in_demo_mode_and_fallback_labelled_honestly(db_session, monkeypatch):
    clear_history_cache()
    monkeypatch.setenv("FPL_DEMO_MODE", "true")
    svc = FPLHistoryService(db_session)
    with patch.object(svc.session, "get", side_effect=AssertionError("Outbound HTTP must not run in DEMO_MODE")):
        assert svc.fetch_element_summary(1) is None

    monkeypatch.delenv("FPL_DEMO_MODE", raising=False)
    monkeypatch.setenv("ENABLE_OFFLINE_PRICE_FALLBACK", "false")
    p = db_session.query(Player).first()
    p.now_cost = 80
    db_session.commit()
    fake_history = {"current": [{"event": 1, "event_transfers": 0, "event_transfers_cost": 0}], "chips": []}
    with (
        patch.object(svc, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(svc, "fetch_fpl_entry_profile", return_value={"current_event": 1, "last_deadline_bank": 0}),
        patch.object(svc, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(svc, "fetch_fpl_entry_picks", return_value={"picks": [{"element": p.id}]}),
        patch.object(svc, "fetch_element_summary", return_value=None),
    ):
        fin = svc.derive_financial_and_transfer_state(target_entry_id=777004, squad_player_ids=[p.id])

    assert fin["per_player_pricing"][p.id]["price_source"] == "GW1_INITIAL_SQUAD_FALLBACK_NOW_COST"
    assert fin["per_player_pricing"][p.id]["selling_price"] == 80


# ---------------------------------------------------------------------------
# 3. Two-Half Wildcard Accounting (WC1 GW1-GW19 vs WC2 GW20-GW38)
# ---------------------------------------------------------------------------

def test_two_half_wildcard_unlocks_wc2_in_gw20_and_tracks_both_uses(db_session):
    clear_history_cache()
    entry_id = 777005
    squad = UserSquadManager(db_session).get_or_create_user_squad()
    squad.fpl_entry_id = entry_id
    squad.active_chip = None
    db_session.commit()

    # Phase 1: WC1 played in GW4, BB GW2, TC GW3
    history_wc1_only = {
        "current": [{"event": gw, "points": 50, "total_points": gw * 50, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000} for gw in range(1, 20)],
        "chips": [
            {"name": "bboost", "event": 2},
            {"name": "3xc", "event": 3},
            {"name": "wildcard", "event": 4},
        ],
    }

    svc = FPLHistoryService(db_session)
    with patch.object(svc, "fetch_fpl_entry_history", return_value=history_wc1_only):
        # 1st half (GW8): wildcard IS used
        used_gw8 = svc.get_used_chips_map(entry_id, for_gw=8)
        assert used_gw8 == {"benchboost": 2, "triplecaptain": 3, "wildcard": 4}

        # 2nd half (GW20): WC2 is AVAILABLE!
        used_gw20 = svc.get_used_chips_map(entry_id, for_gw=SECOND_HALF_WILDCARD_START_GW)
        assert "wildcard" not in used_gw20
        assert used_gw20 == {"benchboost": 2, "triplecaptain": 3}

        # DecisionStateEngine at GW20 sees wildcard as available
        _set_gw_state(db_session, completed_through=19, live_gw=None)
        with (
            patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=history_wc1_only),
            patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value={"current_event": 19, "last_deadline_bank": 0}),
            patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
            patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=None),
            patch.object(FPLHistoryService, "fetch_element_summary", return_value=None),
        ):
            dec_gw20 = DecisionStateEngine(db_session).build_decision_state(fpl_entry_id=entry_id, target_gw=20)
            assert "wildcard" in dec_gw20.available_chips
            assert "benchboost" not in dec_gw20.available_chips

    # Phase 2: WC2 played in GW24 -> now used in 2nd half, and full history preserves BOTH [4, 24]
    history_wc1_and_wc2 = {
        "current": [{"event": gw, "points": 50, "total_points": gw * 50, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000} for gw in range(1, 25)],
        "chips": [
            {"name": "bboost", "event": 2},
            {"name": "3xc", "event": 3},
            {"name": "wildcard", "event": 4},
            {"name": "wildcard", "event": 24},
        ],
    }
    with patch.object(svc, "fetch_fpl_entry_history", return_value=history_wc1_and_wc2):
        full_hist = svc.get_used_chips_history(entry_id)
        assert full_hist["wildcard"] == [4, 24]
        used_gw25 = svc.get_used_chips_map(entry_id, for_gw=25)
        assert used_gw25["wildcard"] == 24


# ---------------------------------------------------------------------------
# 4. Bank & Free-Transfer Refresh When Preserving Local Drafts
# ---------------------------------------------------------------------------

def test_preserved_lineup_draft_refreshes_bank_and_fts_while_transfer_draft_keeps_custom_bank(db_session):
    clear_history_cache()
    entry_id = 777006
    _set_gw_state(db_session, completed_through=7, live_gw=None)

    base_pids = _pick_15_ids(db_session, offset=0)
    alt_pids = _pick_15_ids(db_session, offset=1)
    base_cap, base_vc = base_pids[9], base_pids[10]
    draft_cap = base_pids[8]  # Lineup/captaincy-only change (same 15 players)

    # Seed official GW7 snapshot with bank=15 (£1.5m)
    db_session.query(GameweekTeamSnapshot).filter(
        GameweekTeamSnapshot.fpl_entry_id == entry_id
    ).delete()
    db_session.add(
        GameweekTeamSnapshot(
            fpl_entry_id=entry_id,
            gameweek_id=7,
            starting_xi_ids=json.dumps(base_pids[:11]),
            bench_ids=json.dumps(base_pids[11:]),
            captain_id=base_cap,
            vice_captain_id=base_vc,
            active_chip="none",
            bank=15,
            team_value=1010,
            is_final=True,
            picks_json=json.dumps(_make_snapshot_picks(db_session, base_pids, base_cap, base_vc)),
        )
    )
    db_session.commit()

    # Official history gives 3 banked FTs entering GW8 (0 transfers in GW6 and GW7 after 1 in GW5 -> wait: 0 transfers all 7 GWs = 5 FTs, let's set 1 transfer in GW5 so GW6->2, GW7->3 FTs)
    fake_history = {
        "current": [
            {"event": 1, "event_transfers": 0, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 2, "event_transfers": 1, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 3, "event_transfers": 1, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 4, "event_transfers": 1, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 5, "event_transfers": 1, "event_transfers_cost": 0, "bank": 0, "value": 1000},
            {"event": 6, "event_transfers": 0, "event_transfers_cost": 0, "bank": 15, "value": 1010},
            {"event": 7, "event_transfers": 0, "event_transfers_cost": 0, "bank": 15, "value": 1010},
        ],
        "chips": [],
    }
    fake_profile = {
        "name": "Draft Refresh FC",
        "player_first_name": "Sam",
        "player_last_name": "Manager",
        "current_event": 7,
        "last_deadline_bank": 15,
        "last_deadline_value": 1010,
    }
    conf_picks_payload = _mock_picks_payload(base_pids, base_cap, base_vc, bank=15)

    mgr = UserSquadManager(db_session)
    squad = mgr.get_or_create_user_squad()
    squad.fpl_entry_id = entry_id
    db_session.commit()

    # Case A: Lineup/captaincy-only local draft with stale bank=0, free_transfers=1
    mgr.update_user_squad(
        player_ids=base_pids,
        bank=0,
        free_transfers=1,
        active_chip=None,
        captain_id=draft_cap,
        vice_captain_id=base_vc,
        starter_ids=base_pids[:11],
        validate_formation=True,
    )

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=conf_picks_payload),
        patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=fake_profile),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(FPLHistoryService, "fetch_element_summary", return_value=None),
    ):
        res_a = mgr.sync_from_confirmed_fpl(entry_id=entry_id, force_overwrite_draft=False)

    assert res_a["status"] == "PRESERVED_LOCAL_DRAFT"
    db_session.refresh(squad)
    assert next(pk.player_id for pk in squad.picks if pk.is_captain) == draft_cap  # Draft captain preserved
    assert squad.bank == 15            # Bank refreshed because 15-player roster unchanged
    assert squad.free_transfers == 3   # Official derived FTs refreshed

    # Case B: Hypothetical transfer local draft (different 15 players) with custom bank=25 and stale FT=1
    mgr.update_user_squad(
        player_ids=alt_pids,
        bank=25,
        free_transfers=1,
        active_chip="benchboost",
        captain_id=alt_pids[9],
        vice_captain_id=alt_pids[10],
        starter_ids=alt_pids[:11],
        validate_formation=True,
    )

    with (
        patch.object(FPLHistoryService, "fetch_fpl_entry_picks", return_value=conf_picks_payload),
        patch.object(FPLHistoryService, "fetch_fpl_entry_history", return_value=fake_history),
        patch.object(FPLHistoryService, "fetch_fpl_entry_profile", return_value=fake_profile),
        patch.object(FPLHistoryService, "fetch_fpl_entry_transfers", return_value=[]),
        patch.object(FPLHistoryService, "fetch_element_summary", return_value=None),
    ):
        res_b = mgr.sync_from_confirmed_fpl(entry_id=entry_id, force_overwrite_draft=False)
        # Also verify DecisionStateEngine official mode (use_draft=False) uses derived FTs & ignores draft chip!
        dec_official = DecisionStateEngine(db_session).build_decision_state(
            fpl_entry_id=entry_id, target_gw=8, use_draft=False
        )
        dec_draft = DecisionStateEngine(db_session).build_decision_state(
            fpl_entry_id=entry_id, target_gw=8, use_draft=True
        )

    assert res_b["status"] == "PRESERVED_LOCAL_DRAFT"
    db_session.refresh(squad)
    assert [pk.player_id for pk in sorted(squad.picks, key=lambda x: x.position)] == alt_pids
    assert squad.bank == 25            # Custom transfer-draft bank preserved
    assert squad.free_transfers == 3   # Official derived FTs refreshed
    assert dec_official.free_transfers == 3
    assert dec_official.active_chip is None
    assert dec_draft.active_chip == "benchboost"
