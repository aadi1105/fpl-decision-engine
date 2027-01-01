import * as React from 'react';
import {
  extractStartersAndBench,
  resolvePlayerId,
  type DemoModeContext,
  type GameweekBounds,
} from '@/features/my-team/utils/myTeamSelectors';
import type { UserSquadResponse } from '@/types/domain';
import { HorizonDiagnosticsPanel } from './components/HorizonDiagnosticsPanel';
import { OptimalSquadPitchPanel } from './components/OptimalSquadPitchPanel';
import { OptimizationProgressBanner } from './components/OptimizationProgressBanner';
import { OptimizerConfigBar } from './components/OptimizerConfigBar';
import {
  ModeComparisonDialog,
  OptimizerPlayerInsightDialog,
  type OptimizerInspectedPlayer,
} from './components/OptimizerDialogs';
import { OptimizerMetricsGrid, type DraftOverlapSummary } from './components/OptimizerMetricsGrid';
import {
  useCompareModesMutation,
  useOptimizationJobRunner,
  useProjectionDiagnosticsQuery,
} from './hooks/useOptimizerQueries';
import {
  DEFAULT_OPTIMIZER_CONFIG,
  configsEqual,
  type OptimizationMode,
  type OptimizerConfigState,
} from './types';

export interface OptimizerPageProps {
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly draftSquad?: UserSquadResponse | null;
  readonly onOpenActualSquad: () => void;
  readonly onOpenEditableDraft: () => void;
  readonly onOpenCompare3Squads: (mode: OptimizationMode) => void;
}

export default function OptimizerPage({
  demo,
  bounds,
  draftSquad,
  onOpenActualSquad,
  onOpenEditableDraft,
  onOpenCompare3Squads,
}: OptimizerPageProps) {
  // 1. Optimizer configuration state
  const [config, setConfig] = React.useState<OptimizerConfigState>(DEFAULT_OPTIMIZER_CONFIG);

  // 2. Async MILP job / progress state & completed server result
  const { progress, completed, isRunning, runOptimization, cancelRun } =
    useOptimizationJobRunner();

  // 3. Server-owned horizon diagnostics (TanStack Query with AbortSignal cancellation)
  const diagnosticsQuery = useProjectionDiagnosticsQuery(config.mode, 100);
  const compareModesMutation = useCompareModesMutation();

  // 4. Temporary interface state
  const [inspectedPlayer, setInspectedPlayer] = React.useState<OptimizerInspectedPlayer | null>(
    null,
  );
  const [compareModesOpen, setCompareModesOpen] = React.useState(false);

  const hasAutoSolvedRef = React.useRef(false);
  const nextActionableGw = bounds.actionableGw > 0 ? bounds.actionableGw : null;

  // Trigger initial optimization once on entering the Theoretical Optimal view (StrictMode-safe)
  React.useEffect(() => {
    if (hasAutoSolvedRef.current) return;
    if (nextActionableGw === null) return;
    hasAutoSolvedRef.current = true;
    void runOptimization(DEFAULT_OPTIMIZER_CONFIG, nextActionableGw);
    return () => {
      hasAutoSolvedRef.current = false;
    };
  }, [nextActionableGw, runOptimization]);

  const isResultStale = Boolean(completed && !configsEqual(completed.config, config));

  const optimalPlayerIds = React.useMemo(() => {
    if (!completed?.result) return null;
    const all15 = [...completed.result.starting_11, ...completed.result.bench];
    const ids = new Set<number>();
    for (const p of all15) {
      const id = resolvePlayerId(p);
      if (id > 0) ids.add(id);
    }
    return ids.size > 0 ? ids : null;
  }, [completed]);

  const draftPlayerIds = React.useMemo(() => {
    if (!draftSquad) return null;
    const { all15 } = extractStartersAndBench(draftSquad);
    if (all15.length === 0) return null;
    const ids = new Set<number>();
    for (const p of all15) {
      const id = resolvePlayerId(p);
      if (id > 0) ids.add(id);
    }
    return ids.size > 0 ? ids : null;
  }, [draftSquad]);

  const draftOverlap = React.useMemo<DraftOverlapSummary | null>(() => {
    if (!optimalPlayerIds || !draftPlayerIds) return null;
    let sharedCount = 0;
    for (const id of optimalPlayerIds) {
      if (draftPlayerIds.has(id)) sharedCount += 1;
    }
    const total = optimalPlayerIds.size;
    return {
      sharedCount,
      changesCount: Math.max(0, total - sharedCount),
      draftLabel: draftSquad?.is_local_draft
        ? 'Editable Draft'
        : demo.isAnyDemo
          ? demo.baselineShortLabel
          : 'Actual Squad',
    };
  }, [
    optimalPlayerIds,
    draftPlayerIds,
    draftSquad?.is_local_draft,
    demo.isAnyDemo,
    demo.baselineShortLabel,
  ]);

  const inspectedPlayerId = inspectedPlayer
    ? Number(
        inspectedPlayer.id ??
          ('player_id' in inspectedPlayer ? inspectedPlayer.player_id : 0) ??
          0,
      )
    : 0;
  const inspectedIsInOptimal =
    optimalPlayerIds && inspectedPlayerId > 0
      ? optimalPlayerIds.has(inspectedPlayerId)
      : undefined;

  const handleChangeMode = (nextMode: OptimizationMode) => {
    const nextConfig: OptimizerConfigState = { ...config, mode: nextMode };
    setConfig(nextConfig);
    void runOptimization(nextConfig, nextActionableGw);
  };

  const handleChangeBudgetLive = (budgetTenths: number) => {
    setConfig((prev) => ({ ...prev, totalBudget: budgetTenths }));
  };

  const handleCommitBudget = (budgetTenths: number) => {
    const nextConfig: OptimizerConfigState = { ...config, totalBudget: budgetTenths };
    if (completed && configsEqual(completed.config, nextConfig)) return;
    void runOptimization(nextConfig, nextActionableGw);
  };

  const handleOpenCompareModes = () => {
    setCompareModesOpen(true);
    compareModesMutation.mutate({
      mode: config.mode,
      current_gw: nextActionableGw ?? undefined,
      is_backtest: false,
      total_budget: config.totalBudget,
      max_players_per_team: config.maxPlayersPerTeam,
      projection_source: 'internal',
    });
  };

  return (
    <main className="mx-auto flex max-w-[var(--workspace-max-width)] flex-col gap-2.5 px-[var(--workspace-gutter)] pt-3">
      <OptimizerConfigBar
        config={config}
        nextActionableGw={nextActionableGw}
        demo={demo}
        isRunning={isRunning}
        isResultStale={isResultStale}
        hasCompletedResult={Boolean(completed)}
        lastSolvedConfig={completed?.config}
        solvedHorizonWeights={completed?.result.horizon_weights}
        onChangeMode={handleChangeMode}
        onChangeBudgetLive={handleChangeBudgetLive}
        onCommitBudget={handleCommitBudget}
        onRunOptimizer={() => void runOptimization(config, nextActionableGw)}
        onOpenActualSquad={onOpenActualSquad}
        onOpenEditableDraft={onOpenEditableDraft}
        onOpenCompare3Squads={() => onOpenCompare3Squads(config.mode)}
        onOpenCompareModes={handleOpenCompareModes}
      />

      <OptimizationProgressBanner
        progress={progress}
        activeMode={config.mode}
        nextActionableGw={nextActionableGw}
        onRetry={() => void runOptimization(config, nextActionableGw)}
        onCancel={() => cancelRun(true)}
      />

      <OptimizerMetricsGrid
        result={completed?.result}
        mode={config.mode}
        nextActionableGw={nextActionableGw}
        draftOverlap={draftOverlap}
        onOpenCompare3Squads={() => onOpenCompare3Squads(config.mode)}
      />

      {/* Main Two-Column Tactical Decision Lab: Optimal Pitch Centrepiece + Horizon Inspector Rail */}
      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_520px] 2xl:grid-cols-[minmax(0,1fr)_580px]">
        <OptimalSquadPitchPanel
          result={completed?.result}
          isRunning={isRunning}
          isStale={isResultStale}
          nextActionableGw={nextActionableGw}
          draftPlayerIds={draftPlayerIds}
          onSelectPlayer={(player) => setInspectedPlayer(player)}
        />

        <HorizonDiagnosticsPanel
          mode={config.mode}
          nextActionableGw={nextActionableGw}
          rows={diagnosticsQuery.data}
          optimalPlayerIds={optimalPlayerIds}
          isLoading={diagnosticsQuery.isPending}
          isError={diagnosticsQuery.isError}
          errorMessage={
            diagnosticsQuery.error instanceof Error ? diagnosticsQuery.error.message : undefined
          }
          onRetry={() => void diagnosticsQuery.refetch()}
          onSelectRow={(row) => setInspectedPlayer(row)}
        />
      </div>

      {/* Player Trace / Counterfactual / Full Profile Modal */}
      <OptimizerPlayerInsightDialog
        open={inspectedPlayer !== null}
        onOpenChange={(open) => {
          if (!open) setInspectedPlayer(null);
        }}
        player={inspectedPlayer}
        mode={config.mode}
        isInOptimalSquad={inspectedIsInOptimal}
        demo={demo}
      />

      {/* Multi-Mode Horizon Comparison Modal */}
      <ModeComparisonDialog
        open={compareModesOpen}
        onOpenChange={setCompareModesOpen}
        activeMode={config.mode}
        data={compareModesMutation.data}
        isLoading={compareModesMutation.isPending}
        isError={compareModesMutation.isError}
        errorMessage={
          compareModesMutation.error instanceof Error
            ? compareModesMutation.error.message
            : undefined
        }
        onRetry={handleOpenCompareModes}
      />
    </main>
  );
}
