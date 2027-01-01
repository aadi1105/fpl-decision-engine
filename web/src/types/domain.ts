import type { z } from 'zod';
import type {
  ClassicLeagueSummarySchema,
  DemoBannerSchema,
  DraftChangesSchema,
  DraftChangeSummarySchema,
  ExplorerPlayerSchema,
  GameweekFixtureSchema,
  GameweekItemSchema,
  HealthResponseSchema,
  LastDraftTransferSchema,
  LineupBenchOrderSchema,
  LineupBenchSlotSchema,
  LineupCaptainCardSchema,
  LineupCaptaincySchema,
  LineupChangeItemSchema,
  LineupFormationOptionSchema,
  LineupIntelligenceResponseSchema,
  LineupRiskPlayerSchema,
  MiniLeagueCaptainCandidateSchema,
  MiniLeaguePlayerRefSchema,
  MiniLeagueStrategyResponseSchema,
  MiniLeagueTransferLegSchema,
  MiniLeagueTransferOptionSchema,
  PlayerDetailSchema,
  RankedTransferSchema,
  RivalProfileSchema,
  RollVsTransferSchema,
  SeasonChipStatusSchema,
  SeasonHistoryRowSchema,
  SeasonHistorySchema,
  SeasonStateSchema,
  SquadCompareSchema,
  SquadPlayerSchema,
  TransferAllowanceSchema,
  TransferFlexibilityValuationSchema,
  TransferPlanFixtureSchema,
  TransferPlanLegSchema,
  TransferPlannerResponseSchema,
  TransferPlanStrategySchema,
  TransferPreviewPlayerSchema,
  TransferPreviewSchema,
  UpcomingOutlookGwSchema,
  UserSquadResponseSchema,
} from './schemas';

/**
 * Domain types derived directly from runtime-validated Zod schemas.
 * All FPL rules, valuations, projections, and scoring remain strictly backend-owned.
 */

export type PositionCode = 'GKP' | 'DEF' | 'MID' | 'FWD';
export type FixtureStatus = 'UPCOMING' | 'LIVE' | 'FINISHED_PROVISIONAL' | 'FINISHED' | 'POSTPONED';
export type CardState = 'upcoming' | 'live' | 'finished';
export type SquadViewMode = 'ACTUAL_FPL' | 'EDITABLE_DRAFT';
export type TransferPlanHorizonMode = 'NEXT_GW' | 'SHORT_TERM' | 'MEDIUM_TERM';
export type MiniLeagueStrategyMode = 'AUTO' | 'DEFENSIVE' | 'BALANCED' | 'AGGRESSIVE';

export type GameweekFixture = z.infer<typeof GameweekFixtureSchema>;
export type SquadPlayer = z.infer<typeof SquadPlayerSchema>;
export type DemoBanner = z.infer<typeof DemoBannerSchema>;
export type SeasonStateResponse = z.infer<typeof SeasonStateSchema>;
export type GameweekItem = z.infer<typeof GameweekItemSchema>;
export type DraftChanges = z.infer<typeof DraftChangesSchema>;
export type DraftChangeSummary = z.infer<typeof DraftChangeSummarySchema>;
export type LastDraftTransfer = z.infer<typeof LastDraftTransferSchema>;
export type UserSquadResponse = z.infer<typeof UserSquadResponseSchema>;
export type TransferPreviewPlayer = z.infer<typeof TransferPreviewPlayerSchema>;
export type TransferPreviewResponse = z.infer<typeof TransferPreviewSchema>;
export type SeasonChipStatus = z.infer<typeof SeasonChipStatusSchema>;
export type SeasonHistoryRow = z.infer<typeof SeasonHistoryRowSchema>;
export type SeasonHistoryResponse = z.infer<typeof SeasonHistorySchema>;
export type RankedTransfer = z.infer<typeof RankedTransferSchema>;
export type RollVsTransferResponse = z.infer<typeof RollVsTransferSchema>;
export type TransferPlanFixture = z.infer<typeof TransferPlanFixtureSchema>;
export type TransferPlanLeg = z.infer<typeof TransferPlanLegSchema>;
export type TransferPlanStrategy = z.infer<typeof TransferPlanStrategySchema>;
export type TransferAllowance = z.infer<typeof TransferAllowanceSchema>;
export type TransferFlexibilityValuation = z.infer<typeof TransferFlexibilityValuationSchema>;
export type TransferPlannerResponse = z.infer<typeof TransferPlannerResponseSchema>;
export type LineupRiskPlayer = z.infer<typeof LineupRiskPlayerSchema>;
export type LineupBenchSlot = z.infer<typeof LineupBenchSlotSchema>;
export type LineupBenchOrder = z.infer<typeof LineupBenchOrderSchema>;
export type LineupCaptainCard = z.infer<typeof LineupCaptainCardSchema>;
export type LineupCaptaincy = z.infer<typeof LineupCaptaincySchema>;
export type LineupChangeItem = z.infer<typeof LineupChangeItemSchema>;
export type LineupFormationOption = z.infer<typeof LineupFormationOptionSchema>;
export type LineupIntelligenceResponse = z.infer<typeof LineupIntelligenceResponseSchema>;
export type ClassicLeagueSummary = z.infer<typeof ClassicLeagueSummarySchema>;
export type MiniLeaguePlayerRef = z.infer<typeof MiniLeaguePlayerRefSchema>;
export type RivalProfile = z.infer<typeof RivalProfileSchema>;
export type MiniLeagueTransferLeg = z.infer<typeof MiniLeagueTransferLegSchema>;
export type MiniLeagueTransferOption = z.infer<typeof MiniLeagueTransferOptionSchema>;
export type MiniLeagueCaptainCandidate = z.infer<typeof MiniLeagueCaptainCandidateSchema>;
export type MiniLeagueStrategyResponse = z.infer<typeof MiniLeagueStrategyResponseSchema>;
export type SquadCompareResponse = z.infer<typeof SquadCompareSchema>;
export type UpcomingOutlookGw = z.infer<typeof UpcomingOutlookGwSchema>;
export type PlayerDetailResponse = z.infer<typeof PlayerDetailSchema>;
export type ExplorerPlayer = z.infer<typeof ExplorerPlayerSchema>;
export type HealthResponse = z.infer<typeof HealthResponseSchema>;

export interface ApplyDraftPlanRequest {
  transfers: Array<{ player_out_id: number; player_in_id: number }>;
  starter_ids?: number[] | null;
  captain_id?: number | null;
  vice_captain_id?: number | null;
}

export interface ApplyDraftLineupRequest {
  starter_ids: number[];
  bench_ids: number[];
  captain_id: number;
  vice_captain_id: number;
}
