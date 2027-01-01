"""
Read-only fixture formatting & enrichment helpers for squad player cards and explorer views.

Uses only persisted Team and Fixture records. Never fabricates fixtures when GW data
is absent from the database, and handles single, double, and blank gameweeks explicitly.
"""

from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from backend.models import Fixture, Player, Team


def build_gw_fixture_map(
    db: Session,
    gw_id: Optional[int],
    live_fixtures_override: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, Dict[int, List[Dict[str, Any]]]]:
    """
    Build a mapping of team_id -> list of structured fixture dicts for a specific gameweek.

    When `live_fixtures_override` is supplied (from the in-memory LiveMatchdayRefresher),
    live fixture flags (started, finished, finished_provisional, minutes, scores, status)
    overlay persisted DB Fixture rows in memory without mutating the database.
    """
    if gw_id is None or int(gw_id) <= 0:
        return False, {}

    gw_num = int(gw_id)
    fixtures = (
        db.query(Fixture)
        .filter(Fixture.event_id == gw_num)
        .order_by(Fixture.id.asc())
        .all()
    )
    override_by_id: Dict[int, Dict[str, Any]] = {}
    for ov in (live_fixtures_override or []):
        if isinstance(ov, dict) and ov.get("id") is not None:
            override_by_id[int(ov["id"])] = ov

    if not fixtures and not override_by_id:
        return False, {}

    teams_map = {t.id: t for t in db.query(Team).all()}
    by_team: Dict[int, List[Dict[str, Any]]] = {}

    def _emit_pair(
        fx_id: int,
        team_h_id: Optional[int],
        team_a_id: Optional[int],
        h_diff: int,
        a_diff: int,
        fx_started: bool,
        fx_finished: bool,
        fx_finished_prov: bool,
        fx_minutes: int,
        fx_kickoff_missing: bool,
    ) -> None:
        if team_h_id is None or team_a_id is None:
            return
        home_team = teams_map.get(team_h_id)
        away_team = teams_map.get(team_a_id)
        home_short = home_team.short_name if home_team else f"T{team_h_id}"
        away_short = away_team.short_name if away_team else f"T{team_a_id}"
        if fx_finished:
            fx_status = "FINISHED"
        elif fx_finished_prov:
            fx_status = "FINISHED_PROVISIONAL"
        elif fx_started:
            fx_status = "LIVE"
        elif fx_kickoff_missing:
            fx_status = "POSTPONED"
        else:
            fx_status = "UPCOMING"

        by_team.setdefault(team_h_id, []).append({
            "fixture_id": fx_id,
            "gw": gw_num,
            "club_short": home_short,
            "opponent_short": away_short,
            "opponent": f"{away_short} (H)",
            "is_home": True,
            "difficulty": h_diff,
            "display": f"{home_short} vs {away_short} · H",
            "status": fx_status,
            "started": fx_started,
            "finished": fx_finished,
            "finished_provisional": fx_finished_prov,
            "minutes": fx_minutes,
        })
        by_team.setdefault(team_a_id, []).append({
            "fixture_id": fx_id,
            "gw": gw_num,
            "club_short": away_short,
            "opponent_short": home_short,
            "opponent": f"{home_short} (A)",
            "is_home": False,
            "difficulty": a_diff,
            "display": f"{away_short} vs {home_short} · A",
            "status": fx_status,
            "started": fx_started,
            "finished": fx_finished,
            "finished_provisional": fx_finished_prov,
            "minutes": fx_minutes,
        })

    seen_ids = set()
    for f in fixtures:
        seen_ids.add(int(f.id))
        ov = override_by_id.get(int(f.id))
        if ov is not None:
            fx_finished = bool(ov.get("finished", False))
            fx_finished_prov = bool(ov.get("finished_provisional", False) or fx_finished)
            fx_started = bool(ov.get("started", False) or fx_finished or fx_finished_prov)
            fx_minutes = int(ov.get("minutes", 0) or 0)
            fx_ko_missing = ov.get("kickoff_time_utc") is None
        else:
            fx_finished = bool(f.finished)
            fx_finished_prov = bool(getattr(f, "finished_provisional", False) or fx_finished)
            fx_started = bool(getattr(f, "started", False) or fx_finished or fx_finished_prov)
            fx_minutes = int(f.minutes or 0)
            fx_ko_missing = f.kickoff_time is None and not fx_started

        _emit_pair(
            fx_id=int(f.id),
            team_h_id=f.team_h_id,
            team_a_id=f.team_a_id,
            h_diff=f.team_h_difficulty,
            a_diff=f.team_a_difficulty,
            fx_started=fx_started,
            fx_finished=fx_finished,
            fx_finished_prov=fx_finished_prov,
            fx_minutes=fx_minutes,
            fx_kickoff_missing=fx_ko_missing,
        )

    for fx_id, ov in sorted(override_by_id.items()):
        if fx_id in seen_ids:
            continue
        fx_finished = bool(ov.get("finished", False))
        fx_finished_prov = bool(ov.get("finished_provisional", False) or fx_finished)
        fx_started = bool(ov.get("started", False) or fx_finished or fx_finished_prov)
        _emit_pair(
            fx_id=fx_id,
            team_h_id=ov.get("team_h_id"),
            team_a_id=ov.get("team_a_id"),
            h_diff=int(ov.get("team_h_difficulty") or 3),
            a_diff=int(ov.get("team_a_difficulty") or 3),
            fx_started=fx_started,
            fx_finished=fx_finished,
            fx_finished_prov=fx_finished_prov,
            fx_minutes=int(ov.get("minutes", 0) or 0),
            fx_kickoff_missing=ov.get("kickoff_time_utc") is None and not fx_started,
        )

    return True, by_team


def format_club_gw_fixture_summary(
    gw_id: Optional[int],
    club_short: str,
    club_fixtures: List[Dict[str, Any]],
    has_gw_fixtures_in_db: bool,
) -> Dict[str, Any]:
    """Build consistent additive fixture metadata fields for a player in a specific GW."""
    gw_num = int(gw_id) if (gw_id is not None and int(gw_id) > 0) else None
    if not has_gw_fixtures_in_db or gw_num is None:
        return {
            "fixture_gw": gw_num,
            "gw_fixture_status": "UNAVAILABLE",
            "fixture_display": None,
            "is_blank_gw": False,
            "is_double_gw": False,
            "gw_fixtures": [],
        }

    if not club_fixtures:
        return {
            "fixture_gw": gw_num,
            "gw_fixture_status": "BLANK",
            "fixture_display": f"BLANK · GW{gw_num}",
            "is_blank_gw": True,
            "is_double_gw": False,
            "gw_fixtures": [],
        }

    if len(club_fixtures) == 1:
        fx = club_fixtures[0]
        return {
            "fixture_gw": gw_num,
            "gw_fixture_status": "SCHEDULED",
            "fixture_display": fx["display"],
            "is_blank_gw": False,
            "is_double_gw": False,
            "gw_fixtures": [dict(fx)],
        }

    # Double (or multi) gameweek: show club identity + all opponents & H/A clearly
    opp_parts = [f"{fx['opponent_short']} · {'H' if fx['is_home'] else 'A'}" for fx in club_fixtures]
    resolved_club = club_short or club_fixtures[0].get("club_short", "")
    display = f"{resolved_club} vs " + " + ".join(opp_parts)
    return {
        "fixture_gw": gw_num,
        "gw_fixture_status": "DOUBLE",
        "fixture_display": display,
        "is_blank_gw": False,
        "is_double_gw": True,
        "gw_fixtures": [dict(fx) for fx in club_fixtures],
    }


def enrich_player_picks_with_fixtures(
    db: Session,
    picks: List[Dict[str, Any]],
    gw_id: Optional[int],
    live_fixtures_override: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """
    Mutates each player dict in `picks` in-place to attach additive GW fixture metadata
    without altering any existing keys.
    """
    if not picks:
        return

    has_gw_fxs, fx_by_team = build_gw_fixture_map(
        db, gw_id, live_fixtures_override=live_fixtures_override
    )

    # Resolve missing team_id via bulk Player query so historical snapshots work cleanly too
    missing_team_pids = set()
    for p in picks:
        pid_raw = p.get("id") if p.get("id") is not None else p.get("player_id")
        if pid_raw is not None and p.get("team_id") is None:
            missing_team_pids.add(int(pid_raw))
    pid_to_team: Dict[int, Tuple[Optional[int], str]] = {}
    if missing_team_pids:
        rows = (
            db.query(Player.id, Player.team_id, Team.short_name)
            .outerjoin(Team, Team.id == Player.team_id)
            .filter(Player.id.in_(missing_team_pids))
            .all()
        )
        for pid, tid, tshort in rows:
            pid_to_team[int(pid)] = (tid, tshort or "")

    for item in picks:
        tid = item.get("team_id")
        tshort = item.get("team_name") or ""
        pid_raw = item.get("id") if item.get("id") is not None else item.get("player_id")
        if tid is None and pid_raw is not None:
            tid, resolved_short = pid_to_team.get(int(pid_raw), (None, ""))
            if not tshort and resolved_short:
                tshort = resolved_short
        club_fxs = fx_by_team.get(tid, []) if tid is not None else []
        summary = format_club_gw_fixture_summary(
            gw_id=gw_id,
            club_short=tshort,
            club_fixtures=club_fxs,
            has_gw_fixtures_in_db=has_gw_fxs,
        )
        item.update(summary)
