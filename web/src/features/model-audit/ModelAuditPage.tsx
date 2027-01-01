import * as React from 'react';
import { RefreshCw, RotateCcw, Search, X } from 'lucide-react';
import {
  PlayerDetailDialog,
  type PlayerDetailDialogSubject,
} from '@/components/squad/PlayerDetailDialog';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type { DemoModeContext } from '@/features/my-team/utils/myTeamSelectors';
import { cn } from '@/lib/cn';
import { BenchmarkSanityPanel } from './components/BenchmarkSanityPanel';
import { ModelAuditCharts } from './components/ModelAuditCharts';
import { ModelAuditSummaryStrip } from './components/ModelAuditSummaryStrip';
import { RoleAuditTable } from './components/RoleAuditTable';
import {
  useConsensusAuditQuery,
  useProjectionBenchmarkQuery,
} from './hooks/useModelAuditQueries';
import {
  DEFAULT_AUDIT_FILTERS,
  extractClassifications,
  filterAndSortAuditRows,
  summarizeAuditEvidence,
  type AuditFilterState,
  type AuditPositionFilter,
  type AuditSortMode,
} from './utils/auditAnalytics';

const AUDIT_POSITIONS: readonly AuditPositionFilter[] = ['ALL', 'GKP', 'DEF', 'MID', 'FWD'];
const TABLE_BATCH_SIZE = 100;

export interface ModelAuditPageProps {
  readonly demo: DemoModeContext;
}

export default function ModelAuditPage({ demo }: ModelAuditPageProps) {
  const [filters, setFilters] = React.useState<AuditFilterState>(DEFAULT_AUDIT_FILTERS);
  const [visibleLimit, setVisibleLimit] = React.useState<number>(TABLE_BATCH_SIZE);
  const [selectedPlayer, setSelectedPlayer] = React.useState<PlayerDetailDialogSubject | null>(
    null,
  );

  const deferredFilters = React.useDeferredValue(filters);

  const auditQuery = useConsensusAuditQuery();
  const benchmarkQuery = useProjectionBenchmarkQuery();

  const allRows = React.useMemo(() => auditQuery.data ?? [], [auditQuery.data]);
  const summary = React.useMemo(() => summarizeAuditEvidence(allRows), [allRows]);
  const classificationOptions = React.useMemo(() => extractClassifications(allRows), [allRows]);

  const filteredRows = React.useMemo(
    () => filterAndSortAuditRows(allRows, deferredFilters),
    [allRows, deferredFilters],
  );

  React.useEffect(() => {
    setVisibleLimit(TABLE_BATCH_SIZE);
  }, [
    deferredFilters.position,
    deferredFilters.classification,
    deferredFilters.fallbackOnly,
    deferredFilters.search,
    deferredFilters.sortBy,
  ]);

  const visibleRows = React.useMemo(
    () => filteredRows.slice(0, visibleLimit),
    [filteredRows, visibleLimit],
  );
  const hasMore = visibleRows.length < filteredRows.length;

  const filtersActive =
    filters.position !== 'ALL' ||
    filters.classification !== 'ALL' ||
    filters.fallbackOnly ||
    filters.search.trim().length > 0;

  const handleRefresh = () => {
    void auditQuery.refetch();
    void benchmarkQuery.refetch();
  };

  return (
    <main className="mx-auto flex w-full max-w-[var(--workspace-analytical-max-width)] flex-col gap-4 px-4 pt-4">
      {/* Top Header Bar */}
      <section className="fpl-panel rounded-2xl p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-[var(--font-display)] text-lg font-black tracking-tight text-white">
              EXPECTED MINUTES &amp; ROLE COMPETITION AUDIT
            </h2>
            <p className="mt-0.5 text-xs text-slate-400">
              Separates Model Predictions (xMins, availability probabilities, calibrated xP) from
              Consensus Rank Comparison, fallback usage, and Audit Classification.
            </p>
          </div>

          <Button
            variant="primary"
            size="sm"
            loading={auditQuery.isFetching || benchmarkQuery.isFetching}
            onClick={handleRefresh}
          >
            {!(auditQuery.isFetching || benchmarkQuery.isFetching) && (
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Refresh Audit
          </Button>
        </div>
      </section>

      {auditQuery.isPending ? (
        <LoadingState
          label="Loading expected minutes & consensus role audit…"
          detail="Collecting model probabilities, calibration adjustments, fallback indicators, and consensus rank comparisons."
        />
      ) : auditQuery.isError ? (
        <ErrorState
          title="Unable to load model audit data"
          message={
            auditQuery.error instanceof Error
              ? auditQuery.error.message
              : 'Failed to retrieve model audit records.'
          }
          onRetry={() => void auditQuery.refetch()}
        />
      ) : (
        <>
          {/* Honest Evidence Summary Strip */}
          <ModelAuditSummaryStrip summary={summary} />

          {/* Analytical Charts (responding dynamically to active filters) */}
          <ModelAuditCharts
            rows={filteredRows}
            onSelectPlayer={(row) =>
              setSelectedPlayer({
                id: row.id,
                web_name: row.web_name,
                position: row.position,
                team_name: row.team_name,
              })
            }
          />

          {/* Main Role Competition & Consensus Audit Table Panel */}
          <section
            aria-label="Role Competition Audit Table"
            className="fpl-panel rounded-2xl p-4 space-y-3.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              {/* Position Filters */}
              <div
                className="flex flex-wrap items-center gap-1.5"
                role="group"
                aria-label="Filter audit by position"
              >
                {AUDIT_POSITIONS.map((pos) => (
                  <button
                    key={pos}
                    type="button"
                    aria-pressed={filters.position === pos}
                    onClick={() => setFilters({ ...filters, position: pos })}
                    className={cn(
                      'rounded-lg border px-2.5 py-1 text-[11px] font-extrabold uppercase tracking-wider transition-all cursor-pointer',
                      filters.position === pos
                        ? 'border-[#00ff87]/55 bg-[#00ff87]/15 text-[#00ff87]'
                        : 'border-white/10 bg-[#121824] text-slate-400 hover:border-white/20 hover:text-white',
                    )}
                  >
                    {pos}
                  </button>
                ))}
              </div>

              {/* Search, Classification Filter, Fallback Toggle, Sort & Count */}
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative min-w-[190px]">
                  <Search
                    className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    aria-label="Filter audit by player, club, or classification"
                    value={filters.search}
                    onChange={(e) => setFilters({ ...filters, search: e.target.value })}
                    placeholder="Filter player or club..."
                    className="w-full rounded-lg border border-white/12 bg-[#121824] py-1.5 pl-8 pr-7 text-xs font-semibold text-white placeholder:text-slate-500 focus:border-[#00d2ff]/60 focus:outline-none"
                  />
                  {filters.search.length > 0 && (
                    <button
                      type="button"
                      aria-label="Clear audit search"
                      onClick={() => setFilters({ ...filters, search: '' })}
                      className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-white cursor-pointer"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </div>

                <select
                  aria-label="Filter by audit classification"
                  value={filters.classification}
                  onChange={(e) => setFilters({ ...filters, classification: e.target.value })}
                  className="max-w-[230px] rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
                >
                  <option value="ALL">Classification: All</option>
                  {classificationOptions.map((cls) => (
                    <option key={cls} value={cls}>
                      {cls}
                    </option>
                  ))}
                </select>

                <button
                  type="button"
                  aria-pressed={filters.fallbackOnly}
                  onClick={() => setFilters({ ...filters, fallbackOnly: !filters.fallbackOnly })}
                  className={cn(
                    'rounded-lg border px-2.5 py-1.5 text-[11px] font-bold transition-colors cursor-pointer',
                    filters.fallbackOnly
                      ? 'border-amber-400/50 bg-amber-500/15 text-amber-200'
                      : 'border-white/12 bg-[#121824] text-slate-300 hover:border-white/25',
                  )}
                >
                  Fallbacks Only ({summary.fallbackCounts.any})
                </button>

                <select
                  aria-label="Sort audit table"
                  value={filters.sortBy}
                  onChange={(e) =>
                    setFilters({ ...filters, sortBy: e.target.value as AuditSortMode })
                  }
                  className="rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
                >
                  <option value="xp_desc">Sort: Total xP</option>
                  <option value="xmins_desc">Sort: Expected Minutes</option>
                  <option value="gap_desc">Sort: Model Higher vs FPL</option>
                  <option value="gap_asc">Sort: FPL Higher vs Model</option>
                  <option value="price_desc">Sort: Price</option>
                  <option value="adj_desc">Sort: Calibration |Δ|</option>
                </select>

                {filtersActive && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setFilters(DEFAULT_AUDIT_FILTERS)}
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    Reset
                  </Button>
                )}

                <span
                  data-testid="audit-count-badge"
                  className="text-xs font-extrabold text-[#00d2ff] tabular-nums whitespace-nowrap"
                >
                  Showing {filteredRows.length} of {allRows.length}
                </span>
              </div>
            </div>

            {allRows.length === 0 ? (
              <EmptyState
                title="No audit records found"
                description="Run projections or refresh the audit once active player predictions are available."
              />
            ) : filteredRows.length === 0 ? (
              <EmptyState
                title="No audit records match current filters"
                description="Clear the search query, position, classification, or fallback filter to view the audited pool."
                action={
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setFilters(DEFAULT_AUDIT_FILTERS)}
                  >
                    Reset Audit Filters
                  </Button>
                }
              />
            ) : (
              <>
                <RoleAuditTable
                  rows={visibleRows}
                  onSelectPlayer={(row) =>
                    setSelectedPlayer({
                      id: row.id,
                      web_name: row.web_name,
                      position: row.position,
                      team_name: row.team_name,
                    })
                  }
                />

                {hasMore && (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] pt-3 text-xs">
                    <span className="text-slate-400 tabular-nums">
                      Displayed {visibleRows.length} of {filteredRows.length} matching audit
                      records
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => setVisibleLimit((prev) => prev + TABLE_BATCH_SIZE)}
                      >
                        Load +{Math.min(TABLE_BATCH_SIZE, filteredRows.length - visibleRows.length)}{' '}
                        More
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setVisibleLimit(filteredRows.length)}
                      >
                        Show All ({filteredRows.length})
                      </Button>
                    </div>
                  </div>
                )}
              </>
            )}
          </section>

          {/* Known-Player Projection Sanity Benchmark */}
          <BenchmarkSanityPanel
            data={benchmarkQuery.data}
            isLoading={benchmarkQuery.isPending}
            isError={benchmarkQuery.isError}
            errorMessage={
              benchmarkQuery.error instanceof Error ? benchmarkQuery.error.message : undefined
            }
            onRetry={() => void benchmarkQuery.refetch()}
            onSelectPlayer={(p) =>
              setSelectedPlayer({
                id: p.id,
                web_name: p.web_name,
                position: p.position,
                team_name: p.team_name,
              })
            }
          />
        </>
      )}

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
