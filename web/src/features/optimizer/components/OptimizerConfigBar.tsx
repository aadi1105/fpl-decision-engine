import * as React from 'react';
import {
  AlertTriangle,
  BarChart3,
  ChevronDown,
  ChevronUp,
  Landmark,
  Layers,
  Pencil,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import type { DemoModeContext } from '@/features/my-team/utils/myTeamSelectors';
import { cn } from '@/lib/cn';
import {
  OPTIMIZATION_MODES,
  computeHorizonGwsForMode,
  getModeMetadata,
  type OptimizationMode,
  type OptimizerConfigState,
} from '../types';

const BUDGET_PRESETS: readonly { readonly value: number; readonly label: string }[] = [
  { value: 980, label: '£98m' },
  { value: 1000, label: '£100m' },
  { value: 1020, label: '£102m' },
  { value: 1050, label: '£105m' },
];

const STRATEGY_TILE_LABELS: Record<
  OptimizationMode,
  { readonly title: string; readonly tag: string }
> = {
  CURRENT_GW_ONLY: { title: 'Next GW', tag: '1-GW' },
  CURRENT_GW_PLUS_3: { title: 'Medium Term', tag: '4-GW' },
  LONG_TERM: { title: 'Long Term', tag: '7-GW' },
  STRONG_XI_DUMP_BENCH: { title: 'Strong XI', tag: 'XI Focus' },
  BALANCED_BENCH: { title: 'Balanced', tag: 'Bench Cover' },
};

export interface OptimizerConfigBarProps {
  readonly config: OptimizerConfigState;
  readonly nextActionableGw: number | null;
  readonly demo: DemoModeContext;
  readonly isRunning: boolean;
  readonly isResultStale: boolean;
  readonly hasCompletedResult?: boolean;
  readonly lastSolvedConfig?: OptimizerConfigState | null;
  readonly solvedHorizonWeights?: readonly number[] | null;
  readonly onChangeMode: (mode: OptimizationMode) => void;
  readonly onChangeBudgetLive: (budgetTenths: number) => void;
  readonly onCommitBudget: (budgetTenths: number) => void;
  readonly onRunOptimizer: () => void;
  readonly onOpenActualSquad: () => void;
  readonly onOpenEditableDraft: () => void;
  readonly onOpenCompare3Squads: () => void;
  readonly onOpenCompareModes: () => void;
}

export function OptimizerConfigBar({
  config,
  nextActionableGw,
  demo,
  isRunning,
  isResultStale,
  hasCompletedResult = false,
  lastSolvedConfig,
  solvedHorizonWeights,
  onChangeMode,
  onChangeBudgetLive,
  onCommitBudget,
  onRunOptimizer,
  onOpenActualSquad,
  onOpenEditableDraft,
  onOpenCompare3Squads,
  onOpenCompareModes,
}: OptimizerConfigBarProps) {
  const [detailsExpanded, setDetailsExpanded] = React.useState(false);

  const modeMeta = getModeMetadata(config.mode);
  const horizonGws = computeHorizonGwsForMode(config.mode, nextActionableGw);

  // Show extended details automatically before first solve or while stale, compact once solved
  const showDetailsPanel = detailsExpanded || !hasCompletedResult || isResultStale;

  // Only show exact numeric weights when they come from the backend for the active mode
  const activeModeWeights =
    solvedHorizonWeights &&
    solvedHorizonWeights.length > 0 &&
    lastSolvedConfig?.mode === config.mode
      ? solvedHorizonWeights
      : null;

  const weightTotal = activeModeWeights
    ? activeModeWeights.reduce((sum, w) => sum + Math.max(0, Number(w) || 0), 0)
    : 0;

  return (
    <div className="flex flex-col gap-2.5">
      {/* Row 1: Unified 3-Squad Workspace Switcher + Cross-Strategy Comparisons */}
      <div className="fpl-panel flex flex-wrap items-center justify-between gap-2 rounded-[10px] px-2.5 py-2 sm:px-3.5">
        <div
          role="tablist"
          aria-label="Squad views"
          className="grid w-full grid-cols-3 items-center gap-0.5 rounded-[7px] border border-[#f2efe9]/[0.09] bg-[#0e1310] p-0.5 sm:inline-flex sm:w-auto sm:gap-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={false}
            onClick={onOpenActualSquad}
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] border border-transparent px-2 font-body text-[12px] font-bold text-[#9aa79f] transition-colors hover:bg-[#1b231e] hover:text-[#f2efe9] cursor-pointer whitespace-nowrap sm:px-3 sm:text-[13px]"
          >
            <Landmark className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{demo.baselineLabel}</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={false}
            onClick={onOpenEditableDraft}
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] border border-transparent px-2 font-body text-[12px] font-bold text-[#9aa79f] transition-colors hover:bg-[#1b231e] hover:text-[#f2efe9] cursor-pointer whitespace-nowrap sm:px-3 sm:text-[13px]"
          >
            <Pencil className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">Editable Draft</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={true}
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] border border-[#29bf80]/45 bg-[#112a1f] px-2 font-body text-[12px] font-extrabold text-[#3fd697] shadow-[inset_0_1px_0_rgba(63,214,151,0.16)] cursor-default whitespace-nowrap sm:px-3 sm:text-[13px]"
          >
            <Sparkles className="h-3.5 w-3.5 shrink-0 text-[#3fd697]" aria-hidden="true" />
            <span className="sm:hidden">Optimal</span>
            <span className="hidden sm:inline">Theoretical Optimal</span>
          </button>
        </div>

        <p className="hidden font-body text-[13px] text-[#9aa79f] 2xl:block">
          Unconstrained MILP tactical lab across all eligible players — separate from{' '}
          <span className="font-semibold text-[#d0dbd4]">{demo.baselineLabel}</span> &amp;{' '}
          <span className="font-semibold text-[#ebc274]">Editable Draft</span>.
        </p>

        <div className="grid w-full grid-cols-2 items-center gap-2 sm:flex sm:w-auto">
          <Button variant="secondary" size="sm" onClick={onOpenCompareModes} className="w-full sm:w-auto">
            <Layers className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
            Compare Modes
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={onOpenCompare3Squads}
            className="w-full sm:w-auto"
          >
            <BarChart3 className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
            Compare 3 Squads
          </Button>
        </div>
      </div>

      {/* Row 2: Compact-First Tactical Decision Lab Configuration Console */}
      <section
        aria-label="Optimizer Configuration"
        className="fpl-panel overflow-hidden rounded-[10px] border-t-2 border-t-[#dfa946]"
      >
        {/* Primary Compact Command Row: 5 Strategies + Budget + Run Action */}
        <div className="grid grid-cols-1 divide-y divide-[#f2efe9]/[0.08] lg:grid-cols-[minmax(0,1fr)_355px] lg:divide-x lg:divide-y-0 xl:grid-cols-[minmax(0,1fr)_390px]">
          {/* Left Zone: 5 Strategy Tiles + Inline Horizon Summary */}
          <div className="flex flex-col gap-2.5 p-3 sm:px-3.5 sm:py-3">
            {/* Compact Header Row with Accessible Synced Mode Select & Details Toggle */}
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <SlidersHorizontal className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                  <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#b3beb7]">
                    Optimisation Strategy
                  </span>
                </div>

                {hasCompletedResult && !isResultStale && (
                  <button
                    type="button"
                    aria-expanded={detailsExpanded}
                    onClick={() => setDetailsExpanded((v) => !v)}
                    className="inline-flex items-center gap-1 rounded-[5px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.06em] text-[#9aa79f] transition-colors hover:border-[#f2efe9]/25 hover:text-[#f2efe9] cursor-pointer sm:hidden"
                  >
                    <span>{detailsExpanded ? 'Compact' : 'Details'}</span>
                    {detailsExpanded ? (
                      <ChevronUp className="h-3 w-3" aria-hidden="true" />
                    ) : (
                      <ChevronDown className="h-3 w-3" aria-hidden="true" />
                    )}
                  </button>
                )}
              </div>

              <div className="flex items-center gap-2">
                <label htmlFor="mode-select" className="sr-only">
                  Optimization Mode / Horizon
                </label>
                <select
                  id="mode-select"
                  aria-label="Optimization Mode / Horizon"
                  value={config.mode}
                  onChange={(e) => onChangeMode(e.target.value as OptimizationMode)}
                  className="h-8 w-full rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#0e1310] px-2.5 font-body text-[12.5px] font-bold text-[#f2efe9] transition-colors hover:border-[#dfa946]/55 focus:border-[#29bf80] focus:outline-none cursor-pointer sm:w-auto sm:min-w-[260px]"
                >
                  {OPTIMIZATION_MODES.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.formatOptionLabel(nextActionableGw)}
                    </option>
                  ))}
                </select>

                {hasCompletedResult && !isResultStale && (
                  <button
                    type="button"
                    aria-expanded={detailsExpanded}
                    onClick={() => setDetailsExpanded((v) => !v)}
                    className="hidden h-8 shrink-0 items-center gap-1 rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-2.5 font-mono text-[10px] font-bold uppercase tracking-[0.06em] text-[#9aa79f] transition-colors hover:border-[#f2efe9]/25 hover:text-[#f2efe9] cursor-pointer sm:inline-flex"
                  >
                    <span>{detailsExpanded ? 'Compact' : 'Details'}</span>
                    {detailsExpanded ? (
                      <ChevronUp className="h-3 w-3" aria-hidden="true" />
                    ) : (
                      <ChevronDown className="h-3 w-3" aria-hidden="true" />
                    )}
                  </button>
                )}
              </div>
            </div>

            {/* 5 Strategy Tiles: 2+2+1 full-width on 390px mobile, single 5-column row on md+ */}
            <div
              role="group"
              aria-label="Select optimization strategy"
              className="grid grid-cols-2 gap-1.5 md:grid-cols-5"
            >
              {OPTIMIZATION_MODES.map((m, idx) => {
                const active = config.mode === m.value;
                const tile = STRATEGY_TILE_LABELS[m.value];
                const isFifth = idx === OPTIMIZATION_MODES.length - 1;
                return (
                  <button
                    key={m.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => onChangeMode(m.value)}
                    className={cn(
                      'group relative flex items-center justify-between gap-1.5 rounded-[6px] border px-2.5 py-1.5 text-left transition-all cursor-pointer',
                      isFifth && 'col-span-2 md:col-span-1',
                      active
                        ? 'border-[#dfa946]/70 bg-[#1c1a12] shadow-[inset_0_2px_0_rgba(223,169,70,0.85)]'
                        : 'border-[#f2efe9]/[0.09] bg-[#0e1310] hover:border-[#f2efe9]/[0.22] hover:bg-[#171e1a]',
                    )}
                  >
                    <span
                      className={cn(
                        'truncate font-body text-[13px] font-extrabold leading-tight',
                        active ? 'text-[#f2efe9]' : 'text-[#c7d1cb] group-hover:text-[#f2efe9]',
                      )}
                    >
                      {tile.title}
                    </span>
                    <span
                      className={cn(
                        'shrink-0 font-mono text-[9.5px] font-bold uppercase tracking-[0.05em]',
                        active ? 'text-[#ebc274]' : 'text-[#7e8b83]',
                      )}
                    >
                      {tile.tag}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Inline Compact Horizon Weight Strip (Always Visible) */}
            {horizonGws.length > 0 && (
              <div
                aria-label="Planning horizon distribution"
                className="flex flex-col gap-1.5 rounded-[6px] border border-[#f2efe9]/[0.07] bg-[#0e1310] px-3 py-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 font-mono text-[10px] font-bold tabular-nums">
                    <span className="uppercase tracking-[0.07em] text-[#8a978f]">
                      {horizonGws.length === 1
                        ? `GW${horizonGws[0]} Focus`
                        : `GW${horizonGws[0]}–GW${horizonGws[horizonGws.length - 1]}`}
                    </span>
                    {activeModeWeights && weightTotal > 0 ? (
                      activeModeWeights.map((w, idx) => {
                        const pct = Math.round((Number(w) / weightTotal) * 100);
                        return (
                          <span
                            key={`wlbl-${idx}`}
                            className={cn(
                              idx === 0
                                ? 'text-[#3fd697]'
                                : idx === 1
                                  ? 'text-[#ebc274]'
                                  : 'text-[#9aa79f]',
                            )}
                          >
                            GW{horizonGws[idx] ?? idx + 1}{' '}
                            <span className="text-[#f2efe9]">{pct}%</span>
                          </span>
                        );
                      })
                    ) : (
                      <span className="text-[#a3b0a8]">
                        {horizonGws.map((gw) => `GW${gw}`).join(' · ')}
                      </span>
                    )}
                  </div>

                  {activeModeWeights && weightTotal > 0 && (
                    <div className="flex h-[5px] w-full max-w-[220px] overflow-hidden rounded-[2px] bg-[#161e19] gap-[2px]">
                      {activeModeWeights.map((w, idx) => {
                        const pct = Math.max(4, Math.round((Number(w) / weightTotal) * 100));
                        const tone =
                          idx === 0
                            ? 'bg-[#29bf80]'
                            : idx === 1
                              ? 'bg-[#dfa946]'
                              : idx === 2
                                ? 'bg-[#7d9f8e]'
                                : 'bg-[#4f6459]';
                        return (
                          <div
                            key={`wbar-${idx}`}
                            className={cn('h-full rounded-[1px]', tone)}
                            style={{ width: `${pct}%` }}
                            title={`GW${horizonGws[idx] ?? idx + 1}: ${Math.round((Number(w) / weightTotal) * 100)}% weight`}
                          />
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Expandable Strategy Rationale (auto-collapsed after solve for vertical economy) */}
                {showDetailsPanel && (
                  <p className="border-t border-[#f2efe9]/[0.06] pt-1.5 font-body text-[12.5px] font-medium text-[#b7c4bc]">
                    <strong className="text-[#f2efe9]">{modeMeta.shortLabel}:</strong>{' '}
                    {modeMeta.description}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* Right Zone: Budget Envelope & Single Run Trigger (Cancel lives solely in Running Banner) */}
          <div className="flex flex-col justify-between gap-2.5 bg-[#0e1310]/85 p-3 sm:px-3.5 sm:py-3">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="budget-range"
                  className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#92a098]"
                >
                  Squad Budget Limit
                </label>
                <div className="flex items-baseline gap-2">
                  <span className="font-mono text-[9.5px] font-bold text-[#7e8b83]">
                    Max {config.maxPlayersPerTeam}/club
                  </span>
                  <span
                    id="budget-display"
                    className="font-display text-[22px] font-bold leading-none text-[#3fd697] tabular-nums"
                  >
                    £{(config.totalBudget / 10).toFixed(1)}m
                  </span>
                </div>
              </div>

              <div className="rounded-[6px] border border-[#f2efe9]/[0.09] bg-[#131715] px-3 py-2 space-y-2">
                <input
                  id="budget-range"
                  type="range"
                  aria-label="Squad Budget Limit"
                  min={950}
                  max={1050}
                  step={5}
                  value={config.totalBudget}
                  onChange={(e) => onChangeBudgetLive(Number(e.target.value))}
                  onMouseUp={(e) => onCommitBudget(Number((e.target as HTMLInputElement).value))}
                  onTouchEnd={(e) => onCommitBudget(Number((e.target as HTMLInputElement).value))}
                  onKeyUp={(e) => onCommitBudget(Number((e.target as HTMLInputElement).value))}
                  className="w-full accent-[#29bf80] cursor-pointer"
                />

                {showDetailsPanel && (
                  <div className="flex items-center justify-between gap-1.5">
                    {BUDGET_PRESETS.map((preset) => {
                      const isPresetActive = config.totalBudget === preset.value;
                      return (
                        <button
                          key={preset.value}
                          type="button"
                          onClick={() => {
                            onChangeBudgetLive(preset.value);
                            onCommitBudget(preset.value);
                          }}
                          className={cn(
                            'flex-1 rounded-[4px] border py-0.5 font-mono text-[10px] font-bold transition-colors cursor-pointer tabular-nums',
                            isPresetActive
                              ? 'border-[#29bf80]/55 bg-[#112a1f] text-[#3fd697]'
                              : 'border-[#f2efe9]/[0.08] bg-[#0e1310] text-[#92a098] hover:border-[#f2efe9]/22 hover:text-[#f2efe9]',
                          )}
                        >
                          {preset.label}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            <Button
              id="optimize-btn"
              variant="primary"
              size="md"
              loading={isRunning}
              onClick={onRunOptimizer}
              className="fpl-chamfer-sm w-full rounded-none font-display text-[14px] font-bold tracking-[0.03em] uppercase"
            >
              {!isRunning && <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />}
              {isRunning ? 'Solving MILP…' : 'Run Optimizer Engine'}
            </Button>
          </div>
        </div>
      </section>

      {/* Stale Configuration Notice */}
      {isResultStale && !isRunning && lastSolvedConfig && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2.5 rounded-[8px] border border-[#dfa946]/40 border-l-[3px] border-l-[#dfa946] bg-[#181610] px-3.5 py-2 text-[13px]"
        >
          <div className="flex items-center gap-2.5 text-[#f2efe9]">
            <AlertTriangle className="h-4 w-4 shrink-0 text-[#dfa946]" aria-hidden="true" />
            <span>
              Displayed squad was solved for{' '}
              <strong className="text-[#ebc274]">
                {getModeMetadata(lastSolvedConfig.mode).shortLabel}
              </strong>{' '}
              at{' '}
              <strong className="text-[#f2efe9] tabular-nums">
                £{(lastSolvedConfig.totalBudget / 10).toFixed(1)}m
              </strong>
              . Click <strong>Run Optimizer Engine</strong> to solve with your updated settings.
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone="amber">Stale Result</Badge>
            <Button variant="warning" size="sm" onClick={onRunOptimizer}>
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Re-solve Now
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
