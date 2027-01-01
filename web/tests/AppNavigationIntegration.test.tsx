import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppShell } from '@/app/AppShell';
import { TooltipProvider } from '@/components/ui/Tooltip';

function mockJson(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function buildMinimalSquad() {
  const mk = (id: number, web_name: string, pos: string, starter: boolean, cap = false) => ({
    id,
    web_name,
    position: pos,
    element_type: pos,
    team_id: 1,
    team_name: 'ARS',
    now_cost: 60,
    is_starter: starter,
    is_captain: cap,
    multiplier: cap ? 2 : 1,
    gw_xp: 5.0,
    total_xp: 5.0,
    fixture_display: 'FUL (H)',
    gw_fixtures: [{ opponent_short: 'FUL', is_home: true, status: 'UPCOMING' }],
  });
  return {
    squad_kind: 'EDITABLE_DRAFT',
    is_editable_draft: true,
    is_local_draft: true,
    gw: 14,
    confirmed_gw: 13,
    target_gw: 14,
    bank: 10,
    bank_str: '£1.0m',
    free_transfers: 2,
    starting_xi_xp: 55.0,
    total_projected_xp: 60.0,
    starting_11: [
      mk(1, 'Raya', 'GKP', true),
      mk(2, 'Gabriel', 'DEF', true),
      mk(3, 'Saliba', 'DEF', true),
      mk(4, 'Timber', 'DEF', true),
      mk(5, 'Saka', 'MID', true, true),
      mk(6, 'Odegaard', 'MID', true),
      mk(7, 'Rice', 'MID', true),
      mk(8, 'Trossard', 'MID', true),
      mk(9, 'Havertz', 'FWD', true),
      mk(10, 'Jesus', 'FWD', true),
      mk(11, 'Martinelli', 'FWD', true),
    ],
    bench: [
      mk(12, 'Neto', 'GKP', false),
      mk(13, 'White', 'DEF', false),
      mk(14, 'Merino', 'MID', false),
      mk(15, 'Nwaneri', 'MID', false),
    ],
  };
}

function installFullAppFetchMock() {
  const fetchCounts = { explorer: 0, audit: 0, optJob: 0, miniLeague: 0 };
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;

    if (url.includes('/api/v1/season/state')) {
      return mockJson({
        current_gw: 13,
        active_gameweek: 13,
        next_actionable_gameweek: 14,
        last_completed_gameweek: 13,
        is_live: false,
        is_demo_mode: true,
        public_snapshot_mode: true,
        sync_disabled: true,
      });
    }
    if (url.includes('/api/v1/gameweeks')) {
      return mockJson([
        { id: 13, name: 'Gameweek 13', finished: true, status: 'FINISHED' },
        { id: 14, name: 'Gameweek 14', is_next: true, status: 'UPCOMING' },
        { id: 15, name: 'Gameweek 15', status: 'UPCOMING' },
      ]);
    }
    if (url.includes('/api/v1/user-squad/season-history')) {
      return mockJson({ history_available: true, history_rows: [], chips_status: [] });
    }
    if (url.includes('/api/v1/user-squad')) {
      return mockJson(buildMinimalSquad());
    }
    if (url.includes('/api/v1/decision/lineup-intelligence')) {
      return mockJson({ status: 'OK', target_gameweek: 14, formation_options: [], squad_risk_profiles: [] });
    }
    if (url.includes('/api/v1/decision/transfer-planner')) {
      return mockJson({
        status: 'OK',
        target_gameweek: 14,
        mode: 'MEDIUM_TERM',
        horizon_gameweeks: [14, 15, 16, 17],
        transfer_allowance: { free_transfers: 2, bank: 10, bank_str: '£1.0m' },
        recommended_plan: {
          plan_id: 'plan_0',
          strategy_label: 'Roll Transfers',
          num_transfers: 0,
          transfer_hit_cost_pts: 0,
          free_transfers_next_gw: 3,
          gross_xp_gain: 0,
          net_xp_gain: 0,
          resulting_bank_str: '£1.0m',
          transfers: [],
          is_recommended: true,
        },
        alternative_plans: [],
      });
    }
    if (url.includes('/api/v1/mini-league/strategy')) {
      fetchCounts.miniLeague += 1;
      return mockJson({
        status: 'UNAVAILABLE',
        message: 'Live FPL API requests are disabled in synthetic demo mode.',
        leagues: [],
        warnings: [],
      });
    }
    if (url.includes('/api/v1/decision/roll-vs-transfer')) {
      return mockJson({ target_gameweek: 14, recommendation: { recommended_action: 'ROLL', explanation: 'Roll transfer.' }, ranked_transfers: [] });
    }
    if (url.includes('/api/v1/players/explorer')) {
      fetchCounts.explorer += 1;
      return mockJson([
        { id: 5, web_name: 'Saka', position: 'MID', team_name: 'ARS', now_cost: 102, price_str: '£10.2m', total_xp: 7.4, xMins: 88, total_points: 112, event_points: 10, status: 'a', next_3_fixtures: [] },
      ]);
    }
    if (url.includes('/api/v1/players/leaders')) {
      return mockJson({
        current_gw: 13,
        is_available: true,
        has_nonzero_gw_points: true,
        leaders: [{ rank: 1, id: 5, web_name: 'Saka', position: 'MID', team_name: 'ARS', actual_gw_points: 10, gw_points_status: 'AVAILABLE' }],
      });
    }
    if (url.includes('/api/v1/projections/consensus_audit')) {
      fetchCounts.audit += 1;
      return mockJson([
        { id: 5, web_name: 'Saka', position: 'MID', team_name: 'ARS', price: 10.2, xMins: 88, p_start: 0.95, p_60_plus: 0.9, p_zero: 0.01, total_xp: 7.4, ownership_pct: 40, model_rank: 1, consensus_rank: 2, rank_gap: 1, classification: 'A. General Consensus Agreement' },
      ]);
    }
    if (url.includes('/api/v1/projections/benchmark')) {
      return mockJson({ target_gw: 14, benchmark_count: 0, missing_names: [], players: [] });
    }
    if (url.includes('/api/v1/projections/diagnostics')) {
      return mockJson([]);
    }
    if (url.includes('/api/v1/optimize/job')) {
      fetchCounts.optJob += 1;
      return mockJson({ job_id: 'job-nav-1', status: 'PENDING' });
    }
    if (url.includes('/api/v1/optimize/status/')) {
      return mockJson({ job_id: 'job-nav-1', status: 'COMPLETED', progress_pct: 100, step_number: 10, total_steps: 10, stage_message: 'Done' });
    }
    if (url.includes('/api/v1/optimize/result/')) {
      return mockJson({
        job_id: 'job-nav-1',
        status: 'COMPLETED',
        result: {
          optimization_mode: 'CURRENT_GW_PLUS_3',
          current_gw: 14,
          formation: '3-4-3',
          total_budget: 1000,
          total_cost: 990,
          total_cost_str: '£99.0m',
          bank: 10,
          bank_str: '£1.0m',
          current_gw_starting_xi_xp: 55,
          captain_contribution_xp: 7,
          total_current_gw_xp: 62,
          weighted_horizon_xp: 160,
          starting_11: buildMinimalSquad().starting_11,
          bench: buildMinimalSquad().bench,
          solver_status: 'OPTIMAL',
          is_optimal: true,
        },
      });
    }
    return mockJson({}, 404);
  });
  return fetchCounts;
}

function renderShell() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <AppShell />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe('AppShell 4-screen navigation, hash sync & state preservation', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState(null, '', '/');
    sessionStorage.clear();
  });

  it('navigates across all four areas, updates URL hashes, and preserves My Team & Optimizer state via visited-tab keep-alive', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', '/#my-team');
    const fetchCounts = installFullAppFetchMock();

    renderShell();

    // Starts on My Team without eagerly fetching Explorer, Audit, or Optimizer
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'My Team' })).toHaveAttribute('aria-current', 'page');
    });
    expect(fetchCounts.explorer).toBe(0);
    expect(fetchCounts.audit).toBe(0);
    expect(fetchCounts.optJob).toBe(0);
    expect(fetchCounts.miniLeague).toBe(0);

    // Navigate to Mini-League Strategy
    await user.click(screen.getByRole('button', { name: 'Mini-League' }));
    expect(window.location.hash).toBe('#mini-league');
    expect(await screen.findByText(/Mini-League Data Unavailable/i, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(fetchCounts.miniLeague).toBe(1);

    // Navigate to Player Explorer
    await user.click(screen.getByRole('button', { name: 'Player Explorer' }));
    expect(window.location.hash).toBe('#explorer');
    expect(await screen.findByText(/PLAYER EXPLORER & RESEARCH TOOL/i, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(fetchCounts.explorer).toBe(1);

    // Navigate to Model Audit
    await user.click(screen.getByRole('button', { name: 'Model Audit' }));
    expect(window.location.hash).toBe('#model-audit');
    expect(await screen.findByText(/EXPECTED MINUTES & ROLE COMPETITION AUDIT/i, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(fetchCounts.audit).toBe(1);

    // Navigate to Optimal (MILP) -> triggers solve once
    await user.click(screen.getByRole('button', { name: 'Optimal (MILP)' }));
    expect(window.location.hash).toBe('#optimizer');
    expect(await screen.findByText(/Theoretical Optimal XI/i, {}, { timeout: 4000 })).toBeInTheDocument();
    await waitFor(() => expect(fetchCounts.optJob).toBe(1));

    // Switch back to Player Explorer and then back to Optimal (MILP) -> cached state preserved, NO duplicate solve or explorer refetch!
    await user.click(screen.getByRole('button', { name: 'Player Explorer' }));
    await user.click(screen.getByRole('button', { name: 'Optimal (MILP)' }));
    expect(fetchCounts.optJob).toBe(1);
    expect(fetchCounts.explorer).toBe(1);
    expect(fetchCounts.audit).toBe(1);
  }, 15_000);

  it('supports direct hash navigation to #model-audit on initial load', async () => {
    window.history.replaceState(null, '', '/#model-audit');
    installFullAppFetchMock();

    renderShell();

    expect(await screen.findByText(/EXPECTED MINUTES & ROLE COMPETITION AUDIT/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Model Audit' })).toHaveAttribute('aria-current', 'page');
  });
});
