import { z } from 'zod';
import { SquadPlayerSchema } from '@/types/schemas';

const nullableNumber = z.union([z.number(), z.null()]).optional();
const nullableString = z.union([z.string(), z.null()]).optional();
const nullableBool = z.union([z.boolean(), z.null()]).optional();

export const OptimizationJobStartSchema = z
  .object({
    job_id: z.string(),
    status: z.string(),
    message: nullableString,
  })
  .passthrough();

export const OptimizationJobStatusSchema = z
  .object({
    job_id: z.string(),
    status: z.enum(['RUNNING', 'COMPLETED', 'FAILED']).or(z.string()),
    mode: nullableString,
    stage: nullableString,
    stage_number: z.number().default(1),
    total_stages: z.number().default(10),
    progress_percent: z.number().default(10),
    message: z.string().default('Running optimization…'),
    elapsed_seconds: z.number().default(0),
    error: nullableString,
  })
  .passthrough();

export const BalancedWeeklyPlayerSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    element_type: z.string(),
    team_name: z.string().default(''),
    now_cost_str: nullableString,
    bench_slot: nullableString,
    gw_xp: z.number().default(0),
    gw_xmins: z.number().default(0),
    p_start: z.number().default(0),
    p_zero: z.number().default(0),
    fixture_display: z.string().default(''),
    is_captain: nullableBool,
  })
  .passthrough();

export const BalancedWeeklyPlanSchema = z
  .object({
    gw: z.number(),
    weight: z.number(),
    formation: z.string(),
    starting_xi_xp: z.number(),
    captain_id: nullableNumber,
    captain_name: nullableString,
    captain_xp: z.number().default(0),
    total_xi_plus_cap_xp: z.number().default(0),
    auto_sub_contingency_xp: z.number().default(0),
    gk_auto_sub_xp: z.number().default(0),
    outfield_auto_sub_xp: z.number().default(0),
    rotated_in: z.array(z.string()).default([]),
    rotated_out: z.array(z.string()).default([]),
    starters: z.array(BalancedWeeklyPlayerSchema).default([]),
    bench: z.array(BalancedWeeklyPlayerSchema).default([]),
  })
  .passthrough();

export const BalancedPlayerRoleSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    element_type: z.string(),
    team_name: z.string().default(''),
    now_cost_str: z.string().default(''),
    role: z.string(),
    starts_gws: z.array(z.number()).default([]),
    benched_gws: z.array(z.number()).default([]),
    starts_count: z.number().default(0),
    weighted_xp: z.number().default(0),
    avg_xmins: z.number().default(0),
    avg_p_start: z.number().default(0),
    avg_p_zero: z.number().default(0),
    availability_risk: z.string().default('Low'),
    marginal_rotation_xp: z.number().default(0),
    gw_schedule: z
      .array(
        z.object({
          gw: z.number(),
          status: z.string(),
          is_captain: nullableBool,
          gw_xp: z.number(),
          gw_xmins: z.number(),
          p_start: z.number(),
          p_zero: z.number(),
          fixture_display: z.string(),
        }),
      )
      .default([]),
  })
  .passthrough();

export const BalancedSquadPlanSchema = z
  .object({
    horizon_gws: z.array(z.number()).default([]),
    horizon_weights: z.array(z.number()).default([]),
    playable_squad_count: z.number().default(0),
    unique_starters_count: z.number().default(0),
    always_starting_count: z.number().default(0),
    rotating_players_count: z.number().default(0),
    pure_cover_count: z.number().default(0),
    distinct_formations: z.array(z.string()).default([]),
    weighted_planned_xi_xp: z.number().default(0),
    weighted_planned_cap_xp: z.number().default(0),
    weighted_auto_sub_contingency_xp: z.number().default(0),
    difference_vs_strong_xi_summary: nullableString,
    weekly_plans: z.array(BalancedWeeklyPlanSchema).default([]),
    player_horizon_roles: z.array(BalancedPlayerRoleSchema).default([]),
  })
  .passthrough();

export const OptimizationResultPayloadSchema = z
  .object({
    model_version: nullableString,
    squad_kind: nullableString,
    squad_kind_label: nullableString,
    optimization_mode: nullableString,
    current_gw: nullableNumber,
    horizon_weights: z.array(z.number()).nullable().optional(),
    formation: nullableString,
    is_bench_boost: nullableBool,
    total_budget: nullableNumber,
    total_cost: nullableNumber,
    total_cost_str: nullableString,
    bank: nullableNumber,
    bank_str: nullableString,
    current_gw_starting_xi_xp: z.number().default(0),
    captain_contribution_xp: z.number().default(0),
    total_current_gw_xp: z.number().default(0),
    weighted_horizon_xp: z.number().default(0),
    weighted_xi_xp: nullableNumber,
    weighted_auto_sub_xp: nullableNumber,
    gw0_auto_sub_xp: nullableNumber,
    balanced_squad_plan: BalancedSquadPlanSchema.nullable().optional(),
    captain: SquadPlayerSchema.nullable().optional(),
    vice_captain: SquadPlayerSchema.nullable().optional(),
    starting_11: z.array(SquadPlayerSchema).default([]),
    bench: z.array(SquadPlayerSchema).default([]),
    squad_count: nullableNumber,
    solver_status: nullableString,
    stage1_status: nullableString,
    stage2_status: nullableString,
    is_optimal: nullableBool,
    time_limit_seconds: nullableNumber,
    anomalies: z.array(z.string()).nullable().optional(),
    explanations: z.array(z.string()).nullable().optional(),
  })
  .passthrough();

export const OptimizationJobResultSchema = z
  .object({
    job_id: z.string(),
    status: z.string(),
    elapsed_seconds: nullableNumber,
    error: nullableString,
    result: OptimizationResultPayloadSchema.nullable().optional(),
  })
  .passthrough();

export const DiagnosticsRowSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string().nullable().optional().transform((v) => v ?? ''),
    team_name: z.string().nullable().optional().transform((v) => v ?? ''),
    team_id: nullableNumber,
    price: nullableNumber,
    now_cost: nullableNumber,
    price_str: nullableString,
    status: nullableString,
    chance_of_playing: nullableNumber,
    horizon_gws: z.array(z.number()).optional(),
    optimization_mode: nullableString,
    xMins: nullableNumber,
    expected_minutes: nullableNumber,
    expected_minutes_ml: nullableNumber,
    opponent: nullableString,
    total_xp: nullableNumber,
    gw0_xp: nullableNumber,
    xp_per_m: nullableNumber,
    weighted_xp: nullableNumber,
    ownership_pct: nullableNumber,
    p_start: nullableNumber,
    p_60_plus: nullableNumber,
    xg_match: nullableNumber,
    xa_match: nullableNumber,
    cs_prob: nullableNumber,
    defcon_xp: nullableNumber,
    appearance_xp: nullableNumber,
    goals_xp: nullableNumber,
    assists_xp: nullableNumber,
    cs_xp: nullableNumber,
    bonus_xp: nullableNumber,
  })
  .passthrough();

export const DiagnosticsListSchema = z.array(DiagnosticsRowSchema);

export const ModeComparisonItemSchema = z
  .object({
    mode: z.string(),
    total_cost_str: z.string(),
    bank_str: z.string(),
    current_gw_starting_xi_xp: z.number(),
    total_current_gw_xp: z.number(),
    weighted_horizon_xp: z.number(),
    starting_11_names: z.array(z.string()).default([]),
    bench_names: z.array(z.string()).default([]),
    captain_name: z.string().default('N/A'),
    solver_runtime_seconds: z.number().default(0),
  })
  .passthrough();

export const ModeComparisonResponseSchema = z
  .object({
    modes_compared: z.number(),
    comparison: z.array(ModeComparisonItemSchema),
  })
  .passthrough();

const CounterfactualPlayerRefSchema = z
  .object({
    id: nullableNumber,
    web_name: z.string(),
    position: nullableString,
    price_str: nullableString,
  })
  .passthrough();

export const WhyNotTraceResponseSchema = z
  .object({
    player_id: z.number(),
    web_name: z.string(),
    position: z.string(),
    club: nullableString,
    price_str: nullableString,
    is_selected_in_optimal_squad: z.boolean(),
    player_xp: nullableNumber,
    expected_minutes: nullableNumber,
    non_selection_reason: nullableString,
    counterfactual_analysis: z
      .object({
        action: nullableString,
        feasible: nullableBool,
        infeasible_reason: nullableString,
        baseline_objective: nullableNumber,
        counterfactual_objective: nullableNumber,
        objective_delta: nullableNumber,
        opportunity_cost_xp: nullableNumber,
        xp_delta: nullableNumber,
        human_readable_explanation: nullableString,
        squad_changes: z
          .object({
            removed_players: z.array(CounterfactualPlayerRefSchema).optional(),
            added_players: z.array(CounterfactualPlayerRefSchema).optional(),
            starter_swaps_in: z.array(CounterfactualPlayerRefSchema).optional(),
            starter_swaps_out: z.array(CounterfactualPlayerRefSchema).optional(),
            captain_changed: nullableBool,
            baseline_captain: nullableString,
            counterfactual_captain: nullableString,
            vice_captain_changed: nullableBool,
            baseline_vice_captain: nullableString,
            counterfactual_vice_captain: nullableString,
            formation_changed: nullableBool,
            baseline_formation: nullableString,
            counterfactual_formation: nullableString,
          })
          .passthrough()
          .nullable()
          .optional(),
      })
      .passthrough()
      .nullable()
      .optional(),
    full_trace: z
      .object({
        minutes_contribution_xp: nullableNumber,
        attacking_contribution_xp: nullableNumber,
        defensive_contribution_xp: nullableNumber,
        defcon_contribution_xp: nullableNumber,
        v2_calibrated_xp: nullableNumber,
        eligibility_status: nullableString,
        is_optimizer_eligible: nullableBool,
        selection_summary: nullableString,
      })
      .passthrough()
      .nullable()
      .optional(),
  })
  .passthrough();
