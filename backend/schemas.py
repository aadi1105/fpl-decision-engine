from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

class IngestionResponse(BaseModel):
    status: str
    synced: Dict[str, int]

class ProjectionRunRequest(BaseModel):
    start_gw: int = Field(default=1, ge=1, le=38)
    end_gw: int = Field(default=8, ge=1, le=38)
    source: str = Field(default="internal")

class ProjectionRunResponse(BaseModel):
    status: str
    records_updated: int
    start_gw: int
    end_gw: int

class OptimizationRequest(BaseModel):
    mode: str = Field(
        default="CURRENT_GW_PLUS_3",
        description="Optimization Mode: CURRENT_GW_PLUS_3, STRONG_XI_DUMP_BENCH, BALANCED_BENCH, MAXIMUM_SQUAD"
    )
    current_gw: Optional[int] = Field(default=None, ge=1, le=38)
    is_backtest: bool = Field(default=False, description="Allow historical backtest on completed GWs when True")
    total_budget: int = Field(default=1000, description="Budget in tenths (£100.0m = 1000)")
    max_players_per_team: int = Field(default=3)
    projection_source: str = Field(default="internal")
    weights: Optional[List[float]] = Field(default=None, description="Custom 4-GW weights [GW0, GW1, GW2, GW3]")
    modes: Optional[List[str]] = Field(default=None, description="Optional explicit list of optimization modes for /compare_modes")
    banned_player_ids: Optional[List[int]] = Field(default_factory=list)
    locked_player_ids: Optional[List[int]] = Field(default_factory=list)

class PlayerSummary(BaseModel):
    id: int
    web_name: str
    first_name: Optional[str] = None
    second_name: Optional[str] = None
    element_type: str
    team_id: int
    team_name: str
    now_cost: int
    now_cost_str: str
    gw0_xp: float = 0.0
    gw1_xp: float = 0.0
    gw2_xp: float = 0.0
    gw3_xp: float = 0.0
    weighted_xp: float = 0.0
    expected_points_total: float = 0.0
    expected_points_per_gw: float = 0.0
    expected_points: Optional[float] = 0.0
    is_starter: bool
    is_captain: bool
    is_vice_captain: bool
    fixture_gw: Optional[int] = None
    gw_fixture_status: Optional[str] = None
    fixture_display: Optional[str] = None
    is_blank_gw: bool = False
    is_double_gw: bool = False
    gw_fixtures: List[Dict[str, Any]] = Field(default_factory=list)

class OptimizationResponse(BaseModel):
    model_version: str = "Hybrid Statistical + ML Engine v1.0"
    squad_kind: str = "THEORETICAL_OPTIMAL_SQUAD"
    squad_kind_label: str = "THEORETICAL OPTIMAL SQUAD (UNCONSTRAINED FREE-HIT SOLVER)"
    is_read_only: bool = True
    is_theoretical_optimal: bool = True
    optimization_mode: str
    current_gw: int
    horizon_weights: List[float]
    effective_horizon_weights: Optional[List[float]] = None
    formation: Optional[str] = None
    is_bench_boost: bool = False
    total_budget: int
    total_cost: int
    total_cost_str: str
    bank: int
    bank_str: str
    bench_spend: Optional[int] = None
    bench_spend_str: Optional[str] = None
    bench_gw0_xp: Optional[float] = None
    bench_total_xmins: Optional[float] = None
    bench_avg_p_start: Optional[float] = None
    bench_playable_outfield_count: Optional[int] = None
    stage1_objective_value: Optional[float] = None
    balanced_bench_config: Optional[Dict[str, Any]] = None
    balanced_squad_plan: Optional[Dict[str, Any]] = None
    current_gw_starting_xi_xp: float
    captain_contribution_xp: float
    total_current_gw_xp: float
    weighted_horizon_xp: float
    weighted_xi_xp: Optional[float] = None
    weighted_auto_sub_xp: Optional[float] = None
    gw0_auto_sub_xp: Optional[float] = None
    gw0_gk_auto_sub_xp: Optional[float] = None
    gw0_outfield_auto_sub_xp: Optional[float] = None
    raw_15_player_weighted_xp: Optional[float] = None
    captain: Optional[PlayerSummary] = None
    vice_captain: Optional[PlayerSummary] = None
    starting_11: List[PlayerSummary]
    bench: List[PlayerSummary]
    squad_count: int
    solver_status: str = "OPTIMAL"
    stage1_status: str = "OPTIMAL"
    stage2_status: str = "OPTIMAL"
    is_optimal: bool = True
    time_limit_seconds: float = 15.0
    custom_weights_applied: bool = False
    anomalies: List[str] = Field(default_factory=list)
    explanations: List[str] = Field(default_factory=list)

class OptimizationJobStatusResponse(BaseModel):
    job_id: str
    status: str
    mode: str
    stage: str
    stage_number: int
    total_stages: int
    progress_percent: int
    message: str
    elapsed_seconds: float
    error: Optional[str] = None

class ModeComparisonSummary(BaseModel):
    mode: str
    total_cost_str: str
    bank_str: str
    current_gw_starting_xi_xp: float
    total_current_gw_xp: float
    weighted_horizon_xp: float
    starting_11_names: List[str]
    bench_names: List[str]
    captain_name: str
    solver_runtime_seconds: float
