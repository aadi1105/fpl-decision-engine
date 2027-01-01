import { z } from 'zod';

/**
 * Runtime Zod schemas for FastAPI endpoints whose OpenAPI responses currently emit `unknown`.
 * Uses `.passthrough()` on object schemas so additive backend fields never break validation,
 * while strictly checking the fields our UI consumes.
 */

const nullableNumber = z.union([z.number(), z.null()]).optional();
const nullableString = z.union([z.string(), z.null()]).optional();
const nullableBool = z.union([z.boolean(), z.null()]).optional();

export const GameweekFixtureSchema = z
  .object({
    fixture_id: nullableNumber,
    opponent_short: z.string().default('TBD'),
    opponent: nullableString,
    is_home: z.boolean().default(true),
    difficulty: nullableNumber,
    display: nullableString,
    status: nullableString,
    started: nullableBool,
    finished: nullableBool,
    finished_provisional: nullableBool,
  })
  .passthrough();

export const SquadPlayerSchema = z
  .object({
    id: z.number().optional(),
    player_id: z.number().optional(),
    web_name: z.string(),
    position: z.string().optional(),
    element_type: z.string().optional(),
    team_id: nullableNumber,
    team_name: nullableString,
    club_short: nullableString,
    now_cost: nullableNumber,
    now_cost_str: nullableString,
    price_str: nullableString,
    selling_price: nullableNumber,
    selling_price_str: nullableString,
    purchase_price: nullableNumber,
    purchase_price_str: nullableString,

    position_order: nullableNumber,
    is_starter: z.boolean().optional(),
    effective_starter: z.boolean().optional(),
    is_captain: z.boolean().optional(),
    is_vice_captain: z.boolean().optional(),
    multiplier: z.number().optional(),
    effective_multiplier: z.number().optional(),
    bench_order: nullableNumber,

    projected_xp: nullableNumber,
    gw_xp: nullableNumber,
    expected_points_gw: nullableNumber,
    gw0_xp: nullableNumber,
    total_xp: nullableNumber,
    weighted_xp: nullableNumber,
    expected_minutes_ml: nullableNumber,
    xMins: nullableNumber,
    actual_pts: nullableNumber,
    points_status: nullableString,
    is_provisional: nullableBool,
    bonus_confirmed: nullableBool,
    live_bonus: nullableNumber,
    official_live_bonus: nullableNumber,
    estimated_provisional_bonus: nullableNumber,
    bonus_included_in_total: nullableBool,
    bonus_source: nullableString,
    live_bps: nullableNumber,
    live_minutes: nullableNumber,
    played: nullableBool,
    status: nullableString,
    chance_of_playing: nullableNumber,
    news: nullableString,

    fixture_gw: nullableNumber,
    fixture_status: nullableString,
    gw_fixture_status: nullableString,
    fixture_display: nullableString,
    opponent: nullableString,
    is_blank_gw: z.boolean().optional(),
    is_double_gw: z.boolean().optional(),
    gw_fixtures: z.array(GameweekFixtureSchema).nullable().optional(),
  })
  .passthrough();

export const DemoBannerSchema = z
  .object({
    title: nullableString,
    message: nullableString,
    badge: nullableString,
    is_stale: nullableBool,
    stale_warning: nullableString,
    refresh_command: nullableString,
  })
  .passthrough();

export const SeasonStateSchema = z
  .object({
    status: nullableString,
    current_gw: nullableNumber,
    active_gameweek: nullableNumber,
    next_actionable_gameweek: nullableNumber,
    last_completed_gameweek: nullableNumber,
    latest_completed_gameweek: nullableNumber,
    is_live: nullableBool,
    is_demo_mode: nullableBool,
    demo_mode: nullableBool,
    demo_kind: nullableString,
    public_snapshot_mode: nullableBool,
    snapshot_is_stale: nullableBool,
    sync_disabled: nullableBool,
    demo_banner: DemoBannerSchema.nullable().optional(),
    next_deadline_utc: nullableString,
    generated_at: nullableString,
    last_sync_utc: nullableString,
    manager_name: nullableString,
    team_name: nullableString,
  })
  .passthrough();

export const GameweekItemSchema = z
  .object({
    id: z.number(),
    name: nullableString,
    deadline_time: nullableString,
    is_current: z.boolean().optional(),
    is_next: z.boolean().optional(),
    finished: z.boolean().optional(),
    status: nullableString,
  })
  .passthrough();

export const GameweeksListSchema = z.array(GameweekItemSchema);

export const DraftChangesSchema = z
  .object({
    transfers_in: z.array(z.string()).optional(),
    transfers_out: z.array(z.string()).optional(),
    lineup_changed: z.boolean().optional(),
    captain_changed: z.boolean().optional(),
  })
  .passthrough();

export const DraftChangeSummarySchema = z
  .object({
    transfers_in: z.array(z.string()).optional(),
    transfers_out: z.array(z.string()).optional(),
    transfers_made_count: nullableNumber,
    draft_hit_pts: nullableNumber,
    lineup_changed: z.boolean().optional(),
    captain_changed: z.boolean().optional(),
    chip_changed: z.boolean().optional(),
    total_changes_count: nullableNumber,
  })
  .passthrough();

export const LastDraftTransferSchema = z
  .object({
    player_out_id: nullableNumber,
    player_out_name: nullableString,
    player_in_id: nullableNumber,
    player_in_name: nullableString,
    transfer_cost_pts: nullableNumber,
  })
  .passthrough();

export const UserSquadResponseSchema = z
  .object({
    squad_id: nullableNumber,
    gw: nullableNumber,
    squad_kind: nullableString,
    squad_kind_label: nullableString,
    is_read_only: nullableBool,
    is_editable_draft: nullableBool,
    is_future: nullableBool,
    is_live: nullableBool,
    is_completed: nullableBool,
    fetched_at_utc: nullableString,
    live_fetched_at_utc: nullableString,
    live_data_stale: nullableBool,
    live_refresh_window: nullableString,
    live_next_poll_seconds: nullableNumber,
    live_next_kickoff_utc: nullableString,
    live_upstream_error: nullableString,
    has_live_fixtures: nullableBool,
    has_provisional_fixtures: nullableBool,
    has_unfinalized_fixtures: nullableBool,
    gw_points_provisional: nullableBool,
    official_live_bonus_total: nullableNumber,
    estimated_provisional_bonus_total: nullableNumber,
    historical_manager_data_unavailable: nullableBool,
    demo_kind: nullableString,
    fpl_entry_id: nullableNumber,
    name: nullableString,
    team_name: nullableString,
    manager_name: nullableString,
    confirmed_gw: nullableNumber,
    target_gw: nullableNumber,
    projection_gw: nullableNumber,
    current_gw: nullableNumber,
    bank: nullableNumber,
    bank_str: nullableString,
    free_transfers: nullableNumber,
    active_chip: nullableString,
    active_chip_display: nullableString,

    starting_xi_base_xp: nullableNumber,
    captain_bonus_xp: nullableNumber,
    total_projected_xp: nullableNumber,
    starting_xi_xp: nullableNumber,
    bench_xp: nullableNumber,

    net_gw_score: nullableNumber,
    starting_xi_points: nullableNumber,
    captain_bonus: nullableNumber,
    bench_points: nullableNumber,
    transfers_count: nullableNumber,
    points_cost: nullableNumber,
    overall_points: nullableNumber,
    team_value: nullableNumber,

    current_market_value_str: nullableString,
    last_deadline_value_str: nullableString,
    selling_value_str: nullableString,
    total_cost_str: nullableString,

    is_local_draft: nullableBool,
    matches_actual_fpl_squad: nullableBool,
    draft_changes: DraftChangesSchema.nullable().optional(),
    draft_change_summary: DraftChangeSummarySchema.nullable().optional(),
    draft_transfers_made_count: nullableNumber,
    draft_transfer_hit_pts: nullableNumber,
    can_undo_draft_transfer: nullableBool,
    last_draft_transfer: LastDraftTransferSchema.nullable().optional(),
    draft_based_on_older_official: nullableBool,
    draft_stale_warning: nullableString,

    captain_id: nullableNumber,
    vice_captain_id: nullableNumber,

    starting_11: z.array(SquadPlayerSchema).optional(),
    bench: z.array(SquadPlayerSchema).optional(),
    picks: z.array(SquadPlayerSchema).optional(),
  })
  .passthrough();

export const TransferPreviewPlayerSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: nullableString,
    element_type: nullableString,
    team_id: nullableNumber,
    team_name: nullableString,
    now_cost: nullableNumber,
    now_cost_str: nullableString,
    selling_price: nullableNumber,
    selling_price_str: nullableString,
    fixture_display: nullableString,
    gw_xp: nullableNumber,
  })
  .passthrough();

export const TransferPreviewSchema = z
  .object({
    is_legal: z.boolean(),
    legality_reason: nullableString,
    target_gw: nullableNumber,
    player_out: TransferPreviewPlayerSchema,
    player_in: TransferPreviewPlayerSchema,
    current_bank: z.number(),
    current_bank_str: z.string(),
    resulting_bank: z.number(),
    resulting_bank_str: z.string(),
    current_free_transfers: z.number(),
    resulting_free_transfers: z.number(),
    transfer_cost_pts: z.number(),
    cumulative_draft_hit_pts: z.number().default(0),
  })
  .passthrough();

export const SeasonChipStatusSchema = z
  .object({
    chip: nullableString,
    label: z.string(),
    status: z.string(),
    is_available: nullableBool,
    gw_used: nullableNumber,
  })
  .passthrough();

export const SeasonHistoryRowSchema = z
  .object({
    gw: z.number(),
    status: z.string(),
    net_gw_score: nullableNumber,
    captain_name: nullableString,
    bench_points: nullableNumber,
    transfers_count: nullableNumber,
    points_cost: nullableNumber,
    active_chip: nullableString,
    overall_points: nullableNumber,
    overall_rank: z.union([z.number(), z.string(), z.null()]).optional(),
    rank_is_fresh: nullableBool,
    team_value_str: nullableString,
  })
  .passthrough();

export const SeasonHistorySchema = z
  .object({
    history_available: nullableBool,
    history_unavailable_reason: nullableString,
    summary_metrics: z
      .object({
        is_available: nullableBool,
        total_points: nullableNumber,
        gw_avg: nullableNumber,
        best_gw: nullableNumber,
        worst_gw: nullableNumber,
        current_rank: z.union([z.number(), z.string(), z.null()]).optional(),
        current_rank_is_fresh: nullableBool,
        total_transfers: nullableNumber,
      })
      .passthrough()
      .optional(),
    chips_status: z.array(SeasonChipStatusSchema).optional(),
    history_rows: z.array(SeasonHistoryRowSchema).optional(),
  })
  .passthrough();

const RecommendationPlayerRefSchema = z
  .object({
    id: nullableNumber,
    web_name: z.string(),
    team_name: nullableString,
    position: nullableString,
    price_str: nullableString,
    now_cost_str: nullableString,
  })
  .passthrough();

export const RankedTransferSchema = z
  .object({
    player_out: RecommendationPlayerRefSchema,
    player_in: RecommendationPlayerRefSchema,
    transfer_cost_pts: z.number().default(0),
    net_projected_xp: z.number().default(0),
    delta_vs_roll: z.number().default(0),
    net_gain_after_ft_option: nullableNumber,
  })
  .passthrough();

export const RollVsTransferSchema = z
  .object({
    target_gameweek: nullableNumber,
    mode: nullableString,
    horizon_gameweeks: z.array(z.number()).optional(),
    recommendation: z
      .object({
        recommended_action: z.string(),
        explanation: nullableString,
        details: z
          .object({
            player_out: RecommendationPlayerRefSchema.nullable().optional(),
            player_in: RecommendationPlayerRefSchema.nullable().optional(),
            delta_vs_roll: nullableNumber,
            immediate_delta_vs_roll: nullableNumber,
            transfer_cost_pts: nullableNumber,
            resulting_bank_str: nullableString,
            net_projected_xp: nullableNumber,
            projected_starting_xi_xp: nullableNumber,
            ft_option_value: nullableNumber,
            net_gain_after_ft_option: nullableNumber,
            captain: nullableString,
            formation: nullableString,
          })
          .passthrough()
          .optional(),
      })
      .passthrough()
      .nullable()
      .optional(),
    roll_baseline: z
      .object({
        net_projected_xp: nullableNumber,
        immediate_gw_xp: nullableNumber,
        resulting_bank_str: nullableString,
        resulting_free_transfers: nullableNumber,
        ft_option_value: nullableNumber,
        captain: nullableString,
        formation: nullableString,
      })
      .passthrough()
      .optional(),
    ranked_transfers: z.array(RankedTransferSchema).optional(),
    performance_metrics: z
      .object({
        total_candidates_evaluated: nullableNumber,
        total_candidates_generated: nullableNumber,
        computation_time_seconds: nullableNumber,
      })
      .passthrough()
      .optional(),
  })
  .passthrough();

export const SquadCompareSchema = z
  .object({
    mode: nullableString,
    comparison: z
      .object({
        actual_fpl_squad_starting_xp: nullableNumber,
        editable_draft_starting_xp: nullableNumber,
        my_squad_starting_xp: nullableNumber,
        optimal_squad_total_xi_xp: nullableNumber,
        optimal_squad_starting_xp: nullableNumber,
        xp_gain_with_captain_vs_draft: nullableNumber,
        draft_vs_actual_xp_delta: nullableNumber,
        editable_draft_is_modified: nullableBool,
        transfers_required_count: nullableNumber,
        transfers_out: z.array(RecommendationPlayerRefSchema).optional(),
        transfers_in: z.array(RecommendationPlayerRefSchema).optional(),
        recommended_transfer: z
          .object({
            sell: RecommendationPlayerRefSchema,
            buy: RecommendationPlayerRefSchema,
            bank_after_str: nullableString,
            gw_xp_gain: z.number(),
          })
          .passthrough()
          .nullable()
          .optional(),
        actionable_1ft_recommendation: z
          .object({
            sell: RecommendationPlayerRefSchema,
            buy: RecommendationPlayerRefSchema,
            bank_after_str: nullableString,
            gw_xp_gain: z.number(),
          })
          .passthrough()
          .nullable()
          .optional(),
      })
      .passthrough(),
  })
  .passthrough();

export const UpcomingOutlookGwSchema = z
  .object({
    gw: z.number(),
    status: nullableString,
    is_blank: nullableBool,
    is_double: nullableBool,
    opponent: nullableString,
    display: nullableString,
    gw_total_xp: nullableNumber,
    projected_xp: nullableNumber,
    expected_points: nullableNumber,
    xp: nullableNumber,
    difficulty: nullableNumber,
    fixture_xp_mode: nullableString,
    fixtures: z
      .array(
        z
          .object({
            opponent_short: nullableString,
            opponent: nullableString,
            is_home: nullableBool,
            difficulty: nullableNumber,
            display: nullableString,
            projected_xp: nullableNumber,
          })
          .passthrough(),
      )
      .optional(),
  })
  .passthrough();

export const PlayerDetailSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    full_name: nullableString,
    position: z.string(),
    team_id: nullableNumber,
    team_name: z.string(),
    team_full_name: nullableString,
    now_cost: nullableNumber,
    price_str: nullableString,
    status: nullableString,
    chance_of_playing: nullableNumber,
    news: nullableString,
    selected_by_percent: z.union([z.string(), z.number(), z.null()]).optional(),
    next_gw_xp: nullableNumber,
    next_gw_xmins: nullableNumber,
    total_points: nullableNumber,
    expected_goals: nullableNumber,
    expected_assists: nullableNumber,
    defensive_contributions: nullableNumber,
    clean_sheet_status: nullableString,
    form: z.union([z.string(), z.number(), z.null()]).optional(),
    upcoming_gw_outlook: z.array(UpcomingOutlookGwSchema).optional(),
    upcoming_fixtures: z.array(UpcomingOutlookGwSchema).optional(),
    model_projections: z
      .object({
        target_gw: nullableNumber,
        expected_points: nullableNumber,
        expected_minutes: nullableNumber,
        expected_goals: nullableNumber,
        expected_assists: nullableNumber,
        clean_sheet_probability: nullableNumber,
        clean_sheet_status: nullableString,
        defcon_expected_points: nullableNumber,
      })
      .passthrough()
      .optional(),
    observed_season_stats: z
      .object({
        season_total_points: nullableNumber,
        minutes: nullableNumber,
        goals_scored: nullableNumber,
        assists: nullableNumber,
        bonus: nullableNumber,
        clean_sheets: nullableNumber,
        expected_goals: nullableNumber,
        expected_assists: nullableNumber,
        defensive_contributions: nullableNumber,
        form: z.union([z.string(), z.number(), z.null()]).optional(),
      })
      .passthrough()
      .optional(),
    historical_points: z
      .array(
        z
          .object({
            gw: z.number(),
            opponent: nullableString,
            actual_points: nullableNumber,
            minutes: nullableNumber,
            goals: nullableNumber,
            assists: nullableNumber,
            bonus: nullableNumber,
            source: nullableString,
          })
          .passthrough(),
      )
      .optional(),
  })
  .passthrough();

export const ExplorerPlayerSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: nullableString,
    element_type: nullableString,
    team_id: nullableNumber,
    team_name: nullableString,
    now_cost: nullableNumber,
    price: nullableNumber,
    price_str: nullableString,
    now_cost_str: nullableString,
    gw_xp: nullableNumber,
    next_gw_xp: nullableNumber,
    total_xp: nullableNumber,
    expected_points_gw: nullableNumber,
    expected_points: nullableNumber,
    fixture_display: nullableString,
    next_fixture: nullableString,
    opponent: nullableString,
    next_3_fixtures: z
      .array(
        z
          .object({
            opponent: nullableString,
            is_blank: nullableBool,
            difficulty: nullableNumber,
          })
          .passthrough(),
      )
      .optional(),
  })
  .passthrough();

export const ExplorerPlayersResponseSchema = z.union([
  z.array(ExplorerPlayerSchema),
  z
    .object({
      players: z.array(ExplorerPlayerSchema),
    })
    .passthrough()
    .transform((obj) => obj.players),
]);

export const HealthResponseSchema = z
  .object({
    status: z.string(),
  })
  .passthrough();

export const TransferPlanFixtureSchema = z
  .object({
    gw: z.number(),
    label: z.string(),
    difficulty: z.number().default(3),
    is_blank: z.boolean().default(false),
    is_double: z.boolean().default(false),
  })
  .passthrough();

export const TransferPlanPlayerOutSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_id: nullableNumber,
    team_short: z.string().default(''),
    market_price: nullableNumber,
    market_price_str: nullableString,
    selling_price: z.number().default(0),
    selling_price_str: z.string().default('£0.0m'),
    status: nullableString,
    chance_of_playing: nullableNumber,
    news: nullableString,
    gw0_xp: z.number().default(0),
    horizon_xp: z.number().default(0),
    gw0_xmins: z.number().default(0),
    fixtures: z.array(TransferPlanFixtureSchema).default([]),
    avg_fdr: nullableNumber,
  })
  .passthrough();

export const TransferPlanPlayerInSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_id: nullableNumber,
    team_short: z.string().default(''),
    buying_price: z.number().default(0),
    buying_price_str: z.string().default('£0.0m'),
    status: nullableString,
    chance_of_playing: nullableNumber,
    news: nullableString,
    gw0_xp: z.number().default(0),
    horizon_xp: z.number().default(0),
    gw0_xmins: z.number().default(0),
    fixtures: z.array(TransferPlanFixtureSchema).default([]),
    avg_fdr: nullableNumber,
  })
  .passthrough();

export const TransferPlanLegSchema = z
  .object({
    position: z.string(),
    player_out: TransferPlanPlayerOutSchema,
    player_in: TransferPlanPlayerInSchema,
    cash_delta: z.number().default(0),
    cash_delta_str: z.string().default('£0.0m'),
    horizon_xp_delta: z.number().default(0),
    gw0_xp_delta: z.number().default(0),
    why_out: z.string().default(''),
    why_in: z.string().default(''),
    interaction_note: nullableString,
  })
  .passthrough();

export const TransferPlanCaptainRefSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
  })
  .passthrough();

export const TransferPlanStrategySchema = z
  .object({
    plan_id: z.string(),
    strategy_label: z.string(),
    is_unlimited_chip_plan: z.boolean().default(false),
    num_transfers: z.number(),
    free_transfers_used: z.number().default(0),
    paid_transfers: z.number().default(0),
    transfer_hit_cost_pts: z.number().default(0),
    free_transfers_remaining_now: z.number().default(0),
    free_transfers_next_gw: z.number().default(1),
    wasted_ft_at_cap: z.boolean().default(false),
    projected_horizon_xp: z.number().default(0),
    projected_raw_sum_xp: nullableNumber,
    immediate_gw_xp: z.number().default(0),
    gross_xp_gain: z.number().default(0),
    net_xp_gain: z.number().default(0),
    bench_utility_gain: z.number().default(0),
    flexibility_value_xp: z.number().default(0),
    flexibility_delta_vs_roll: z.number().default(0),
    decision_score_vs_roll: z.number().default(0),
    immediate_gw_net_gain: z.number().default(0),
    resulting_bank: z.number().default(0),
    resulting_bank_str: z.string().default('£0.0m'),
    captain: TransferPlanCaptainRefSchema.nullable().optional(),
    vice_captain: TransferPlanCaptainRefSchema.nullable().optional(),
    formation: nullableString,
    captain_changed: z.boolean().default(false),
    formation_changed: z.boolean().default(false),
    resulting_squad_ids: z.array(z.number()).default([]),
    resulting_starter_ids: z.array(z.number()).default([]),
    resulting_bench_ids: z.array(z.number()).default([]),
    transfers: z.array(TransferPlanLegSchema).default([]),
    rank: z.number().optional(),
    is_recommended: z.boolean().optional(),
    reasons: z.array(z.string()).optional(),
    why_fewer_or_roll: nullableString,
    conviction: nullableString,
    conviction_label: nullableString,
    margin_over_runner_up: nullableNumber,
  })
  .passthrough();

export const TransferAllowanceSchema = z
  .object({
    fpl_entry_id: nullableNumber,
    squad_source: nullableString,
    free_transfers: z.number().default(0),
    bank: z.number().default(0),
    bank_str: z.string().default('£0.0m'),
    squad_value: z.number().default(0),
    squad_value_str: z.string().default('£100.0m'),
    selling_value: z.number().default(0),
    selling_value_str: z.string().default('£100.0m'),
    active_chip: nullableString,
    available_chips: z.array(z.string()).default([]),
    used_chips: z.array(z.string()).default([]),
    hit_exposure_summary: nullableString,
    confirmed_transfers_current_gw: z.number().default(0),
    pending_draft_transfers_count: z.number().default(0),
    pending_draft_hit_pts: z.number().default(0),
    next_deadline_utc: nullableString,
  })
  .passthrough();

export const TransferFlexibilityValuationSchema = z
  .object({
    per_ft_base_value_xp: z.number().default(0),
    horizon_scale: z.number().default(0),
    assumptions: nullableString,
    squad_signals: z
      .object({
        flagged_or_doubtful_players: z.number().default(0),
        low_xmins_starters: z.number().default(0),
        upcoming_blanks_in_next_2_gws: z.number().default(0),
        upcoming_tough_fdr_slots: z.number().default(0),
      })
      .passthrough()
      .optional(),
  })
  .passthrough();

export const TransferPlannerResponseSchema = z
  .object({
    status: z.string().default('OK'),
    message: nullableString,
    target_gameweek: nullableNumber,
    current_gameweek: nullableNumber,
    mode: z.string().default('MEDIUM_TERM'),
    horizon_label: nullableString,
    horizon_gameweeks: z.array(z.number()).default([]),
    transfer_allowance: TransferAllowanceSchema.optional(),
    recommended_plan: TransferPlanStrategySchema.nullable().optional(),
    runner_up_plan: TransferPlanStrategySchema.nullable().optional(),
    conviction: nullableString,
    conviction_label: nullableString,
    margin_over_runner_up: nullableNumber,
    reasons: z.array(z.string()).default([]),
    why_fewer_or_roll: nullableString,
    alternative_plans: z.array(TransferPlanStrategySchema).default([]),
    flexibility_valuation: TransferFlexibilityValuationSchema.nullable().optional(),
    performance_metrics: z
      .object({
        candidate_pool_size: nullableNumber,
        plans_evaluated: nullableNumber,
        computation_time_seconds: nullableNumber,
      })
      .passthrough()
      .optional(),
  })
  .passthrough();

export const LineupRiskPlayerSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_short: z.string().default(''),
    fixture_display: z.string().default('TBD'),
    avg_fdr: nullableNumber,
    is_double_gw: z.boolean().default(false),
    is_blank_gw: z.boolean().default(false),
    is_available: z.boolean().default(true),
    availability_tier: z.string().default('NAILED'),
    minutes_risk: z.string().default('Low'),
    gw_xp: z.number().default(0),
    gw_xmins: z.number().default(0),
    p_play: z.number().default(0),
    p_start: z.number().default(0),
    p_60_plus: z.number().default(0),
    p_zero: z.number().default(0),
    floor_xp: z.number().default(0),
    upside_xp: z.number().default(0),
    p_attacking_return: z.number().default(0),
    p_blank_return: z.number().default(0),
    projection_missing: z.boolean().default(false),
  })
  .passthrough();

export const LineupBenchSlotSchema = z
  .object({
    slot_position: z.number(),
    slot_label: z.string(),
    player_id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_short: z.string().default(''),
    fixture_display: z.string().default('TBD'),
    gw_xp: z.number().default(0),
    p_play: z.number().default(0),
    p_start: z.number().default(0),
    gw_xmins: z.number().default(0),
    availability_tier: z.string().default('NAILED'),
    est_activation_prob: nullableNumber,
    reason: z.string().default(''),
  })
  .passthrough();

export const LineupBenchOrderSchema = z
  .object({
    bench_ids: z.array(z.number()).default([]),
    slots: z.array(LineupBenchSlotSchema).default([]),
    gk_sub_ev: z.number().default(0),
    outfield_sub_ev: z.number().default(0),
    total_auto_sub_ev: z.number().default(0),
  })
  .passthrough();

export const LineupCaptainCardSchema = z
  .object({
    player_id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_short: z.string().default(''),
    fixture_display: z.string().default('TBD'),
    avg_fdr: nullableNumber,
    is_double_gw: z.boolean().default(false),
    gw_xp: z.number().default(0),
    captain_bonus_xp: z.number().default(0),
    gw_xmins: z.number().default(0),
    p_play: z.number().default(0),
    p_start: z.number().default(0),
    p_60_plus: z.number().default(0),
    p_zero: z.number().default(0),
    minutes_risk: z.string().default('Low'),
    floor_xp: z.number().default(0),
    upside_xp: z.number().default(0),
    p_attacking_return: z.number().default(0),
    p_blank_return: z.number().default(0),
    role_tag: z.string().default(''),
    rationale: z.string().default(''),
  })
  .passthrough();

export const LineupCaptaincySchema = z
  .object({
    recommended_captain: LineupCaptainCardSchema,
    recommended_vice_captain: LineupCaptainCardSchema,
    highest_xp_captain_id: z.number(),
    lower_risk_captain: LineupCaptainCardSchema.nullable().optional(),
    higher_upside_captain: LineupCaptainCardSchema.nullable().optional(),
    alternatives: z.array(LineupCaptainCardSchema).default([]),
    margin_over_runner_up: z.number().default(0),
    conviction: z.string().default('MODERATE'),
    conviction_label: z.string().default('Moderate edge'),
    captain_gain_vs_current: z.number().default(0),
    captain_changed: z.boolean().default(false),
    vice_captain_changed: z.boolean().default(false),
    vc_backup_ev: z.number().default(0),
    triple_captain_active: z.boolean().default(false),
  })
  .passthrough();

export const LineupChangeItemSchema = z
  .object({
    player_in_id: z.number(),
    player_in_name: z.string(),
    player_in_pos: z.string(),
    player_in_xp: z.number().default(0),
    player_in_fixture: z.string().default(''),
    player_out_id: z.number(),
    player_out_name: z.string(),
    player_out_pos: z.string(),
    player_out_xp: z.number().default(0),
    player_out_fixture: z.string().default(''),
    xp_delta: z.number().default(0),
    reason: z.string().default(''),
  })
  .passthrough();

export const LineupFormationOptionSchema = z
  .object({
    rank: z.number().default(1),
    is_recommended: z.boolean().default(false),
    formation: z.string(),
    starter_ids: z.array(z.number()).default([]),
    bench_ids: z.array(z.number()).default([]),
    starters: z.array(LineupRiskPlayerSchema).default([]),
    bench_order: LineupBenchOrderSchema,
    captain_id: z.number(),
    captain_name: z.string(),
    vice_captain_id: z.number(),
    vice_captain_name: z.string(),
    starting_xi_base_xp: z.number().default(0),
    captain_bonus_xp: z.number().default(0),
    total_projected_xp: z.number().default(0),
    auto_sub_ev: z.number().default(0),
    effective_expected_xp: z.number().default(0),
    delta_projected_xp_vs_current: z.number().default(0),
    delta_effective_xp_vs_current: z.number().default(0),
    delta_vs_best_effective_xp: z.number().default(0),
    promoted_to_xi_ids: z.array(z.number()).default([]),
    benched_from_xi_ids: z.array(z.number()).default([]),
    captaincy: LineupCaptaincySchema.optional(),
    lineup_changes: z.array(LineupChangeItemSchema).optional(),
    xi_changed: z.boolean().optional(),
    bench_order_changed: z.boolean().optional(),
    any_change_recommended: z.boolean().optional(),
    headline: nullableString,
  })
  .passthrough();

export const LineupIntelligenceResponseSchema = z
  .object({
    status: z.string().default('OK'),
    message: nullableString,
    target_gameweek: nullableNumber,
    current_gameweek: nullableNumber,
    squad_source: nullableString,
    active_chip: nullableString,
    current_lineup: z
      .object({
        formation: z.string(),
        starter_ids: z.array(z.number()).default([]),
        bench_ids: z.array(z.number()).default([]),
        captain_id: nullableNumber,
        captain_name: nullableString,
        vice_captain_id: nullableNumber,
        vice_captain_name: nullableString,
        starting_xi_base_xp: z.number().default(0),
        captain_bonus_xp: z.number().default(0),
        total_projected_xp: z.number().default(0),
        auto_sub_ev: z.number().default(0),
        effective_expected_xp: z.number().default(0),
      })
      .passthrough()
      .nullable()
      .optional(),
    recommended_lineup: LineupFormationOptionSchema.nullable().optional(),
    alternative_formation: LineupFormationOptionSchema.nullable().optional(),
    formation_options: z.array(LineupFormationOptionSchema).default([]),
    squad_risk_profiles: z.array(LineupRiskPlayerSchema).default([]),
    uncertainty_disclosure: nullableString,
    warnings: z.array(z.string()).default([]),
    performance_metrics: z
      .object({
        formations_evaluated: nullableNumber,
        computation_time_seconds: nullableNumber,
      })
      .passthrough()
      .optional(),
  })
  .passthrough();

export const ClassicLeagueSummarySchema = z
  .object({
    id: z.number(),
    name: z.string(),
    league_type: z.string().default('x'),
    is_private: z.boolean().default(true),
    entry_rank: nullableNumber,
    entry_last_rank: nullableNumber,
    rank_movement: z.number().default(0),
    rank_count: nullableNumber,
    start_event: z.number().default(1),
  })
  .passthrough();

export const MiniLeaguePlayerRefSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    position: z.string().default('MID'),
    team_short: z.string().default(''),
    price_str: z.string().default('£0.0m'),
    gw_xp: z.number().default(0),
    horizon_xp: z.number().default(0),
    rival_own_count: nullableNumber,
    rival_own_pct: nullableNumber,
    rival_cap_count: nullableNumber,
    rival_cap_pct: nullableNumber,
    owned_by_user: nullableBool,
    multiplier: nullableNumber,
  })
  .passthrough();

export const RivalProfileSchema = z
  .object({
    entry_id: z.number(),
    entry_name: z.string(),
    player_name: z.string(),
    rank: z.number(),
    last_rank: nullableNumber,
    rank_movement: z.number().default(0),
    total_points: z.number().default(0),
    event_total: z.number().default(0),
    points_gap_vs_user: z.number().default(0),
    relation: z.string().default('RIVAL'),
    picks_gw: nullableNumber,
    picks_available: z.boolean().default(false),
    history_available: z.boolean().default(false),
    picks_source_status: z.string().default('UNAVAILABLE'),
    history_source_status: z.string().default('UNAVAILABLE'),
    data_status_note: nullableString,
    overlap_count: nullableNumber,
    overlap_pct: nullableNumber,
    shared_players: z.array(MiniLeaguePlayerRefSchema).default([]),
    rival_threats: z.array(MiniLeaguePlayerRefSchema).default([]),
    user_differentials: z.array(MiniLeaguePlayerRefSchema).default([]),
    captain: MiniLeaguePlayerRefSchema.nullable().optional(),
    vice_captain: MiniLeaguePlayerRefSchema.nullable().optional(),
    active_chip_confirmed_gw: nullableString,
    gw_transfers_made: nullableNumber,
    gw_hits_taken: nullableNumber,
    used_chips: z
      .array(
        z
          .object({
            chip: z.string(),
            label: z.string(),
            event: z.number(),
          })
          .passthrough(),
      )
      .default([]),
    remaining_chips: z.array(z.string()).default([]),
    recent_gw_points: z
      .array(
        z
          .object({
            gw: z.number(),
            points: z.number(),
            transfers: z.number().default(0),
            hit: z.number().default(0),
          })
          .passthrough(),
      )
      .default([]),
    recent_transfers_3gw: nullableNumber,
  })
  .passthrough();

export const MiniLeagueTransferLegSchema = z
  .object({
    position: z.string(),
    player_out_id: z.number(),
    player_out_name: z.string(),
    player_out_price: z.string().default('£0.0m'),
    player_out_rival_own_pct: z.number().default(0),
    player_in_id: z.number(),
    player_in_name: z.string(),
    player_in_price: z.string().default('£0.0m'),
    player_in_rival_own_pct: z.number().default(0),
    horizon_xp_delta: z.number().default(0),
  })
  .passthrough();

export const MiniLeagueTransferOptionSchema = z
  .object({
    tag: z.string(),
    strategy_label: z.string(),
    num_transfers: z.number().default(0),
    transfer_hit_cost_pts: z.number().default(0),
    gross_xp_gain: z.number().default(0),
    net_xp_gain: z.number().default(0),
    resulting_bank_str: z.string().default('£0.0m'),
    free_transfers_next_gw: z.number().default(1),
    avg_incoming_rival_own_pct: z.number().default(0),
    differential_legs_count: z.number().default(0),
    shield_legs_count: z.number().default(0),
    starter_ids: z.array(z.number()).default([]),
    captain_id: nullableNumber,
    vice_captain_id: nullableNumber,
    strategic_score: nullableNumber,
    xp_tradeoff_vs_general: nullableNumber,
    transfers: z.array(MiniLeagueTransferLegSchema).default([]),
  })
  .passthrough();

export const MiniLeagueCaptainCandidateSchema = z
  .object({
    player_id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_short: z.string().default(''),
    fixture_display: z.string().default(''),
    is_double_gw: z.boolean().default(false),
    gw_xp: z.number().default(0),
    xp_vs_general_captain: z.number().default(0),
    p_start: z.number().default(0),
    p_play: z.number().default(0),
    gw_xmins: z.number().default(0),
    minutes_risk: z.string().default('Low'),
    floor_xp: z.number().default(0),
    upside_xp: z.number().default(0),
    p_attacking_return: z.number().default(0),
    rival_own_pct: z.number().default(0),
    rival_cap_pct: z.number().default(0),
    strategic_role: z.string().default('Balanced pick'),
    strategic_score: z.number().default(0),
  })
  .passthrough();

export const MiniLeagueStrategyResponseSchema = z
  .object({
    status: z.string().default('OK'),
    message: nullableString,
    fpl_entry_id: nullableNumber,
    confirmed_gameweek: nullableNumber,
    target_gameweek: nullableNumber,
    remaining_gameweeks: nullableNumber,
    leagues: z.array(ClassicLeagueSummarySchema).default([]),
    league_overview: z
      .object({
        league_id: z.number(),
        league_name: z.string(),
        league_type: z.string().default('x'),
        user_rank: nullableNumber,
        user_last_rank: nullableNumber,
        rank_movement: z.number().default(0),
        user_total_points: z.number().default(0),
        gap_to_leader: nullableNumber,
        gap_to_next_above: nullableNumber,
        lead_over_next_below: nullableNumber,
        leader: z
          .object({
            entry_id: z.number(),
            entry_name: z.string(),
            player_name: z.string(),
            total_points: z.number(),
          })
          .passthrough()
          .nullable()
          .optional(),
        next_rival_above: z
          .object({
            entry_id: z.number(),
            entry_name: z.string(),
            player_name: z.string(),
            rank: z.number(),
            total_points: z.number(),
          })
          .passthrough()
          .nullable()
          .optional(),
        next_rival_below: z
          .object({
            entry_id: z.number(),
            entry_name: z.string(),
            player_name: z.string(),
            rank: z.number(),
            total_points: z.number(),
          })
          .passthrough()
          .nullable()
          .optional(),
      })
      .passthrough()
      .optional(),
    strategy_context: z
      .object({
        requested_mode: z.string(),
        recommended_mode: z.string(),
        active_mode: z.string(),
        posture_rationale: z.string(),
        is_defending: z.boolean().default(false),
      })
      .passthrough()
      .optional(),
    rival_intelligence: z
      .object({
        picks_gw: nullableNumber,
        picks_note: nullableString,
        rivals_selected_count: z.number().default(0),
        rivals_picks_available: z.number().default(0),
        rivals_picks_missing: z.number().default(0),
        rivals_history_available: z.number().default(0),
        avg_overlap_pct: nullableNumber,
        top_rival_threats: z.array(MiniLeaguePlayerRefSchema).default([]),
        top_user_differentials: z.array(MiniLeaguePlayerRefSchema).default([]),
        captain_exposure: z.array(MiniLeaguePlayerRefSchema).default([]),
        rivals: z.array(RivalProfileSchema).default([]),
      })
      .passthrough()
      .optional(),
    transfer_comparison: z
      .object({
        available: z.boolean().default(false),
        reason: nullableString,
        horizon_mode: nullableString,
        horizon_label: nullableString,
        general_recommendation: MiniLeagueTransferOptionSchema.nullable().optional(),
        mini_league_recommendation: MiniLeagueTransferOptionSchema.nullable().optional(),
        differs_from_general: z.boolean().default(false),
        why_they_differ: nullableString,
        risk_note: nullableString,
        strategic_options: z.array(MiniLeagueTransferOptionSchema).default([]),
      })
      .passthrough()
      .optional(),
    captaincy_comparison: z
      .object({
        available: z.boolean().default(false),
        reason: nullableString,
        general_captain: MiniLeagueCaptainCandidateSchema.nullable().optional(),
        mini_league_captain: MiniLeagueCaptainCandidateSchema.nullable().optional(),
        differs_from_general: z.boolean().default(false),
        why_they_differ: nullableString,
        risk_note: nullableString,
        conviction_label: nullableString,
        candidates: z.array(MiniLeagueCaptainCandidateSchema).default([]),
      })
      .passthrough()
      .optional(),
    data_freshness: z
      .object({
        source_status: z.string().default('UNAVAILABLE'),
        fetched_at_utc: nullableString,
        rivals_picks_available: z.number().default(0),
        rivals_picks_missing: z.number().default(0),
        warnings: z.array(z.string()).default([]),
      })
      .passthrough()
      .optional(),
    warnings: z.array(z.string()).optional(),
  })
  .passthrough();
