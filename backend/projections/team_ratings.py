import logging
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from backend.models import Team, Player, Fixture, Gameweek

logger = logging.getLogger("team_ratings")
logging.basicConfig(level=logging.INFO)

LEAGUE_AVG_RATING = 1000.0
MIN_RATING_BOUND = 600.0
MAX_RATING_BOUND = 1600.0
DEFAULT_LEAGUE_AVG_GOALS = 1.40
EB_PRIOR_MATCHES = 8.0


class TeamRatingCalculator:
    """
    Calculates deterministic team attack and defence ratings using verified
    completed and data-checked current-season fixtures with Empirical-Bayes
    shrinkage toward league average goals per match.

    Falls back to player xG/xGA aggregation (or official FPL strength / 1000.0
    baseline) only when fewer than 2 completed, checked fixtures exist (e.g.,
    pre-season / GW1 cold start).

    DOCUMENTED CONVENTION:
    - Attacking Rating: Higher = Stronger Attack (scores more goals).
    - Defensive Rating: Higher = BETTER Defence (concedes fewer goals).
    - Baseline League Average = 1000.0.
    - Home/Away split (+5% Home / -5% Away) is encoded directly in *_home / *_away ratings.
    """
    def __init__(self, db: Session, prior_matches: float = EB_PRIOR_MATCHES):
        self.db = db
        self.prior_matches = float(prior_matches)

    def _collect_verified_fixture_stats(self) -> Dict[str, Any]:
        """
        Aggregate team GF and GA strictly from finished fixtures belonging to
        gameweeks confirmed finished=True AND data_checked=True.
        """
        rows = (
            self.db.query(Fixture, Gameweek.id)
            .join(Gameweek, Gameweek.id == Fixture.event_id)
            .filter(
                Gameweek.finished == True,  # noqa: E712
                Gameweek.data_checked == True,  # noqa: E712
                Fixture.finished == True,  # noqa: E712
                Fixture.team_h_score.isnot(None),
                Fixture.team_a_score.isnot(None),
            )
            .all()
        )
        team_gf: Dict[int, float] = {}
        team_ga: Dict[int, float] = {}
        team_gp: Dict[int, int] = {}
        max_checked_gw: Optional[int] = None
        total_goals = 0.0
        total_team_matches = 0

        for fx, gw_id in rows:
            h_id = int(fx.team_h_id)
            a_id = int(fx.team_a_id)
            hg = float(fx.team_h_score)
            ag = float(fx.team_a_score)

            team_gf[h_id] = team_gf.get(h_id, 0.0) + hg
            team_ga[h_id] = team_ga.get(h_id, 0.0) + ag
            team_gp[h_id] = team_gp.get(h_id, 0) + 1

            team_gf[a_id] = team_gf.get(a_id, 0.0) + ag
            team_ga[a_id] = team_ga.get(a_id, 0.0) + hg
            team_gp[a_id] = team_gp.get(a_id, 0) + 1

            total_goals += hg + ag
            total_team_matches += 2
            if max_checked_gw is None or int(gw_id) > max_checked_gw:
                max_checked_gw = int(gw_id)

        league_avg_goals = (
            (total_goals / total_team_matches)
            if total_team_matches > 0
            else DEFAULT_LEAGUE_AVG_GOALS
        )
        return {
            "team_gf": team_gf,
            "team_ga": team_ga,
            "team_gp": team_gp,
            "max_checked_gw": max_checked_gw,
            "total_fixtures": len(rows),
            "league_avg_goals": league_avg_goals,
        }

    def calculate_and_update_team_ratings(self) -> Dict[int, Dict[str, Any]]:
        teams = self.db.query(Team).all()
        verified = self._collect_verified_fixture_stats()
        use_verified_fixtures = verified["total_fixtures"] > 0 and any(
            gp >= 2 for gp in verified["team_gp"].values()
        )

        # Fallback player-level xG/xGA stats ONLY if verified checked fixtures are unavailable
        team_xg: Dict[int, float] = {}
        team_xga: Dict[int, float] = {}
        team_mins: Dict[int, int] = {}
        team_games_fb: Dict[int, float] = {}
        team_xg_pg_fb: Dict[int, float] = {}
        team_xga_pg_fb: Dict[int, float] = {}
        avg_league_xg_fb = 1.35
        avg_league_xga_fb = 1.35

        if not use_verified_fixtures:
            players = self.db.query(Player).all()
            team_xg = {t.id: 0.0 for t in teams}
            team_xga = {t.id: 0.0 for t in teams}
            team_mins = {t.id: 0 for t in teams}
            for p in players:
                if p.team_id in team_xg:
                    p_xg = float(p.expected_goals or 0.0)
                    p_g = float(p.goals_scored or 0)
                    team_xg[p.team_id] += (0.75 * p_xg + 0.25 * p_g) if p_g > 0 else p_xg
                    team_xga[p.team_id] += float(p.expected_goals_conceded or 0.0)
                    team_mins[p.team_id] += (p.minutes or 0)

            total_l_xg = 0.0
            total_l_xga = 0.0
            total_l_teams = 0
            for t_id, mins in team_mins.items():
                games = max(0.0, mins / 990.0)
                team_games_fb[t_id] = games
                if games >= 1.0:
                    xg_pg = team_xg[t_id] / games
                    xga_pg = (team_xga[t_id] / 11.0) / games
                    team_xg_pg_fb[t_id] = xg_pg
                    team_xga_pg_fb[t_id] = xga_pg
                    total_l_xg += xg_pg
                    total_l_xga += xga_pg
                    total_l_teams += 1
            avg_league_xg_fb = (total_l_xg / total_l_teams) if total_l_teams > 0 else 1.35
            avg_league_xga_fb = (total_l_xga / total_l_teams) if total_l_teams > 0 else 1.35

        league_avg_g = max(0.60, float(verified["league_avg_goals"]))
        k_prior = max(1.0, self.prior_matches)
        ratings_map: Dict[int, Dict[str, Any]] = {}

        for t in teams:
            t_id = t.id
            fpl_att_h = float(t.strength_attack_home) if t.strength_attack_home and t.strength_attack_home > 0 else 0.0
            fpl_att_a = float(t.strength_attack_away) if t.strength_attack_away and t.strength_attack_away > 0 else 0.0
            fpl_def_h = float(t.strength_defence_home) if t.strength_defence_home and t.strength_defence_home > 0 else 0.0
            fpl_def_a = float(t.strength_defence_away) if t.strength_defence_away and t.strength_defence_away > 0 else 0.0

            gp = int(verified["team_gp"].get(t_id, 0))
            gf_sum = float(verified["team_gf"].get(t_id, 0.0))
            ga_sum = float(verified["team_ga"].get(t_id, 0.0))

            if use_verified_fixtures and gp >= 2:
                # Empirical-Bayes rate shrinkage BEFORE inverting defensive rate (avoids small-sample blowups)
                shrunk_gf = (gf_sum + k_prior * league_avg_g) / (gp + k_prior)
                shrunk_ga = (ga_sum + k_prior * league_avg_g) / (gp + k_prior)

                base_att = LEAGUE_AVG_RATING * (shrunk_gf / league_avg_g)
                base_def = LEAGUE_AVG_RATING * (league_avg_g / max(0.35, shrunk_ga))

                att_h = base_att * 1.05
                att_a = base_att * 0.95
                def_h = base_def * 1.05
                def_a = base_def * 0.95
                source_lbl = "verified_checked_fixtures_eb"
            elif (not use_verified_fixtures) and team_games_fb.get(t_id, 0.0) >= 2.0 and t_id in team_xg_pg_fb:
                games = team_games_fb[t_id]
                shrunk_xg = (team_xg_pg_fb[t_id] * games + k_prior * avg_league_xg_fb) / (games + k_prior)
                shrunk_xga = (team_xga_pg_fb[t_id] * games + k_prior * avg_league_xga_fb) / (games + k_prior)
                base_att = LEAGUE_AVG_RATING * (shrunk_xg / max(0.5, avg_league_xg_fb))
                base_def = LEAGUE_AVG_RATING * (max(0.5, avg_league_xga_fb) / max(0.35, shrunk_xga))
                att_h = base_att * 1.05
                att_a = base_att * 0.95
                def_h = base_def * 1.05
                def_a = base_def * 0.95
                source_lbl = "player_xg_fallback_eb"
            elif fpl_att_h > 0 and fpl_att_a > 0 and fpl_def_h > 0 and fpl_def_a > 0:
                att_h = fpl_att_h
                att_a = fpl_att_a
                def_h = fpl_def_h
                def_a = fpl_def_a
                source_lbl = "existing_fpl_strength"
            else:
                att_h = LEAGUE_AVG_RATING * 1.05
                att_a = LEAGUE_AVG_RATING * 0.95
                def_h = LEAGUE_AVG_RATING * 1.05
                def_a = LEAGUE_AVG_RATING * 0.95
                source_lbl = "default_league_baseline"

            att_h = round(min(MAX_RATING_BOUND, max(MIN_RATING_BOUND, att_h)), 1)
            att_a = round(min(MAX_RATING_BOUND, max(MIN_RATING_BOUND, att_a)), 1)
            def_h = round(min(MAX_RATING_BOUND, max(MIN_RATING_BOUND, def_h)), 1)
            def_a = round(min(MAX_RATING_BOUND, max(MIN_RATING_BOUND, def_a)), 1)

            t.strength_attack_home = att_h
            t.strength_attack_away = att_a
            t.strength_defence_home = def_h
            t.strength_defence_away = def_a

            ratings_map[t_id] = {
                "short_name": t.short_name,
                "att_h": att_h,
                "att_a": att_a,
                "def_h": def_h,
                "def_a": def_a,
                "source": source_lbl,
                "checked_through_gw": verified["max_checked_gw"],
                "matches_played": gp,
                "gf_per_game": round(gf_sum / gp, 3) if gp > 0 else None,
                "ga_per_game": round(ga_sum / gp, 3) if gp > 0 else None,
                "league_avg_goals": round(league_avg_g, 4),
                "prior_matches": k_prior,
            }

        self.db.commit()
        logger.info(
            f"Updated team ratings for {len(teams)} teams "
            f"(source={'verified_checked_fixtures_eb' if use_verified_fixtures else 'fallback'}, "
            f"checked_through_gw={verified['max_checked_gw']}, fixtures={verified['total_fixtures']})."
        )
        return ratings_map
