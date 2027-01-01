import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@/components/ui/Tooltip';
import ModelAuditPage from '@/features/model-audit/ModelAuditPage';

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

function buildMockAuditRows() {
  return [
    {
      id: 201,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      price: 10.2,
      price_str: '£10.2m',
      horizon_gws: [14, 15, 16, 17],
      xMins: 88.2,
      model_version: 'expected_minutes_v1',
      xg_model_version: 'xg_v1_lgbm',
      xa_model_version: 'xa_v1_lgbm',
      cs_model_version: 'cs_v1_lgbm',
      defcon_model_version: 'defcon_v1_poisson',
      p_start: 0.96,
      p_60_plus: 0.91,
      p_zero: 0.0, // Genuine 0.0%
      used_fallback: false,
      used_xg_fallback: false,
      used_xa_fallback: false,
      used_cs_fallback: false,
      raw_xp: 7.2,
      calibrated_xp: 7.45,
      adjustment: 0.25,
      total_xp: 7.45,
      arithmetic_valid: true,
      ownership_pct: 42.5,
      model_rank: 1,
      consensus_rank: 2,
      rank_gap: 1,
      classification: 'A. General Consensus Agreement',
    },
    {
      id: 202,
      web_name: 'DifferentialMid',
      position: 'MID',
      team_name: 'BRE',
      price: 6.4,
      price_str: '£6.4m',
      horizon_gws: [14, 15, 16, 17],
      xMins: 82.0,
      p_start: null, // Explicitly missing -> must render "Unavailable"
      p_60_plus: 0.78,
      p_zero: 0.12,
      used_fallback: true,
      used_xg_fallback: false,
      used_xa_fallback: true,
      used_cs_fallback: false,
      raw_xp: 5.9,
      calibrated_xp: 5.9,
      adjustment: 0.0,
      total_xp: 5.9,
      arithmetic_valid: true,
      ownership_pct: 2.1,
      model_rank: 5,
      consensus_rank: 35,
      rank_gap: 30,
      classification: 'B. High Model Differential / Low Ownership Opportunity',
    },
    {
      id: 203,
      web_name: 'TemplateFwd',
      position: 'FWD',
      team_name: 'CHE',
      price: 9.0,
      price_str: '£9.0m',
      horizon_gws: [14, 15, 16, 17],
      xMins: 74.5,
      p_start: 0.84,
      p_60_plus: 0.72,
      p_zero: 0.08,
      used_fallback: false,
      raw_xp: 4.1,
      calibrated_xp: 3.85,
      adjustment: -0.25,
      total_xp: 3.85,
      arithmetic_valid: true,
      ownership_pct: 38.0,
      model_rank: 18,
      consensus_rank: 4,
      rank_gap: -14,
      classification: 'A. Legitimate Model Differential (Low Model xG vs High Template Ownership)',
    },
  ];
}

function buildMockBenchmark() {
  return {
    target_gw: 14,
    benchmark_count: 1,
    requested_names: ['Saka', 'MissingAnchor'],
    missing_names: ['MissingAnchor'],
    players: [
      {
        id: 201,
        web_name: 'Saka',
        position: 'MID',
        team_name: 'ARS',
        now_cost: 102,
        price_str: '£10.2m',
        opponent: 'FUL (H)',
        expected_minutes: 88.2,
        expected_points: 7.45,
        expected_goals: 0.61,
        expected_assists: 0.44,
        clean_sheet_probability: null,
      },
    ],
  };
}

function renderAudit() {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <ModelAuditPage demo={DEMO_CONTEXT} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe('ModelAuditPage workflows', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders evidence summary, SVG charts, grouped table headers, probability Unavailable vs 0.0%, filters, benchmark & PlayerProfileView modal', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/projections/consensus_audit')) {
        return mockJson(buildMockAuditRows());
      }
      if (url.includes('/api/v1/projections/benchmark')) {
        return mockJson(buildMockBenchmark());
      }
      if (url.includes('/api/v1/players/201/detail')) {
        return mockJson({
          id: 201,
          web_name: 'Saka',
          full_name: 'Bukayo Saka',
          position: 'MID',
          team_name: 'ARS',
          team_full_name: 'Arsenal',
          price_str: '£10.2m',
          model_projections: { target_gw: 14, expected_points: 7.45, expected_minutes: 88.2 },
          observed_season_stats: { season_total_points: 112, minutes: 1140 },
          upcoming_gw_outlook: [],
          historical_points: [],
        });
      }
      return mockJson({}, 404);
    });

    renderAudit();

    // Evidence summary & fallback disclosure
    await waitFor(() => {
      expect(screen.getByTestId('audit-count-badge')).toHaveTextContent('Showing 3 of 3');
    });
    const summarySection = screen.getByLabelText('Model Audit Evidence Summary');
    expect(within(summarySection).getByText('expected_minutes_v1')).toBeInTheDocument();
    expect(within(summarySection).getByText('3/3')).toBeInTheDocument();
    expect(within(summarySection).getByText(/used ≥1 heuristic fallback/i)).toBeInTheDocument();

    // Analytical SVG charts render with interactive points
    const chartsSection = screen.getByLabelText('Model Audit Analytical Charts');
    expect(
      within(chartsSection).getByRole('img', { name: /Scatter plot comparing Model Expected Points/i }),
    ).toBeInTheDocument();
    expect(
      within(chartsSection).getByRole('img', { name: /Positional breakdown across audit classifications/i }),
    ).toBeInTheDocument();

    // Grouped role audit table preserves Unavailable vs genuine 0.0%
    const tableSection = screen.getByLabelText('Role Competition Audit Table');
    expect(within(tableSection).getByText('Model Predictions')).toBeInTheDocument();
    expect(within(tableSection).getByText('Consensus Comparison & Diagnostics')).toBeInTheDocument();

    const diffRow = within(tableSection).getByText('DifferentialMid').closest('tr');
    expect(diffRow).not.toBeNull();
    expect(within(diffRow!).getByText('Unavailable')).toBeInTheDocument();
    expect(within(diffRow!).getByText('FALLBACK')).toBeInTheDocument();
    expect(within(diffRow!).getByText('Model #5 vs FPL #35 (+30)')).toBeInTheDocument();

    const sakaRow = within(tableSection).getByText('Saka').closest('tr');
    expect(within(sakaRow!).getByText('0.0%')).toBeInTheDocument(); // Genuine 0% p_zero

    // Fallbacks Only filter isolates DifferentialMid
    await user.click(screen.getByRole('button', { name: /Fallbacks Only \(1\)/i }));
    expect(screen.getByTestId('audit-count-badge')).toHaveTextContent('Showing 1 of 3');

    // Search that matches nothing renders explicit empty states in both chart and table
    await user.type(screen.getByLabelText(/Filter audit by player/i), 'NonExistentPlayer999');
    await waitFor(() => {
      expect(screen.getByText('No audit records match current filters')).toBeInTheDocument();
      expect(
        screen.getByText('No matching players to plot for the current audit filters.'),
      ).toBeInTheDocument();
    });

    // Reset filters
    await user.click(screen.getByRole('button', { name: /Reset Audit Filters/i }));
    await waitFor(() => {
      expect(screen.getByTestId('audit-count-badge')).toHaveTextContent('Showing 3 of 3');
    });

    // Benchmark panel honestly discloses missing anchor players
    const benchSection = screen.getByLabelText('Known-Player Projection Benchmark');
    expect(within(benchSection).getByText('Not in DB: MissingAnchor')).toBeInTheDocument();

    // Click Saka row -> opens shared PlayerProfileView modal
    await user.click(within(tableSection).getByText('Saka'));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('Bukayo Saka')).toBeInTheDocument();
    });
  });

  it('shows error banner and recovers cleanly on Retry', async () => {
    const user = userEvent.setup();
    let calls = 0;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/projections/consensus_audit')) {
        calls += 1;
        if (calls === 1) return mockJson({ detail: 'Audit endpoint failed' }, 500);
        return mockJson(buildMockAuditRows());
      }
      if (url.includes('/api/v1/projections/benchmark')) {
        return mockJson(buildMockBenchmark());
      }
      return mockJson({}, 404);
    });

    renderAudit();

    expect(await screen.findByText('Unable to load model audit data')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByTestId('audit-count-badge')).toHaveTextContent('Showing 3 of 3');
    });
  });

  it('renders scatter hover/focus details in a layout-independent floating overlay without mutating header flow and supports click-to-profile', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/projections/consensus_audit')) {
        return mockJson(buildMockAuditRows());
      }
      if (url.includes('/api/v1/projections/benchmark')) {
        return mockJson(buildMockBenchmark());
      }
      if (url.includes('/api/v1/players/201/detail')) {
        return mockJson({
          id: 201,
          web_name: 'Saka',
          full_name: 'Bukayo Saka',
          position: 'MID',
          team_name: 'ARS',
          team_full_name: 'Arsenal',
          price_str: '£10.2m',
          model_projections: { target_gw: 14, expected_points: 7.45, expected_minutes: 88.2 },
          observed_season_stats: { season_total_points: 112, minutes: 1140 },
          upcoming_gw_outlook: [],
          historical_points: [],
        });
      }
      return mockJson({}, 404);
    });

    renderAudit();
    await waitFor(() => {
      expect(screen.getByTestId('audit-count-badge')).toHaveTextContent('Showing 3 of 3');
    });

    const scatterSvg = screen.getByTestId('scatter-plot-svg');
    const sakaPoint = within(scatterSvg).getByRole('button', { name: /Saka \(ARS\)/i });
    const diffPoint = within(scatterSvg).getByRole('button', { name: /DifferentialMid \(BRE\)/i });

    // Static header hint remains present before, during, and after hover
    const staticHint = screen.getByText('Hover or focus a point for rank-gap details');
    expect(staticHint).toBeInTheDocument();
    expect(screen.queryByTestId('scatter-hover-tooltip')).not.toBeInTheDocument();

    // Hover Saka (high ownership & high xP -> right/top edge-aware floating tooltip)
    await user.hover(sakaPoint);
    const tooltip = screen.getByTestId('scatter-hover-tooltip');
    expect(tooltip).toHaveAttribute('role', 'tooltip');
    expect(tooltip.className).toContain('absolute');
    expect(tooltip.className).toContain('pointer-events-none');
    expect(tooltip).toHaveTextContent('Saka');
    expect(tooltip).toHaveTextContent('7.45 xP');
    expect(tooltip).toHaveTextContent('42.5% TSB');
    expect(tooltip).toHaveTextContent('M#1 vs C#2');
    // Right-edge point anchors from `right`, top-edge point offsets downward (`translateY(12px)`)
    expect(tooltip.style.right).not.toBe('');
    expect(tooltip.style.transform).toContain('translateY(12px)');
    expect(staticHint).toBeInTheDocument();

    // Move directly to DifferentialMid (low ownership -> left-edge anchored)
    await user.hover(diffPoint);
    expect(screen.getByTestId('scatter-hover-tooltip')).toHaveTextContent('DifferentialMid');
    expect(screen.getByTestId('scatter-hover-tooltip')).toHaveTextContent('M#5 vs C#35');
    expect(screen.getByTestId('scatter-hover-tooltip').style.left).not.toBe('');

    // Leave chart -> tooltip clears cleanly
    await user.unhover(diffPoint);
    expect(screen.queryByTestId('scatter-hover-tooltip')).not.toBeInTheDocument();

    // Keyboard focus reveals tooltip and blur hides it
    fireEvent.focus(sakaPoint);
    expect(screen.getByTestId('scatter-hover-tooltip')).toHaveTextContent('Saka');
    fireEvent.blur(sakaPoint);
    expect(screen.queryByTestId('scatter-hover-tooltip')).not.toBeInTheDocument();

    // Clicking a point opens the shared PlayerDetailDialog
    await user.click(sakaPoint);
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('Bukayo Saka')).toBeInTheDocument();
    });
  });
});
