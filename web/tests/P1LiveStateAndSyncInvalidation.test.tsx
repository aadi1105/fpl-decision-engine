import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TopNavHeader } from '@/features/my-team/components/TopNavHeader';
import { useManualSyncMutation } from '@/features/my-team/hooks/useMyTeamQueries';
import { queryKeys } from '@/lib/query/keys';

describe('P1 Live State Indicator & Manual Sync Query Invalidation', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders live status indicator accurately from authoritative SeasonState.is_live and status fallback', () => {
    const baseDemo = {
      isPublicSnapshotDemo: false,
      isSyntheticDemo: false,
      isAnyDemo: false,
      syncDisabled: false,
      baselineLabel: 'Actual Squad',
      baselineShortLabel: 'Official',
    };
    const bounds = { activeGw: 18, confirmedGw: 18, actionableGw: 19 };

    // 1. Live GW via authoritative is_live=true
    const { rerender } = render(
      <TopNavHeader
        activeTab="my-team"
        onSelectTab={vi.fn()}
        seasonState={{
          status: 'GAMEWEEK_LIVE',
          active_gameweek: 18,
          next_actionable_gameweek: 19,
          is_live: true,
        }}
        demo={baseDemo}
        bounds={bounds}
        isSyncing={false}
        onManualSync={vi.fn()}
      />,
    );
    expect(screen.getByText('GW18 LIVE → GW19')).toBeInTheDocument();

    // 2. Non-live (between gameweeks) via authoritative is_live=false
    rerender(
      <TopNavHeader
        activeTab="my-team"
        onSelectTab={vi.fn()}
        seasonState={{
          status: 'BETWEEN_GAMEWEEKS',
          active_gameweek: null,
          next_actionable_gameweek: 19,
          is_live: false,
        }}
        demo={baseDemo}
        bounds={bounds}
        isSyncing={false}
        onManualSync={vi.fn()}
      />,
    );
    expect(screen.getByText('GW18 → GW19 UPCOMING')).toBeInTheDocument();

    // 3. Fallback when is_live omitted on GAMEWEEK_LIVE + active_gameweek payload
    rerender(
      <TopNavHeader
        activeTab="my-team"
        onSelectTab={vi.fn()}
        seasonState={{
          status: 'GAMEWEEK_LIVE',
          active_gameweek: 18,
          next_actionable_gameweek: 19,
        }}
        demo={baseDemo}
        bounds={bounds}
        isSyncing={false}
        onManualSync={vi.fn()}
      />,
    );
    expect(screen.getByText('GW18 LIVE → GW19')).toBeInTheDocument();
  });

  it('invalidates season, squad, decision, mini-league, players, and optimizer caches on manual sync without invalidating unrelated queries', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ status: 'GAMEWEEK_LIVE', is_live: true }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useManualSyncMutation(), { wrapper });

    await act(async () => {
      await result.current.mutateAsync();
    });

    const invalidatedKeys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey);
    expect(invalidatedKeys).toEqual(
      expect.arrayContaining([
        queryKeys.season.all,
        queryKeys.squad.all,
        queryKeys.decision.all,
        queryKeys.miniLeague.all,
        queryKeys.players.all,
        queryKeys.optimizer.all,
      ]),
    );
    // Unrelated query caches must NOT be invalidated unnecessarily
    expect(invalidatedKeys).not.toContainEqual(queryKeys.health);
    expect(invalidatedKeys).not.toContainEqual(queryKeys.audit.all);
  });
});
