import * as React from 'react';
import {
  PlayerDetailDialog,
  type PlayerDetailDialogSubject,
} from '@/components/squad/PlayerDetailDialog';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type { DemoModeContext } from '@/features/my-team/utils/myTeamSelectors';
import { CurrentGwLeadersPanel } from './components/CurrentGwLeadersPanel';
import { ExplorerFilterBar } from './components/ExplorerFilterBar';
import { ExplorerPlayerCard } from './components/ExplorerPlayerCard';
import { ExplorerPlayerTable } from './components/ExplorerPlayerTable';
import {
  useCurrentGwLeadersQuery,
  useExplorerPlayersQuery,
} from './hooks/usePlayerExplorerQueries';
import {
  DEFAULT_EXPLORER_FILTERS,
  extractClubOptions,
  filterAndSortExplorerPlayers,
  type ExplorerFilterState,
  type ExplorerViewMode,
} from './utils/explorerFilters';

const PAGE_BATCH_SIZE = 60;

export interface PlayerExplorerPageProps {
  readonly demo: DemoModeContext;
}

export default function PlayerExplorerPage({ demo }: PlayerExplorerPageProps) {
  const [filters, setFilters] = React.useState<ExplorerFilterState>(DEFAULT_EXPLORER_FILTERS);
  const [viewMode, setViewMode] = React.useState<ExplorerViewMode>('cards');
  const [leaderLimit, setLeaderLimit] = React.useState<5 | 10>(5);
  const [visibleLimit, setVisibleLimit] = React.useState<number>(PAGE_BATCH_SIZE);
  const [expandedIds, setExpandedIds] = React.useState<ReadonlySet<number>>(() => new Set());
  const [selectedPlayer, setSelectedPlayer] = React.useState<PlayerDetailDialogSubject | null>(
    null,
  );

  // Defer search/filter updates so typing stays instantaneously responsive across 600+ players
  const deferredFilters = React.useDeferredValue(filters);

  const explorerQuery = useExplorerPlayersQuery();
  const leadersQuery = useCurrentGwLeadersQuery(10);

  const allPlayers = React.useMemo(() => explorerQuery.data ?? [], [explorerQuery.data]);
  const clubOptions = React.useMemo(() => extractClubOptions(allPlayers), [allPlayers]);

  const filteredPlayers = React.useMemo(
    () => filterAndSortExplorerPlayers(allPlayers, deferredFilters),
    [allPlayers, deferredFilters],
  );

  // Reset incremental display window when filter criteria change
  React.useEffect(() => {
    setVisibleLimit(PAGE_BATCH_SIZE);
  }, [
    deferredFilters.search,
    deferredFilters.position,
    deferredFilters.club,
    deferredFilters.maxPriceTenths,
    deferredFilters.availability,
    deferredFilters.sortMode,
  ]);

  const visiblePlayers = React.useMemo(
    () => filteredPlayers.slice(0, visibleLimit),
    [filteredPlayers, visibleLimit],
  );

  const hasMore = visiblePlayers.length < filteredPlayers.length;

  const toggleExpandPlayer = React.useCallback((playerId: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(playerId)) next.delete(playerId);
      else next.add(playerId);
      return next;
    });
  }, []);

  const handleRefresh = () => {
    void explorerQuery.refetch();
    void leadersQuery.refetch();
  };

  return (
    <main className="mx-auto flex w-full max-w-[var(--workspace-analytical-max-width)] flex-col gap-4 px-4 pt-4">
      <ExplorerFilterBar
        filters={filters}
        onChangeFilters={setFilters}
        onResetFilters={() => setFilters(DEFAULT_EXPLORER_FILTERS)}
        viewMode={viewMode}
        onChangeViewMode={setViewMode}
        clubOptions={clubOptions}
        totalPoolCount={allPlayers.length}
        isFetching={explorerQuery.isFetching || leadersQuery.isFetching}
        onRefresh={handleRefresh}
      />

      <CurrentGwLeadersPanel
        data={leadersQuery.data}
        isLoading={leadersQuery.isPending}
        isError={leadersQuery.isError}
        errorMessage={leadersQuery.error instanceof Error ? leadersQuery.error.message : undefined}
        onRetry={() => void leadersQuery.refetch()}
        leaderLimit={leaderLimit}
        onChangeLimit={setLeaderLimit}
        onSelectPlayer={(leader) =>
          setSelectedPlayer({
            id: leader.id,
            web_name: leader.web_name,
            position: leader.position,
            team_name: leader.team_name,
          })
        }
      />

      {/* Full Player Database Results */}
      <section aria-label="Player Database" className="fpl-panel rounded-2xl p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="font-[var(--font-display)] text-base font-extrabold tracking-tight text-white">
              PLAYER DATABASE
            </h3>
            <p className="text-[11px] text-slate-400">
              Click any player for full fixture runway, model projections, observed season stats
              &amp; gameweek history.
            </p>
          </div>
          <div
            data-testid="explorer-count-badge"
            className="text-xs font-extrabold text-[#00d2ff] tabular-nums"
          >
            {explorerQuery.isPending
              ? 'Loading players…'
              : `Showing ${filteredPlayers.length} of ${allPlayers.length} Players`}
          </div>
        </div>

        {explorerQuery.isPending ? (
          <LoadingState
            label="Loading complete player database…"
            detail="Fetching eligible Premier League players, upcoming fixtures, and next-GW projections."
          />
        ) : explorerQuery.isError ? (
          <ErrorState
            title="Unable to load player database"
            message={
              explorerQuery.error instanceof Error
                ? explorerQuery.error.message
                : 'Failed to load players from the backend.'
            }
            onRetry={() => void explorerQuery.refetch()}
          />
        ) : filteredPlayers.length === 0 ? (
          <EmptyState
            title="No players match current filters"
            description="Try broadening your search query, clearing club or price limits, or switching availability filters."
            action={
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setFilters(DEFAULT_EXPLORER_FILTERS)}
              >
                Reset All Filters
              </Button>
            }
          />
        ) : (
          <>
            {viewMode === 'cards' ? (
              <div
                className="grid gap-2.5"
                style={{
                  gridTemplateColumns:
                    'repeat(auto-fill, minmax(var(--explorer-card-min), 1fr))',
                }}
              >
                {visiblePlayers.map((player) => (
                  <ExplorerPlayerCard
                    key={player.id}
                    player={player}
                    isExpanded={expandedIds.has(player.id)}
                    onToggleExpand={toggleExpandPlayer}
                    onSelectPlayer={(p) =>
                      setSelectedPlayer({
                        id: p.id,
                        web_name: p.web_name,
                        position: p.position ?? p.element_type,
                        team_name: p.team_name,
                      })
                    }
                  />
                ))}
              </div>
            ) : (
              <ExplorerPlayerTable
                players={visiblePlayers}
                onSelectPlayer={(p) =>
                  setSelectedPlayer({
                    id: p.id,
                    web_name: p.web_name,
                    position: p.position ?? p.element_type,
                    team_name: p.team_name,
                  })
                }
              />
            )}

            {hasMore && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] pt-3 text-xs">
                <span className="text-slate-400 tabular-nums">
                  Displayed {visiblePlayers.length} of {filteredPlayers.length} matching players
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setVisibleLimit((prev) => prev + PAGE_BATCH_SIZE)}
                  >
                    Load +{Math.min(PAGE_BATCH_SIZE, filteredPlayers.length - visiblePlayers.length)}{' '}
                    More
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setVisibleLimit(filteredPlayers.length)}
                  >
                    Show All ({filteredPlayers.length})
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </section>

      {/* Shared Player Profile Modal (Reusing Milestone 2 PlayerProfileView) */}
      <PlayerDetailDialog
        open={selectedPlayer !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedPlayer(null);
        }}
        player={selectedPlayer}
        demo={demo}
      />
    </main>
  );
}
