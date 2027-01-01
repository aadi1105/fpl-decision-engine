import * as React from 'react';
import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Cpu,
  Crown,
  Layers,
  MinusCircle,
  PlusCircle,
  Sparkles,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';
import { PlayerProfileView } from '@/features/my-team/components/player-dialog/PlayerProfileView';
import { usePlayerDetailQuery } from '@/features/my-team/hooks/useMyTeamQueries';
import type { DemoModeContext } from '@/features/my-team/utils/myTeamSelectors';
import { cn } from '@/lib/cn';
import { resolveClubKitAsset } from '@/lib/kits';
import {
  resolvePlayerXpStrengthPct,
  resolvePlayerXpTier,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer } from '@/types/domain';
import { useWhyNotTraceQuery } from '../hooks/useOptimizerQueries';
import {
  getModeMetadata,
  type DiagnosticsRow,
  type ModeComparisonResponse,
  type OptimizationMode,
} from '../types';

export type OptimizerInspectedPlayer = SquadPlayer | DiagnosticsRow;

export interface OptimizerPlayerInsightDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly player: OptimizerInspectedPlayer | null;
  readonly mode: OptimizationMode;
  readonly isInOptimalSquad?: boolean;
  readonly demo: DemoModeContext;
}

export function OptimizerPlayerInsightDialog({
  open,
  onOpenChange,
  player,
  mode,
  isInOptimalSquad,
  demo,
}: OptimizerPlayerInsightDialogProps) {
  const [activeTab, setActiveTab] = React.useState<'trace' | 'profile'>('trace');
  const [loadCounterfactual, setLoadCounterfactual] = React.useState(false);

  const playerId = player
    ? Number(player.id ?? ('player_id' in player ? player.player_id : 0) ?? 0)
    : null;

  React.useEffect(() => {
    if (open) {
      setActiveTab('trace');
      setLoadCounterfactual(false);
    }
  }, [open, playerId]);

  const detailQuery = usePlayerDetailQuery(activeTab === 'profile' ? playerId : null);
  const whyNotQuery = useWhyNotTraceQuery(playerId, mode, open && loadCounterfactual);

  if (!player) return null;

  const modeMeta = getModeMetadata(mode);
  const pos = String(
    player.position ?? ('element_type' in player ? player.element_type : '') ?? '',
  );
  const kit = resolveClubKitAsset(player, pos === 'GKP');
  const priceStr =
    player.price_str ??
    ('now_cost_str' in player && player.now_cost_str
      ? player.now_cost_str
      : player.now_cost
        ? `£${(player.now_cost / 10).toFixed(1)}m`
        : '');

  const gwXpRaw =
    player.gw0_xp ??
    ('gw_xp' in player ? player.gw_xp : undefined) ??
    player.total_xp ??
    0;
  const gwXpNum = Number(gwXpRaw);
  const weightedXpNum = Number(player.weighted_xp ?? player.total_xp ?? 0);
  const xminsRaw = player.xMins ?? player.expected_minutes_ml ?? null;
  const xminsNum = xminsRaw !== null && Number.isFinite(Number(xminsRaw)) ? Number(xminsRaw) : 0;
  const oppText = String(
    player.opponent ??
      ('fixture_display' in player ? player.fixture_display : null) ??
      'N/A',
  );

  const xpTier = resolvePlayerXpTier(gwXpNum);
  const xpStrengthPct = resolvePlayerXpStrengthPct(gwXpNum);

  const cf = whyNotQuery.data?.counterfactual_analysis;
  const fullTrace = whyNotQuery.data?.full_trace;
  const squadChanges = cf?.squad_changes;

  const resolvedSelectedFlag =
    whyNotQuery.data?.is_selected_in_optimal_squad ?? isInOptimalSquad;

  const traceContributions = fullTrace
    ? [
        { label: 'Minutes', val: Number(fullTrace.minutes_contribution_xp ?? 0), tone: 'bg-[#7d9f8e]' },
        { label: 'Attacking', val: Number(fullTrace.attacking_contribution_xp ?? 0), tone: 'bg-[#29bf80]' },
        { label: 'Defensive', val: Number(fullTrace.defensive_contribution_xp ?? 0), tone: 'bg-[#dfa946]' },
        { label: 'DefCon', val: Number(fullTrace.defcon_contribution_xp ?? 0), tone: 'bg-[#94a39c]' },
      ].filter((c) => Number.isFinite(c.val) && c.val > 0)
    : [];
  const maxContrib = Math.max(1, ...traceContributions.map((c) => c.val));
  const partialCoreSum = traceContributions.reduce((acc, item) => acc + item.val, 0);
  const calibratedTotalXp =
    fullTrace?.v2_calibrated_xp !== null && fullTrace?.v2_calibrated_xp !== undefined
      ? Number(fullTrace.v2_calibrated_xp)
      : null;
  const calibrationResidual =
    calibratedTotalXp !== null ? calibratedTotalXp - partialCoreSum : null;

  const objectiveDelta =
    cf?.objective_delta !== null && cf?.objective_delta !== undefined
      ? Number(cf.objective_delta)
      : cf?.xp_delta !== null && cf?.xp_delta !== undefined
        ? Number(cf.xp_delta)
        : null;

  const isForbidAction =
    String(cf?.action ?? '').toLowerCase() === 'forbid' ||
    Boolean(whyNotQuery.data?.is_selected_in_optimal_squad);

  const starterSwapsOut = squadChanges?.starter_swaps_out ?? [];
  const starterSwapsIn = squadChanges?.starter_swaps_in ?? [];
  const starterOutSet = new Set(starterSwapsOut.map((p) => p.web_name));
  const starterInSet = new Set(starterSwapsIn.map((p) => p.web_name));
  const fullOutList = squadChanges?.removed_players ?? [];
  const fullInList = squadChanges?.added_players ?? [];

  const plainEnglishSummary = (() => {
    if (!whyNotQuery.data || !cf) return null;
    if (cf.feasible === false) {
      return (
        cf.infeasible_reason ??
        `No legal 15-player squad satisfies all FPL constraints under this counterfactual test.`
      );
    }
    if (
      cf.baseline_objective === null ||
      cf.baseline_objective === undefined ||
      cf.counterfactual_objective === null ||
      cf.counterfactual_objective === undefined ||
      objectiveDelta === null
    ) {
      return null;
    }

    const absDelta = Math.abs(objectiveDelta).toFixed(2);
    const direction = objectiveDelta < 0 ? 'less' : objectiveDelta > 0 ? 'more' : 'the same';
    const lead = isForbidAction
      ? objectiveDelta === 0
        ? `Without ${player.web_name}, an alternative 15-player squad achieves the same objective score (${Number(cf.counterfactual_objective).toFixed(2)} xP).`
        : `Without ${player.web_name}, the best alternative squad scores ${absDelta} xP ${direction} (${Number(cf.counterfactual_objective).toFixed(2)} vs ${Number(cf.baseline_objective).toFixed(2)} xP).`
      : objectiveDelta === 0
        ? `Forcing ${player.web_name} into the squad achieves the same objective score (${Number(cf.counterfactual_objective).toFixed(2)} xP).`
        : `Forcing ${player.web_name} into the squad results in a squad scoring ${absDelta} xP ${direction} (${Number(cf.counterfactual_objective).toFixed(2)} vs ${Number(cf.baseline_objective).toFixed(2)} xP).`;

    const xiOutNames = starterSwapsOut.map((p) => p.web_name);
    const xiInNames = starterSwapsIn.map((p) => p.web_name);
    const hasBenchAdj =
      fullOutList.length > xiOutNames.length || fullInList.length > xiInNames.length;

    let swapClause = '';
    if (xiOutNames.length > 0 && xiInNames.length > 0) {
      swapClause = ` The optimiser replaces ${xiOutNames.join(', ')} with ${xiInNames.join(', ')} in the Starting XI`;
      if (hasBenchAdj) {
        swapClause += ' and restructures the bench to satisfy budget and club limits.';
      } else {
        swapClause += '.';
      }
    } else if (fullOutList.length > 0 && fullInList.length > 0) {
      swapClause = ` The optimiser restructures ${fullOutList.length} squad slot${fullOutList.length === 1 ? '' : 's'} to satisfy budget and club limits.`;
    }

    return `${lead}${swapClause}`;
  })();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(95vw,680px)] border-t-[#29bf80]">
        {/* Cohesive Terrace Industrial Player Identity Header */}
        <DialogHeader className="pb-4">
          <div className="flex items-center gap-4">
            <div
              className={cn(
                'relative flex h-[74px] w-[74px] shrink-0 items-center justify-center rounded-[8px] border bg-[#0e1310] p-2',
                resolvedSelectedFlag
                  ? 'border-[#29bf80]/45 bg-[radial-gradient(circle_at_50%_38%,rgba(41,191,128,0.14),transparent_72%),linear-gradient(180deg,#151f1a_0%,#0e1310_100%)]'
                  : 'border-[#f2efe9]/[0.12] bg-[#0e1310]',
              )}
            >
              {pos && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute left-1.5 top-1 font-mono text-[8.5px] font-bold tracking-[0.08em] text-[#f2efe9]/38"
                >
                  {pos}
                </span>
              )}
              <img
                src={kit.src}
                alt={kit.alt}
                className="h-full w-full object-contain drop-shadow-[0_5px_9px_rgba(0,0,0,0.58)]"
              />
            </div>

            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[11px] font-bold tracking-[0.06em] text-[#9aa79f]">
                  <span className="uppercase">
                    {[pos, player.team_name].filter(Boolean).join(' · ')}
                  </span>
                  {priceStr ? ` · ${priceStr}` : ''}
                </span>
                {resolvedSelectedFlag !== undefined && (
                  <Badge
                    tone={resolvedSelectedFlag ? 'emerald' : 'amber'}
                    className="fpl-chamfer-sm rounded-none px-2 py-0.5 text-[10px]"
                  >
                    {resolvedSelectedFlag ? 'In Optimal 15' : 'Outside Optimal 15'}
                  </Badge>
                )}
              </div>
              <DialogTitle className="truncate text-[24px] leading-[1.08] tracking-[0.01em]">
                {player.web_name}
              </DialogTitle>
              <DialogDescription className="text-[12.5px] text-[#9eb0a5]">
                MILP Inspector · {modeMeta.shortLabel} ({modeMeta.horizonPill})
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as 'trace' | 'profile')}
          className="mt-3.5"
        >
          <TabsList className="w-full">
            <TabsTrigger value="trace" className="flex-1">
              <Cpu className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
              <span>Optimization Trace</span>
            </TabsTrigger>
            <TabsTrigger value="profile" className="flex-1">
              <BarChart3 className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
              <span>Full Profile &amp; Fixtures</span>
            </TabsTrigger>
          </TabsList>

          <TabsContent value="trace" className="mt-4 space-y-4">
            {/* 2x2 Matchday Projection Plate */}
            <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#f2efe9]/[0.07] tabular-nums">
              <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                  GW Expected Points
                </dt>
                <div>
                  <dd className="font-display text-[22px] font-bold leading-none text-[#3fd697]">
                    {gwXpNum.toFixed(2)} pts
                  </dd>
                  {xpStrengthPct !== null && xpTier !== null && (
                    <span className="pitch-xp-bar-track mt-2" aria-hidden="true">
                      <span
                        className={cn('pitch-xp-bar-fill', `is-tier-${xpTier}`)}
                        style={{ width: `${xpStrengthPct}%` }}
                      />
                    </span>
                  )}
                </div>
              </div>

              <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                  Horizon Weighted xP
                </dt>
                <dd className="font-display text-[22px] font-bold leading-none text-[#f2efe9]">
                  {weightedXpNum.toFixed(2)} pts
                </dd>
              </div>

              <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                  Opponent / Fixture
                </dt>
                <dd className="font-body text-[15px] font-extrabold text-[#f2efe9]">{oppText}</dd>
              </div>

              <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                  Expected Minutes (xMins)
                </dt>
                <dd className="font-display text-[19px] font-bold leading-none text-[#f2efe9]">
                  {xminsNum > 0 ? `${Math.round(xminsNum)} mins` : '—'}
                </dd>
              </div>
            </dl>

            {/* Balanced Squad Multi-GW Role & Start/Bench Schedule (when available) */}
            {Array.isArray((player as Record<string, unknown>).gw_schedule) &&
              ((player as Record<string, unknown>).gw_schedule as Array<{
                gw: number;
                status: string;
                gw_xp: number;
                fixture_display: string;
              }>).length > 0 && (
                <div
                  data-testid="player-horizon-schedule"
                  className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3"
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
                      Balanced Squad Horizon Schedule
                    </span>
                    <span className="font-mono text-[10px] font-bold uppercase text-[#9aa79f]">
                      {String((player as Record<string, unknown>).horizon_role ?? '').replace(/_/g, ' ')}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                    {(
                      (player as Record<string, unknown>).gw_schedule as Array<{
                        gw: number;
                        status: string;
                        gw_xp: number;
                        fixture_display: string;
                      }>
                    ).map((slot) => (
                      <div
                        key={slot.gw}
                        className={cn(
                          'rounded-[5px] border px-2 py-1.5 text-[11px] tabular-nums',
                          slot.status === 'XI'
                            ? 'border-[#29bf80]/40 bg-[#10261d] text-[#e8fff4]'
                            : 'border-[#f2efe9]/[0.08] bg-[#131715] text-[#9aa79f]',
                        )}
                      >
                        <div className="flex items-center justify-between font-mono text-[9.5px] font-bold">
                          <span>GW{slot.gw}</span>
                          <span className={slot.status === 'XI' ? 'text-[#3fd697]' : 'text-[#86948c]'}>
                            {slot.status}
                          </span>
                        </div>
                        <div className="mt-0.5 truncate text-[10.5px]">{slot.fixture_display}</div>
                        <div className="font-mono text-[11px] font-bold text-[#f2efe9]">
                          {slot.gw_xp.toFixed(2)} xP
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

            {/* On-Demand Counterfactual / Why-Not Solver Audit */}
            <div className="overflow-hidden rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#f2efe9]/[0.08] bg-[#131916] px-3.5 py-2.5">
                <span className="inline-flex items-center gap-1.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#ebc274]">
                  <Sparkles className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                  <span>Counterfactual Solver Audit</span>
                </span>
                {!loadCounterfactual && (
                  <Button
                    size="sm"
                    variant="warning"
                    className="fpl-chamfer-sm rounded-none border-[#dfa946] bg-[#dfa946] pr-3 font-extrabold text-[#090c0a] hover:bg-[#ebc274]"
                    onClick={() => setLoadCounterfactual(true)}
                  >
                    Run Why / Why-Not Trace
                  </Button>
                )}
              </div>

              <div className="p-3.5">
                {!loadCounterfactual ? (
                  <p className="font-body text-[13px] leading-relaxed text-[#a6b3ab]">
                    Re-solves the MILP with{' '}
                    <strong className="text-[#f2efe9]">{player.web_name}</strong> forced in or
                    forbidden to quantify exact objective cost, forced squad swaps, and captaincy
                    impact.
                  </p>
                ) : whyNotQuery.isPending ? (
                  <LoadingState compact label="Running counterfactual MILP re-optimization…" />
                ) : whyNotQuery.isError ? (
                  <ErrorState
                    compact
                    title="Counterfactual trace unavailable"
                    message={
                      whyNotQuery.error instanceof Error
                        ? whyNotQuery.error.message
                        : 'Could not run counterfactual audit.'
                    }
                    onRetry={() => void whyNotQuery.refetch()}
                  />
                ) : whyNotQuery.data ? (
                  <div className="space-y-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Badge
                        tone={whyNotQuery.data.is_selected_in_optimal_squad ? 'emerald' : 'amber'}
                        className="fpl-chamfer-sm rounded-none pr-3"
                      >
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        {whyNotQuery.data.is_selected_in_optimal_squad
                          ? 'Selected in Theoretical Optimal 15'
                          : 'Excluded from Theoretical Optimal 15'}
                      </Badge>

                      {cf?.action && (
                        <span className="font-mono text-[10px] font-bold uppercase tracking-[0.07em] text-[#8a978f]">
                          Test: {String(cf.action).toUpperCase()} {player.web_name}
                        </span>
                      )}
                    </div>

                    {/* Grounded Objective Delta Strip with Explicit Definitions */}
                    {cf?.baseline_objective !== null &&
                      cf?.baseline_objective !== undefined &&
                      cf?.counterfactual_objective !== null &&
                      cf?.counterfactual_objective !== undefined && (
                        <div className="space-y-2">
                          <div className="grid grid-cols-1 gap-px overflow-hidden rounded-[6px] border border-[#f2efe9]/[0.09] bg-[#f2efe9]/[0.07] tabular-nums sm:grid-cols-3">
                            <div className="bg-[#131715] px-3 py-2.5">
                              <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
                                Baseline Objective
                              </div>
                              <div className="mt-0.5 font-display text-[20px] font-bold leading-tight text-[#f2efe9]">
                                {Number(cf.baseline_objective).toFixed(2)}
                              </div>
                              <div className="mt-0.5 font-body text-[11px] text-[#8a978f]">
                                Best squad with {player.web_name} available
                              </div>
                            </div>

                            <div className="bg-[#131715] px-3 py-2.5">
                              <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
                                Counterfactual
                              </div>
                              <div className="mt-0.5 font-display text-[20px] font-bold leading-tight text-[#d0dbd4]">
                                {Number(cf.counterfactual_objective).toFixed(2)}
                              </div>
                              <div className="mt-0.5 font-body text-[11px] text-[#8a978f]">
                                {isForbidAction
                                  ? `Best squad excluding ${player.web_name}`
                                  : `Best squad forcing ${player.web_name} in`}
                              </div>
                            </div>

                            <div className="bg-[#131715] px-3 py-2.5">
                              <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
                                Objective Delta
                              </div>
                              <div
                                className={cn(
                                  'mt-0.5 font-display text-[20px] font-bold leading-tight',
                                  objectiveDelta !== null && objectiveDelta < 0
                                    ? 'text-[#c96b70]'
                                    : 'text-[#3fd697]',
                                )}
                              >
                                {objectiveDelta !== null
                                  ? `${objectiveDelta >= 0 ? '+' : ''}${objectiveDelta.toFixed(2)} xP`
                                  : '—'}
                              </div>
                              <div className="mt-0.5 font-body text-[11px] text-[#8a978f]">
                                Two-squad outcome difference
                              </div>
                            </div>
                          </div>

                          {objectiveDelta !== null && (
                            <p className="font-body text-[11.5px] text-[#9aa79f]">
                              Note: The{' '}
                              <strong className="text-[#d2dcd6] tabular-nums">
                                {Math.abs(objectiveDelta).toFixed(2)} xP
                              </strong>{' '}
                              delta compares two complete re-optimised 15-player squads — not{' '}
                              {player.web_name}&apos;s individual projected score (
                              <span className="tabular-nums">{gwXpNum.toFixed(2)} xP</span>).
                            </p>
                          )}
                        </div>
                      )}

                    {/* Plain-English Manager Explanation (dynamically generated from returned data) */}
                    {plainEnglishSummary && (
                      <div className="rounded-[6px] border border-[#29bf80]/28 border-l-[3px] border-l-[#29bf80] bg-[#101c16] px-3.5 py-2.5 font-body text-[13.5px] font-medium leading-relaxed text-[#e6efe9]">
                        {plainEnglishSummary}
                      </div>
                    )}

                    {/* Starting XI Changes vs Full 15-Player Squad Changes */}
                    {(starterSwapsOut.length > 0 || starterSwapsIn.length > 0) && (
                      <div className="rounded-[6px] border border-[#dfa946]/30 bg-[#171610] p-3 space-y-2">
                        <div className="font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
                          Starting XI Changes
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[10px] font-bold uppercase text-[#e19094]">
                              XI Out:
                            </span>
                            {starterSwapsOut.map((p, idx) => (
                              <span
                                key={`xi-out-${p.id ?? p.web_name}-${idx}`}
                                className="rounded-[4px] border border-[#c96b70]/35 bg-[#1a1213] px-2 py-0.5 font-body font-bold text-[#f2efe9]"
                              >
                                {p.web_name}
                              </span>
                            ))}
                          </div>
                          <ArrowRight className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[10px] font-bold uppercase text-[#3fd697]">
                              XI In:
                            </span>
                            {starterSwapsIn.map((p, idx) => (
                              <span
                                key={`xi-in-${p.id ?? p.web_name}-${idx}`}
                                className="rounded-[4px] border border-[#29bf80]/35 bg-[#102018] px-2 py-0.5 font-body font-bold text-[#f2efe9]"
                              >
                                {p.web_name}
                              </span>
                            ))}
                          </div>
                        </div>
                      </div>
                    )}

                    {/* Full 15-Player Roster Changes (with XI vs Bench tags) */}
                    {(fullOutList.length > 0 || fullInList.length > 0) && (
                      <div className="space-y-1.5">
                        <div className="font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
                          Full 15-Player Roster Changes (XI + Bench Rebalancing)
                        </div>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          <div className="rounded-[6px] border border-[#c96b70]/30 bg-[#1a1213] p-2.5">
                            <div className="mb-1.5 inline-flex items-center gap-1 font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#e19094]">
                              <MinusCircle className="h-3 w-3" aria-hidden="true" />
                              <span>Leaving Squad ({fullOutList.length})</span>
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {fullOutList.map((p, idx) => {
                                const isXiSwap = starterOutSet.has(p.web_name);
                                return (
                                  <span
                                    key={`${p.id ?? p.web_name}-${idx}`}
                                    className="inline-flex items-center gap-1 rounded-[4px] border border-[#c96b70]/30 bg-[#0e1310] px-2 py-0.5 font-body text-[12px] font-bold text-[#f2efe9]"
                                  >
                                    <span>{p.web_name}</span>
                                    {p.price_str ? (
                                      <span className="font-mono text-[10px] text-[#9aa79f]">
                                        {p.price_str}
                                      </span>
                                    ) : null}
                                    {starterSwapsOut.length > 0 && (
                                      <span
                                        className={cn(
                                          'rounded-[3px] px-1 py-px font-mono text-[8.5px] uppercase',
                                          isXiSwap
                                            ? 'bg-[#dfa946]/20 text-[#ebc274]'
                                            : 'bg-[#f2efe9]/[0.07] text-[#8a978f]',
                                        )}
                                      >
                                        {isXiSwap ? 'XI' : 'Bench'}
                                      </span>
                                    )}
                                  </span>
                                );
                              })}
                            </div>
                          </div>

                          <div className="rounded-[6px] border border-[#29bf80]/30 bg-[#102018] p-2.5">
                            <div className="mb-1.5 inline-flex items-center gap-1 font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
                              <PlusCircle className="h-3 w-3" aria-hidden="true" />
                              <span>Entering Squad ({fullInList.length})</span>
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {fullInList.map((p, idx) => {
                                const isXiSwap = starterInSet.has(p.web_name);
                                return (
                                  <span
                                    key={`${p.id ?? p.web_name}-${idx}`}
                                    className="inline-flex items-center gap-1 rounded-[4px] border border-[#29bf80]/30 bg-[#0e1310] px-2 py-0.5 font-body text-[12px] font-bold text-[#f2efe9]"
                                  >
                                    <span>{p.web_name}</span>
                                    {p.price_str ? (
                                      <span className="font-mono text-[10px] text-[#9aa79f]">
                                        {p.price_str}
                                      </span>
                                    ) : null}
                                    {starterSwapsIn.length > 0 && (
                                      <span
                                        className={cn(
                                          'rounded-[3px] px-1 py-px font-mono text-[8.5px] uppercase',
                                          isXiSwap
                                            ? 'bg-[#29bf80]/20 text-[#3fd697]'
                                            : 'bg-[#f2efe9]/[0.07] text-[#8a978f]',
                                        )}
                                      >
                                        {isXiSwap ? 'XI' : 'Bench'}
                                      </span>
                                    )}
                                  </span>
                                );
                              })}
                            </div>
                          </div>
                        </div>
                      </div>
                    )}

                    {/* Captaincy Shift Indicator */}
                    {squadChanges?.captain_changed && (
                      <div className="flex flex-wrap items-center gap-2 rounded-[6px] border border-[#dfa946]/35 bg-[#191710] px-3 py-2 font-body text-[12.5px] font-semibold text-[#ebc274]">
                        <Crown className="h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
                        <span>Captaincy shifts:</span>
                        <strong className="text-[#f2efe9]">
                          {squadChanges.baseline_captain ?? '—'}
                        </strong>
                        <ArrowRight className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                        <strong className="text-[#ebc274]">
                          {squadChanges.counterfactual_captain ?? '—'}
                        </strong>
                      </div>
                    )}

                    {/* Raw Backend Solver Audit Detail */}
                    {(whyNotQuery.data.non_selection_reason || cf?.human_readable_explanation) && (
                      <p className="rounded-[6px] border border-[#f2efe9]/[0.07] bg-[#131715] px-3 py-2 font-body text-[12px] leading-relaxed text-[#a6b3ab]">
                        <span className="mr-1.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.07em] text-[#7e8b83]">
                          Solver Audit:
                        </span>
                        {whyNotQuery.data.non_selection_reason ?? cf?.human_readable_explanation}
                      </p>
                    )}

                    {/* Transparent Partial Component Breakdown + Calibration Reconciliation */}
                    {traceContributions.length > 0 && (
                      <div className="space-y-2 rounded-[6px] border border-[#f2efe9]/[0.08] bg-[#131715] p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
                          <span>Projection Component Trace (Partial Core)</span>
                          {calibratedTotalXp !== null && (
                            <span className="text-[#3fd697]">
                              Calibrated Total {calibratedTotalXp.toFixed(2)} xP
                            </span>
                          )}
                        </div>

                        <div className="space-y-1.5">
                          {traceContributions.map((item) => (
                            <div
                              key={item.label}
                              className="grid grid-cols-[78px_1fr_48px] items-center gap-2 text-[12px] tabular-nums"
                            >
                              <span className="font-mono text-[10px] font-bold text-[#a3b0a8]">
                                {item.label}
                              </span>
                              <span className="block h-[5px] w-full overflow-hidden rounded-[2px] bg-[#090c0a]">
                                <span
                                  className={cn('block h-full rounded-[2px]', item.tone)}
                                  style={{
                                    width: `${Math.min(100, Math.max(6, (item.val / maxContrib) * 100))}%`,
                                  }}
                                />
                              </span>
                              <span className="text-right font-body font-extrabold text-[#f2efe9]">
                                {item.val.toFixed(2)}
                              </span>
                            </div>
                          ))}
                        </div>

                        {calibratedTotalXp !== null && calibrationResidual !== null && (
                          <div className="space-y-1 border-t border-[#f2efe9]/[0.08] pt-2 text-[11.5px] tabular-nums">
                            <div className="flex items-center justify-between text-[#9aa79f]">
                              <span>4-Component Core Subtotal</span>
                              <span className="font-bold text-[#d0dbd4]">
                                {partialCoreSum.toFixed(2)} xP
                              </span>
                            </div>
                            <div className="flex items-center justify-between text-[#9aa79f]">
                              <span>Bonus, Cards, Saves &amp; Calibration Adj.</span>
                              <span className="font-bold text-[#ebc274]">
                                {calibrationResidual >= 0 ? '+' : ''}
                                {calibrationResidual.toFixed(2)} xP
                              </span>
                            </div>
                            <div className="flex items-center justify-between border-t border-[#f2efe9]/[0.07] pt-1 font-bold text-[#f2efe9]">
                              <span>Calibrated GW Projection</span>
                              <span className="font-display text-[13.5px] text-[#3fd697]">
                                {calibratedTotalXp.toFixed(2)} xP
                              </span>
                            </div>
                            <p className="pt-0.5 font-body text-[11px] leading-snug text-[#84928a]">
                              Core rows show raw minutes, attacking, clean-sheet and DefCon
                              estimates. The calibrated total also incorporates bonus, cards, saves
                              (GKP) and model calibration.
                            </p>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ) : null}
              </div>
            </div>
          </TabsContent>

          <TabsContent value="profile" className="mt-4">
            <PlayerProfileView
              detail={detailQuery.data}
              isLoading={detailQuery.isPending}
              isError={detailQuery.isError}
              errorMessage={
                detailQuery.error instanceof Error ? detailQuery.error.message : undefined
              }
              onRetry={() => void detailQuery.refetch()}
              isAnyDemo={demo.isAnyDemo}
              isPublicSnapshotDemo={demo.isPublicSnapshotDemo}
            />
          </TabsContent>
        </Tabs>

        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary" size="sm">
              Close
            </Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export interface ModeComparisonDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly activeMode?: OptimizationMode;
  readonly data?: ModeComparisonResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
}

export function ModeComparisonDialog({
  open,
  onOpenChange,
  activeMode,
  data,
  isLoading,
  isError,
  errorMessage,
  onRetry,
}: ModeComparisonDialogProps) {
  const rows = data?.comparison ?? [];
  const maxTotalGwXp = Math.max(1, ...rows.map((r) => r.total_current_gw_xp));
  const maxWeightedXp = Math.max(1, ...rows.map((r) => r.weighted_horizon_xp));

  const baselineRow = rows.find((r) => r.mode === activeMode) ?? rows[0];
  const baselineStarterSet = new Set(baselineRow?.starting_11_names ?? []);

  const formatShortStrategyName = (rawMode: string): string => {
    if (rawMode === 'CURRENT_GW_ONLY') return 'Next GW (1-GW)';
    if (rawMode === 'CURRENT_GW_PLUS_3') return 'Medium Term (4-GW)';
    if (rawMode === 'LONG_TERM') return 'Long Term (7-GW)';
    if (rawMode === 'STRONG_XI_DUMP_BENCH') return 'Strong XI / Budget Bench';
    if (rawMode === 'BALANCED_BENCH') return 'Balanced Squad / Cover';
    if (rawMode === 'MAXIMUM_SQUAD') return 'Maximum Squad Ceiling';
    return rawMode
      .split('_')
      .map((part) => part.charAt(0) + part.slice(1).toLowerCase())
      .join(' ');
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(95vw,840px)] border-t-[#dfa946]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Layers className="h-5 w-5 text-[#dfa946]" aria-hidden="true" />
            <span>Multi-Mode Horizon Comparison</span>
          </DialogTitle>
          <DialogDescription>
            Side-by-side comparison evaluating optimization strategies against the exact same
            frozen projection snapshot.
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4">
          {isLoading ? (
            <LoadingState
              label="Comparing optimization modes…"
              detail="Solving strategies on the same frozen projection snapshot."
            />
          ) : isError || !data ? (
            <ErrorState
              title="Mode comparison unavailable"
              message={errorMessage ?? 'Could not compare optimization modes.'}
              onRetry={onRetry}
            />
          ) : (
            <div className="space-y-4">
              {/* Visual Comparative Output Bars */}
              <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
                  <span>Strategy Outcome Comparison</span>
                  <div className="flex items-center gap-3">
                    <span className="inline-flex items-center gap-1.5 text-[#3fd697]">
                      <span className="h-[5px] w-3 rounded-[1px] bg-[#29bf80]" aria-hidden="true" />
                      Total GW xP
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-[#ebc274]">
                      <span className="h-[5px] w-3 rounded-[1px] bg-[#dfa946]" aria-hidden="true" />
                      Weighted xP
                    </span>
                  </div>
                </div>

                <div className="space-y-2.5 tabular-nums">
                  {rows.map((row) => {
                    const isBestGw = row.total_current_gw_xp === maxTotalGwXp;
                    const isBestWeighted = row.weighted_horizon_xp === maxWeightedXp;
                    const isCurrent = row.mode === activeMode;
                    return (
                      <div key={`bar-${row.mode}`} className="space-y-1">
                        <div className="flex items-center justify-between gap-2 text-[12px]">
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="truncate font-body font-extrabold text-[#f2efe9]">
                              {formatShortStrategyName(row.mode)}
                            </span>
                            {isCurrent && (
                              <Badge tone="amber" className="py-0 text-[9.5px]">
                                Active
                              </Badge>
                            )}
                          </div>
                          <div className="flex items-center gap-3 font-mono text-[11px] font-bold">
                            <span className={isBestGw ? 'text-[#3fd697]' : 'text-[#b3beb7]'}>
                              GW {row.total_current_gw_xp.toFixed(2)}
                            </span>
                            <span className={isBestWeighted ? 'text-[#ebc274]' : 'text-[#9aa79f]'}>
                              Wtd {row.weighted_horizon_xp.toFixed(2)}
                            </span>
                          </div>
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <div className="h-[5px] overflow-hidden rounded-[2px] bg-[#17201b]">
                            <div
                              className="h-full rounded-[2px] bg-[#29bf80]"
                              style={{
                                width: `${Math.max(10, (row.total_current_gw_xp / maxTotalGwXp) * 100)}%`,
                              }}
                            />
                          </div>
                          <div className="h-[5px] overflow-hidden rounded-[2px] bg-[#17201b]">
                            <div
                              className="h-full rounded-[2px] bg-[#dfa946]"
                              style={{
                                width: `${Math.max(10, (row.weighted_horizon_xp / maxWeightedXp) * 100)}%`,
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Detailed Strategy Ledger Table */}
              <div className="overflow-x-auto rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310]">
                <table className="w-full min-w-[640px] border-collapse text-left text-[12.5px] tabular-nums">
                  <thead>
                    <tr className="border-b border-[#f2efe9]/[0.1] bg-[#141b17] font-mono text-[10px] font-bold uppercase tracking-[0.07em] text-[#8f9d95]">
                      <th className="px-3 py-2.5">Mode</th>
                      <th className="px-3 py-2.5">Cost / Bank</th>
                      <th className="px-3 py-2.5 text-right">GW XI xP</th>
                      <th className="px-3 py-2.5 text-right">Total GW xP</th>
                      <th className="px-3 py-2.5 text-right">Weighted xP</th>
                      <th className="px-3 py-2.5">Captain</th>
                      <th className="px-3 py-2.5 text-right">Runtime</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#f2efe9]/[0.06]">
                    {rows.map((row) => {
                      const isBestGw = row.total_current_gw_xp === maxTotalGwXp;
                      const isBestWeighted = row.weighted_horizon_xp === maxWeightedXp;
                      const diffPlayers =
                        baselineStarterSet.size > 0 && row.mode !== baselineRow?.mode
                          ? row.starting_11_names.filter((n) => !baselineStarterSet.has(n))
                          : [];

                      return (
                        <tr
                          key={row.mode}
                          className={cn(row.mode === activeMode && 'bg-[#dfa946]/[0.06]')}
                        >
                          <td className="px-3 py-2.5">
                            <div className="font-body font-extrabold text-[#f2efe9]">
                              {row.mode.replace(/_/g, ' ')}
                            </div>
                            {diffPlayers.length > 0 && (
                              <div className="mt-0.5 font-mono text-[10px] text-[#9aa79f]">
                                +{diffPlayers.join(', ')}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2.5 text-[#c5d0c9]">
                            {row.total_cost_str}{' '}
                            <span className="text-[#7e8b83]">({row.bank_str})</span>
                          </td>
                          <td className="px-3 py-2.5 text-right font-bold text-[#d0dbd4]">
                            {row.current_gw_starting_xi_xp.toFixed(2)}
                          </td>
                          <td
                            className={cn(
                              'px-3 py-2.5 text-right font-display text-[14px] font-bold',
                              isBestGw ? 'text-[#3fd697]' : 'text-[#e2e7e3]',
                            )}
                          >
                            {row.total_current_gw_xp.toFixed(2)}
                          </td>
                          <td
                            className={cn(
                              'px-3 py-2.5 text-right font-display text-[14px] font-bold',
                              isBestWeighted ? 'text-[#ebc274]' : 'text-[#c5d0c9]',
                            )}
                          >
                            {row.weighted_horizon_xp.toFixed(2)}
                          </td>
                          <td className="px-3 py-2.5 font-bold text-[#f2efe9]">
                            {row.captain_name}
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono text-[11px] text-[#8a978f]">
                            {row.solver_runtime_seconds.toFixed(2)}s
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

        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary" size="sm">
              Close
            </Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
