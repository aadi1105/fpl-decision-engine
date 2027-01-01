import { LayoutGrid, RefreshCw, RotateCcw, Search, Table2, X } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { cn } from '@/lib/cn';
import {
  hasActiveExplorerFilters,
  type ClubOption,
  type ExplorerAvailabilityFilter,
  type ExplorerFilterState,
  type ExplorerPositionFilter,
  type ExplorerSortMode,
  type ExplorerViewMode,
} from '../utils/explorerFilters';

const POSITIONS: readonly { readonly value: ExplorerPositionFilter; readonly label: string }[] = [
  { value: 'ALL', label: 'ALL PLAYERS' },
  { value: 'GKP', label: 'GKP' },
  { value: 'DEF', label: 'DEF' },
  { value: 'MID', label: 'MID' },
  { value: 'FWD', label: 'FWD' },
];

const MAX_PRICE_OPTIONS: readonly { readonly value: string; readonly label: string }[] = [
  { value: 'ANY', label: 'Price: Any' },
  { value: '50', label: 'Max £5.0m' },
  { value: '65', label: 'Max £6.5m' },
  { value: '80', label: 'Max £8.0m' },
  { value: '100', label: 'Max £10.0m' },
  { value: '120', label: 'Max £12.0m' },
];

const AVAILABILITY_OPTIONS: readonly {
  readonly value: ExplorerAvailabilityFilter;
  readonly label: string;
}[] = [
  { value: 'ALL', label: 'Status: All' },
  { value: 'AVAILABLE', label: 'Available Only' },
  { value: 'DOUBTFUL', label: 'Doubtful / Flagged' },
  { value: 'UNAVAILABLE', label: 'Injured / Out' },
];

const SORT_OPTIONS: readonly { readonly value: ExplorerSortMode; readonly label: string }[] = [
  { value: 'xp_desc', label: 'Sort: Expected Points (xP)' },
  { value: 'price_desc', label: 'Sort: Price (High → Low)' },
  { value: 'price_asc', label: 'Sort: Price (Low → High)' },
  { value: 'xmins_desc', label: 'Sort: Expected Minutes (xMins)' },
  { value: 'points_desc', label: 'Sort: Season Total Points' },
  { value: 'value_desc', label: 'Sort: Value (xP / £m)' },
  { value: 'xg_desc', label: 'Sort: Season xG' },
  { value: 'xa_desc', label: 'Sort: Season xA' },
  { value: 'gw_pts_desc', label: 'Sort: Current GW Actual Pts' },
];

export interface ExplorerFilterBarProps {
  readonly filters: ExplorerFilterState;
  readonly onChangeFilters: (next: ExplorerFilterState) => void;
  readonly onResetFilters: () => void;
  readonly viewMode: ExplorerViewMode;
  readonly onChangeViewMode: (mode: ExplorerViewMode) => void;
  readonly clubOptions: readonly ClubOption[];
  readonly totalPoolCount: number;
  readonly isFetching: boolean;
  readonly onRefresh: () => void;
}

export function ExplorerFilterBar({
  filters,
  onChangeFilters,
  onResetFilters,
  viewMode,
  onChangeViewMode,
  clubOptions,
  totalPoolCount,
  isFetching,
  onRefresh,
}: ExplorerFilterBarProps) {
  const filtersActive = hasActiveExplorerFilters(filters);

  return (
    <section className="fpl-panel rounded-2xl p-4 space-y-3.5">
      {/* Header Row: Title + Primary Search + Refresh */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-[var(--font-display)] text-lg font-black tracking-tight text-white">
            PLAYER EXPLORER &amp; RESEARCH TOOL
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            Search all {totalPoolCount > 0 ? totalPoolCount : 'eligible'} players, compare model
            projections alongside observed season stats, and inspect upcoming fixture runways.
          </p>
        </div>

        <div className="flex flex-1 flex-wrap items-center justify-end gap-2 min-w-[260px]">
          {/* Search Input */}
          <div className="relative flex-1 min-w-[210px] max-w-[420px]">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search player name or club"
              value={filters.search}
              onChange={(e) => onChangeFilters({ ...filters, search: e.target.value })}
              placeholder="Search player name or club..."
              className="w-full rounded-xl border border-white/12 bg-[#121824] py-2 pl-9 pr-8 text-xs font-semibold text-white placeholder:text-slate-500 focus:border-[#00d2ff]/60 focus:outline-none"
            />
            {filters.search.length > 0 && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => onChangeFilters({ ...filters, search: '' })}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-white/10 hover:text-white cursor-pointer"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>

          <Button
            variant="secondary"
            size="sm"
            loading={isFetching}
            onClick={onRefresh}
            title="Refresh player pool and current gameweek leaders"
          >
            {!isFetching && <RefreshCw className="h-3.5 w-3.5 text-[#00d2ff]" aria-hidden="true" />}
            Refresh
          </Button>
        </div>
      </div>

      {/* Filter & Sort Controls Row */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-white/[0.07] pt-3">
        {/* Position Pills */}
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by position">
          {POSITIONS.map((pos) => {
            const active = filters.position === pos.value;
            return (
              <button
                key={pos.value}
                type="button"
                aria-pressed={active}
                onClick={() => onChangeFilters({ ...filters, position: pos.value })}
                className={cn(
                  'rounded-lg border px-2.5 py-1.5 text-[11px] font-extrabold uppercase tracking-wider transition-all cursor-pointer',
                  active
                    ? 'border-[#00ff87]/55 bg-[#00ff87]/15 text-[#00ff87]'
                    : 'border-white/10 bg-[#121824] text-slate-400 hover:border-white/20 hover:text-white',
                )}
              >
                {pos.label}
              </button>
            );
          })}
        </div>

        {/* Club, Price, Availability, Sort & View Toggle */}
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter by club"
            value={filters.club}
            onChange={(e) => onChangeFilters({ ...filters, club: e.target.value })}
            className="rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
          >
            <option value="ALL">Club: All ({clubOptions.length})</option>
            {clubOptions.map((club) => (
              <option key={club.code} value={club.code}>
                {club.label}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by maximum price"
            value={filters.maxPriceTenths === null ? 'ANY' : String(filters.maxPriceTenths)}
            onChange={(e) =>
              onChangeFilters({
                ...filters,
                maxPriceTenths: e.target.value === 'ANY' ? null : Number(e.target.value),
              })
            }
            className="rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
          >
            {MAX_PRICE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by availability"
            value={filters.availability}
            onChange={(e) =>
              onChangeFilters({
                ...filters,
                availability: e.target.value as ExplorerAvailabilityFilter,
              })
            }
            className="rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
          >
            {AVAILABILITY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <select
            aria-label="Sort players"
            value={filters.sortMode}
            onChange={(e) =>
              onChangeFilters({ ...filters, sortMode: e.target.value as ExplorerSortMode })
            }
            className="rounded-lg border border-white/12 bg-[#121824] px-2.5 py-1.5 text-xs font-semibold text-slate-200 focus:border-[#00d2ff]/60 focus:outline-none"
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          {filtersActive && (
            <Button variant="ghost" size="sm" onClick={onResetFilters}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Reset
            </Button>
          )}

          {/* Cards / Table View Toggle */}
          <div
            className="inline-flex rounded-lg border border-white/12 bg-[#0d1422] p-0.5"
            role="group"
            aria-label="Results presentation"
          >
            <button
              type="button"
              aria-pressed={viewMode === 'cards'}
              onClick={() => onChangeViewMode('cards')}
              className={cn(
                'inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-bold transition-colors cursor-pointer',
                viewMode === 'cards'
                  ? 'bg-white/12 text-white'
                  : 'text-slate-400 hover:text-slate-200',
              )}
            >
              <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
              Cards
            </button>
            <button
              type="button"
              aria-pressed={viewMode === 'table'}
              onClick={() => onChangeViewMode('table')}
              className={cn(
                'inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-bold transition-colors cursor-pointer',
                viewMode === 'table'
                  ? 'bg-white/12 text-white'
                  : 'text-slate-400 hover:text-slate-200',
              )}
            >
              <Table2 className="h-3.5 w-3.5" aria-hidden="true" />
              Table
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
