import * as React from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Briefcase,
  Check,
  ChevronRight,
  Info,
  Pause,
  Repeat,
  ShieldCheck,
  Zap,
} from 'lucide-react';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { SectionHeader } from '@/components/ui/SurfacePrimitives';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/Tooltip';
import { cn } from '@/lib/cn';
import type {
  ApplyDraftLineupRequest,
  LineupIntelligenceResponse,
  TransferPlanHorizonMode,
  TransferPlannerResponse,
  TransferPlanStrategy,
  UserSquadResponse,
} from '@/types/domain';
import type { DemoModeContext, GameweekBounds } from '../utils/myTeamSelectors';
import { LineupIntelligenceSection } from './LineupIntelligenceSection';
import { TransferPlanDetailsDrawer } from './TransferPlanDetailsDrawer';

const HORIZON_OPTIONS: ReadonlyArray<{
  readonly mode: TransferPlanHorizonMode;
  readonly shortLabel: string;
  readonly title: string;
}> = [
  { mode: 'NEXT_GW', shortLabel: '1 GW', title: 'Next Gameweek only' },
  { mode: 'SHORT_TERM', shortLabel: '2 GW', title: 'Short Term (2 Gameweeks)' },
  { mode: 'MEDIUM_TERM', shortLabel: '4 GW', title: 'Medium Term (4 Gameweeks)' },
];

function formatSignedXp(value: number | null | undefined): string {
  const num = Number(value ?? 0);
  if (Math.abs(num) < 0.005) return '0.00';
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
}

function convictionPillClass(conviction: string | null | undefined): string {
  if (conviction === 'CLEAR') return 'text-[#3fd697]';
  if (conviction === 'MODERATE') return 'text-[#ebc274]';
  return 'text-[#a8b5ad]';
}

export interface RecommendationPanelProps {
  readonly planner?: TransferPlannerResponse | null;
  readonly isLoading: boolean;
  readonly isFetching?: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly horizonMode: TransferPlanHorizonMode;
  readonly onChangeHorizonMode: (mode: TransferPlanHorizonMode) => void;
  readonly includeHits: boolean;
  readonly onToggleIncludeHits: (include: boolean) => void;
  readonly isApplyingPlan?: boolean;
  readonly applyPlanError?: string | null;
  readonly applyPlanSuccessMessage?: string | null;
  readonly onApplyPlan?: (plan: TransferPlanStrategy) => void;
  readonly lineupIntelligence?: LineupIntelligenceResponse | null;
  readonly isLineupLoading?: boolean;
  readonly isLineupError?: boolean;
  readonly lineupErrorMessage?: string;
  readonly onRetryLineup?: () => void;
  readonly isApplyingLineup?: boolean;
  readonly applyLineupError?: string | null;
  readonly applyLineupSuccessMessage?: string | null;
  readonly onApplyLineup?: (payload: ApplyDraftLineupRequest) => void;
  readonly onSwitchToEditableDraft?: () => void;
  readonly activeSquad: UserSquadResponse;
  readonly draftSquad?: UserSquadResponse | null;
  readonly officialSquad?: UserSquadResponse | null;
  readonly isOfficialSnapshotView: boolean;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
}

export function RecommendationPanel({
  planner,
  isLoading,
  isFetching = false,
  isError,
  errorMessage,
  onRetry,
  horizonMode,
  onChangeHorizonMode,
  includeHits,
  onToggleIncludeHits,
  isApplyingPlan = false,
  applyPlanError = null,
  applyPlanSuccessMessage = null,
  onApplyPlan,
  lineupIntelligence,
  isLineupLoading = false,
  isLineupError = false,
  lineupErrorMessage,
  onRetryLineup,
  isApplyingLineup = false,
  applyLineupError = null,
  applyLineupSuccessMessage = null,
  onApplyLineup,
  onSwitchToEditableDraft,
  activeSquad,
  draftSquad,
  officialSquad,
  isOfficialSnapshotView,
  demo,
  bounds,
}: RecommendationPanelProps) {
  const [activeTool, setActiveTool] = React.useState<'lineup' | 'transfers'>('lineup');
  const [detailsOpen, setDetailsOpen] = React.useState(false);
  const [selectedPlanId, setSelectedPlanId] = React.useState<string | null>(null);

  const recommendedPlan = planner?.recommended_plan ?? null;
  const alternativePlans = planner?.alternative_plans ?? [];
  const allowance = planner?.transfer_allowance;

  // Reset inspected selection to recommended plan when horizon or target GW changes
  React.useEffect(() => {
    setSelectedPlanId(recommendedPlan?.plan_id ?? null);
  }, [recommendedPlan?.plan_id, planner?.mode, planner?.target_gameweek]);

  const inspectedPlan =
    alternativePlans.find((p) => p.plan_id === selectedPlanId) ?? recommendedPlan;
  const isInspectingRecommended =
    Boolean(inspectedPlan) && inspectedPlan?.plan_id === recommendedPlan?.plan_id;

  const baseSquad = draftSquad ?? activeSquad;
  const valuationSrc = isOfficialSnapshotView ? (officialSquad ?? baseSquad) : baseSquad;
  const viewGw = Number(
    activeSquad.gw ?? (isOfficialSnapshotView ? bounds.confirmedGw : bounds.actionableGw),
  );
  const isDraftModified = Boolean(baseSquad.is_local_draft);
  const isStaleVsOfficial =
    !isOfficialSnapshotView &&
    Boolean(
      activeSquad.draft_based_on_older_official || baseSquad.draft_based_on_older_official,
    );

  const squadSourceText = isOfficialSnapshotView
    ? demo.isPublicSnapshotDemo
      ? 'Demo Reference'
      : `Actual GW${viewGw} (Read-Only)`
    : isStaleVsOfficial
      ? `Draft GW${viewGw} (Older Official Base)`
      : isDraftModified
        ? `Editable Draft (GW${viewGw} · Modified)`
        : demo.isPublicSnapshotDemo
          ? `Editable Draft (GW${viewGw})`
          : `Editable Draft (Matches GW${bounds.confirmedGw})`;

  const sellingValue = activeSquad.selling_value_str ?? valuationSrc.selling_value_str ?? '£100.0m';
  const marketValue =
    activeSquad.current_market_value_str ?? valuationSrc.current_market_value_str ?? '£100.0m';
  const lastDeadlineValue =
    isOfficialSnapshotView && activeSquad.team_value
      ? `£${(activeSquad.team_value / 10).toFixed(1)}m`
      : (valuationSrc.last_deadline_value_str ?? '£100.0m');

  const recGw = planner?.target_gameweek ?? bounds.actionableGw;
  const horizonGws = planner?.horizon_gameweeks ?? [];
  const horizonRange =
    horizonGws.length > 1
      ? `GW${horizonGws[0]}–GW${horizonGws[horizonGws.length - 1]}`
      : horizonGws.length === 1
        ? `GW${horizonGws[0]}`
        : `GW${recGw}`;

  const isRollPlan = inspectedPlan?.num_transfers === 0;
  const conviction = planner?.conviction ?? recommendedPlan?.conviction;
  const convictionLabel = planner?.conviction_label ?? recommendedPlan?.conviction_label;
  const reasons = planner?.reasons ?? recommendedPlan?.reasons ?? [];
  const whyFewerOrRoll = planner?.why_fewer_or_roll ?? recommendedPlan?.why_fewer_or_roll;
  const flexValuation = planner?.flexibility_valuation;
  const perf = planner?.performance_metrics;
  const solverSummary =
    perf?.plans_evaluated !== undefined && perf?.plans_evaluated !== null
      ? `Jointly solved ${perf.plans_evaluated} strategies across ${perf.candidate_pool_size ?? '—'} eligible players${
          perf.computation_time_seconds !== undefined && perf.computation_time_seconds !== null
            ? ` in ${perf.computation_time_seconds.toFixed(2)}s`
            : ''
        }.`
      : null;

  // Concise single-sentence rationale for the compact summary card
  const conciseRationale = React.useMemo(() => {
    if (!inspectedPlan) return null;
    if (isInspectingRecommended && reasons.length > 0) {
      return reasons[0];
    }
    if (inspectedPlan.num_transfers === 0) {
      return `Holds squad and banks ${inspectedPlan.free_transfers_next_gw} FT into GW${recGw + 1}.`;
    }
    const hitNote =
      inspectedPlan.transfer_hit_cost_pts > 0
        ? ` after -${inspectedPlan.transfer_hit_cost_pts} hit`
        : ' with 0 hit pts';
    return `${formatSignedXp(inspectedPlan.net_xp_gain)} net xP over ${horizonRange}${hitNote}, leaving ${inspectedPlan.resulting_bank_str} and ${inspectedPlan.free_transfers_next_gw} FT next GW.`;
  }, [inspectedPlan, isInspectingRecommended, reasons, recGw, horizonRange]);

  const isUnavailableSquad = planner?.status === 'UNAVAILABLE_SQUAD';

  return (
    <>
      <aside
        data-slot="recommendation-panel"
        className="fpl-panel overflow-hidden rounded-[10px]"
      >
        {/* 2-col side-by-side on tablet (md..lg), stacked in briefing rail on phone and xl+ desktop */}
        <div className="grid grid-cols-1 divide-y divide-[#f2efe9]/[0.08] md:grid-cols-2 md:divide-x md:divide-y-0 xl:grid-cols-1 xl:divide-x-0 xl:divide-y">
          {/* Section 1: Compact Decision Briefing (XI & Captaincy | Transfer Planner) */}
          <div className="p-3.5">
            <SectionHeader
              title={activeTool === 'lineup' ? 'XI & Captaincy' : 'Transfer Planner'}
              icon={<Zap className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />}
              action={
                <div className="flex items-center gap-1.5">
                  {activeTool === 'transfers' && isFetching && !isLoading && (
                    <span className="font-mono text-[10px] text-[#8a978f]">Solving…</span>
                  )}
                  <span className="rounded-[4px] border border-[#f2efe9]/[0.12] bg-[#0e1310] px-2 py-0.5 font-mono text-[11px] font-bold text-[#d0dbd4] tabular-nums">
                    GW{recGw}
                  </span>
                </div>
              }
            />

            {/* Clean 2-Tab Decision Switcher (keeps right rail height flush with Squad Pitch!) */}
            <div
              role="tablist"
              aria-label="Decision assistant mode"
              className="mt-2.5 grid grid-cols-2 gap-1 rounded-[7px] border border-[#f2efe9]/[0.1] bg-[#0c110e] p-1"
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeTool === 'lineup'}
                onClick={() => setActiveTool('lineup')}
                className={cn(
                  'inline-flex items-center justify-center gap-1.5 rounded-[5px] px-2.5 py-1.5 font-body text-[12px] font-bold transition-colors cursor-pointer',
                  activeTool === 'lineup'
                    ? 'bg-[#1a2f25] text-[#f2efe9] shadow-xs'
                    : 'text-[#8e9b93] hover:text-[#f2efe9]',
                )}
              >
                <span>XI &amp; Captaincy</span>
                {lineupIntelligence?.recommended_lineup &&
                  lineupIntelligence.recommended_lineup.delta_projected_xp_vs_current > 0.01 && (
                    <span className="rounded-[3px] bg-[#123123] px-1 py-0.5 font-mono text-[9.5px] font-bold text-[#3fd697] tabular-nums">
                      +{lineupIntelligence.recommended_lineup.delta_projected_xp_vs_current.toFixed(1)}
                    </span>
                  )}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTool === 'transfers'}
                onClick={() => setActiveTool('transfers')}
                className={cn(
                  'inline-flex items-center justify-center gap-1.5 rounded-[5px] px-2.5 py-1.5 font-body text-[12px] font-bold transition-colors cursor-pointer',
                  activeTool === 'transfers'
                    ? 'bg-[#1a2f25] text-[#f2efe9] shadow-xs'
                    : 'text-[#8e9b93] hover:text-[#f2efe9]',
                )}
              >
                <span>Transfers</span>
                {allowance && (
                  <span className="rounded-[3px] bg-[#18211c] px-1 py-0.5 font-mono text-[9.5px] font-bold text-[#d2ddd6] tabular-nums">
                    {allowance.free_transfers} FT
                  </span>
                )}
              </button>
            </div>

            {activeTool === 'lineup' ? (
              <div className="mt-2.5">
                <LineupIntelligenceSection
                  data={lineupIntelligence}
                  isLoading={isLineupLoading}
                  isError={isLineupError}
                  errorMessage={lineupErrorMessage}
                  onRetry={() => onRetryLineup?.()}
                  isOfficialSnapshotView={isOfficialSnapshotView}
                  isApplying={isApplyingLineup}
                  applyError={applyLineupError}
                  applySuccessMessage={applyLineupSuccessMessage}
                  onApplyLineup={onApplyLineup}
                  onSwitchToEditableDraft={onSwitchToEditableDraft}
                />
              </div>
            ) : (
              <>
            {/* Controls Row: Horizon Switcher + Paid Hits Toggle */}
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
              <div
                role="group"
                aria-label="Planning horizon"
                className="inline-flex rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#0d120f] p-0.5"
              >
                {HORIZON_OPTIONS.map((opt) => {
                  const active = horizonMode === opt.mode;
                  return (
                    <button
                      key={opt.mode}
                      type="button"
                      title={opt.title}
                      aria-pressed={active}
                      onClick={() => onChangeHorizonMode(opt.mode)}
                      className={cn(
                        'rounded-[4px] px-2.5 py-1 font-mono text-[11px] font-bold transition-colors cursor-pointer',
                        active
                          ? 'bg-[#1e3429] text-[#3fd697]'
                          : 'text-[#8e9b93] hover:text-[#f2efe9]',
                      )}
                    >
                      {opt.shortLabel}
                    </button>
                  );
                })}
              </div>

              <button
                type="button"
                aria-pressed={includeHits}
                onClick={() => onToggleIncludeHits(!includeHits)}
                className={cn(
                  'inline-flex items-center rounded-[5px] border px-2 py-1 font-mono text-[10.5px] font-bold transition-colors cursor-pointer',
                  includeHits
                    ? 'border-[#dfa946]/35 bg-[#241e12] text-[#ebc274]'
                    : 'border-[#f2efe9]/[0.12] bg-[#0e1310] text-[#8e9b93] hover:text-[#f2efe9]',
                )}
                title="Include or exclude -4 hit transfer plans"
              >
                {includeHits ? 'Hits: On (-4)' : 'Free Only'}
              </button>
            </div>

            {/* Compact Hairline Allowance Bar (no nested card box) */}
            {allowance && (
              <div
                data-testid="transfer-allowance-strip"
                className="mt-2.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-y border-[#f2efe9]/[0.08] py-2"
              >
                <div className="flex flex-wrap items-baseline gap-2.5 tabular-nums">
                  <span className="font-display text-[15px] font-bold text-[#3fd697]">
                    {allowance.free_transfers} FT
                  </span>
                  <span className="text-[#4a564f]">·</span>
                  <span className="font-body text-[14px] font-extrabold text-[#f2efe9]">
                    {allowance.bank_str}{' '}
                    <span className="text-[11.5px] font-medium text-[#8e9b93]">bank</span>
                  </span>
                  {(allowance.confirmed_transfers_current_gw > 0 ||
                    allowance.pending_draft_transfers_count > 0) && (
                    <>
                      <span className="text-[#4a564f]">·</span>
                      <span className="font-body text-[12px] font-semibold text-[#b4c0b8]">
                        {allowance.confirmed_transfers_current_gw}
                        {allowance.pending_draft_transfers_count > 0
                          ? ` (+${allowance.pending_draft_transfers_count} draft)`
                          : ''}{' '}
                        made
                      </span>
                    </>
                  )}
                </div>

                {allowance.active_chip ? (
                  <span className="rounded-[4px] border border-[#29bf80]/40 bg-[#10281e] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase text-[#3fd697]">
                    {allowance.active_chip}
                  </span>
                ) : (
                  <span className="font-body text-[11.5px] text-[#88958d]">
                    {allowance.free_transfers === 0 ? '-4 pts per move' : '-4 beyond FT'}
                  </span>
                )}
              </div>
            )}

            <div className="mt-2.5">
              {isLoading ? (
                <LoadingState compact label="Optimizing transfer plans…" />
              ) : isError ? (
                <ErrorState
                  compact
                  title="Transfer planner error"
                  message={errorMessage ?? 'Unable to load multi-transfer planner.'}
                  onRetry={onRetry}
                />
              ) : isUnavailableSquad ? (
                <div className="rounded-[7px] border border-[#dfa946]/30 bg-[#1b170e] px-3 py-2.5 text-[12.5px] font-medium text-[#ebc274]">
                  {planner?.message ?? 'Complete 15-player squad unavailable for planning.'}
                </div>
              ) : !inspectedPlan ? (
                <div className="rounded-[7px] bg-[#0e1310] px-3 py-2.5 text-[12.5px] font-medium text-[#92a098]">
                  Transfer planner unavailable for this gameweek.
                </div>
              ) : (
                <div>
                  {/* Active / Inspected Strategy Summary Surface */}
                  <div
                    data-testid="active-plan-card"
                    className={cn(
                      'fpl-chamfer border border-[#f2efe9]/[0.08] border-l-[3px] p-3',
                      isRollPlan
                        ? 'border-l-[#dfa946] bg-[#141713]'
                        : inspectedPlan.transfer_hit_cost_pts > 0
                          ? 'border-l-[#e06c75] bg-[#191315]'
                          : 'border-l-[#29bf80] bg-[#101c16]',
                    )}
                  >
                    {/* Verdict Header */}
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span
                        className={cn(
                          'inline-flex items-center gap-1.5 font-display text-[17px] font-bold uppercase tracking-[0.02em]',
                          isRollPlan
                            ? 'text-[#f2efe9]'
                            : inspectedPlan.transfer_hit_cost_pts > 0
                              ? 'text-[#f39aa4]'
                              : 'text-[#3fd697]',
                        )}
                      >
                        {isRollPlan ? (
                          <Pause className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                        ) : (
                          <Repeat className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        {inspectedPlan.strategy_label}
                      </span>

                      {isInspectingRecommended ? (
                        <span className="flex items-center gap-1.5 font-body text-[11.5px] font-semibold">
                          <span className={convictionPillClass(conviction)}>
                            {convictionLabel ?? 'Recommended'}
                          </span>
                          <span className="text-[#56635b]">·</span>
                          <span className="font-mono text-[10.5px] text-[#8a978f]">
                            {horizonRange}
                          </span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setSelectedPlanId(recommendedPlan?.plan_id ?? null)}
                          className="rounded-[4px] border border-[#dfa946]/35 bg-[#241e11] px-2 py-0.5 font-body text-[11px] font-bold text-[#ebc274] hover:bg-[#2f2715] cursor-pointer"
                        >
                          Back to Best
                        </button>
                      )}
                    </div>

                    {/* Scannable Moves List (flat rows, NO nested bordered cards or paragraphs) */}
                    <div className="mt-2">
                      {isRollPlan ? (
                        <p className="fpl-editorial-italic text-[13.5px] text-[#d2ddd6]">
                          Hold squad · Carry {inspectedPlan.free_transfers_next_gw} FT into GW
                          {recGw + 1}
                          {inspectedPlan.wasted_ft_at_cap ? ' (5 FT cap)' : ''}.
                        </p>
                      ) : (
                        <ul className="divide-y divide-[#f2efe9]/[0.06]">
                          {inspectedPlan.transfers.map((leg) => {
                            const hasJointNote = Boolean(leg.interaction_note);
                            const isFundingLeg = Boolean(
                              leg.interaction_note?.toLowerCase().includes('funding leg'),
                            );
                            return (
                              <li
                                key={`${leg.player_out.id}-${leg.player_in.id}`}
                                className="flex items-center justify-between gap-2 py-1.5 first:pt-0.5 last:pb-0.5"
                              >
                                <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 font-body text-[13px] font-bold">
                                  <span className="font-mono text-[9.5px] font-bold text-[#8a978f]">
                                    {leg.position}
                                  </span>
                                  <span className="text-[#f39aa4]">{leg.player_out.web_name}</span>
                                  <span className="font-mono text-[10.5px] font-medium text-[#7e8b83]">
                                    {leg.player_out.selling_price_str}
                                  </span>
                                  <ArrowRight
                                    className="h-3 w-3 shrink-0 text-[#6e7b73]"
                                    aria-hidden="true"
                                  />
                                  <span className="text-[#3fd697]">{leg.player_in.web_name}</span>
                                  <span className="font-mono text-[10.5px] font-medium text-[#7e8b83]">
                                    {leg.player_in.buying_price_str}
                                  </span>
                                  {hasJointNote && (
                                    <span className="rounded-[3px] bg-[#241e11] px-1 py-0.5 font-mono text-[9px] font-bold text-[#ebc274]">
                                      {isFundingLeg ? 'Funds' : 'Joint'}
                                    </span>
                                  )}
                                </div>

                                <span
                                  className={cn(
                                    'shrink-0 font-mono text-[11px] font-bold tabular-nums',
                                    leg.horizon_xp_delta >= 0 ? 'text-[#3fd697]' : 'text-[#ebc274]',
                                  )}
                                >
                                  {formatSignedXp(leg.horizon_xp_delta)}
                                </span>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </div>

                    {/* 4-Column Compact Metrics Bar */}
                    <dl className="mt-2.5 grid grid-cols-4 gap-2 border-t border-[#f2efe9]/[0.08] pt-2 tabular-nums">
                      <div>
                        <dt className="font-body text-[10.5px] font-medium text-[#8a978f]">
                          Net gain
                        </dt>
                        <dd
                          className={cn(
                            'mt-0.5 font-display text-[15px] font-bold',
                            inspectedPlan.net_xp_gain > 0
                              ? 'text-[#3fd697]'
                              : inspectedPlan.net_xp_gain < 0
                                ? 'text-[#f39aa4]'
                                : 'text-[#f2efe9]',
                          )}
                        >
                          {formatSignedXp(inspectedPlan.net_xp_gain)}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-body text-[10.5px] font-medium text-[#8a978f]">Hit</dt>
                        <dd
                          className={cn(
                            'mt-0.5 font-body text-[13.5px] font-extrabold',
                            inspectedPlan.transfer_hit_cost_pts > 0
                              ? 'text-[#f39aa4]'
                              : 'text-[#d2ddd6]',
                          )}
                        >
                          {inspectedPlan.transfer_hit_cost_pts > 0
                            ? `-${inspectedPlan.transfer_hit_cost_pts} pts`
                            : '0 pts'}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-body text-[10.5px] font-medium text-[#8a978f]">
                          Bank
                        </dt>
                        <dd className="mt-0.5 font-body text-[13.5px] font-extrabold text-[#f2efe9]">
                          {inspectedPlan.resulting_bank_str}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-body text-[10.5px] font-medium text-[#8a978f]">
                          Next GW
                        </dt>
                        <dd className="mt-0.5 font-body text-[13.5px] font-extrabold text-[#f2efe9]">
                          {inspectedPlan.free_transfers_next_gw} FT
                        </dd>
                      </div>
                    </dl>

                    {/* Single Concise Rationale Line */}
                    {conciseRationale && (
                      <p className="mt-2 line-clamp-2 font-body text-[12px] leading-snug text-[#b3bfb7]">
                        {conciseRationale}
                      </p>
                    )}

                    {/* Action Bar: Primary Apply CTA + Progressive-Disclosure Breakdown Drawer Trigger */}
                    <div className="mt-2.5 flex items-center gap-2 border-t border-[#f2efe9]/[0.08] pt-2.5">
                      {isRollPlan ? (
                        <div className="flex flex-1 items-center gap-1.5 font-body text-[12px] text-[#9aa79f]">
                          <ShieldCheck
                            className="h-3.5 w-3.5 shrink-0 text-[#dfa946]"
                            aria-hidden="true"
                          />
                          <span>No draft transfers needed</span>
                        </div>
                      ) : isOfficialSnapshotView ? (
                        <button
                          type="button"
                          onClick={() => onSwitchToEditableDraft?.()}
                          className="flex flex-1 items-center justify-center gap-1 rounded-[6px] border border-[#dfa946]/40 bg-[#251f11] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#ebc274] transition-colors hover:bg-[#312915] cursor-pointer"
                        >
                          <span>Switch to Draft to Apply</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={isApplyingPlan || !onApplyPlan}
                          onClick={() => onApplyPlan?.(inspectedPlan)}
                          className="flex flex-1 items-center justify-center gap-1.5 rounded-[6px] border border-[#29bf80]/50 bg-[#143527] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#e9fff5] transition-colors hover:bg-[#1a4634] disabled:opacity-50 cursor-pointer"
                        >
                          <Check className="h-3.5 w-3.5 shrink-0 text-[#3fd697]" aria-hidden="true" />
                          <span>
                            {isApplyingPlan
                              ? 'Applying…'
                              : `Apply ${inspectedPlan.num_transfers} Transfer${inspectedPlan.num_transfers > 1 ? 's' : ''} to Draft`}
                          </span>
                        </button>
                      )}

                      <button
                        type="button"
                        aria-haspopup="dialog"
                        aria-expanded={detailsOpen}
                        onClick={() => setDetailsOpen(true)}
                        className="inline-flex shrink-0 items-center gap-0.5 rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#18201b] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#dce3de] transition-colors hover:border-[#29bf80]/50 hover:text-[#f2efe9] cursor-pointer"
                      >
                        <span>Breakdown</span>
                        <ChevronRight className="h-3.5 w-3.5 text-[#8a978f]" aria-hidden="true" />
                      </button>
                    </div>

                    {applyPlanError && (
                      <p
                        role="alert"
                        className="mt-1.5 flex items-start gap-1 text-[11.5px] font-semibold text-[#f39aa4]"
                      >
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{applyPlanError}</span>
                      </p>
                    )}

                    {applyPlanSuccessMessage && !applyPlanError && (
                      <p className="mt-1.5 text-[11.5px] font-semibold text-[#3fd697]">
                        {applyPlanSuccessMessage}
                      </p>
                    )}
                  </div>

                  {/* Flat Strategy Comparison Table (no redundant nested box) */}
                  {alternativePlans.length > 0 && (
                    <div
                      data-testid="alternative-plans-table"
                      className="mt-3 border-t border-[#f2efe9]/[0.08] pt-2.5"
                    >
                      <div className="mb-1 flex items-center justify-between text-[11px]">
                        <span className="font-body font-bold text-[#9fb0a6]">
                          Compare strategies
                        </span>
                        <span className="font-body text-[#78857d]">Select to inspect</span>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full border-collapse text-[12px]">
                          <thead>
                            <tr className="border-b border-[#f2efe9]/[0.08] text-left font-body text-[10.5px] font-semibold text-[#86948c]">
                              <th className="py-1 pr-2">Strategy</th>
                              <th className="px-1.5 py-1 text-center">TF</th>
                              <th className="px-1.5 py-1 text-right">Hit</th>
                              <th className="px-1.5 py-1 text-right">Net xP</th>
                              <th className="py-1 pl-1.5 text-right">Next</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#f2efe9]/[0.05] font-body tabular-nums">
                            {alternativePlans.map((plan) => {
                              const isSelected = plan.plan_id === inspectedPlan.plan_id;
                              return (
                                <tr
                                  key={plan.plan_id}
                                  onClick={() => setSelectedPlanId(plan.plan_id)}
                                  role="button"
                                  tabIndex={0}
                                  aria-selected={isSelected}
                                  onKeyDown={(e) => {
                                    if (e.key === 'Enter' || e.key === ' ') {
                                      e.preventDefault();
                                      setSelectedPlanId(plan.plan_id);
                                    }
                                  }}
                                  className={cn(
                                    'transition-colors cursor-pointer',
                                    isSelected
                                      ? 'bg-[#142a20] text-[#f2efe9]'
                                      : 'hover:bg-[#141c17] text-[#c2cdc6]',
                                  )}
                                >
                                  <td className="py-1.5 pr-2 font-bold">
                                    <div className="flex items-center gap-1.5">
                                      <span className="truncate">{plan.strategy_label}</span>
                                      {plan.is_recommended && (
                                        <span className="shrink-0 rounded-[3px] bg-[#163628] px-1 py-0.5 font-mono text-[8.5px] font-bold uppercase text-[#3fd697]">
                                          Best
                                        </span>
                                      )}
                                    </div>
                                  </td>
                                  <td className="px-1.5 py-1.5 text-center font-mono text-[11px] font-bold text-[#d2ddd6]">
                                    {plan.num_transfers}
                                  </td>
                                  <td
                                    className={cn(
                                      'px-1.5 py-1.5 text-right font-mono text-[11px]',
                                      plan.transfer_hit_cost_pts > 0
                                        ? 'font-bold text-[#f39aa4]'
                                        : 'text-[#86948c]',
                                    )}
                                  >
                                    {plan.transfer_hit_cost_pts > 0
                                      ? `-${plan.transfer_hit_cost_pts}`
                                      : '0'}
                                  </td>
                                  <td
                                    className={cn(
                                      'px-1.5 py-1.5 text-right font-extrabold',
                                      plan.net_xp_gain > 0
                                        ? 'text-[#3fd697]'
                                        : plan.net_xp_gain < 0
                                          ? 'text-[#f39aa4]'
                                          : 'text-[#b3beb7]',
                                    )}
                                  >
                                    {formatSignedXp(plan.net_xp_gain)}
                                  </td>
                                  <td className="py-1.5 pl-1.5 text-right font-mono text-[11px] text-[#9aa79f]">
                                    {plan.free_transfers_next_gw}FT
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
              </>
            )}
          </div>

          {/* Section 2: Compact Squad Valuation Ledger */}
          <div className="px-3.5 py-3">
            <SectionHeader
              title="Squad Valuation"
              icon={<Briefcase className="h-3.5 w-3.5 text-[#9aa79f]" aria-hidden="true" />}
              className="pb-2"
            />

            <dl className="mt-1 divide-y divide-[#f2efe9]/[0.06] text-[13px]">
              <div className="flex items-center justify-between gap-2 py-1.5">
                <dt className="font-medium text-[#9aa79f]">Source</dt>
                <dd
                  className={cn(
                    'text-right text-[12.5px] font-bold',
                    isOfficialSnapshotView
                      ? 'text-[#3fd697]'
                      : isStaleVsOfficial
                        ? 'text-[#f39aa4]'
                        : 'text-[#ebc274]',
                  )}
                >
                  {squadSourceText}
                </dd>
              </div>

              <div className="flex items-center justify-between gap-2 py-1.5">
                <dt className="inline-flex items-center gap-1.5 font-medium text-[#9aa79f]">
                  <span>Selling Value</span>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        aria-label="About Liquid Selling Value"
                        className="text-[#7e8b83] hover:text-[#f2efe9] cursor-pointer"
                      >
                        <Info className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent>
                      Liquid funds if all 15 players were sold today under FPL&apos;s 50% profit
                      rule.
                    </TooltipContent>
                  </Tooltip>
                </dt>
                <dd className="fpl-display-metric text-[15px] font-bold text-[#f2efe9]">
                  {sellingValue}
                </dd>
              </div>

              <div className="flex items-center justify-between gap-2 py-1.5">
                <dt className="font-medium text-[#9aa79f]">Market · Last Deadline</dt>
                <dd className="font-body text-[13.5px] font-bold text-[#d2ddd6] tabular-nums">
                  {marketValue}{' '}
                  <span className="font-medium text-[#7e8b83]">· {lastDeadlineValue}</span>
                </dd>
              </div>
            </dl>
          </div>
        </div>
      </aside>

      {/* Portal-Mounted Accessible Breakdown Drawer — zero layout shift when opened */}
      <TransferPlanDetailsDrawer
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        plan={inspectedPlan}
        isRecommended={isInspectingRecommended}
        recGw={recGw}
        horizonRange={horizonRange}
        conviction={conviction}
        convictionLabel={convictionLabel}
        reasons={reasons}
        whyFewerOrRoll={whyFewerOrRoll}
        flexValuation={flexValuation}
        solverSummary={solverSummary}
        isOfficialSnapshotView={isOfficialSnapshotView}
        isApplyingPlan={isApplyingPlan}
        applyPlanError={applyPlanError}
        applyPlanSuccessMessage={applyPlanSuccessMessage}
        onApplyPlan={onApplyPlan}
        onSwitchToEditableDraft={onSwitchToEditableDraft}
      />
    </>
  );
}
