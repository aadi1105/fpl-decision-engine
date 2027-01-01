import * as React from 'react';
import {
  AlertTriangle,
  ArrowRightLeft,
  CheckCircle2,
  Clock,
  Lightbulb,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { PlayerCard } from '@/components/squad/PlayerCard';
import { Badge } from '@/components/ui/Badge';
import { LoadingState } from '@/components/ui/StateFeedback';
import {
  groupStartersByPosition,
  resolvePlayerId,
  resolvePlayerPos,
} from '@/features/my-team/utils/myTeamSelectors';
import { cn } from '@/lib/cn';
import {
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
  resolveSquadXpScaleCeiling,
} from '@/lib/squad/playerCardSemantics';
import type { PositionCode, SquadPlayer } from '@/types/domain';
import type { OptimizationResultPayload } from '../types';

const PITCH_ROWS: readonly { readonly pos: PositionCode; readonly zoneLabel: string }[] = [
  { pos: 'GKP', zoneLabel: 'GK' },
  { pos: 'DEF', zoneLabel: 'DEF' },
  { pos: 'MID', zoneLabel: 'MID' },
  { pos: 'FWD', zoneLabel: 'FWD' },
];

export interface OptimalSquadPitchPanelProps {
  readonly result?: OptimizationResultPayload | null;
  readonly isRunning: boolean;
  readonly isStale: boolean;
  readonly nextActionableGw: number | null;
  readonly draftPlayerIds?: ReadonlySet<number> | null;
  readonly onSelectPlayer: (player: SquadPlayer) => void;
}

export function OptimalSquadPitchPanel({
  result,
  isRunning,
  isStale,
  nextActionableGw,
  draftPlayerIds,
  onSelectPlayer,
}: OptimalSquadPitchPanelProps) {
  const starters = result?.starting_11 ?? [];
  const bench = result?.bench ?? [];
  const all15 = [...starters, ...bench];
  const groupedStarters = groupStartersByPosition(starters);
  const targetGw = result?.current_gw ?? nextActionableGw;

  const xpScaleCeiling = resolveSquadXpScaleCeiling(all15);
  const hasProjectedXpBars = all15.some(
    (p) => resolvePitchCardFixtureMeta(p).cardState !== 'finished' && resolvePlayerXp(p) !== null,
  );

  const rawSolverStatus = String(
    result?.solver_status ?? (result?.is_optimal === false ? 'FEASIBLE' : 'OPTIMAL'),
  ).toUpperCase();
  const isOptimalProven = result
    ? rawSolverStatus === 'OPTIMAL' && result.is_optimal !== false
    : false;

  const explanations = (result?.explanations ?? []).filter(Boolean);
  const anomalies = (result?.anomalies ?? []).filter(Boolean);
  const horizonWeights = result?.horizon_weights ?? [];

  const newVsDraftNames =
    draftPlayerIds && draftPlayerIds.size > 0 && starters.length > 0
      ? all15.filter((p) => !draftPlayerIds.has(resolvePlayerId(p))).map((p) => p.web_name)
      : [];

  const balancedPlan = result?.balanced_squad_plan ?? null;
  const weeklyPlans = balancedPlan?.weekly_plans ?? [];
  const [selectedPlanGw, setSelectedPlanGw] = React.useState<number | null>(null);
  React.useEffect(() => {
    setSelectedPlanGw(weeklyPlans[0]?.gw ?? null);
  }, [result?.current_gw, result?.optimization_mode, weeklyPlans.length]);
  const activeWeeklyPlan =
    weeklyPlans.find((wp) => wp.gw === selectedPlanGw) ?? weeklyPlans[0] ?? null;

  let outfieldSubIdx = 0;

  return (
    <section
      data-slot="optimal-squad-pitch-panel"
      className={cn(
        'fpl-panel overflow-hidden rounded-[10px]',
        isStale
          ? 'border-t-2 border-t-[#dfa946]'
          : isOptimalProven
            ? 'border-t-2 border-t-[#29bf80]'
            : 'border-t-2 border-t-[#f2efe9]/25',
      )}
    >
      {/* Squad Identity & Solver Provenance Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-3 sm:px-4">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h2 className="inline-flex items-baseline gap-2 font-display text-[20px] font-bold uppercase tracking-[0.025em] text-[#f2efe9]">
            <Sparkles className="h-4 w-4 shrink-0 self-center text-[#3fd697]" aria-hidden="true" />
            <span>Theoretical Optimal XI</span>
            {targetGw && (
              <span className="fpl-editorial-italic text-[18.5px] font-semibold normal-case tracking-normal text-[#3fd697]">
                · GW{targetGw}
              </span>
            )}
          </h2>
          <span
            className="font-mono text-[10.5px] font-bold uppercase tracking-[0.07em] text-[#8a978f]"
            title="Solved fresh within the selected squad budget without transfer constraints"
          >
            // Unconstrained MILP
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!result ? (
            <Badge tone="neutral">{isRunning ? 'SOLVING…' : 'READY TO SOLVE'}</Badge>
          ) : isStale ? (
            <Badge tone="amber" className="fpl-chamfer-sm rounded-none pr-3">
              STALE · CONFIG CHANGED
            </Badge>
          ) : isOptimalProven ? (
            <Badge
              tone="emerald"
              className="fpl-chamfer-sm rounded-none pr-3"
              title={`Both MILP stages proven optimal (limit: ${result.time_limit_seconds ?? 15}s)`}
            >
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              OPTIMAL SOLUTION
            </Badge>
          ) : (
            <Badge
              tone="amber"
              className="fpl-chamfer-sm rounded-none pr-3"
              title={`Solver hit time limit (Stage 1: ${result.stage1_status ?? rawSolverStatus}, Stage 2: ${result.stage2_status ?? rawSolverStatus})`}
            >
              <Clock className="h-3 w-3" aria-hidden="true" />
              FEASIBLE (TIME-LIMITED · {result.time_limit_seconds ?? 15}s)
            </Badge>
          )}
        </div>
      </div>

      {/* Compact Constraint Verification Strip */}
      {result && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-y border-[#f2efe9]/[0.08] bg-[#0e1310] px-3.5 py-2 text-[12px] text-[#b3beb7] sm:px-4">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 tabular-nums">
            <span className="inline-flex items-center gap-1 font-mono text-[10.5px] font-bold uppercase tracking-[0.07em] text-[#3fd697]">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Constraints Verified
            </span>
            <span className="text-[#5d6c63]">·</span>
            <span>
              <strong className="text-[#f2efe9]">{result.squad_count ?? 15}/15</strong> players
            </span>
            <span className="text-[#5d6c63]">·</span>
            <span>Max 3/club</span>
            <span className="text-[#5d6c63]">·</span>
            <span>
              Spent <strong className="text-[#f2efe9]">{result.total_cost_str ?? '£0.0m'}</strong> /{' '}
              {result.total_budget ? `£${(result.total_budget / 10).toFixed(1)}m` : '£100.0m'}
            </span>
            <span className="text-[#5d6c63]">·</span>
            <span className="text-[#d0dbd4]">
              Mode:{' '}
              <strong className="text-[#f2efe9]">
                {String(result.optimization_mode ?? 'CURRENT_GW_PLUS_3').replace(/_/g, ' ')}
              </strong>
            </span>
          </div>

          {horizonWeights.length > 0 && (
            <span className="font-mono text-[10px] font-bold text-[#8a978f] tabular-nums">
              Weights [{horizonWeights.map((w) => Number(w).toFixed(2)).join(', ')}]
            </span>
          )}
        </div>
      )}

      {/* Floodlit Tactical Pitch Stage */}
      <div className="p-2 sm:p-3">
        {!result ? (
          <div className="fpl-pitch-surface flex min-h-[440px] items-center justify-center p-6 sm:min-h-[500px]">
            <div className="fpl-pitch-markings" aria-hidden="true">
              <div className="fpl-pitch-corner is-tl" />
              <div className="fpl-pitch-corner is-tr" />
              <div className="fpl-pitch-corner is-bl" />
              <div className="fpl-pitch-corner is-br" />
              <div className="fpl-pitch-box-top" />
              <div className="fpl-pitch-center-spot" />
              <div className="fpl-pitch-box-bottom" />
            </div>
            <div className="relative z-10 w-full max-w-md">
              <LoadingState
                label={isRunning ? 'Solving 15-player MILP squad…' : 'Preparing optimizer…'}
                detail="Selecting optimal Starting XI, substitutes, captain, and vice-captain."
              />
            </div>
          </div>
        ) : (
          <>
            <div
              className={cn(
                'fpl-pitch-surface flex min-h-[388px] flex-col justify-between gap-2.5 px-1.5 py-3.5 transition-opacity sm:min-h-[510px] sm:gap-3.5 sm:px-5 sm:py-4 lg:min-h-[540px] 2xl:min-h-[580px] 2xl:py-5',
                isStale && 'opacity-85',
              )}
            >
              <div className="fpl-pitch-markings" aria-hidden="true">
                <div className="fpl-pitch-corner is-tl" />
                <div className="fpl-pitch-corner is-tr" />
                <div className="fpl-pitch-corner is-bl" />
                <div className="fpl-pitch-corner is-br" />
                <div className="fpl-pitch-halfspace-left" />
                <div className="fpl-pitch-halfspace-right" />
                <div className="fpl-pitch-box-top" />
                <div className="fpl-pitch-center-spot" />
                <div className="fpl-pitch-box-bottom" />
              </div>

              {PITCH_ROWS.map(({ pos, zoneLabel }) => (
                <div
                  key={pos}
                  aria-label={`Optimal ${pos} row`}
                  className="relative z-10 flex flex-nowrap items-start justify-center gap-[var(--pitch-row-gap)]"
                >
                  <span className="fpl-pitch-zone-tag" aria-hidden="true">
                    {zoneLabel}
                  </span>
                  {groupedStarters[pos].map((player) => (
                    <PlayerCard
                      key={resolvePlayerId(player) || player.web_name}
                      player={{ ...player, is_starter: true }}
                      fallbackGameweek={targetGw}
                      xpScaleCeiling={xpScaleCeiling}
                      onSelect={onSelectPlayer}
                    />
                  ))}
                </div>
              ))}
            </div>

            {/* Unobtrusive xP Strength-Bar Tier Legend */}
            {hasProjectedXpBars && (
              <div
                data-testid="optimizer-xp-tier-legend"
                aria-label="xP strength bar tier thresholds"
                className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1"
              >
                <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#7e8b83]">
                  xP Bar Tier
                </span>
                <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 font-mono text-[10px] font-bold tracking-[0.02em] text-[#b3beb7]">
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#29bf80]"
                      aria-hidden="true"
                    />
                    <span>4.00+ xP</span>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#dfa946]"
                      aria-hidden="true"
                    />
                    <span>3.00–3.99</span>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#c96b70]"
                      aria-hidden="true"
                    />
                    <span>&lt;3.00</span>
                  </span>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* Docked Technical Substitutes Strip */}
      {result && (
        <div className="border-t border-[#f2efe9]/[0.08] bg-[#0e1310] px-2.5 py-3 sm:px-4">
          <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <div className="flex items-baseline gap-2">
              <span className="font-body text-[14px] font-extrabold uppercase tracking-[0.055em] text-[#f2efe9]">
                Substitutes
              </span>
              <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
                // BENCH ORDER
              </span>
            </div>
            <span className="fpl-editorial-italic text-[13px] text-[#aebcb4]">
              Select any player for Why / Why-Not counterfactual trace &amp; profile
            </span>
          </div>

          <div className="flex flex-nowrap items-start justify-center gap-[var(--pitch-row-gap)] sm:gap-3.5">
            {bench.map((player) => {
              const isGk = resolvePlayerPos(player) === 'GKP';
              if (!isGk) outfieldSubIdx += 1;
              const slotLabel = isGk ? 'GKP' : `SUB ${outfieldSubIdx}`;

              return (
                <div
                  key={resolvePlayerId(player) || player.web_name}
                  className="flex flex-col items-center gap-1"
                >
                  <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#92a098] sm:text-[10.5px]">
                    {slotLabel}
                  </span>
                  <PlayerCard
                    player={{ ...player, is_starter: false }}
                    fallbackGameweek={targetGw}
                    xpScaleCeiling={xpScaleCeiling}
                    onSelect={onSelectPlayer}
                  />
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Balanced Squad Multi-GW Rotation & Depth Schedule (Section 5) */}
      {balancedPlan && weeklyPlans.length > 0 && activeWeeklyPlan && (
        <div
          data-testid="balanced-squad-rotation-plan"
          className="space-y-3 border-t border-[#f2efe9]/[0.09] bg-[#0e1310] px-3.5 py-3 sm:px-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ArrowRightLeft className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
              <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#f2efe9]">
                Multi-GW Rotation Plan ({balancedPlan.playable_squad_count}/15 Playable ·{' '}
                {balancedPlan.unique_starters_count}/15 Starting Across Horizon)
              </span>
            </div>
            <div
              role="tablist"
              aria-label="Inspect weekly starting XI"
              className="inline-flex rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#0a0f0c] p-0.5"
            >
              {weeklyPlans.map((wp) => {
                const active = wp.gw === activeWeeklyPlan.gw;
                return (
                  <button
                    key={wp.gw}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedPlanGw(wp.gw)}
                    className={cn(
                      'rounded-[4px] px-2 py-0.5 font-mono text-[10.5px] font-bold transition-colors cursor-pointer',
                      active
                        ? 'bg-[#1a3327] text-[#3fd697]'
                        : 'text-[#8e9b93] hover:text-[#f2efe9]',
                    )}
                  >
                    GW{wp.gw} · {wp.formation}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Active Week Summary Bar: Planned XI vs Separate Auto-Sub Contingency */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[#f2efe9]/[0.08] bg-[#131916] px-3 py-2 text-[12px] tabular-nums">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="font-bold text-[#f2efe9]">
                GW{activeWeeklyPlan.gw} XI:{' '}
                <strong className="text-[#3fd697]">
                  {activeWeeklyPlan.starting_xi_xp.toFixed(2)} xP
                </strong>
              </span>
              <span className="text-[#b3beb7]">
                Cap:{' '}
                <strong className="text-[#ebc274]">
                  {activeWeeklyPlan.captain_name} (+{activeWeeklyPlan.captain_xp.toFixed(2)})
                </strong>
              </span>
              <span className="text-[#9aa79f]">
                Separate Auto-Sub Contingency:{' '}
                <strong className="text-[#d2ddd6]">
                  +{activeWeeklyPlan.auto_sub_contingency_xp.toFixed(2)} xP
                </strong>
              </span>
            </div>
            {(activeWeeklyPlan.rotated_in.length > 0 || activeWeeklyPlan.rotated_out.length > 0) && (
              <div className="flex flex-wrap items-center gap-2 font-mono text-[10.5px]">
                {activeWeeklyPlan.rotated_in.length > 0 && (
                  <span className="text-[#3fd697]">
                    IN: {activeWeeklyPlan.rotated_in.join(', ')}
                  </span>
                )}
                {activeWeeklyPlan.rotated_out.length > 0 && (
                  <span className="text-[#f39aa4]">
                    OUT: {activeWeeklyPlan.rotated_out.join(', ')}
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Active Week Bench Order */}
          <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
            <span className="font-mono text-[10px] font-bold uppercase text-[#8a978f]">
              GW{activeWeeklyPlan.gw} Bench:
            </span>
            {activeWeeklyPlan.bench.map((b) => (
              <span
                key={`${activeWeeklyPlan.gw}-${b.id}`}
                className="rounded-[4px] border border-[#f2efe9]/[0.09] bg-[#121814] px-2 py-0.5 text-[#d0dbd4] tabular-nums"
              >
                <span className="font-mono text-[9.5px] text-[#8a978f]">{b.bench_slot}</span>{' '}
                <strong>{b.web_name}</strong>{' '}
                <span className="text-[#92a098]">
                  {b.fixture_display} · {b.gw_xp.toFixed(2)}
                </span>
              </span>
            ))}
          </div>

          {/* Rotating & Bench Depth Roles Table (Shows Exactly Which Future GWs Justify Inclusion) */}
          {balancedPlan.player_horizon_roles.some((r) => r.role !== 'CORE_STARTER') && (
            <div className="overflow-x-auto rounded-[6px] border border-[#f2efe9]/[0.08] bg-[#101512]">
              <table className="w-full border-collapse text-[11.5px] tabular-nums">
                <thead>
                  <tr className="border-b border-[#f2efe9]/[0.08] text-left font-mono text-[9.5px] uppercase text-[#86948c]">
                    <th className="px-2.5 py-1.5">Depth / Rotation Player</th>
                    <th className="px-2 py-1.5">Role</th>
                    <th className="px-2 py-1.5">Starts In</th>
                    <th className="px-2 py-1.5 text-right">Avg xMins</th>
                    <th className="px-2 py-1.5 text-right">Risk</th>
                    <th className="px-2.5 py-1.5 text-right">Marginal Rot.</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#f2efe9]/[0.05]">
                  {balancedPlan.player_horizon_roles
                    .filter((r) => r.role !== 'CORE_STARTER')
                    .map((r) => (
                      <tr key={r.id}>
                        <td className="px-2.5 py-1.5 font-bold text-[#f2efe9]">
                          {r.web_name}{' '}
                          <span className="font-mono text-[10px] font-normal text-[#86948c]">
                            {r.element_type} · {r.team_name} · {r.now_cost_str}
                          </span>
                        </td>
                        <td className="px-2 py-1.5">
                          <span
                            className={cn(
                              'rounded-[3px] border px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase',
                              r.role === 'ROTATION_OPTION'
                                ? 'border-[#29bf80]/40 bg-[#10261d] text-[#3fd697]'
                                : 'border-[#f2efe9]/[0.12] bg-[#171d1a] text-[#b4c0b8]',
                            )}
                          >
                            {r.role === 'ROTATION_OPTION' ? 'Rotates XI' : 'Squad Cover'}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 font-mono text-[10.5px] text-[#d2ddd6]">
                          {r.starts_gws.length > 0
                            ? r.starts_gws.map((g) => `GW${g}`).join(', ')
                            : 'Auto-sub / depth'}
                        </td>
                        <td className="px-2 py-1.5 text-right text-[#c5d0c9]">
                          {r.avg_xmins.toFixed(0)}m
                        </td>
                        <td className="px-2 py-1.5 text-right text-[#9aa79f]">
                          {r.availability_risk}
                        </td>
                        <td className="px-2.5 py-1.5 text-right font-mono font-bold text-[#3fd697]">
                          {r.marginal_rotation_xp > 0 ? `+${r.marginal_rotation_xp.toFixed(2)}` : '—'}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Docked Solver Rationale, Draft Delta & Anomaly Ledger */}
      {(explanations.length > 0 || anomalies.length > 0 || newVsDraftNames.length > 0) && (
        <div className="space-y-2.5 border-t border-[#f2efe9]/[0.08] bg-[#111613] px-3.5 py-3 sm:px-4">
          {explanations.length > 0 && (
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-1.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#3fd697]">
                <Lightbulb className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Solver Decision Rationale</span>
              </div>
              <ol className="space-y-1.5">
                {explanations.map((exp, idx) => (
                  <li
                    key={`${idx}-${exp.slice(0, 24)}`}
                    className="flex items-start gap-2.5 font-body text-[13.5px] leading-snug text-[#d2dcd6]"
                  >
                    <span className="mt-0.5 font-mono text-[10px] font-bold text-[#7e8b83]">
                      0{idx + 1}
                    </span>
                    <span>{exp}</span>
                  </li>
                ))}
              </ol>
            </div>
          )}

          {newVsDraftNames.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-t border-[#f2efe9]/[0.07] pt-2 text-[12.5px]">
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
                Not In Your Editable Draft ({newVsDraftNames.length}):
              </span>
              <span className="font-body font-semibold text-[#d0dbd4]">
                {newVsDraftNames.join(', ')}
              </span>
            </div>
          )}

          {anomalies.length > 0 && (
            <div className="flex items-start gap-2 rounded-[6px] border border-[#dfa946]/38 border-l-[3px] border-l-[#dfa946] bg-[#181610] px-3 py-2 text-[12.5px] text-[#ebc274]">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
              <span>
                <strong>Solver Alerts:</strong> {anomalies.join(' · ')}
              </span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
