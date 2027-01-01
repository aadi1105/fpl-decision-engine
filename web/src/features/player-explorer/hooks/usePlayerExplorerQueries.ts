import { useQuery } from '@tanstack/react-query';
import { queryKeys } from '@/lib/query/keys';
import { explorerApi } from '../api';

/**
 * Loads the complete Player Explorer pool once and caches it aggressively so
 * rapid search, club, price, availability, and sort adjustments never repeatedly
 * re-download all 600+ players. Supports AbortSignal cancellation on refresh/unmount.
 */
export function useExplorerPlayersQuery() {
  return useQuery({
    queryKey: queryKeys.players.explorer('ALL'),
    queryFn: ({ signal }) => explorerApi.getExplorerPlayers({ signal }),
    staleTime: 120_000,
    gcTime: 10 * 60_000,
  });
}

/**
 * Loads Current Gameweek Leaders (actual current-GW event_points, up to top 10).
 * Top 5 vs Top 10 toggling slices locally without triggering redundant network calls.
 */
export function useCurrentGwLeadersQuery(limit = 10) {
  return useQuery({
    queryKey: queryKeys.players.leaders(limit),
    queryFn: ({ signal }) => explorerApi.getCurrentGwLeaders(limit, signal),
    staleTime: 60_000,
  });
}
