import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.models import Fixture, Gameweek, Player, PlayerFixtureActual

logger = logging.getLogger("rolling_features")


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class RollingMinutesFeatureBuilder:
    """
    Computes train/serve-aligned rolling minutes, starts, bench-appearance, and
    fixture-congestion features matching backend/ml/dataset_builder.py exactly.

    CRITICAL ANTI-LEAKAGE GUARANTEE (Refinement D):
    - Historical availability is determined strictly by actual fixture kickoff timestamp:
          actual.kickoff_time_utc < cutoff_utc
      where cutoff_utc = min(target_fixture.kickoff_time, target_gw.deadline_time)
      (or whichever is available).
    - NEVER falls back to gameweek_id < target_gw, preventing postponed fixtures
      rescheduled after target_fixture.kickoff_time from leaking into prior features.
    """

    def __init__(self, db: Session, season: str = "2026-27"):
        self.db = db
        self.season = season
        self._loaded = False
        self._has_actuals = False
        self._actuals_by_player: Dict[int, List[Dict[str, Any]]] = {}
        self._team_kickoffs: Dict[int, List[datetime]] = {}
        self._gw_deadlines: Dict[int, Optional[datetime]] = {}
        self._completed_gw_count: int = 0

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True

        # Load gameweek deadlines and completed GW count
        gws = self.db.query(Gameweek).all()
        for g in gws:
            self._gw_deadlines[int(g.id)] = _to_naive_utc(g.deadline_time)
            if g.finished:
                self._completed_gw_count += 1

        # Load all scheduled team fixture kickoff timestamps for congestion / rest-day calculation
        # Exclude postponed / unscheduled fixtures (event_id IS NULL or kickoff_time IS NULL).
        fixtures = self.db.query(Fixture).all()
        fx_ko_map: Dict[int, Optional[datetime]] = {}
        for f in fixtures:
            ko = _to_naive_utc(f.kickoff_time)
            fx_ko_map[int(f.id)] = ko
            if f.event_id is not None and ko is not None:
                self._team_kickoffs.setdefault(int(f.team_h_id), []).append(ko)
                self._team_kickoffs.setdefault(int(f.team_a_id), []).append(ko)
        for tid in self._team_kickoffs:
            self._team_kickoffs[tid] = sorted(set(self._team_kickoffs[tid]))

        # Load persisted player_fixture_actuals
        rows = (
            self.db.query(PlayerFixtureActual)
            .filter(PlayerFixtureActual.season == self.season)
            .all()
        )
        if not rows:
            # Also check without season filter in case a synthetic test fixture used another season label
            rows = self.db.query(PlayerFixtureActual).all()

        if not rows:
            self._has_actuals = False
            return

        self._has_actuals = True
        for r in rows:
            ko = _to_naive_utc(r.kickoff_time_utc)
            if ko is None and r.fixture_id in fx_ko_map:
                ko = fx_ko_map[r.fixture_id]
            self._actuals_by_player.setdefault(int(r.player_id), []).append(
                {
                    "fixture_id": int(r.fixture_id),
                    "gameweek_id": int(r.gameweek_id),
                    "kickoff_time_utc": ko,
                    "minutes": int(r.minutes or 0),
                    "started": int(r.started or 0),
                    "goals_scored": int(r.goals_scored or 0),
                    "assists": int(r.assists or 0),
                    "expected_goals": (
                        float(r.expected_goals_postmatch)
                        if r.expected_goals_postmatch is not None
                        else None
                    ),
                    "expected_assists": (
                        float(r.expected_assists_postmatch)
                        if r.expected_assists_postmatch is not None
                        else None
                    ),
                    "bonus": int(r.bonus or 0),
                    "bps": int(r.bps or 0),
                }
            )

        for pid, plist in self._actuals_by_player.items():
            plist.sort(
                key=lambda x: (
                    x["kickoff_time_utc"] if x["kickoff_time_utc"] is not None else datetime.max,
                    x["fixture_id"],
                )
            )

    @property
    def has_actuals(self) -> bool:
        self._ensure_loaded()
        return self._has_actuals

    def resolve_cutoff_utc(
        self,
        fixture: Optional[Fixture] = None,
        explicit_cutoff_utc: Optional[datetime] = None,
    ) -> Optional[datetime]:
        self._ensure_loaded()
        if explicit_cutoff_utc is not None:
            return _to_naive_utc(explicit_cutoff_utc)

        candidates: List[datetime] = []
        if fixture is not None:
            fx_ko = _to_naive_utc(fixture.kickoff_time)
            if fx_ko is not None:
                candidates.append(fx_ko)
            if fixture.event_id is not None:
                dl = self._gw_deadlines.get(int(fixture.event_id))
                if dl is not None:
                    candidates.append(dl)

        if not candidates:
            return None
        return min(candidates)

    def _compute_schedule_features(
        self,
        team_id: Optional[int],
        target_ko_utc: Optional[datetime],
        cutoff_utc: Optional[datetime],
    ) -> Dict[str, float]:
        ref_dt = target_ko_utc or cutoff_utc
        if team_id is None or ref_dt is None:
            return {
                "days_since_last_match": 7.0,
                "matches_in_previous_14_days": 2.0,
                "matches_in_previous_21_days": 3.0,
                "fixture_congestion": 0.0,
            }

        # Strictly prior team fixtures with kickoff < cutoff_utc (and < ref_dt)
        bound_dt = min(ref_dt, cutoff_utc) if cutoff_utc is not None else ref_dt
        prior_kos = [ko for ko in self._team_kickoffs.get(int(team_id), []) if ko < bound_dt]
        if not prior_kos:
            return {
                "days_since_last_match": 14.0,
                "matches_in_previous_14_days": 0.0,
                "matches_in_previous_21_days": 0.0,
                "fixture_congestion": 0.0,
            }

        last_ko = prior_kos[-1]
        days_since = max(1.0, min(30.0, round((ref_dt - last_ko).total_seconds() / 86400.0, 1)))
        m14 = sum(1 for ko in prior_kos if ko >= ref_dt - timedelta(days=14))
        m21 = sum(1 for ko in prior_kos if ko >= ref_dt - timedelta(days=21))
        return {
            "days_since_last_match": float(days_since),
            "matches_in_previous_14_days": float(m14),
            "matches_in_previous_21_days": float(m21),
            "fixture_congestion": 1.0 if m14 >= 3 else 0.0,
        }

    def build_features(
        self,
        player: Player,
        fixture: Optional[Fixture] = None,
        explicit_cutoff_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Return rolling minutes/starts/schedule features for `player` prior to `fixture`.
        Uses strict chronological cutoff (`kickoff_time_utc < cutoff_utc`) whenever
        player_fixture_actuals exist; falls back to smooth non-cliff estimates ONLY
        on empty-actuals cold-start databases (e.g. GW1 or minimal unit fixtures).
        """
        self._ensure_loaded()
        target_ko = _to_naive_utc(fixture.kickoff_time) if fixture is not None else None
        cutoff_utc = self.resolve_cutoff_utc(fixture=fixture, explicit_cutoff_utc=explicit_cutoff_utc)
        sched = self._compute_schedule_features(player.team_id, target_ko, cutoff_utc)

        if self._has_actuals:
            raw_hist = self._actuals_by_player.get(int(player.id), [])
            if cutoff_utc is not None:
                # Strict chronological filter: EXCLUDE any fixture with NULL kickoff or kickoff >= cutoff_utc
                # (guarantees postponed fixtures rescheduled after cutoff NEVER leak!)
                eligible = [
                    r
                    for r in raw_hist
                    if r["kickoff_time_utc"] is not None and r["kickoff_time_utc"] < cutoff_utc
                ]
            else:
                eligible = [r for r in raw_hist if r["kickoff_time_utc"] is not None]

            if not eligible:
                return {
                    "used_actuals_log": True,
                    "n_prior_matches": 0,
                    "season_mins_prior": 0.0,
                    "minutes_last_1": 0.0,
                    "minutes_last_3": 0.0,
                    "minutes_last_5": 0.0,
                    "minutes_last_10": 0.0,
                    "starts_last_1": 0.0,
                    "starts_last_3": 0.0,
                    "starts_last_5": 0.0,
                    "starts_last_10": 0.0,
                    "appearances_last_5": 0.0,
                    "bench_appearances_last_5": 0.0,
                    "unused_substitute_last_5": 0.0,
                    "average_minutes_last_5": 0.0,
                    "average_minutes_last_10": 0.0,
                    "has_rolling_xg_actuals": False,
                    "has_rolling_xa_actuals": False,
                    "goals_last_1": None,
                    "goals_last_3": None,
                    "goals_last_5": None,
                    "goals_last_10": None,
                    "assists_last_1": None,
                    "assists_last_3": None,
                    "assists_last_5": None,
                    "assists_last_10": None,
                    "xg_last_1": None,
                    "xg_last_3": None,
                    "xg_last_5": None,
                    "xg_last_10": None,
                    "xa_last_1": None,
                    "xa_last_3": None,
                    "xa_last_5": None,
                    "xa_last_10": None,
                    "xg_90_3": None,
                    "xg_90_5": None,
                    "xg_90_10": None,
                    "xg_90_season": None,
                    "xa_90_3": None,
                    "xa_90_5": None,
                    "xa_90_10": None,
                    "xa_90_season": None,
                    "goals_90_season": None,
                    "assists_90_season": None,
                    "bonus_90_season": None,
                    "bps_90_season": None,
                    **sched,
                }

            last_1 = eligible[-1:]
            last_3 = eligible[-3:]
            last_5 = eligible[-5:]
            last_10 = eligible[-10:]

            mins_1 = sum(r["minutes"] for r in last_1)
            mins_3 = sum(r["minutes"] for r in last_3)
            mins_5 = sum(r["minutes"] for r in last_5)
            mins_10 = sum(r["minutes"] for r in last_10)
            mins_all = sum(r["minutes"] for r in eligible)

            starts_1 = sum(r["started"] for r in last_1)
            starts_3 = sum(r["started"] for r in last_3)
            starts_5 = sum(r["started"] for r in last_5)
            starts_10 = sum(r["started"] for r in last_10)

            apps_5 = sum(1 for r in last_5 if r["minutes"] > 0)
            bench_5 = sum(1 for r in last_5 if r["minutes"] > 0 and r["started"] == 0)
            unused_5 = sum(1 for r in last_5 if r["minutes"] == 0)

            avg_5 = round(mins_5 / len(last_5), 1)
            avg_10 = round(mins_10 / len(last_10), 1)

            def _win_sum(window: List[Dict[str, Any]], key: str) -> Optional[float]:
                vals = [r[key] for r in window if r[key] is not None]
                return round(float(sum(vals)), 4) if vals else None

            def _win_rate90(window: List[Dict[str, Any]], key: str) -> Optional[float]:
                valid = [r for r in window if r[key] is not None and r["minutes"] > 0]
                m_sum = sum(r["minutes"] for r in valid)
                if m_sum <= 0:
                    return None
                return round(float(sum(r[key] for r in valid)) * 90.0 / float(m_sum), 4)

            xg_90_3 = _win_rate90(last_3, "expected_goals")
            xg_90_5 = _win_rate90(last_5, "expected_goals")
            xg_90_10 = _win_rate90(last_10, "expected_goals")
            xg_90_season = _win_rate90(eligible, "expected_goals")

            xa_90_3 = _win_rate90(last_3, "expected_assists")
            xa_90_5 = _win_rate90(last_5, "expected_assists")
            xa_90_10 = _win_rate90(last_10, "expected_assists")
            xa_90_season = _win_rate90(eligible, "expected_assists")

            goals_90_season = _win_rate90(eligible, "goals_scored")
            assists_90_season = _win_rate90(eligible, "assists")
            bonus_90_season = _win_rate90(eligible, "bonus")
            bps_90_season = _win_rate90(eligible, "bps")

            return {
                "used_actuals_log": True,
                "n_prior_matches": len(eligible),
                "season_mins_prior": float(mins_all),
                "minutes_last_1": float(mins_1),
                "minutes_last_3": float(mins_3),
                "minutes_last_5": float(mins_5),
                "minutes_last_10": float(mins_10),
                "starts_last_1": float(starts_1),
                "starts_last_3": float(starts_3),
                "starts_last_5": float(starts_5),
                "starts_last_10": float(starts_10),
                "appearances_last_5": float(apps_5),
                "bench_appearances_last_5": float(bench_5),
                "unused_substitute_last_5": float(unused_5),
                "average_minutes_last_5": float(avg_5),
                "average_minutes_last_10": float(avg_10),
                "has_rolling_xg_actuals": xg_90_season is not None,
                "has_rolling_xa_actuals": xa_90_season is not None,
                "goals_last_1": _win_sum(last_1, "goals_scored"),
                "goals_last_3": _win_sum(last_3, "goals_scored"),
                "goals_last_5": _win_sum(last_5, "goals_scored"),
                "goals_last_10": _win_sum(last_10, "goals_scored"),
                "assists_last_1": _win_sum(last_1, "assists"),
                "assists_last_3": _win_sum(last_3, "assists"),
                "assists_last_5": _win_sum(last_5, "assists"),
                "assists_last_10": _win_sum(last_10, "assists"),
                "xg_last_1": _win_sum(last_1, "expected_goals"),
                "xg_last_3": _win_sum(last_3, "expected_goals"),
                "xg_last_5": _win_sum(last_5, "expected_goals"),
                "xg_last_10": _win_sum(last_10, "expected_goals"),
                "xa_last_1": _win_sum(last_1, "expected_assists"),
                "xa_last_3": _win_sum(last_3, "expected_assists"),
                "xa_last_5": _win_sum(last_5, "expected_assists"),
                "xa_last_10": _win_sum(last_10, "expected_assists"),
                "xg_90_3": xg_90_3,
                "xg_90_5": xg_90_5,
                "xg_90_10": xg_90_10,
                "xg_90_season": xg_90_season,
                "xa_90_3": xa_90_3,
                "xa_90_5": xa_90_5,
                "xa_90_10": xa_90_10,
                "xa_90_season": xa_90_season,
                "goals_90_season": goals_90_season,
                "assists_90_season": assists_90_season,
                "bonus_90_season": bonus_90_season,
                "bps_90_season": bps_90_season,
                **sched,
            }

        # Cold-start smooth fallback ONLY when player_fixture_actuals table is completely empty
        # (No fabricated rolling xG/xA windows: rolling attacking keys remain None!)
        no_rolling_attack = {
            "has_rolling_xg_actuals": False,
            "has_rolling_xa_actuals": False,
            "goals_last_1": None,
            "goals_last_3": None,
            "goals_last_5": None,
            "goals_last_10": None,
            "assists_last_1": None,
            "assists_last_3": None,
            "assists_last_5": None,
            "assists_last_10": None,
            "xg_last_1": None,
            "xg_last_3": None,
            "xg_last_5": None,
            "xg_last_10": None,
            "xa_last_1": None,
            "xa_last_3": None,
            "xa_last_5": None,
            "xa_last_10": None,
            "xg_90_3": None,
            "xg_90_5": None,
            "xg_90_10": None,
            "xg_90_season": None,
            "xa_90_3": None,
            "xa_90_5": None,
            "xa_90_10": None,
            "xa_90_season": None,
            "goals_90_season": None,
            "assists_90_season": None,
            "bonus_90_season": None,
            "bps_90_season": None,
        }
        tot_mins = float(player.minutes or 0)
        starts_cnt = float(getattr(player, "starts", None) or 0)
        n_gws = max(1.0, float(self._completed_gw_count or 1))
        if tot_mins <= 0:
            return {
                "used_actuals_log": False,
                "n_prior_matches": 0,
                "season_mins_prior": 0.0,
                "minutes_last_1": 0.0,
                "minutes_last_3": 0.0,
                "minutes_last_5": 0.0,
                "minutes_last_10": 0.0,
                "starts_last_1": 0.0,
                "starts_last_3": 0.0,
                "starts_last_5": 0.0,
                "starts_last_10": 0.0,
                "appearances_last_5": 0.0,
                "bench_appearances_last_5": 0.0,
                "unused_substitute_last_5": float(min(5.0, n_gws)),
                "average_minutes_last_5": 0.0,
                "average_minutes_last_10": 0.0,
                **no_rolling_attack,
                **sched,
            }

        avg_per_gw = min(90.0, tot_mins / n_gws)
        start_rate = (
            min(1.0, starts_cnt / n_gws)
            if starts_cnt > 0
            else min(1.0, max(0.0, (avg_per_gw - 15.0) / 65.0))
        )
        app_rate = min(1.0, max(start_rate, avg_per_gw / 60.0))
        w5 = min(5.0, n_gws)
        w10 = min(10.0, n_gws)
        w3 = min(3.0, n_gws)
        apps_5 = round(app_rate * w5, 2)
        starts_5 = round(start_rate * w5, 2)
        return {
            "used_actuals_log": False,
            "n_prior_matches": int(n_gws),
            "season_mins_prior": tot_mins,
            "minutes_last_1": round(avg_per_gw, 1),
            "minutes_last_3": round(avg_per_gw * w3, 1),
            "minutes_last_5": round(avg_per_gw * w5, 1),
            "minutes_last_10": round(avg_per_gw * w10, 1),
            "starts_last_1": 1.0 if start_rate >= 0.5 else 0.0,
            "starts_last_3": round(start_rate * w3, 2),
            "starts_last_5": starts_5,
            "starts_last_10": round(start_rate * w10, 2),
            "appearances_last_5": apps_5,
            "bench_appearances_last_5": round(max(0.0, apps_5 - starts_5), 2),
            "unused_substitute_last_5": round(max(0.0, w5 - apps_5), 2),
            "average_minutes_last_5": round(avg_per_gw, 1),
            "average_minutes_last_10": round(avg_per_gw, 1),
            **no_rolling_attack,
            **sched,
        }
