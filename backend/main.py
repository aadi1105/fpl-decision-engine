import os
import time
import logging
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel

from backend.config import settings
from backend.database import get_db, engine, Base, ensure_schema_and_deduplicate
from backend.ingestion.fpl_api import FPLDataIngestion
from backend.projections.engine import ProjectionEngine, CALIBRATION_POLICY_VERSION
from backend.optimizer.squad_optimizer import SquadOptimizer
from backend.models import Player, Team, Fixture, Gameweek, PlayerProjection, ElementType
from backend.schemas import (
    IngestionResponse,
    ProjectionRunRequest,
    ProjectionRunResponse,
    OptimizationRequest,
    OptimizationResponse
)

# Ensure database tables and schema migrations exist at application startup
Base.metadata.create_all(bind=engine)
ensure_schema_and_deduplicate(engine)

def _repair_corrupted_user_squad_on_startup() -> None:
    from backend.database import SessionLocal
    from backend.user.user_squad import UserSquadManager
    from backend.ingestion.season_state import SeasonStateManager
    db = SessionLocal()
    try:
        s_state = SeasonStateManager(db).get_season_state(auto_sync=False)
        confirmed_gw = s_state.active_gameweek or s_state.last_completed_gameweek
        mgr = UserSquadManager(db)
        squad = mgr.get_or_create_user_squad()
        mgr._ensure_valid_draft_from_confirmed_snapshot(squad, confirmed_gw)
    except Exception:
        db.rollback()
    finally:
        db.close()

_repair_corrupted_user_squad_on_startup()

logger = logging.getLogger("fpl_main")
logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="FPL 2026/27 Decision Engine API",
    version="1.0.0"
)

# Enable CORS for development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health", tags=["System"])
def health_check():
    return {
        "status": "healthy",
        "project": settings.PROJECT_NAME,
        "api_version": "1.0.0"
    }

@app.post("/api/v1/ingest", response_model=IngestionResponse, tags=["Data Ingestion"])
def ingest_fpl_data(db: Session = Depends(get_db)):
    """Fetch live data from FPL API and sync to database."""
    if settings.DEMO_MODE:
        raise HTTPException(status_code=400, detail="Live FPL API ingestion is disabled in synthetic demo mode.")
    try:
        from backend.ingestion.season_state import SeasonStateManager
        from backend.services.fpl_history_service import clear_history_cache

        ingestion = FPLDataIngestion()
        synced_counts = ingestion.sync_all(db)
        ssm = SeasonStateManager(db)
        ssm._upsert_sync_component("season_metadata", "HEALTHY", None, success=True)
        ssm._upsert_sync_component("player_data", "HEALTHY", None, success=True)
        db.commit()
        clear_history_cache()
        invalidate_diagnostics_cache()
        return IngestionResponse(status="success", synced=synced_counts)
    except Exception as e:
        db.rollback()
        logger.error(f"Error during FPL ingestion: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/projections/run", response_model=ProjectionRunResponse, tags=["Projections"])
def run_projections(req: ProjectionRunRequest, db: Session = Depends(get_db)):
    """Run expected points projection engine across specified gameweek range."""
    try:
        engine = ProjectionEngine(db)
        updated = engine.run_projections(start_gw=req.start_gw, end_gw=req.end_gw, source=req.source, force=True)
        invalidate_diagnostics_cache()
        return ProjectionRunResponse(
            status="success",
            records_updated=updated,
            start_gw=req.start_gw,
            end_gw=req.end_gw
        )
    except Exception as e:
        logger.error(f"Error running projections: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

_DIAGNOSTICS_CACHE = None
_DIAGNOSTICS_CACHE_GW = None

def invalidate_diagnostics_cache():
    global _DIAGNOSTICS_CACHE, _DIAGNOSTICS_CACHE_GW
    _DIAGNOSTICS_CACHE = None
    _DIAGNOSTICS_CACHE_GW = None

def _resolve_actionable_gw(db: Session, requested_gw: Optional[int] = None, is_backtest: bool = False) -> int:
    """Resolve actionable Gameweek dynamically from SeasonStateManager."""
    from backend.ingestion.season_state import SeasonStateManager
    s_state = SeasonStateManager(db).get_season_state(auto_sync=False)
    actionable = s_state.next_actionable_gameweek
    if requested_gw is None:
        return actionable
    if not is_backtest:
        # If caller passed default 1 or a completed/live GW while season has advanced
        cutoff = s_state.active_gameweek or s_state.last_completed_gameweek
        if requested_gw <= cutoff:
            if requested_gw == 1 and s_state.last_completed_gameweek == 1 and s_state.active_gameweek is None:
                return 2
            return actionable
    return requested_gw

@app.get("/api/v1/projections/diagnostics", tags=["Projections"])
def get_diagnostics(
    target_gw: Optional[int] = Query(None, description="Target Gameweek"),
    position: Optional[str] = Query(None, description="Filter by position"),
    mode: Optional[str] = Query(None, description="Optimization mode"),
    search: Optional[str] = Query(None, description="Optional player web_name filter"),
    sort_by: str = Query("weighted_xp", description="Sort field: weighted_xp, total_xp, xp_per_m, price, xMins"),
    limit: Optional[int] = Query(100, description="Max players to return (omit/null for all matching players)"),
    db: Session = Depends(get_db)
):
    """
    Returns full component breakdown and horizon outlook for every player matching selected optimization mode.
    Uses the canonical ProjectionEngine gameweek-offset convention (gw_offset = max(0, gw - anchor_gw))
    so diagnostics exactly reproduce persisted PlayerProjection records for the same player and gameweek.
    """
    actionable_gw = _resolve_actionable_gw(db, None)
    start_gw = _resolve_actionable_gw(db, target_gw)

    engine = ProjectionEngine(db)

    # Determine horizon GWs based on mode starting at start_gw
    if mode in ["NEXT_GW", "CURRENT_GW_ONLY", "MODE_1"]:
        horizon_gws = [start_gw]
        weights = [1.0]
    elif mode in ["SHORT_TERM", "MODE_2"]:
        horizon_gws = [start_gw + k for k in range(0, 2) if (start_gw + k) <= 38]
        weights = [0.65, 0.35][:len(horizon_gws)]
    elif mode in ["LONG_TERM", "MODE_4"]:
        horizon_gws = [start_gw + k for k in range(0, 7) if (start_gw + k) <= 38]
        weights = [0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05][:len(horizon_gws)]
    elif mode in ["STRONG_XI_DUMP_BENCH"]:
        horizon_gws = [start_gw + k for k in range(0, 4) if (start_gw + k) <= 38]
        weights = [0.70, 0.15, 0.10, 0.05][:len(horizon_gws)]
    elif mode in ["BALANCED_BENCH"]:
        horizon_gws = [start_gw + k for k in range(0, 4) if (start_gw + k) <= 38]
        weights = [0.45, 0.25, 0.15, 0.15][:len(horizon_gws)]
    else:
        horizon_gws = [start_gw + k for k in range(0, 4) if (start_gw + k) <= 38]
        weights = [0.55, 0.20, 0.15, 0.10][:len(horizon_gws)]

    if not horizon_gws:
        horizon_gws = [start_gw]
        weights = [1.0]

    w_sum = sum(weights)
    weights = [round(w / w_sum, 3) for w in weights]

    # Pure read-only GET: never triggers projection refreshes or DB writes.
    # Explicit refreshes occur via POST /api/v1/projections/run or POST /api/v1/season/sync.
    anchor_gw = engine.get_anchor_gameweek(reference_gw=start_gw)

    query = db.query(Player).order_by(Player.total_points.desc(), Player.now_cost.desc())
    if position and isinstance(position, str):
        query = query.filter(Player.element_type == position.upper())
    if search and isinstance(search, str):
        query = query.filter(Player.web_name.ilike(f"%{search.strip()}%"))

    players = query.all()
    teams_map = {t.id: t for t in db.query(Team).all()}

    # Pre-fetch fixtures for horizon_gws
    gw_fixture_maps = {}
    for gw in horizon_gws:
        fixtures = db.query(Fixture).filter(Fixture.event_id == gw).all()
        tf_map = {}
        for f in fixtures:
            if f.team_h_id not in tf_map: tf_map[f.team_h_id] = []
            tf_map[f.team_h_id].append((f, True, teams_map.get(f.team_a_id)))
            if f.team_a_id not in tf_map: tf_map[f.team_a_id] = []
            tf_map[f.team_a_id].append((f, False, teams_map.get(f.team_h_id)))
        gw_fixture_maps[gw] = tf_map

    # Pre-fetch persisted PlayerProjection rows across horizon_gws for fast-path ranking & slicing
    persisted_proj_map: Dict[tuple, Any] = {}
    if players:
        p_ids = [p.id for p in players]
        for pr in (
            db.query(PlayerProjection)
            .filter(
                PlayerProjection.player_id.in_(p_ids),
                PlayerProjection.gameweek_id.in_(horizon_gws),
                PlayerProjection.source == "internal",
            )
            .all()
        ):
            persisted_proj_map[(int(pr.player_id), int(pr.gameweek_id))] = pr

    target_gw_key = target_gw if target_gw in horizon_gws else horizon_gws[0]
    has_full_persisted_coverage = bool(
        players
        and len(persisted_proj_map) >= max(1, int(0.8 * len(players) * len(horizon_gws)))
    )

    if has_full_persisted_coverage:
        # Fast-path: compute horizon weighted_xp & position percentiles directly from persisted PlayerProjection
        # (avoids ~2,800 redundant LightGBM calls per GET request), then compute detailed GW0 breakdown ONLY
        # for the requested `limit` slice!
        pre_entries = []
        pos_groups_fast: Dict[str, List[Dict[str, Any]]] = {}
        for player in players:
            gw_opponents = {}
            gw_xps = {}
            weighted_xp = 0.0
            for idx, gw in enumerate(horizon_gws):
                p_fix = gw_fixture_maps.get(gw, {}).get(player.team_id, [])
                if p_fix:
                    opp_str = " + ".join(
                        f"{(opp.short_name if opp else 'OPP')} ({'H' if is_h else 'A'})"
                        for _, is_h, opp in p_fix
                    )
                else:
                    opp_str = "BYE"
                pr = persisted_proj_map.get((player.id, gw))
                xp_val = round(float(pr.expected_points or 0.0), 2) if pr is not None else 0.0
                gw_opponents[f"gw{idx}_opponent"] = opp_str
                gw_opponents[f"gw{gw}_opponent"] = opp_str
                gw_xps[f"gw{idx}_xp"] = xp_val
                gw_xps[f"gw{gw}_xp"] = xp_val
                weighted_xp += xp_val * weights[idx]

            pr0 = persisted_proj_map.get((player.id, target_gw_key))
            gw0_xp = round(float(pr0.expected_points or 0.0), 2) if pr0 is not None else 0.0
            gw0_xm = round(float(pr0.expected_minutes or 0.0), 1) if pr0 is not None else 0.0
            price = player.now_cost / 10.0
            xp_per_m = round(gw0_xp / max(4.0, price), 2)
            row_stub = {
                "player": player,
                "position": player.element_type,
                "price": price,
                "total_xp": gw0_xp,
                "xMins": gw0_xm,
                "xp_per_m": xp_per_m,
                "weighted_xp": round(weighted_xp, 2),
                "gw_opponents": gw_opponents,
                "gw_xps": gw_xps,
            }
            pre_entries.append(row_stub)
            pos_groups_fast.setdefault(player.element_type, []).append(row_stub)

        for pos, group in pos_groups_fast.items():
            costs = [e["price"] for e in group]
            xps = [e["total_xp"] for e in group]
            vals = [e["xp_per_m"] for e in group]
            n = len(group)
            for e in group:
                e["pos_price_percentile"] = round((sum(1 for c in costs if c <= e["price"]) / max(1, n)) * 100.0, 1)
                e["pos_xp_percentile"] = round((sum(1 for x in xps if x <= e["total_xp"]) / max(1, n)) * 100.0, 1)
                e["pos_value_percentile"] = round((sum(1 for v in vals if v <= e["xp_per_m"]) / max(1, n)) * 100.0, 1)

        if sort_by == "xp_per_m":
            pre_entries.sort(key=lambda x: x["xp_per_m"], reverse=True)
        elif sort_by == "price":
            pre_entries.sort(key=lambda x: x["price"], reverse=True)
        elif sort_by == "xMins":
            pre_entries.sort(key=lambda x: x["xMins"], reverse=True)
        elif sort_by == "total_xp":
            pre_entries.sort(key=lambda x: x["total_xp"], reverse=True)
        else:
            pre_entries.sort(key=lambda x: x["weighted_xp"], reverse=True)

        selected_entries = pre_entries[:limit] if limit is not None else pre_entries
        gw0_offset = engine.resolve_gw_offset(target_gw_key, anchor_gw=anchor_gw)
        fast_report = []
        for stub in selected_entries:
            player = stub["player"]
            p_fix0 = gw_fixture_maps.get(target_gw_key, {}).get(player.team_id, [])
            if p_fix0:
                if len(p_fix0) == 1:
                    f0, is_home0, opp_team0 = p_fix0[0]
                    gw0_bd = engine.calculate_player_xp_breakdown(player, f0, is_home0, opp_team0, gw_offset=gw0_offset)
                else:
                    sub_bds = [
                        engine.calculate_player_xp_breakdown(player, f0, is_home0, opp_team0, gw_offset=gw0_offset)
                        for f0, is_home0, opp_team0 in p_fix0
                    ]
                    gw0_bd = dict(sub_bds[0])
                    gw0_bd["opponent"] = " + ".join(b.get("opponent", "OPP") for b in sub_bds)
                    gw0_bd["xMins"] = round(sum(b.get("xMins", 0.0) for b in sub_bds), 1)
                    gw0_bd["total_xp"] = round(sum(b.get("total_xp", 0.0) for b in sub_bds), 2)
                    gw0_bd["calibrated_xp"] = round(sum(b.get("calibrated_xp", 0.0) for b in sub_bds), 2)
                    gw0_bd["raw_xp"] = round(sum(b.get("raw_xp", 0.0) for b in sub_bds), 2)
                    for comp_k in ("appearance_xp", "goals_xp", "assists_xp", "cs_xp", "defcon_xp", "saves_xp", "bonus_xp", "cards_xp", "gc_penalty_xp"):
                        gw0_bd[comp_k] = round(sum(b.get(comp_k, 0.0) for b in sub_bds), 2)
                    gw0_bd["used_genuine_rolling_xg"] = any(bool(b.get("used_genuine_rolling_xg", False)) for b in sub_bds)
            else:
                gw0_bd = {
                    "opponent": "BYE", "xMins": 0.0,
                    "appearance_xp": 0.0, "goals_xp": 0.0, "assists_xp": 0.0,
                    "cs_xp": 0.0, "defcon_xp": 0.0, "saves_xp": 0.0, "bonus_xp": 0.0, "cards_xp": 0.0,
                    "gc_penalty_xp": 0.0,
                    "calibration_policy": CALIBRATION_POLICY_VERSION,
                    "used_genuine_rolling_xg": False,
                    "total_xp": 0.0, "xp_per_m": 0.0,
                }
            entry = {
                "id": player.id,
                "web_name": player.web_name,
                "position": player.element_type,
                "team_name": player.team.short_name if player.team else "",
                "price": stub["price"],
                "price_str": f"£{stub['price']:.1f}m",
                "status": player.status,
                "chance_of_playing": player.chance_of_playing_next_round,
                "anchor_gw": anchor_gw,
                "horizon_gws": list(horizon_gws),
                "optimization_mode": mode or "CURRENT_GW_PLUS_3",
                "gw_offset": gw0_offset,
                "form_factor": gw0_bd.get("form_factor", 1.0),
                "xMins": stub["xMins"],
                "expected_minutes": stub["xMins"],
                "expected_minutes_baseline": gw0_bd.get("expected_minutes_baseline", stub["xMins"]),
                "expected_minutes_ml": gw0_bd.get("expected_minutes_ml", stub["xMins"]),
                "model_version": gw0_bd.get("model_version", "expected_minutes_v1"),
                "p_start": gw0_bd.get("p_start", 1.0),
                "p_60_plus": gw0_bd.get("p_60_plus", 1.0),
                "p_zero": gw0_bd.get("p_zero", 0.0),
                "used_fallback": gw0_bd.get("used_fallback", False),
                "xg_baseline": gw0_bd.get("xg_baseline", 0.0),
                "xg_ml": gw0_bd.get("xg_ml", 0.0),
                "xg_model_version": gw0_bd.get("xg_model_version", "xg_v1_lgbm"),
                "used_xg_fallback": gw0_bd.get("used_xg_fallback", False),
                "used_genuine_rolling_xg": bool(gw0_bd.get("used_genuine_rolling_xg", False)),
                "xa_baseline": gw0_bd.get("xa_baseline", 0.0),
                "xa_ml": gw0_bd.get("xa_ml", 0.0),
                "xa_model_version": gw0_bd.get("xa_model_version", "xa_v1_lgbm"),
                "used_xa_fallback": gw0_bd.get("used_xa_fallback", False),
                "cs_prob": gw0_bd.get("cs_prob", 0.0),
                "cs_model_version": gw0_bd.get("cs_model_version", "cs_v1_lgbm"),
                "used_cs_fallback": gw0_bd.get("used_cs_fallback", False),
                "defcon_prob": gw0_bd.get("defcon_prob", 0.0),
                "defcon_model_version": gw0_bd.get("defcon_model_version", "defcon_v1_poisson"),
                "opponent": stub["gw_opponents"].get(f"gw{target_gw_key}_opponent", gw0_bd.get("opponent", "BYE")),
                "team_attack_rating": gw0_bd.get("team_attack_rating", 1000.0),
                "team_defence_rating": gw0_bd.get("team_defence_rating", 1000.0),
                "opp_attack_rating": gw0_bd.get("opp_attack_rating", 1000.0),
                "opp_defence_rating": gw0_bd.get("opp_defence_rating", 1000.0),
                "fixture_attack_modifier": gw0_bd.get("fixture_attack_modifier", 1.0),
                "fixture_defence_modifier": gw0_bd.get("fixture_defence_modifier", 1.0),
                "appearance_xp": gw0_bd.get("appearance_xp", 0.0),
                "goals_xp": gw0_bd.get("goals_xp", 0.0),
                "assists_xp": gw0_bd.get("assists_xp", 0.0),
                "cs_xp": gw0_bd.get("cs_xp", 0.0),
                "defcon_xp": gw0_bd.get("defcon_xp", 0.0),
                "saves_xp": gw0_bd.get("saves_xp", 0.0),
                "bonus_xp": gw0_bd.get("bonus_xp", 0.0),
                "cards_xp": gw0_bd.get("cards_xp", 0.0),
                "gc_penalty_xp": gw0_bd.get("gc_penalty_xp", 0.0),
                "raw_xp": gw0_bd.get("raw_xp", stub["total_xp"]),
                "calibrated_xp": stub["total_xp"],
                "calibration_policy": gw0_bd.get("calibration_policy", CALIBRATION_POLICY_VERSION),
                "adjustment": gw0_bd.get("adjustment", 0.0),
                "total_xp": stub["total_xp"],
                "xp_per_m": stub["xp_per_m"],
                "weighted_xp": stub["weighted_xp"],
                "ownership_pct": float(player.selected_by_percent) if player.selected_by_percent else 0.0,
                "xg_match": gw0_bd.get("xg_match", 0.0),
                "xa_match": gw0_bd.get("xa_match", 0.0),
                "pos_price_percentile": stub["pos_price_percentile"],
                "pos_xp_percentile": stub["pos_xp_percentile"],
                "pos_value_percentile": stub["pos_value_percentile"],
                **stub["gw_opponents"],
                **stub["gw_xps"],
            }
            component_sum = round(
                entry["appearance_xp"] + entry["goals_xp"] + entry["assists_xp"] +
                entry["cs_xp"] + entry["defcon_xp"] + entry["saves_xp"] +
                entry["bonus_xp"] + entry["cards_xp"] + entry["gc_penalty_xp"], 2
            )
            entry["arithmetic_valid"] = abs(entry["total_xp"] - max(0.0, component_sum)) < 0.05
            fast_report.append(entry)
        return fast_report

    report = []
    for player in players:
        gw_breakdowns = {}
        gw_opponents = {}
        gw_xps = {}
        weighted_xp = 0.0

        for idx, gw in enumerate(horizon_gws):
            gw_offset = engine.resolve_gw_offset(gw, anchor_gw=anchor_gw)
            p_fix = gw_fixture_maps.get(gw, {}).get(player.team_id, [])
            if p_fix:
                if len(p_fix) == 1:
                    f, is_home, opp_team = p_fix[0]
                    bd = engine.calculate_player_xp_breakdown(player, f, is_home, opp_team, gw_offset=gw_offset)
                else:
                    sub_bds = [
                        engine.calculate_player_xp_breakdown(player, f, is_home, opp_team, gw_offset=gw_offset)
                        for f, is_home, opp_team in p_fix
                    ]
                    bd = dict(sub_bds[0])
                    bd["opponent"] = " + ".join(b.get("opponent", "OPP") for b in sub_bds)
                    bd["xMins"] = round(sum(b.get("xMins", 0.0) for b in sub_bds), 1)
                    bd["total_xp"] = round(sum(b.get("total_xp", 0.0) for b in sub_bds), 2)
                    bd["calibrated_xp"] = round(sum(b.get("calibrated_xp", 0.0) for b in sub_bds), 2)
                    bd["raw_xp"] = round(sum(b.get("raw_xp", 0.0) for b in sub_bds), 2)
                    for comp_k in ("appearance_xp", "goals_xp", "assists_xp", "cs_xp", "defcon_xp", "saves_xp", "bonus_xp", "cards_xp", "gc_penalty_xp"):
                        bd[comp_k] = round(sum(b.get(comp_k, 0.0) for b in sub_bds), 2)
                    bd["used_genuine_rolling_xg"] = any(bool(b.get("used_genuine_rolling_xg", False)) for b in sub_bds)
                    bd["xp_per_m"] = round(bd["total_xp"] / max(4.0, player.now_cost / 10.0), 2)
            else:
                bd = {
                    "web_name": player.web_name, "position": player.element_type,
                    "price": player.now_cost / 10.0, "price_str": f"£{player.now_cost / 10.0:.1f}m",
                    "opponent": "BYE", "is_home": True, "xMins": 0.0,
                    "appearance_xp": 0.0, "goals_xp": 0.0, "assists_xp": 0.0,
                    "cs_xp": 0.0, "defcon_xp": 0.0, "saves_xp": 0.0, "bonus_xp": 0.0, "cards_xp": 0.0,
                    "gc_penalty_xp": 0.0,
                    "calibration_policy": CALIBRATION_POLICY_VERSION,
                    "used_genuine_rolling_xg": False,
                    "total_xp": 0.0, "xp_per_m": 0.0
                }
            gw_breakdowns[gw] = bd
            gw_opponents[f"gw{idx}_opponent"] = bd.get("opponent", "BYE")
            gw_xps[f"gw{idx}_xp"] = bd.get("total_xp", 0.0)
            gw_opponents[f"gw{gw}_opponent"] = bd.get("opponent", "BYE")
            gw_xps[f"gw{gw}_xp"] = bd.get("total_xp", 0.0)
            weighted_xp += bd.get("total_xp", 0.0) * weights[idx]

        target_gw_key = target_gw if target_gw in horizon_gws else horizon_gws[0]
        gw0_bd = gw_breakdowns.get(target_gw_key, {})
        entry = {
            "id": player.id,
            "web_name": player.web_name,
            "position": player.element_type,
            "team_name": player.team.short_name if player.team else "",
            "price": player.now_cost / 10.0,
            "price_str": f"£{player.now_cost / 10.0:.1f}m",
            "status": player.status,
            "chance_of_playing": player.chance_of_playing_next_round,
            "anchor_gw": anchor_gw,
            "horizon_gws": list(horizon_gws),
            "optimization_mode": mode or "CURRENT_GW_PLUS_3",
            "gw_offset": engine.resolve_gw_offset(target_gw_key, anchor_gw=anchor_gw),
            "form_factor": gw0_bd.get("form_factor", 1.0),
            "xMins": gw0_bd.get("xMins", 0.0),
            "expected_minutes": gw0_bd.get("xMins", 0.0),
            "expected_minutes_baseline": gw0_bd.get("expected_minutes_baseline", gw0_bd.get("xMins", 0.0)),
            "expected_minutes_ml": gw0_bd.get("expected_minutes_ml", gw0_bd.get("xMins", 0.0)),
            "model_version": gw0_bd.get("model_version", "expected_minutes_v1"),
            "p_start": gw0_bd.get("p_start", 1.0),
            "p_60_plus": gw0_bd.get("p_60_plus", 1.0),
            "p_zero": gw0_bd.get("p_zero", 0.0),
            "used_fallback": gw0_bd.get("used_fallback", False),
            "xg_baseline": gw0_bd.get("xg_baseline", 0.0),
            "xg_ml": gw0_bd.get("xg_ml", 0.0),
            "xg_model_version": gw0_bd.get("xg_model_version", "xg_v1_lgbm"),
            "used_xg_fallback": gw0_bd.get("used_xg_fallback", False),
            "used_genuine_rolling_xg": bool(gw0_bd.get("used_genuine_rolling_xg", False)),
            "xa_baseline": gw0_bd.get("xa_baseline", 0.0),
            "xa_ml": gw0_bd.get("xa_ml", 0.0),
            "xa_model_version": gw0_bd.get("xa_model_version", "xa_v1_lgbm"),
            "used_xa_fallback": gw0_bd.get("used_xa_fallback", False),
            "cs_prob": gw0_bd.get("cs_prob", 0.0),
            "cs_model_version": gw0_bd.get("cs_model_version", "cs_v1_lgbm"),
            "used_cs_fallback": gw0_bd.get("used_cs_fallback", False),
            "defcon_prob": gw0_bd.get("defcon_prob", 0.0),
            "defcon_model_version": gw0_bd.get("defcon_model_version", "defcon_v1_poisson"),
            "opponent": gw0_bd.get("opponent", "BYE"),
            "team_attack_rating": gw0_bd.get("team_attack_rating", 1000.0),
            "team_defence_rating": gw0_bd.get("team_defence_rating", 1000.0),
            "opp_attack_rating": gw0_bd.get("opp_attack_rating", 1000.0),
            "opp_defence_rating": gw0_bd.get("opp_defence_rating", 1000.0),
            "fixture_attack_modifier": gw0_bd.get("fixture_attack_modifier", 1.0),
            "fixture_defence_modifier": gw0_bd.get("fixture_defence_modifier", 1.0),
            "appearance_xp": gw0_bd.get("appearance_xp", 0.0),
            "goals_xp": gw0_bd.get("goals_xp", 0.0),
            "assists_xp": gw0_bd.get("assists_xp", 0.0),
            "cs_xp": gw0_bd.get("cs_xp", 0.0),
            "defcon_xp": gw0_bd.get("defcon_xp", 0.0),
            "saves_xp": gw0_bd.get("saves_xp", 0.0),
            "bonus_xp": gw0_bd.get("bonus_xp", 0.0),
            "cards_xp": gw0_bd.get("cards_xp", 0.0),
            "gc_penalty_xp": gw0_bd.get("gc_penalty_xp", 0.0),
            "raw_xp": gw0_bd.get("raw_xp", gw0_bd.get("total_xp", 0.0)),
            "calibrated_xp": gw0_bd.get("calibrated_xp", gw0_bd.get("total_xp", 0.0)),
            "calibration_policy": gw0_bd.get("calibration_policy", CALIBRATION_POLICY_VERSION),
            "adjustment": gw0_bd.get("adjustment", 0.0),
            "total_xp": gw0_bd.get("total_xp", 0.0),
            "xp_per_m": gw0_bd.get("xp_per_m", 0.0),
            "weighted_xp": round(weighted_xp, 2),
            "ownership_pct": float(player.selected_by_percent) if player.selected_by_percent else 0.0,
            "xg_match": gw0_bd.get("xg_match", 0.0),
            "xa_match": gw0_bd.get("xa_match", 0.0),
            **gw_opponents,
            **gw_xps
        }

        # Verify strict arithmetic equality for GW0 (including goals-conceded penalty)
        component_sum = round(
            entry["appearance_xp"] + entry["goals_xp"] + entry["assists_xp"] +
            entry["cs_xp"] + entry["defcon_xp"] + entry["saves_xp"] +
            entry["bonus_xp"] + entry["cards_xp"] + entry["gc_penalty_xp"], 2
        )
        entry["arithmetic_valid"] = abs(entry["total_xp"] - max(0.0, component_sum)) < 0.05
        report.append(entry)

    # Compute Position-Relative Percentiles
    pos_groups = {}
    for entry in report:
        pos = entry["position"]
        if pos not in pos_groups: pos_groups[pos] = []
        pos_groups[pos].append(entry)

    for pos, group in pos_groups.items():
        costs = [e["price"] for e in group]
        xps = [e["total_xp"] for e in group]
        vals = [e["xp_per_m"] for e in group]
        n = len(group)
        for e in group:
            e["pos_price_percentile"] = round((sum(1 for c in costs if c <= e["price"]) / max(1, n)) * 100.0, 1)
            e["pos_xp_percentile"] = round((sum(1 for x in xps if x <= e["total_xp"]) / max(1, n)) * 100.0, 1)
            e["pos_value_percentile"] = round((sum(1 for v in vals if v <= e["xp_per_m"]) / max(1, n)) * 100.0, 1)

    if sort_by == "xp_per_m":
        report.sort(key=lambda x: x["xp_per_m"], reverse=True)
    elif sort_by == "price":
        report.sort(key=lambda x: x["price"], reverse=True)
    elif sort_by == "xMins":
        report.sort(key=lambda x: x["xMins"], reverse=True)
    elif sort_by == "total_xp":
        report.sort(key=lambda x: x["total_xp"], reverse=True)
    else:
        report.sort(key=lambda x: x["weighted_xp"], reverse=True)

    if limit is not None:
        return report[:limit]
    return report

@app.get("/api/v1/projections/benchmark", tags=["Projections"])
def get_known_player_benchmark(target_gw: Optional[int] = Query(None), db: Session = Depends(get_db)):
    """
    Sanity check benchmark inspecting relative order of key premium vs budget players.
    Returns genuine ProjectionEngine outputs for matched players present in the database;
    never manufactures values for missing players.
    """
    resolved_gw = _resolve_actionable_gw(db, target_gw)
    benchmark_names = ["Haaland", "Salah", "Saka", "Palmer", "Gabriel", "Raya", "Pickford", "Thiaw"]
    players = db.query(Player).filter(Player.web_name.in_(benchmark_names)).all()

    engine = ProjectionEngine(db)
    anchor_gw = engine.get_anchor_gameweek(reference_gw=resolved_gw)
    gw_offset = engine.resolve_gw_offset(resolved_gw, anchor_gw=anchor_gw)
    fixtures = db.query(Fixture).filter(Fixture.event_id == resolved_gw).all()
    teams_map = {t.id: t for t in db.query(Team).all()}

    team_fixtures: dict = {}
    for f in fixtures:
        team_fixtures.setdefault(f.team_h_id, []).append((f, True, teams_map.get(f.team_a_id)))
        team_fixtures.setdefault(f.team_a_id, []).append((f, False, teams_map.get(f.team_h_id)))

    found_names = set()
    benchmark_rows = []
    for p in players:
        found_names.add(p.web_name)
        p_fix = team_fixtures.get(p.team_id, [])
        if not p_fix:
            benchmark_rows.append({
                "id": p.id,
                "web_name": p.web_name,
                "position": p.element_type,
                "team_name": p.team.short_name if p.team else "",
                "now_cost": p.now_cost,
                "price_str": f"£{p.now_cost / 10.0:.1f}m",
                "opponent": "BLANK",
                "expected_minutes": 0.0,
                "expected_points": 0.0,
                "expected_goals": 0.0,
                "expected_assists": 0.0,
                "clean_sheet_probability": None,
            })
            continue

        sub_bds = [
            engine.calculate_player_xp_breakdown(p, f, is_home, opp_team, gw_offset=gw_offset)
            for f, is_home, opp_team in p_fix
        ]
        opp_str = " + ".join(bd.get("opponent", "OPP") for bd in sub_bds)
        cs_prob = (
            round(float(sub_bds[0].get("cal_cs_prob", sub_bds[0].get("cs_prob"))), 3)
            if (p.element_type in ("GKP", "DEF") and not sub_bds[0].get("used_cs_fallback", False) and engine.cs_predictor.model is not None)
            else None
        )
        benchmark_rows.append({
            "id": p.id,
            "web_name": p.web_name,
            "position": p.element_type,
            "team_name": p.team.short_name if p.team else "",
            "now_cost": p.now_cost,
            "price_str": f"£{p.now_cost / 10.0:.1f}m",
            "opponent": opp_str,
            "expected_minutes": round(sum(float(bd.get("xMins", 0.0)) for bd in sub_bds), 1),
            "expected_points": round(sum(float(bd.get("total_xp", 0.0)) for bd in sub_bds), 2),
            "expected_goals": round(sum(float(bd.get("xg_match", 0.0)) for bd in sub_bds), 3),
            "expected_assists": round(sum(float(bd.get("xa_match", 0.0)) for bd in sub_bds), 3),
            "clean_sheet_probability": cs_prob,
        })

    benchmark_rows.sort(key=lambda r: r["expected_points"], reverse=True)
    missing_names = [n for n in benchmark_names if n not in found_names]
    return {
        "target_gw": resolved_gw,
        "benchmark_count": len(benchmark_rows),
        "requested_names": benchmark_names,
        "missing_names": missing_names,
        "players": benchmark_rows,
    }

@app.get("/api/v1/projections/consensus_audit", tags=["Projections"])
def get_consensus_audit(target_gw: Optional[int] = Query(None), db: Session = Depends(get_db)):
    """
    Diagnostic Only: Compare Model xP and Rank against FPL Ownership & Consensus Rank.
    Does NOT modify production projections or optimizer.
    Evaluates CURRENT_GW_ONLY since consensus audit inspects current actionable gameweek metrics.
    """
    resolved_gw = _resolve_actionable_gw(db, target_gw)
    diag_list = get_diagnostics(
        target_gw=resolved_gw,
        position=None,
        mode="CURRENT_GW_ONLY",
        sort_by="total_xp",
        limit=None,
        db=db,
    )

    audited = []
    # Calculate position-specific Model Ranks and Consensus Ranks for active/available players
    for pos in ["FWD", "MID", "DEF", "GKP"]:
        pos_players = [p for p in diag_list if p["position"] == pos and p.get("xMins", 0.0) > 0.0]

        # Model Rank (sorted by total_xp desc)
        pos_players.sort(key=lambda x: x["total_xp"], reverse=True)
        for i, p in enumerate(pos_players):
            p["model_rank"] = i + 1

        # Consensus Rank (sorted by ownership_pct desc)
        pos_players.sort(key=lambda x: x.get("ownership_pct", 0.0), reverse=True)
        for i, p in enumerate(pos_players):
            p["consensus_rank"] = i + 1
            p["rank_gap"] = p["consensus_rank"] - p["model_rank"] # positive = model ranks higher

            # Classification
            gap = p["rank_gap"]
            if abs(gap) < 5:
                p["classification"] = "A. General Consensus Agreement"
            elif p["web_name"] in ["Awoniyi", "Osula", "Marmoush"]:
                p["classification"] = "C. Expected-Minutes / High Per-90 Extrapolation"
            elif gap < -5:
                p["classification"] = "A. Legitimate Model Differential (Low Model xG vs High Template Ownership)"
            else:
                p["classification"] = "B. High Model Differential / Low Ownership Opportunity"

            audited.append(p)

    return audited

get_projection_diagnostics = get_diagnostics

@app.get("/api/v1/players", tags=["Players"])
def list_players(
    position: Optional[str] = Query(None, description="Filter by position (GKP, DEF, MID, FWD)"),
    min_cost: Optional[int] = Query(None, description="Minimum cost in tenths"),
    max_cost: Optional[int] = Query(None, description="Maximum cost in tenths"),
    target_gw: Optional[int] = Query(None, description="Gameweek to fetch projected points for"),
    limit: Optional[int] = Query(None, description="Optional max players to return; omit for full pool"),
    db: Session = Depends(get_db)
):
    """Get list of players ranked by projected expected points (pure read-only)."""
    resolved_gw = _resolve_actionable_gw(db, target_gw)

    query = db.query(Player)
    if position:
        query = query.filter(Player.element_type == position.upper())
    if min_cost is not None:
        query = query.filter(Player.now_cost >= min_cost)
    if max_cost is not None:
        query = query.filter(Player.now_cost <= max_cost)

    players = query.all()

    # Get persisted projections (both expected_points and expected_minutes) for resolved_gw
    projs = {
        p.player_id: p
        for p in db.query(PlayerProjection).filter(
            PlayerProjection.gameweek_id == resolved_gw,
            PlayerProjection.source == "internal"
        ).all()
    }

    result = []
    for p in players:
        is_unavail = ((p.status or "a").lower() in ("i", "u", "s", "n")) or (
            p.chance_of_playing_next_round is not None and p.chance_of_playing_next_round == 0
        )
        proj = projs.get(p.id)
        xp = 0.0 if is_unavail else (round(proj.expected_points, 2) if proj else 0.0)
        xmins = 0.0 if is_unavail else (round(proj.expected_minutes, 1) if proj else 0.0)
        result.append({
            "id": p.id,
            "web_name": p.web_name,
            "first_name": p.first_name,
            "second_name": p.second_name,
            "element_type": p.element_type,
            "team_id": p.team_id,
            "team_name": p.team.short_name if p.team else "",
            "now_cost": p.now_cost,
            "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
            "status": p.status,
            "chance_of_playing": p.chance_of_playing_next_round,
            "total_points": p.total_points,
            "expected_points_gw": xp,
            "total_xp": xp,
            "xMins": xmins,
            "expected_minutes": xmins,
            "expected_goals": p.expected_goals,
            "expected_assists": p.expected_assists,
            "defensive_contributions": p.defensive_contributions
        })

    # Sort by expected points descending
    result.sort(key=lambda x: x["expected_points_gw"], reverse=True)
    return result[:limit] if limit is not None else result

@app.get("/api/v1/players/explorer", tags=["Players"])
def player_explorer(
    query: Optional[str] = Query(None, description="Search query by name or team"),
    position: Optional[str] = Query(None, description="Filter by position (GKP, DEF, MID, FWD)"),
    target_gw: Optional[int] = Query(None, description="Target GW for projections"),
    limit: Optional[int] = Query(None, description="Optional max players to return; omit for full pool"),
    db: Session = Depends(get_db)
):
    """Player Explorer search endpoint with position filter, team search, and projection metrics (pure read-only)."""
    current_gw = _resolve_actionable_gw(db, target_gw)

    q = db.query(Player)
    if position and position.upper() != "ALL":
        q = q.filter(Player.element_type == position.upper())

    players = q.all()

    horizon_3_gws = [current_gw + k for k in range(3) if (current_gw + k) <= 38]
    all_projs = db.query(PlayerProjection).filter(
        PlayerProjection.gameweek_id.in_(horizon_3_gws),
        PlayerProjection.source == "internal"
    ).all()
    projs_by_pid_gw = {(pr.player_id, pr.gameweek_id): pr for pr in all_projs}
    projs = {pr.player_id: pr for pr in all_projs if pr.gameweek_id == current_gw}

    from backend.services.fixture_display import build_gw_fixture_map
    gw_fx_maps = {gw_id: build_gw_fixture_map(db, gw_id) for gw_id in horizon_3_gws}

    result = []
    search_q = (query or "").strip().lower()

    for p in players:
        team_short = p.team.short_name if p.team else ""
        team_name = p.team.name if p.team else ""
        full_name = f"{p.first_name or ''} {p.second_name or ''}".strip()

        if search_q:
            matches = (
                search_q in p.web_name.lower() or
                search_q in full_name.lower() or
                search_q in team_short.lower() or
                search_q in team_name.lower()
            )
            if not matches:
                continue

        is_unavail = ((p.status or "a").lower() in ("i", "u", "s", "n")) or (
            p.chance_of_playing_next_round is not None and p.chance_of_playing_next_round == 0
        )
        proj = projs.get(p.id)
        xp = 0.0 if is_unavail else (round(proj.expected_points, 2) if proj else 0.0)
        xmins = 0.0 if is_unavail else (round(proj.expected_minutes, 1) if proj else 0.0)

        next_3_fixtures = []
        for gw_id in horizon_3_gws:
            has_gw_fxs, by_team = gw_fx_maps.get(gw_id, (False, {}))
            club_fxs = by_team.get(p.team_id, []) if p.team_id is not None else []
            gw_proj = projs_by_pid_gw.get((p.id, gw_id))
            gw_xp_val = 0.0 if (is_unavail or not club_fxs) else (round(gw_proj.expected_points, 2) if gw_proj else 0.0)
            if not has_gw_fxs:
                next_3_fixtures.append({
                    "gw": gw_id,
                    "status": "UNAVAILABLE",
                    "is_blank": False,
                    "is_double": False,
                    "display": "TBD",
                    "opponent": "TBD",
                    "difficulty": None,
                    "gw_xp": None,
                    "fixtures": [],
                })
            elif not club_fxs:
                next_3_fixtures.append({
                    "gw": gw_id,
                    "status": "BLANK",
                    "is_blank": True,
                    "is_double": False,
                    "display": f"BLANK · GW{gw_id}",
                    "opponent": "BLANK",
                    "difficulty": None,
                    "gw_xp": 0.0,
                    "fixtures": [],
                })
            elif len(club_fxs) == 1:
                fx = club_fxs[0]
                next_3_fixtures.append({
                    "gw": gw_id,
                    "status": "SCHEDULED",
                    "is_blank": False,
                    "is_double": False,
                    "display": fx["display"],
                    "opponent": fx["opponent"],
                    "is_home": fx["is_home"],
                    "difficulty": fx["difficulty"],
                    "gw_xp": gw_xp_val,
                    "fixtures": [fx],
                })
            else:
                opp_label = " + ".join(fx["opponent"] for fx in club_fxs)
                next_3_fixtures.append({
                    "gw": gw_id,
                    "status": "DOUBLE",
                    "is_blank": False,
                    "is_double": True,
                    "display": f"{team_short} vs " + " + ".join(f"{fx['opponent_short']} · {'H' if fx['is_home'] else 'A'}" for fx in club_fxs),
                    "opponent": opp_label,
                    "is_home": None,
                    "difficulty": None,
                    "gw_xp": gw_xp_val,
                    "fixtures": club_fxs,
                })

        result.append({
            "id": p.id,
            "web_name": p.web_name,
            "first_name": p.first_name,
            "second_name": p.second_name,
            "position": p.element_type,
            "element_type": p.element_type,
            "team_id": p.team_id,
            "team_name": team_short,
            "team_full_name": team_name,
            "now_cost": p.now_cost,
            "price_str": f"£{p.now_cost / 10.0:.1f}m",
            "total_xp": xp,
            "expected_points_gw": xp,
            "xMins": xmins,
            "expected_minutes": xmins,
            "total_points": p.total_points,
            "event_points": p.event_points,
            "expected_goals": round(p.expected_goals or 0.0, 2),
            "expected_assists": round(p.expected_assists or 0.0, 2),
            "defensive_contributions": p.defensive_contributions or 0,
            "status": p.status,
            "chance_of_playing": p.chance_of_playing_next_round,
            "next_3_fixtures": next_3_fixtures,
        })

    result.sort(key=lambda x: x["total_xp"], reverse=True)
    return result[:limit] if limit is not None else result

@app.get("/api/v1/players/leaders", tags=["Players"])
def current_gw_leaders(
    limit: int = Query(10, description="Top N players to return"),
    db: Session = Depends(get_db)
):
    """
    Returns Current Gameweek Leaders ranked exclusively by ACTUAL current-GW points (event_points).
    Never substitutes season total_points when event_points is 0 or unavailable.
    """
    from sqlalchemy import case
    from backend.ingestion.current_state import CurrentGameStateManager
    current_gw = CurrentGameStateManager(db).get_current_gameweek()

    nulls_last = case((Player.event_points.is_(None), 1), else_=0)
    players = (
        db.query(Player)
        .order_by(nulls_last.asc(), Player.event_points.desc(), Player.total_points.desc())
        .limit(limit)
        .all()
    )
    has_gw_points_data = any(p.event_points is not None for p in players)
    has_nonzero_gw_points = any((p.event_points or 0) > 0 for p in players)

    leaders = []
    for idx, p in enumerate(players, start=1):
        ep = p.event_points
        leaders.append({
            "rank": idx,
            "id": p.id,
            "web_name": p.web_name,
            "position": p.element_type,
            "team_name": p.team.short_name if p.team else "",
            "now_cost_str": f"£{p.now_cost / 10.0:.1f}m",
            "actual_gw_points": int(ep) if ep is not None else None,
            "gw_points_status": "AVAILABLE" if ep is not None else "UNAVAILABLE",
            "total_points": p.total_points,
            "minutes": p.minutes,
            "goals_scored": p.goals_scored,
            "assists": p.assists,
            "clean_sheets": p.clean_sheets,
            "bonus": p.bonus,
            "defensive_contributions": p.defensive_contributions or 0
        })

    return {
        "current_gw": current_gw,
        "is_available": has_gw_points_data,
        "has_nonzero_gw_points": has_nonzero_gw_points,
        "leaders": leaders
    }

@app.get("/api/v1/players/{player_id}/detail", tags=["Players"])
def get_player_detail(
    player_id: int,
    db: Session = Depends(get_db)
):
    """
    Returns complete FPL player profile with explicit separation between:
    - observed_season_stats & genuine per-GW historical_points (no hardcoded GW1)
    - model_projections (fixture-specific next-GW xP, xMins, xG, xA, deployed CS probability, DEFCON)
    - upcoming_fixtures across the exact 4-GW upcoming window (with explicit blank-GW handling)
    """
    import json as _json
    from backend.ingestion.season_state import SeasonStateManager
    from backend.models import GameweekTeamSnapshot
    from backend.services.fpl_history_service import FPLHistoryService

    season_state = SeasonStateManager(db).get_season_state(auto_sync=False)
    current_gw = season_state.next_actionable_gameweek
    confirmed_gw = season_state.active_gameweek or season_state.last_completed_gameweek

    player = db.query(Player).filter(Player.id == player_id).first()
    if not player:
        raise HTTPException(status_code=404, detail=f"Player ID {player_id} not found.")

    engine = ProjectionEngine(db)
    horizon_end_gw = min(38, current_gw + 3)

    is_unavail = ((player.status or "a").lower() in ("i", "u", "s", "n")) or (
        player.chance_of_playing_next_round is not None and player.chance_of_playing_next_round == 0
    )

    team_short = player.team.short_name if player.team else ""
    team_name = player.team.name if player.team else ""
    full_name = f"{player.first_name or ''} {player.second_name or ''}".strip()

    # Exact 4-GW upcoming horizon [current_gw .. min(38, current_gw + 3)] with explicit blank-GW handling
    target_gws = list(range(current_gw, horizon_end_gw + 1))
    fixtures_in_window = db.query(Fixture).filter(
        (Fixture.team_h_id == player.team_id) | (Fixture.team_a_id == player.team_id),
        Fixture.event_id >= current_gw,
        Fixture.event_id <= horizon_end_gw,
    ).order_by(Fixture.event_id.asc(), Fixture.id.asc()).all()

    fixtures_by_gw: dict = {}
    for f in fixtures_in_window:
        fixtures_by_gw.setdefault(f.event_id, []).append(f)

    teams_objs = {t.id: t for t in db.query(Team).all()}
    teams_map = {tid: t.short_name for tid, t in teams_objs.items()}

    projs_map = {
        p.gameweek_id: p
        for p in db.query(PlayerProjection).filter(
            PlayerProjection.player_id == player_id,
            PlayerProjection.source == "internal"
        ).all()
    }

    anchor_gw_for_window = engine.get_anchor_gameweek(reference_gw=current_gw)
    upcoming_fixtures = []
    upcoming_gw_outlook = []
    for gw_num in target_gws:
        gw_fxs = fixtures_by_gw.get(gw_num, [])
        proj = projs_map.get(gw_num)
        if not gw_fxs:
            blank_entry = {
                "gw": gw_num,
                "club_short": team_short,
                "opponent_short": None,
                "opponent": "BLANK",
                "display": f"BLANK · GW{gw_num}",
                "is_home": None,
                "is_blank": True,
                "is_double": False,
                "difficulty": None,
                "projected_xp": 0.0,
                "gw_total_xp": 0.0,
                "expected_minutes": 0.0,
                "fixture_xp_mode": "BLANK_GW",
            }
            upcoming_fixtures.append(blank_entry)
            upcoming_gw_outlook.append({
                "gw": gw_num,
                "is_blank": True,
                "is_double": False,
                "gw_total_xp": 0.0,
                "gw_expected_minutes": 0.0,
                "fixture_xp_mode": "BLANK_GW",
                "fixtures": [],
            })
            continue

        gw_xp = 0.0 if is_unavail else (round(proj.expected_points, 2) if proj else 0.0)
        gw_xmins = 0.0 if is_unavail else (round(proj.expected_minutes, 1) if proj else 0.0)
        is_double = len(gw_fxs) > 1

        if not is_double:
            f = gw_fxs[0]
            is_home = (f.team_h_id == player.team_id)
            opp_id = f.team_a_id if is_home else f.team_h_id
            opp_short = teams_map.get(opp_id, "")
            diff = f.team_h_difficulty if is_home else f.team_a_difficulty
            fx_entry = {
                "gw": f.event_id,
                "club_short": team_short,
                "opponent_short": opp_short,
                "opponent": f"{opp_short} ({'H' if is_home else 'A'})",
                "display": f"{team_short} vs {opp_short} · {'H' if is_home else 'A'}",
                "is_home": is_home,
                "is_blank": False,
                "is_double": False,
                "difficulty": diff,
                "projected_xp": gw_xp,
                "gw_total_xp": gw_xp,
                "expected_minutes": gw_xmins,
                "fixture_xp_mode": "PER_FIXTURE_MODEL",
            }
            upcoming_fixtures.append(fx_entry)
            upcoming_gw_outlook.append({
                "gw": gw_num,
                "is_blank": False,
                "is_double": False,
                "gw_total_xp": gw_xp,
                "gw_expected_minutes": gw_xmins,
                "fixture_xp_mode": "PER_FIXTURE_MODEL",
                "fixtures": [fx_entry],
            })
        else:
            # Double Gameweek: compute genuine per-fixture model expectations using the exact
            # same ProjectionEngine.calculate_player_xp_breakdown() used by run_projections().
            # Never equally divide or fabricate per-fixture values if inconsistent with gw_xp.
            gw_offset_i = engine.resolve_gw_offset(gw_num, anchor_gw=anchor_gw_for_window)
            fx_breakdowns = []
            for f in gw_fxs:
                is_home = (f.team_h_id == player.team_id)
                opp_id = f.team_a_id if is_home else f.team_h_id
                opp_team = teams_objs.get(opp_id)
                opp_short = teams_map.get(opp_id, "")
                diff = f.team_h_difficulty if is_home else f.team_a_difficulty
                if is_unavail:
                    fx_xp = 0.0
                    fx_mins = 0.0
                else:
                    bd = engine.calculate_player_xp_breakdown(player, f, is_home, opp_team, gw_offset=gw_offset_i)
                    fx_xp = round(float(bd.get("total_xp", 0.0)), 2)
                    fx_mins = round(float(bd.get("xMins", 0.0)), 1)
                fx_breakdowns.append((f, is_home, opp_short, diff, fx_xp, fx_mins))

            sum_fx_xp = round(sum(item[4] for item in fx_breakdowns), 2)
            per_fixture_consistent = (proj is None) or is_unavail or (abs(sum_fx_xp - gw_xp) <= 0.15)
            fx_mode = "PER_FIXTURE_MODEL" if per_fixture_consistent else "GW_LEVEL_ONLY"

            dgw_fixture_entries = []
            for f, is_home, opp_short, diff, fx_xp, fx_mins in fx_breakdowns:
                fx_entry = {
                    "gw": f.event_id,
                    "club_short": team_short,
                    "opponent_short": opp_short,
                    "opponent": f"{opp_short} ({'H' if is_home else 'A'})",
                    "display": f"{team_short} vs {opp_short} · {'H' if is_home else 'A'}",
                    "is_home": is_home,
                    "is_blank": False,
                    "is_double": True,
                    "difficulty": diff,
                    "projected_xp": fx_xp if per_fixture_consistent else None,
                    "gw_total_xp": gw_xp,
                    "expected_minutes": fx_mins if per_fixture_consistent else None,
                    "fixture_xp_mode": fx_mode,
                }
                upcoming_fixtures.append(fx_entry)
                dgw_fixture_entries.append(fx_entry)

            upcoming_gw_outlook.append({
                "gw": gw_num,
                "is_blank": False,
                "is_double": True,
                "gw_total_xp": gw_xp,
                "gw_expected_minutes": gw_xmins,
                "fixture_xp_mode": fx_mode,
                "fixtures": dgw_fixture_entries,
            })

    next_proj = projs_map.get(current_gw)
    next_xp = 0.0 if is_unavail else (round(next_proj.expected_points, 2) if next_proj else 0.0)
    next_xmins = 0.0 if is_unavail else (round(next_proj.expected_minutes, 1) if next_proj else 0.0)

    # Compute fixture-specific next-GW model breakdown (for real CS prob, model xG/xA, DEFCON xP)
    next_gw_fxs = fixtures_by_gw.get(current_gw, [])
    next_xg_model: Optional[float] = 0.0 if is_unavail else None
    next_xa_model: Optional[float] = 0.0 if is_unavail else None
    next_defcon_xp: Optional[float] = 0.0 if is_unavail else None
    cs_prob: Optional[float] = None
    cs_exp: Optional[str] = None

    if player.element_type not in ("GKP", "DEF"):
        cs_status = "NOT_APPLICABLE"
    elif is_unavail:
        cs_status = "UNAVAILABLE_PLAYER"
    elif not next_gw_fxs:
        cs_status = "UNAVAILABLE_BLANK_GW"
    else:
        cs_status = "UNAVAILABLE_MODEL"

    if not is_unavail and next_gw_fxs:
        anchor_gw = engine.get_anchor_gameweek(reference_gw=current_gw)
        gw_offset = engine.resolve_gw_offset(current_gw, anchor_gw=anchor_gw)
        bds = []
        for f in next_gw_fxs:
            is_home = (f.team_h_id == player.team_id)
            opp_team = teams_objs.get(f.team_a_id if is_home else f.team_h_id)
            bds.append(engine.calculate_player_xp_breakdown(player, f, is_home, opp_team, gw_offset=gw_offset))
        next_xg_model = round(sum(float(b.get("xg_match", 0.0)) for b in bds), 3)
        next_xa_model = round(sum(float(b.get("xa_match", 0.0)) for b in bds), 3)
        next_defcon_xp = round(sum(float(b.get("defcon_xp", 0.0)) for b in bds), 2)

        if player.element_type in ("GKP", "DEF"):
            if engine.cs_predictor.model is not None and not any(b.get("used_cs_fallback", False) for b in bds):
                # Combined probability of at least one clean sheet across fixtures in GW (exact single-fixture prob when len==1)
                no_cs_prod = 1.0
                for b in bds:
                    p_cs = float(b.get("cal_cs_prob", b.get("cs_prob", 0.0)))
                    no_cs_prod *= max(0.0, 1.0 - p_cs)
                cs_prob = round(min(1.0, max(0.0, 1.0 - no_cs_prod)), 3)
                cs_status = "AVAILABLE"
                cs_exp = f"{round(cs_prob * 100)}%"
            else:
                cs_prob = None
                cs_status = "UNAVAILABLE_MODEL"
                cs_exp = None
    elif not is_unavail and not next_gw_fxs:
        next_xg_model = 0.0
        next_xa_model = 0.0
        next_defcon_xp = 0.0

    # Genuine recent historical GW records (pure read-only: warm cache -> persisted player_fixture_actuals -> snapshots)
    historical_points = []
    hist_svc = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
    summary_data = hist_svc.fetch_element_summary(player_id)
    if summary_data and summary_data.get("history"):
        valid_rows = [
            r for r in summary_data["history"]
            if r.get("round") is not None and (not confirmed_gw or int(r["round"]) <= int(confirmed_gw))
        ]
        valid_rows.sort(key=lambda r: (int(r["round"]), int(r.get("fixture") or 0)), reverse=True)
        for r in valid_rows[:5]:
            opp_id = r.get("opponent_team")
            opp_short = teams_map.get(int(opp_id)) if opp_id is not None else None
            was_home = r.get("was_home")
            opp_label = (
                f"{opp_short} ({'H' if was_home else 'A'})"
                if (opp_short and was_home is not None)
                else opp_short
            )
            historical_points.append({
                "gw": int(r["round"]),
                "actual_points": int(r["total_points"]) if r.get("total_points") is not None else None,
                "minutes": int(r["minutes"]) if r.get("minutes") is not None else None,
                "goals": int(r["goals_scored"]) if r.get("goals_scored") is not None else None,
                "assists": int(r["assists"]) if r.get("assists") is not None else None,
                "clean_sheet": int(r["clean_sheets"]) if r.get("clean_sheets") is not None else None,
                "bonus": int(r["bonus"]) if r.get("bonus") is not None else None,
                "opponent": opp_label,
                "was_home": bool(was_home) if was_home is not None else None,
                "source": "ELEMENT_SUMMARY",
            })

    if not historical_points and confirmed_gw and int(confirmed_gw) >= 1:
        from backend.models import PlayerFixtureActual
        actual_rows = (
            db.query(PlayerFixtureActual)
            .filter(
                PlayerFixtureActual.player_id == player_id,
                PlayerFixtureActual.gameweek_id <= int(confirmed_gw),
            )
            .order_by(PlayerFixtureActual.gameweek_id.desc(), PlayerFixtureActual.fixture_id.desc())
            .limit(5)
            .all()
        )
        for r in actual_rows:
            opp_short = teams_map.get(int(r.opponent_team_id)) if r.opponent_team_id is not None else None
            was_home = r.is_home
            opp_label = (
                f"{opp_short} ({'H' if was_home else 'A'})"
                if (opp_short and was_home is not None)
                else opp_short
            )
            historical_points.append({
                "gw": int(r.gameweek_id),
                "actual_points": int(r.total_points) if r.total_points is not None else None,
                "minutes": int(r.minutes) if r.minutes is not None else None,
                "goals": int(r.goals_scored) if r.goals_scored is not None else None,
                "assists": int(r.assists) if r.assists is not None else None,
                "clean_sheet": int(r.clean_sheets) if r.clean_sheets is not None else None,
                "bonus": int(r.bonus) if r.bonus is not None else None,
                "opponent": opp_label,
                "was_home": bool(was_home) if was_home is not None else None,
                "source": "PLAYER_FIXTURE_ACTUALS",
            })

    if not historical_points and confirmed_gw and int(confirmed_gw) >= 1:
        # Check persisted per-GW snapshots for genuine per-GW actual points for this player
        snaps = (
            db.query(GameweekTeamSnapshot)
            .filter(GameweekTeamSnapshot.gameweek_id <= int(confirmed_gw))
            .order_by(GameweekTeamSnapshot.gameweek_id.desc(), GameweekTeamSnapshot.id.desc())
            .all()
        )
        seen_gws = set()
        for snap in snaps:
            if snap.gameweek_id in seen_gws or not snap.picks_json:
                continue
            try:
                picks_data = _json.loads(snap.picks_json)
            except Exception:
                continue
            for pk in picks_data:
                if isinstance(pk, dict) and int(pk.get("id", -1)) == int(player.id) and pk.get("actual_pts") is not None:
                    seen_gws.add(snap.gameweek_id)
                    raw_mins = pk.get("live_minutes") if pk.get("live_minutes") is not None else pk.get("minutes")
                    safe_gw_mins = int(raw_mins) if (raw_mins is not None and 0 <= int(raw_mins) <= 180) else None
                    historical_points.append({
                        "gw": int(snap.gameweek_id),
                        "actual_points": int(pk["actual_pts"]),
                        "minutes": safe_gw_mins,
                        "goals": int(pk["goals_scored"]) if (safe_gw_mins is not None and pk.get("goals_scored") is not None) else None,
                        "assists": int(pk["assists"]) if (safe_gw_mins is not None and pk.get("assists") is not None) else None,
                        "clean_sheet": int(pk["clean_sheets"]) if (safe_gw_mins is not None and pk.get("clean_sheets") is not None) else None,
                        "bonus": int(pk["bonus"]) if (safe_gw_mins is not None and pk.get("bonus") is not None) else None,
                        "source": "SNAPSHOT_HISTORY",
                    })
                    break
            if len(historical_points) >= 5:
                break

    if not historical_points and confirmed_gw and int(confirmed_gw) >= 1 and player.event_points is not None:
        historical_points.append({
            "gw": int(confirmed_gw),
            "actual_points": int(player.event_points),
            "minutes": None,
            "goals": None,
            "assists": None,
            "clean_sheet": None,
            "bonus": None,
            "source": "LATEST_GW_EVENT_POINTS",
        })

    observed_season_stats = {
        "season_total_points": int(player.total_points) if player.total_points is not None else None,
        "latest_gw": int(confirmed_gw) if confirmed_gw else None,
        "latest_gw_points": int(player.event_points) if player.event_points is not None else None,
        "minutes": int(player.minutes) if player.minutes is not None else None,
        "goals_scored": int(player.goals_scored) if player.goals_scored is not None else None,
        "assists": int(player.assists) if player.assists is not None else None,
        "clean_sheets": int(player.clean_sheets) if player.clean_sheets is not None else None,
        "bonus": int(player.bonus) if player.bonus is not None else None,
        "expected_goals": round(float(player.expected_goals), 2) if player.expected_goals is not None else None,
        "expected_assists": round(float(player.expected_assists), 2) if player.expected_assists is not None else None,
        "defensive_contributions": int(player.defensive_contributions) if player.defensive_contributions is not None else None,
        "form": player.form,
    }

    model_projections = {
        "target_gw": int(current_gw),
        "expected_points": next_xp,
        "expected_minutes": next_xmins,
        "expected_goals": next_xg_model,
        "expected_assists": next_xa_model,
        "clean_sheet_probability": cs_prob,
        "clean_sheet_status": cs_status,
        "defcon_expected_points": next_defcon_xp,
        "model_version": settings.MODEL_VERSION,
    }

    return {
        "id": player.id,
        "web_name": player.web_name,
        "full_name": full_name,
        "position": player.element_type,
        "team_name": team_short,
        "team_full_name": team_name,
        "now_cost": player.now_cost,
        "price_str": f"£{player.now_cost / 10.0:.1f}m",
        "status": player.status,
        "chance_of_playing": player.chance_of_playing_next_round,
        "news": player.news,
        "selected_by_percent": player.selected_by_percent,
        "total_points": player.total_points,
        "event_points": player.event_points,
        "form": player.form,
        "next_gw_xp": next_xp,
        "next_gw_xmins": next_xmins,
        "expected_goals": round(player.expected_goals or 0.0, 2),
        "expected_assists": round(player.expected_assists or 0.0, 2),
        "clean_sheet_expectation": cs_exp,
        "clean_sheet_probability": cs_prob,
        "clean_sheet_status": cs_status,
        "defensive_contributions": player.defensive_contributions or 0,
        "observed_season_stats": observed_season_stats,
        "model_projections": model_projections,
        "upcoming_fixtures": upcoming_fixtures,
        "upcoming_gw_outlook": upcoming_gw_outlook,
        "historical_points": historical_points
    }

@app.post("/api/v1/optimize/squad", response_model=OptimizationResponse, tags=["Optimization"])
def optimize_squad(req: OptimizationRequest, db: Session = Depends(get_db)):
    """Run synchronous MILP squad optimization for specified optimization mode."""
    try:
        current_gw = _resolve_actionable_gw(db, req.current_gw, is_backtest=req.is_backtest)
        max_gw = min(38, current_gw + 6)
        proj_engine = ProjectionEngine(db)
        proj_engine.run_projections(start_gw=current_gw, end_gw=max_gw, source=req.projection_source)

        optimizer = SquadOptimizer(db)
        res = optimizer.solve_squad_selection(
            mode=req.mode,
            current_gw=current_gw,
            total_budget=req.total_budget,
            max_players_per_team=req.max_players_per_team,
            projection_source=req.projection_source,
            weights=req.weights,
            banned_player_ids=req.banned_player_ids,
            locked_player_ids=req.locked_player_ids
        )
        return res
    except Exception as e:
        logger.error(f"Error optimizing squad: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/optimize/debug", tags=["Optimization"])
def explain_optimization_get(
    mode: str = "NEXT_GW",
    current_gw: Optional[int] = None,
    total_budget: int = Query(
        default=settings.TOTAL_BUDGET,
        ge=950,
        le=1050,
        description="Squad budget ceiling in integer tenths (£95.0m–£105.0m; £100.0m = 1000)",
    ),
    projection_source: str = "internal",
    db: Session = Depends(get_db)
):
    """Return forensic explanation and debug audit report for an optimizer run (pure read-only)."""
    try:
        resolved_gw = _resolve_actionable_gw(db, current_gw)
        optimizer = SquadOptimizer(db)
        return optimizer.explain_optimization(
            mode=mode,
            current_gw=resolved_gw,
            total_budget=total_budget,
            projection_source=projection_source
        )
    except Exception as e:
        logger.error(f"Error in optimization debug: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

from backend.optimizer.progress_manager import progress_manager, OPTIMIZATION_STAGES
import threading

def _run_background_optimization(job_id: str, req: OptimizationRequest):
    """Background worker for asynchronous optimization progress tracking."""
    db_gen = get_db()
    db = next(db_gen)
    try:
        progress_manager.update_stage(job_id, 0, "Loading FPL Data")
        current_gw = _resolve_actionable_gw(db, req.current_gw, is_backtest=req.is_backtest)
        max_gw = min(38, current_gw + 6)

        progress_manager.update_stage(job_id, 1, "Loading Model Artifacts")
        proj_engine = ProjectionEngine(db)

        progress_manager.update_stage(job_id, 2, "Generating Fixture-Aware Projections")
        proj_engine.run_projections(start_gw=current_gw, end_gw=max_gw, source=req.projection_source)

        progress_manager.update_stage(job_id, 3, "Calculating Expected Points (xP)")
        optimizer = SquadOptimizer(db)

        progress_manager.update_stage(job_id, 4, "Building MILP Optimizer Constraints")
        progress_manager.update_stage(job_id, 5, "Solving 15-Man Squad Optimization")

        res = optimizer.solve_squad_selection(
            mode=req.mode,
            current_gw=current_gw,
            total_budget=req.total_budget,
            max_players_per_team=req.max_players_per_team,
            projection_source=req.projection_source,
            weights=req.weights,
            banned_player_ids=req.banned_player_ids,
            locked_player_ids=req.locked_player_ids
        )

        progress_manager.update_stage(job_id, 6, "Selecting Starting XI")
        progress_manager.update_stage(job_id, 7, "Selecting Captain and Vice-Captain")
        progress_manager.update_stage(job_id, 8, "Computing Position Value Diagnostics")
        progress_manager.complete_job(job_id, res)
    except Exception as e:
        logger.error(f"Background optimization failed for job {job_id}: {e}", exc_info=True)
        progress_manager.fail_job(job_id, str(e))
    finally:
        db.close()

@app.post("/api/v1/optimize/job", tags=["Optimization"])
def start_optimization_job(req: OptimizationRequest):
    """Start asynchronous optimization job with stage-by-stage progress tracking."""
    job_id = progress_manager.create_job(req.mode)
    t = threading.Thread(target=_run_background_optimization, args=(job_id, req), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "RUNNING", "message": "Optimization job started."}

@app.get("/api/v1/optimize/status/{job_id}", tags=["Optimization"])
def get_optimization_status(job_id: str):
    """Get real-time stage progress status for an optimization job."""
    status = progress_manager.get_status(job_id)
    if not status:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    return status

@app.get("/api/v1/optimize/result/{job_id}", tags=["Optimization"])
def get_optimization_result(job_id: str):
    """Get final completed optimization result for a job."""
    res = progress_manager.get_result(job_id)
    if not res:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    return res

@app.post("/api/v1/optimize/compare_modes", tags=["Optimization"])
def compare_optimization_modes(req: OptimizationRequest, db: Session = Depends(get_db)):
    """
    Side-by-side mode comparison evaluating all 5 active UI optimization strategies
    (or an explicitly supplied `modes` list) against EXACTLY THE SAME projection snapshot.
    """
    from backend.optimizer.squad_optimizer import ACTIVE_UI_STRATEGIES

    if req.modes and len(req.modes) > 0:
        modes = list(req.modes)
    else:
        modes = list(ACTIVE_UI_STRATEGIES)

    # 1. Freeze projection snapshot once
    current_gw = _resolve_actionable_gw(db, req.current_gw, is_backtest=req.is_backtest)
    max_gw = min(38, current_gw + 6)
    proj_engine = ProjectionEngine(db)
    proj_engine.run_projections(start_gw=current_gw, end_gw=max_gw, source=req.projection_source)

    optimizer = SquadOptimizer(db)
    comparison_results = []

    for m in modes:
        t0 = time.time()
        res = optimizer.solve_squad_selection(
            mode=m,
            current_gw=current_gw,
            total_budget=req.total_budget,
            max_players_per_team=req.max_players_per_team,
            projection_source=req.projection_source
        )
        runtime = round(time.time() - t0, 3)

        s11 = [p["web_name"] for p in res["starting_11"]]
        bench = [p["web_name"] for p in res["bench"]]
        c_name = res["captain"]["web_name"] if res.get("captain") else "N/A"

        comparison_results.append({
            "mode": m,
            "total_cost_str": res["total_cost_str"],
            "bank_str": res["bank_str"],
            "current_gw_starting_xi_xp": res["current_gw_starting_xi_xp"],
            "total_current_gw_xp": res["total_current_gw_xp"],
            "weighted_horizon_xp": res["weighted_horizon_xp"],
            "starting_11_names": s11,
            "bench_names": bench,
            "captain_name": c_name,
            "solver_runtime_seconds": runtime
        })

    return {
        "modes_compared": len(comparison_results),
        "comparison": comparison_results
    }

@app.get("/api/v1/season/state", tags=["Gameweek State"])
def get_season_state(
    force_refresh: bool = Query(False, description="Deprecated on GET (ignored); use POST /api/v1/season/sync for syncs"),
    db: Session = Depends(get_db)
):
    """
    Phase 3O.0 / 4A — Single Authoritative FPL Season State Endpoint (pure read-only).
    Returns dynamic current Gameweek progression, active status, deadline, and data freshness
    without triggering automatic FPL syncs, projection refreshes, or database writes.
    """
    try:
        from backend.ingestion.season_state import SeasonStateManager
        if force_refresh:
            logger.warning("Ignoring deprecated force_refresh=True on GET /api/v1/season/state; use POST /api/v1/season/sync.")
        state = SeasonStateManager(db).get_season_state(auto_sync=False, force_refresh=False)
        return state.to_dict()
    except Exception as e:
        logger.error(f"Error resolving season state: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/season/sync", tags=["Gameweek State"])
def manual_season_sync(
    fpl_entry_id: Optional[int] = Query(None, description="Optional verified FPL Entry ID"),
    db: Session = Depends(get_db)
):
    """
    Phase 3O.S — Manual full sync trigger.
    Refreshes bootstrap-static, fixtures, manager history/snapshots, confirmed squad, and projections.
    """
    try:
        from backend.ingestion.season_state import SeasonStateManager
        mgr = SeasonStateManager(db)
        if settings.DEMO_MODE:
            updated_state = mgr.get_season_state(auto_sync=False).to_dict()
            updated_state["sync_result"] = {
                "success": True,
                "skipped": True,
                "demo_mode": True,
                "message": "Live FPL API sync is disabled in offline demo mode.",
            }
            return updated_state

        sync_res = mgr.sync_fpl_data_if_stale(force_refresh=True, entry_id=fpl_entry_id)
        proj_count = int((sync_res.get("results") or {}).get("projections", 0) or 0)
        invalidate_diagnostics_cache()

        updated_state = mgr.get_season_state(auto_sync=False).to_dict()
        updated_state["sync_result"] = sync_res
        updated_state["projections_refreshed"] = proj_count
        return updated_state
    except Exception as e:
        logger.error(f"Error in manual season sync: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/state/status", tags=["Gameweek State"])
def get_current_state_status(
    force_refresh: bool = Query(False, description="Deprecated on GET (ignored); use POST /api/v1/state/refresh"),
    db: Session = Depends(get_db)
):
    """Returns current active gameweek state, snapshot metadata, and data quality status (pure read-only)."""
    from backend.ingestion.current_state import CurrentGameStateManager
    from backend.ingestion.season_state import SeasonStateManager
    if force_refresh:
        logger.warning("Ignoring deprecated force_refresh=True on GET /api/v1/state/status; use POST /api/v1/state/refresh.")
    season_state = SeasonStateManager(db).get_season_state(auto_sync=False, force_refresh=False)
    mgr = CurrentGameStateManager(db)
    current_gw = season_state.next_actionable_gameweek if season_state.active_gameweek is None else season_state.active_gameweek
    snapshot = mgr.generate_current_state_snapshot()
    dq = mgr.run_data_quality_audit()

    res = season_state.to_dict()
    res.update({
        "status": season_state.status,
        "current_gw": current_gw,
        "snapshot_version": snapshot["snapshot_version"],
        "generated_at": snapshot["generated_at"],
        "summary": snapshot["summary"],
        "data_quality": dq
    })
    return res

@app.post("/api/v1/state/refresh", tags=["Gameweek State"])
def refresh_current_state(target_gw: Optional[int] = Query(None), db: Session = Depends(get_db)):
    """Execute idempotent gameweek state refresh pipeline and advance gameweek if target_gw specified."""
    try:
        from backend.ingestion.current_state import CurrentGameStateManager
        from backend.ingestion.season_state import SeasonStateManager

        sync_res = SeasonStateManager(db).sync_fpl_data_if_stale(force_refresh=True)
        already_projected = bool(target_gw is None and sync_res.get("projections_ok") and (sync_res.get("results") or {}).get("projections", 0) > 0)
        mgr = CurrentGameStateManager(db)
        res = mgr.refresh_current_gameweek(force_gw=target_gw, skip_projections=already_projected)
        if already_projected:
            res["projections_updated"] = int((sync_res.get("results") or {}).get("projections", 0) or 0)
        invalidate_diagnostics_cache()
        return res
    except Exception as e:
        logger.error(f"Error refreshing gameweek state: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/user-squad", tags=["User Squad"])
def get_user_squad(db: Session = Depends(get_db)):
    """Get persistent My Team user squad (Editable Planning Draft for upcoming actionable GW, pure read-only)."""
    from backend.user.user_squad import UserSquadManager
    from backend.ingestion.current_state import CurrentGameStateManager
    gw = CurrentGameStateManager(db).get_actionable_gameweek()
    mgr = UserSquadManager(db)
    return mgr.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)

@app.get("/api/v1/user-squad/draft", tags=["User Squad"])
def get_user_squad_draft(db: Session = Depends(get_db)):
    """Explicitly get the Editable Planning Draft squad (`squad_kind = EDITABLE_DRAFT`, pure read-only)."""
    from backend.user.user_squad import UserSquadManager
    from backend.ingestion.current_state import CurrentGameStateManager
    gw = CurrentGameStateManager(db).get_actionable_gameweek()
    mgr = UserSquadManager(db)
    return mgr.get_user_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)

@app.get("/api/v1/user-squad/official", tags=["User Squad"])
def get_user_squad_official(db: Session = Depends(get_db)):
    """
    Explicitly get the immutable, read-only ACTUAL FPL SQUAD (`squad_kind = ACTUAL_FPL_SQUAD`)
    from the latest confirmed official FPL snapshot (e.g. GW7), unaffected by local draft edits.
    """
    from backend.user.user_squad import UserSquadManager
    from backend.ingestion.current_state import CurrentGameStateManager
    gw = CurrentGameStateManager(db).get_actionable_gameweek()
    mgr = UserSquadManager(db)
    return mgr.get_official_confirmed_squad_dict(current_gw=gw, read_only=True, allow_external_fetch=False)

class UserSquadUpdateRequest(BaseModel):
    player_ids: List[int]
    bank: int = 0
    free_transfers: int = 1
    active_chip: Optional[str] = None
    captain_id: Optional[int] = None
    vice_captain_id: Optional[int] = None
    starter_ids: Optional[List[int]] = None
    validate_formation: bool = False

@app.post("/api/v1/user-squad", tags=["User Squad"])
def update_user_squad(
    req: UserSquadUpdateRequest,
    db: Session = Depends(get_db)
):
    """Update persistent My Team user squad (local editable draft) with 15 player IDs, captain, vice-captain, and starters."""
    try:
        from backend.user.user_squad import UserSquadManager
        from backend.ingestion.current_state import CurrentGameStateManager
        gw = CurrentGameStateManager(db).get_actionable_gameweek()
        mgr = UserSquadManager(db)
        mgr.update_user_squad(
            player_ids=req.player_ids,
            bank=req.bank,
            free_transfers=req.free_transfers,
            active_chip=req.active_chip,
            captain_id=req.captain_id,
            vice_captain_id=req.vice_captain_id,
            starter_ids=req.starter_ids,
            validate_formation=req.validate_formation
        )
        return mgr.get_user_squad_dict(current_gw=gw)
    except ValueError as ve:
        logger.warning(f"Validation error updating user squad: {ve}")
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error updating user squad: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

class DraftTransferRequest(BaseModel):
    player_out_id: int
    player_in_id: int

class ApplyDraftPlanRequest(BaseModel):
    transfers: List[DraftTransferRequest]
    starter_ids: Optional[List[int]] = None
    captain_id: Optional[int] = None
    vice_captain_id: Optional[int] = None

class ApplyDraftLineupRequest(BaseModel):
    starter_ids: List[int]
    bench_ids: List[int]
    captain_id: int
    vice_captain_id: int

@app.post("/api/v1/user-squad/draft/apply-lineup", tags=["User Squad"])
def apply_user_squad_draft_lineup(
    req: ApplyDraftLineupRequest,
    db: Session = Depends(get_db)
):
    """Product Development P2 — Atomically apply a validated Starting XI, Captain, Vice-Captain, and Bench Order to Editable Draft only."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).apply_draft_lineup_recommendation(
            starter_ids=req.starter_ids,
            bench_ids=req.bench_ids,
            captain_id=req.captain_id,
            vice_captain_id=req.vice_captain_id,
        )
    except ValueError as ve:
        logger.warning(f"Illegal draft lineup recommendation rejected: {ve}")
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error applying draft lineup recommendation: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/draft/apply-plan", tags=["User Squad"])
def apply_user_squad_draft_plan(
    req: ApplyDraftPlanRequest,
    db: Session = Depends(get_db)
):
    """Atomically apply a validated multi-transfer planner strategy to Editable Draft only (reversible via undo/reset)."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).apply_draft_transfer_plan(
            transfers=[{"player_out_id": t.player_out_id, "player_in_id": t.player_in_id} for t in req.transfers],
            starter_ids=req.starter_ids,
            captain_id=req.captain_id,
            vice_captain_id=req.vice_captain_id,
        )
    except ValueError as ve:
        logger.warning(f"Illegal draft transfer plan rejected: {ve}")
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error applying draft transfer plan: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/draft/transfer-preview", tags=["User Squad"])
def preview_user_squad_draft_transfer(
    req: DraftTransferRequest,
    db: Session = Depends(get_db)
):
    """Preview a single local Editable Draft transfer using authoritative FPL selling prices, FTs, hits, and club/budget rules."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).preview_draft_transfer(
            player_out_id=req.player_out_id,
            player_in_id=req.player_in_id,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error previewing draft transfer: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/draft/transfer", tags=["User Squad"])
def apply_user_squad_draft_transfer(
    req: DraftTransferRequest,
    db: Session = Depends(get_db)
):
    """Apply a validated single player transfer to the local Editable Draft only (reversible via undo-transfer)."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).apply_draft_transfer(
            player_out_id=req.player_out_id,
            player_in_id=req.player_in_id,
        )
    except ValueError as ve:
        logger.warning(f"Illegal draft transfer rejected: {ve}")
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error applying draft transfer: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/draft/undo-transfer", tags=["User Squad"])
def undo_user_squad_draft_transfer(db: Session = Depends(get_db)):
    """Undo the most recent local Editable Draft transfer, restoring prior picks, bank, FTs, and hit accounting."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).undo_last_draft_transfer()
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error undoing draft transfer: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/reset-to-confirmed", tags=["User Squad"])
def reset_user_squad_to_confirmed(
    fpl_entry_id: Optional[int] = Query(None),
    db: Session = Depends(get_db)
):
    """Atomically reset local editable draft back to the latest confirmed official FPL squad."""
    try:
        from backend.user.user_squad import UserSquadManager
        return UserSquadManager(db).reset_draft_to_latest_official(entry_id=fpl_entry_id)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error resetting user squad to confirmed FPL team: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/manager/audit", tags=["User Squad"])
def get_manager_audit(
    fpl_entry_id: Optional[int] = Query(None),
    db: Session = Depends(get_db)
):
    """Return manager identity, chip consistency audit, and derived financial/transfer state (pure read-only)."""
    try:
        from backend.services.fpl_history_service import FPLHistoryService
        svc = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
        fin = svc.derive_financial_and_transfer_state(target_entry_id=fpl_entry_id)
        chips = svc.audit_chip_history(target_entry_id=fpl_entry_id)
        return {
            "financial_and_transfer_state": fin,
            "chip_audit": chips
        }
    except Exception as e:
        logger.error(f"Error running manager audit: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/user-squad/compare", tags=["User Squad"])
def compare_user_squad_with_optimal(
    mode: str = Query("MEDIUM_TERM"),
    db: Session = Depends(get_db)
):
    """Compare Actual FPL Squad, Editable Draft Squad, and Theoretical Optimal Squad for specified mode."""
    try:
        from backend.user.user_squad import UserSquadManager
        from backend.ingestion.current_state import CurrentGameStateManager
        gw = CurrentGameStateManager(db).get_actionable_gameweek()
        ProjectionEngine(db).run_projections(start_gw=gw, end_gw=min(38, gw + 6), source="internal", force=False)

        optimizer = SquadOptimizer(db)
        opt_res = optimizer.solve_squad_selection(mode=mode, current_gw=gw)

        mgr = UserSquadManager(db)
        comp = mgr.compare_with_optimal_squad(optimal_result=opt_res, current_gw=gw)
        actual_fpl = mgr.get_official_confirmed_squad_dict(current_gw=gw)
        editable_draft = mgr.get_user_squad_dict(current_gw=gw)
        return {
            "mode": mode,
            "comparison": comp,
            "actual_fpl_squad": actual_fpl,
            "editable_draft_squad": editable_draft,
            "optimal_squad": opt_res
        }
    except Exception as e:
        logger.error(f"Error comparing user squad with optimal: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/gameweeks", tags=["Gameweeks"])
def get_gameweeks(db: Session = Depends(get_db)):
    """Get list of all 38 season Gameweeks with active current GW flag (pure read-only)."""
    from backend.services.fpl_history_service import FPLHistoryService
    service = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
    return service.get_all_gameweeks()

@app.get("/api/v1/user-squad/gameweek/{gw}", tags=["User Squad"])
def get_user_squad_gameweek_snapshot(
    gw: int,
    fpl_entry_id: Optional[int] = Query(None),
    db: Session = Depends(get_db)
):
    """
    Get Gameweek Snapshot for a specific GW (pure DB read-only).
    Returns official historical picks + actual/live points for completed/live GWs,
    or upcoming projected squad for future GWs.
    For an active live GW (outside DEMO_MODE), consults the shared single-flight
    in-memory LiveMatchdayRefresher so live points & fixture statuses stay current
    without persisting snapshots, touching user drafts, or running full Sync FPL.
    """
    try:
        from backend.ingestion.season_state import SeasonStateManager
        from backend.services.fpl_history_service import FPLHistoryService
        from backend.services.live_matchday_refresher import get_live_matchday_refresher

        live_snapshot = None
        if not settings.DEMO_MODE:
            s_state = SeasonStateManager(db).get_season_state(auto_sync=False)
            if s_state.is_live and s_state.active_gameweek == gw:
                live_snapshot = get_live_matchday_refresher().get_live_snapshot(
                    gw=gw,
                    db=db,
                    force_refresh=False,
                    allow_external_fetch=True,
                )

        service = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
        return service.get_gameweek_snapshot(
            gw=gw,
            fpl_entry_id=fpl_entry_id,
            read_only=True,
            live_snapshot=live_snapshot,
        )
    except Exception as e:
        logger.error(f"Error fetching GW{gw} snapshot: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Gameweek snapshot unavailable: {e}")

@app.get("/api/v1/fpl/live/{gw}", tags=["FPL Live"])
def get_fpl_live_scoring(gw: int, db: Session = Depends(get_db)):
    """
    Read live FPL player scores & fixture states for a Gameweek (strictly DB read-only).
    For an active live GW (outside DEMO_MODE), uses the shared single-flight in-memory
    LiveMatchdayRefresher (refreshing upstream only when the adaptive TTL is due).
    For completed/upcoming GWs, serves strictly from local persisted data with zero external HTTP.
    """
    try:
        from backend.ingestion.season_state import SeasonStateManager
        from backend.services.fpl_history_service import FPLHistoryService
        from backend.services.live_matchday_refresher import (
            compute_adaptive_cadence,
            get_live_matchday_refresher,
            normalize_db_fixture,
        )

        s_state = SeasonStateManager(db).get_season_state(auto_sync=False)
        if not settings.DEMO_MODE and s_state.is_live and s_state.active_gameweek == gw:
            snap = get_live_matchday_refresher().get_live_snapshot(
                gw=gw,
                db=db,
                force_refresh=False,
                allow_external_fetch=True,
            )
            return snap.to_api_dict()

        service = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
        elements = service.fetch_fpl_live_elements(gw=gw)
        db_fixtures = [
            normalize_db_fixture(fx)
            for fx in db.query(Fixture).filter(Fixture.event_id == gw).order_by(Fixture.id.asc()).all()
        ]
        cadence = compute_adaptive_cadence(db_fixtures)
        return {
            "gameweek": gw,
            "elements": elements,
            "fixtures": db_fixtures,
            "fetched_at_utc": None,
            "live_data_stale": False,
            "refresh_window": cadence["refresh_window"],
            "cache_ttl_seconds": cadence["cache_ttl_seconds"],
            "recommended_poll_seconds": None,
            "next_kickoff_utc": cadence["next_kickoff_utc"],
            "upstream_error": None,
        }
    except Exception as e:
        logger.error(f"Error fetching live FPL scores for GW{gw}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Live FPL scoring unavailable: {e}")

@app.post("/api/v1/fpl/live/{gw}/refresh", tags=["FPL Live"])
def refresh_fpl_live_scoring(gw: int, db: Session = Depends(get_db)):
    """Explicit POST endpoint to force-refresh combined live player points & fixture states via the shared single-flight refresher."""
    if settings.DEMO_MODE:
        raise HTTPException(status_code=400, detail="Live FPL API refresh is disabled in synthetic demo mode.")
    try:
        from backend.services.live_matchday_refresher import get_live_matchday_refresher
        snap = get_live_matchday_refresher().get_live_snapshot(
            gw=gw,
            db=db,
            force_refresh=True,
            allow_external_fetch=True,
        )
        return snap.to_api_dict()
    except Exception as e:
        logger.error(f"Error refreshing live FPL scores for GW{gw}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Live FPL scoring refresh failed: {e}")

@app.get("/api/v1/diagnostics/trace/{player_query}", tags=["Diagnostics"])
def get_player_selection_trace(player_query: str, db: Session = Depends(get_db)):
    """Backend selection trace engine explaining why a player was selected or projected."""
    try:
        from backend.diagnostics.reality_audit import DecisionEngineRealityAuditor
        auditor = DecisionEngineRealityAuditor(db)
        return auditor.trace_player_selection(player_query)
    except Exception as e:
        logger.error(f"Error executing selection trace: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/diagnostics/why-not/{player_query}", tags=["Diagnostics"])
def get_player_non_selection_trace(
    player_query: str,
    mode: str = Query("MEDIUM_TERM"),
    total_budget: int = Query(
        default=settings.TOTAL_BUDGET,
        ge=950,
        le=1050,
        description="Squad budget ceiling in integer tenths (£95.0m–£105.0m; £100.0m = 1000)",
    ),
    db: Session = Depends(get_db),
):
    """Backend diagnostic engine explaining why a player was selected or excluded using Global Counterfactual Re-Optimization (pure read-only)."""
    try:
        from backend.diagnostics.reality_audit import DecisionEngineRealityAuditor
        from backend.models import Player
        from backend.optimizer.squad_optimizer import SquadOptimizer

        p = db.query(Player).filter(
            (Player.web_name.ilike(f"%{player_query}%")) | (Player.id == int(player_query) if player_query.isdigit() else False)
        ).first()

        if not p:
            raise HTTPException(status_code=404, detail=f"Player '{player_query}' not found.")

        auditor = DecisionEngineRealityAuditor(db)
        current_gw = auditor.state_mgr.get_actionable_gameweek()
        trace = auditor.trace_player_selection(p.web_name, target_gw=current_gw)

        optimizer = SquadOptimizer(db)
        cf_result = optimizer.run_counterfactual_analysis(
            target_player_id=p.id,
            action="auto",
            mode=mode,
            current_gw=current_gw,
            total_budget=total_budget,
        )

        return {
            "player_id": p.id,
            "web_name": p.web_name,
            "position": p.element_type,
            "club": p.team.short_name if p.team else "",
            "price_str": f"£{p.now_cost/10.0:.1f}m",
            "total_budget": total_budget,
            "is_selected_in_optimal_squad": (cf_result.get("action") == "forbid"),
            "player_xp": trace.get("v2_calibrated_xp", 0.0),
            "expected_minutes": trace.get("expected_minutes", 0.0),
            "counterfactual_analysis": cf_result,
            "non_selection_reason": cf_result.get("human_readable_explanation"),
            "full_trace": trace
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error executing non-selection trace: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

class CounterfactualRequest(BaseModel):
    player_id: int
    action: str = "auto"
    mode: str = "MEDIUM_TERM"
    current_gw: Optional[int] = None
    total_budget: int = 1000
    max_players_per_team: int = 3
    projection_source: str = "internal"
    is_bench_boost: bool = False

@app.post("/api/v1/optimize/counterfactual", tags=["Optimization"])
def run_counterfactual_optimization(req: CounterfactualRequest, db: Session = Depends(get_db)):
    """Run Global Counterfactual Re-Optimization for a forced inclusion or forbidden exclusion player constraint."""
    try:
        from backend.ingestion.current_state import CurrentGameStateManager
        from backend.optimizer.squad_optimizer import SquadOptimizer

        current_gw = req.current_gw or CurrentGameStateManager(db).get_actionable_gameweek()
        ProjectionEngine(db).run_projections(start_gw=current_gw, end_gw=min(38, current_gw + 6), source=req.projection_source, force=False)
        optimizer = SquadOptimizer(db)
        return optimizer.run_counterfactual_analysis(
            target_player_id=req.player_id,
            action=req.action,
            mode=req.mode,
            current_gw=current_gw,
            total_budget=req.total_budget,
            max_players_per_team=req.max_players_per_team,
            projection_source=req.projection_source,
            is_bench_boost=req.is_bench_boost
        )
    except Exception as e:
        logger.error(f"Error executing counterfactual optimization: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
@app.get("/api/v1/user-squad/season-history", tags=["User Squad"])
def get_season_history_data(
    fpl_entry_id: Optional[int] = Query(None),
    include_upcoming: bool = Query(False),
    db: Session = Depends(get_db)
):
    """Return Season Gameweek History table, summary metrics, and chip status list (pure read-only)."""
    try:
        from backend.services.fpl_history_service import FPLHistoryService
        service = FPLHistoryService(db, allow_external_fetch=False, read_only=True)
        return service.get_season_history(fpl_entry_id=fpl_entry_id, include_upcoming=include_upcoming)
    except Exception as e:
        logger.error(f"Error fetching season history: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/decision/state", tags=["Decision Engine"])
def get_decision_state_context(
    fpl_entry_id: Optional[int] = Query(None),
    target_gw: Optional[int] = Query(None),
    use_draft: bool = Query(False),
    db: Session = Depends(get_db)
):
    """
    Phase 3O.1 / 4A — Get Decision Context API object representing manager's real current squad, bank, FTs, chips,
    and available legal decision actions (pure read-only).
    """
    try:
        from backend.decision.decision_engine import DecisionStateEngine
        engine = DecisionStateEngine(db, read_only=True, allow_external_fetch=False)
        return engine.get_decision_context_dict(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft
        )
    except Exception as e:
        logger.error(f"Error building decision context state: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/decision/roll-vs-transfer", tags=["Decision Engine"])
def get_roll_vs_transfer_decision(
    fpl_entry_id: Optional[int] = Query(None),
    target_gw: Optional[int] = Query(None),
    mode: str = Query("MEDIUM_TERM"),
    max_candidates: int = Query(25),
    use_draft: bool = Query(False),
    db: Session = Depends(get_db)
):
    """
    Phase 3O.2 / 4A — Roll vs Transfer Decision Engine Endpoint (pure read-only).
    Evaluates Roll baseline against ranked legal candidate transfers globally from the user's actual squad.
    """
    try:
        from backend.decision.roll_vs_transfer import RollVsTransferEvaluator
        evaluator = RollVsTransferEvaluator(db, read_only=True, allow_external_fetch=False)
        return evaluator.evaluate_roll_vs_transfer(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            mode=mode,
            max_candidates=max_candidates,
            use_draft=use_draft
        )
    except Exception as e:
        logger.error(f"Error evaluating Roll vs Transfer decision: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/decision/transfer-planner", tags=["Decision Engine"])
def get_multi_transfer_plan(
    fpl_entry_id: Optional[int] = Query(None),
    target_gw: Optional[int] = Query(None),
    mode: str = Query("MEDIUM_TERM", description="Horizon: NEXT_GW (1 GW), SHORT_TERM (2 GWs), MEDIUM_TERM (4 GWs)"),
    use_draft: bool = Query(False),
    include_hits: bool = Query(True),
    max_extra_hits: int = Query(1, ge=0, le=3),
    max_transfers: Optional[int] = Query(None, ge=0, le=5),
    chip_override: Optional[str] = Query(None, description="Optional read-only chip what-if (wildcard, freehit, benchboost, triplecaptain)"),
    db: Session = Depends(get_db)
):
    """
    Product Development P1 — Joint Multi-Transfer Planner Endpoint (pure read-only).
    Jointly optimizes 0..K transfers simultaneously via OR-Tools MILP across 1/2/4-GW horizons,
    reconciling real FTs, bank, selling prices, club limits, chips, and horizon-derived FT flexibility.
    """
    try:
        from backend.decision.multi_transfer_planner import MultiTransferPlanner
        planner = MultiTransferPlanner(db, read_only=True, allow_external_fetch=False)
        return planner.generate_transfer_plan(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            mode=mode,
            use_draft=use_draft,
            include_hits=include_hits,
            max_extra_hits=max_extra_hits,
            max_transfers=max_transfers,
            chip_override=chip_override,
        )
    except Exception as e:
        logger.error(f"Error generating multi-transfer plan: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/decision/lineup-intelligence", tags=["Decision Engine"])
def get_lineup_intelligence(
    fpl_entry_id: Optional[int] = Query(None),
    target_gw: Optional[int] = Query(None),
    use_draft: bool = Query(True),
    chip_override: Optional[str] = Query(None, description="Optional read-only chip what-if (benchboost, triplecaptain)"),
    db: Session = Depends(get_db)
):
    """
    Product Development P2 — Captaincy & Playing XI Intelligence Endpoint (pure read-only).
    Evaluates all legal formations, captain/vice-captain risk profiles, and FPL formation-constrained
    auto-sub bench order on the manager's existing 15-player squad.
    """
    try:
        from backend.decision.lineup_intelligence import LineupIntelligenceEngine
        engine = LineupIntelligenceEngine(db, read_only=True, allow_external_fetch=False)
        return engine.generate_lineup_recommendation(
            fpl_entry_id=fpl_entry_id,
            target_gw=target_gw,
            use_draft=use_draft,
            chip_override=chip_override,
        )
    except Exception as e:
        logger.error(f"Error generating lineup intelligence: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/mini-league/leagues", tags=["Mini-League Strategy"])
def get_mini_league_memberships(
    fpl_entry_id: Optional[int] = Query(None),
    force_refresh: bool = Query(False),
    db: Session = Depends(get_db)
):
    """
    Product Development P4 — List classic mini-leagues for the linked FPL manager (pure read-only).
    """
    try:
        from backend.decision.mini_league_strategy import MiniLeagueStrategyEngine
        engine = MiniLeagueStrategyEngine(db)
        return engine.list_classic_leagues(fpl_entry_id=fpl_entry_id, force_refresh=force_refresh)
    except Exception as e:
        logger.error(f"Error listing mini-leagues: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/mini-league/strategy", tags=["Mini-League Strategy"])
def get_mini_league_strategy(
    league_id: Optional[int] = Query(None, description="Classic mini-league ID (defaults to user's top private league)"),
    fpl_entry_id: Optional[int] = Query(None),
    strategy_mode: str = Query("AUTO", description="AUTO, DEFENSIVE, BALANCED, or AGGRESSIVE"),
    horizon_mode: str = Query("MEDIUM_TERM", description="NEXT_GW (1 GW), SHORT_TERM (2 GWs), MEDIUM_TERM (4 GWs)"),
    use_draft: bool = Query(True),
    include_hits: bool = Query(True),
    max_rivals: int = Query(6, ge=1, le=10),
    force_refresh: bool = Query(False),
    db: Session = Depends(get_db)
):
    """
    Product Development P4 — Mini-League Strategy & Rival Intelligence (pure read-only).
    Compares standings, rival squads, ownership overlap, captaincy exposure, chips, and
    General Optimizer vs Defensive/Balanced/Aggressive strategic recommendations.
    """
    try:
        from backend.decision.mini_league_strategy import MiniLeagueStrategyEngine
        engine = MiniLeagueStrategyEngine(db)
        return engine.analyze_mini_league(
            league_id=league_id,
            fpl_entry_id=fpl_entry_id,
            strategy_mode=strategy_mode,
            horizon_mode=horizon_mode,
            use_draft=use_draft,
            include_hits=include_hits,
            max_rivals=max_rivals,
            force_refresh=force_refresh,
        )
    except Exception as e:
        logger.error(f"Error generating mini-league strategy: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

# Production Frontend Serving — React + Vite build (web/dist) served directly by FastAPI
_REPO_ROOT = os.path.dirname(os.path.dirname(__file__))
_WEB_DIST_DIR = os.path.join(_REPO_ROOT, "web", "dist")
_WEB_ASSETS_DIR = os.path.join(_WEB_DIST_DIR, "assets")
_WEB_DIST_STATIC_DIR = os.path.join(_WEB_DIST_DIR, "static")
_WEB_PUBLIC_STATIC_DIR = os.path.join(_REPO_ROOT, "web", "public", "static")
_SPA_NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}


class _CacheControlledStaticFiles(StaticFiles):
    """StaticFiles mount that attaches explicit Cache-Control headers on successful responses."""

    def __init__(self, *args, cache_control: str, **kwargs):
        super().__init__(*args, **kwargs)
        self._cache_control = cache_control

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = self._cache_control
        return response


if os.path.isdir(_WEB_ASSETS_DIR):
    app.mount(
        "/assets",
        _CacheControlledStaticFiles(
            directory=_WEB_ASSETS_DIR,
            cache_control="public, max-age=31536000, immutable",
        ),
        name="react-assets",
    )

_STATIC_DIR = _WEB_DIST_STATIC_DIR if os.path.isdir(_WEB_DIST_STATIC_DIR) else _WEB_PUBLIC_STATIC_DIR
if os.path.isdir(_STATIC_DIR):
    app.mount(
        "/static",
        _CacheControlledStaticFiles(
            directory=_STATIC_DIR,
            cache_control="public, max-age=86400",
        ),
        name="static",
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi.responses import Response
    return Response(status_code=204)


def _serve_react_index():
    index_file = os.path.join(_WEB_DIST_DIR, "index.html")
    if os.path.isfile(index_file):
        return FileResponse(index_file, headers=_SPA_NO_CACHE_HEADERS)
    raise HTTPException(
        status_code=503,
        detail="React production bundle not built (missing web/dist/index.html). Run `npm --prefix web run build`.",
    )


@app.get("/", include_in_schema=False)
def read_index():
    return _serve_react_index()


@app.get("/{full_path:path}", include_in_schema=False)
def spa_fallback(full_path: str):
    normalized = full_path.lstrip("/")
    first_segment = normalized.split("/", 1)[0].lower()
    # Never let API, static, or asset paths fall through to React HTML
    if first_segment in {"api", "assets", "static", "docs", "redoc", "openapi.json", "health"}:
        raise HTTPException(status_code=404, detail="Not Found")
    # Missing files with explicit extensions (.js, .css, .svg, .map, .png, .json, etc.) must return real 404
    if os.path.splitext(normalized)[1]:
        raise HTTPException(status_code=404, detail="Not Found")
    return _serve_react_index()
