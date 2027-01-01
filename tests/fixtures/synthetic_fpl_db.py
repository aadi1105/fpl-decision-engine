"""
Deterministic synthetic FPL database fixture for clean-clone testing.

Provides a self-contained, network-free, reproducible synthetic dataset:
- 20 synthetic teams (Club 01 .. Club 20)
- 60 synthetic players across GKP (6), DEF (20), MID (22), FWD (12)
  - Includes the 32 canonical synthetic slot IDs referenced by offline
    Entry 100001 mock history/transfer fixtures plus 28 additional players
    for optimizer, filter, and transfer diversity
- Gameweeks 1..15 (GW1..GW7 finished, GW8 next actionable, GW8..GW15 upcoming)
- 150 deterministic fixtures (10 matches per GW across the 20 teams)
- Synthetic Manager Entry 100001 ("Synthetic FC", "Test Manager") with
  GW1..GW7 immutable GameweekTeamSnapshot records and GW7 UserSquad/UserPick state
- Fresh SystemSyncState markers

Zero real personal manager data, zero live FPL API calls, and zero local
backup database dependencies.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Dict, List, Tuple
from sqlalchemy.orm import Session

from backend.models import (
    Team,
    Player,
    Gameweek,
    Fixture,
    GameweekTeamSnapshot,
    UserSquad,
    UserPick,
    SystemSyncState,
)

SYNTHETIC_ENTRY_ID = 100001
SYNTHETIC_MANAGER_NAME = "Test Manager"
SYNTHETIC_TEAM_NAME = "Synthetic FC"

# (id, web_name, element_type, team_id, now_cost, minutes, goals, assists, cs, saves, bonus, bps, xg, xa, xgc, cbit, sel_pct, status)
# 32 canonical slot IDs matching offline Entry 100001 snapshots/transfers + 28 diverse pool players = 60 total.
# Max 3 players per team across all 20 teams; both SAVED_15_IDS and EXPECTED_GW7_SQUAD_IDS are 100% legal FPL squads.
_SYNTHETIC_PLAYERS: List[Tuple] = [
    # --- GKP (6) ---
    (1,   "Raya",         "GKP", 1,  55, 630, 0, 0, 4, 21, 5, 165, 0.00, 0.05, 5.2,  8, 28.5, "a"),
    (304, "Synth_GKP_02", "GKP", 10, 40, 540, 0, 0, 1, 18, 2, 118, 0.00, 0.00, 9.4,  5,  9.2, "a"),
    (496, "Synth_GKP_03", "GKP", 15, 45, 630, 0, 0, 3, 25, 6, 152, 0.00, 0.02, 7.1,  7, 16.4, "a"),
    (302, "Synth_GKP_04", "GKP", 11, 40, 270, 0, 0, 1, 10, 0,  62, 0.00, 0.00, 4.5,  3,  4.1, "a"),
    (701, "Synth_GKP_05", "GKP", 2,  50, 630, 0, 0, 3, 22, 4, 148, 0.00, 0.00, 6.4,  6, 14.0, "a"),
    (702, "Synth_GKP_06", "GKP", 3,  45, 630, 0, 0, 2, 24, 3, 134, 0.00, 0.00, 8.0,  6,  8.5, "a"),

    # --- DEF (20) ---
    (8,   "Gabriel",      "DEF", 1,  65, 630, 2, 1, 4,  0, 8, 198, 1.35, 0.55, 5.2, 68, 31.2, "a"),
    (31,  "Konsa",        "DEF", 2,  45, 610, 0, 1, 2,  0, 3, 142, 0.30, 0.65, 6.8, 62, 11.8, "a"),
    (87,  "Synth_DEF_03", "DEF", 4,  45, 590, 0, 1, 2,  0, 3, 136, 0.35, 0.60, 7.4, 59,  9.4, "a"),
    (109, "Synth_DEF_04", "DEF", 5,  46, 630, 1, 0, 3,  0, 5, 158, 0.55, 0.40, 6.9, 71, 13.5, "a"),
    (112, "Synth_DEF_05", "DEF", 5,  49, 540, 0, 2, 2,  0, 4, 141, 0.40, 1.05, 6.5, 54,  8.1, "a"),
    (173, "Synth_DEF_06", "DEF", 7,  40, 450, 0, 0, 1,  0, 1,  98, 0.15, 0.25, 8.2, 48,  6.3, "a"),
    (175, "Synth_DEF_07", "DEF", 8,  40, 360, 0, 0, 1,  0, 0,  82, 0.12, 0.20, 7.9, 41,  5.0, "a"),
    (334, "Synth_DEF_08", "DEF", 12, 52, 630, 1, 1, 3,  0, 6, 169, 0.65, 0.85, 6.1, 66, 17.6, "a"),
    (423, "Synth_DEF_09", "DEF", 14, 44, 580, 0, 1, 2,  0, 2, 130, 0.28, 0.50, 7.5, 57,  7.7, "a"),
    (449, "Synth_DEF_10", "DEF", 16, 54, 620, 1, 2, 3,  0, 7, 176, 0.70, 1.15, 6.0, 64, 19.3, "a"),
    (504, "Synth_DEF_11", "DEF", 17, 50, 590, 0, 1, 2,  0, 4, 144, 0.42, 0.72, 7.2, 60, 10.2, "a"),
    (593, "Synth_DEF_12", "DEF", 18, 45, 540, 0, 0, 2,  0, 2, 122, 0.25, 0.35, 7.8, 55,  6.8, "a"),
    (623, "Synth_DEF_13", "DEF", 19, 40, 480, 0, 0, 1,  0, 1, 105, 0.18, 0.22, 8.6, 52,  5.4, "a"),
    (703, "Synth_DEF_14", "DEF", 3,  60, 630, 1, 2, 4,  0, 7, 185, 0.90, 1.30, 5.4, 63, 24.0, "a"),
    (704, "Synth_DEF_15", "DEF", 6,  55, 620, 1, 1, 3,  0, 5, 164, 0.75, 0.95, 6.3, 61, 15.1, "a"),
    (705, "Synth_DEF_16", "DEF", 9,  48, 600, 0, 1, 2,  0, 3, 138, 0.38, 0.70, 7.0, 58,  9.0, "a"),
    (706, "Synth_DEF_17", "DEF", 13, 46, 570, 0, 1, 2,  0, 2, 128, 0.30, 0.55, 7.6, 56,  7.2, "a"),
    (707, "Synth_DEF_18", "DEF", 20, 42, 540, 0, 0, 1,  0, 1, 114, 0.20, 0.30, 9.1, 65,  4.9, "a"),
    (708, "Synth_DEF_19", "DEF", 4,  52, 610, 1, 1, 2,  0, 4, 150, 0.50, 0.80, 7.1, 60, 11.0, "a"),
    (709, "Synth_DEF_20", "DEF", 10, 41,   0, 0, 0, 0,  0, 0,   0, 0.00, 0.00, 0.0,  0,  0.4, "i"),

    # --- MID (22) ---
    (12,  "Saka",         "MID", 1,  96, 620, 4, 4, 4,  0, 11, 224, 3.65, 3.20, 5.2, 42, 34.8, "a"),
    (40,  "Synth_MID_02", "MID", 2,  78, 615, 3, 3, 3,  0,  8, 192, 2.85, 2.40, 6.4, 38, 22.1, "a"),
    (124, "Synth_MID_03", "MID", 6,  60, 600, 2, 2, 2,  0,  5, 156, 1.95, 1.85, 6.7, 46, 14.3, "a"),
    (127, "Synth_MID_04", "MID", 6,  50, 510, 1, 1, 2,  0,  2, 118, 1.05, 1.15, 6.8, 52,  6.5, "a"),
    (154, "Palmer",       "MID", 7,  98, 625, 5, 3, 3,  0, 12, 232, 4.10, 2.95, 6.2, 35, 39.2, "a"),
    (268, "Synth_MID_06", "MID", 9,  57, 585, 2, 2, 2,  0,  4, 148, 1.80, 1.60, 7.1, 44, 12.7, "a"),
    (346, "Synth_MID_07", "MID", 12, 60, 595, 2, 2, 2,  0,  5, 154, 1.90, 1.75, 6.5, 45, 13.9, "a"),
    (368, "Mbeumo",       "MID", 13, 70, 610, 3, 2, 2,  0,  7, 178, 2.60, 1.95, 7.0, 41, 18.4, "a"),
    (399, "Synth_MID_09", "MID", 14, 76, 605, 3, 3, 2,  0,  8, 186, 2.75, 2.25, 7.2, 39, 19.8, "a"),
    (426, "B.Fernandes",  "MID", 15, 118, 630, 6, 5, 3,  0, 15, 256, 4.80, 4.10, 6.0, 40, 46.5, "a"),
    (427, "Synth_MID_11", "MID", 15, 80, 615, 4, 2, 3,  0,  9, 198, 3.20, 2.10, 6.0, 37, 25.0, "a"),
    (480, "Synth_MID_12", "MID", 16, 79, 600, 3, 3, 2,  0,  8, 188, 2.90, 2.35, 6.4, 38, 21.4, "a"),
    (710, "Salah",        "MID", 3,  125, 630, 6, 4, 3,  0, 15, 256, 5.10, 3.30, 5.5, 32, 52.0, "a"),
    (711, "Synth_MID_14", "MID", 4,  72, 610, 3, 2, 2,  0,  7, 174, 2.55, 1.90, 7.3, 43, 16.5, "a"),
    (712, "Synth_MID_15", "MID", 5,  64, 590, 2, 3, 2,  0,  6, 166, 2.10, 2.20, 6.9, 44, 14.8, "a"),
    (713, "Synth_MID_16", "MID", 8,  62, 580, 2, 2, 1,  0,  5, 152, 2.00, 1.70, 7.9, 47, 11.2, "a"),
    (714, "Synth_MID_17", "MID", 10, 55, 560, 1, 2, 1,  0,  3, 134, 1.40, 1.50, 8.8, 50,  8.6, "a"),
    (715, "Synth_MID_18", "MID", 11, 58, 575, 2, 1, 2,  0,  4, 142, 1.65, 1.25, 7.7, 48,  9.5, "a"),
    (716, "Synth_MID_19", "MID", 17, 52, 540, 1, 2, 1,  0,  3, 126, 1.20, 1.40, 7.5, 51,  7.3, "a"),
    (717, "Synth_MID_20", "MID", 18, 48, 510, 1, 1, 1,  0,  2, 112, 0.95, 1.05, 8.2, 54,  5.8, "a"),
    (718, "Synth_MID_21", "MID", 19, 46, 480, 0, 2, 1,  0,  1, 102, 0.70, 1.15, 8.7, 49,  4.4, "a"),
    (719, "Synth_MID_22", "MID", 20, 45,  90, 0, 0, 0,  0,  0,  22, 0.15, 0.10, 1.8,  6,  0.9, "d"),

    # --- FWD (12) ---
    (165, "João Pedro",   "FWD", 7,  77, 610, 4, 2, 2,  0,  9, 194, 3.80, 1.45, 6.2, 22, 29.5, "a"),
    (249, "Synth_FWD_02", "FWD", 9,  57, 560, 2, 1, 1,  0,  4, 136, 2.25, 0.85, 7.1, 20, 11.4, "a"),
    (411, "Haaland",      "FWD", 3,  155, 630, 10, 3, 3, 0, 20, 310, 9.50, 1.80, 5.4, 18, 68.4, "a"),
    (565, "Synth_FWD_04", "FWD", 17, 56, 540, 2, 1, 1,  0,  4, 132, 2.15, 0.80, 7.4, 19, 10.6, "a"),
    (720, "Isak",         "FWD", 2,  85, 615, 5, 2, 2,  0, 10, 208, 4.40, 1.50, 6.4, 21, 31.0, "a"),
    (721, "Synth_FWD_06", "FWD", 8,  78, 600, 4, 1, 1,  0,  8, 184, 3.70, 1.10, 7.9, 20, 22.3, "a"),
    (722, "Synth_FWD_07", "FWD", 11, 70, 590, 3, 2, 1,  0,  7, 168, 3.10, 1.25, 7.5, 21, 17.2, "a"),
    (723, "Synth_FWD_08", "FWD", 12, 66, 580, 3, 1, 2,  0,  6, 158, 2.85, 0.95, 6.1, 19, 14.5, "a"),
    (724, "Synth_FWD_09", "FWD", 13, 62, 570, 3, 1, 1,  0,  5, 148, 2.65, 0.90, 7.2, 18, 12.1, "a"),
    (725, "Synth_FWD_10", "FWD", 14, 58, 550, 2, 1, 1,  0,  4, 138, 2.30, 0.85, 7.4, 19,  9.8, "a"),
    (726, "Synth_FWD_11", "FWD", 18, 52, 510, 2, 0, 1,  0,  3, 118, 1.85, 0.55, 8.2, 17,  6.7, "a"),
    (727, "Awoniyi",      "FWD", 19, 55,   0, 0, 0, 0,  0,  0,   0, 0.00, 0.00, 0.0,  0,  0.5, "i"),
]

# Historical GW1..GW7 snapshot definitions for synthetic Entry 100001
# Matches conftest._GW7_MOCK_HISTORY and test_phase3os_stabilization.EXPECTED_HISTORICAL_SCORES
_GW1_TO_GW3_STARTERS = [1, 8, 87, 423, 426, 427, 368, 346, 411, 165, 565]
_GW1_TO_GW3_BENCH = [496, 173, 175, 124]

_GW4_TO_GW5_STARTERS = [496, 8, 31, 109, 334, 12, 40, 154, 368, 411, 165]
_GW4_TO_GW5_BENCH = [304, 112, 127, 249]

_GW6_TO_GW7_STARTERS = [496, 8, 31, 109, 334, 12, 40, 124, 154, 411, 165]
_GW6_TO_GW7_BENCH = [304, 449, 268, 249]

_SNAPSHOT_SPECS = [
    # gw, net_pts, cum_pts, rank, chip, cap, vc, mult, bench_pts, xfers, cost, bank, team_val, starters, bench
    (1,  54,  54, 3208418, "none",          426, 411, 2, 20, 0, 0, 0, 1000, _GW1_TO_GW3_STARTERS, _GW1_TO_GW3_BENCH),
    (2, 141, 195,   22851, "benchboost",    426, 411, 2, 24, 0, 0, 0, 1003, _GW1_TO_GW3_STARTERS, _GW1_TO_GW3_BENCH),
    (3,  48, 243,   62776, "triplecaptain", 411, 426, 3, 14, 1, 0, 4, 1007, _GW1_TO_GW3_STARTERS, _GW1_TO_GW3_BENCH),
    (4,  80, 323,  129877, "wildcard",      154, 165, 2, 18, 0, 0, 0, 1008, _GW4_TO_GW5_STARTERS, _GW4_TO_GW5_BENCH),
    (5,  42, 365,  273018, "none",          411,  12, 2, 16, 0, 0, 0, 1011, _GW4_TO_GW5_STARTERS, _GW4_TO_GW5_BENCH),
    (6,  73, 438,  241342, "none",           12, 411, 2, 18, 3, 0, 0, 1014, _GW6_TO_GW7_STARTERS, _GW6_TO_GW7_BENCH),
    (7,  68, 506,  287427, "none",          411, 165, 2, 11, 0, 0, 0, 1020, _GW6_TO_GW7_STARTERS, _GW6_TO_GW7_BENCH),
]


def _distribute_points(total: int, count: int) -> List[int]:
    """Deterministically distribute `total` points across `count` slots."""
    if count <= 0:
        return []
    base = total // count
    rem = total - base * count
    return [base + (1 if i < rem else 0) for i in range(count)]


def _build_snapshot_picks_json(
    players_by_id: Dict[int, Player],
    teams_by_id: Dict[int, Team],
    starters: List[int],
    bench: List[int],
    captain_id: int,
    vice_captain_id: int,
    cap_mult: int,
    chip: str,
    net_pts: int,
    bench_pts: int,
    gw: int = 1,
) -> Tuple[str, int, int]:
    """Build a consistent picks_json matching exact starter, captain, and bench totals."""
    is_bb = chip == "benchboost"
    xi_target = net_pts - (bench_pts if is_bb else 0)
    # Allocate base points to captain so captain_base * cap_mult + other 10 starters == xi_target
    cap_base = max(2, min(20, xi_target // (cap_mult + 6)))
    cap_bonus = cap_base * (cap_mult - 1)
    remaining_xi = xi_target - (cap_base * cap_mult)
    other_pts = _distribute_points(max(0, remaining_xi), len(starters) - 1)
    bench_alloc = _distribute_points(bench_pts, len(bench))

    picks_payload = []
    other_idx = 0
    for order, pid in enumerate(starters + bench, start=1):
        p = players_by_id[pid]
        team = teams_by_id[p.team_id]
        is_starter = order <= 11
        is_cap = pid == captain_id
        is_vc = pid == vice_captain_id
        if is_cap:
            mult = cap_mult
            raw_pts = cap_base
        elif is_starter:
            mult = 1
            raw_pts = other_pts[other_idx]
            other_idx += 1
        else:
            mult = 1 if is_bb else 0
            raw_pts = bench_alloc[order - 12]

        auto_sub_in = (gw == 5 and pid == 31)
        auto_sub_out = (gw == 5 and pid == 165)

        picks_payload.append({
            "id": pid,
            "web_name": p.web_name,
            "position": p.element_type,
            "team_id": p.team_id,
            "team_name": team.short_name,
            "now_cost": p.now_cost,
            "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
            "position_order": order,
            "is_starter": is_starter,
            "is_captain": is_cap,
            "is_vice_captain": is_vc,
            "multiplier": mult,
            "effective_multiplier": mult,
            "actual_pts": raw_pts,
            "gw_points": raw_pts * mult,
            "live_minutes": 0 if auto_sub_out else (90 if raw_pts > 0 else 0),
            "minutes": 0 if auto_sub_out else (90 if raw_pts > 0 else 0),
            "played": (not auto_sub_out) and (raw_pts > 0),
            "auto_sub_in": auto_sub_in,
            "auto_sub_out": auto_sub_out,
            "projected_xp": 5.0,
            "fixture_status": "FINISHED",
        })

    xi_raw_sum = sum(item["actual_pts"] for item in picks_payload if item["is_starter"])
    return json.dumps(picks_payload), xi_raw_sum, cap_bonus


def seed_synthetic_fpl_database(db: Session, run_projections: bool = True) -> Dict[str, int]:
    """
    Populate an empty SQLite test database with a deterministic synthetic FPL season.

    Returns counts of inserted entities for verification.
    """
    base_deadline = datetime(2026, 8, 15, 10, 0, 0)

    # 1. 20 Synthetic Teams with varied home/away strengths
    teams: List[Team] = []
    for tid in range(1, 21):
        # Tiered strengths: top clubs ~1300, mid-table ~1050, bottom clubs ~880
        tier_offset = int((10.5 - tid) * 22)
        strength = 5 if tid <= 3 else (4 if tid <= 7 else (3 if tid <= 14 else 2))
        teams.append(
            Team(
                id=tid,
                name=f"Club {tid:02d}",
                short_name=f"C{tid:02d}",
                code=100 + tid,
                strength=strength,
                strength_overall_home=1060 + tier_offset,
                strength_overall_away=1010 + tier_offset,
                strength_attack_home=1080 + tier_offset,
                strength_attack_away=1020 + tier_offset,
                strength_defence_home=1070 + tier_offset,
                strength_defence_away=1015 + tier_offset,
            )
        )
    db.add_all(teams)
    db.flush()
    teams_by_id = {t.id: t for t in teams}

    # 2. 15 Gameweeks (GW1..GW7 finished, GW8 next actionable, GW9..GW15 upcoming)
    gameweeks: List[Gameweek] = []
    for gw in range(1, 16):
        is_finished = gw <= 7
        gameweeks.append(
            Gameweek(
                id=gw,
                name=f"Gameweek {gw}",
                deadline_time=base_deadline + timedelta(days=(gw - 1) * 7),
                average_entry_score=52 + (gw % 5) * 4 if is_finished else 0,
                highest_score=105 + (gw % 4) * 8 if is_finished else 0,
                is_previous=(gw == 7),
                is_current=False,
                is_next=(gw == 8),
                finished=is_finished,
                data_checked=is_finished,
            )
        )
    db.add_all(gameweeks)
    db.flush()

    # 3. 150 Deterministic Round-Robin Fixtures (10 per GW across 20 teams)
    fixtures: List[Fixture] = []
    ring = list(range(2, 21))
    fid = 1
    for gw in range(1, 16):
        is_finished = gw <= 7
        kickoff = base_deadline + timedelta(days=(gw - 1) * 7, hours=4)
        rot = ring[(gw - 1) % 19:] + ring[:(gw - 1) % 19]
        pairings = [(1, rot[0])] + [(rot[i], rot[19 - i]) for i in range(1, 10)]
        for match_idx, (t_a, t_b) in enumerate(pairings):
            # Alternate home/away each GW for realism (Team 1 at home in GW1)
            home_id, away_id = (t_a, t_b) if (gw + match_idx) % 2 == 1 else (t_b, t_a)
            h_diff = max(2, min(5, teams_by_id[away_id].strength))
            a_diff = max(2, min(5, teams_by_id[home_id].strength))
            fixtures.append(
                Fixture(
                    id=fid,
                    event_id=gw,
                    team_h_id=home_id,
                    team_a_id=away_id,
                    team_h_score=(2 if home_id < away_id else 1) if is_finished else None,
                    team_a_score=(1 if away_id < home_id else 0) if is_finished else None,
                    kickoff_time=kickoff + timedelta(hours=match_idx % 3),
                    started=is_finished,
                    finished=is_finished,
                    finished_provisional=is_finished,
                    minutes=90 if is_finished else 0,
                    team_h_difficulty=h_diff,
                    team_a_difficulty=a_diff,
                )
            )
            fid += 1
    db.add_all(fixtures)
    db.flush()

    # 4. 60 Synthetic Players
    players: List[Player] = []
    for row in _SYNTHETIC_PLAYERS:
        (
            pid, web_name, pos, team_id, now_cost, mins, goals, assists,
            cs, saves, bonus, bps, xg, xa, xgc, cbit, sel_pct, status,
        ) = row
        # Compute realistic season total points from components
        goal_val = 6 if pos in ("GKP", "DEF") else (5 if pos == "MID" else 4)
        cs_val = 4 if pos in ("GKP", "DEF") else (1 if pos == "MID" else 0)
        tot_pts = (
            (mins // 90) * 2
            + goals * goal_val
            + assists * 3
            + cs * cs_val
            + (saves // 3)
            + bonus
        )
        chance = 100 if status == "a" else (75 if status == "d" else 0)
        news = "" if status == "a" else ("Knock - 75% chance" if status == "d" else "Synthetic injury")
        players.append(
            Player(
                id=pid,
                code=10000 + pid,
                web_name=web_name,
                first_name="Synth",
                second_name=f"Player_{pid}",
                team_id=team_id,
                element_type=pos,
                now_cost=now_cost,
                status=status,
                chance_of_playing_next_round=chance,
                news=news,
                total_points=tot_pts,
                event_points=max(0, tot_pts // 7),
                minutes=mins,
                goals_scored=goals,
                assists=assists,
                clean_sheets=cs,
                goals_conceded=int(round(xgc)),
                saves=saves,
                bonus=bonus,
                bps=bps,
                expected_goals=xg,
                expected_assists=xa,
                expected_goal_involvements=round(xg + xa, 2),
                expected_goals_conceded=xgc,
                defensive_contributions=cbit,
                selected_by_percent=sel_pct,
                form=round(tot_pts / 7.0, 1) if mins > 0 else 0.0,
                ep_next=round(max(0.5, tot_pts / 7.0), 1) if status == "a" else 0.0,
            )
        )
    db.add_all(players)
    db.flush()
    players_by_id = {p.id: p for p in players}

    # 5. GW1..GW7 Immutable Snapshots for Synthetic Manager Entry 100001
    snapshots: List[GameweekTeamSnapshot] = []
    for spec in _SNAPSHOT_SPECS:
        (
            gw, net_pts, cum_pts, rank, chip, cap, vc, mult,
            bench_pts, xfers, cost, bank, team_val, starters, bench,
        ) = spec
        picks_json, xi_pts, cap_bonus = _build_snapshot_picks_json(
            players_by_id=players_by_id,
            teams_by_id=teams_by_id,
            starters=starters,
            bench=bench,
            captain_id=cap,
            vice_captain_id=vc,
            cap_mult=mult,
            chip=chip,
            net_pts=net_pts,
            bench_pts=bench_pts,
            gw=gw,
        )
        snapshots.append(
            GameweekTeamSnapshot(
                fpl_entry_id=SYNTHETIC_ENTRY_ID,
                gameweek_id=gw,
                picks_json=picks_json,
                starting_xi_ids=json.dumps(starters),
                bench_ids=json.dumps(bench),
                captain_id=cap,
                vice_captain_id=vc,
                active_chip=chip,
                starting_xi_points=xi_pts,
                captain_bonus=cap_bonus,
                bench_points=bench_pts,
                transfers_count=xfers,
                points_cost=cost,
                net_gw_score=net_pts,
                overall_points=cum_pts,
                overall_rank=rank,
                gw_rank=rank,
                bank=bank,
                team_value=team_val,
                is_final=True,
            )
        )
    db.add_all(snapshots)

    # 6. Active UserSquad & 15 UserPicks seeded from GW7 snapshot
    squad = UserSquad(
        id=1,
        fpl_entry_id=SYNTHETIC_ENTRY_ID,
        name=f"{SYNTHETIC_TEAM_NAME} ({SYNTHETIC_MANAGER_NAME})",
        bank=0,
        free_transfers=2,
        active_chip=None,
    )
    db.add(squad)
    db.flush()

    gw7_order = _GW6_TO_GW7_STARTERS + _GW6_TO_GW7_BENCH
    for pos_idx, pid in enumerate(gw7_order, start=1):
        is_cap = pid == 411
        is_vc = pid == 165
        mult = 2 if is_cap else (1 if pos_idx <= 11 else 0)
        db.add(
            UserPick(
                squad_id=1,
                player_id=pid,
                position=pos_idx,
                is_captain=is_cap,
                is_vice_captain=is_vc,
                multiplier=mult,
            )
        )

    # 7. SystemSyncState metadata so auto_sync treats synthetic DB as fresh
    now_utc = datetime.utcnow()
    db.add_all([
        SystemSyncState(
            key="fpl_api",
            last_successful_sync=now_utc,
            sync_status="SUCCESS",
            error_message=None,
        ),
        SystemSyncState(
            key="projections_anchor",
            last_successful_sync=now_utc,
            sync_status="GW8",
            error_message=None,
        ),
    ])

    db.commit()

    # 8. Compute projections for historical GWs (1..7) first, then actionable horizon (8..15)
    # so projections_anchor lands cleanly on GW8 and team ratings are already stabilized.
    if run_projections:
        from backend.projections.engine import ProjectionEngine
        proj_engine = ProjectionEngine(db)
        proj_engine.run_projections(start_gw=1, end_gw=7, source="internal", force=True)
        proj_engine.run_projections(start_gw=8, end_gw=15, source="internal", force=True)

    return {
        "teams": len(teams),
        "players": len(players),
        "gameweeks": len(gameweeks),
        "fixtures": len(fixtures),
        "snapshots": len(snapshots),
        "user_picks": len(gw7_order),
    }
