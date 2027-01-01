import * as React from 'react';
import { BarChart2, Search, X } from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { cn } from '@/lib/cn';
import { resolveClubKitAsset } from '@/lib/kits';
import type { PositionCode } from '@/types/domain';
import {
  computeHorizonGwsForMode,
  getModeMetadata,
  type DiagnosticsRow,
  type OptimizationMode,
} from '../types';

type PositionFilter = 'ALL' | PositionCode;
type DiagnosticsSort = 'weighted_xp' | 'total_xp' | 'price' | 'xMins' | 'xp_per_m';
type SelectionScope = 'ALL' | 'SELECTED' | 'EXCLUDED';

const POSITION_FILTERS: readonly PositionFilter[] = ['ALL', 'GKP', 'DEF', 'MID', 'FWD'];

export interface HorizonDiagnosticsPanelProps {
  readonly mode: OptimizationMode;
  readonly nextActionableGw: number | null;
  readonly rows?: readonly DiagnosticsRow[] | null;
  readonly optimalPlayerIds?: ReadonlySet<number> | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly onSelectRow: (row: DiagnosticsRow) => void;
}

function readGwCell(
  row: DiagnosticsRow,
  gw: number | undefined,
  idx: number,
): { readonly opp: string; readonly val: string } {
  const record = row as Record<string, unknown>;
  const oppByGw = gw !== undefined ? record[`gw${gw}_opponent`] : undefined;
  const oppByIdx = record[`gw${idx}_opponent`];
  const opp = String(oppByGw ?? oppByIdx ?? (idx === 0 ? (row.opponent ?? '-') : '-'));

  const xpByGw = gw !== undefined ? record[`gw${gw}_xp`] : undefined;
  const xpByIdx = record[`gw${idx}_xp`];
  const rawVal = xpByGw ?? xpByIdx;
  const num = rawVal !== undefined && rawVal !== null ? Number(rawVal) : Number.NaN;
  const val = Number.isFinite(num) ? num.toFixed(2) : '0.00';

  return { opp, val };
}

export function HorizonDiagnosticsPanel({
  mode,
  nextActionableGw,
  rows,
  optimalPlayerIds,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  onSelectRow,
}: HorizonDiagnosticsPanelProps) {
  const [posFilter, setPosFilter] = React.useState<PositionFilter>('ALL');
  const [sortBy, setSortBy] = React.useState<DiagnosticsSort>('weighted_xp');
  const [searchQuery, setSearchQuery] = React.useState('');
  const [selectionScope, setSelectionScope] = React.useState<SelectionScope>('ALL');

  const modeMeta = getModeMetadata(mode);
  const isOneGw = mode === 'CURRENT_GW_ONLY';
  const isLongTerm = mode === 'LONG_TERM';
  const hasOptimalSet = Boolean(optimalPlayerIds && optimalPlayerIds.size > 0);

  const payloadHorizonGws = React.useMemo(() => {
    const first = rows?.[0];
    if (first?.horizon_gws && first.horizon_gws.length > 0) {
      return first.horizon_gws.filter((g) => Number.isInteger(g) && g >= 1 && g <= 38);
    }
    return computeHorizonGwsForMode(mode, nextActionableGw);
  }, [rows, mode, nextActionableGw]);

  const filteredRows = React.useMemo(() => {
    const list = rows ? [...rows] : [];
    const normalizedSearch = searchQuery.trim().toLowerCase();

    const filtered = list.filter((r) => {
      if (posFilter !== 'ALL' && r.position !== posFilter) return false;
      if (hasOptimalSet && selectionScope === 'SELECTED' && !optimalPlayerIds?.has(r.id)) {
        return false;
      }
      if (hasOptimalSet && selectionScope === 'EXCLUDED' && optimalPlayerIds?.has(r.id)) {
        return false;
      }
      if (normalizedSearch) {
        const hay = `${r.web_name} ${r.team_name} ${r.position}`.toLowerCase();
        if (!hay.includes(normalizedSearch)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      if (sortBy === 'price') return Number(b.price ?? 0) - Number(a.price ?? 0);
      if (sortBy === 'xMins') return Number(b.xMins ?? 0) - Number(a.xMins ?? 0);
      if (sortBy === 'xp_per_m') return Number(b.xp_per_m ?? 0) - Number(a.xp_per_m ?? 0);
      if (sortBy === 'total_xp') return Number(b.total_xp ?? 0) - Number(a.total_xp ?? 0);
      return Number(b.weighted_xp ?? b.total_xp ?? 0) - Number(a.weighted_xp ?? a.total_xp ?? 0);
    });
    return filtered;
  }, [rows, posFilter, sortBy, searchQuery, selectionScope, hasOptimalSet, optimalPlayerIds]);

  const primaryGws = isLongTerm ? payloadHorizonGws.slice(0, 4) : payloadHorizonGws;
  const extGws = isLongTerm ? payloadHorizonGws.slice(4) : [];

  return (
    <aside
      data-slot="horizon-diagnostics-panel"
      className="fpl-panel flex flex-col overflow-hidden rounded-[10px] border-t-2 border-t-[#f2efe9]/25"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#f2efe9]/[0.09] px-3.5 py-3 sm:px-4">
        <div className="min-w-0">
          <h2 className="inline-flex items-center gap-1.5 font-body text-[15.5px] font-extrabold uppercase tracking-[0.04em] text-[#f2efe9]">
            <BarChart2 className="h-4 w-4 shrink-0 text-[#3fd697]" aria-hidden="true" />
            <span className="truncate">
              {modeMeta.formatDiagnosticsTitle(payloadHorizonGws[0] ?? nextActionableGw)}
            </span>
          </h2>
          <p className="mt-0.5 font-body text-[12px] text-[#92a098]">
            Select any row to run Why / Why-Not counterfactual MILP trace
          </p>
        </div>
        <Badge tone="emerald">{modeMeta.horizonPill}</Badge>
      </div>

      {/* Filters, Search & Sort Controls */}
      <div className="flex flex-col gap-2.5 border-b border-[#f2efe9]/[0.08] bg-[#0e1310] px-3.5 py-3 sm:px-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div
            role="group"
            aria-label="Filter diagnostics by position"
            className="flex flex-wrap gap-1"
          >
            {POSITION_FILTERS.map((pos) => {
              const active = posFilter === pos;
              return (
                <button
                  key={pos}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setPosFilter(pos)}
                  className={cn(
                    'rounded-[5px] border px-2.5 py-1 font-mono text-[10.5px] font-bold tracking-[0.05em] transition-colors cursor-pointer',
                    active
                      ? 'border-[#29bf80]/55 bg-[#112a1f] text-[#3fd697]'
                      : 'border-[#f2efe9]/[0.1] bg-[#131715] text-[#9aa79f] hover:border-[#f2efe9]/25 hover:text-[#f2efe9]',
                  )}
                >
                  {pos}
                </button>
              );
            })}
          </div>

          <select
            aria-label="Sort diagnostics table"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as DiagnosticsSort)}
            className="h-7 rounded-[5px] border border-[#f2efe9]/[0.12] bg-[#131715] px-2 font-mono text-[10.5px] font-bold text-[#e2e7e3] focus:border-[#29bf80] focus:outline-none cursor-pointer"
          >
            <option value="weighted_xp">Sort: Weighted xP</option>
            <option value="total_xp">Sort: Next-GW xP</option>
            <option value="xp_per_m">Sort: xP / £m</option>
            <option value="xMins">Sort: xMins</option>
            <option value="price">Sort: Price</option>
          </select>
        </div>

        {/* Search + Optimal/Excluded Filter Scope */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[160px]">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#7e8b83]"
              aria-hidden="true"
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Search diagnostics players"
              placeholder="Search player or club for Why-Not…"
              className="h-8 w-full rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#131715] pl-8 pr-7 font-body text-[12.5px] font-medium text-[#f2efe9] placeholder:text-[#7e8b83] focus:border-[#29bf80]/70 focus:outline-none"
            />
            {searchQuery && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setSearchQuery('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-[#7e8b83] hover:text-[#f2efe9] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>

          {hasOptimalSet && (
            <div
              role="group"
              aria-label="Filter by optimal selection status"
              className="inline-flex rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#131715] p-0.5 font-mono text-[9.5px] font-bold"
            >
              {(
                [
                  { id: 'ALL', label: 'All Pool' },
                  { id: 'SELECTED', label: 'Optimal 15' },
                  { id: 'EXCLUDED', label: 'Why Not' },
                ] as const
              ).map((item) => {
                const active = selectionScope === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelectionScope(item.id)}
                    className={cn(
                      'rounded-[4px] px-2 py-1 uppercase tracking-[0.05em] transition-colors cursor-pointer',
                      active
                        ? item.id === 'EXCLUDED'
                          ? 'bg-[#dfa946]/18 text-[#ebc274]'
                          : 'bg-[#112a1f] text-[#3fd697]'
                        : 'text-[#8a978f] hover:text-[#f2efe9]',
                    )}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Table Body */}
      <div className="p-2.5 sm:p-3">
        {isLoading ? (
          <LoadingState
            compact
            label="Loading horizon diagnostics…"
            detail="Fetching multi-gameweek player projections from FastAPI."
          />
        ) : isError ? (
          <ErrorState
            compact
            title="Diagnostics unavailable"
            message={errorMessage ?? 'Could not load player projection diagnostics.'}
            onRetry={onRetry}
          />
        ) : filteredRows.length === 0 ? (
          <div className="rounded-[8px] border border-[#f2efe9]/[0.09] bg-[#0e1310] py-8 text-center font-body text-[13px] text-[#92a098]">
            {searchQuery
              ? `No players matching “${searchQuery}”.`
              : posFilter === 'ALL'
                ? 'No player diagnostics available.'
                : `No ${posFilter} players in top horizon diagnostics.`}
          </div>
        ) : (
          <div className="max-h-[670px] overflow-auto rounded-[8px] border border-[#f2efe9]/[0.09] bg-[#0e1310]">
            <table className="w-full border-collapse text-left text-[12.5px]">
              <thead className="sticky top-0 z-10 bg-[#141b17] font-mono text-[10px] font-bold uppercase tracking-[0.05em] text-[#9aa79f]">
                <tr className="border-b border-[#f2efe9]/[0.1]">
                  <th className="px-2.5 py-2.5">Player</th>
                  <th className="px-1.5 py-2.5 text-right whitespace-nowrap">Price</th>
                  {isOneGw ? (
                    <>
                      <th className="px-2 py-2.5 text-center whitespace-nowrap">
                        GW{payloadHorizonGws[0] ?? ''}
                      </th>
                      <th className="px-1.5 py-2.5 text-right whitespace-nowrap">xMins</th>
                      <th className="px-1.5 py-2.5 text-right whitespace-nowrap">xP/£m</th>
                      <th className="px-2.5 py-2.5 text-right text-[#3fd697] whitespace-nowrap">
                        GW{payloadHorizonGws[0] ?? ''} xP
                      </th>
                    </>
                  ) : (
                    <>
                      {primaryGws.map((gw) => (
                        <th key={gw} className="px-1 py-2.5 text-center whitespace-nowrap">
                          GW{gw}
                        </th>
                      ))}
                      {isLongTerm && extGws.length > 0 && (
                        <th className="px-1 py-2.5 text-center whitespace-nowrap">
                          {extGws.length > 1
                            ? `GW${extGws[0]}–${extGws[extGws.length - 1]}`
                            : `GW${extGws[0]}`}
                        </th>
                      )}
                      <th className="px-2.5 py-2.5 text-right text-[#3fd697] whitespace-nowrap">
                        {isLongTerm ? `${payloadHorizonGws.length}-GW` : 'Wtd xP'}
                      </th>
                    </>
                  )}
                </tr>
              </thead>

              <tbody className="divide-y divide-[#f2efe9]/[0.06] tabular-nums">
                {filteredRows.map((row) => {
                  const kit = resolveClubKitAsset(row, row.position === 'GKP');
                  const priceDisplay =
                    row.price_str ??
                    `£${(row.price ?? (row.now_cost ? row.now_cost / 10 : 0)).toFixed(1)}m`;
                  const weightedVal = Number(row.weighted_xp ?? row.total_xp ?? 0).toFixed(2);
                  const isSelected = Boolean(optimalPlayerIds?.has(row.id));

                  const extAvg = (() => {
                    if (!isLongTerm || extGws.length === 0) return null;
                    const record = row as Record<string, unknown>;
                    const vals = extGws
                      .map((gw, offset) => {
                        const raw = record[`gw${gw}_xp`] ?? record[`gw${4 + offset}_xp`];
                        const num = raw !== undefined && raw !== null ? Number(raw) : Number.NaN;
                        return Number.isFinite(num) ? num : null;
                      })
                      .filter((v): v is number => v !== null);
                    return vals.length > 0
                      ? (vals.reduce((a, b) => a + b, 0) / vals.length).toFixed(2)
                      : '—';
                  })();

                  return (
                    <tr
                      key={row.id}
                      onClick={() => onSelectRow(row)}
                      className={cn(
                        'cursor-pointer transition-colors hover:bg-[#1b231e]',
                        isSelected && 'bg-[#29bf80]/[0.055]',
                      )}
                    >
                      <td className="max-w-[138px] px-2.5 py-2.5">
                        <div className="flex items-center gap-2 min-w-0">
                          <img
                            src={kit.src}
                            alt=""
                            aria-hidden="true"
                            className="h-5 w-5 shrink-0 object-contain"
                          />
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="truncate font-body text-[13.5px] font-extrabold leading-tight text-[#f2efe9]">
                                {row.web_name}
                              </span>
                              {isSelected && (
                                <span
                                  title="Selected in Theoretical Optimal 15"
                                  aria-label="In Optimal 15"
                                  className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-[#29bf80]"
                                />
                              )}
                            </div>
                            <div className="mt-0.5 font-mono text-[10px] font-bold text-[#92a098]">
                              {row.team_name} · {row.position}
                            </div>
                          </div>
                        </div>
                      </td>

                      <td className="px-1.5 py-2.5 text-right font-body text-[12.5px] font-bold text-[#d2dcd6] whitespace-nowrap">
                        {priceDisplay}
                      </td>

                      {isOneGw ? (
                        <>
                          {(() => {
                            const g0 = readGwCell(row, payloadHorizonGws[0], 0);
                            return (
                              <td className="px-2 py-2.5 text-center">
                                <div className="font-mono text-[10px] font-bold text-[#9aa79f] whitespace-nowrap">
                                  {g0.opp}
                                </div>
                                <span className="mt-0.5 inline-block rounded-[4px] border border-[#29bf80]/38 bg-[#112a1f] px-1.5 py-0.5 font-display text-[12px] font-bold text-[#3fd697]">
                                  {g0.val}
                                </span>
                              </td>
                            );
                          })()}
                          <td className="px-1.5 py-2.5 text-right font-body text-[12.5px] font-bold text-[#dbe4de]">
                            {row.xMins !== null && row.xMins !== undefined
                              ? `${Math.round(row.xMins)}m`
                              : '—'}
                          </td>
                          <td className="px-1.5 py-2.5 text-right font-body text-[12.5px] font-semibold text-[#b3beb7]">
                            {row.xp_per_m !== null && row.xp_per_m !== undefined
                              ? row.xp_per_m.toFixed(2)
                              : '—'}
                          </td>
                          <td className="px-2.5 py-2.5 text-right font-display text-[14.5px] font-bold text-[#3fd697] whitespace-nowrap">
                            {weightedVal}
                          </td>
                        </>
                      ) : (
                        <>
                          {primaryGws.map((gw, idx) => {
                            const cell = readGwCell(row, gw, idx);
                            return (
                              <td key={gw} className="px-1 py-2.5 text-center">
                                <div className="font-mono text-[9.5px] font-bold text-[#9aa79f] whitespace-nowrap">
                                  {cell.opp}
                                </div>
                                {idx === 0 ? (
                                  <span className="mt-0.5 inline-block rounded-[4px] border border-[#29bf80]/38 bg-[#112a1f] px-1.5 py-0.5 font-display text-[12px] font-bold text-[#3fd697]">
                                    {cell.val}
                                  </span>
                                ) : (
                                  <span className="mt-0.5 inline-block font-body text-[12.5px] font-bold text-[#d2dcd6]">
                                    {cell.val}
                                  </span>
                                )}
                              </td>
                            );
                          })}
                          {isLongTerm && extAvg !== null && (
                            <td className="px-1 py-2.5 text-center font-body text-[12.5px] font-bold text-[#dbe4de]">
                              {extAvg}
                            </td>
                          )}
                          <td
                            className={cn(
                              'px-2.5 py-2.5 text-right font-display text-[14.5px] font-bold whitespace-nowrap',
                              isSelected ? 'text-[#3fd697]' : 'text-[#f2efe9]',
                            )}
                          >
                            {weightedVal}
                          </td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Footer Legend */}
      {hasOptimalSet && !isLoading && !isError && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#f2efe9]/[0.07] bg-[#0e1310] px-3.5 py-2 font-mono text-[10px] font-bold text-[#8a978f]">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#29bf80]" aria-hidden="true" />
            <span>Selected in Optimal 15</span>
          </span>
          <span className="tabular-nums">{filteredRows.length} players shown</span>
        </div>
      )}
    </aside>
  );
}
