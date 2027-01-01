import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@/components/ui/Tooltip';
import PlayerExplorerPage from '@/features/player-explorer/PlayerExplorerPage';

function mockJson(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

const DEMO_CONTEXT = {
  isAnyDemo: true,
  isPublicSnapshotDemo: true,
  isSyntheticDemo: false,
  syncDisabled: true,
  baselineLabel: 'Demo Reference',
  baselineShortLabel: 'Demo Ref',
};

function buildMockExplorerPlayers() {
  return [
    {
      id: 101,
      web_name: 'Saka',
      first_name: 'Bukayo',
      second_name: 'Saka',
      position: 'MID',
      element_type: 'MID',
      team_id: 1,
      team_name: 'ARS',
      team_full_name: 'Arsenal',
      now_cost: 102,
      price_str: '£10.2m',
      total_xp: 7.45,
      expected_points_gw: 7.45,
      xMins: 88.0,
      expected_minutes: 88.0,
      total_points: 112,
      event_points: 11,
      expected_goals: 6.4,
      expected_assists: 5.2,
      defensive_contributions: 18,
      status: 'a',
      chance_of_playing: 100,
      next_3_fixtures: [
        { gw: 14, status: 'SCHEDULED', is_blank: false, is_double: false, display: 'ARS vs FUL · H', opponent: 'FUL (H)', is_home: true, difficulty: 2, gw_xp: 7.45, fixtures: [{ opponent_short: 'FUL', is_home: true, difficulty: 2 }] },
        { gw: 15, status: 'BLANK', is_blank: true, is_double: false, display: 'BLANK · GW15', opponent: 'BLANK', difficulty: null, gw_xp: 0.0, fixtures: [] },
        { gw: 16, status: 'SCHEDULED', is_blank: false, is_double: false, display: 'ARS vs CRY · A', opponent: 'CRY (A)', is_home: false, difficulty: 3, gw_xp: 6.1, fixtures: [{ opponent_short: 'CRY', is_home: false, difficulty: 3 }] },
      ],
    },
    // Duplicate ID to verify client-side deduplication parity
    {
      id: 101,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      now_cost: 102,
      price_str: '£10.2m',
      total_xp: 7.45,
      xMins: 88.0,
    },
    {
      id: 102,
      web_name: 'Raya',
      first_name: 'David',
      second_name: 'Raya',
      position: 'GKP',
      element_type: 'GKP',
      team_id: 1,
      team_name: 'ARS',
      team_full_name: 'Arsenal',
      now_cost: 55,
      price_str: '£5.5m',
      total_xp: 4.8,
      expected_points_gw: 4.8,
      xMins: 90.0,
      expected_minutes: 90.0,
      total_points: 68,
      event_points: 6,
      expected_goals: 0.0,
      expected_assists: 0.0,
      defensive_contributions: 0,
      status: 'a',
      chance_of_playing: 100,
      next_3_fixtures: [
        {
          gw: 14,
          status: 'DOUBLE',
          is_blank: false,
          is_double: true,
          display: 'ARS vs FUL · H + EVE · A',
          opponent: 'FUL (H) + EVE (A)',
          is_home: null,
          difficulty: null,
          gw_xp: 8.6,
          fixtures: [
            { opponent_short: 'FUL', is_home: true, difficulty: 2 },
            { opponent_short: 'EVE', is_home: false, difficulty: 3 },
          ],
        },
      ],
    },
    {
      id: 103,
      web_name: 'Haaland',
      first_name: 'Erling',
      second_name: 'Haaland',
      position: 'FWD',
      element_type: 'FWD',
      team_id: 15,
      team_name: 'MCI',
      team_full_name: 'Manchester City',
      now_cost: 148,
      price_str: '£14.8m',
      total_xp: 6.9,
      expected_points_gw: 6.9,
      xMins: 87.5,
      expected_minutes: 87.5,
      total_points: 128,
      event_points: 0, // Genuine 0 pts (must display "0 pts", NOT N/A)
      expected_goals: 11.3,
      expected_assists: 1.4,
      defensive_contributions: 4,
      status: 'd',
      chance_of_playing: 75,
      next_3_fixtures: [
        { gw: 14, status: 'SCHEDULED', is_blank: false, is_double: false, opponent: 'BRE (A)', is_home: false, difficulty: 3, gw_xp: 6.9, fixtures: [{ opponent_short: 'BRE', is_home: false, difficulty: 3 }] },
      ],
    },
    {
      id: 104,
      web_name: 'InjuredDef',
      first_name: 'Alex',
      second_name: 'Bench',
      position: 'DEF',
      element_type: 'DEF',
      team_id: 14,
      team_name: 'LIV',
      team_full_name: 'Liverpool',
      now_cost: 45,
      price_str: '£4.5m',
      total_xp: 0.0,
      expected_points_gw: 0.0,
      xMins: 0.0,
      expected_minutes: 0.0,
      total_points: 0,
      event_points: null, // Explicitly missing -> must display N/A, not 0
      expected_goals: null,
      expected_assists: null,
      defensive_contributions: null,
      status: 'i',
      chance_of_playing: 0,
      next_3_fixtures: [],
    },
  ];
}

function buildMockPlayerDetail(id: number) {
  if (id === 102) {
    return {
      id: 102,
      web_name: 'Raya',
      full_name: 'David Raya',
      position: 'GKP',
      team_id: 1,
      team_name: 'ARS',
      team_full_name: 'Arsenal',
      now_cost: 55,
      price_str: '£5.5m',
      status: 'a',
      chance_of_playing: 100,
      selected_by_percent: '28.4',
      model_projections: {
        target_gw: 14,
        expected_points: 8.6,
        expected_minutes: 180.0,
        expected_goals: 0.0,
        expected_assists: 0.0,
        clean_sheet_probability: 0.56,
        clean_sheet_status: 'AVAILABLE',
        defcon_expected_points: 0.0,
      },
      observed_season_stats: {
        season_total_points: 68,
        minutes: 1170,
        goals_scored: 0,
        assists: 0,
        bonus: 5,
        clean_sheets: 7,
        expected_goals: 0.0,
        expected_assists: 0.0,
        defensive_contributions: 0,
        form: '5.5',
      },
      upcoming_gw_outlook: [
        {
          gw: 14,
          is_blank: false,
          is_double: true,
          gw_total_xp: 8.6,
          fixture_xp_mode: 'PER_FIXTURE_MODEL',
          fixtures: [
            { opponent_short: 'FUL', is_home: true, difficulty: 2, projected_xp: 4.6 },
            { opponent_short: 'EVE', is_home: false, difficulty: 3, projected_xp: 4.0 },
          ],
        },
      ],
      historical_points: [
        { gw: 13, opponent: 'CHE (H)', actual_points: 6, minutes: 90, goals: 0, assists: 0, bonus: 0 },
      ],
    };
  }

  return {
    id: 101,
    web_name: 'Saka',
    full_name: 'Bukayo Saka',
    position: 'MID',
    team_id: 1,
    team_name: 'ARS',
    team_full_name: 'Arsenal',
    now_cost: 102,
    price_str: '£10.2m',
    status: 'd',
    chance_of_playing: 75,
    news: 'Minor knock - 75% chance of playing',
    selected_by_percent: '41.2',
    model_projections: {
      target_gw: 14,
      expected_points: 7.45,
      expected_minutes: 88.0,
      expected_goals: 0.61,
      expected_assists: 0.44,
      clean_sheet_probability: null,
      clean_sheet_status: 'NOT_APPLICABLE',
      defcon_expected_points: 0.25,
    },
    observed_season_stats: {
      season_total_points: 112,
      minutes: 1140,
      goals_scored: 8,
      assists: 7,
      bonus: 14,
      clean_sheets: 6,
      expected_goals: 6.4,
      expected_assists: 5.2,
      defensive_contributions: 18,
      form: '8.2',
    },
    upcoming_gw_outlook: [
      {
        gw: 14,
        is_blank: false,
        is_double: false,
        gw_total_xp: 7.45,
        difficulty: 2,
        fixtures: [{ opponent_short: 'FUL', is_home: true, difficulty: 2, projected_xp: 7.45 }],
      },
      {
        gw: 15,
        is_blank: true,
        is_double: false,
        gw_total_xp: 0.0,
        fixtures: [],
      },
    ],
    historical_points: [
      { gw: 13, opponent: 'CHE (H)', actual_points: 11, minutes: 90, goals: 1, assists: 1, bonus: 3 },
    ],
  };
}

function renderExplorer() {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <PlayerExplorerPage demo={DEMO_CONTEXT} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe('PlayerExplorerPage workflows', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads deduplicated pool, handles search/position/club/price/availability filters, missing vs zero values, 3-GW outlook & PlayerProfileView modal', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/players/explorer')) {
        return mockJson(buildMockExplorerPlayers());
      }
      if (url.includes('/api/v1/players/leaders')) {
        return mockJson({
          current_gw: 13,
          is_available: true,
          has_nonzero_gw_points: true,
          leaders: [
            { rank: 1, id: 101, web_name: 'Saka', position: 'MID', team_name: 'ARS', actual_gw_points: 11, gw_points_status: 'AVAILABLE' },
            { rank: 2, id: 102, web_name: 'Raya', position: 'GKP', team_name: 'ARS', actual_gw_points: 6, gw_points_status: 'AVAILABLE' },
            { rank: 3, id: 103, web_name: 'Haaland', position: 'FWD', team_name: 'MCI', actual_gw_points: 0, gw_points_status: 'AVAILABLE' },
          ],
        });
      }
      if (url.includes('/api/v1/players/102/detail')) {
        return mockJson(buildMockPlayerDetail(102));
      }
      if (url.includes('/api/v1/players/101/detail')) {
        return mockJson(buildMockPlayerDetail(101));
      }
      return mockJson({ detail: 'Not found' }, 404);
    });

    renderExplorer();

    // 4 unique players (duplicate id 101 deduplicated)
    await waitFor(() => {
      expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 4 of 4 Players');
    });

    // Leaders section shows actual GW points (distinguishing genuine 0 pts on Haaland)
    const leadersSection = screen.getByLabelText('Current Gameweek Leaders');
    expect(within(leadersSection).getByText('11 pts')).toBeInTheDocument();
    expect(within(leadersSection).getByText('0 pts')).toBeInTheDocument();

    // Toggle to Table View and verify missing vs zero distinction
    await user.click(screen.getByRole('button', { name: /Table/i }));
    const dbSection = screen.getByLabelText('Player Database');
    const injuredRow = within(dbSection).getByText('InjuredDef').closest('tr');
    expect(injuredRow).not.toBeNull();
    expect(within(injuredRow!).getByText('N/A')).toBeInTheDocument(); // null event_points -> N/A
    expect(within(injuredRow!).getAllByText('Unavailable').length).toBeGreaterThanOrEqual(2); // null xG/xA/DEFCON

    // Switch back to Cards View
    await user.click(screen.getByRole('button', { name: /Cards/i }));

    // Expand 3-GW Outlook on Raya (DGW fetches per-fixture detail)
    const rayaCard = within(dbSection).getByText('Raya').closest('article');
    expect(rayaCard).not.toBeNull();
    await user.click(within(rayaCard!).getByRole('button', { name: /3-GW Outlook/i }));
    await waitFor(() => {
      expect(within(rayaCard!).getByText(/GW14 · DGW/i)).toBeInTheDocument();
      expect(within(rayaCard!).getByText('4.60')).toBeInTheDocument();
    });

    // Filter by Club = ARS + Max Price = £6.5m -> only Raya remains
    await user.selectOptions(screen.getByLabelText('Filter by club'), 'ARS');
    await user.selectOptions(screen.getByLabelText('Filter by maximum price'), '65');
    expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 1 of 4 Players');

    // Reset filters -> all 4 back
    await user.click(screen.getByRole('button', { name: /Reset/i }));
    expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 4 of 4 Players');

    // Filter by Availability = UNAVAILABLE -> InjuredDef
    await user.selectOptions(screen.getByLabelText('Filter by availability'), 'UNAVAILABLE');
    expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 1 of 4 Players');

    // Reset and search by full club name "Manchester" -> Haaland
    await user.click(screen.getByRole('button', { name: /Reset/i }));
    await user.type(screen.getByLabelText('Search player name or club'), 'Manchester');
    await waitFor(() => {
      expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 1 of 4 Players');
    });

    // Clear search and click Saka to open shared PlayerProfileView modal
    await user.click(screen.getByLabelText('Clear search'));
    await waitFor(() => {
      expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 4 of 4 Players');
    });
    await user.click(within(dbSection).getByText('Saka'));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('Bukayo Saka')).toBeInTheDocument();
      expect(within(dialog).getByText('Minor knock - 75% chance of playing')).toBeInTheDocument();
      expect(within(dialog).getByText('7.45 pts')).toBeInTheDocument();
      expect(within(dialog).getByText(/GW13 vs CHE \(H\): 11 PTS/i)).toBeInTheDocument();
    });
  });

  it('distinguishes genuine all-zero GW leaders from unavailable GW leaders and handles explorer API errors with retry', async () => {
    const user = userEvent.setup();
    let explorerCalls = 0;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/players/explorer')) {
        explorerCalls += 1;
        if (explorerCalls === 1) {
          return mockJson({ detail: 'Database temporarily locked' }, 503);
        }
        return mockJson(buildMockExplorerPlayers());
      }
      if (url.includes('/api/v1/players/leaders')) {
        return mockJson({
          current_gw: 14,
          is_available: true,
          has_nonzero_gw_points: false,
          leaders: [
            { rank: 1, id: 101, web_name: 'Saka', position: 'MID', team_name: 'ARS', actual_gw_points: 0, gw_points_status: 'AVAILABLE' },
          ],
        });
      }
      return mockJson({}, 404);
    });

    renderExplorer();

    // Genuine 0-point banner rendered cleanly
    expect(
      await screen.findByText(/GW14 actual points are currently 0 pts across listed players/i),
    ).toBeInTheDocument();

    // Error state on player database with working Retry button
    expect(await screen.findByText('Unable to load player database')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByTestId('explorer-count-badge')).toHaveTextContent('Showing 4 of 4 Players');
    });
  });

  it('aborts stale player detail requests when switching inspected players rapidly', async () => {
    const user = userEvent.setup();
    const abortedUrls: string[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/players/explorer')) {
        return Promise.resolve(mockJson(buildMockExplorerPlayers()));
      }
      if (url.includes('/api/v1/players/leaders')) {
        return Promise.resolve(mockJson({ current_gw: 14, is_available: false, leaders: [] }));
      }
      if (url.includes('/api/v1/players/101/detail')) {
        return new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            abortedUrls.push(url);
            reject(new DOMException('Aborted', 'AbortError'));
          });
        });
      }
      if (url.includes('/api/v1/players/102/detail')) {
        return Promise.resolve(mockJson(buildMockPlayerDetail(102)));
      }
      return Promise.resolve(mockJson({}, 404));
    });

    renderExplorer();

    // Unavailable GW leaders notice
    expect(
      await screen.findByText(/Current GW \(GW14\) actual points unavailable/i),
    ).toBeInTheDocument();

    const dbSection = screen.getByLabelText('Player Database');
    await waitFor(() => {
      expect(within(dbSection).getByText('Saka')).toBeInTheDocument();
    });

    // Click Saka (stays pending), close modal, immediately click Raya
    await user.click(within(dbSection).getByText('Saka'));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    await user.click(screen.getByLabelText('Close dialog'));

    await user.click(within(dbSection).getByText('Raya'));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('David Raya')).toBeInTheDocument();
    });

    // Verify stale Saka detail request was cleanly cancelled via AbortSignal
    expect(abortedUrls.some((u) => u.includes('/api/v1/players/101/detail'))).toBe(true);
  });
});
