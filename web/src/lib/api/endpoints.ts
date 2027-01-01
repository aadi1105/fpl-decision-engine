import type { components, paths } from '@/types/api.generated';
import type {
  ApplyDraftLineupRequest,
  ApplyDraftPlanRequest,
  ExplorerPlayer,
  GameweekItem,
  HealthResponse,
  LineupIntelligenceResponse,
  MiniLeagueStrategyMode,
  MiniLeagueStrategyResponse,
  PlayerDetailResponse,
  RollVsTransferResponse,
  SeasonHistoryResponse,
  SeasonStateResponse,
  SquadCompareResponse,
  TransferPlanHorizonMode,
  TransferPlannerResponse,
  TransferPreviewResponse,
  UserSquadResponse,
} from '@/types/domain';
import {
  ExplorerPlayersResponseSchema,
  GameweeksListSchema,
  HealthResponseSchema,
  LineupIntelligenceResponseSchema,
  MiniLeagueStrategyResponseSchema,
  PlayerDetailSchema,
  RollVsTransferSchema,
  SeasonHistorySchema,
  SeasonStateSchema,
  SquadCompareSchema,
  TransferPlannerResponseSchema,
  TransferPreviewSchema,
  UserSquadResponseSchema,
} from '@/types/schemas';
import { apiFetch } from './client';

/**
 * Compile-time contracts tying endpoint paths and request bodies directly to
 * FastAPI's generated OpenAPI schema (`api.generated.ts`), combined with Zod
 * runtime validation for endpoints whose OpenAPI responses currently emit `unknown`.
 */
export type ApiPath = keyof paths;
export type DraftTransferRequest = components['schemas']['DraftTransferRequest'];
export type UserSquadUpdateRequest = components['schemas']['UserSquadUpdateRequest'];
export type OptimizationRequest = components['schemas']['OptimizationRequest'];

export const apiEndpoints = {
  getHealth(signal?: AbortSignal): Promise<HealthResponse> {
    const path: ApiPath = '/health';
    return apiFetch(path, { signal, schema: HealthResponseSchema });
  },

  getSeasonState(options?: {
    signal?: AbortSignal;
  }): Promise<SeasonStateResponse> {
    const path: ApiPath = '/api/v1/season/state';
    return apiFetch(path, {
      signal: options?.signal,
      schema: SeasonStateSchema,
    });
  },

  syncSeasonNow(signal?: AbortSignal): Promise<Record<string, unknown>> {
    const path: ApiPath = '/api/v1/season/sync';
    return apiFetch<Record<string, unknown>>(path, {
      method: 'POST',
      signal,
    });
  },

  getGameweeks(signal?: AbortSignal): Promise<GameweekItem[]> {
    const path: ApiPath = '/api/v1/gameweeks';
    return apiFetch(path, { signal, schema: GameweeksListSchema });
  },

  getUserSquadDraft(signal?: AbortSignal): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad';
    return apiFetch(path, { signal, schema: UserSquadResponseSchema });
  },

  getUserSquadOfficial(signal?: AbortSignal): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad/official';
    return apiFetch(path, { signal, schema: UserSquadResponseSchema });
  },

  getUserSquadGameweek(gw: number, signal?: AbortSignal): Promise<UserSquadResponse> {
    return apiFetch(`/api/v1/user-squad/gameweek/${gw}`, {
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  updateUserSquad(
    payload: UserSquadUpdateRequest,
    signal?: AbortSignal,
  ): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad';
    return apiFetch(path, {
      method: 'POST',
      body: payload,
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  previewDraftTransfer(
    payload: DraftTransferRequest,
    signal?: AbortSignal,
  ): Promise<TransferPreviewResponse> {
    const path: ApiPath = '/api/v1/user-squad/draft/transfer-preview';
    return apiFetch(path, {
      method: 'POST',
      body: payload,
      signal,
      schema: TransferPreviewSchema,
    });
  },

  applyDraftTransfer(
    payload: DraftTransferRequest,
    signal?: AbortSignal,
  ): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad/draft/transfer';
    return apiFetch(path, {
      method: 'POST',
      body: payload,
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  applyDraftPlan(
    payload: ApplyDraftPlanRequest,
    signal?: AbortSignal,
  ): Promise<UserSquadResponse> {
    return apiFetch('/api/v1/user-squad/draft/apply-plan', {
      method: 'POST',
      body: payload,
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  applyDraftLineup(
    payload: ApplyDraftLineupRequest,
    signal?: AbortSignal,
  ): Promise<UserSquadResponse> {
    return apiFetch('/api/v1/user-squad/draft/apply-lineup', {
      method: 'POST',
      body: payload,
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  undoLastDraftTransfer(signal?: AbortSignal): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad/draft/undo-transfer';
    return apiFetch(path, {
      method: 'POST',
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  resetDraftToConfirmed(signal?: AbortSignal): Promise<UserSquadResponse> {
    const path: ApiPath = '/api/v1/user-squad/reset-to-confirmed';
    return apiFetch(path, {
      method: 'POST',
      signal,
      schema: UserSquadResponseSchema,
    });
  },

  getSeasonHistory(signal?: AbortSignal): Promise<SeasonHistoryResponse> {
    const path: ApiPath = '/api/v1/user-squad/season-history';
    return apiFetch(path, { signal, schema: SeasonHistorySchema });
  },

  getRollVsTransferDecision(
    options: {
      mode?: string;
      useDraft?: boolean;
      targetGw?: number | null;
      signal?: AbortSignal;
    } = {},
  ): Promise<RollVsTransferResponse> {
    const path: ApiPath = '/api/v1/decision/roll-vs-transfer';
    return apiFetch(path, {
      query: {
        mode: options.mode ?? 'MEDIUM_TERM',
        use_draft: options.useDraft ? 'true' : 'false',
        target_gw: options.targetGw ?? undefined,
      },
      signal: options.signal,
      schema: RollVsTransferSchema,
    });
  },

  getTransferPlanner(
    options: {
      mode?: TransferPlanHorizonMode;
      useDraft?: boolean;
      targetGw?: number | null;
      includeHits?: boolean;
      signal?: AbortSignal;
    } = {},
  ): Promise<TransferPlannerResponse> {
    return apiFetch('/api/v1/decision/transfer-planner', {
      query: {
        mode: options.mode ?? 'MEDIUM_TERM',
        use_draft: options.useDraft ? 'true' : 'false',
        target_gw: options.targetGw ?? undefined,
        include_hits: options.includeHits === false ? 'false' : 'true',
      },
      signal: options.signal,
      schema: TransferPlannerResponseSchema,
    });
  },

  getLineupIntelligence(
    options: {
      useDraft?: boolean;
      targetGw?: number | null;
      signal?: AbortSignal;
    } = {},
  ): Promise<LineupIntelligenceResponse> {
    return apiFetch('/api/v1/decision/lineup-intelligence', {
      query: {
        use_draft: options.useDraft === false ? 'false' : 'true',
        target_gw: options.targetGw ?? undefined,
      },
      signal: options.signal,
      schema: LineupIntelligenceResponseSchema,
    });
  },

  getMiniLeagueStrategy(
    options: {
      leagueId?: number | null;
      strategyMode?: MiniLeagueStrategyMode;
      horizonMode?: TransferPlanHorizonMode;
      useDraft?: boolean;
      forceRefresh?: boolean;
      signal?: AbortSignal;
    } = {},
  ): Promise<MiniLeagueStrategyResponse> {
    return apiFetch('/api/v1/mini-league/strategy', {
      query: {
        league_id: options.leagueId ?? undefined,
        strategy_mode: options.strategyMode ?? 'AUTO',
        horizon_mode: options.horizonMode ?? 'MEDIUM_TERM',
        use_draft: options.useDraft === false ? 'false' : 'true',
        force_refresh: options.forceRefresh ? 'true' : undefined,
      },
      signal: options.signal,
      schema: MiniLeagueStrategyResponseSchema,
    });
  },

  compareUserSquad(mode = 'MEDIUM_TERM', signal?: AbortSignal): Promise<SquadCompareResponse> {
    const path: ApiPath = '/api/v1/user-squad/compare';
    return apiFetch(path, {
      method: 'POST',
      query: { mode },
      signal,
      schema: SquadCompareSchema,
    });
  },

  getPlayerDetail(playerId: number, signal?: AbortSignal): Promise<PlayerDetailResponse> {
    return apiFetch(`/api/v1/players/${playerId}/detail`, {
      signal,
      schema: PlayerDetailSchema,
    });
  },

  getPlayersPool(signal?: AbortSignal): Promise<ExplorerPlayer[]> {
    const path: ApiPath = '/api/v1/players';
    return apiFetch(path, { signal, schema: ExplorerPlayersResponseSchema });
  },

  getExplorerPlayers(options?: {
    position?: string;
    signal?: AbortSignal;
  }): Promise<ExplorerPlayer[]> {
    const path: ApiPath = '/api/v1/players/explorer';
    return apiFetch(path, {
      query: options?.position ? { position: options.position } : undefined,
      signal: options?.signal,
      schema: ExplorerPlayersResponseSchema,
    });
  },
} as const;
