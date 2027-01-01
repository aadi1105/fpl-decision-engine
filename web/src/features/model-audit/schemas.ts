import { z } from 'zod';

const nullableNumber = z.union([z.number(), z.null()]).optional();
const nullableString = z.union([z.string(), z.null()]).optional();
const nullableBool = z.union([z.boolean(), z.null()]).optional();

export const ConsensusAuditRowSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_name: z.string(),
    price: nullableNumber,
    price_str: nullableString,
    now_cost: nullableNumber,
    status: nullableString,
    chance_of_playing: nullableNumber,
    anchor_gw: nullableNumber,
    horizon_gws: z.array(z.number()).optional(),

    xMins: nullableNumber,
    expected_minutes: nullableNumber,
    expected_minutes_baseline: nullableNumber,
    expected_minutes_ml: nullableNumber,
    model_version: nullableString,
    p_start: nullableNumber,
    p_60_plus: nullableNumber,
    p_zero: nullableNumber,
    used_fallback: nullableBool,

    xg_baseline: nullableNumber,
    xg_ml: nullableNumber,
    xg_model_version: nullableString,
    used_xg_fallback: nullableBool,

    xa_baseline: nullableNumber,
    xa_ml: nullableNumber,
    xa_model_version: nullableString,
    used_xa_fallback: nullableBool,

    cs_prob: nullableNumber,
    cs_model_version: nullableString,
    used_cs_fallback: nullableBool,

    defcon_prob: nullableNumber,
    defcon_model_version: nullableString,

    raw_xp: nullableNumber,
    calibrated_xp: nullableNumber,
    adjustment: nullableNumber,
    total_xp: nullableNumber,
    weighted_xp: nullableNumber,
    arithmetic_valid: nullableBool,

    ownership_pct: nullableNumber,
    model_rank: nullableNumber,
    consensus_rank: nullableNumber,
    rank_gap: nullableNumber,
    classification: nullableString,
  })
  .passthrough();

export const ConsensusAuditListSchema = z.array(ConsensusAuditRowSchema);

export const BenchmarkPlayerSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_name: z.string(),
    now_cost: nullableNumber,
    price_str: nullableString,
    opponent: nullableString,
    expected_minutes: nullableNumber,
    expected_points: nullableNumber,
    expected_goals: nullableNumber,
    expected_assists: nullableNumber,
    clean_sheet_probability: nullableNumber,
  })
  .passthrough();

export const ProjectionBenchmarkResponseSchema = z
  .object({
    target_gw: nullableNumber,
    benchmark_count: z.number(),
    requested_names: z.array(z.string()).optional(),
    missing_names: z.array(z.string()).optional(),
    players: z.array(BenchmarkPlayerSchema),
  })
  .passthrough();

export type ConsensusAuditRow = z.infer<typeof ConsensusAuditRowSchema>;
export type BenchmarkPlayer = z.infer<typeof BenchmarkPlayerSchema>;
export type ProjectionBenchmarkResponse = z.infer<typeof ProjectionBenchmarkResponseSchema>;
