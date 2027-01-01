import * as React from 'react';
import { ErrorBoundary } from '@/components/ui/ErrorBoundary';
import { LoadingState } from '@/components/ui/StateFeedback';
import { TopNavHeader, type AppTab } from '@/features/my-team/components/TopNavHeader';
import {
  useCompareSquadMutation,
  useDraftSquadQuery,
  useGameweeksQuery,
  useManualSyncMutation,
  useSeasonStateQuery,
} from '@/features/my-team/hooks/useMyTeamQueries';
import {
  resolveDemoMode,
  resolveGameweekBounds,
} from '@/features/my-team/utils/myTeamSelectors';
import type { SquadViewMode } from '@/types/domain';

// Route/screen-level lazy loading so each workspace downloads only when visited
const LazyMyTeamPage = React.lazy(() => import('@/features/my-team/MyTeamPage'));
const LazyOptimizerPage = React.lazy(() => import('@/features/optimizer/OptimizerPage'));
const LazyMiniLeaguePage = React.lazy(() => import('@/features/mini-league/MiniLeaguePage'));
const LazyPlayerExplorerPage = React.lazy(
  () => import('@/features/player-explorer/PlayerExplorerPage'),
);
const LazyModelAuditPage = React.lazy(() => import('@/features/model-audit/ModelAuditPage'));
const LazySquadCompareDialog = React.lazy(() =>
  import('@/features/my-team/components/SquadCompareDialog').then((m) => ({
    default: m.SquadCompareDialog,
  })),
);

const ACTIVE_TAB_STORAGE_KEY = 'fpl_react_active_tab';

function parseRouteToTab(raw: string): AppTab | null {
  const normalized = raw.replace(/^[#/]+/, '').replace(/\/+$/, '').trim().toLowerCase();
  if (normalized === 'optimizer' || normalized === 'optimal') return 'optimizer';
  if (normalized === 'my-team') return 'my-team';
  if (normalized === 'mini-league' || normalized === 'minileague' || normalized === 'rivals') {
    return 'mini-league';
  }
  if (
    normalized === 'explorer' ||
    normalized === 'player-explorer' ||
    normalized === 'player-data' ||
    normalized === 'consensus'
  ) {
    return 'explorer';
  }
  if (normalized === 'model-audit' || normalized === 'role-audit' || normalized === 'audit') {
    return 'model-audit';
  }
  return null;
}

function resolveInitialTab(): AppTab {
  if (typeof window !== 'undefined') {
    const fromHash = parseRouteToTab(window.location.hash);
    if (fromHash) return fromHash;
    const fromPath = parseRouteToTab(window.location.pathname);
    if (fromPath) return fromPath;
  }
  try {
    const saved = sessionStorage.getItem(ACTIVE_TAB_STORAGE_KEY);
    if (
      saved === 'optimizer' ||
      saved === 'my-team' ||
      saved === 'mini-league' ||
      saved === 'explorer' ||
      saved === 'model-audit'
    ) {
      return saved;
    }
  } catch {
    // Ignore storage restrictions
  }
  return 'my-team';
}

export function AppShell() {
  const [activeTab, setActiveTab] = React.useState<AppTab>(() => resolveInitialTab());
  const [visitedTabs, setVisitedTabs] = React.useState<ReadonlySet<AppTab>>(
    () => new Set([resolveInitialTab()]),
  );
  const [myTeamModeIntent, setMyTeamModeIntent] = React.useState<{
    readonly mode: SquadViewMode;
    readonly seq: number;
  } | null>(null);
  const [compareOpen, setCompareOpen] = React.useState(false);
  const [compareMode, setCompareMode] = React.useState('MEDIUM_TERM');
  const [syncFeedback, setSyncFeedback] = React.useState<string | null>(null);

  const seasonStateQuery = useSeasonStateQuery();
  const gameweeksQuery = useGameweeksQuery();
  const draftSquadQuery = useDraftSquadQuery();
  const compareMutation = useCompareSquadMutation();
  const manualSyncMutation = useManualSyncMutation();

  const bounds = React.useMemo(
    () =>
      resolveGameweekBounds(
        seasonStateQuery.data,
        gameweeksQuery.data,
        draftSquadQuery.data,
      ),
    [seasonStateQuery.data, gameweeksQuery.data, draftSquadQuery.data],
  );

  const demo = React.useMemo(
    () => resolveDemoMode(seasonStateQuery.data, draftSquadQuery.data),
    [seasonStateQuery.data, draftSquadQuery.data],
  );

  const selectTab = React.useCallback((tab: AppTab) => {
    setActiveTab(tab);
    setVisitedTabs((prev) => {
      if (prev.has(tab)) return prev;
      const next = new Set(prev);
      next.add(tab);
      return next;
    });
    try {
      sessionStorage.setItem(ACTIVE_TAB_STORAGE_KEY, tab);
    } catch {
      // Ignore storage restrictions
    }
    if (typeof window !== 'undefined') {
      const targetHash = `#${tab}`;
      if (window.location.hash !== targetHash) {
        window.history.replaceState(null, '', targetHash);
      }
    }
  }, []);

  React.useEffect(() => {
    const onRouteChange = () => {
      const nextTab =
        parseRouteToTab(window.location.hash) ?? parseRouteToTab(window.location.pathname);
      if (nextTab) {
        setActiveTab(nextTab);
        setVisitedTabs((prev) => {
          if (prev.has(nextTab)) return prev;
          const next = new Set(prev);
          next.add(nextTab);
          return next;
        });
      }
    };
    window.addEventListener('hashchange', onRouteChange);
    window.addEventListener('popstate', onRouteChange);
    return () => {
      window.removeEventListener('hashchange', onRouteChange);
      window.removeEventListener('popstate', onRouteChange);
    };
  }, []);

  const navigateToMyTeamMode = React.useCallback(
    (mode: SquadViewMode) => {
      setMyTeamModeIntent((prev) => ({ mode, seq: (prev?.seq ?? 0) + 1 }));
      selectTab('my-team');
    },
    [selectTab],
  );

  const openSharedCompareDialog = React.useCallback(
    (mode = 'MEDIUM_TERM') => {
      setCompareMode(mode);
      setCompareOpen(true);
      compareMutation.mutate(mode);
    },
    [compareMutation],
  );

  const handleManualSync = async () => {
    setSyncFeedback(null);
    try {
      await manualSyncMutation.mutateAsync();
      setSyncFeedback('Official FPL data synchronised. Any local draft changes were preserved.');
    } catch (err) {
      setSyncFeedback(
        err instanceof Error ? `Sync failed: ${err.message}` : 'Official FPL sync failed.',
      );
    }
  };

  return (
    <div className="min-h-screen pb-10 text-white">
      <TopNavHeader
        activeTab={activeTab}
        onSelectTab={selectTab}
        seasonState={seasonStateQuery.data}
        demo={demo}
        bounds={bounds}
        isSyncing={manualSyncMutation.isPending}
        syncFeedback={syncFeedback}
        onManualSync={() => void handleManualSync()}
      />

      {/* Visited-tab keep-alive: lazy-loads each screen on first visit, then preserves
          My Team selected GW/draft state and Optimizer config/results across tab switches. */}
      {visitedTabs.has('my-team') && (
        <div hidden={activeTab !== 'my-team'} aria-hidden={activeTab !== 'my-team'}>
          <ErrorBoundary fallbackTitle="Unable to render My Team workspace">
            <React.Suspense
              fallback={
                <div className="mx-auto max-w-[var(--workspace-max-width)] px-4 pt-6">
                  <LoadingState
                    label="Loading My Team workspace…"
                    detail="Preparing screen module."
                  />
                </div>
              }
            >
              <LazyMyTeamPage
                embeddedInShell
                initialSquadModeRequest={myTeamModeIntent}
                onOpenOptimalTab={() => selectTab('optimizer')}
                onOpenCompare={() => openSharedCompareDialog('MEDIUM_TERM')}
              />
            </React.Suspense>
          </ErrorBoundary>
        </div>
      )}

      {visitedTabs.has('optimizer') && (
        <div hidden={activeTab !== 'optimizer'} aria-hidden={activeTab !== 'optimizer'}>
          <ErrorBoundary fallbackTitle="Unable to render Theoretical Optimal workspace">
            <React.Suspense
              fallback={
                <div className="mx-auto max-w-[var(--workspace-max-width)] px-4 pt-6">
                  <LoadingState
                    label="Loading Theoretical Optimal workspace…"
                    detail="Preparing screen module."
                  />
                </div>
              }
            >
              <LazyOptimizerPage
                demo={demo}
                bounds={bounds}
                draftSquad={draftSquadQuery.data}
                onOpenActualSquad={() => navigateToMyTeamMode('ACTUAL_FPL')}
                onOpenEditableDraft={() => navigateToMyTeamMode('EDITABLE_DRAFT')}
                onOpenCompare3Squads={(mode) => openSharedCompareDialog(mode)}
              />
            </React.Suspense>
          </ErrorBoundary>
        </div>
      )}

      {visitedTabs.has('mini-league') && (
        <div hidden={activeTab !== 'mini-league'} aria-hidden={activeTab !== 'mini-league'}>
          <ErrorBoundary fallbackTitle="Unable to render Mini-League Strategy workspace">
            <React.Suspense
              fallback={
                <div className="mx-auto max-w-[var(--workspace-max-width)] px-4 pt-6">
                  <LoadingState
                    label="Loading Mini-League Strategy workspace…"
                    detail="Fetching classic league standings, rival squads, and strategic comparisons."
                  />
                </div>
              }
            >
              <LazyMiniLeaguePage
                onOpenMyTeamDraft={() => navigateToMyTeamMode('EDITABLE_DRAFT')}
              />
            </React.Suspense>
          </ErrorBoundary>
        </div>
      )}

      {visitedTabs.has('explorer') && (
        <div hidden={activeTab !== 'explorer'} aria-hidden={activeTab !== 'explorer'}>
          <ErrorBoundary fallbackTitle="Unable to render Player Explorer workspace">
            <React.Suspense
              fallback={
                <div className="mx-auto max-w-[var(--workspace-analytical-max-width)] px-4 pt-6">
                  <LoadingState
                    label="Loading Player Explorer workspace…"
                    detail="Preparing player search, fixture outlook, and leaders module."
                  />
                </div>
              }
            >
              <LazyPlayerExplorerPage demo={demo} />
            </React.Suspense>
          </ErrorBoundary>
        </div>
      )}

      {visitedTabs.has('model-audit') && (
        <div hidden={activeTab !== 'model-audit'} aria-hidden={activeTab !== 'model-audit'}>
          <ErrorBoundary fallbackTitle="Unable to render Model Audit workspace">
            <React.Suspense
              fallback={
                <div className="mx-auto max-w-[var(--workspace-analytical-max-width)] px-4 pt-6">
                  <LoadingState
                    label="Loading Model Audit workspace…"
                    detail="Preparing calibration diagnostics, charts, and role competition audit."
                  />
                </div>
              }
            >
              <LazyModelAuditPage demo={demo} />
            </React.Suspense>
          </ErrorBoundary>
        </div>
      )}

      {/* Single Shared 3-Squad Separation & Comparison Dialog */}
      {compareOpen && (
        <React.Suspense fallback={null}>
          <LazySquadCompareDialog
            open={compareOpen}
            onOpenChange={setCompareOpen}
            data={compareMutation.data}
            isLoading={compareMutation.isPending}
            isError={compareMutation.isError}
            errorMessage={
              compareMutation.error instanceof Error ? compareMutation.error.message : undefined
            }
            onRetry={() => compareMutation.mutate(compareMode)}
            demo={demo}
            bounds={bounds}
          />
        </React.Suspense>
      )}
    </div>
  );
}
