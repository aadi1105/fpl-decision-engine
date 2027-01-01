"""
Product Development P2 — Comprehensive Test Suite for Captaincy & Playing XI Intelligence.

Covers all required validation scenarios on isolated in-memory SQLite databases plus
live read-only DB verification:
  1.  All 8 official FPL legal formations evaluated and strictly validated
  2.  Position & squad legality constraints (and rejection of illegal lineups on apply)
  3.  Captain & Vice-Captain eligibility, archetypes (Highest xP / Lower Risk / Higher Upside),
      honest marginal Close Call vs Clear Edge conviction, and Triple Captain handling
  4.  Double Gameweek (DGW) fixture aggregation & captaincy/XI priority
  5.  Injured, suspended, unavailable, and Blank Gameweek (BGW) players benched & excluded from C/VC
  6.  Players with uncertain minutes (doubtful/rotation risk -> floor vs upside & minutes_risk)
  7.  Bench goalkeeper rule (slot 12 fixed, auto-subs exclusively for starting GKP)
  8.  Exact FPL formation-constrained auto-substitution & bench-order logic
  9.  Editable Draft vs Actual Squad isolation + atomic apply + Undo & Reset
  10. Missing projections & incomplete (< 15) squad graceful handling
  11. Live read-only GW18 squad validation
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base, SessionLocal
from backend.decision.lineup_intelligence import (
    LEGAL_FORMATIONS,
    LineupIntelligenceEngine,
    _compute_auto_sub_ev,
)
from backend.models import (
    Fixture,
    Gameweek,
    GameweekTeamSnapshot,
    Player,
    PlayerProjection,
    Team,
    UserPick,
    UserSquad,
)
from backend.user.user_squad import UserSquadManager


def _create_isolated_session() -> Session:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return TestingSession()


def _seed_p2_world(
    db: Session,
    *,
    overrides: Optional[Dict[int, Dict[str, Any]]] = None,
    custom_fixtures: Optional[List[Dict[str, Any]]] = None,
    starter_ids: Optional[List[int]] = None,
    bench_ids: Optional[List[int]] = None,
    captain_id: int = 13,
    vice_captain_id: int = 8,
    active_chip: Optional[str] = None,
    omit_projection_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Seed deterministic 10-team, GW18 upcoming world with a 15-player squad (IDs 1..15)."""
    clubs = [
        (1, "Arsenal", "ARS"),
        (2, "Liverpool", "LIV"),
        (3, "Man City", "MCI"),
        (4, "Chelsea", "CHE"),
        (5, "Newcastle", "NEW"),
        (6, "Aston Villa", "AVL"),
        (7, "Brighton", "BHA"),
        (8, "Brentford", "BRE"),
        (9, "Fulham", "FUL"),
        (10, "Wolves", "WOL"),
    ]
    for tid, name, short in clubs:
        db.add(Team(id=tid, name=name, short_name=short, strength=3))

    dt = datetime(2026, 12, 26, 11, 0, 0)
    db.add(Gameweek(id=17, name="Gameweek 17", deadline_time=dt, is_current=True, finished=False))
    db.add(Gameweek(id=18, name="Gameweek 18", deadline_time=dt + timedelta(days=7), is_next=True, finished=False))

    if custom_fixtures is not None:
        for fid, fx in enumerate(custom_fixtures, start=1):
            db.add(
                Fixture(
                    id=fid,
                    event_id=18,
                    team_h_id=fx["team_h"],
                    team_a_id=fx["team_a"],
                    team_h_difficulty=fx.get("h_diff", 3),
                    team_a_difficulty=fx.get("a_diff", 3),
                    kickoff_time=dt + timedelta(days=7),
                )
            )
    else:
        for fid, (h, a) in enumerate([(1, 10), (2, 9), (3, 8), (4, 7), (5, 6)], start=1):
            db.add(
                Fixture(
                    id=fid,
                    event_id=18,
                    team_h_id=h,
                    team_a_id=a,
                    team_h_difficulty=2,
                    team_a_difficulty=4,
                    kickoff_time=dt + timedelta(days=7),
                )
            )

    base_players = [
        # (id, name, pos, team_id, cost, xp, xmins, status, chance)
        (1, "GkMain", "GKP", 1, 50, 4.4, 90.0, "a", 100),
        (2, "GkSub", "GKP", 9, 40, 3.2, 90.0, "a", 100),
        (3, "Def1", "DEF", 1, 60, 4.6, 90.0, "a", 100),
        (4, "Def2", "DEF", 2, 55, 4.3, 88.0, "a", 100),
        (5, "Def3", "DEF", 3, 55, 4.1, 86.0, "a", 100),
        (6, "Def4", "DEF", 4, 50, 3.8, 84.0, "a", 100),
        (7, "Def5", "DEF", 10, 40, 2.1, 65.0, "a", 100),
        (8, "MidStar", "MID", 2, 105, 6.4, 90.0, "a", 100),
        (9, "Mid2", "MID", 4, 80, 5.2, 86.0, "a", 100),
        (10, "Mid3", "MID", 5, 70, 4.7, 82.0, "a", 100),
        (11, "Mid4", "MID", 6, 65, 4.0, 78.0, "a", 100),
        (12, "Mid5", "MID", 8, 50, 3.1, 70.0, "a", 100),
        (13, "FwdStar", "FWD", 3, 140, 7.6, 90.0, "a", 100),
        (14, "Fwd2", "FWD", 5, 80, 5.0, 84.0, "a", 100),
        (15, "Fwd3", "FWD", 7, 60, 4.5, 80.0, "a", 100),
    ]

    omit_set = set(omit_projection_ids or [])
    specs: Dict[int, Dict[str, Any]] = {}
    for pid, name, pos, tid, cost, xp, xm, st, ch in base_players:
        sp = {
            "id": pid,
            "web_name": name,
            "pos": pos,
            "team_id": tid,
            "cost": cost,
            "xp": xp,
            "xmins": xm,
            "status": st,
            "chance": ch,
        }
        if overrides and pid in overrides:
            sp.update(overrides[pid])
        specs[pid] = sp

        db.add(
            Player(
                id=sp["id"],
                web_name=sp["web_name"],
                element_type=sp["pos"],
                team_id=sp["team_id"],
                now_cost=sp["cost"],
                status=sp["status"],
                chance_of_playing_next_round=sp["chance"],
                minutes=1100 if sp["xmins"] > 0 else 0,
            )
        )
        if pid not in omit_set:
            db.add(
                PlayerProjection(
                    player_id=pid,
                    gameweek_id=18,
                    source="internal",
                    expected_points=float(sp["xp"]),
                    expected_minutes=float(sp["xmins"]),
                )
            )

    entry_id = 777001
    sq = UserSquad(
        fpl_entry_id=entry_id,
        name="P2 Test XI",
        bank=10,
        free_transfers=2,
        active_chip=active_chip,
    )
    db.add(sq)
    db.flush()

    st_ids = list(starter_ids or [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14])  # Default 4-4-2
    bn_ids = list(bench_ids or [2, 15, 12, 7])
    picks_json = []
    for idx, pid in enumerate(st_ids + bn_ids, start=1):
        is_c = (pid == captain_id)
        is_vc = (pid == vice_captain_id)
        mult = (3 if active_chip == "triplecaptain" else 2) if is_c else (1 if idx <= 11 else 0)
        db.add(
            UserPick(
                squad_id=sq.id,
                player_id=pid,
                position=idx,
                is_captain=is_c,
                is_vice_captain=is_vc,
                multiplier=mult,
            )
        )
        picks_json.append(
            {
                "id": pid,
                "element": pid,
                "web_name": specs[pid]["web_name"],
                "position_order": idx,
                "is_starter": idx <= 11,
                "is_captain": is_c,
                "is_vice_captain": is_vc,
                "multiplier": mult,
            }
        )

    db.add(
        GameweekTeamSnapshot(
            fpl_entry_id=entry_id,
            gameweek_id=17,
            picks_json=json.dumps(picks_json),
            starting_xi_ids=json.dumps(st_ids),
            bench_ids=json.dumps(bn_ids),
            captain_id=captain_id,
            vice_captain_id=vice_captain_id,
            active_chip=active_chip or "none",
            starting_xi_points=60,
            captain_bonus=10,
            bench_points=8,
            transfers_count=0,
            points_cost=0,
            net_gw_score=60,
            overall_points=950,
            bank=10,
            team_value=1000,
            is_final=True,
        )
    )
    db.commit()
    return {"entry_id": entry_id, "squad_id": sq.id, "starter_ids": st_ids, "bench_ids": bn_ids}


def _assert_all_formations_legal(db: Session, res: Dict[str, Any]) -> None:
    assert res["status"] == "OK"
    players_map = {int(p.id): p for p in db.query(Player).all()}
    valid_strs = {f"{d}-{m}-{f}" for d, m, f in LEGAL_FORMATIONS}

    for opt in res["formation_options"]:
        assert opt["formation"] in valid_strs
        s_ids = opt["starter_ids"]
        b_ids = opt["bench_ids"]
        assert len(s_ids) == 11 and len(set(s_ids)) == 11
        assert len(b_ids) == 4 and len(set(b_ids)) == 4
        assert not (set(s_ids) & set(b_ids))

        xi_pos = {"GKP": 0, "DEF": 0, "MID": 0, "FWD": 0}
        for pid in s_ids:
            xi_pos[players_map[pid].element_type] += 1
        assert xi_pos["GKP"] == 1
        assert 3 <= xi_pos["DEF"] <= 5
        assert 2 <= xi_pos["MID"] <= 5
        assert 1 <= xi_pos["FWD"] <= 3
        assert f"{xi_pos['DEF']}-{xi_pos['MID']}-{xi_pos['FWD']}" == opt["formation"]

        # Bench slot 12 (first bench ID) MUST be the backup GKP
        assert players_map[b_ids[0]].element_type == "GKP"
        assert opt["bench_order"]["slots"][0]["slot_position"] == 12
        assert opt["bench_order"]["slots"][0]["slot_label"] == "GK"
        assert opt["captain_id"] in s_ids
        assert opt["vice_captain_id"] in s_ids
        assert opt["captain_id"] != opt["vice_captain_id"]


# ---------------------------------------------------------------------------
# 1. All 8 Legal Formations Evaluated & Strongest Formation Recommended
# ---------------------------------------------------------------------------

def test_evaluates_all_8_legal_formations_and_recommends_strongest_xi():
    db = _create_isolated_session()
    try:
        meta = _seed_p2_world(db)  # Default current is 4-4-2 with Fwd3 (4.5) benched behind Def4 (3.8)
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)

        assert len(res["formation_options"]) == 8
        rec = res["recommended_lineup"]
        # Fwd3 (4.5) replaces Def4 (3.8) -> 3-4-3 strictly beats 4-4-2 (+0.70 xP)!
        assert rec["formation"] == "3-4-3"
        assert 15 in rec["starter_ids"]
        assert 6 in rec["bench_ids"]
        assert rec["delta_projected_xp_vs_current"] == pytest.approx(0.70, abs=0.05)
        assert rec["captain_id"] == 13  # FwdStar (7.6)
        assert rec["vice_captain_id"] == 8  # MidStar (6.4, different club!)
        assert rec["captaincy"]["conviction"] == "CLEAR"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 2 & 3. Captaincy Archetypes, Honest Close Call Margin & Triple Captain
# ---------------------------------------------------------------------------

def test_captaincy_marginal_close_call_distinct_risk_and_triple_captain():
    db = _create_isolated_session()
    try:
        # FwdStar has slightly higher xP (6.5) but doubtful (75%, lower xMins),
        # while MidStar has 6.35 xP and 90 nailed xMins -> Close call + Lower risk alternative!
        meta = _seed_p2_world(
            db,
            overrides={
                13: {"xp": 6.50, "xmins": 58.0, "status": "d", "chance": 75},
                8: {"xp": 6.35, "xmins": 90.0, "status": "a", "chance": 100},
                9: {"xp": 5.80, "xmins": 88.0, "status": "a", "chance": 100},
            },
            captain_id=14,  # Current captain is weaker Fwd2 (5.0)
        )
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)

        cap = res["recommended_lineup"]["captaincy"]
        assert cap["recommended_captain"]["player_id"] == 13
        assert cap["conviction"] == "MARGINAL"
        assert cap["conviction_label"] == "Close call"
        assert cap["lower_risk_captain"]["player_id"] == 8
        assert cap["captain_gain_vs_current"] == pytest.approx(1.50, abs=0.05)
        assert cap["captain_changed"] is True
        assert any(a["role_tag"] == "Lower risk" and a["player_id"] == 8 for a in cap["alternatives"])

        # Triple Captain doubles the captaincy bonus & gain!
        res_tc = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            chip_override="triplecaptain",
            use_projection_engine=False,
        )
        assert res_tc["recommended_lineup"]["captaincy"]["triple_captain_active"] is True
        assert res_tc["recommended_lineup"]["captain_bonus_xp"] == pytest.approx(13.0, abs=0.05)
        assert res_tc["recommended_lineup"]["captaincy"]["captain_gain_vs_current"] == pytest.approx(3.0, abs=0.05)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Double Gameweek (DGW) Player Priority & Aggregated Probabilities
# ---------------------------------------------------------------------------

def test_double_gameweek_player_detected_and_prioritized_in_xi_and_captaincy():
    db = _create_isolated_session()
    try:
        # Team 4 (Chelsea: Def4 + Mid2) plays TWICE in GW18!
        fixtures = [
            {"team_h": 1, "team_a": 10, "h_diff": 2, "a_diff": 4},
            {"team_h": 2, "team_a": 9, "h_diff": 2, "a_diff": 4},
            {"team_h": 3, "team_a": 8, "h_diff": 2, "a_diff": 4},
            {"team_h": 4, "team_a": 7, "h_diff": 2, "a_diff": 4},
            {"team_h": 4, "team_a": 6, "h_diff": 2, "a_diff": 4},  # Team 4 DGW!
            {"team_h": 5, "team_a": 6, "h_diff": 3, "a_diff": 3},
        ]
        meta = _seed_p2_world(
            db,
            custom_fixtures=fixtures,
            overrides={
                9: {"xp": 10.2, "xmins": 165.0},  # Mid2 DGW monster!
                6: {"xp": 7.1, "xmins": 160.0},   # Def4 DGW!
            },
        )
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)

        rec = res["recommended_lineup"]
        assert rec["captain_id"] == 9
        assert rec["captaincy"]["recommended_captain"]["is_double_gw"] is True
        assert "Double Gameweek" in rec["captaincy"]["recommended_captain"]["rationale"]
        assert 6 in rec["starter_ids"]  # DGW Def4 must start!
        # DGW probability aggregation keeps p_play strictly bounded in [0, 1]
        mid2_prof = next(p for p in res["squad_risk_profiles"] if p["id"] == 9)
        assert mid2_prof["is_double_gw"] is True
        assert 0.9 <= mid2_prof["p_play"] <= 1.0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. Injured, Suspended, Unavailable & Blank GW Players Benched & Never Captained
# ---------------------------------------------------------------------------

def test_injured_suspended_and_blank_gw_players_benched_and_excluded_from_captaincy():
    db = _create_isolated_session()
    try:
        # Team 5 has NO fixture in GW18 (Blank GW for Mid3=10 & Fwd2=14!)
        fixtures = [
            {"team_h": 1, "team_a": 10},
            {"team_h": 2, "team_a": 9},
            {"team_h": 3, "team_a": 8},
            {"team_h": 4, "team_a": 7},
            {"team_h": 6, "team_a": 9},
        ]
        meta = _seed_p2_world(
            db,
            custom_fixtures=fixtures,
            overrides={
                13: {"status": "i", "chance": 0, "xp": 9.9, "xmins": 0.0},  # Injured FwdStar with stale high xP!
                10: {"xp": 5.5},  # Team 5 BLANK GW!
                14: {"team_id": 6},  # Healthy Fwd2 plays for Team 6 so exactly 3 outfielders are unavailable
                7: {"status": "s", "chance": 0, "xp": 3.0, "xmins": 0.0},  # Suspended Def5
            },
            captain_id=13,
        )
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)

        rec = res["recommended_lineup"]
        # Injured FwdStar (13), Blank Mid3 (10), and Suspended Def5 (7) MUST ALL BE BENCHED!
        assert 13 in rec["bench_ids"]
        assert 10 in rec["bench_ids"]
        assert 7 in rec["bench_ids"]
        assert rec["captain_id"] == 8  # Healthy MidStar takes armband!
        assert rec["captain_id"] not in (13, 10, 7)
        assert rec["vice_captain_id"] not in (13, 10, 7)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 7 & 8. Bench Goalkeeper Rule & Exact FPL Formation-Constrained Auto-Sub Order
# ---------------------------------------------------------------------------

def test_auto_sub_bench_order_respects_fpl_formation_legality_not_naive_xp_sort():
    """
    Verify _compute_auto_sub_ev and bench ordering follow exact FPL auto-sub rules:
      - In a 3-5-2 XI where one starting DEF has high non-appearance risk (p_zero = 0.50)
        and starting MIDs/FWDs are nailed (p_zero = 0.02):
      - Bench has:
          * BenchDef (DEF, 3.6 xP, p_play = 0.95)
          * BenchFwd (FWD, 3.8 xP, p_play = 0.90) — higher raw xP, CANNOT replace a missing DEF in 3-5-2!
          * BenchMid (MID, 2.0 xP, p_play = 0.85)
      - Also verify Bench GKP auto-subs ONLY for starting GKP, never outfield!
    """
    def _mk(pid: int, pos: str, xp: float, p_play: float) -> Dict[str, Any]:
        return {
            "id": pid,
            "web_name": f"P{pid}",
            "position": pos,
            "is_available": p_play > 0,
            "effective_xp": xp,
            "p_play": p_play,
            "p_zero": round(1.0 - p_play, 4),
            "p_start": p_play,
        }

    # 3-5-2 starters: 1 GKP (p_zero=0.10), 3 DEF (one risky p_zero=0.50!), 5 MID (nailed), 2 FWD (nailed)
    starters = [
        _mk(1, "GKP", 4.0, 0.90),
        _mk(3, "DEF", 4.5, 0.98),
        _mk(4, "DEF", 4.3, 0.98),
        _mk(5, "DEF", 4.0, 0.50),  # Risky 3rd DEF!
        _mk(8, "MID", 6.0, 0.98),
        _mk(9, "MID", 5.5, 0.98),
        _mk(10, "MID", 5.0, 0.98),
        _mk(11, "MID", 4.8, 0.98),
        _mk(12, "MID", 4.5, 0.98),
        _mk(13, "FWD", 7.0, 0.98),
        _mk(14, "FWD", 5.2, 0.98),
    ]
    bench_gk = _mk(2, "GKP", 3.5, 0.95)
    bench_def = _mk(6, "DEF", 3.6, 0.95)
    bench_fwd = _mk(15, "FWD", 3.8, 0.90)
    bench_mid = _mk(7, "MID", 2.0, 0.85)

    # GK sub EV must equal p_zero(GK1) * xp(GK2) = 0.10 * 3.5 = 0.35
    ev = _compute_auto_sub_ev(starters, bench_gk, [bench_fwd, bench_def, bench_mid])
    assert ev["gk_sub_ev"] == pytest.approx(0.35, abs=0.01)
    # Even when bench_fwd is slot 1, a missing 3rd DEF in 3-5-2 MUST skip bench_fwd and trigger bench_def!
    assert ev["outfield_sub_ev"] > 1.5

    # If NO DEF is on the bench (only MID + FWD), missing 3rd DEF in 3-5-2 yields ZERO sub points for that DEF!
    ev_no_def = _compute_auto_sub_ev(starters, bench_gk, [bench_fwd, bench_mid])
    assert ev["outfield_sub_ev"] > ev_no_def["outfield_sub_ev"] + 1.4


def test_unavailable_bench_player_placed_last_and_gk_always_slot_12():
    db = _create_isolated_session()
    try:
        meta = _seed_p2_world(
            db,
            overrides={
                7: {"status": "i", "chance": 0, "xp": 0.0, "xmins": 0.0},  # Injured Def5 -> must be SUB 3!
                12: {"xp": 3.8, "xmins": 85.0},
                6: {"xp": 3.5, "xmins": 88.0},
            },
        )
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)

        bench_slots = res["recommended_lineup"]["bench_order"]["slots"]
        assert bench_slots[0]["slot_position"] == 12
        assert bench_slots[0]["position"] == "GKP"
        assert bench_slots[-1]["player_id"] == 7  # Injured player placed last (SUB 3)
        assert "Unavailable" in bench_slots[-1]["reason"]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 9. Editable Draft Isolation, Illegal Rejection, Undo & Reset
# ---------------------------------------------------------------------------

def test_apply_draft_lineup_isolated_validates_strictly_and_supports_undo():
    db = _create_isolated_session()
    try:
        meta = _seed_p2_world(db, captain_id=14, vice_captain_id=8)  # Starts in 4-4-2 with cap=14
        snap_before = db.query(GameweekTeamSnapshot).filter_by(fpl_entry_id=meta["entry_id"], gameweek_id=17).first()
        picks_before_json = snap_before.picks_json

        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        rec = res["recommended_lineup"]

        mgr = UserSquadManager(db)
        updated = mgr.apply_draft_lineup_recommendation(
            starter_ids=rec["starter_ids"],
            bench_ids=rec["bench_ids"],
            captain_id=rec["captain_id"],
            vice_captain_id=rec["vice_captain_id"],
        )

        # Editable Draft updated to 3-4-3, captain=13, exact bench order with GKP at slot 12
        assert updated["captain_id"] == 13
        assert updated["vice_captain_id"] == 8
        assert updated["is_local_draft"] is True
        assert updated["can_undo_draft_transfer"] is True
        assert [int(p["id"]) for p in updated["bench"]] == rec["bench_ids"]

        # Actual Squad snapshot MUST be byte-for-byte untouched!
        db.expire_all()
        snap_after = db.query(GameweekTeamSnapshot).filter_by(fpl_entry_id=meta["entry_id"], gameweek_id=17).first()
        assert snap_after.picks_json == picks_before_json

        # Illegal formation (only 2 DEF!) MUST be rejected with ValueError
        illegal_starters = [1, 3, 4, 8, 9, 10, 11, 12, 13, 14, 15]
        illegal_bench = [2, 5, 6, 7]
        with pytest.raises(ValueError):
            mgr.apply_draft_lineup_recommendation(
                starter_ids=illegal_starters,
                bench_ids=illegal_bench,
                captain_id=13,
                vice_captain_id=8,
            )

        # Captain on bench MUST be rejected
        with pytest.raises(ValueError, match="Captain must be in the Starting XI"):
            mgr.apply_draft_lineup_recommendation(
                starter_ids=rec["starter_ids"],
                bench_ids=rec["bench_ids"],
                captain_id=rec["bench_ids"][1],
                vice_captain_id=8,
            )

        # Same player as C and VC MUST be rejected
        with pytest.raises(ValueError, match="different players"):
            mgr.apply_draft_lineup_recommendation(
                starter_ids=rec["starter_ids"],
                bench_ids=rec["bench_ids"],
                captain_id=13,
                vice_captain_id=13,
            )

        # Undo restores exact original 4-4-2 lineup & captain=14!
        restored = mgr.undo_last_draft_transfer()
        assert restored["captain_id"] == 14
        assert set(int(p["id"]) for p in restored["starting_11"]) == set(meta["starter_ids"])
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 10. Missing Projections & Incomplete Squad Graceful Handling
# ---------------------------------------------------------------------------

def test_missing_projections_and_incomplete_squad_handled_cleanly():
    db = _create_isolated_session()
    try:
        # Omit projections for 2 players -> should warn cleanly and bench missing-projection players
        meta = _seed_p2_world(db, omit_projection_ids=[6, 12])
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        res = engine.generate_lineup_recommendation(
            fpl_entry_id=meta["entry_id"],
            target_gw=18,
            use_draft=True,
            use_projection_engine=False,
        )
        _assert_all_formations_legal(db, res)
        assert any("missing GW projections" in w for w in res["warnings"])
        p6 = next(p for p in res["squad_risk_profiles"] if p["id"] == 6)
        assert p6["projection_missing"] is True
        assert p6["gw_xp"] == 0.0
    finally:
        db.close()

    # Empty DB (< 15 squad) -> returns UNAVAILABLE_SQUAD without crashing
    db2 = _create_isolated_session()
    try:
        db2.add(Gameweek(id=18, name="Gameweek 18", is_next=True))
        db2.commit()
        res2 = LineupIntelligenceEngine(db2, read_only=True, allow_external_fetch=False).generate_lineup_recommendation(
            fpl_entry_id=999999,
            target_gw=18,
            use_projection_engine=False,
        )
        assert res2["status"] == "UNAVAILABLE_SQUAD"
        assert res2["recommended_lineup"] is None
        assert res2["formation_options"] == []
    finally:
        db2.close()


# ---------------------------------------------------------------------------
# 11. Live Read-Only GW18 Validation
# ---------------------------------------------------------------------------

def test_live_db_gw18_lineup_intelligence_valid_and_fast():
    db = SessionLocal()
    try:
        sq = db.query(UserSquad).first()
        if not sq or not sq.fpl_entry_id:
            pytest.skip("No configured UserSquad in local fpl_engine.db")

        res = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False).generate_lineup_recommendation(
            fpl_entry_id=int(sq.fpl_entry_id),
            use_draft=False,
        )
        _assert_all_formations_legal(db, res)
        assert len(res["formation_options"]) == 8
        assert res["uncertainty_disclosure"]
        assert res["recommended_lineup"]["total_projected_xp"] >= res["current_lineup"]["total_projected_xp"] - 0.5
    finally:
        db.close()
