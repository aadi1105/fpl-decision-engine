import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ScoreboardStrip } from '@/features/my-team/components/ScoreboardStrip';
import {
  resolveLiveSnapshotRefetchInterval,
  useGameweekSnapshotQuery,
} from '@/features/my-team/hooks/useMyTeamQueries';
import { resolvePitchCardFixtureMeta } from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer, UserSquadResponse } from '@/types/domain';

describe('P2 Live Matchday Adaptive Polling, Background Pause & Freshness UI', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('resolves adaptive polling cadence from backend refresh windows and stops when all fixtures finish or GW is not live', () => {
    // Non-live GW -> never poll
    expect(resolveLiveSnapshotRefetchInterval(false, { live_next_poll_seconds: 60 })).toBe(false);
    // Live GW before first response -> 60s active default
    expect(resolveLiveSnapshotRefetchInterval(true, undefined)).toBe(60_000);
    // Active match window (60s)
    expect(resolveLiveSnapshotRefetchInterval(true, { live_next_poll_seconds: 60 })).toBe(60_000);
    // Finished-provisional window (~2.5 min = 150s)
    expect(resolveLiveSnapshotRefetchInterval(true, { live_next_poll_seconds: 150 })).toBe(150_000);
    // Between-matches provisional heartbeat (10 min = 600s)
    expect(resolveLiveSnapshotRefetchInterval(true, { live_next_poll_seconds: 600 })).toBe(600_000);
    // Clamps overly aggressive backend values to >= 45s
    expect(resolveLiveSnapshotRefetchInterval(true, { live_next_poll_seconds: 10 })).toBe(45_000);
    // All fixtures finished (null) -> stop polling completely
    expect(resolveLiveSnapshotRefetchInterval(true, { live_next_poll_seconds: null })).toBe(false);
  });

  it('pauses background polling when tab is hidden via refetchIntervalInBackground=false and polls when live', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          gw: 18,
          is_live: true,
          is_future: false,
          net_gw_score: 24,
          fetched_at_utc: '2026-12-30T20:30:00Z',
          live_fetched_at_utc: '2026-12-30T20:30:00Z',
          live_data_stale: false,
          live_next_poll_seconds: 60,
          picks: [],
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      ),
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useGameweekSnapshotQuery(18, true), { wrapper });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Inspect registered observer options to prove refetchIntervalInBackground is disabled (tab-hidden pause)
    const query = queryClient.getQueryCache().find({ queryKey: ['squad', 'gameweek', 18] });
    expect(query).toBeDefined();
    const obsOpts = query?.observers[0]?.options;
    expect(obsOpts?.refetchIntervalInBackground).toBe(false);
    expect(obsOpts?.refetchOnWindowFocus).toBe(true);
    expect(typeof obsOpts?.refetchInterval).toBe('function');
  });

  it('renders live refresh timestamp & subtle stale-cache badge on ScoreboardStrip and distinguishes FINISHED_PROVISIONAL from FINISHED', () => {
    const baseDemo = {
      isPublicSnapshotDemo: false,
      isSyntheticDemo: false,
      isAnyDemo: false,
      syncDisabled: false,
      baselineLabel: 'Actual Squad',
      baselineShortLabel: 'Official',
    };
    const bounds = { activeGw: 18, confirmedGw: 18, actionableGw: 19 };

    const freshLiveSquad: UserSquadResponse = {
      gw: 18,
      is_live: true,
      is_future: false,
      net_gw_score: 29,
      captain_bonus: 4,
      bench_points: 3,
      transfers_count: 2,
      points_cost: 0,
      overall_points: 1137,
      live_fetched_at_utc: '2026-12-30T20:30:00Z',
      live_data_stale: false,
    };

    const { rerender } = render(
      <ScoreboardStrip
        squad={freshLiveSquad}
        demo={baseDemo}
        bounds={bounds}
        selectedGw={18}
      />,
    );
    const metaEl = screen.getByTestId('live-refresh-meta');
    expect(metaEl).toHaveTextContent(/Updated /i);
    expect(metaEl).not.toHaveTextContent(/Cached/i);

    rerender(
      <ScoreboardStrip
        squad={{
          ...freshLiveSquad,
          live_data_stale: true,
          live_upstream_error: 'Rate limited (HTTP 429)',
        }}
        demo={baseDemo}
        bounds={bounds}
        selectedGw={18}
      />,
    );
    const staleMetaEl = screen.getByTestId('live-refresh-meta');
    expect(staleMetaEl).toHaveTextContent(/Cached/i);
    expect(staleMetaEl).toHaveTextContent(/Updated /i);

    // Distinct FINISHED_PROVISIONAL vs FINISHED semantics on player cards
    const provPlayer: SquadPlayer = {
      id: 4,
      web_name: 'ProvScorer',
      actual_pts: 6,
      fixture_status: 'FINISHED_PROVISIONAL',
      is_provisional: true,
      gw_fixtures: [{ opponent_short: 'LEE', is_home: false, status: 'FINISHED_PROVISIONAL', finished: false, finished_provisional: true }],
    };
    const finalPlayer: SquadPlayer = {
      id: 5,
      web_name: 'FinalScorer',
      actual_pts: 8,
      fixture_status: 'FINISHED',
      is_provisional: false,
      gw_fixtures: [{ opponent_short: 'BHA', is_home: true, status: 'FINISHED', finished: true, finished_provisional: true }],
    };

    const provMeta = resolvePitchCardFixtureMeta(provPlayer);
    const finalMeta = resolvePitchCardFixtureMeta(finalPlayer);
    expect(provMeta.perFixtureStatuses).toEqual(['FINISHED_PROVISIONAL']);
    expect(provMeta.hasProvisionalFixture).toBe(true);
    expect(provMeta.cardState).toBe('live'); // Never flattened to finalized 'finished'

    expect(finalMeta.perFixtureStatuses).toEqual(['FINISHED']);
    expect(finalMeta.hasProvisionalFixture).toBe(false);
    expect(finalMeta.cardState).toBe('finished');
  });
});
