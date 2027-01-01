import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@/components/ui/Tooltip';
import { MiniLeaguePage } from '@/features/mini-league/MiniLeaguePage';

function mockJson(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function buildStrategyPayload(opts?: {
  leagueId?: number;
  mode?: string;
  sourceStatus?: string;
  missingPicks?: boolean;
}) {
  const leagueId = opts?.leagueId ?? 1001;
  const isChasing = leagueId === 2002;
  const activeMode =
    opts?.mode && opts.mode !== 'AUTO' ? opts.mode : isChasing ? 'AGGRESSIVE' : 'DEFENSIVE';
  const sourceStatus = opts?.sourceStatus ?? 'LIVE';
  const missingPicks = Boolean(opts?.missingPicks);

  return {
    status: 'OK',
    fpl_entry_id: 900001,
    confirmed_gameweek: 17,
    target_gameweek: 18,
    remaining_gameweeks: 21,
    leagues: [
      {
        id: 1001,
        name: 'Work Classic',
        league_type: 'x',
        is_private: true,
        entry_rank: 1,
        entry_last_rank: 2,
        rank_movement: 1,
        rank_count: 8,
        start_event: 1,
      },
      {
        id: 2002,
        name: 'Chasers Cup',
        league_type: 'x',
        is_private: true,
        entry_rank: 4,
        entry_last_rank: 5,
        rank_movement: 1,
        rank_count: 12,
        start_event: 1,
      },
    ],
    league_overview: {
      league_id: leagueId,
      league_name: isChasing ? 'Chasers Cup' : 'Work Classic',
      league_type: 'x',
      user_rank: isChasing ? 4 : 1,
      user_last_rank: isChasing ? 5 : 2,
      rank_movement: 1,
      user_total_points: 1050,
      gap_to_leader: isChasing ? 52 : 0,
      gap_to_next_above: isChasing ? 24 : null,
      lead_over_next_below: isChasing ? 9 : 32,
      leader: { entry_id: 9101, entry_name: 'League Leader FC', player_name: 'Liam Lead', total_points: 1102 },
      next_rival_above: isChasing
        ? { entry_id: 9103, entry_name: 'Third Target', player_name: 'Tom Third', rank: 3, total_points: 1074 }
        : null,
      next_rival_below: { entry_id: 9001, entry_name: 'Chaser Alpha', player_name: 'Alex One', rank: isChasing ? 5 : 2, total_points: 1018 },
    },
    strategy_context: {
      requested_mode: opts?.mode ?? 'AUTO',
      recommended_mode: isChasing ? 'AGGRESSIVE' : 'DEFENSIVE',
      active_mode: activeMode,
      posture_rationale: isChasing
        ? 'Trailing next rival by 24 pts (leader by 52 pts) — calculated differentials can close the gap.'
        : 'You lead #1 by +32 pts — shielding against rival captaincy takes priority.',
      is_defending: !isChasing,
    },
    rival_intelligence: {
      picks_gw: 17,
      picks_note: 'Rival squads reflect confirmed GW17 deadline picks.',
      rivals_selected_count: 2,
      rivals_picks_available: missingPicks ? 1 : 2,
      rivals_picks_missing: missingPicks ? 1 : 0,
      rivals_history_available: 2,
      avg_overlap_pct: 66.7,
      top_rival_threats: [
        { id: 16, web_name: 'Saka', position: 'MID', team_short: 'ARS', price_str: '£10.2m', gw_xp: 6.4, horizon_xp: 24.0, rival_own_count: 2, rival_own_pct: 100 },
      ],
      top_user_differentials: [
        { id: 8, web_name: 'Palmer', position: 'MID', team_short: 'CHE', price_str: '£10.5m', gw_xp: 7.2, horizon_xp: 27.5, rival_own_count: 0, rival_own_pct: 0 },
      ],
      captain_exposure: [
        { id: 13, web_name: 'Haaland', position: 'FWD', team_short: 'MCI', price_str: '£14.8m', gw_xp: 7.6, horizon_xp: 29.0, rival_cap_count: 2, rival_cap_pct: 100, owned_by_user: true },
      ],
      rivals: [
        {
          entry_id: 9001,
          entry_name: 'Chaser Alpha',
          player_name: 'Alex One',
          rank: 2,
          last_rank: 1,
          rank_movement: -1,
          total_points: 1018,
          event_total: 52,
          points_gap_vs_user: -32,
          relation: 'CHASER_BELOW',
          picks_gw: 17,
          picks_available: true,
          history_available: true,
          picks_source_status: sourceStatus,
          history_source_status: sourceStatus,
          data_status_note: null,
          overlap_count: 10,
          overlap_pct: 66.7,
          shared_players: [{ id: 13, web_name: 'Haaland', position: 'FWD', team_short: 'MCI', price_str: '£14.8m', gw_xp: 7.6, horizon_xp: 29.0 }],
          rival_threats: [{ id: 16, web_name: 'Saka', position: 'MID', team_short: 'ARS', price_str: '£10.2m', gw_xp: 6.4, horizon_xp: 24.0 }],
          user_differentials: [{ id: 8, web_name: 'Palmer', position: 'MID', team_short: 'CHE', price_str: '£10.5m', gw_xp: 7.2, horizon_xp: 27.5 }],
          captain: { id: 13, web_name: 'Haaland', position: 'FWD', team_short: 'MCI', price_str: '£14.8m', gw_xp: 7.6, horizon_xp: 29.0, multiplier: 2, owned_by_user: true },
          vice_captain: { id: 16, web_name: 'Saka', position: 'MID', team_short: 'ARS', price_str: '£10.2m', gw_xp: 6.4, horizon_xp: 24.0, owned_by_user: false },
          active_chip_confirmed_gw: null,
          gw_transfers_made: 1,
          gw_hits_taken: 0,
          used_chips: [{ chip: 'wildcard', label: 'Wildcard', event: 8 }],
          remaining_chips: ['Free Hit', 'Bench Boost', 'Triple Captain'],
          recent_gw_points: [{ gw: 15, points: 58, transfers: 1, hit: 0 }, { gw: 16, points: 72, transfers: 1, hit: 0 }, { gw: 17, points: 52, transfers: 1, hit: 0 }],
          recent_transfers_3gw: 3,
        },
        {
          entry_id: 9002,
          entry_name: 'Mystery Rival',
          player_name: 'Sam Missing',
          rank: 3,
          last_rank: 3,
          rank_movement: 0,
          total_points: 995,
          event_total: 48,
          points_gap_vs_user: -55,
          relation: 'CHASER_BELOW',
          picks_gw: 17,
          picks_available: !missingPicks,
          history_available: !missingPicks,
          picks_source_status: missingPicks ? 'UNAVAILABLE' : sourceStatus,
          history_source_status: missingPicks ? 'UNAVAILABLE' : sourceStatus,
          data_status_note: missingPicks ? 'GW17 picks unavailable for entry 9002.' : null,
          overlap_count: missingPicks ? null : 9,
          overlap_pct: missingPicks ? null : 60.0,
          shared_players: [],
          rival_threats: [],
          user_differentials: [],
          captain: missingPicks ? null : { id: 13, web_name: 'Haaland', position: 'FWD', team_short: 'MCI', price_str: '£14.8m', gw_xp: 7.6, horizon_xp: 29.0, multiplier: 2, owned_by_user: true },
          vice_captain: null,
          active_chip_confirmed_gw: null,
          gw_transfers_made: null,
          gw_hits_taken: null,
          used_chips: [],
          remaining_chips: [],
          recent_gw_points: [],
          recent_transfers_3gw: null,
        },
      ],
    },
    transfer_comparison: {
      available: true,
      horizon_mode: 'MEDIUM_TERM',
      horizon_label: '4-GW Medium Term',
      transfer_allowance: { free_transfers: 2, bank_str: '£2.5m' },
      general_recommendation: {
        strategy_label: '1 Free Transfer',
        num_transfers: 1,
        transfer_hit_cost_pts: 0,
        gross_xp_gain: 4.8,
        net_xp_gain: 4.8,
        resulting_bank: 15,
        resulting_bank_str: '£1.5m',
        free_transfers_next_gw: 2,
        transfers: [
          { player_out_id: 11, player_out_name: 'MidWeak', player_in_id: 16, player_in_name: 'Saka', position: 'MID', rival_own_pct: 100, rival_own_count: 2 },
        ],
        starter_ids: [1, 3, 4, 5, 8, 9, 10, 16, 13, 14, 15],
        captain_id: 13,
        vice_captain_id: 8,
        avg_incoming_rival_own_pct: 100,
        differential_legs_count: 0,
        shield_legs_count: 1,
        xp_tradeoff_vs_general: 0,
        tag: 'General Optimizer',
      },
      mini_league_recommendation:
        activeMode === 'AGGRESSIVE'
          ? {
              strategy_label: '1 Free Transfer (Differential)',
              num_transfers: 1,
              transfer_hit_cost_pts: 0,
              gross_xp_gain: 4.6,
              net_xp_gain: 4.6,
              resulting_bank: 15,
              resulting_bank_str: '£1.5m',
              free_transfers_next_gw: 2,
              transfers: [
                { player_out_id: 11, player_out_name: 'MidWeak', player_in_id: 17, player_in_name: 'Mbeumo', position: 'MID', rival_own_pct: 0, rival_own_count: 0 },
              ],
              starter_ids: [1, 3, 4, 5, 8, 9, 10, 17, 13, 14, 15],
              captain_id: 8,
              vice_captain_id: 13,
              avg_incoming_rival_own_pct: 0,
              differential_legs_count: 1,
              shield_legs_count: 0,
              xp_tradeoff_vs_general: -0.2,
              tag: 'Aggressive Differential',
            }
          : {
              strategy_label: '1 Free Transfer',
              num_transfers: 1,
              transfer_hit_cost_pts: 0,
              gross_xp_gain: 4.8,
              net_xp_gain: 4.8,
              resulting_bank: 15,
              resulting_bank_str: '£1.5m',
              free_transfers_next_gw: 2,
              transfers: [
                { player_out_id: 11, player_out_name: 'MidWeak', player_in_id: 16, player_in_name: 'Saka', position: 'MID', rival_own_pct: 100, rival_own_count: 2 },
              ],
              starter_ids: [1, 3, 4, 5, 8, 9, 10, 16, 13, 14, 15],
              captain_id: 13,
              vice_captain_id: 8,
              avg_incoming_rival_own_pct: 100,
              differential_legs_count: 0,
              shield_legs_count: 1,
              xp_tradeoff_vs_general: 0,
              tag: 'Defensive Shield',
            },
      differs_from_general: activeMode === 'AGGRESSIVE',
      why_they_differ:
        activeMode === 'AGGRESSIVE'
          ? 'Aggressive mode targets Mbeumo (0% rival ownership) to create separation (-0.20 net xP vs General Optimizer).'
          : 'Both General Optimizer and Defensive strategy agree on Saka.',
      risk_note: 'Differentials carry higher variance and never guarantee rank improvement.',
      strategic_options: [
        {
          strategy_label: '1 Free Transfer',
          num_transfers: 1,
          transfer_hit_cost_pts: 0,
          gross_xp_gain: 4.8,
          net_xp_gain: 4.8,
          resulting_bank: 15,
          resulting_bank_str: '£1.5m',
          free_transfers_next_gw: 2,
          transfers: [{ player_out_id: 11, player_out_name: 'MidWeak', player_in_id: 16, player_in_name: 'Saka', position: 'MID', rival_own_pct: 100, rival_own_count: 2 }],
          starter_ids: [],
          avg_incoming_rival_own_pct: 100,
          differential_legs_count: 0,
          shield_legs_count: 1,
          xp_tradeoff_vs_general: 0,
          tag: 'General Optimizer',
        },
        {
          strategy_label: '1 Free Transfer (Differential)',
          num_transfers: 1,
          transfer_hit_cost_pts: 0,
          gross_xp_gain: 4.6,
          net_xp_gain: 4.6,
          resulting_bank: 15,
          resulting_bank_str: '£1.5m',
          free_transfers_next_gw: 2,
          transfers: [{ player_out_id: 11, player_out_name: 'MidWeak', player_in_id: 17, player_in_name: 'Mbeumo', position: 'MID', rival_own_pct: 0, rival_own_count: 0 }],
          starter_ids: [],
          avg_incoming_rival_own_pct: 0,
          differential_legs_count: 1,
          shield_legs_count: 0,
          xp_tradeoff_vs_general: -0.2,
          tag: 'Aggressive Differential',
        },
      ],
    },
    captaincy_comparison: {
      available: true,
      general_captain: {
        player_id: 13,
        web_name: 'Haaland',
        position: 'FWD',
        team_short: 'MCI',
        fixture_display: 'BRE (H)',
        is_double_gw: false,
        gw_xp: 7.6,
        xp_vs_general_captain: 0,
        p_start: 0.96,
        p_play: 0.98,
        gw_xmins: 88,
        minutes_risk: 'Low',
        floor_xp: 4.8,
        upside_xp: 12.1,
        p_attacking_return: 0.72,
        rival_own_pct: 100,
        rival_cap_pct: 100,
        strategic_role: 'Template shield',
        strategic_score: 9.1,
      },
      mini_league_captain:
        activeMode === 'AGGRESSIVE'
          ? {
              player_id: 8,
              web_name: 'Palmer',
              position: 'MID',
              team_short: 'CHE',
              fixture_display: 'FUL (H)',
              is_double_gw: false,
              gw_xp: 7.2,
              xp_vs_general_captain: -0.4,
              p_start: 0.94,
              p_play: 0.96,
              gw_xmins: 87,
              minutes_risk: 'Low',
              floor_xp: 4.4,
              upside_xp: 11.8,
              p_attacking_return: 0.68,
              rival_own_pct: 0,
              rival_cap_pct: 0,
              strategic_role: 'Differential upside',
              strategic_score: 12.2,
            }
          : {
              player_id: 13,
              web_name: 'Haaland',
              position: 'FWD',
              team_short: 'MCI',
              fixture_display: 'BRE (H)',
              is_double_gw: false,
              gw_xp: 7.6,
              xp_vs_general_captain: 0,
              p_start: 0.96,
              p_play: 0.98,
              gw_xmins: 88,
              minutes_risk: 'Low',
              floor_xp: 4.8,
              upside_xp: 12.1,
              p_attacking_return: 0.72,
              rival_own_pct: 100,
              rival_cap_pct: 100,
              strategic_role: 'Template shield',
              strategic_score: 9.1,
            },
      differs_from_general: activeMode === 'AGGRESSIVE',
      why_they_differ:
        activeMode === 'AGGRESSIVE'
          ? 'Aggressive mode backs differential captain Palmer (0% rival cap) against Haaland (100% rival cap).'
          : 'Both General Optimizer and Defensive mode select Haaland.',
      risk_note: 'Concedes 0.40 xP for differential upside.',
      conviction_label: 'Clear Edge',
      candidates: [
        {
          player_id: 13,
          web_name: 'Haaland',
          position: 'FWD',
          team_short: 'MCI',
          fixture_display: 'BRE (H)',
          is_double_gw: false,
          gw_xp: 7.6,
          xp_vs_general_captain: 0,
          p_start: 0.96,
          p_play: 0.98,
          gw_xmins: 88,
          minutes_risk: 'Low',
          floor_xp: 4.8,
          upside_xp: 12.1,
          p_attacking_return: 0.72,
          rival_own_pct: 100,
          rival_cap_pct: 100,
          strategic_role: 'Template shield',
          strategic_score: 9.1,
        },
        {
          player_id: 8,
          web_name: 'Palmer',
          position: 'MID',
          team_short: 'CHE',
          fixture_display: 'FUL (H)',
          is_double_gw: false,
          gw_xp: 7.2,
          xp_vs_general_captain: -0.4,
          p_start: 0.94,
          p_play: 0.96,
          gw_xmins: 87,
          minutes_risk: 'Low',
          floor_xp: 4.4,
          upside_xp: 11.8,
          p_attacking_return: 0.68,
          rival_own_pct: 0,
          rival_cap_pct: 0,
          strategic_role: 'Differential upside',
          strategic_score: 12.2,
        },
      ],
    },
    data_freshness: {
      source_status: sourceStatus,
      fetched_at_utc: '2026-12-28T12:00:00Z',
      rivals_picks_available: missingPicks ? 1 : 2,
      rivals_picks_missing: missingPicks ? 1 : 0,
      warnings: [
        ...(sourceStatus === 'STALE_FALLBACK' ? ['Live FPL API unavailable; showing cached snapshot.'] : []),
        ...(missingPicks ? ['Confirmed GW17 picks were unavailable for 1 of 2 selected rivals.'] : []),
      ],
    },
  };
}

function renderMiniLeague(onOpenMyTeamDraft?: () => void) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <MiniLeaguePage onOpenMyTeamDraft={onOpenMyTeamDraft} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe('MiniLeaguePage workflows & rival intelligence', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('switches leagues, strategy modes, compares General vs Mini-League, opens RivalDetailDrawer, and safely applies to Editable Draft', async () => {
    const user = userEvent.setup();
    const requestedUrls: string[] = [];
    let appliedDraftPayload: unknown = null;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      requestedUrls.push(url);
      if (url.includes('/api/v1/mini-league/strategy')) {
        const u = new URL(url, 'http://localhost');
        const lid = u.searchParams.get('league_id') ? Number(u.searchParams.get('league_id')) : 1001;
        const mode = u.searchParams.get('strategy_mode') || 'AUTO';
        return mockJson(buildStrategyPayload({ leagueId: lid, mode }));
      }
      if (url.includes('/api/v1/user-squad/draft/apply-plan')) {
        appliedDraftPayload = JSON.parse(String(init?.body ?? '{}'));
        return mockJson({ status: 'OK' });
      }
      return mockJson({}, 404);
    });

    const onOpenDraft = vi.fn();
    renderMiniLeague(onOpenDraft);

    // 1. Default league renders Defending #1 overview
    expect(await screen.findByText('Work Classic')).toBeInTheDocument();
    expect(screen.getByTestId('league-overview-strip')).toHaveTextContent('+32');
    expect(screen.getByTestId('mini-league-freshness')).toHaveTextContent('Live FPL');

    // 2. Switch to Chasers Cup (#4) -> Auto-detects Aggressive & diverges from General Optimizer!
    await user.selectOptions(screen.getByTestId('mini-league-selector'), '2002');
    expect(await screen.findByText('Chasers Cup')).toBeInTheDocument();
    expect(await screen.findByText(/Aggressive mode targets Mbeumo/i)).toBeInTheDocument();
    expect(screen.getAllByText('Diverges').length).toBeGreaterThanOrEqual(2);

    // 3. Switch Horizon to 2 GW & verify query parameter
    await user.click(screen.getByRole('button', { name: '2 GW' }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('horizon_mode=SHORT_TERM'))).toBe(true);
    });

    // 4. Open Compare Options table & apply Aggressive move to Editable Draft only
    await user.click(screen.getByRole('button', { name: 'Compare Options' }));
    expect(screen.getByText(/MidWeak→Mbeumo/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Apply 1 Move to Editable Draft/i }));
    expect(await screen.findByText(/Actual Squad untouched/i)).toBeInTheDocument();
    expect(appliedDraftPayload).toMatchObject({
      transfers: [{ player_out_id: 11, player_in_id: 17 }],
      captain_id: 8,
    });

    // 5. Click rival row to open RivalDetailDrawer and close with Escape
    await user.click(screen.getByText('Chaser Alpha'));
    expect(await screen.findByTestId('rival-detail-drawer')).toBeInTheDocument();
    expect(screen.getByText(/Rival Threats/i)).toBeInTheDocument();
    expect(screen.getByText(/Your Differentials/i)).toBeInTheDocument();
    expect(screen.getByText(/Free Hit/i)).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByTestId('rival-detail-drawer')).not.toBeInTheDocument();
    });
  });

  it('displays stale cache fallback and missing rival picks honestly without crashing', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/mini-league/strategy')) {
        return mockJson(buildStrategyPayload({ sourceStatus: 'STALE_FALLBACK', missingPicks: true }));
      }
      return mockJson({}, 404);
    });

    renderMiniLeague();
    expect(await screen.findByTestId('mini-league-freshness')).toHaveTextContent('Stale Cache');
    expect(screen.getByText(/showing cached snapshot/i)).toBeInTheDocument();
    expect(screen.getByText(/picks were unavailable for 1 of 2/i)).toBeInTheDocument();
    expect(screen.getByText('Mystery Rival')).toBeInTheDocument();
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
  });

  it('shows honest unavailable state when official FPL API cannot be reached', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
      mockJson({
        status: 'UNAVAILABLE',
        message: 'FPL API unavailable (HTTP 503)',
        leagues: [],
        warnings: ['Official FPL API is temporarily unreachable.'],
      }),
    );

    renderMiniLeague();
    expect(await screen.findByText(/Mini-League Data Unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/HTTP 503/i)).toBeInTheDocument();
  });
});
