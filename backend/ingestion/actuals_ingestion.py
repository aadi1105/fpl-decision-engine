import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Fixture, Gameweek, Player, PlayerFixtureActual

logger = logging.getLogger("actuals_ingestion")

DEFAULT_SEASON = "2026-27"


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return int(val) if isinstance(val, bool) else default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_defcon(stats: Dict[str, Any], element_type: str) -> int:
    if "defensive_contribution" in stats and stats.get("defensive_contribution") is not None:
        return max(0, _safe_int(stats.get("defensive_contribution")))
    if "defensive_contributions" in stats and stats.get("defensive_contributions") is not None:
        return max(0, _safe_int(stats.get("defensive_contributions")))
    if element_type == "GKP":
        return 0
    cbi = max(0, _safe_int(stats.get("clearances_blocks_interceptions")))
    tackles = max(0, _safe_int(stats.get("tackles")))
    rec = max(0, _safe_int(stats.get("recoveries"))) if element_type in ("MID", "FWD") else 0
    return cbi + tackles + rec


class FixtureActualsIngestionService:
    """
    Ingests official per-fixture player match logs (minutes, starts, goals, assists,
    bps, bonus, xG, xA, DEFCON, total_points) into player_fixture_actuals.

    Includes explicit 0-minute rows for rostered players on teams participating in
    finished fixtures so rolling 1/3/5/10-match features (minutes_last_*, starts_last_*,
    bench_appearances_last_5, unused_substitute_last_5) match dataset_builder.py exactly.
    """

    def __init__(
        self,
        db: Session,
        season: str = DEFAULT_SEASON,
        base_url: str = settings.FPL_API_BASE_URL,
    ):
        self.db = db
        self.season = season
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
            }
        )

    def fetch_event_live(self, gw: int, retries: int = 3) -> Dict[str, Any]:
        if settings.DEMO_MODE:
            raise RuntimeError("Live FPL API requests are disabled in demo mode.")
        url = f"{self.base_url}/event/{gw}/live/"
        last_err: Optional[Exception] = None
        for attempt in range(retries):
            try:
                resp = self.session.get(url, timeout=15)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Failed to fetch {url}: {last_err}")

    def fetch_element_summary(self, player_id: int, retries: int = 3) -> Dict[str, Any]:
        if settings.DEMO_MODE:
            raise RuntimeError("Live FPL API requests are disabled in demo mode.")
        url = f"{self.base_url}/element-summary/{player_id}/"
        last_err: Optional[Exception] = None
        for attempt in range(retries):
            try:
                resp = self.session.get(url, timeout=15)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Failed to fetch {url}: {last_err}")

    def ingest_gameweek_actuals(
        self,
        gw: int,
        live_payload: Optional[Dict[str, Any]] = None,
        element_summaries: Optional[Dict[int, Dict[str, Any]]] = None,
        allow_unfinished: bool = False,
        require_data_checked: bool = False,
    ) -> Dict[str, Any]:
        gw_obj = self.db.query(Gameweek).filter(Gameweek.id == gw).first()
        if require_data_checked and not allow_unfinished:
            if not gw_obj or not gw_obj.finished or not gw_obj.data_checked:
                return {"gw": gw, "status": "AWAITING_DATA_CHECKED", "rows_upserted": 0}

        fixtures = self.db.query(Fixture).filter(Fixture.event_id == gw).all()
        if not fixtures:
            # Clean any stale actuals rows if all fixtures were postponed out of this GW
            stale_deleted = (
                self.db.query(PlayerFixtureActual)
                .filter(
                    PlayerFixtureActual.season == self.season,
                    PlayerFixtureActual.gameweek_id == gw,
                )
                .delete(synchronize_session="fetch")
            )
            if stale_deleted:
                self.db.commit()
            return {"gw": gw, "status": "NO_FIXTURES", "rows_upserted": 0, "rows_deleted": stale_deleted}

        finished_fixtures = [f for f in fixtures if f.finished or allow_unfinished]
        if not finished_fixtures:
            return {"gw": gw, "status": "UNFINISHED_SKIPPED", "rows_upserted": 0}

        if live_payload is None:
            live_payload = self.fetch_event_live(gw)

        # Restrict fx_by_id strictly to finished_fixtures (unless allow_unfinished=True)
        # so unfinished or postponed fixtures can never enter player_fixture_actuals.
        fx_by_id: Dict[int, Fixture] = {f.id: f for f in finished_fixtures}
        team_fixtures: Dict[int, List[Fixture]] = {}
        for f in finished_fixtures:
            team_fixtures.setdefault(f.team_h_id, []).append(f)
            team_fixtures.setdefault(f.team_a_id, []).append(f)

        players: List[Player] = self.db.query(Player).all()

        live_by_id: Dict[int, Dict[str, Any]] = {}
        for elem in live_payload.get("elements", []) or []:
            eid = elem.get("id")
            if eid is not None:
                live_by_id[int(eid)] = elem

        existing_rows = {
            (r.player_id, r.fixture_id): r
            for r in self.db.query(PlayerFixtureActual)
            .filter(
                PlayerFixtureActual.season == self.season,
                PlayerFixtureActual.gameweek_id == gw,
            )
            .all()
        }

        summary_cache: Dict[int, Dict[int, Dict[str, Any]]] = {}
        now_utc = datetime.utcnow()
        upserted = 0
        dgw_enriched = 0
        transfer_enriched = 0
        valid_keys = set()

        def _load_summary_by_fx(player_id: int) -> Dict[int, Dict[str, Any]]:
            if player_id in summary_cache:
                return summary_cache[player_id]
            summary_data = None
            if element_summaries is not None and player_id in element_summaries:
                summary_data = element_summaries[player_id]
            elif not settings.DEMO_MODE:
                try:
                    summary_data = self.fetch_element_summary(player_id)
                except Exception as exc:
                    logger.warning(f"Element-summary fetch failed for player {player_id}: {exc}")
            by_fx: Dict[int, Dict[str, Any]] = {}
            if summary_data:
                for h_row in summary_data.get("history", []) or []:
                    if h_row.get("fixture") is not None:
                        by_fx[int(h_row["fixture"])] = h_row
            summary_cache[player_id] = by_fx
            return by_fx

        def _resolve_club_and_opponent(
            player: Player,
            fixture: Fixture,
            stats_dict: Dict[str, Any],
            summary_row: Optional[Dict[str, Any]] = None,
        ) -> Tuple[int, Optional[int], Optional[bool]]:
            """
            Resolve the player's ACTUAL club (team_id), opponent_team_id, and is_home at the time
            of `fixture` (correctly handling mid-season transfers via summary_row/stats_dict metadata).
            """
            meta = summary_row if summary_row is not None else stats_dict
            raw_was_home = meta.get("was_home")
            raw_opp = meta.get("opponent_team")
            if raw_was_home is None and stats_dict is not meta:
                raw_was_home = stats_dict.get("was_home")
            if raw_opp is None and stats_dict is not meta:
                raw_opp = stats_dict.get("opponent_team")

            if raw_was_home is not None:
                is_home = bool(raw_was_home)
                team_id_for_row = fixture.team_h_id if is_home else fixture.team_a_id
                opp_id = fixture.team_a_id if is_home else fixture.team_h_id
                return team_id_for_row, opp_id, is_home

            if raw_opp is not None:
                opp_int = _safe_int(raw_opp, default=-1)
                if opp_int == fixture.team_a_id:
                    return fixture.team_h_id, fixture.team_a_id, True
                if opp_int == fixture.team_h_id:
                    return fixture.team_a_id, fixture.team_h_id, False

            if fixture.team_h_id == player.team_id:
                return player.team_id, fixture.team_a_id, True
            if fixture.team_a_id == player.team_id:
                return player.team_id, fixture.team_h_id, False

            # Offline last-resort fallback for transferred player without element-summary metadata
            return fixture.team_h_id, None, None

        def _upsert_row(
            player: Player,
            fixture: Fixture,
            stats_dict: Dict[str, Any],
            source_label: str,
            summary_row: Optional[Dict[str, Any]] = None,
        ) -> None:
            nonlocal upserted
            team_id_for_row, opp_id, is_home = _resolve_club_and_opponent(
                player, fixture, stats_dict, summary_row=summary_row
            )

            mins = max(0, _safe_int(stats_dict.get("minutes")))
            raw_starts = stats_dict.get("starts")
            if raw_starts is None and summary_row is not None:
                raw_starts = summary_row.get("starts")
            if raw_starts is None:
                started = 1 if mins >= 60 else 0
            else:
                started = 1 if _safe_int(raw_starts) > 0 else 0
            played_60 = 1 if mins >= 60 else 0

            key = (player.id, fixture.id)
            valid_keys.add(key)
            row = existing_rows.get(key)
            if row is None:
                row = PlayerFixtureActual(
                    season=self.season,
                    player_id=player.id,
                    fixture_id=fixture.id,
                )
                self.db.add(row)
                existing_rows[key] = row

            row.gameweek_id = gw
            row.team_id = team_id_for_row
            row.opponent_team_id = opp_id
            row.is_home = is_home
            row.kickoff_time_utc = _to_naive_utc(fixture.kickoff_time)
            row.minutes = mins
            row.started = started
            row.played_60_plus = played_60
            row.total_points = _safe_int(stats_dict.get("total_points"))
            row.goals_scored = max(0, _safe_int(stats_dict.get("goals_scored")))
            row.assists = max(0, _safe_int(stats_dict.get("assists")))
            row.clean_sheets = max(0, _safe_int(stats_dict.get("clean_sheets")))
            row.goals_conceded = max(0, _safe_int(stats_dict.get("goals_conceded")))
            row.saves = max(0, _safe_int(stats_dict.get("saves")))
            row.bonus = max(0, _safe_int(stats_dict.get("bonus")))
            row.bps = _safe_int(stats_dict.get("bps"))
            row.yellow_cards = max(0, _safe_int(stats_dict.get("yellow_cards")))
            row.red_cards = max(0, _safe_int(stats_dict.get("red_cards")))
            row.defensive_contributions = _extract_defcon(stats_dict, player.element_type)
            row.expected_goals_postmatch = max(0.0, _safe_float(stats_dict.get("expected_goals")))
            row.expected_assists_postmatch = max(0.0, _safe_float(stats_dict.get("expected_assists")))
            row.data_source = source_label
            row.finalized_at_utc = now_utc
            upserted += 1

        for player in players:
            elem = live_by_id.get(player.id)
            stats = (elem.get("stats") or {}) if elem else {}
            explain_list = (elem.get("explain") or []) if elem else []
            t_fxs = team_fixtures.get(player.team_id, [])

            # Resolve explain fixture IDs present in this GW's finished fixtures (preserving order, deduplicated)
            explain_fx_ids: List[int] = []
            seen_exp = set()
            for exp in explain_list:
                raw_fid = exp.get("fixture")
                if raw_fid is not None:
                    fid_int = int(raw_fid)
                    if fid_int in fx_by_id and fid_int not in seen_exp:
                        explain_fx_ids.append(fid_int)
                        seen_exp.add(fid_int)

            # CRITICAL (AUD-001): NEVER union explain_fx_ids (actual historical club) with t_fxs
            # (current club after a mid-season transfer). When FPL /event/{gw}/live/ provides explain
            # fixture(s), those ARE the exact fixture(s) for the player's club in that GW.
            if explain_fx_ids:
                target_fxs = [fx_by_id[fid] for fid in explain_fx_ids]
            elif t_fxs:
                # Preserves valid 0-minute / unused-substitute records when explain is empty
                target_fxs = list(t_fxs)
            else:
                # Blank GW or postponed fixtures for this player's team
                continue

            if len(target_fxs) == 1:
                fx = target_fxs[0]
                is_transferred_fixture = player.team_id not in (fx.team_h_id, fx.team_a_id)
                if is_transferred_fixture:
                    summary_by_fx = _load_summary_by_fx(player.id)
                    s_row = summary_by_fx.get(fx.id)
                    if s_row is not None:
                        transfer_enriched += 1
                        # Merge authoritative live stats with element-summary club/opponent/starts metadata
                        merged_stats = dict(stats)
                        merged_stats.update(s_row)
                        # Preserve defensive_contribution from live stats if element-summary omitted it
                        if (
                            merged_stats.get("defensive_contribution") is None
                            and merged_stats.get("defensive_contributions") is None
                            and (
                                stats.get("defensive_contribution") is not None
                                or stats.get("defensive_contributions") is not None
                            )
                        ):
                            merged_stats["defensive_contribution"] = (
                                stats.get("defensive_contribution")
                                if stats.get("defensive_contribution") is not None
                                else stats.get("defensive_contributions")
                            )
                        _upsert_row(player, fx, merged_stats, "fpl_element_summary_transfer", summary_row=s_row)
                    else:
                        # Single fixture: full live stats (including starts, bps, xG, xA, defcon) apply intact
                        _upsert_row(player, fx, stats, "fpl_live_api")
                else:
                    _upsert_row(player, fx, stats, "fpl_live_api")
            else:
                # Genuine DGW: multiple fixtures for this player in one GW
                summary_hist_by_fx: Dict[int, Dict[str, Any]] = {}
                needs_summary = (
                    _safe_int(stats.get("minutes")) > 0
                    or any(player.team_id not in (fx.team_h_id, fx.team_a_id) for fx in target_fxs)
                )
                if needs_summary:
                    summary_hist_by_fx = _load_summary_by_fx(player.id)
                    if summary_hist_by_fx:
                        dgw_enriched += 1

                explain_by_fx = {
                    int(exp["fixture"]): (exp.get("stats") or [])
                    for exp in explain_list
                    if exp.get("fixture") is not None
                }

                # Check if player only appeared (>0 mins) in a single fixture of the DGW
                fx_explain_mins = {
                    fx.id: sum(_safe_int(s.get("value")) for s in explain_by_fx.get(fx.id, []) if s.get("identifier") == "minutes")
                    for fx in target_fxs
                }
                played_fids = [fid for fid, m in fx_explain_mins.items() if m > 0]

                for fx in target_fxs:
                    if fx.id in summary_hist_by_fx:
                        _upsert_row(player, fx, summary_hist_by_fx[fx.id], "fpl_element_summary_dgw", summary_row=summary_hist_by_fx[fx.id])
                    elif len(played_fids) == 1 and fx.id == played_fids[0]:
                        # All GW stats (starts, bps, xG, xA, defcon) belong to this sole played fixture
                        _upsert_row(player, fx, stats, "fpl_live_api_dgw_single_app")
                    elif len(played_fids) == 1 and fx.id != played_fids[0]:
                        # Player did not appear in the other DGW fixture (explicit 0-min record)
                        _upsert_row(player, fx, {"minutes": 0, "starts": 0, "total_points": 0}, "fpl_live_api_dgw_dnp")
                    elif len(played_fids) == 0:
                        _upsert_row(player, fx, {"minutes": 0, "starts": 0, "total_points": 0}, "fpl_live_api_dgw_dnp")
                    else:
                        # Offline fallback when player played in >=2 DGW fixtures and element-summary was unavailable
                        exp_stats = explain_by_fx.get(fx.id, [])
                        fx_dict: Dict[str, Any] = {
                            "minutes": fx_explain_mins.get(fx.id, 0),
                            "total_points": sum(_safe_int(s.get("points")) for s in exp_stats),
                            "goals_scored": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "goals_scored"),
                            "assists": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "assists"),
                            "clean_sheets": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "clean_sheets"),
                            "goals_conceded": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "goals_conceded"),
                            "saves": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "saves"),
                            "bonus": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "bonus"),
                            "yellow_cards": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "yellow_cards"),
                            "red_cards": sum(_safe_int(s.get("value")) for s in exp_stats if s.get("identifier") == "red_cards"),
                        }
                        tot_starts = _safe_int(stats.get("starts"))
                        if tot_starts >= len(played_fids):
                            fx_dict["starts"] = 1
                        elif tot_starts == 0:
                            fx_dict["starts"] = 0
                        else:
                            fx_dict["starts"] = 1 if fx_dict["minutes"] >= 60 else 0
                        _upsert_row(player, fx, fx_dict, "fpl_live_explain_dgw")

        # Remove stale/phantom rows for this (season, gw) that are no longer valid
        rows_deleted = 0
        for key, old_row in list(existing_rows.items()):
            if key not in valid_keys:
                self.db.delete(old_row)
                rows_deleted += 1

        self.db.commit()
        return {
            "gw": gw,
            "status": "INGESTED",
            "fixtures_count": len(finished_fixtures),
            "rows_upserted": upserted,
            "rows_deleted": rows_deleted,
            "dgw_enriched": dgw_enriched,
            "transfer_enriched": transfer_enriched,
        }

    def sync_completed_gameweeks(
        self,
        start_gw: int = 1,
        end_gw: Optional[int] = None,
        force: bool = False,
        update_player_starts_from_actuals: bool = False,
        require_data_checked: bool = True,
    ) -> Dict[str, Any]:
        gw_query = self.db.query(Gameweek).filter(Gameweek.finished == True)  # noqa: E712
        if require_data_checked:
            gw_query = gw_query.filter(Gameweek.data_checked == True)  # noqa: E712
        completed_gws = [
            g.id
            for g in gw_query.order_by(Gameweek.id.asc()).all()
            if g.id >= start_gw and (end_gw is None or g.id <= end_gw)
        ]

        # Track per-GW ingested fixture sets to detect partial ingestion or rescheduled fixtures
        ingested_fxs_by_gw: Dict[int, set] = {}
        for gw_id, fx_id in (
            self.db.query(PlayerFixtureActual.gameweek_id, PlayerFixtureActual.fixture_id)
            .filter(PlayerFixtureActual.season == self.season)
            .distinct()
            .all()
        ):
            ingested_fxs_by_gw.setdefault(int(gw_id), set()).add(int(fx_id))

        per_gw_results = []
        for gw in completed_gws:
            expected_fids = {
                int(f.id)
                for f in self.db.query(Fixture)
                .filter(Fixture.event_id == gw, Fixture.finished == True)  # noqa: E712
                .all()
            }
            actual_fids = ingested_fxs_by_gw.get(gw, set())
            if not force and expected_fids and actual_fids == expected_fids:
                per_gw_results.append({"gw": gw, "status": "ALREADY_INGESTED", "rows_upserted": 0})
                continue
            res = self.ingest_gameweek_actuals(gw, require_data_checked=require_data_checked)
            per_gw_results.append(res)

        parity = self.verify_minutes_parity(update_player_starts=update_player_starts_from_actuals)
        return {
            "season": self.season,
            "completed_gws_checked": len(completed_gws),
            "per_gw": per_gw_results,
            "parity": parity,
        }

    def verify_minutes_parity(self, update_player_starts: bool = False) -> Dict[str, Any]:
        """
        Compare SUM(player_fixture_actuals.minutes) and SUM(player_fixture_actuals.started)
        against players.minutes and players.starts across all active players.
        By default (`update_player_starts=False`), strictly read-only — never clobbers players.starts.
        """
        from sqlalchemy import func

        agg_rows = (
            self.db.query(
                PlayerFixtureActual.player_id,
                func.sum(PlayerFixtureActual.minutes).label("sum_mins"),
                func.sum(PlayerFixtureActual.started).label("sum_starts"),
                func.count(PlayerFixtureActual.fixture_id).label("n_rows"),
            )
            .filter(PlayerFixtureActual.season == self.season)
            .group_by(PlayerFixtureActual.player_id)
            .all()
        )
        agg_map = {
            int(r.player_id): (int(r.sum_mins or 0), int(r.sum_starts or 0), int(r.n_rows or 0))
            for r in agg_rows
        }

        players = self.db.query(Player).all()
        active_players = [p for p in players if (p.minutes or 0) > 0]
        exact_matches = 0
        mismatches = []
        starts_comparable = 0
        exact_starts_matches = 0
        starts_mismatches = []

        for p in players:
            sum_mins, sum_starts, n_rows = agg_map.get(p.id, (0, 0, 0))
            if update_player_starts and n_rows > 0:
                p.starts = sum_starts
            if p.starts is not None:
                starts_comparable += 1
                if int(p.starts) == sum_starts:
                    exact_starts_matches += 1
                else:
                    starts_mismatches.append(
                        {
                            "player_id": p.id,
                            "web_name": p.web_name,
                            "players_starts": int(p.starts),
                            "actuals_sum_starts": sum_starts,
                            "diff": sum_starts - int(p.starts),
                        }
                    )
            if (p.minutes or 0) > 0:
                if sum_mins == int(p.minutes or 0):
                    exact_matches += 1
                else:
                    mismatches.append(
                        {
                            "player_id": p.id,
                            "web_name": p.web_name,
                            "players_minutes": int(p.minutes or 0),
                            "actuals_sum_minutes": sum_mins,
                            "diff": sum_mins - int(p.minutes or 0),
                        }
                    )

        if update_player_starts:
            self.db.commit()

        parity_pct = round(100.0 * exact_matches / max(1, len(active_players)), 2)
        starts_parity_pct = round(100.0 * exact_starts_matches / max(1, starts_comparable), 2)
        return {
            "active_players": len(active_players),
            "exact_minutes_matches": exact_matches,
            "parity_pct": parity_pct,
            "mismatch_count": len(mismatches),
            "top_mismatches": sorted(mismatches, key=lambda x: -abs(x["diff"]))[:10],
            "starts_comparable_players": starts_comparable,
            "exact_starts_matches": exact_starts_matches,
            "starts_parity_pct": starts_parity_pct,
            "starts_mismatch_count": len(starts_mismatches),
            "top_starts_mismatches": sorted(starts_mismatches, key=lambda x: -abs(x["diff"]))[:10],
        }
