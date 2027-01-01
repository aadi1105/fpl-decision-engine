import { ArrowRight, Crown, Shield } from 'lucide-react';
import { cn } from '@/lib/cn';
import { getModeMetadata, type OptimizationMode, type OptimizationResultPayload } from '../types';

export interface DraftOverlapSummary {
  readonly sharedCount: number;
  readonly changesCount: number;
  readonly draftLabel: string;
}

export interface OptimizerMetricsGridProps {
  readonly result?: OptimizationResultPayload | null;
  readonly mode: OptimizationMode;
  readonly nextActionableGw: number | null;
  readonly draftOverlap?: DraftOverlapSummary | null;
  readonly onOpenCompare3Squads?: () => void;
}

export function OptimizerMetricsGrid({
  result,
  mode,
  nextActionableGw,
  draftOverlap,
  onOpenCompare3Squads,
}: OptimizerMetricsGridProps) {
  const targetGw = result?.current_gw ?? nextActionableGw;
  const modeMeta = getModeMetadata(mode);

  const baseXi = result ? result.current_gw_starting_xi_xp : null;
  const capBonus = result ? result.captain_contribution_xp : null;
  const totalGwXp = result
    ? (result.total_current_gw_xp || (baseXi ?? 0) + (capBonus ?? 0))
    : null;

  const starters = result?.starting_11 ?? [];
  const computedFormation =
    result?.formation ??
    (starters.length > 0
      ? `${starters.filter((p) => (p.position ?? p.element_type) === 'DEF').length}-${starters.filter((p) => (p.position ?? p.element_type) === 'MID').length}-${starters.filter((p) => (p.position ?? p.element_type) === 'FWD').length}`
      : '—');

  const showDraftCell = Boolean(draftOverlap && result);

  return (
    <section
      aria-label="Optimization Summary Metrics"
      className={cn(
        'fpl-panel grid grid-cols-1 gap-px overflow-hidden rounded-[10px] bg-[#f2efe9]/[0.08] sm:grid-cols-2',
        showDraftCell ? 'xl:grid-cols-[1.25fr_1fr_1fr_1fr_0.95fr]' : 'lg:grid-cols-[1.25fr_1fr_1fr_1fr]',
      )}
    >
      {/* 1. Primary Hero Readout: Target GW Projected Total */}
      <div
        title="Total projected points for the target gameweek (Base Starting XI + Captain Bonus; bench excluded)"
        className="flex flex-col justify-between bg-[linear-gradient(135deg,#11261c_0%,#131715_68%)] px-4 py-2.5"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#3fd697]">
            {targetGw ? `GW${targetGw} Projected Total` : 'Projected Total (incl. Cap)'}
          </span>
          <span className="rounded-[3px] border border-[#29bf80]/35 bg-[#0c1d15] px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.06em] text-[#3fd697]">
            XI + Cap
          </span>
        </div>
        <div className="mt-1 flex items-baseline gap-2">
          <span className="fpl-display-metric text-[31px] font-bold leading-none text-[#f2efe9]">
            {totalGwXp !== null ? totalGwXp.toFixed(2) : '—'}
          </span>
          {totalGwXp !== null && (
            <span className="font-mono text-[11px] font-bold uppercase text-[#3fd697]">xP</span>
          )}
        </div>
        <div className="mt-0.5 font-body text-[12.5px] font-semibold text-[#b3beb7] tabular-nums">
          {baseXi !== null && capBonus !== null
            ? `Base XI ${baseXi.toFixed(2)} + Cap ${capBonus.toFixed(2)}`
            : 'Run optimizer to solve'}
        </div>
      </div>

      {/* 2. Horizon Objective Score */}
      <div
        title={
          mode === 'BALANCED_BENCH'
            ? 'Horizon-weighted Starting XI xP plus probability-weighted FPL automatic-substitution expected value'
            : 'Horizon-weighted expected points sum across all 15 squad players'
        }
        className="flex flex-col justify-between bg-[#131715] px-4 py-2.5"
      >
        <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#92a098]">
          {modeMeta.formatHorizonTitle(targetGw)}
        </div>
        <div className="mt-1 fpl-display-metric text-[26px] font-bold leading-none text-[#f2efe9]">
          {result ? result.weighted_horizon_xp.toFixed(2) : '—'}
        </div>
        <div className="mt-0.5 font-body text-[12.5px] font-medium text-[#9aa79f] tabular-nums">
          {mode === 'BALANCED_BENCH' &&
          result?.weighted_xi_xp != null &&
          result?.weighted_auto_sub_xp != null
            ? `XI ${result.weighted_xi_xp.toFixed(2)} + Auto-Sub ${result.weighted_auto_sub_xp.toFixed(2)}`
            : '15-Player Weighted Score'}
        </div>
      </div>

      {/* 3. Captaincy Selection */}
      <div className="flex flex-col justify-between bg-[#131715] px-4 py-2.5">
        <div className="flex items-center gap-1.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#dfa946]">
          <Crown className="h-3 w-3" aria-hidden="true" />
          <span>Captain Pick</span>
        </div>
        <div className="mt-1 truncate font-display text-[20px] font-bold leading-tight text-[#ebc274] tabular-nums">
          {result?.captain && capBonus !== null
            ? `${result.captain.web_name} (+${capBonus.toFixed(2)})`
            : '—'}
        </div>
        <div className="mt-0.5 inline-flex items-center gap-1.5 truncate font-body text-[12.5px] font-semibold text-[#9aa79f]">
          <Shield className="h-3 w-3 shrink-0 text-[#c5d0c9]" aria-hidden="true" />
          <span className="truncate">
            Vice:{' '}
            <strong className="text-[#e2e7e3]">{result?.vice_captain?.web_name ?? '—'}</strong>
          </span>
        </div>
      </div>

      {/* 4. Budget Allocation & Formation */}
      <div className="flex flex-col justify-between bg-[#131715] px-4 py-2.5">
        <div className="flex items-center justify-between gap-2 font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#92a098]">
          <span>Budget &amp; Shape</span>
          <span
            id="formation-badge"
            className="rounded-[3px] border border-[#f2efe9]/[0.14] bg-[#1b231e] px-1.5 py-0.5 text-[10px] text-[#f2efe9] tabular-nums"
          >
            {computedFormation}
          </span>
        </div>
        <div className="mt-1 fpl-display-metric text-[25px] font-bold leading-none text-[#f2efe9]">
          {result?.total_cost_str ?? '—'}
        </div>
        <div className="mt-0.5 font-body text-[12.5px] font-semibold text-[#9aa79f] tabular-nums">
          Bank Remaining:{' '}
          <strong className="text-[#3fd697]">{result?.bank_str ?? '—'}</strong>
        </div>
      </div>

      {/* 5. Optional Real Overlap vs Editable Draft */}
      {showDraftCell && draftOverlap && (
        <div className="flex flex-col justify-between bg-[#131715] px-4 py-2.5 sm:col-span-2 xl:col-span-1">
          <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#92a098]">
            vs {draftOverlap.draftLabel}
          </div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="fpl-display-metric text-[24px] font-bold leading-none text-[#f2efe9]">
              {draftOverlap.sharedCount}/15
            </span>
            <span className="font-body text-[12.5px] font-bold text-[#ebc274]">
              {draftOverlap.changesCount === 0
                ? 'Exact Match'
                : `${draftOverlap.changesCount} diff`}
            </span>
          </div>
          {onOpenCompare3Squads ? (
            <button
              type="button"
              onClick={onOpenCompare3Squads}
              className="mt-1 inline-flex items-center gap-1 self-start font-mono text-[10.5px] font-bold uppercase tracking-[0.06em] text-[#3fd697] transition-colors hover:text-[#6ae4b1] cursor-pointer"
            >
              <span>Inspect Transfers</span>
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </button>
          ) : (
            <div className="mt-1 font-body text-[12px] text-[#9aa79f]">
              Shared players in Optimal 15
            </div>
          )}
        </div>
      )}
    </section>
  );
}
