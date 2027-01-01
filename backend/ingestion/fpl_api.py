import requests
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Team, Player, Gameweek, Fixture, POSITION_MAP, ElementType

logger = logging.getLogger("fpl_ingestion")
logging.basicConfig(level=logging.INFO)

class FPLDataIngestion:
    @staticmethod
    def _safe_non_negative_int(val: Any) -> Optional[int]:
        if val is None or isinstance(val, bool):
            return None
        try:
            return max(0, int(float(val)))
        except (TypeError, ValueError):
            return None

    @classmethod
    def extract_defensive_contributions(cls, p_data: Dict[str, Any]) -> int:
        """
        Resolve defensive contributions safely without None TypeErrors or double-counting.
        Live 2026/27 FPL /bootstrap-static/ provides singular 'defensive_contribution', which
        already aggregates CBIT (for DEF) / CBIRT (for MID/FWD) and is 0 for GKP.
        Precedence:
        1. Official singular 'defensive_contribution' (if present and non-null).
        2. Explicit aggregate 'defensive_contributions' (if present and non-null).
        3. Fallback sum of non-null component fields: clearances_blocks_interceptions + tackles
           (+ recoveries for MID/FWD when present; 0 for GKP).
        """
        singular = cls._safe_non_negative_int(p_data.get("defensive_contribution"))
        if singular is not None:
            return singular

        plural = cls._safe_non_negative_int(p_data.get("defensive_contributions"))
        if plural is not None:
            return plural

        elem_type = p_data.get("element_type")
        if elem_type in (1, "GKP", ElementType.GKP):
            return 0

        cbi = cls._safe_non_negative_int(p_data.get("clearances_blocks_interceptions")) or 0
        tackles = cls._safe_non_negative_int(p_data.get("tackles")) or 0
        recoveries = 0
        if elem_type in (3, 4, "MID", "FWD", ElementType.MID, ElementType.FWD):
            recoveries = cls._safe_non_negative_int(p_data.get("recoveries")) or 0
        return cbi + tackles + recoveries

    def __init__(self, base_url: str = settings.FPL_API_BASE_URL):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })

    def fetch_bootstrap_static(self) -> Dict[str, Any]:
        """Fetch bootstrap static data containing teams, players, gameweeks."""
        if settings.DEMO_MODE:
            raise RuntimeError("Live FPL API requests are disabled in synthetic demo mode.")
        url = f"{self.base_url}/bootstrap-static/"
        logger.info(f"Fetching FPL bootstrap static data from {url}")
        resp = self.session.get(url, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def fetch_fixtures(self) -> List[Dict[str, Any]]:
        """Fetch all fixtures data."""
        if settings.DEMO_MODE:
            raise RuntimeError("Live FPL API requests are disabled in synthetic demo mode.")
        url = f"{self.base_url}/fixtures/"
        logger.info(f"Fetching FPL fixtures data from {url}")
        resp = self.session.get(url, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def sync_teams(self, db: Session, teams_data: List[Dict[str, Any]], commit: bool = True) -> int:
        """Upsert teams into the database."""
        synced_count = 0
        for t_data in teams_data:
            team_id = t_data["id"]
            team = db.query(Team).filter(Team.id == team_id).first()
            if not team:
                team = Team(id=team_id)
                db.add(team)

            team.name = t_data.get("name", "")
            team.short_name = t_data.get("short_name", "")
            team.code = t_data.get("code")
            team.strength = t_data.get("strength") or team.strength or 3
            team.strength_overall_home = t_data.get("strength_overall_home") or team.strength_overall_home or 1000
            team.strength_overall_away = t_data.get("strength_overall_away") or team.strength_overall_away or 1000
            team.strength_attack_home = t_data.get("strength_attack_home") or team.strength_attack_home or 1000
            team.strength_attack_away = t_data.get("strength_attack_away") or team.strength_attack_away or 1000
            team.strength_defence_home = t_data.get("strength_defence_home") or team.strength_defence_home or 1000
            team.strength_defence_away = t_data.get("strength_defence_away") or team.strength_defence_away or 1000
            synced_count += 1

        if commit:
            db.commit()
        else:
            db.flush()
        logger.info(f"Synced {synced_count} teams successfully.")
        return synced_count

    def sync_gameweeks(self, db: Session, events_data: List[Dict[str, Any]], commit: bool = True) -> int:
        """Upsert gameweeks into the database."""
        synced_count = 0
        for gw_data in events_data:
            gw_id = gw_data["id"]
            gw = db.query(Gameweek).filter(Gameweek.id == gw_id).first()
            if not gw:
                gw = Gameweek(id=gw_id)
                db.add(gw)

            gw.name = gw_data.get("name", f"Gameweek {gw_id}")
            deadline_raw = gw_data.get("deadline_time")
            if deadline_raw:
                try:
                    gw.deadline_time = datetime.fromisoformat(deadline_raw.replace("Z", "+00:00"))
                except ValueError:
                    gw.deadline_time = None
            else:
                gw.deadline_time = None

            gw.average_entry_score = gw_data.get("average_entry_score", 0) or 0
            gw.highest_score = gw_data.get("highest_score", 0) or 0
            gw.is_previous = bool(gw_data.get("is_previous", False))
            gw.is_current = bool(gw_data.get("is_current", False))
            gw.is_next = bool(gw_data.get("is_next", False))
            gw.finished = bool(gw_data.get("finished", False))
            gw.data_checked = bool(gw_data.get("data_checked", False))
            synced_count += 1

        if commit:
            db.commit()
        else:
            db.flush()
        logger.info(f"Synced {synced_count} gameweeks successfully.")
        return synced_count

    def sync_players(self, db: Session, elements_data: List[Dict[str, Any]], commit: bool = True) -> int:
        """Upsert players (elements) into the database."""
        synced_count = 0
        for p_data in elements_data:
            player_id = p_data["id"]
            player = db.query(Player).filter(Player.id == player_id).first()
            if not player:
                player = Player(id=player_id)
                db.add(player)

            player.code = p_data.get("code")
            player.web_name = p_data.get("web_name") or ""
            player.first_name = p_data.get("first_name") or ""
            player.second_name = p_data.get("second_name") or ""
            player.team_id = p_data.get("team")

            elem_type_int = p_data.get("element_type", 1)
            player.element_type = POSITION_MAP.get(elem_type_int, ElementType.MID).value

            player.now_cost = int(p_data.get("now_cost") or 0)
            player.status = p_data.get("status") or "a"
            player.chance_of_playing_next_round = p_data.get("chance_of_playing_next_round")
            player.news = p_data.get("news")

            news_added_raw = p_data.get("news_added")
            if news_added_raw:
                try:
                    player.news_added = datetime.fromisoformat(news_added_raw.replace("Z", "+00:00"))
                except ValueError:
                    player.news_added = None
            else:
                player.news_added = None

            player.total_points = int(p_data.get("total_points") or 0)
            player.event_points = int(p_data.get("event_points") or 0)
            player.minutes = int(p_data.get("minutes") or 0)
            if "starts" in p_data and p_data.get("starts") is not None:
                player.starts = int(p_data.get("starts") or 0)
            player.goals_scored = int(p_data.get("goals_scored") or 0)
            player.assists = int(p_data.get("assists") or 0)
            player.clean_sheets = int(p_data.get("clean_sheets") or 0)
            player.goals_conceded = int(p_data.get("goals_conceded") or 0)
            player.own_goals = int(p_data.get("own_goals") or 0)
            player.penalties_saved = int(p_data.get("penalties_saved") or 0)
            player.penalties_missed = int(p_data.get("penalties_missed") or 0)
            player.yellow_cards = int(p_data.get("yellow_cards") or 0)
            player.red_cards = int(p_data.get("red_cards") or 0)
            player.saves = int(p_data.get("saves") or 0)
            player.bonus = int(p_data.get("bonus") or 0)
            player.bps = int(p_data.get("bps") or 0)

            # Underlying metrics
            player.expected_goals = float(p_data.get("expected_goals", 0.0) or 0.0)
            player.expected_assists = float(p_data.get("expected_assists", 0.0) or 0.0)
            player.expected_goal_involvements = float(p_data.get("expected_goal_involvements", 0.0) or 0.0)
            player.expected_goals_conceded = float(p_data.get("expected_goals_conceded", 0.0) or 0.0)

            # Defensive contributions (2026/27 FPL rules: CBIT for DEF, CBIRT for MID/FWD, 0 for GKP)
            player.defensive_contributions = self.extract_defensive_contributions(p_data)

            player.selected_by_percent = float(p_data.get("selected_by_percent", 0.0) or 0.0)
            player.form = float(p_data.get("form", 0.0) or 0.0)
            player.ep_next = float(p_data.get("ep_next", 0.0) or 0.0)

            synced_count += 1

        if commit:
            db.commit()
        else:
            db.flush()
        logger.info(f"Synced {synced_count} players successfully.")
        return synced_count

    def sync_fixtures(self, db: Session, fixtures_data: List[Dict[str, Any]], commit: bool = True) -> int:
        """Upsert fixtures into the database."""
        synced_count = 0
        for f_data in fixtures_data:
            fixture_id = f_data["id"]
            fixture = db.query(Fixture).filter(Fixture.id == fixture_id).first()
            if not fixture:
                fixture = Fixture(id=fixture_id)
                db.add(fixture)

            fixture.event_id = f_data.get("event")
            fixture.team_h_id = f_data.get("team_h")
            fixture.team_a_id = f_data.get("team_a")
            fixture.team_h_score = f_data.get("team_h_score")
            fixture.team_a_score = f_data.get("team_a_score")

            kickoff_raw = f_data.get("kickoff_time")
            if kickoff_raw:
                try:
                    fixture.kickoff_time = datetime.fromisoformat(kickoff_raw.replace("Z", "+00:00"))
                except ValueError:
                    fixture.kickoff_time = None
            else:
                # Explicitly clear stale kickoff_time when a fixture is postponed / unscheduled
                fixture.kickoff_time = None

            finished_flag = bool(f_data.get("finished", False))
            minutes_val = int(f_data.get("minutes", 0) or 0)
            started_flag = bool(
                f_data.get("started", False)
                or finished_flag
                or minutes_val > 0
                or f_data.get("team_h_score") is not None
            )
            # Trust FPL's official finished/finished_provisional flags; never force 90+ stoppage time to FINISHED
            finished_prov_flag = bool(
                f_data.get("finished_provisional", False)
                or finished_flag
            )

            fixture.started = started_flag
            fixture.finished = finished_flag
            fixture.finished_provisional = finished_prov_flag
            fixture.minutes = minutes_val
            fixture.team_h_difficulty = f_data.get("team_h_difficulty", 3)
            fixture.team_a_difficulty = f_data.get("team_a_difficulty", 3)
            synced_count += 1

        if commit:
            db.commit()
        else:
            db.flush()
        logger.info(f"Synced {synced_count} fixtures successfully.")
        return synced_count

    def sync_all(self, db: Session) -> Dict[str, int]:
        """Perform full atomic sync from FPL API (single commit with rollback on failure)."""
        static_data = self.fetch_bootstrap_static()
        fixtures_data = self.fetch_fixtures()

        try:
            teams_count = self.sync_teams(db, static_data.get("teams", []), commit=False)
            gw_count = self.sync_gameweeks(db, static_data.get("events", []), commit=False)
            players_count = self.sync_players(db, static_data.get("elements", []), commit=False)
            fixtures_count = self.sync_fixtures(db, fixtures_data, commit=False)
            db.commit()
        except Exception:
            db.rollback()
            raise

        return {
            "teams": teams_count,
            "gameweeks": gw_count,
            "players": players_count,
            "fixtures": fixtures_count
        }
