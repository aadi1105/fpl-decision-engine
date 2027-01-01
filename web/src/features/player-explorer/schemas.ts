import { z } from 'zod';

const nullableNumber = z.union([z.number(), z.null()]).optional();
const nullableString = z.union([z.string(), z.null()]).optional();
const nullableBool = z.union([z.boolean(), z.null()]).optional();

export const ExplorerSubFixtureSchema = z
  .object({
    fixture_id: nullableNumber,
    club_short: nullableString,
    opponent_short: nullableString,
    opponent: nullableString,
    display: nullableString,
    is_home: nullableBool,
    difficulty: nullableNumber,
    projected_xp: nullableNumber,
  })
  .passthrough();

export const ExplorerNext3FixtureSchema = z
  .object({
    gw: z.number(),
    status: nullableString,
    is_blank: nullableBool,
    is_double: nullableBool,
    display: nullableString,
    opponent: nullableString,
    is_home: nullableBool,
    difficulty: nullableNumber,
    gw_xp: nullableNumber,
    fixtures: z.array(ExplorerSubFixtureSchema).optional(),
  })
  .passthrough();

export const ExplorerPlayerItemSchema = z
  .object({
    id: z.number(),
    web_name: z.string(),
    first_name: nullableString,
    second_name: nullableString,
    position: nullableString,
    element_type: nullableString,
    team_id: nullableNumber,
    team_name: nullableString,
    team_full_name: nullableString,
    now_cost: nullableNumber,
    price_str: nullableString,
    now_cost_str: nullableString,
    total_xp: nullableNumber,
    expected_points_gw: nullableNumber,
    xMins: nullableNumber,
    expected_minutes: nullableNumber,
    total_points: nullableNumber,
    event_points: nullableNumber,
    expected_goals: nullableNumber,
    expected_assists: nullableNumber,
    defensive_contributions: nullableNumber,
    status: nullableString,
    chance_of_playing: nullableNumber,
    next_3_fixtures: z.array(ExplorerNext3FixtureSchema).optional(),
  })
  .passthrough();

export const ExplorerPlayersListSchema = z.union([
  z.array(ExplorerPlayerItemSchema),
  z
    .object({
      players: z.array(ExplorerPlayerItemSchema),
    })
    .passthrough()
    .transform((obj) => obj.players),
]);

export const CurrentGwLeaderItemSchema = z
  .object({
    rank: z.number(),
    id: z.number(),
    web_name: z.string(),
    position: z.string(),
    team_name: z.string(),
    now_cost_str: nullableString,
    actual_gw_points: nullableNumber,
    gw_points_status: nullableString,
    total_points: nullableNumber,
    minutes: nullableNumber,
    goals_scored: nullableNumber,
    assists: nullableNumber,
    clean_sheets: nullableNumber,
    bonus: nullableNumber,
    defensive_contributions: nullableNumber,
  })
  .passthrough();

export const CurrentGwLeadersResponseSchema = z
  .object({
    current_gw: nullableNumber,
    is_available: z.boolean(),
    has_nonzero_gw_points: z.boolean().optional(),
    leaders: z.array(CurrentGwLeaderItemSchema),
  })
  .passthrough();

export type ExplorerSubFixture = z.infer<typeof ExplorerSubFixtureSchema>;
export type ExplorerNext3Fixture = z.infer<typeof ExplorerNext3FixtureSchema>;
export type ExplorerPlayerItem = z.infer<typeof ExplorerPlayerItemSchema>;
export type CurrentGwLeaderItem = z.infer<typeof CurrentGwLeaderItemSchema>;
export type CurrentGwLeadersResponse = z.infer<typeof CurrentGwLeadersResponseSchema>;
