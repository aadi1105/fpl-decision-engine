import * as React from 'react';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type {
  ApplyDraftLineupRequest,
  SquadPlayer,
  SquadViewMode,
  TransferPlanHorizonMode,
  TransferPlanStrategy,
} from '@/types/domain';
import { DraftStatusBanners } from './components/DraftStatusBanners';
import { PlayerActionDialog } from './components/PlayerActionDialog';
import { RecommendationPanel } from './components/RecommendationPanel';
import { ResetDraftDialog } from './components/ResetDraftDialog';
import { ScoreboardStrip } from './components/ScoreboardStrip';
import { SeasonChipsSection } from './components/SeasonChipsSection';
import { SeasonGameweekLog } from './components/SeasonGameweekLog';
import { SquadControlBar } from './components/SquadControlBar';
import { SquadPitchPanel } from './components/SquadPitchPanel';
import { TopNavHeader } from './components/TopNavHeader';
import {
  useApplyDraftLineupMutation,
  useApplyDraftPlanMutation,
  useCompareSquadMutation,
  useDraftSquadQuery,
  useGameweeksQuery,
  useGameweekSnapshotQuery,
  useLineupIntelligenceQuery,
  useManualSyncMutation,
  useOfficialSquadQuery,
  useResetDraftMutation,
  useSeasonHistoryQuery,
  useSeasonStateQuery,
  useTransferPlannerQuery,
  useUndoDraftTransferMutation,
  useUpdateUserSquadMutation,
} from './hooks/useMyTeamQueries';
import {
  resolveCanonicalGwStatus,
  resolveDemoMode,
  resolveGameweekBounds,
  resolveIsOfficialSnapshotView,
} from './utils/myTeamSelectors';

const LazyEditDraftSquadDialog = React.lazy(() =>
  import('./components/EditDraftSquadDialog').then((m) => ({ default: m.EditDraftSquadDialog })),
);
const LazySquadCompareDialog = React.lazy(() =>
  import('./components/SquadCompareDialog').then((m) => ({ default: m.SquadCompareDialog })),
);

const SELECTED_GW_STORAGE_KEY = 'fpl_react_selected_gw';

function readStoredGameweek(): number | null {
  try {
    const raw = sessionStorage.getItem(SELECTED_GW_STORAGE_KEY);
    if (!raw) return null;
    const parsed = Number.parseInt(raw, 10);
    return Number.isFinite(parsed) && parsed >= 1 && parsed <= 38 ? parsed : null;
  } catch {
    return null;
  }
}

function writeStoredGameweek(gw: number): void {
  try {
    sessionStorage.setItem(SELECTED_GW_STORAGE_KEY, String(gw));
  } catch {
    // Ignore storage quota / private-mode restrictions
  }
}

export interface MyTeamPageProps {
  /** When hosted inside AppShell, header & compare dialog are managed at shell level. */
  readonly embeddedInShell?: boolean;
  readonly initialSquadModeRequest?: { readonly mode: SquadViewMode; readonly seq: number } | null;
  readonly onOpenOptimalTab?: () => void;
  readonly onOpenCompare?: () => void;
}

export function MyTeamPage({
  embeddedInShell = false,
  initialSquadModeRequest = null,
  onOpenOptimalTab,
  onOpenCompare,
}: MyTeamPageProps = {}) {
  // Server-owned queries (TanStack Query)
  const seasonStateQuery = useSeasonStateQuery();
  const gameweeksQuery = useGameweeksQuery();
  const draftSquadQuery = useDraftSquadQuery();
  const officialSquadQuery = useOfficialSquadQuery();
  const seasonHistoryQuery = useSeasonHistoryQuery();

  const bounds = React.useMemo(
    () =>
      resolveGameweekBounds(
        seasonStateQuery.data,
        gameweeksQuery.data,
        draftSquadQuery.data,
      ),
    [seasonStateQuery.data, gameweeksQuery.data, draftSquadQuery.data],
  );

  // Local UI state (cleanly separated from server state)
  const [selectedGw, setSelectedGw] = React.useState<number | null>(() => readStoredGameweek());
  const [activePlayerModal, setActivePlayerModal] = React.useState<{
    player: SquadPlayer;
    isStarter: boolean;
  } | null>(null);
  const [resetDialogOpen, setResetDialogOpen] = React.useState(false);
  const [standaloneCompareOpen, setStandaloneCompareOpen] = React.useState(false);
  const [editDraftDialogOpen, setEditDraftDialogOpen] = React.useState(false);
  const [syncFeedback, setSyncFeedback] = React.useState<string | null>(null);
  const [plannerMode, setPlannerMode] = React.useState<TransferPlanHorizonMode>('MEDIUM_TERM');
  const [includeHits, setIncludeHits] = React.useState(true);
  const [applyPlanFeedback, setApplyPlanFeedback] = React.useState<string | null>(null);
  const [applyLineupFeedback, setApplyLineupFeedback] = React.useState<string | null>(null);

  // Honor navigation intents coming from the Theoretical Optimal tab (Actual vs Editable Draft)
  const lastHandledModeSeqRef = React.useRef<number>(0);
  React.useEffect(() => {
    if (!initialSquadModeRequest) return;
    if (initialSquadModeRequest.seq === lastHandledModeSeqRef.current) return;
    lastHandledModeSeqRef.current = initialSquadModeRequest.seq;
    const targetGw =
      initialSquadModeRequest.mode === 'ACTUAL_FPL' ? bounds.confirmedGw : bounds.actionableGw;
    setSelectedGw(targetGw);
    writeStoredGameweek(targetGw);
  }, [initialSquadModeRequest, bounds.confirmedGw, bounds.actionableGw]);

  // Initialize selected GW once gameweek bounds arrive
  const effectiveGw = selectedGw ?? bounds.actionableGw;
  React.useEffect(() => {
    if (selectedGw !== null) return;
    if (seasonStateQuery.data || gameweeksQuery.data || draftSquadQuery.data) {
      setSelectedGw(bounds.actionableGw);
    }
  }, [
    selectedGw,
    seasonStateQuery.data,
    gameweeksQuery.data,
    draftSquadQuery.data,
    bounds.actionableGw,
  ]);

  const gameweeks = gameweeksQuery.data ?? [];
  const selectedGwObj = gameweeks.find((g) => g.id === effectiveGw);
  const selectedGwStatus = resolveCanonicalGwStatus(selectedGwObj);
  const isViewingLiveGw = selectedGwStatus === 'LIVE' && effectiveGw === bounds.activeGw;

  const snapshotQuery = useGameweekSnapshotQuery(effectiveGw, isViewingLiveGw);

  const activeSquad =
    snapshotQuery.data ??
    (effectiveGw >= bounds.actionableGw ? draftSquadQuery.data : officialSquadQuery.data) ??
    draftSquadQuery.data ??
    null;

  const isOfficialSnapshotView = resolveIsOfficialSnapshotView(
    snapshotQuery.data ?? activeSquad,
    effectiveGw,
    bounds.actionableGw,
  );
  const activeMode: SquadViewMode = isOfficialSnapshotView ? 'ACTUAL_FPL' : 'EDITABLE_DRAFT';

  const demo = React.useMemo(
    () => resolveDemoMode(seasonStateQuery.data, draftSquadQuery.data ?? activeSquad),
    [seasonStateQuery.data, draftSquadQuery.data, activeSquad],
  );

  const useDraftForRecommendation = Boolean(
    draftSquadQuery.data?.is_local_draft && effectiveGw >= bounds.actionableGw,
  );
  const plannerQuery = useTransferPlannerQuery(
    bounds.actionableGw,
    useDraftForRecommendation,
    plannerMode,
    includeHits,
  );
  const lineupQuery = useLineupIntelligenceQuery(
    bounds.actionableGw,
    !isOfficialSnapshotView,
  );

  // Mutations
  const applyDraftPlanMutation = useApplyDraftPlanMutation();
  const applyDraftLineupMutation = useApplyDraftLineupMutation();
  const undoTransferMutation = useUndoDraftTransferMutation();
  const resetDraftMutation = useResetDraftMutation();
  const compareMutation = useCompareSquadMutation();
  const updateSquadMutation = useUpdateUserSquadMutation();
  const manualSyncMutation = useManualSyncMutation();

  const handleApplyLineupRecommendation = async (payload: ApplyDraftLineupRequest) => {
    setApplyLineupFeedback(null);
    applyDraftLineupMutation.reset();
    try {
      await applyDraftLineupMutation.mutateAsync(payload);
      setApplyLineupFeedback(
        'Applied recommended XI, captaincy & bench order to Editable Draft. Actual Squad untouched.',
      );
    } catch {
      // Error surfaced cleanly inside LineupIntelligenceSection
    }
  };

  const handleApplyPlannerStrategy = async (plan: TransferPlanStrategy) => {
    if (!plan.transfers.length) return;
    setApplyPlanFeedback(null);
    applyDraftPlanMutation.reset();
    try {
      await applyDraftPlanMutation.mutateAsync({
        transfers: plan.transfers.map((leg) => ({
          player_out_id: leg.player_out.id,
          player_in_id: leg.player_in.id,
        })),
        starter_ids: plan.resulting_starter_ids.length === 11 ? plan.resulting_starter_ids : undefined,
        captain_id: plan.captain?.id ?? undefined,
        vice_captain_id: plan.vice_captain?.id ?? undefined,
      });
      setApplyPlanFeedback(
        `Applied ${plan.strategy_label} (${plan.num_transfers} transfer${plan.num_transfers > 1 ? 's' : ''}) to Editable Draft. Actual Squad untouched.`,
      );
    } catch {
      // Error surfaced cleanly inside RecommendationPanel
    }
  };

  const handleSelectGw = (gw: number) => {
    setSelectedGw(gw);
    writeStoredGameweek(gw);
  };

  const handleSwitchMode = (mode: SquadViewMode) => {
    const targetGw = mode === 'ACTUAL_FPL' ? bounds.confirmedGw : bounds.actionableGw;
    handleSelectGw(targetGw);
  };

  const handleOpenCompare = () => {
    if (onOpenCompare) {
      onOpenCompare();
      return;
    }
    setStandaloneCompareOpen(true);
    compareMutation.mutate('MEDIUM_TERM');
  };

  const handleConfirmReset = async () => {
    try {
      await resetDraftMutation.mutateAsync();
      setResetDialogOpen(false);
    } catch {
      // Displayed inside ResetDraftDialog
    }
  };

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

  const isDraftModified = Boolean(draftSquadQuery.data?.is_local_draft);
  const canUndoTransfer = Boolean(
    activeSquad?.can_undo_draft_transfer || draftSquadQuery.data?.can_undo_draft_transfer,
  );
  const isStaleVsOfficial =
    !isOfficialSnapshotView &&
    Boolean(
      activeSquad?.draft_based_on_older_official ||
        draftSquadQuery.data?.draft_based_on_older_official,
    );

  // Consolidated stale-banner rule: hide top-toolbar Reset Draft when stale warning banner is visible
  const showToolbarResetBtn =
    !isOfficialSnapshotView && !isStaleVsOfficial && (isDraftModified || canUndoTransfer);

  const isInitialLoading =
    !activeSquad && (snapshotQuery.isPending || draftSquadQuery.isPending);
  const loadError =
    !activeSquad && (snapshotQuery.isError || draftSquadQuery.isError)
      ? ((snapshotQuery.error ?? draftSquadQuery.error) instanceof Error
          ? (snapshotQuery.error ?? draftSquadQuery.error)?.message
          : 'Unable to load squad data from backend.')
      : null;

  return (
    <div className={embeddedInShell ? 'text-white' : 'min-h-screen pb-10 text-white'}>
      {!embeddedInShell && (
        <TopNavHeader
          activeTab="my-team"
          onSelectTab={(tab) => {
            if (tab === 'optimizer') {
              onOpenOptimalTab?.();
            }
          }}
          seasonState={seasonStateQuery.data}
          demo={demo}
          bounds={bounds}
          isSyncing={manualSyncMutation.isPending}
          syncFeedback={syncFeedback}
          onManualSync={() => void handleManualSync()}
        />
      )}

      <main className="mx-auto flex max-w-[var(--workspace-max-width)] flex-col gap-3.5 px-3 pt-3 sm:px-5 lg:px-6 xl:px-8">
        {/* 1. Control Ribbon: 3-Squad Mode Switcher, GW Strip, Actions */}
        <SquadControlBar
          demo={demo}
          bounds={bounds}
          activeMode={activeMode}
          isDraftModified={isDraftModified}
          showToolbarResetBtn={showToolbarResetBtn}
          selectedGw={effectiveGw}
          gameweeks={gameweeks}
          selectedGwStatus={selectedGwStatus}
          onSwitchMode={handleSwitchMode}
          onOpenOptimalTab={() => {
            if (onOpenOptimalTab) onOpenOptimalTab();
            else handleOpenCompare();
          }}
          onSelectGw={handleSelectGw}
          onOpenEditDraft={() => setEditDraftDialogOpen(true)}
          onOpenResetDraft={() => {
            resetDraftMutation.reset();
            setResetDialogOpen(true);
          }}
          onOpenCompare={handleOpenCompare}
        />

        {/* 2. Consolidated Stale-Draft Warning & Conditional Draft Diff Banner */}
        <DraftStatusBanners
          isOfficialSnapshotView={isOfficialSnapshotView}
          draftSquad={draftSquadQuery.data}
          activeSquad={activeSquad}
          demo={demo}
          bounds={bounds}
          isUndoing={undoTransferMutation.isPending}
          onOpenResetDraft={() => {
            resetDraftMutation.reset();
            setResetDialogOpen(true);
          }}
          onViewOfficial={() => handleSwitchMode('ACTUAL_FPL')}
          onOpenDraft={() => handleSwitchMode('EDITABLE_DRAFT')}
          onUndoLastTransfer={() => void undoTransferMutation.mutate()}
        />

        {/* Snapshot Error Notice (if a specific GW failed while cached data exists) */}
        {snapshotQuery.isError && activeSquad && (
          <ErrorState
            compact
            title={`Gameweek ${effectiveGw} snapshot unavailable`}
            message={
              snapshotQuery.error instanceof Error
                ? snapshotQuery.error.message
                : 'Could not load selected Gameweek snapshot.'
            }
            onRetry={() => void snapshotQuery.refetch()}
          />
        )}

        {isInitialLoading ? (
          <LoadingState
            label="Loading My Team workspace…"
            detail="Fetching authoritative squad, projections, and gameweek history from FastAPI."
          />
        ) : loadError || !activeSquad ? (
          <ErrorState
            title="Unable to load My Team"
            message={loadError ?? 'Squad payload unavailable.'}
            onRetry={() => {
              void draftSquadQuery.refetch();
              void snapshotQuery.refetch();
            }}
          />
        ) : (
          <>
            {/* 3. Broadcast Scoreboard Strip */}
            <ScoreboardStrip
              squad={activeSquad}
              draftSquad={draftSquadQuery.data}
              seasonHistory={seasonHistoryQuery.data}
              demo={demo}
              bounds={bounds}
              selectedGw={effectiveGw}
            />

            {/* 4. Main Adaptive Two-Column Operational Workspace: Hero Pitch + Manager Briefing Rail */}
            <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_396px] 2xl:grid-cols-[minmax(0,1fr)_444px]">
              <SquadPitchPanel
                squad={activeSquad}
                draftSquad={draftSquadQuery.data}
                officialSquad={officialSquadQuery.data}
                isOfficialSnapshotView={isOfficialSnapshotView}
                demo={demo}
                bounds={bounds}
                selectedGw={effectiveGw}
                onSelectPlayer={(player, isStarter) =>
                  setActivePlayerModal({ player, isStarter })
                }
              />

              <div className="flex flex-col gap-3.5">
                <RecommendationPanel
                  planner={plannerQuery.data}
                  isLoading={plannerQuery.isPending}
                  isFetching={plannerQuery.isFetching}
                  isError={plannerQuery.isError}
                  errorMessage={
                    plannerQuery.error instanceof Error
                      ? plannerQuery.error.message
                      : undefined
                  }
                  onRetry={() => void plannerQuery.refetch()}
                  horizonMode={plannerMode}
                  onChangeHorizonMode={(mode) => {
                    setApplyPlanFeedback(null);
                    setPlannerMode(mode);
                  }}
                  includeHits={includeHits}
                  onToggleIncludeHits={(next) => {
                    setApplyPlanFeedback(null);
                    setIncludeHits(next);
                  }}
                  isApplyingPlan={applyDraftPlanMutation.isPending}
                  applyPlanError={
                    applyDraftPlanMutation.error instanceof Error
                      ? applyDraftPlanMutation.error.message
                      : null
                  }
                  applyPlanSuccessMessage={applyPlanFeedback}
                  onApplyPlan={(plan) => void handleApplyPlannerStrategy(plan)}
                  lineupIntelligence={lineupQuery.data}
                  isLineupLoading={lineupQuery.isPending}
                  isLineupError={lineupQuery.isError}
                  lineupErrorMessage={
                    lineupQuery.error instanceof Error ? lineupQuery.error.message : undefined
                  }
                  onRetryLineup={() => void lineupQuery.refetch()}
                  isApplyingLineup={applyDraftLineupMutation.isPending}
                  applyLineupError={
                    applyDraftLineupMutation.error instanceof Error
                      ? applyDraftLineupMutation.error.message
                      : null
                  }
                  applyLineupSuccessMessage={applyLineupFeedback}
                  onApplyLineup={(payload) => void handleApplyLineupRecommendation(payload)}
                  onSwitchToEditableDraft={() => handleSwitchMode('EDITABLE_DRAFT')}
                  activeSquad={activeSquad}
                  draftSquad={draftSquadQuery.data}
                  officialSquad={officialSquadQuery.data}
                  isOfficialSnapshotView={isOfficialSnapshotView}
                  demo={demo}
                  bounds={bounds}
                />

                {/* Season Chips docked directly in briefing rail on xl+ desktop, stacked naturally on phone/tablet */}
                <SeasonChipsSection seasonHistory={seasonHistoryQuery.data} demo={demo} />
              </div>
            </div>

            {/* 5. Season Gameweek Log */}
            <SeasonGameweekLog
              seasonHistory={seasonHistoryQuery.data}
              selectedGw={effectiveGw}
              onSelectGw={handleSelectGw}
            />
          </>
        )}
      </main>

      {/* Modals & Workflows */}
      <PlayerActionDialog
        open={activePlayerModal !== null}
        onOpenChange={(open) => {
          if (!open) setActivePlayerModal(null);
        }}
        player={activePlayerModal?.player ?? null}
        isStarter={activePlayerModal?.isStarter ?? true}
        isOfficialSnapshotView={isOfficialSnapshotView}
        draftSquad={draftSquadQuery.data}
        demo={demo}
        bounds={bounds}
        selectedGw={effectiveGw}
        onSwitchToEditableDraft={() => handleSwitchMode('EDITABLE_DRAFT')}
      />

      <ResetDraftDialog
        open={resetDialogOpen}
        onOpenChange={setResetDialogOpen}
        draftSquad={draftSquadQuery.data}
        officialSquad={officialSquadQuery.data}
        demo={demo}
        bounds={bounds}
        isPending={resetDraftMutation.isPending}
        errorMessage={
          resetDraftMutation.error instanceof Error ? resetDraftMutation.error.message : null
        }
        onConfirmReset={() => void handleConfirmReset()}
      />

      {!embeddedInShell && standaloneCompareOpen && (
        <React.Suspense fallback={null}>
          <LazySquadCompareDialog
            open={standaloneCompareOpen}
            onOpenChange={setStandaloneCompareOpen}
            data={compareMutation.data}
            isLoading={compareMutation.isPending}
            isError={compareMutation.isError}
            errorMessage={
              compareMutation.error instanceof Error ? compareMutation.error.message : undefined
            }
            onRetry={() => compareMutation.mutate('MEDIUM_TERM')}
            demo={demo}
            bounds={bounds}
          />
        </React.Suspense>
      )}

      {editDraftDialogOpen && (
        <React.Suspense fallback={null}>
          <LazyEditDraftSquadDialog
            open={editDraftDialogOpen}
            onOpenChange={setEditDraftDialogOpen}
            draftSquad={draftSquadQuery.data}
            actionableGw={bounds.actionableGw}
            isSaving={updateSquadMutation.isPending}
            saveError={
              updateSquadMutation.error instanceof Error ? updateSquadMutation.error.message : null
            }
            onSave={(payload) => {
              updateSquadMutation.mutate(payload, {
                onSuccess: () => {
                  setEditDraftDialogOpen(false);
                  handleSwitchMode('EDITABLE_DRAFT');
                },
              });
            }}
          />
        </React.Suspense>
      )}
    </div>
  );
}

export default MyTeamPage;
