import * as React from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Check,
  ChevronRight,
  Crown,
  Flame,
  RefreshCw,
  Repeat,
  Scale,
  Shield,
  Swords,
  Trophy,
  Users,
} from 'lucide-react';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { MetricCell, SectionHeader } from '@/components/ui/SurfacePrimitives';
import { useApplyDraftPlanMutation } from '@/features/my-team/hooks/useMyTeamQueries';
import { apiEndpoints } from '@/lib/api/endpoints';
import { cn } from '@/lib/cn';
import { queryKeys } from '@/lib/query/keys';
import type {
  MiniLeagueStrategyMode,
  MiniLeagueTransferOption,
  RivalProfile,
  TransferPlanHorizonMode,
} from '@/types/domain';
import { RivalDetailDrawer } from './components/RivalDetailDrawer';

const STRATEGY_MODES: ReadonlyArray<{
  readonly id: MiniLeagueStrategyMode;
  readonly label: string;
}> = [
  { id: 'AUTO', label: 'Auto' },
  { id: 'DEFENSIVE', label: 'Defensive' },
  { id: 'BALANCED', label: 'Balanced' },
  { id: 'AGGRESSIVE', label: 'Aggressive' },
];

const HORIZON_MODES: ReadonlyArray<{
  readonly id: TransferPlanHorizonMode;
  readonly label: string;
}> = [
  { id: 'NEXT_GW', label: '1 GW' },
  { id: 'SHORT_TERM', label: '2 GW' },
  { id: 'MEDIUM_TERM', label: '4 GW' },
];

function formatSigned(val: number | null | undefined): string {
  const num = Number(val ?? 0);
  if (Math.abs(num) < 0.005) return '0.00';
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
}

function strategyAccent(mode: string): { badge: string; border: string; icon: React.ReactNode } {
  if (mode === 'DEFENSIVE') {
    return {
      badge: 'border-[#29bf80]/40 bg-[#10261d] text-[#3fd697]',
      border: 'border-l-[#29bf80]',
      icon: <Shield className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />,
    };
  }
  if (mode === 'AGGRESSIVE') {
    return {
      badge: 'border-[#e05263]/40 bg-[#2a1518] text-[#f39aa4]',
      border: 'border-l-[#e05263]',
      icon: <Flame className="h-3.5 w-3.5 text-[#f39aa4]" aria-hidden="true" />,
    };
  }
  return {
    badge: 'border-[#dfa946]/40 bg-[#251f11] text-[#ebc274]',
    border: 'border-l-[#dfa946]',
    icon: <Scale className="h-3.5 w-3.5 text-[#ebc274]" aria-hidden="true" />,
  };
}

export interface MiniLeaguePageProps {
  readonly onOpenMyTeamDraft?: () => void;
}

export function MiniLeaguePage({ onOpenMyTeamDraft }: MiniLeaguePageProps = {}) {
  const [selectedLeagueId, setSelectedLeagueId] = React.useState<number | null>(null);
  const [strategyMode, setStrategyMode] = React.useState<MiniLeagueStrategyMode>('AUTO');
  const [horizonMode, setHorizonMode] = React.useState<TransferPlanHorizonMode>('MEDIUM_TERM');
  const [forceRefreshSeq, setForceRefreshSeq] = React.useState(0);
  const [inspectedRival, setInspectedRival] = React.useState<RivalProfile | null>(null);
  const [showTransferOptions, setShowTransferOptions] = React.useState(false);
  const [applyFeedback, setApplyFeedback] = React.useState<string | null>(null);

  const applyDraftPlanMutation = useApplyDraftPlanMutation();

  const strategyQuery = useQuery({
    queryKey: [
      ...queryKeys.miniLeague.strategy(selectedLeagueId, strategyMode, horizonMode, true),
      forceRefreshSeq,
    ],
    queryFn: ({ signal }) =>
      apiEndpoints.getMiniLeagueStrategy({
        leagueId: selectedLeagueId,
        strategyMode,
        horizonMode,
        useDraft: true,
        forceRefresh: forceRefreshSeq > 0,
        signal,
      }),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  });

  const data = strategyQuery.data;
  const overview = data?.league_overview;
  const ctx = data?.strategy_context;
  const rivalIntel = data?.rival_intelligence;
  const transferComp = data?.transfer_comparison;
  const capComp = data?.captaincy_comparison;
  const freshness = data?.data_freshness;
  const leagues = data?.leagues ?? [];
  const privateLeagues = leagues.filter((l) => l.is_private);
  const publicLeagues = leagues.filter((l) => !l.is_private);

  const activeLeagueId = selectedLeagueId ?? overview?.league_id ?? leagues[0]?.id ?? null;
  const activeModeStr = ctx?.active_mode ?? (strategyMode === 'AUTO' ? 'BALANCED' : strategyMode);
  const accent = strategyAccent(activeModeStr);

  const handleApplyStrategicTransfers = async (plan: MiniLeagueTransferOption) => {
    if (!plan.transfers.length) return;
    setApplyFeedback(null);
    applyDraftPlanMutation.reset();
    try {
      await applyDraftPlanMutation.mutateAsync({
        transfers: plan.transfers.map((t) => ({
          player_out_id: t.player_out_id,
          player_in_id: t.player_in_id,
        })),
        starter_ids: plan.starter_ids.length === 11 ? plan.starter_ids : undefined,
        captain_id: plan.captain_id ?? undefined,
        vice_captain_id: plan.vice_captain_id ?? undefined,
      });
      setApplyFeedback(
        `Applied ${plan.tag} (${plan.num_transfers} transfer${plan.num_transfers > 1 ? 's' : ''}) to Editable Draft. Actual Squad untouched.`,
      );
    } catch {
      // Displayed cleanly inline
    }
  };

  return (
    <main className="mx-auto flex max-w-[var(--workspace-max-width)] flex-col gap-3.5 px-3 pt-3 sm:px-5 lg:px-6 xl:px-8">
      {/* 1. Compact Control Ribbon: League Selector, Strategy Mode, Horizon, Freshness */}
      <section
        aria-label="Mini-League controls"
        className="fpl-panel flex flex-wrap items-center justify-between gap-2.5 rounded-[10px] px-3.5 py-2.5"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <Trophy className="h-4 w-4 shrink-0 text-[#dfa946]" aria-hidden="true" />
            <label htmlFor="mini-league-select" className="sr-only">
              Select classic mini-league
            </label>
            <select
              id="mini-league-select"
              data-testid="mini-league-selector"
              value={activeLeagueId ?? ''}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (Number.isFinite(v) && v > 0) {
                  setApplyFeedback(null);
                  setSelectedLeagueId(v);
                }
              }}
              disabled={leagues.length === 0}
              className="h-8.5 max-w-[260px] rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#0e1310] px-2.5 font-body text-[13px] font-bold text-[#f2efe9] focus:border-[#29bf80] focus:outline-none cursor-pointer"
            >
              {leagues.length === 0 && <option value="">No leagues loaded</option>}
              {privateLeagues.length > 0 && (
                <optgroup label="Private Mini-Leagues">
                  {privateLeagues.map((lg) => (
                    <option key={lg.id} value={lg.id}>
                      {lg.name} (#{lg.entry_rank ?? '—'})
                    </option>
                  ))}
                </optgroup>
              )}
              {publicLeagues.length > 0 && (
                <optgroup label="Public Leagues">
                  {publicLeagues.map((lg) => (
                    <option key={lg.id} value={lg.id}>
                      {lg.name} (#{lg.entry_rank?.toLocaleString() ?? '—'})
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          </div>

          {/* Strategy Mode Segmented Control */}
          <div
            role="group"
            aria-label="Mini-league strategy mode"
            className="inline-flex rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#0c110e] p-0.5"
          >
            {STRATEGY_MODES.map((m) => {
              const active = strategyMode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => {
                    setApplyFeedback(null);
                    setStrategyMode(m.id);
                  }}
                  className={cn(
                    'rounded-[4px] px-2.5 py-1 font-body text-[12px] font-bold transition-colors cursor-pointer',
                    active
                      ? 'bg-[#1a3025] text-[#f2efe9]'
                      : 'text-[#8e9b93] hover:text-[#f2efe9]',
                  )}
                >
                  {m.label}
                </button>
              );
            })}
          </div>

          {/* Horizon Selector */}
          <div
            role="group"
            aria-label="Transfer comparison horizon"
            className="inline-flex rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#0c110e] p-0.5"
          >
            {HORIZON_MODES.map((h) => {
              const active = horizonMode === h.id;
              return (
                <button
                  key={h.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setHorizonMode(h.id)}
                  className={cn(
                    'rounded-[4px] px-2 py-1 font-mono text-[11px] font-bold transition-colors cursor-pointer',
                    active
                      ? 'bg-[#1e3429] text-[#3fd697]'
                      : 'text-[#8e9b93] hover:text-[#f2efe9]',
                  )}
                >
                  {h.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Data Freshness & Refresh */}
        <div className="flex items-center gap-2">
          {freshness && (
            <span
              data-testid="mini-league-freshness"
              className={cn(
                'inline-flex items-center gap-1.5 rounded-[5px] border px-2 py-1 font-mono text-[10.5px] font-bold',
                freshness.source_status === 'STALE_FALLBACK'
                  ? 'border-[#dfa946]/35 bg-[#241e11] text-[#ebc274]'
                  : freshness.source_status === 'UNAVAILABLE'
                    ? 'border-[#f39aa4]/35 bg-[#2a1518] text-[#f39aa4]'
                    : 'border-[#f2efe9]/[0.1] bg-[#0e1310] text-[#b4c0b8]',
              )}
            >
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  freshness.source_status === 'STALE_FALLBACK'
                    ? 'bg-[#dfa946]'
                    : freshness.source_status === 'UNAVAILABLE'
                      ? 'bg-[#e05263]'
                      : 'bg-[#29bf80]',
                )}
              />
              <span>
                {freshness.source_status === 'LIVE'
                  ? 'Live FPL'
                  : freshness.source_status === 'CACHED'
                    ? 'Cached FPL'
                    : freshness.source_status === 'STALE_FALLBACK'
                      ? 'Stale Cache'
                      : 'Unavailable'}
              </span>
            </span>
          )}

          <button
            type="button"
            onClick={() => setForceRefreshSeq((n) => n + 1)}
            disabled={strategyQuery.isFetching}
            className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border border-[#f2efe9]/[0.12] bg-[#161e19] px-2.5 font-body text-[12px] font-bold text-[#d2ddd6] hover:border-[#29bf80]/50 hover:text-[#f2efe9] disabled:opacity-50 cursor-pointer"
          >
            <RefreshCw
              className={cn('h-3.5 w-3.5 text-[#3fd697]', strategyQuery.isFetching && 'animate-spin')}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </button>
        </div>
      </section>

      {/* Loading / Error / Unavailable States */}
      {strategyQuery.isPending && !data ? (
        <LoadingState
          label="Loading Mini-League Strategy & Rival Intelligence…"
          detail="Fetching classic league standings, closest rivals' confirmed picks, and strategic comparisons."
        />
      ) : strategyQuery.isError ? (
        <ErrorState
          title="Unable to load Mini-League Strategy"
          message={
            strategyQuery.error instanceof Error
              ? strategyQuery.error.message
              : 'Could not reach mini-league strategy endpoint.'
          }
          onRetry={() => void strategyQuery.refetch()}
        />
      ) : !data || data.status !== 'OK' || !overview ? (
        <div
          data-testid="mini-league-unavailable"
          className="fpl-panel rounded-[10px] border-l-[3px] border-l-[#dfa946] p-5"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#dfa946]" aria-hidden="true" />
            <div className="space-y-1">
              <h2 className="font-display text-[17px] font-bold text-[#f2efe9]">
                Mini-League Data Unavailable
              </h2>
              <p className="text-[13px] text-[#b8c4bc]">
                {data?.message ?? 'Classic mini-league standings could not be loaded right now.'}
              </p>
            </div>
          </div>
        </div>
      ) : (
        <>
          {/* Honest Warnings Banner (missing rival picks, stale cache, etc.) */}
          {(freshness?.warnings?.length ?? 0) > 0 && (
            <div className="flex items-start gap-2 rounded-[8px] border border-[#dfa946]/30 bg-[#1c180f] px-3.5 py-2.5 text-[12px] text-[#ebc274]">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <div className="space-y-0.5">
                {freshness!.warnings.map((w, i) => (
                  <p key={i}>{w}</p>
                ))}
              </div>
            </div>
          )}

          {/* 2. League Overview Broadcast Strip */}
          <section
            aria-label="League Overview"
            data-testid="league-overview-strip"
            className="fpl-panel overflow-hidden rounded-[10px]"
          >
            <div className="flex flex-col lg:flex-row lg:items-stretch">
              <div
                className={cn(
                  'flex items-center justify-between gap-3 border-b border-[#f2efe9]/[0.08] border-l-[3px] bg-gradient-to-br from-[#102019] via-[#0f1713] to-[#0e1310] px-4 py-3.5 lg:w-[300px] lg:shrink-0 lg:border-b-0 lg:border-r',
                  accent.border,
                )}
              >
                <div className="min-w-0">
                  <div className="truncate font-mono text-[10.5px] font-bold uppercase tracking-[0.07em] text-[#9aa79f]">
                    {overview.league_name}
                  </div>
                  <div className="mt-1 flex items-baseline gap-2.5">
                    <span className="font-display text-[32px] font-bold leading-none text-[#f2efe9] tabular-nums">
                      #{overview.user_rank?.toLocaleString() ?? '—'}
                    </span>
                    {overview.rank_movement !== 0 && (
                      <span
                        className={cn(
                          'inline-flex items-center gap-0.5 font-mono text-[12px] font-bold tabular-nums',
                          overview.rank_movement > 0 ? 'text-[#3fd697]' : 'text-[#f39aa4]',
                        )}
                      >
                        {overview.rank_movement > 0 ? (
                          <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        {Math.abs(overview.rank_movement)}
                      </span>
                    )}
                  </div>
                  <div className="mt-1.5 flex items-center gap-1.5">
                    <span
                      className={cn(
                        'inline-flex items-center gap-1 rounded-[4px] border px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase',
                        accent.badge,
                      )}
                    >
                      {accent.icon}
                      {activeModeStr}
                    </span>
                    {strategyMode === 'AUTO' && (
                      <span className="font-body text-[11px] text-[#8e9b93]">Auto-detected</span>
                    )}
                  </div>
                </div>
              </div>

              <div className="grid flex-1 grid-cols-2 divide-x divide-y divide-[#f2efe9]/[0.07] sm:grid-cols-4 lg:divide-y-0">
                <MetricCell
                  label="TOTAL POINTS"
                  value={`${overview.user_total_points} pts`}
                  className="px-4 py-3 lg:flex lg:flex-col lg:justify-center"
                />
                <MetricCell
                  label={overview.user_rank === 1 ? 'LEAD OVER #2' : 'GAP TO NEXT RIVAL'}
                  value={
                    overview.user_rank === 1
                      ? overview.lead_over_next_below !== null &&
                        overview.lead_over_next_below !== undefined
                        ? `+${overview.lead_over_next_below} pts`
                        : 'Solo leader'
                      : overview.gap_to_next_above !== null &&
                          overview.gap_to_next_above !== undefined
                        ? `-${overview.gap_to_next_above} pts`
                        : '—'
                  }
                  valueClassName={overview.user_rank === 1 ? 'text-[#3fd697]' : 'text-[#ebc274]'}
                  className="px-4 py-3 lg:flex lg:flex-col lg:justify-center"
                />
                <MetricCell
                  label="GAP TO LEADER"
                  value={
                    overview.user_rank === 1
                      ? 'Leading (#1)'
                      : overview.gap_to_leader !== null && overview.gap_to_leader !== undefined
                        ? `-${overview.gap_to_leader} pts`
                        : '—'
                  }
                  valueClassName={overview.user_rank === 1 ? 'text-[#3fd697]' : 'text-[#f39aa4]'}
                  className="px-4 py-3 lg:flex lg:flex-col lg:justify-center"
                />
                <MetricCell
                  label="RIVAL OVERLAP"
                  value={
                    rivalIntel?.avg_overlap_pct !== null && rivalIntel?.avg_overlap_pct !== undefined
                      ? `${rivalIntel.avg_overlap_pct.toFixed(0)}% avg`
                      : 'Unavailable'
                  }
                  className="px-4 py-3 lg:flex lg:flex-col lg:justify-center"
                />
              </div>
            </div>

            {ctx?.posture_rationale && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#f2efe9]/[0.08] bg-[#0c110e] px-4 py-2 text-[12px] text-[#b4c0b8]">
                <span>{ctx.posture_rationale}</span>
                {rivalIntel?.picks_gw && (
                  <span className="font-mono text-[10.5px] text-[#86948c]">
                    Confirmed GW{rivalIntel.picks_gw} picks · {rivalIntel.rivals_picks_available}/
                    {rivalIntel.rivals_selected_count} rivals
                  </span>
                )}
              </div>
            )}
          </section>

          {/* 3. Decision Comparison: General Optimizer vs Mini-League Strategy (Transfers + Captaincy) */}
          <div className="grid grid-cols-1 gap-3.5 xl:grid-cols-2">
            {/* Card A: Transfer Strategy Comparison */}
            <section
              data-testid="ml-transfer-comparison"
              className="fpl-panel flex flex-col justify-between rounded-[10px] p-4"
            >
              <div>
                <SectionHeader
                  title="Transfer Strategy · General vs Mini-League"
                  icon={<Repeat className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />}
                  action={
                    transferComp?.available && (
                      <span
                        className={cn(
                          'rounded-[4px] border px-2 py-0.5 font-mono text-[10px] font-bold uppercase',
                          transferComp.differs_from_general
                            ? 'border-[#dfa946]/40 bg-[#251f11] text-[#ebc274]'
                            : 'border-[#29bf80]/35 bg-[#10261d] text-[#3fd697]',
                        )}
                      >
                        {transferComp.differs_from_general ? 'Diverges' : 'Aligned'}
                      </span>
                    )
                  }
                />

                {!transferComp?.available ||
                !transferComp.general_recommendation ||
                !transferComp.mini_league_recommendation ? (
                  <p className="mt-3 text-[13px] text-[#92a098]">
                    {transferComp?.reason ?? 'Transfer comparison unavailable.'}
                  </p>
                ) : (
                  <div className="mt-3 space-y-3">
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      {[
                        {
                          plan: transferComp.general_recommendation,
                          title: 'General Optimizer',
                          subtitle: 'Neutral expected points',
                          accentBorder: 'border-l-[#6b7b72]',
                        },
                        {
                          plan: transferComp.mini_league_recommendation,
                          title: `${activeModeStr.charAt(0) + activeModeStr.slice(1).toLowerCase()} Strategy`,
                          subtitle: `${transferComp.horizon_label ?? '4 GWs'} · rival-aware`,
                          accentBorder: accent.border,
                        },
                      ].map(({ plan, title, subtitle, accentBorder }) => (
                        <div
                          key={title}
                          className={cn(
                            'rounded-[7px] border border-[#f2efe9]/[0.08] border-l-[3px] bg-[#0c110e] p-3',
                            accentBorder,
                          )}
                        >
                          <div className="flex items-baseline justify-between gap-1">
                            <span className="font-body text-[12px] font-bold text-[#d2ddd6]">
                              {title}
                            </span>
                            <span className="font-mono text-[10px] text-[#86948c]">{subtitle}</span>
                          </div>
                          <div className="mt-1 font-display text-[15.5px] font-bold text-[#f2efe9]">
                            {plan.strategy_label}
                          </div>

                          {plan.transfers.length === 0 ? (
                            <p className="mt-1.5 text-[12px] italic text-[#9aa79f]">
                              Hold squad · {plan.free_transfers_next_gw} FT next GW
                            </p>
                          ) : (
                            <ul className="mt-1.5 space-y-1 text-[12px]">
                              {plan.transfers.map((leg) => (
                                <li
                                  key={`${leg.player_out_id}-${leg.player_in_id}`}
                                  className="flex items-center justify-between gap-1"
                                >
                                  <span className="truncate font-semibold">
                                    <span className="text-[#f39aa4]">{leg.player_out_name}</span>
                                    <ArrowRight
                                      className="mx-1 inline h-3 w-3 text-[#6e7b73]"
                                      aria-hidden="true"
                                    />
                                    <span className="text-[#3fd697]">{leg.player_in_name}</span>
                                  </span>
                                  <span className="shrink-0 font-mono text-[10px] text-[#8e9b93] tabular-nums">
                                    {leg.player_in_rival_own_pct.toFixed(0)}% riv
                                  </span>
                                </li>
                              ))}
                            </ul>
                          )}

                          <div className="mt-2 flex items-center justify-between border-t border-[#f2efe9]/[0.06] pt-1.5 font-mono text-[11px] tabular-nums">
                            <span
                              className={cn(
                                'font-bold',
                                plan.net_xp_gain >= 0 ? 'text-[#3fd697]' : 'text-[#f39aa4]',
                              )}
                            >
                              {formatSigned(plan.net_xp_gain)} net xP
                            </span>
                            <span className="text-[#8e9b93]">
                              {plan.transfer_hit_cost_pts > 0
                                ? `-${plan.transfer_hit_cost_pts} hit`
                                : '0 hit'}{' '}
                              · {plan.resulting_bank_str}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>

                    {transferComp.why_they_differ && (
                      <p className="text-[12.5px] leading-relaxed text-[#c6d1ca]">
                        {transferComp.why_they_differ}
                      </p>
                    )}
                    {transferComp.risk_note && (
                      <p className="text-[11.5px] leading-relaxed text-[#8e9b93]">
                        <span className="font-semibold text-[#adb9b1]">Risk: </span>
                        {transferComp.risk_note}
                      </p>
                    )}

                    {/* Optional Apply to Editable Draft + Compare Strategic Options */}
                    <div className="flex flex-wrap items-center gap-2 border-t border-[#f2efe9]/[0.08] pt-2.5">
                      {transferComp.mini_league_recommendation.num_transfers > 0 && (
                        <button
                          type="button"
                          disabled={applyDraftPlanMutation.isPending}
                          onClick={() =>
                            void handleApplyStrategicTransfers(
                              transferComp.mini_league_recommendation!,
                            )
                          }
                          className="inline-flex items-center gap-1.5 rounded-[6px] border border-[#29bf80]/50 bg-[#143527] px-3 py-1.5 font-body text-[12px] font-bold text-[#e9fff5] hover:bg-[#1a4634] disabled:opacity-50 cursor-pointer"
                        >
                          <Check className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
                          <span>
                            {applyDraftPlanMutation.isPending
                              ? 'Applying…'
                              : `Apply ${transferComp.mini_league_recommendation.num_transfers} Move${transferComp.mini_league_recommendation.num_transfers > 1 ? 's' : ''} to Editable Draft`}
                          </span>
                        </button>
                      )}

                      {transferComp.strategic_options.length > 1 && (
                        <button
                          type="button"
                          onClick={() => setShowTransferOptions((v) => !v)}
                          className="inline-flex items-center gap-1 rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#18201b] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#d2ddd6] hover:border-[#29bf80]/50 cursor-pointer"
                        >
                          <span>
                            {showTransferOptions ? 'Hide Options' : 'Compare Options'}
                          </span>
                        </button>
                      )}

                      {applyFeedback && onOpenMyTeamDraft && (
                        <button
                          type="button"
                          onClick={onOpenMyTeamDraft}
                          className="ml-auto inline-flex items-center gap-1 font-body text-[12px] font-bold text-[#3fd697] hover:underline cursor-pointer"
                        >
                          <span>Open Draft</span>
                          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      )}
                    </div>

                    {applyFeedback && (
                      <p className="text-[11.5px] font-semibold text-[#3fd697]">{applyFeedback}</p>
                    )}

                    {showTransferOptions && (
                      <div className="overflow-x-auto rounded-[7px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                        <table className="w-full border-collapse text-[11.5px] tabular-nums">
                          <thead>
                            <tr className="border-b border-[#f2efe9]/[0.08] text-left text-[10px] font-semibold text-[#86948c]">
                              <th className="px-2.5 py-1.5">Plan</th>
                              <th className="px-2 py-1.5 text-right">Net xP</th>
                              <th className="px-2 py-1.5 text-right">Riv Own</th>
                              <th className="px-2.5 py-1.5 text-right">vs Gen</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#f2efe9]/[0.05]">
                            {transferComp.strategic_options.map((opt, idx) => (
                              <tr key={`${opt.strategy_label}-${idx}`}>
                                <td className="px-2.5 py-1.5 font-semibold text-[#e2e7e3]">
                                  {opt.transfers.length > 0
                                    ? opt.transfers
                                        .map((t) => `${t.player_out_name}→${t.player_in_name}`)
                                        .join(', ')
                                    : opt.strategy_label}
                                </td>
                                <td className="px-2 py-1.5 text-right font-bold text-[#3fd697]">
                                  {formatSigned(opt.net_xp_gain)}
                                </td>
                                <td className="px-2 py-1.5 text-right text-[#b4c0b8]">
                                  {opt.avg_incoming_rival_own_pct.toFixed(0)}%
                                </td>
                                <td className="px-2.5 py-1.5 text-right text-[#9aa79f]">
                                  {formatSigned(opt.xp_tradeoff_vs_general)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </section>

            {/* Card B: Captaincy Strategy Comparison */}
            <section
              data-testid="ml-captaincy-comparison"
              className="fpl-panel flex flex-col justify-between rounded-[10px] p-4"
            >
              <div>
                <SectionHeader
                  title="Captaincy Strategy · General vs Mini-League"
                  icon={<Crown className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />}
                  action={
                    capComp?.available && (
                      <span
                        className={cn(
                          'rounded-[4px] border px-2 py-0.5 font-mono text-[10px] font-bold uppercase',
                          capComp.differs_from_general
                            ? 'border-[#dfa946]/40 bg-[#251f11] text-[#ebc274]'
                            : 'border-[#29bf80]/35 bg-[#10261d] text-[#3fd697]',
                        )}
                      >
                        {capComp.differs_from_general ? 'Diverges' : 'Aligned'}
                      </span>
                    )
                  }
                />

                {!capComp?.available ||
                !capComp.general_captain ||
                !capComp.mini_league_captain ? (
                  <p className="mt-3 text-[13px] text-[#92a098]">
                    {capComp?.reason ?? 'Captaincy comparison unavailable.'}
                  </p>
                ) : (
                  <div className="mt-3 space-y-3">
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      {[
                        {
                          cap: capComp.general_captain,
                          title: 'General Optimizer',
                          subtitle: 'Highest expected points',
                          accentBorder: 'border-l-[#6b7b72]',
                        },
                        {
                          cap: capComp.mini_league_captain,
                          title: `${activeModeStr.charAt(0) + activeModeStr.slice(1).toLowerCase()} Captain`,
                          subtitle: capComp.mini_league_captain.strategic_role,
                          accentBorder: accent.border,
                        },
                      ].map(({ cap, title, subtitle, accentBorder }) => (
                        <div
                          key={title}
                          className={cn(
                            'rounded-[7px] border border-[#f2efe9]/[0.08] border-l-[3px] bg-[#0c110e] p-3',
                            accentBorder,
                          )}
                        >
                          <div className="flex items-baseline justify-between gap-1">
                            <span className="font-body text-[12px] font-bold text-[#d2ddd6]">
                              {title}
                            </span>
                            <span className="font-mono text-[10px] text-[#86948c]">{subtitle}</span>
                          </div>
                          <div className="mt-1 flex items-baseline justify-between gap-2">
                            <span className="font-display text-[17px] font-bold text-[#f2efe9]">
                              {cap.web_name}
                            </span>
                            <span className="font-display text-[15.5px] font-bold text-[#3fd697] tabular-nums">
                              {cap.gw_xp.toFixed(2)} xP
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center justify-between gap-1 font-mono text-[10.5px] text-[#9aa79f] tabular-nums">
                            <span>
                              {cap.fixture_display} · {Math.round(cap.p_start * 100)}% start
                            </span>
                            <span>{cap.rival_cap_pct.toFixed(0)}% rival C</span>
                          </div>
                        </div>
                      ))}
                    </div>

                    {capComp.why_they_differ && (
                      <p className="text-[12.5px] leading-relaxed text-[#c6d1ca]">
                        {capComp.why_they_differ}
                      </p>
                    )}
                    {capComp.risk_note && (
                      <p className="text-[11.5px] leading-relaxed text-[#8e9b93]">
                        <span className="font-semibold text-[#adb9b1]">Trade-off: </span>
                        {capComp.risk_note}
                      </p>
                    )}

                    {/* Compact Captaincy Exposure Table */}
                    {capComp.candidates.length > 0 && (
                      <div className="overflow-x-auto border-t border-[#f2efe9]/[0.08] pt-2">
                        <table className="w-full border-collapse text-[11.5px] tabular-nums">
                          <thead>
                            <tr className="border-b border-[#f2efe9]/[0.08] text-left text-[10px] font-semibold text-[#86948c]">
                              <th className="py-1 pr-2">Candidate</th>
                              <th className="px-1.5 py-1 text-right">xP</th>
                              <th className="px-1.5 py-1 text-right">Start</th>
                              <th className="px-1.5 py-1 text-right">Riv Own</th>
                              <th className="px-1.5 py-1 text-right">Riv C</th>
                              <th className="py-1 pl-1.5 text-right">Role</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#f2efe9]/[0.05]">
                            {capComp.candidates.map((c) => {
                              const isMlPick = c.player_id === capComp.mini_league_captain?.player_id;
                              return (
                                <tr
                                  key={c.player_id}
                                  className={isMlPick ? 'bg-[#13261d]/70 text-[#f2efe9]' : 'text-[#c2cdc6]'}
                                >
                                  <td className="py-1.5 pr-2 font-bold">
                                    {c.web_name}{' '}
                                    <span className="font-mono text-[10px] font-normal text-[#86948c]">
                                      {c.fixture_display}
                                    </span>
                                  </td>
                                  <td className="px-1.5 py-1.5 text-right font-bold text-[#3fd697]">
                                    {c.gw_xp.toFixed(2)}
                                  </td>
                                  <td className="px-1.5 py-1.5 text-right">
                                    {Math.round(c.p_start * 100)}%
                                  </td>
                                  <td className="px-1.5 py-1.5 text-right">
                                    {c.rival_own_pct.toFixed(0)}%
                                  </td>
                                  <td className="px-1.5 py-1.5 text-right font-semibold">
                                    {c.rival_cap_pct.toFixed(0)}%
                                  </td>
                                  <td className="py-1.5 pl-1.5 text-right font-mono text-[10px] text-[#ebc274]">
                                    {c.strategic_role}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </section>
          </div>

          {/* 4. Rival Intelligence: Closest Rivals Table + Cohort Exposure */}
          {rivalIntel && (
            <div className="grid grid-cols-1 gap-3.5 xl:grid-cols-[minmax(0,1fr)_396px]">
              {/* Closest Rivals Table (Click to Open RivalDetailDrawer) */}
              <section
                data-testid="rivals-table-section"
                className="fpl-panel rounded-[10px] p-4"
              >
                <SectionHeader
                  title="Closest Rivals · Click to Inspect Squad"
                  icon={<Swords className="h-3.5 w-3.5 text-[#9aa79f]" aria-hidden="true" />}
                  action={
                    <span className="font-mono text-[10.5px] text-[#86948c]">
                      {rivalIntel.rivals.length} tracked
                    </span>
                  }
                />

                {rivalIntel.rivals.length === 0 ? (
                  <p className="mt-3 text-[13px] text-[#92a098]">
                    No rival standings available for this league.
                  </p>
                ) : (
                  <div className="mt-2.5 overflow-x-auto">
                    <table className="w-full border-collapse text-[12.5px] tabular-nums">
                      <thead>
                        <tr className="border-b border-[#f2efe9]/[0.09] text-left text-[10.5px] font-semibold text-[#86948c]">
                          <th className="py-1.5 pr-2">Rank</th>
                          <th className="px-2 py-1.5">Rival</th>
                          <th className="px-2 py-1.5 text-right">Pts</th>
                          <th className="px-2 py-1.5 text-right">Gap</th>
                          <th className="px-2 py-1.5 text-right">Overlap</th>
                          <th className="px-2 py-1.5">GW{rivalIntel.picks_gw ?? ''} Cap</th>
                          <th className="py-1.5 pl-2 text-right">Chips Left</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#f2efe9]/[0.06]">
                        {rivalIntel.rivals.map((r) => {
                          const isAhead = r.points_gap_vs_user > 0;
                          return (
                            <tr
                              key={r.entry_id}
                              role="button"
                              tabIndex={0}
                              onClick={() => setInspectedRival(r)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter' || e.key === ' ') {
                                  e.preventDefault();
                                  setInspectedRival(r);
                                }
                              }}
                              className="cursor-pointer transition-colors hover:bg-[#151e19]"
                            >
                              <td className="py-2 pr-2 font-mono font-bold text-[#d2ddd6]">
                                #{r.rank}
                              </td>
                              <td className="px-2 py-2">
                                <div className="font-bold text-[#f2efe9]">{r.entry_name}</div>
                                <div className="text-[11px] text-[#8a978f]">{r.player_name}</div>
                              </td>
                              <td className="px-2 py-2 text-right font-bold text-[#f2efe9]">
                                {r.total_points}
                              </td>
                              <td
                                className={cn(
                                  'px-2 py-2 text-right font-mono font-bold',
                                  r.points_gap_vs_user === 0
                                    ? 'text-[#b4c0b8]'
                                    : isAhead
                                      ? 'text-[#f39aa4]'
                                      : 'text-[#3fd697]',
                                )}
                              >
                                {r.points_gap_vs_user === 0
                                  ? '0'
                                  : isAhead
                                    ? `+${r.points_gap_vs_user}`
                                    : r.points_gap_vs_user}
                              </td>
                              <td className="px-2 py-2 text-right font-mono text-[#d2ddd6]">
                                {r.picks_available && r.overlap_pct !== null && r.overlap_pct !== undefined
                                  ? `${r.overlap_pct.toFixed(0)}%`
                                  : 'N/A'}
                              </td>
                              <td className="px-2 py-2 font-semibold">
                                {r.picks_available && r.captain ? (
                                  <span
                                    className={
                                      r.captain.owned_by_user ? 'text-[#d2ddd6]' : 'text-[#f39aa4]'
                                    }
                                  >
                                    {r.captain.web_name}
                                  </span>
                                ) : (
                                  <span className="text-[11px] text-[#78857d]">Unavailable</span>
                                )}
                              </td>
                              <td className="py-2 pl-2 text-right font-mono text-[11px] text-[#9aa79f]">
                                {r.history_available ? r.remaining_chips.length : 'N/A'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {/* Cohort Exposure Summary: Rival Threats, Your Differentials & Rival Captains */}
              <aside className="fpl-panel divide-y divide-[#f2efe9]/[0.08] rounded-[10px]">
                <div className="p-4">
                  <SectionHeader
                    title="Top Rival Threats (Unowned)"
                    icon={<Users className="h-3.5 w-3.5 text-[#f39aa4]" aria-hidden="true" />}
                  />
                  {rivalIntel.top_rival_threats.length === 0 ? (
                    <p className="mt-2 text-[12px] text-[#8e9b93]">
                      No major unowned rival threats detected.
                    </p>
                  ) : (
                    <ul className="mt-2 divide-y divide-[#f2efe9]/[0.06]">
                      {rivalIntel.top_rival_threats.slice(0, 5).map((p) => (
                        <li
                          key={p.id}
                          className="flex items-center justify-between gap-2 py-1.5 text-[12.5px]"
                        >
                          <div className="min-w-0 truncate">
                            <span className="font-bold text-[#f2efe9]">{p.web_name}</span>{' '}
                            <span className="font-mono text-[10.5px] text-[#86948c]">
                              {p.team_short} · {p.gw_xp.toFixed(1)} xP
                            </span>
                          </div>
                          <span className="shrink-0 font-mono text-[11px] font-bold text-[#f39aa4] tabular-nums">
                            {Number(p.rival_own_pct ?? 0).toFixed(0)}% riv
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="p-4">
                  <SectionHeader
                    title="Your Key Differentials"
                    icon={<Flame className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />}
                  />
                  {rivalIntel.top_user_differentials.length === 0 ? (
                    <p className="mt-2 text-[12px] text-[#8e9b93]">
                      Your squad closely mirrors rival ownership.
                    </p>
                  ) : (
                    <ul className="mt-2 divide-y divide-[#f2efe9]/[0.06]">
                      {rivalIntel.top_user_differentials.slice(0, 5).map((p) => (
                        <li
                          key={p.id}
                          className="flex items-center justify-between gap-2 py-1.5 text-[12.5px]"
                        >
                          <div className="min-w-0 truncate">
                            <span className="font-bold text-[#f2efe9]">{p.web_name}</span>{' '}
                            <span className="font-mono text-[10.5px] text-[#86948c]">
                              {p.team_short} · {p.gw_xp.toFixed(1)} xP
                            </span>
                          </div>
                          <span className="shrink-0 font-mono text-[11px] font-bold text-[#3fd697] tabular-nums">
                            {Number(p.rival_own_pct ?? 0).toFixed(0)}% riv
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {rivalIntel.captain_exposure.length > 0 && (
                  <div className="p-4">
                    <div className="font-body text-[12px] font-bold text-[#9fb0a6]">
                      GW{rivalIntel.picks_gw ?? ''} Rival Captaincy Exposure
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {rivalIntel.captain_exposure.slice(0, 6).map((c) => (
                        <span
                          key={c.id}
                          className={cn(
                            'rounded-[4px] border px-2 py-0.5 font-mono text-[11px] font-bold tabular-nums',
                            c.owned_by_user
                              ? 'border-[#29bf80]/30 bg-[#10241b] text-[#d2ddd6]'
                              : 'border-[#f39aa4]/30 bg-[#281518] text-[#f39aa4]',
                          )}
                        >
                          {c.web_name} {Number(c.rival_cap_pct ?? 0).toFixed(0)}%
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </aside>
            </div>
          )}
        </>
      )}

      {/* Portal-Mounted Rival Dossier Drawer (0px layout shift) */}
      <RivalDetailDrawer
        open={inspectedRival !== null}
        onOpenChange={(open) => {
          if (!open) setInspectedRival(null);
        }}
        rival={inspectedRival}
      />
    </main>
  );
}

export default MiniLeaguePage;
