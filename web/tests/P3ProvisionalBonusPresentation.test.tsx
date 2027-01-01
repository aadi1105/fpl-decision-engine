import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { PlayerCard } from '@/components/squad/PlayerCard';
import { PlayerActionDialog } from '@/features/my-team/components/PlayerActionDialog';
import { ScoreboardStrip } from '@/features/my-team/components/ScoreboardStrip';
import type { SquadPlayer, UserSquadResponse } from '@/types/domain';

const baseDemo = {
  isPublicSnapshotDemo: false,
  isSyntheticDemo: false,
  isAnyDemo: false,
  syncDisabled: false,
  baselineLabel: 'Actual Squad',
  baselineShortLabel: 'Official',
};

const baseBounds = { activeGw: 18, confirmedGw: 18, actionableGw: 19 };

describe('P3 Provisional Bonus, BPS & Fixture-State Presentation', () => {
  it('renders subtle PROV fixture badge and distinguishes official provisional bonus, BPS estimate, confirmed bonus, DNP, and PENDING_SUB on PlayerCard', () => {
    // 1. FINISHED_PROVISIONAL with official live bonus already included in total_points (no double-counting!)
    const provOfficialPlayer: SquadPlayer = {
      id: 40,
      web_name: 'Rogers',
      position: 'MID',
      team_name: 'AVL',
      is_starter: true,
      actual_pts: 17,
      official_live_bonus: 3,
      live_bonus: 3,
      estimated_provisional_bonus: null,
      live_bps: 58,
      is_provisional: true,
      bonus_confirmed: false,
      points_status: 'PROVISIONAL',
      projected_xp: 4.22,
      fixture_gw: 18,
      fixture_status: 'FINISHED_PROVISIONAL',
      gw_fixtures: [
        { opponent_short: 'LIV', is_home: true, status: 'FINISHED_PROVISIONAL', finished: false, finished_provisional: true },
      ],
    };

    const { rerender } = render(<PlayerCard player={provOfficialPlayer} />);
    const card = screen.getByRole('button', { name: /Rogers/i });
    expect(card).toHaveAttribute('data-card-state', 'live');
    expect(card).toHaveAttribute('data-provisional', 'true');
    expect(card).toHaveAttribute('data-bonus-confirmed', 'false');
    expect(screen.getByText('PROV')).toBeInTheDocument();
    expect(screen.getByText('17 pts')).toBeInTheDocument();
    expect(screen.getByText('+3B prov')).toHaveAttribute('data-bonus-state', 'provisional-official');

    // 2. FINISHED_PROVISIONAL with official bonus=0 and BPS estimate +2B (non-additive)
    rerender(
      <PlayerCard
        player={{
          ...provOfficialPlayer,
          id: 41,
          web_name: 'BpsRunner',
          actual_pts: 6,
          official_live_bonus: 0,
          live_bonus: 0,
          estimated_provisional_bonus: 2,
          live_bps: 38,
        }}
      />,
    );
    expect(screen.getByText('6 pts')).toBeInTheDocument();
    expect(screen.getByText('~+2B est')).toHaveAttribute('data-bonus-state', 'bps-estimate');

    // 3. FINISHED (official finished=True) removes PROV badge and shows confirmed bonus cleanly
    rerender(
      <PlayerCard
        player={{
          ...provOfficialPlayer,
          is_provisional: false,
          bonus_confirmed: true,
          points_status: 'FINAL',
          fixture_status: 'FINISHED',
          gw_fixtures: [
            { opponent_short: 'LIV', is_home: true, status: 'FINISHED', finished: true, finished_provisional: true },
          ],
        }}
      />,
    );
    const finCard = screen.getByRole('button', { name: /Rogers/i });
    expect(finCard).toHaveAttribute('data-card-state', 'finished');
    expect(finCard).toHaveAttribute('data-provisional', 'false');
    expect(finCard).toHaveAttribute('data-bonus-confirmed', 'true');
    expect(screen.queryByText('PROV')).not.toBeInTheDocument();
    expect(screen.getByText('17 pts')).toBeInTheDocument();
    expect(screen.getByText('+3B')).toHaveAttribute('data-bonus-state', 'confirmed');

    // 4. Unused substitute in active LIVE match stays pending (never displayed as 0 pts!)
    rerender(
      <PlayerCard
        player={{
          id: 31,
          web_name: 'Konsa',
          position: 'DEF',
          team_name: 'AVL',
          is_starter: false,
          actual_pts: null,
          played: false,
          live_minutes: 0,
          points_status: 'PENDING_SUB',
          is_provisional: true,
          bonus_confirmed: false,
          projected_xp: 2.1,
          fixture_gw: 18,
          fixture_status: 'LIVE',
          gw_fixtures: [{ opponent_short: 'LIV', is_home: true, status: 'LIVE', started: true }],
        }}
      />,
    );
    expect(screen.queryByText('0 pts')).not.toBeInTheDocument();
    expect(screen.getByText('2.10 xP')).toBeInTheDocument();
    expect(screen.getByText('Sub')).toHaveAttribute('data-bonus-state', 'pending-sub');

    // 5. Resolved DNP shows 0 pts with distinct DNP badge (unlike genuine 0-pt appearance)
    rerender(
      <PlayerCard
        player={{
          id: 497,
          web_name: 'Dubravka',
          position: 'GKP',
          team_name: 'NEW',
          is_starter: false,
          actual_pts: 0,
          played: false,
          live_minutes: 0,
          points_status: 'PROVISIONAL_DNP',
          is_provisional: true,
          bonus_confirmed: false,
          fixture_gw: 18,
          fixture_status: 'FINISHED_PROVISIONAL',
          gw_fixtures: [{ opponent_short: 'MUN', is_home: false, status: 'FINISHED_PROVISIONAL' }],
        }}
      />,
    );
    expect(screen.getByText('0 pts')).toBeInTheDocument();
    expect(screen.getByText('DNP')).toHaveAttribute('data-bonus-state', 'dnp');
  });

  it('marks ScoreboardStrip GW totals as provisional while fixtures remain provisional and clears indicators when finalized', () => {
    const provSquad: UserSquadResponse = {
      gw: 18,
      is_live: true,
      is_future: false,
      net_gw_score: 101,
      captain_bonus: 2,
      bench_points: 4,
      transfers_count: 2,
      points_cost: 0,
      overall_points: 1209,
      live_fetched_at_utc: '2026-12-30T22:27:15Z',
      live_data_stale: false,
      live_refresh_window: 'FINISHED_PROVISIONAL',
      has_live_fixtures: false,
      has_provisional_fixtures: true,
      gw_points_provisional: true,
      official_live_bonus_total: 12,
      estimated_provisional_bonus_total: 3,
    };

    const { rerender } = render(
      <ScoreboardStrip squad={provSquad} demo={baseDemo} bounds={baseBounds} selectedGw={18} />,
    );

    const scoreUnit = screen.getByTestId('gw-score-unit');
    expect(scoreUnit).toHaveAttribute('data-provisional', 'true');
    expect(scoreUnit).toHaveTextContent('PROV. PTS');
    expect(screen.getByTestId('live-status-pill')).toHaveTextContent('PROVISIONAL · BONUS PENDING');
    expect(screen.getByText(/Incl\. \+12B prov\./i)).toBeInTheDocument();
    expect(screen.getByText(/~\+3B BPS est\. \(not added\)/i)).toBeInTheDocument();

    // When all fixtures transition to FINISHED via P2 polling, provisional indicators disappear
    rerender(
      <ScoreboardStrip
        squad={{
          ...provSquad,
          is_live: false,
          is_completed: true,
          live_refresh_window: 'ALL_FINISHED',
          has_live_fixtures: false,
          has_provisional_fixtures: false,
          gw_points_provisional: false,
          estimated_provisional_bonus_total: 0,
        }}
        demo={baseDemo}
        bounds={baseBounds}
        selectedGw={18}
      />,
    );

    const finalUnit = screen.getByTestId('gw-score-unit');
    expect(finalUnit).toHaveAttribute('data-provisional', 'false');
    expect(finalUnit).toHaveTextContent(/^PTS$/);
    expect(screen.queryByText(/PROVISIONAL · BONUS PENDING/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/BPS est\./i)).not.toBeInTheDocument();
  });

  it('shows provisional bonus, live BPS, and non-additive BPS estimate clearly inside PlayerActionDialog', () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const playerWithBpsEstimate: SquadPlayer = {
      id: 3,
      web_name: 'Thiago',
      position: 'FWD',
      team_name: 'BRE',
      now_cost_str: '£8.0m',
      is_starter: true,
      actual_pts: 9,
      official_live_bonus: 0,
      live_bonus: 0,
      estimated_provisional_bonus: 3,
      live_bps: 44,
      live_minutes: 90,
      played: true,
      is_provisional: true,
      bonus_confirmed: false,
      points_status: 'PROVISIONAL',
      projected_xp: 4.84,
      fixture_gw: 18,
      fixture_status: 'FINISHED_PROVISIONAL',
      fixture_display: 'BRE vs BOU · H',
      gw_fixtures: [{ opponent_short: 'BOU', is_home: true, status: 'FINISHED_PROVISIONAL' }],
    };

    render(
      <QueryClientProvider client={queryClient}>
        <PlayerActionDialog
          open={true}
          onOpenChange={vi.fn()}
          player={playerWithBpsEstimate}
          isStarter={true}
          isOfficialSnapshotView={true}
          demo={baseDemo}
          bounds={baseBounds}
          selectedGw={18}
          onSwitchToEditableDraft={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const panel = screen.getByTestId('player-bonus-bps-panel');
    expect(panel).toHaveTextContent('BONUS PROVISIONAL');
    expect(panel).toHaveTextContent('Live BPS: 44');
    expect(panel).toHaveTextContent('0B posted');
    expect(panel).toHaveTextContent('~+3B (estimated from live BPS · not added to official total)');
    expect(screen.getByText('FINISHED (PROVISIONAL)')).toBeInTheDocument();
  });

  it('shows confirmed bonus without BPS estimate inside PlayerActionDialog for FINISHED fixtures', () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const confirmedPlayer: SquadPlayer = {
      id: 8,
      web_name: 'Gabriel',
      position: 'DEF',
      team_name: 'ARS',
      now_cost_str: '£8.4m',
      is_starter: true,
      actual_pts: 8,
      official_live_bonus: 2,
      live_bonus: 2,
      estimated_provisional_bonus: null,
      live_bps: 34,
      live_minutes: 90,
      played: true,
      is_provisional: false,
      bonus_confirmed: true,
      points_status: 'FINAL',
      fixture_gw: 17,
      fixture_status: 'FINISHED',
      fixture_display: 'ARS vs EVE · H',
      gw_fixtures: [{ opponent_short: 'EVE', is_home: true, status: 'FINISHED', finished: true }],
    };

    render(
      <QueryClientProvider client={queryClient}>
        <PlayerActionDialog
          open={true}
          onOpenChange={vi.fn()}
          player={confirmedPlayer}
          isStarter={true}
          isOfficialSnapshotView={true}
          demo={baseDemo}
          bounds={baseBounds}
          selectedGw={17}
          onSwitchToEditableDraft={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const panel = screen.getByTestId('player-bonus-bps-panel');
    expect(panel).toHaveTextContent('BONUS CONFIRMED');
    expect(panel).toHaveTextContent('+2B (confirmed · incl. in total)');
    expect(panel).toHaveTextContent('Final BPS: 34');
    expect(panel).not.toHaveTextContent('BPS Estimate');
    expect(screen.getByText('FINISHED (CONFIRMED)')).toBeInTheDocument();
  });

  it('shows both Match 1 official bonus and Match 2 BPS estimate simultaneously for a DGW player without altering official total_points', () => {
    const dgwPlayer: SquadPlayer = {
      id: 100,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      is_starter: true,
      actual_pts: 12,
      official_live_bonus: 3,
      live_bonus: 3,
      estimated_provisional_bonus: 2,
      live_bps: 74,
      is_provisional: true,
      bonus_confirmed: false,
      points_status: 'LIVE',
      projected_xp: 9.8,
      is_double_gw: true,
      gw_fixture_status: 'DOUBLE',
      fixture_gw: 24,
      fixture_status: 'LIVE',
      gw_fixtures: [
        { opponent_short: 'EVE', is_home: true, status: 'FINISHED', finished: true, finished_provisional: true },
        { opponent_short: 'BRE', is_home: false, status: 'LIVE', started: true, finished: false, finished_provisional: false },
      ],
    };

    render(<PlayerCard player={dgwPlayer} />);
    expect(screen.getByText('12 pts')).toBeInTheDocument();
    expect(screen.getByText('+3B prov')).toHaveAttribute('data-bonus-state', 'provisional-official');
    expect(screen.getByText('~+2B est')).toHaveAttribute('data-bonus-state', 'bps-estimate');
  });
});
