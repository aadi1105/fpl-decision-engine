import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  apiEndpoints,
  type DraftTransferRequest,
  type UserSquadUpdateRequest,
} from '@/lib/api/endpoints';
import { queryKeys } from '@/lib/query/keys';
import type {
  ApplyDraftLineupRequest,
  ApplyDraftPlanRequest,
  TransferPlanHorizonMode,
  UserSquadResponse,
} from '@/types/domain';

export function useSeasonStateQuery() {
  return useQuery({
    queryKey: queryKeys.season.state(),
    queryFn: ({ signal }) => apiEndpoints.getSeasonState({ signal }),
    staleTime: 60_000,
  });
}

export function useGameweeksQuery() {
  return useQuery({
    queryKey: queryKeys.season.gameweeks(),
    queryFn: ({ signal }) => apiEndpoints.getGameweeks(signal),
    staleTime: 5 * 60_000,
  });
}

export function useDraftSquadQuery() {
  return useQuery({
    queryKey: queryKeys.squad.draft(),
    queryFn: ({ signal }) => apiEndpoints.getUserSquadDraft(signal),
    staleTime: 15_000,
  });
}

export function useOfficialSquadQuery() {
  return useQuery({
    queryKey: queryKeys.squad.official(),
    queryFn: ({ signal }) => apiEndpoints.getUserSquadOfficial(signal),
    staleTime: 60_000,
  });
}

const DEFAULT_LIVE_POLL_MS = 60_000;
const MIN_LIVE_POLL_MS = 45_000;

/**
 * Resolve adaptive live-matchday polling interval from the backend's recommended cadence.
 * - Non-live GWs: disabled (`false`).
 * - Live GW with `live_next_poll_seconds === null` (e.g. ALL_FINISHED): disabled (`false`).
 * - Live GW with positive `live_next_poll_seconds`: honors backend cadence (clamped >= 45s).
 * - Live GW before first response: 60s default.
 */
export function resolveLiveSnapshotRefetchInterval(
  isLiveGw: boolean,
  data?: UserSquadResponse | null,
): number | false {
  if (!isLiveGw) return false;
  if (data && Object.prototype.hasOwnProperty.call(data, 'live_next_poll_seconds')) {
    const nextSec = data.live_next_poll_seconds;
    if (nextSec === null) return false;
    if (typeof nextSec === 'number' && Number.isFinite(nextSec) && nextSec > 0) {
      return Math.max(MIN_LIVE_POLL_MS, Math.round(nextSec * 1000));
    }
  }
  return DEFAULT_LIVE_POLL_MS;
}

export function useGameweekSnapshotQuery(gw: number | null, isLiveGw = false) {
  return useQuery({
    queryKey: queryKeys.squad.gameweek(gw ?? 0),
    queryFn: ({ signal }) => apiEndpoints.getUserSquadGameweek(gw!, signal),
    enabled: gw !== null && gw > 0,
    staleTime: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: isLiveGw,
    refetchInterval: (query) =>
      resolveLiveSnapshotRefetchInterval(isLiveGw, query.state.data),
  });
}

export function useSeasonHistoryQuery() {
  return useQuery({
    queryKey: queryKeys.squad.seasonHistory(),
    queryFn: ({ signal }) => apiEndpoints.getSeasonHistory(signal),
    staleTime: 60_000,
  });
}

export function useRollVsTransferQuery(targetGw: number | null, useDraft: boolean) {
  return useQuery({
    queryKey: queryKeys.decision.rollVsTransfer(targetGw, useDraft, 'MEDIUM_TERM'),
    queryFn: ({ signal }) =>
      apiEndpoints.getRollVsTransferDecision({
        mode: 'MEDIUM_TERM',
        useDraft,
        targetGw,
        signal,
      }),
    enabled: targetGw !== null && targetGw > 0,
    staleTime: 30_000,
  });
}

export function useTransferPlannerQuery(
  targetGw: number | null,
  useDraft: boolean,
  mode: TransferPlanHorizonMode = 'MEDIUM_TERM',
  includeHits = true,
) {
  return useQuery({
    queryKey: queryKeys.decision.transferPlanner(targetGw, useDraft, mode, includeHits),
    queryFn: ({ signal }) =>
      apiEndpoints.getTransferPlanner({
        mode,
        useDraft,
        targetGw,
        includeHits,
        signal,
      }),
    enabled: targetGw !== null && targetGw > 0,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });
}

export function useLineupIntelligenceQuery(targetGw: number | null, useDraft: boolean) {
  return useQuery({
    queryKey: queryKeys.decision.lineupIntelligence(targetGw, useDraft),
    queryFn: ({ signal }) =>
      apiEndpoints.getLineupIntelligence({
        useDraft,
        targetGw,
        signal,
      }),
    enabled: targetGw !== null && targetGw > 0,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });
}

export function usePlayerDetailQuery(playerId: number | null) {
  return useQuery({
    queryKey: queryKeys.players.detail(playerId ?? 0),
    queryFn: ({ signal }) => apiEndpoints.getPlayerDetail(playerId!, signal),
    enabled: playerId !== null && playerId > 0,
    staleTime: 60_000,
  });
}

export function useExplorerPlayersQuery(enabled: boolean, position?: string) {
  return useQuery({
    queryKey: queryKeys.players.explorer(position),
    queryFn: ({ signal }) => apiEndpoints.getExplorerPlayers({ position, signal }),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function usePlayersPoolQuery(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.players.pool(),
    queryFn: ({ signal }) => apiEndpoints.getPlayersPool(signal),
    enabled,
    staleTime: 5 * 60_000,
  });
}

function useInvalidateMyTeamState() {
  const queryClient = useQueryClient();
  return (updatedDraft?: UserSquadResponse) => {
    if (updatedDraft) {
      queryClient.setQueryData(queryKeys.squad.draft(), updatedDraft);
      const targetGw = updatedDraft.projection_gw ?? updatedDraft.target_gw ?? updatedDraft.gw;
      if (typeof targetGw === 'number' && targetGw > 0) {
        queryClient.setQueryData(queryKeys.squad.gameweek(targetGw), (prev: UserSquadResponse | undefined) =>
          prev ? { ...prev, ...updatedDraft, gw: targetGw, is_future: true } : updatedDraft,
        );
      }
    }
    void queryClient.invalidateQueries({ queryKey: queryKeys.squad.all });
    void queryClient.invalidateQueries({ queryKey: queryKeys.decision.all });
  };
}

export function useUpdateUserSquadMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: (payload: UserSquadUpdateRequest) => apiEndpoints.updateUserSquad(payload),
    onSuccess: async (updated) => {
      await invalidateMyTeam(updated);
    },
  });
}

export function useTransferPreviewMutation() {
  return useMutation({
    mutationFn: (payload: DraftTransferRequest) => apiEndpoints.previewDraftTransfer(payload),
  });
}

export function useApplyDraftTransferMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: (payload: DraftTransferRequest) => apiEndpoints.applyDraftTransfer(payload),
    onSuccess: async (updated) => {
      await invalidateMyTeam(updated);
    },
  });
}

export function useApplyDraftPlanMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: (payload: ApplyDraftPlanRequest) => apiEndpoints.applyDraftPlan(payload),
    onSuccess: async (updated) => {
      await invalidateMyTeam(updated);
    },
  });
}

export function useApplyDraftLineupMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: (payload: ApplyDraftLineupRequest) => apiEndpoints.applyDraftLineup(payload),
    onSuccess: async (updated) => {
      await invalidateMyTeam(updated);
    },
  });
}

export function useUndoDraftTransferMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: () => apiEndpoints.undoLastDraftTransfer(),
    onSuccess: async (restored) => {
      await invalidateMyTeam(restored);
    },
  });
}

export function useResetDraftMutation() {
  const invalidateMyTeam = useInvalidateMyTeamState();
  return useMutation({
    mutationFn: () => apiEndpoints.resetDraftToConfirmed(),
    onSuccess: async (restored) => {
      await invalidateMyTeam(restored);
    },
  });
}

export function useCompareSquadMutation() {
  return useMutation({
    mutationFn: (mode: string) => apiEndpoints.compareUserSquad(mode),
  });
}

export function useManualSyncMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => apiEndpoints.syncSeasonNow(),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.season.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.squad.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.decision.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.miniLeague.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.players.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.optimizer.all }),
      ]);
    },
  });
}
