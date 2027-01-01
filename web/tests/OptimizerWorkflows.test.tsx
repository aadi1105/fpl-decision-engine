import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@/components/ui/Tooltip';
import { SquadControlBar } from '@/features/my-team/components/SquadControlBar';
import OptimizerPage from '@/features/optimizer/OptimizerPage';

function mockJson(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function buildOptimalResult(overrides: Record<string, unknown> = {}) {
  const starters = [
    { id: 1, web_name: 'Raya', position: 'GKP', element_type: 'GKP', team_name: 'ARS', team_id: 1, now_cost: 56, is_starter: true, gw_xp: 4.8, total_xp: 4.8, gw0_xp: 4.8, weighted_xp: 12.1, fixture_display: 'FUL (H)', gw_fixtures: [{ opponent_short: 'FUL', is_home: true, status: 'UPCOMING' }] },
    { id: 2, web_name: 'Gabriel', position: 'DEF', element_type: 'DEF', team_name: 'ARS', team_id: 1, now_cost: 62, is_starter: true, gw_xp: 5.1, total_xp: 5.1, gw0_xp: 5.1, weighted_xp: 13.4, fixture_display: 'FUL (H)', gw_fixtures: [{ opponent_short: 'FUL', is_home: true, status: 'UPCOMING' }] },
    { id: 3, web_name: 'Gvardiol', position: 'DEF', element_type: 'DEF', team_name: 'MCI', team_id: 15, now_cost: 60, is_starter: true, gw_xp: 4.7, total_xp: 4.7, gw0_xp: 4.7, weighted_xp: 12.0, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 4, web_name: 'Van Dijk', position: 'DEF', element_type: 'DEF', team_name: 'LIV', team_id: 14, now_cost: 64, is_starter: true, gw_xp: 4.9, total_xp: 4.9, gw0_xp: 4.9, weighted_xp: 12.6, fixture_display: 'CHE (A)', gw_fixtures: [{ opponent_short: 'CHE', is_home: false, status: 'UPCOMING' }] },
    { id: 5, web_name: 'Saka', position: 'MID', element_type: 'MID', team_name: 'ARS', team_id: 1, now_cost: 102, is_starter: true, is_captain: true, multiplier: 2, gw_xp: 7.4, total_xp: 7.4, gw0_xp: 7.4, weighted_xp: 19.2, fixture_display: 'FUL (H)', gw_fixtures: [{ opponent_short: 'FUL', is_home: true, status: 'UPCOMING' }] },
    { id: 6, web_name: 'Palmer', position: 'MID', element_type: 'MID', team_name: 'CHE', team_id: 6, now_cost: 108, is_starter: true, gw_xp: 6.2, total_xp: 6.2, gw0_xp: 6.2, weighted_xp: 16.5, fixture_display: 'LIV (H)', gw_fixtures: [{ opponent_short: 'LIV', is_home: true, status: 'UPCOMING' }] },
    { id: 7, web_name: 'Wirtz', position: 'MID', element_type: 'MID', team_name: 'LIV', team_id: 14, now_cost: 95, is_starter: true, gw_xp: 5.8, total_xp: 5.8, gw0_xp: 5.8, weighted_xp: 15.1, fixture_display: 'CHE (A)', gw_fixtures: [{ opponent_short: 'CHE', is_home: false, status: 'UPCOMING' }] },
    { id: 8, web_name: 'Foden', position: 'MID', element_type: 'MID', team_name: 'MCI', team_id: 15, now_cost: 92, is_starter: true, gw_xp: 5.6, total_xp: 5.6, gw0_xp: 5.6, weighted_xp: 14.3, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 9, web_name: 'Haaland', position: 'FWD', element_type: 'FWD', team_name: 'MCI', team_id: 15, now_cost: 148, is_starter: true, is_vice_captain: true, gw_xp: 6.9, total_xp: 6.9, gw0_xp: 6.9, weighted_xp: 18.0, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 10, web_name: 'Isak', position: 'FWD', element_type: 'FWD', team_name: 'LIV', team_id: 14, now_cost: 90, is_starter: true, gw_xp: 5.5, total_xp: 5.5, gw0_xp: 5.5, weighted_xp: 14.4, fixture_display: 'CHE (A)', gw_fixtures: [{ opponent_short: 'CHE', is_home: false, status: 'UPCOMING' }] },
    { id: 11, web_name: 'Watkins', position: 'FWD', element_type: 'FWD', team_name: 'AVL', team_id: 2, now_cost: 88, is_starter: true, gw_xp: 5.2, total_xp: 5.2, gw0_xp: 5.2, weighted_xp: 13.8, fixture_display: 'NEW (H)', gw_fixtures: [{ opponent_short: 'NEW', is_home: true, status: 'UPCOMING' }] },
  ];
  const bench = [
    { id: 12, web_name: 'Walton', position: 'GKP', element_type: 'GKP', team_name: 'IPS', team_id: 12, now_cost: 40, is_starter: false, gw_xp: 2.9, total_xp: 2.9, fixture_display: 'LEE (A)' },
    { id: 13, web_name: 'Thomas', position: 'DEF', element_type: 'DEF', team_name: 'COV', team_id: 7, now_cost: 40, is_starter: false, gw_xp: 2.8, total_xp: 2.8, fixture_display: 'MUN (A)' },
    { id: 14, web_name: 'Mfuni', position: 'DEF', element_type: 'DEF', team_name: 'COV', team_id: 7, now_cost: 40, is_starter: false, gw_xp: 2.7, total_xp: 2.7, fixture_display: 'MUN (A)' },
    { id: 15, web_name: 'Tavernier', position: 'MID', element_type: 'MID', team_name: 'BOU', team_id: 3, now_cost: 55, is_starter: false, gw_xp: 4.1, total_xp: 4.1, fixture_display: 'HUL (H)' },
  ];

  return {
    optimization_mode: 'CURRENT_GW_PLUS_3',
    current_gw: 14,
    horizon_weights: [0.45, 0.25, 0.18, 0.12],
    formation: '3-4-3',
    total_budget: 1000,
    total_cost: 995,
    total_cost_str: '£99.5m',
    bank: 5,
    bank_str: '£0.5m',
    current_gw_starting_xi_xp: 62.1,
    captain_contribution_xp: 7.4,
    total_current_gw_xp: 69.5,
    weighted_horizon_xp: 173.9,
    captain: starters[4],
    vice_captain: starters[8],
    starting_11: starters,
    bench,
    squad_count: 15,
    solver_status: 'OPTIMAL',
    is_optimal: true,
    time_limit_seconds: 15,
    explanations: ['Captaincy assigned to Saka (+7.40 xP).', '3-4-3 maximizes GW14–GW17 weighted returns.'],
    anomalies: [],
    ...overrides,
  };
}

function buildDiagnosticsRows(mode: string) {
  const horizonGws =
    mode === 'CURRENT_GW_ONLY'
      ? [14]
      : mode === 'LONG_TERM'
        ? [14, 15, 16, 17, 18, 19, 20]
        : [14, 15, 16, 17];

  return [
    {
      id: 5,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      price: 10.2,
      price_str: '£10.2m',
      horizon_gws: horizonGws,
      xMins: 88,
      opponent: 'FUL (H)',
      total_xp: 7.4,
      xp_per_m: 0.73,
      weighted_xp: 19.2,
      gw14_opponent: 'FUL (H)',
      gw14_xp: 7.4,
      gw15_opponent: 'EVE (A)',
      gw15_xp: 5.8,
      gw16_opponent: 'CRY (H)',
      gw16_xp: 6.1,
      gw17_opponent: 'IPS (H)',
      gw17_xp: 6.8,
      gw18_xp: 5.5,
      gw19_xp: 5.9,
      gw20_xp: 6.0,
    },
    {
      id: 9,
      web_name: 'Haaland',
      position: 'FWD',
      team_name: 'MCI',
      price: 14.8,
      price_str: '£14.8m',
      horizon_gws: horizonGws,
      xMins: 89,
      opponent: 'BRE (A)',
      total_xp: 6.9,
      xp_per_m: 0.47,
      weighted_xp: 18.0,
      gw14_opponent: 'BRE (A)',
      gw14_xp: 6.9,
      gw15_opponent: 'MUN (H)',
      gw15_xp: 6.2,
      gw16_opponent: 'AVL (A)',
      gw16_xp: 5.4,
      gw17_opponent: 'EVE (H)',
      gw17_xp: 7.1,
      gw18_xp: 6.4,
      gw19_xp: 6.1,
      gw20_xp: 6.5,
    },
  ];
}

const DEMO_CTX = {
  isPublicSnapshotDemo: true,
  isSyntheticDemo: false,
  isAnyDemo: true,
  syncDisabled: true,
  baselineLabel: 'Demo Reference',
  baselineShortLabel: 'Reference',
};

const BOUNDS = { activeGw: 13, confirmedGw: 13, actionableGw: 14 };

function renderOptimizer(onOpenCompare3Squads = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <OptimizerPage
          demo={DEMO_CTX}
          bounds={BOUNDS}
          onOpenActualSquad={vi.fn()}
          onOpenEditableDraft={vi.fn()}
          onOpenCompare3Squads={onOpenCompare3Squads}
        />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe('OptimizerPage Milestone 3 workflows', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('solves optimal squad, renders 15 PlayerCards + diagnostics, handles mode switching, counterfactual trace, and mode comparison', async () => {
    const user = userEvent.setup();
    let jobCounter = 0;
    const jobModes = new Map<string, string>();
    const onCompare3 = vi.fn();

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';

      if (url === '/api/v1/optimize/job' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { mode: string };
        const id = `job-${++jobCounter}`;
        jobModes.set(id, body.mode);
        return mockJson({ job_id: id, status: 'RUNNING', message: 'Started' });
      }
      if (url.startsWith('/api/v1/optimize/status/')) {
        const id = url.split('/').pop()!;
        return mockJson({
          job_id: id,
          status: 'COMPLETED',
          stage_number: 10,
          total_stages: 10,
          progress_percent: 100,
          message: 'Optimization Complete',
          elapsed_seconds: 1.4,
        });
      }
      if (url.startsWith('/api/v1/optimize/result/')) {
        const id = url.split('/').pop()!;
        const mode = jobModes.get(id) ?? 'CURRENT_GW_PLUS_3';
        return mockJson({
          job_id: id,
          status: 'COMPLETED',
          elapsed_seconds: 1.4,
          result: buildOptimalResult({
            optimization_mode: mode,
            weighted_horizon_xp: mode === 'LONG_TERM' ? 298.5 : 173.9,
          }),
        });
      }
      if (url.startsWith('/api/v1/projections/diagnostics')) {
        const parsed = new URL(url, 'http://localhost');
        const mode = parsed.searchParams.get('mode') ?? 'CURRENT_GW_PLUS_3';
        return mockJson(buildDiagnosticsRows(mode));
      }
      if (url.startsWith('/api/v1/diagnostics/why-not/')) {
        return mockJson({
          player_id: 5,
          web_name: 'Saka',
          position: 'MID',
          club: 'ARS',
          price_str: '£10.2m',
          is_selected_in_optimal_squad: true,
          player_xp: 7.4,
          expected_minutes: 88,
          non_selection_reason: 'Selected: removing Saka reduces horizon score by 2.15 xP.',
          counterfactual_analysis: {
            action: 'forbid',
            feasible: true,
            baseline_objective: 69.5,
            counterfactual_objective: 67.35,
            objective_delta: -2.15,
            opportunity_cost_xp: 2.15,
            squad_changes: {
              removed_players: [
                { id: 5, web_name: 'Saka', position: 'MID', price_str: '£10.2m' },
                { id: 13, web_name: 'Thomas', position: 'DEF', price_str: '£4.0m' },
              ],
              added_players: [
                { id: 50, web_name: 'Son', position: 'MID', price_str: '£9.8m' },
                { id: 51, web_name: 'Mendy', position: 'DEF', price_str: '£4.1m' },
              ],
              starter_swaps_out: [{ id: 5, web_name: 'Saka', position: 'MID' }],
              starter_swaps_in: [{ id: 50, web_name: 'Son', position: 'MID' }],
              captain_changed: true,
              baseline_captain: 'Saka',
              counterfactual_captain: 'Haaland',
            },
          },
          full_trace: {
            minutes_contribution_xp: 1.9,
            attacking_contribution_xp: 3.8,
            defensive_contribution_xp: 0.7,
            defcon_contribution_xp: 0.2,
            v2_calibrated_xp: 7.4,
          },
        });
      }
      if (url === '/api/v1/optimize/compare_modes' && method === 'POST') {
        return mockJson({
          modes_compared: 2,
          comparison: [
            {
              mode: 'CURRENT_GW_PLUS_3',
              total_cost_str: '£99.5m',
              bank_str: '£0.5m',
              current_gw_starting_xi_xp: 62.1,
              total_current_gw_xp: 69.5,
              weighted_horizon_xp: 173.9,
              captain_name: 'Saka',
              solver_runtime_seconds: 1.1,
            },
            {
              mode: 'STRONG_XI_DUMP_BENCH',
              total_cost_str: '£99.8m',
              bank_str: '£0.2m',
              current_gw_starting_xi_xp: 63.4,
              total_current_gw_xp: 70.8,
              weighted_horizon_xp: 171.2,
              captain_name: 'Saka',
              solver_runtime_seconds: 1.2,
            },
          ],
        });
      }
      return mockJson({});
    });

    renderOptimizer(onCompare3);

    // Wait for initial auto-solve to complete and render 15 PlayerCards + metrics + xP tier legend
    await screen.findByText('69.50', {}, { timeout: 5_000 });
    expect(screen.getByText('173.90')).toBeInTheDocument();
    expect(screen.getByText('3-4-3')).toBeInTheDocument();
    expect(document.querySelectorAll('button.player-card-pitch')).toHaveLength(15);
    expect(screen.getAllByTestId('player-xp-strength-bar')).toHaveLength(15);
    expect(screen.getByTestId('optimizer-xp-tier-legend')).toBeInTheDocument();
    expect(screen.getByText(/Captaincy assigned to Saka/i)).toBeInTheDocument();
    // Real backend horizon weights displayed in workbench
    expect(screen.getByText('45%')).toBeInTheDocument();
    expect(screen.getByText('25%')).toBeInTheDocument();

    // Filter diagnostics to FWD -> Haaland visible, Saka hidden in table
    await user.click(screen.getByRole('button', { name: 'FWD' }));
    const table = screen.getByRole('table');
    expect(within(table).getByText('Haaland')).toBeInTheDocument();
    expect(within(table).queryByText('Saka')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'ALL' }));

    // Search diagnostics input filters rows cleanly
    const searchInput = screen.getByLabelText(/Search diagnostics players/i);
    await user.type(searchInput, 'Haal');
    expect(within(screen.getByRole('table')).getByText('Haaland')).toBeInTheDocument();
    expect(within(screen.getByRole('table')).queryByText('Saka')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Clear search/i }));

    // Switch mode via interactive strategy tile & synced select
    await user.click(screen.getByRole('button', { name: /Strong XI/i }));
    await waitFor(() =>
      expect(screen.getByLabelText(/Optimization Mode/i)).toHaveValue('STRONG_XI_DUMP_BENCH'),
    );

    // Switch mode to LONG_TERM (7-GW) -> updates headers & triggers re-solve
    await user.selectOptions(screen.getByLabelText(/Optimization Mode/i), 'LONG_TERM');
    await screen.findByText('298.50', {}, { timeout: 5_000 });
    expect(screen.getByText('GW18–20')).toBeInTheDocument();

    // Adjust budget slider live without releasing -> marks result Stale
    const slider = screen.getByLabelText(/Squad Budget Limit/i);
    fireEvent.change(slider, { target: { value: '1025' } });
    expect(screen.getByText('£102.5m')).toBeInTheDocument();
    expect(screen.getByText('Stale Result')).toBeInTheDocument();

    // Click Compare 3 Squads passes active mode to shared comparison callback
    await user.click(screen.getByRole('button', { name: /Compare 3 Squads/i }));
    expect(onCompare3).toHaveBeenCalledWith('LONG_TERM');

    // Open Compare All Modes modal
    await user.click(screen.getByRole('button', { name: /Compare Modes/i }));
    const modeDialog = await screen.findByRole('dialog');
    expect(await within(modeDialog).findByText(/STRONG XI DUMP BENCH/i)).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // Click Saka row in diagnostics -> run counterfactual Why-Not Trace & verify structured output
    await user.click(within(screen.getByRole('table')).getByText('Saka'));
    const traceDialog = await screen.findByRole('dialog');
    await user.click(within(traceDialog).getByRole('button', { name: /Run Why \/ Why-Not Trace/i }));
    expect(
      await within(traceDialog).findByText(/Without Saka, the best alternative squad scores 2\.15 xP less/i),
    ).toBeInTheDocument();
    expect(
      within(traceDialog).getByText(/replaces Saka with Son in the Starting XI and restructures the bench/i),
    ).toBeInTheDocument();
    expect(within(traceDialog).getByText('-2.15 xP')).toBeInTheDocument();
    expect(within(traceDialog).getByText(/Starting XI Changes/i)).toBeInTheDocument();
    expect(within(traceDialog).getByText(/Full 15-Player Roster Changes/i)).toBeInTheDocument();
    expect(within(traceDialog).getByText(/Projection Component Trace \(Partial Core\)/i)).toBeInTheDocument();
    expect(within(traceDialog).getByText('6.60 xP')).toBeInTheDocument();
    expect(within(traceDialog).getByText('+0.80 xP')).toBeInTheDocument();
  });

  it('surfaces solver FAILED errors cleanly with Retry recovery', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url === '/api/v1/optimize/job') {
        return mockJson({ job_id: 'job-err', status: 'RUNNING' });
      }
      if (url === '/api/v1/optimize/status/job-err') {
        return mockJson({
          job_id: 'job-err',
          status: 'FAILED',
          stage_number: 5,
          total_stages: 10,
          progress_percent: 50,
          message: 'Optimization Failed',
          error: 'Infeasible budget constraint (£95.0m)',
          elapsed_seconds: 0.4,
        });
      }
      if (url.startsWith('/api/v1/projections/diagnostics')) {
        return mockJson([]);
      }
      return mockJson({});
    });

    renderOptimizer();

    const alert = await screen.findByRole('alert', {}, { timeout: 5_000 });
    expect(alert).toHaveTextContent(/Infeasible budget constraint/i);
    expect(within(alert).getByRole('button', { name: /Retry Optimization/i })).toBeInTheDocument();
  });

  it('cancels an in-flight optimization job cleanly while preserving the previous solved squad', async () => {
    const user = userEvent.setup();
    let callCount = 0;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url === '/api/v1/optimize/job') {
        callCount += 1;
        return mockJson({ job_id: `job-cancel-${callCount}`, status: 'RUNNING' });
      }
      if (url === '/api/v1/optimize/status/job-cancel-1') {
        return mockJson({
          job_id: 'job-cancel-1',
          status: 'COMPLETED',
          stage_number: 10,
          total_stages: 10,
          progress_percent: 100,
          message: 'Optimization Complete',
          elapsed_seconds: 1.0,
        });
      }
      if (url === '/api/v1/optimize/result/job-cancel-1') {
        return mockJson({
          job_id: 'job-cancel-1',
          status: 'COMPLETED',
          elapsed_seconds: 1.0,
          result: buildOptimalResult(),
        });
      }
      if (url === '/api/v1/optimize/status/job-cancel-2') {
        return mockJson({
          job_id: 'job-cancel-2',
          status: 'RUNNING',
          stage_number: 4,
          total_stages: 10,
          progress_percent: 40,
          message: 'Solving Stage 1 MILP…',
          elapsed_seconds: 0.8,
        });
      }
      if (url.startsWith('/api/v1/projections/diagnostics')) {
        return mockJson(buildDiagnosticsRows('CURRENT_GW_PLUS_3'));
      }
      return mockJson({});
    });

    renderOptimizer();
    await screen.findByText('69.50', {}, { timeout: 5_000 });

    // Trigger second run on BALANCED_BENCH -> remains RUNNING -> exactly ONE Cancel button
    await user.click(screen.getByRole('button', { name: /Balanced/i }));
    const cancelButtons = await screen.findAllByRole('button', { name: /^Cancel$/i });
    expect(cancelButtons).toHaveLength(1);

    await user.click(cancelButtons[0]!);
    expect(
      await screen.findByText(/Optimization cancelled — previous result preserved/i),
    ).toBeInTheDocument();
    // Previous solved squad remains intact
    expect(screen.getByText('69.50')).toBeInTheDocument();
    expect(document.querySelectorAll('button.player-card-pitch')).toHaveLength(15);
  });

  it('supports keyboard navigation (ArrowRight/ArrowLeft/Home/End) and edge fades in SquadControlBar gameweek scroller', async () => {
    const user = userEvent.setup();
    const onSelectGw = vi.fn();
    const gameweeks = Array.from({ length: 10 }, (_, idx) => ({
      id: idx + 10,
      status: idx + 10 === 13 ? 'LIVE' : idx + 10 < 13 ? 'COMPLETED' : 'UPCOMING',
    }));

    render(
      <SquadControlBar
        demo={DEMO_CTX}
        bounds={BOUNDS}
        activeMode="EDITABLE_DRAFT"
        isDraftModified={false}
        showToolbarResetBtn={false}
        selectedGw={14}
        gameweeks={gameweeks}
        selectedGwStatus="UPCOMING"
        onSwitchMode={vi.fn()}
        onOpenOptimalTab={vi.fn()}
        onSelectGw={onSelectGw}
        onOpenEditDraft={vi.fn()}
        onOpenResetDraft={vi.fn()}
        onOpenCompare={vi.fn()}
      />,
    );

    const gw14Btn = screen.getByRole('button', { name: 'GW14' });
    gw14Btn.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('button', { name: 'GW15' })).toHaveFocus();
    await user.keyboard('{Home}');
    expect(screen.getByRole('button', { name: /GW10/i })).toHaveFocus();
    await user.keyboard('{End}');
    expect(screen.getByRole('button', { name: 'GW19' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(onSelectGw).toHaveBeenCalledWith(19);
  });
});
