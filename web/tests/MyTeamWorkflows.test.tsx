import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@/components/ui/Tooltip';
import { MyTeamPage } from '@/features/my-team/MyTeamPage';

function buildFixtureSquad(overrides: Record<string, unknown> = {}) {
  const starters = [
    { id: 1, web_name: 'Tzolakis', position: 'GKP', team_name: 'HUL', team_id: 11, now_cost: 47, now_cost_str: '£4.7m', selling_price: 47, selling_price_str: '£4.7m', is_starter: true, gw_xp: 3.58, fixture_display: 'BOU (A)', gw_fixtures: [{ opponent_short: 'BOU', is_home: false, status: 'UPCOMING' }] },
    { id: 2, web_name: 'Bogle', position: 'DEF', team_name: 'LEE', team_id: 13, now_cost: 45, now_cost_str: '£4.5m', selling_price: 45, selling_price_str: '£4.5m', is_starter: true, gw_xp: 4.22, fixture_display: 'IPS (H)', gw_fixtures: [{ opponent_short: 'IPS', is_home: true, status: 'UPCOMING' }] },
    { id: 3, web_name: 'Silva', position: 'DEF', team_name: 'BOU', team_id: 3, now_cost: 50, now_cost_str: '£5.0m', selling_price: 50, selling_price_str: '£5.0m', is_starter: true, gw_xp: 4.02, fixture_display: 'HUL (H)', gw_fixtures: [{ opponent_short: 'HUL', is_home: true, status: 'UPCOMING' }] },
    { id: 4, web_name: 'De Cuyper', position: 'DEF', team_name: 'BHA', team_id: 5, now_cost: 48, now_cost_str: '£4.8m', selling_price: 48, selling_price_str: '£4.8m', is_starter: true, gw_xp: 3.55, fixture_display: 'NFO (A)', gw_fixtures: [{ opponent_short: 'NFO', is_home: false, status: 'UPCOMING' }] },
    { id: 5, web_name: 'Tavernier', position: 'MID', team_name: 'BOU', team_id: 3, now_cost: 56, now_cost_str: '£5.6m', selling_price: 56, selling_price_str: '£5.6m', is_starter: true, is_captain: true, multiplier: 2, gw_xp: 5.44, fixture_display: 'HUL (H)', gw_fixtures: [{ opponent_short: 'HUL', is_home: true, status: 'UPCOMING' }] },
    { id: 6, web_name: 'Wirtz', position: 'MID', team_name: 'LIV', team_id: 14, now_cost: 95, now_cost_str: '£9.5m', selling_price: 95, selling_price_str: '£9.5m', is_starter: true, gw_xp: 4.66, fixture_display: 'CHE (A)', gw_fixtures: [{ opponent_short: 'CHE', is_home: false, status: 'UPCOMING' }] },
    { id: 7, web_name: 'Groß', position: 'MID', team_name: 'BHA', team_id: 5, now_cost: 65, now_cost_str: '£6.5m', selling_price: 65, selling_price_str: '£6.5m', is_starter: true, gw_xp: 4.31, fixture_display: 'NFO (A)', gw_fixtures: [{ opponent_short: 'NFO', is_home: false, status: 'UPCOMING' }] },
    { id: 8, web_name: 'Cherki', position: 'MID', team_name: 'MCI', team_id: 15, now_cost: 70, now_cost_str: '£7.0m', selling_price: 70, selling_price_str: '£7.0m', is_starter: true, gw_xp: 4.17, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 9, web_name: 'Foden', position: 'MID', team_name: 'MCI', team_id: 15, now_cost: 92, now_cost_str: '£9.2m', selling_price: 92, selling_price_str: '£9.2m', is_starter: true, gw_xp: 4.05, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 10, web_name: 'Haaland', position: 'FWD', team_name: 'MCI', team_id: 15, now_cost: 148, now_cost_str: '£14.8m', selling_price: 148, selling_price_str: '£14.8m', is_starter: true, is_vice_captain: true, gw_xp: 4.75, fixture_display: 'BRE (A)', gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'UPCOMING' }] },
    { id: 11, web_name: 'Isak', position: 'FWD', team_name: 'LIV', team_id: 14, now_cost: 90, now_cost_str: '£9.0m', selling_price: 90, selling_price_str: '£9.0m', is_starter: true, gw_xp: 4.3, fixture_display: 'CHE (A)', gw_fixtures: [{ opponent_short: 'CHE', is_home: false, status: 'UPCOMING' }] },
  ];
  const bench = [
    { id: 12, web_name: 'Walton', position: 'GKP', team_name: 'IPS', team_id: 12, now_cost: 42, now_cost_str: '£4.2m', selling_price: 42, selling_price_str: '£4.2m', is_starter: false, gw_xp: 3.15, fixture_display: 'LEE (A)', gw_fixtures: [{ opponent_short: 'LEE', is_home: false, status: 'UPCOMING' }] },
    { id: 13, web_name: 'Thomas', position: 'DEF', team_name: 'COV', team_id: 7, now_cost: 40, now_cost_str: '£4.0m', selling_price: 40, selling_price_str: '£4.0m', is_starter: false, gw_xp: 2.96, fixture_display: 'MUN (A)', gw_fixtures: [{ opponent_short: 'MUN', is_home: false, status: 'UPCOMING' }] },
    { id: 14, web_name: 'Mfuni', position: 'DEF', team_name: 'COV', team_id: 7, now_cost: 40, now_cost_str: '£4.0m', selling_price: 40, selling_price_str: '£4.0m', is_starter: false, gw_xp: 2.85, fixture_display: 'MUN (A)', gw_fixtures: [{ opponent_short: 'MUN', is_home: false, status: 'UPCOMING' }] },
    { id: 15, web_name: 'Thomas-Asante', position: 'FWD', team_name: 'COV', team_id: 7, now_cost: 50, now_cost_str: '£5.0m', selling_price: 50, selling_price_str: '£5.0m', is_starter: false, gw_xp: 3.33, fixture_display: 'MUN (A)', gw_fixtures: [{ opponent_short: 'MUN', is_home: false, status: 'UPCOMING' }] },
  ];

  return {
    squad_id: 1,
    gw: 14,
    squad_kind: 'EDITABLE_DRAFT',
    is_future: true,
    is_editable_draft: true,
    demo_kind: 'public_snapshot',
    name: 'Decision XI',
    team_name: 'Decision XI',
    manager_name: 'Demo Manager',
    confirmed_gw: 13,
    target_gw: 14,
    projection_gw: 14,
    bank: 15,
    bank_str: '£1.5m',
    free_transfers: 2,
    active_chip: null,
    starting_xi_base_xp: 47.05,
    captain_bonus_xp: 5.44,
    total_projected_xp: 52.49,
    starting_xi_xp: 52.49,
    bench_xp: 12.29,
    current_market_value_str: '£98.5m',
    last_deadline_value_str: '£98.5m',
    selling_value_str: '£98.5m',
    is_local_draft: false,
    matches_actual_fpl_squad: true,
    draft_transfers_made_count: 0,
    draft_transfer_hit_pts: 0,
    can_undo_draft_transfer: false,
    draft_based_on_older_official: false,
    captain_id: 5,
    vice_captain_id: 10,
    starting_11: starters,
    bench,
    ...overrides,
  };
}

function renderMyTeam() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MyTeamPage />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

function mockJson(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('MyTeamPage Milestone 2 workflows', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it('completes transfer preview -> apply -> undo -> reset draft workflow cleanly', async () => {
    const user = userEvent.setup();
    let draftState = buildFixtureSquad();
    const officialState = buildFixtureSquad({
      gw: 13,
      squad_kind: 'ACTUAL_FPL_SQUAD',
      is_future: false,
      is_live: true,
      is_read_only: true,
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';

      if (url.startsWith('/api/v1/season/state')) {
        return mockJson({
          active_gameweek: 13,
          next_actionable_gameweek: 14,
          is_live: true,
          demo_mode: true,
          public_snapshot_mode: true,
          demo_kind: 'public_snapshot',
          sync_disabled: true,
        });
      }
      if (url.startsWith('/api/v1/gameweeks')) {
        return mockJson([
          { id: 13, is_current: true, status: 'LIVE' },
          { id: 14, is_next: true, status: 'UPCOMING' },
        ]);
      }
      if (url === '/api/v1/user-squad' && method === 'GET') return mockJson(draftState);
      if (url === '/api/v1/user-squad/official') return mockJson(officialState);
      if (url === '/api/v1/user-squad/gameweek/14') return mockJson(draftState);
      if (url === '/api/v1/user-squad/gameweek/13') return mockJson(officialState);
      if (url.startsWith('/api/v1/user-squad/season-history')) {
        return mockJson({
          history_available: false,
          chips_status: [{ label: 'Wildcard', status: 'UNAVAILABLE (DEMO)', is_available: false }],
          history_rows: [],
        });
      }
      if (url.startsWith('/api/v1/decision/lineup-intelligence')) {
        return mockJson({
          status: 'OK',
          target_gameweek: 14,
          current_gameweek: 13,
          current_lineup: {
            formation: '3-5-2',
            starter_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
            bench_ids: [12, 13, 14, 15],
            captain_id: 5,
            captain_name: 'Tavernier',
            vice_captain_id: 10,
            vice_captain_name: 'Haaland',
            total_projected_xp: 52.49,
            effective_expected_xp: 54.0,
          },
          recommended_lineup: {
            rank: 1,
            is_recommended: true,
            formation: '3-5-2',
            starter_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
            bench_ids: [12, 13, 14, 15],
            starters: [],
            bench_order: { bench_ids: [12, 13, 14, 15], slots: [], total_auto_sub_ev: 1.5 },
            captain_id: 5,
            captain_name: 'Tavernier',
            vice_captain_id: 10,
            vice_captain_name: 'Haaland',
            total_projected_xp: 52.49,
            effective_expected_xp: 54.0,
            delta_projected_xp_vs_current: 0,
            delta_effective_xp_vs_current: 0,
            promoted_to_xi_ids: [],
            benched_from_xi_ids: [],
          },
          formation_options: [],
          squad_risk_profiles: [],
        });
      }
      if (url.startsWith('/api/v1/decision/transfer-planner')) {
        return mockJson({
          status: 'OK',
          target_gameweek: 14,
          current_gameweek: 13,
          mode: 'MEDIUM_TERM',
          horizon_label: 'Medium Term (4 GWs)',
          horizon_gameweeks: [14, 15, 16, 17],
          transfer_allowance: {
            free_transfers: 2,
            bank: 15,
            bank_str: '£1.5m',
            squad_value: 985,
            squad_value_str: '£98.5m',
            selling_value: 985,
            selling_value_str: '£98.5m',
            active_chip: null,
            hit_exposure_summary: 'First 2 transfers free; -4 pts per additional transfer',
            confirmed_transfers_current_gw: 0,
            pending_draft_transfers_count: 0,
            pending_draft_hit_pts: 0,
          },
          recommended_plan: {
            plan_id: 'plan_0',
            strategy_label: 'Roll Transfers',
            num_transfers: 0,
            transfer_hit_cost_pts: 0,
            free_transfers_next_gw: 3,
            gross_xp_gain: 0,
            net_xp_gain: 0,
            decision_score_vs_roll: 0,
            resulting_bank: 15,
            resulting_bank_str: '£1.5m',
            transfers: [],
            is_recommended: true,
          },
          alternative_plans: [
            {
              plan_id: 'plan_0',
              strategy_label: 'Roll Transfers',
              num_transfers: 0,
              transfer_hit_cost_pts: 0,
              free_transfers_next_gw: 3,
              gross_xp_gain: 0,
              net_xp_gain: 0,
              decision_score_vs_roll: 0,
              resulting_bank: 15,
              resulting_bank_str: '£1.5m',
              transfers: [],
              is_recommended: true,
            },
          ],
          conviction: 'CLEAR',
          conviction_label: 'Clear Edge',
          reasons: ['Hold squad.'],
          why_fewer_or_roll: 'Rolling preserves 3 FT.',
        });
      }
      if (url.startsWith('/api/v1/decision/roll-vs-transfer')) {
        return mockJson({
          target_gameweek: 14,
          mode: 'MEDIUM_TERM',
          recommendation: {
            recommended_action: 'ROLL',
            explanation: 'Hold squad.',
            details: { delta_vs_roll: 0, transfer_cost_pts: 0 },
          },
          roll_baseline: { net_projected_xp: 120.4, resulting_free_transfers: 3 },
          ranked_transfers: [],
        });
      }
      if (url.startsWith('/api/v1/players/explorer') || url.startsWith('/api/v1/players')) {
        return mockJson([
          {
            id: 99,
            web_name: 'Saka',
            position: 'MID',
            team_id: 1,
            team_name: 'ARS',
            now_cost: 65,
            gw_xp: 6.8,
            fixture_display: 'FUL (H)',
          },
        ]);
      }
      if (url === '/api/v1/user-squad/draft/transfer-preview' && method === 'POST') {
        return mockJson({
          is_legal: true,
          target_gw: 14,
          player_out: {
            id: 5,
            web_name: 'Tavernier',
            position: 'MID',
            team_name: 'BOU',
            selling_price: 56,
            selling_price_str: '£5.6m',
            gw_xp: 5.44,
          },
          player_in: {
            id: 99,
            web_name: 'Saka',
            position: 'MID',
            team_name: 'ARS',
            now_cost: 65,
            now_cost_str: '£6.5m',
            gw_xp: 6.8,
          },
          current_bank: 15,
          current_bank_str: '£1.5m',
          resulting_bank: 6,
          resulting_bank_str: '£0.6m',
          current_free_transfers: 2,
          resulting_free_transfers: 1,
          transfer_cost_pts: 0,
          cumulative_draft_hit_pts: 0,
        });
      }
      if (url === '/api/v1/user-squad/draft/transfer' && method === 'POST') {
        draftState = buildFixtureSquad({
          bank: 6,
          bank_str: '£0.6m',
          free_transfers: 1,
          is_local_draft: true,
          matches_actual_fpl_squad: false,
          can_undo_draft_transfer: true,
          draft_transfers_made_count: 1,
          draft_changes: { transfers_in: ['Saka'], transfers_out: ['Tavernier'] },
          draft_change_summary: {
            transfers_in: ['Saka'],
            transfers_out: ['Tavernier'],
            transfers_made_count: 1,
            total_changes_count: 1,
          },
          starting_11: draftState.starting_11.map((p) =>
            p.id === 5
              ? { ...p, id: 99, web_name: 'Saka', team_name: 'ARS', team_id: 1, gw_xp: 6.8 }
              : p,
          ),
        });
        return mockJson(draftState);
      }
      if (url === '/api/v1/user-squad/draft/undo-transfer' && method === 'POST') {
        draftState = buildFixtureSquad();
        return mockJson(draftState);
      }
      return mockJson({});
    });

    renderMyTeam();

    // Wait for pitch to render
    await screen.findAllByText('Tavernier');
    expect(screen.getByText('52.49')).toBeInTheDocument();

    // All 15 squad cards (11 starters + 4 substitutes) share one consistent xP bar scale & semantic tiers
    const xpBars = screen.getAllByTestId('player-xp-strength-bar');
    expect(xpBars).toHaveLength(15);
    const ceilings = new Set(xpBars.map((el) => el.getAttribute('data-xp-scale-ceiling')));
    expect(Array.from(ceilings)).toEqual(['8.00']);

    const tierCounts = xpBars.reduce<Record<string, number>>((acc, el) => {
      const tier = el.getAttribute('data-xp-tier') ?? 'none';
      acc[tier] = (acc[tier] ?? 0) + 1;
      return acc;
    }, {});
    expect(tierCounts).toEqual({ high: 9, medium: 4, low: 2 });

    const legend = screen.getByTestId('xp-tier-legend');
    expect(legend).toHaveTextContent('4.00+ xP');
    expect(legend).toHaveTextContent('3.00–3.99');
    expect(legend).toHaveTextContent('<3.00');

    // Open Tavernier action modal -> verify cohesive header, actions, then Transfer Out -> Select Saka -> Confirm Transfer
    await user.click(screen.getByRole('button', { name: /Tavernier/i }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Captain')).toBeInTheDocument();
    expect(within(dialog).getByText('5.44 xP')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Make Captain/i })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Make Vice/i })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Substitute/i })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /View Full Player Profile/i })).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: /Transfer Out/i }));

    await within(dialog).findByText('Saka');
    await user.click(within(dialog).getByRole('button', { name: 'Select' }));

    await within(dialog).findByText('£0.6m');
    expect(within(dialog).getByText('Free (0 pts)')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: /Confirm Transfer/i }));

    // Pitch and Undo button should reflect applied transfer
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(await screen.findByText('Saka')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Undo Last Transfer/i })).toBeInTheDocument();

    // Click Undo Last Transfer -> restores Tavernier
    await user.click(screen.getByRole('button', { name: /Undo Last Transfer/i }));
    expect((await screen.findAllByText('Tavernier')).length).toBeGreaterThan(0);
  });

  it('consolidates stale-draft actions into one warning banner without duplicate reset or view buttons', async () => {
    const user = userEvent.setup();
    let draftState = buildFixtureSquad({
      is_local_draft: true,
      can_undo_draft_transfer: true,
      draft_based_on_older_official: true,
      draft_stale_warning: 'Your official FPL squad has changed since this draft was created.',
      draft_changes: { transfers_in: ['Saka'], transfers_out: ['Tavernier'] },
      draft_change_summary: {
        transfers_in: ['Saka'],
        transfers_out: ['Tavernier'],
        transfers_made_count: 1,
        total_changes_count: 1,
      },
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';

      if (url.startsWith('/api/v1/season/state')) {
        return mockJson({
          active_gameweek: 13,
          next_actionable_gameweek: 14,
          is_live: false,
          demo_mode: false,
        });
      }
      if (url.startsWith('/api/v1/gameweeks')) {
        return mockJson([
          { id: 13, is_current: true, status: 'COMPLETED' },
          { id: 14, is_next: true, status: 'UPCOMING' },
        ]);
      }
      if (url === '/api/v1/user-squad' || url === '/api/v1/user-squad/gameweek/14') {
        return mockJson(draftState);
      }
      if (url === '/api/v1/user-squad/official' || url === '/api/v1/user-squad/gameweek/13') {
        return mockJson(
          buildFixtureSquad({
            gw: 13,
            squad_kind: 'ACTUAL_FPL_SQUAD',
            is_future: false,
            is_completed: true,
          }),
        );
      }
      if (url.startsWith('/api/v1/user-squad/season-history')) {
        return mockJson({ history_available: true, chips_status: [], history_rows: [] });
      }
      if (url.startsWith('/api/v1/decision/lineup-intelligence')) {
        return mockJson({ status: 'OK', target_gameweek: 14, formation_options: [], squad_risk_profiles: [] });
      }
      if (url.startsWith('/api/v1/decision/transfer-planner')) {
        return mockJson({
          status: 'OK',
          target_gameweek: 14,
          mode: 'MEDIUM_TERM',
          horizon_gameweeks: [14, 15, 16, 17],
          transfer_allowance: { free_transfers: 2, bank: 15, bank_str: '£1.5m' },
          recommended_plan: {
            plan_id: 'plan_0',
            strategy_label: 'Roll Transfers',
            num_transfers: 0,
            transfer_hit_cost_pts: 0,
            free_transfers_next_gw: 3,
            gross_xp_gain: 0,
            net_xp_gain: 0,
            resulting_bank_str: '£1.5m',
            transfers: [],
            is_recommended: true,
          },
          alternative_plans: [],
        });
      }
      if (url.startsWith('/api/v1/decision/roll-vs-transfer')) {
        return mockJson({
          target_gameweek: 14,
          recommendation: { recommended_action: 'ROLL', details: {} },
          roll_baseline: { net_projected_xp: 100, resulting_free_transfers: 2 },
        });
      }
      if (url === '/api/v1/user-squad/reset-to-confirmed' && method === 'POST') {
        draftState = buildFixtureSquad();
        return mockJson(draftState);
      }
      return mockJson({});
    });

    renderMyTeam();

    const staleAlert = await screen.findByRole('alert');
    expect(staleAlert).toHaveTextContent(/official FPL squad has changed/i);

    // Exactly ONE reset button and ONE view-official button while stale banner is visible
    expect(screen.getAllByRole('button', { name: /Reset/i })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /View .*Official/i })).toHaveLength(1);
    // Undo Last Transfer preserved separately
    expect(screen.getByRole('button', { name: /Undo Last Transfer/i })).toBeInTheDocument();

    // Click Reset to Latest Official -> opens confirmation dialog -> Confirm Reset Draft
    await user.click(screen.getByRole('button', { name: /Reset to Latest Official/i }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent(/1 uncommitted draft change will be discarded/i);
    expect(dialog).toHaveTextContent(/does not make or reverse any transfers on the official FPL website/i);

    await user.click(within(dialog).getByRole('button', { name: /Confirm Reset Draft/i }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.queryByText(/official FPL squad has changed/i)).not.toBeInTheDocument();
    });
  });

  it('compares multi-transfer planner strategies, switches horizons, and applies a 2-transfer plan to Editable Draft only', async () => {
    const user = userEvent.setup();
    let draftState = buildFixtureSquad();
    const officialState = buildFixtureSquad({
      gw: 13,
      squad_kind: 'ACTUAL_FPL_SQUAD',
      is_future: false,
      is_live: true,
      is_read_only: true,
    });
    const plannerModesRequested: string[] = [];
    let appliedPlanPayload: Record<string, unknown> | null = null;

    const buildPlannerPayload = (mode: string) => ({
      status: 'OK',
      target_gameweek: 14,
      current_gameweek: 13,
      mode,
      horizon_label: mode === 'NEXT_GW' ? 'Next GW (1 GW)' : 'Medium Term (4 GWs)',
      horizon_gameweeks: mode === 'NEXT_GW' ? [14] : [14, 15, 16, 17],
      transfer_allowance: {
        free_transfers: 2,
        bank: 15,
        bank_str: '£1.5m',
        squad_value: 985,
        squad_value_str: '£98.5m',
        selling_value: 985,
        selling_value_str: '£98.5m',
        active_chip: null,
        hit_exposure_summary: 'First 2 transfers free; -4 pts per additional transfer',
        confirmed_transfers_current_gw: 0,
        pending_draft_transfers_count: 0,
        pending_draft_hit_pts: 0,
      },
      recommended_plan: {
        plan_id: 'plan_2',
        strategy_label: 'Use All 2 FTs',
        num_transfers: 2,
        free_transfers_used: 2,
        paid_transfers: 0,
        transfer_hit_cost_pts: 0,
        free_transfers_next_gw: 1,
        gross_xp_gain: 3.45,
        net_xp_gain: 3.45,
        decision_score_vs_roll: 2.55,
        immediate_gw_net_gain: 1.4,
        resulting_bank: 4,
        resulting_bank_str: '£0.4m',
        captain: { id: 99, web_name: 'Saka' },
        vice_captain: { id: 10, web_name: 'Haaland' },
        formation: '3-5-2',
        resulting_starter_ids: [1, 2, 3, 4, 99, 6, 7, 8, 9, 10, 101],
        transfers: [
          {
            position: 'MID',
            player_out: { id: 5, web_name: 'Tavernier', position: 'MID', team_short: 'BOU', selling_price: 56, selling_price_str: '£5.6m', fixtures: [{ gw: 14, label: 'HUL (H)', difficulty: 2, is_blank: false, is_double: false }] },
            player_in: { id: 99, web_name: 'Saka', position: 'MID', team_short: 'ARS', buying_price: 80, buying_price_str: '£8.0m', fixtures: [{ gw: 14, label: 'FUL (H)', difficulty: 2, is_blank: false, is_double: false }] },
            cash_delta: -24,
            cash_delta_str: '-£2.4m',
            horizon_xp_delta: 4.1,
            gw0_xp_delta: 1.8,
            why_out: 'Sell Tavernier: lower horizon output.',
            why_in: 'Buy Saka: projects +4.10 horizon xP.',
            interaction_note: 'Unlocked jointly: unaffordable alone (short by £0.9m), funded by cash freed elsewhere in this combination.',
          },
          {
            position: 'FWD',
            player_out: { id: 11, web_name: 'Isak', position: 'FWD', team_short: 'LIV', selling_price: 90, selling_price_str: '£9.0m', fixtures: [{ gw: 14, label: 'CHE (A)', difficulty: 4, is_blank: false, is_double: false }] },
            player_in: { id: 101, web_name: 'Watkins', position: 'FWD', team_short: 'AVL', buying_price: 77, buying_price_str: '£7.7m', fixtures: [{ gw: 14, label: 'WOL (H)', difficulty: 2, is_blank: false, is_double: false }] },
            cash_delta: 13,
            cash_delta_str: '+£1.3m',
            horizon_xp_delta: -0.65,
            gw0_xp_delta: -0.4,
            why_out: 'Sell Isak: frees £1.3m in selling funds.',
            why_in: 'Buy Watkins: strong budget enabler.',
            interaction_note: 'Funding leg: releases +£1.3m to support companion upgrade(s).',
          },
        ],
        is_recommended: true,
      },
      conviction: 'CLEAR',
      conviction_label: 'Clear Edge',
      reasons: ['Use All 2 FTs delivers +3.45 net xP for 0 hit pts.'],
      why_fewer_or_roll: 'Choosing 1 FT banks 2 FT into GW15.',
      flexibility_valuation: {
        per_ft_base_value_xp: 0.45,
        horizon_scale: 1,
        assumptions: 'Derived from 4-GW horizon.',
      },
      alternative_plans: [
        {
          plan_id: 'plan_0',
          strategy_label: 'Roll Transfers',
          num_transfers: 0,
          transfer_hit_cost_pts: 0,
          free_transfers_next_gw: 3,
          gross_xp_gain: 0,
          net_xp_gain: 0,
          decision_score_vs_roll: 0,
          resulting_bank: 15,
          resulting_bank_str: '£1.5m',
          transfers: [],
          is_recommended: false,
        },
        {
          plan_id: 'plan_1',
          strategy_label: '1 FT (Bank Remainder)',
          num_transfers: 1,
          transfer_hit_cost_pts: 0,
          free_transfers_next_gw: 2,
          gross_xp_gain: 1.6,
          net_xp_gain: 1.6,
          decision_score_vs_roll: 1.15,
          resulting_bank: 12,
          resulting_bank_str: '£1.2m',
          transfers: [
            {
              position: 'MID',
              player_out: { id: 5, web_name: 'Tavernier', position: 'MID', team_short: 'BOU', selling_price: 56, selling_price_str: '£5.6m', fixtures: [] },
              player_in: { id: 98, web_name: 'Mbeumo', position: 'MID', team_short: 'BRE', buying_price: 59, buying_price_str: '£5.9m', fixtures: [] },
              cash_delta: -3,
              cash_delta_str: '-£0.3m',
              horizon_xp_delta: 1.6,
              gw0_xp_delta: 0.6,
              why_out: 'Sell Tavernier.',
              why_in: 'Buy Mbeumo.',
              interaction_note: null,
            },
          ],
          is_recommended: false,
        },
        {
          plan_id: 'plan_2',
          strategy_label: 'Use All 2 FTs',
          num_transfers: 2,
          transfer_hit_cost_pts: 0,
          free_transfers_next_gw: 1,
          gross_xp_gain: 3.45,
          net_xp_gain: 3.45,
          decision_score_vs_roll: 2.55,
          resulting_bank: 4,
          resulting_bank_str: '£0.4m',
          captain: { id: 99, web_name: 'Saka' },
          vice_captain: { id: 10, web_name: 'Haaland' },
          formation: '3-5-2',
          resulting_starter_ids: [1, 2, 3, 4, 99, 6, 7, 8, 9, 10, 101],
          transfers: [
            {
              position: 'MID',
              player_out: { id: 5, web_name: 'Tavernier', position: 'MID', team_short: 'BOU', selling_price: 56, selling_price_str: '£5.6m', fixtures: [] },
              player_in: { id: 99, web_name: 'Saka', position: 'MID', team_short: 'ARS', buying_price: 80, buying_price_str: '£8.0m', fixtures: [] },
              cash_delta: -24,
              cash_delta_str: '-£2.4m',
              horizon_xp_delta: 4.1,
              gw0_xp_delta: 1.8,
              why_out: 'Sell Tavernier: lower horizon output.',
              why_in: 'Buy Saka: projects +4.10 horizon xP.',
              interaction_note: 'Unlocked jointly: unaffordable alone (short by £0.9m), funded by cash freed elsewhere in this combination.',
            },
            {
              position: 'FWD',
              player_out: { id: 11, web_name: 'Isak', position: 'FWD', team_short: 'LIV', selling_price: 90, selling_price_str: '£9.0m', fixtures: [] },
              player_in: { id: 101, web_name: 'Watkins', position: 'FWD', team_short: 'AVL', buying_price: 77, buying_price_str: '£7.7m', fixtures: [] },
              cash_delta: 13,
              cash_delta_str: '+£1.3m',
              horizon_xp_delta: -0.65,
              gw0_xp_delta: -0.4,
              why_out: 'Sell Isak: frees £1.3m in selling funds.',
              why_in: 'Buy Watkins: strong budget enabler.',
              interaction_note: 'Funding leg: releases +£1.3m to support companion upgrade(s).',
            },
          ],
          is_recommended: true,
        },
      ],
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';

      if (url.startsWith('/api/v1/season/state')) {
        return mockJson({ active_gameweek: 13, next_actionable_gameweek: 14, is_live: true });
      }
      if (url.startsWith('/api/v1/gameweeks')) {
        return mockJson([
          { id: 13, is_current: true, status: 'LIVE' },
          { id: 14, is_next: true, status: 'UPCOMING' },
        ]);
      }
      if (url === '/api/v1/user-squad' && method === 'GET') return mockJson(draftState);
      if (url === '/api/v1/user-squad/official') return mockJson(officialState);
      if (url === '/api/v1/user-squad/gameweek/14') return mockJson(draftState);
      if (url === '/api/v1/user-squad/gameweek/13') return mockJson(officialState);
      if (url.startsWith('/api/v1/user-squad/season-history')) {
        return mockJson({ history_available: true, chips_status: [], history_rows: [] });
      }
      if (url.startsWith('/api/v1/decision/lineup-intelligence')) {
        return mockJson({ status: 'OK', target_gameweek: 14, formation_options: [], squad_risk_profiles: [] });
      }
      if (url.startsWith('/api/v1/decision/transfer-planner')) {
        const parsed = new URL(url, 'http://localhost');
        const mode = parsed.searchParams.get('mode') ?? 'MEDIUM_TERM';
        plannerModesRequested.push(mode);
        return mockJson(buildPlannerPayload(mode));
      }
      if (url === '/api/v1/user-squad/draft/apply-plan' && method === 'POST') {
        appliedPlanPayload = JSON.parse(String(init?.body ?? '{}'));
        draftState = buildFixtureSquad({
          bank: 4,
          bank_str: '£0.4m',
          free_transfers: 0,
          is_local_draft: true,
          matches_actual_fpl_squad: false,
          can_undo_draft_transfer: true,
          draft_transfers_made_count: 2,
          starting_11: draftState.starting_11.map((p) => {
            if (p.id === 5) return { ...p, id: 99, web_name: 'Saka', team_name: 'ARS', team_id: 1, gw_xp: 7.2 };
            if (p.id === 11) return { ...p, id: 101, web_name: 'Watkins', team_name: 'AVL', team_id: 2, gw_xp: 5.5 };
            return p;
          }),
        });
        return mockJson(draftState);
      }
      return mockJson({});
    });

    renderMyTeam();

    // Switch Decision Panel tab to Transfers (P2 XI & Captaincy is default tab)
    await user.click(await screen.findByRole('tab', { name: /Transfers/i }));

    // Transfer Allowance strip & Alternative Plans table render
    const allowance = await screen.findByTestId('transfer-allowance-strip');
    expect(allowance).toHaveTextContent('2 FT');
    expect(allowance).toHaveTextContent('£1.5m');

    const table = await screen.findByTestId('alternative-plans-table');
    expect(table).toHaveTextContent('Roll Transfers');
    expect(table).toHaveTextContent('1 FT (Bank Remainder)');
    expect(table).toHaveTextContent('Use All 2 FTs');

    // Switch horizon to 1 GW and verify planner re-queries NEXT_GW and settles
    await user.click(screen.getByRole('button', { name: '1 GW' }));
    await waitFor(() => {
      expect(plannerModesRequested).toContain('NEXT_GW');
      expect(screen.getByTestId('active-plan-card')).toHaveTextContent('GW14');
      expect(screen.getByTestId('active-plan-card')).not.toHaveTextContent('GW14–GW17');
    });

    // Click alternative 1 FT row -> Hero card switches to inspect Mbeumo move
    const currentTable = screen.getByTestId('alternative-plans-table');
    await user.click(within(currentTable).getByText('1 FT (Bank Remainder)'));
    const activeCard = screen.getByTestId('active-plan-card');
    await waitFor(() => {
      expect(activeCard).toHaveTextContent('Mbeumo');
      expect(activeCard).toHaveTextContent('Apply 1 Transfer to Draft');
    });

    // Return to Recommended 2-FT plan: detailed breakdown is collapsed by default (no inline paragraphs)
    await user.click(within(activeCard).getByRole('button', { name: /Back to Best/i }));
    expect(activeCard).toHaveTextContent('Joint');
    expect(activeCard).not.toHaveTextContent('Move-by-move breakdown');
    expect(screen.queryByTestId('transfer-plan-details-drawer')).not.toBeInTheDocument();

    // Open Breakdown drawer -> displays full why-in/why-out, joint funding explanation, why-roll & FT basis
    await user.click(within(activeCard).getByRole('button', { name: /Breakdown/i }));
    const drawer = await screen.findByTestId('transfer-plan-details-drawer');
    expect(drawer).toHaveTextContent(/Move-by-move breakdown/i);
    expect(drawer).toHaveTextContent(/Unlocked jointly: unaffordable alone/i);
    expect(drawer).toHaveTextContent(/Why roll or use fewer transfers/i);
    expect(drawer).toHaveTextContent(/FT flexibility basis/i);

    // Close drawer via Close button, then apply recommended 2-FT plan to Editable Draft
    await user.click(within(drawer).getByRole('button', { name: /^Close$/i }));
    await waitFor(() => {
      expect(screen.queryByTestId('transfer-plan-details-drawer')).not.toBeInTheDocument();
    });

    await user.click(within(activeCard).getByRole('button', { name: /Apply 2 Transfers to Draft/i }));

    await waitFor(() => {
      expect(appliedPlanPayload).not.toBeNull();
    });
    const parsedApplied = appliedPlanPayload as unknown as { transfers?: unknown[] };
    expect(parsedApplied.transfers).toHaveLength(2);
    expect(await screen.findByText(/Applied Use All 2 FTs/i)).toBeInTheDocument();
    // Both incoming players now on Editable Draft pitch
    expect(screen.getAllByText('Saka').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Watkins').length).toBeGreaterThan(0);
  });

  it('evaluates P2 XI & Captaincy intelligence, opens breakdown drawer, selects alternative captain, and applies lineup to Editable Draft only', async () => {
    const user = userEvent.setup();
    let draftState = buildFixtureSquad();
    const officialState = buildFixtureSquad({
      gw: 13,
      squad_kind: 'ACTUAL_FPL_SQUAD',
      is_future: false,
      is_live: true,
      is_read_only: true,
    });
    let appliedLineupPayload: Record<string, unknown> | null = null;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';

      if (url.startsWith('/api/v1/season/state')) {
        return mockJson({ active_gameweek: 13, next_actionable_gameweek: 14, is_live: true });
      }
      if (url.startsWith('/api/v1/gameweeks')) {
        return mockJson([
          { id: 13, is_current: true, status: 'LIVE' },
          { id: 14, is_next: true, status: 'UPCOMING' },
        ]);
      }
      if (url === '/api/v1/user-squad' && method === 'GET') return mockJson(draftState);
      if (url === '/api/v1/user-squad/official') return mockJson(officialState);
      if (url === '/api/v1/user-squad/gameweek/14') return mockJson(draftState);
      if (url === '/api/v1/user-squad/gameweek/13') return mockJson(officialState);
      if (url.startsWith('/api/v1/user-squad/season-history')) {
        return mockJson({ history_available: true, chips_status: [], history_rows: [] });
      }
      if (url.startsWith('/api/v1/decision/transfer-planner')) {
        return mockJson({ status: 'OK', target_gameweek: 14, transfer_allowance: { free_transfers: 2, bank_str: '£1.5m' }, alternative_plans: [] });
      }
      if (url.startsWith('/api/v1/decision/lineup-intelligence')) {
        const recFormation = {
          rank: 1,
          is_recommended: true,
          formation: '3-4-3',
          starter_ids: [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 15],
          bench_ids: [12, 9, 13, 14],
          starters: [
            { id: 5, web_name: 'Tavernier', position: 'MID', team_short: 'BOU', fixture_display: 'HUL (H)', gw_xp: 5.44, gw_xmins: 88, p_start: 0.92, p_60_plus: 0.88, p_zero: 0.04, minutes_risk: 'Low', floor_xp: 2.3, upside_xp: 3.1 },
            { id: 10, web_name: 'Haaland', position: 'FWD', team_short: 'MCI', fixture_display: 'BRE (A)', gw_xp: 4.75, gw_xmins: 89, p_start: 0.95, p_60_plus: 0.92, p_zero: 0.03, minutes_risk: 'Low', floor_xp: 2.1, upside_xp: 2.65 },
          ],
          bench_order: {
            bench_ids: [12, 9, 13, 14],
            slots: [
              { slot_position: 12, slot_label: 'GK', player_id: 12, web_name: 'Walton', position: 'GKP', fixture_display: 'LEE (A)', gw_xp: 3.15, p_play: 0.95, p_start: 0.94, gw_xmins: 90, reason: 'Goalkeeper cover only.' },
              { slot_position: 13, slot_label: 'SUB 1', player_id: 9, web_name: 'Foden', position: 'MID', fixture_display: 'BRE (A)', gw_xp: 4.05, p_play: 0.85, p_start: 0.8, gw_xmins: 74, reason: '1st outfield sub: highest auto-sub EV.' },
              { slot_position: 14, slot_label: 'SUB 2', player_id: 13, web_name: 'Thomas', position: 'DEF', fixture_display: 'MUN (A)', gw_xp: 2.96, p_play: 0.9, p_start: 0.88, gw_xmins: 85, reason: 'Covers 3-DEF minimum.' },
              { slot_position: 15, slot_label: 'SUB 3', player_id: 14, web_name: 'Mfuni', position: 'DEF', fixture_display: 'MUN (A)', gw_xp: 2.85, p_play: 0.82, p_start: 0.78, gw_xmins: 78, reason: '3rd sub.' },
            ],
            total_auto_sub_ev: 1.85,
          },
          captain_id: 5,
          captain_name: 'Tavernier',
          vice_captain_id: 10,
          vice_captain_name: 'Haaland',
          starting_xi_base_xp: 48.1,
          captain_bonus_xp: 5.44,
          total_projected_xp: 53.54,
          auto_sub_ev: 1.85,
          effective_expected_xp: 55.39,
          delta_projected_xp_vs_current: 1.05,
          delta_effective_xp_vs_current: 1.12,
          delta_vs_best_effective_xp: 0,
          promoted_to_xi_ids: [15],
          benched_from_xi_ids: [9],
          captaincy: {
            recommended_captain: { player_id: 5, web_name: 'Tavernier', position: 'MID', fixture_display: 'HUL (H)', gw_xp: 5.44, captain_bonus_xp: 5.44, gw_xmins: 88, p_start: 0.92, p_play: 0.96, p_60_plus: 0.88, p_zero: 0.04, minutes_risk: 'Low', floor_xp: 2.3, upside_xp: 3.1, p_attacking_return: 0.52, p_blank_return: 0.46, role_tag: 'Highest xP', rationale: 'Leads squad at 5.44 xP.' },
            recommended_vice_captain: { player_id: 10, web_name: 'Haaland', position: 'FWD', fixture_display: 'BRE (A)', gw_xp: 4.75, captain_bonus_xp: 4.75, gw_xmins: 89, p_start: 0.95, p_play: 0.97, p_60_plus: 0.92, p_zero: 0.03, minutes_risk: 'Low', floor_xp: 2.1, upside_xp: 2.65, p_attacking_return: 0.49, p_blank_return: 0.48, role_tag: 'Vice-captain', rationale: 'Different fixture reduces postponement risk.' },
            highest_xp_captain_id: 5,
            alternatives: [
              { player_id: 10, web_name: 'Haaland', position: 'FWD', fixture_display: 'BRE (A)', gw_xp: 4.75, captain_bonus_xp: 4.75, gw_xmins: 89, p_start: 0.95, p_play: 0.97, p_60_plus: 0.92, p_zero: 0.03, minutes_risk: 'Low', floor_xp: 2.1, upside_xp: 2.65, p_attacking_return: 0.49, p_blank_return: 0.48, role_tag: 'Lower risk', rationale: 'Safer start prob (95%).' },
            ],
            margin_over_runner_up: 0.69,
            conviction: 'MODERATE',
            conviction_label: 'Moderate edge',
            captain_gain_vs_current: 0,
            captain_changed: false,
            vice_captain_changed: false,
            vc_backup_ev: 0.19,
            triple_captain_active: false,
          },
          lineup_changes: [
            { player_in_id: 15, player_in_name: 'Thomas-Asante', player_in_pos: 'FWD', player_in_xp: 5.1, player_in_fixture: 'MUN (A)', player_out_id: 9, player_out_name: 'Foden', player_out_pos: 'MID', player_out_xp: 4.05, player_out_fixture: 'BRE (A)', xp_delta: 1.05, reason: 'Thomas-Asante projects +1.05 xP over Foden; shifts formation 3-5-2 -> 3-4-3.' },
          ],
          headline: 'Switch 3-5-2 -> 3-4-3 (+1.12 eff. xP)',
        };
        const altFormation = {
          ...recFormation,
          rank: 2,
          is_recommended: false,
          formation: '3-5-2',
          starter_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
          bench_ids: [12, 15, 13, 14],
          total_projected_xp: 52.49,
          effective_expected_xp: 54.27,
          delta_projected_xp_vs_current: 0,
          delta_effective_xp_vs_current: 0,
          promoted_to_xi_ids: [],
          benched_from_xi_ids: [],
        };
        return mockJson({
          status: 'OK',
          target_gameweek: 14,
          current_gameweek: 13,
          current_lineup: {
            formation: '3-5-2',
            starter_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
            bench_ids: [12, 13, 14, 15],
            captain_id: 5,
            captain_name: 'Tavernier',
            vice_captain_id: 10,
            vice_captain_name: 'Haaland',
            total_projected_xp: 52.49,
            effective_expected_xp: 54.27,
          },
          recommended_lineup: recFormation,
          alternative_formation: altFormation,
          formation_options: [recFormation, altFormation],
          squad_risk_profiles: recFormation.starters,
          uncertainty_disclosure: 'Risk metrics are derived directly from the production model.',
        });
      }
      if (url === '/api/v1/user-squad/draft/apply-lineup' && method === 'POST') {
        appliedLineupPayload = JSON.parse(String(init?.body ?? '{}'));
        draftState = buildFixtureSquad({
          captain_id: 10,
          vice_captain_id: 5,
          is_local_draft: true,
          matches_actual_fpl_squad: false,
          can_undo_draft_transfer: true,
        });
        return mockJson(draftState);
      }
      return mockJson({});
    });

    renderMyTeam();

    // Default tab shows P2 XI & Captaincy verdict, bench order & formation comparison
    const verdict = await screen.findByTestId('lineup-verdict-card');
    expect(verdict).toHaveTextContent('3-4-3 XI');
    expect(verdict).toHaveTextContent('Thomas-Asante');
    expect(verdict).toHaveTextContent('Tavernier');
    expect(screen.getByTestId('bench-order-strip')).toHaveTextContent('Walton');
    expect(screen.getByTestId('formation-options-table')).toHaveTextContent('3-4-3');

    // Open Breakdown drawer -> shows captaincy risk, auto-sub rules, formations & uncertainty disclosure
    await user.click(within(verdict).getByRole('button', { name: /Breakdown/i }));
    const drawer = await screen.findByTestId('lineup-intelligence-drawer');
    expect(drawer).toHaveTextContent(/Optimal bench order/i);
    expect(drawer).toHaveTextContent(/All legal formations/i);
    expect(drawer).toHaveTextContent(/Uncertainty basis/i);
    await user.click(within(drawer).getByRole('button', { name: /^Close$/i }));
    await waitFor(() => {
      expect(screen.queryByTestId('lineup-intelligence-drawer')).not.toBeInTheDocument();
    });

    // Select Lower-Risk alternative captain (Haaland) and apply 3-4-3 lineup to Editable Draft
    await user.click(within(verdict).getByRole('button', { name: /Lower risk: Haaland/i }));
    await user.click(within(verdict).getByRole('button', { name: /Apply 3-4-3 XI to Draft/i }));

    await waitFor(() => {
      expect(appliedLineupPayload).not.toBeNull();
    });
    const parsedLineup = appliedLineupPayload as unknown as { captain_id?: number; bench_ids?: number[] };
    expect(parsedLineup.captain_id).toBe(10);
    expect(parsedLineup.bench_ids?.[0]).toBe(12);
    expect(await screen.findByText(/Applied recommended XI, captaincy & bench order/i)).toBeInTheDocument();
  });
});
