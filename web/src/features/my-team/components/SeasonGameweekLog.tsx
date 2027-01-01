import { BarChart2 } from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { MetricCell, SectionHeader } from '@/components/ui/SurfacePrimitives';
import { cn } from '@/lib/cn';
import type { SeasonHistoryResponse } from '@/types/domain';

export interface SeasonGameweekLogProps {
  readonly seasonHistory?: SeasonHistoryResponse | null;
  readonly selectedGw: number;
  readonly onSelectGw: (gw: number) => void;
}

export function SeasonGameweekLog({
  seasonHistory,
  selectedGw,
  onSelectGw,
}: SeasonGameweekLogProps) {
  const metrics = seasonHistory?.summary_metrics;
  const histUnavailable = Boolean(
    seasonHistory?.history_available === false || metrics?.is_available === false,
  );

  const visibleRows = (seasonHistory?.history_rows ?? []).filter(
    (r) =>
      r.status === 'COMPLETED' ||
      r.status === 'LIVE' ||
      (r.net_gw_score !== null && r.net_gw_score !== undefined),
  );

  const renderRank = (rank: number | string | null | undefined, isFresh?: boolean | null) => {
    if (histUnavailable || rank === 'UNAVAILABLE') return 'Unavailable';
    if (rank === 'NOT_LINKED' || rank === null || rank === undefined) return 'Not linked';
    if (typeof rank === 'number') {
      return isFresh === false
        ? `#${rank.toLocaleString()} (last known)`
        : `#${rank.toLocaleString()}`;
    }
    return String(rank);
  };

  return (
    <section
      data-slot="season-gameweek-log"
      className="fpl-panel overflow-hidden rounded-[10px]"
    >
      <div className="px-4 py-3">
        <SectionHeader
          title="Season Gameweek Log"
          icon={<BarChart2 className="h-3.5 w-3.5 text-[#9aa79f]" aria-hidden="true" />}
          action={
            <span className="fpl-editorial-italic hidden text-[13.5px] text-[#aebcb4] sm:inline">
              Select a row to inspect that Gameweek snapshot
            </span>
          }
          className="border-b-0 pb-0"
        />
      </div>

      {/* Hairline-Divided 6-Metric Season Summary Ribbon */}
      <div className="grid grid-cols-2 divide-x divide-y divide-[#f2efe9]/[0.07] border-y border-[#f2efe9]/[0.08] bg-[#0e1310] sm:grid-cols-3 lg:grid-cols-6 lg:divide-y-0">
        <MetricCell
          label="Total Points"
          value={histUnavailable ? 'Unavailable' : `${metrics?.total_points ?? 0} PTS`}
          valueClassName={histUnavailable ? 'text-[#8a978f]' : 'text-[#f2efe9]'}
          className="px-3.5 py-2.5 lg:px-4"
        />
        <MetricCell
          label="GW Avg"
          value={!histUnavailable && metrics?.gw_avg ? metrics.gw_avg.toFixed(1) : '—'}
          valueClassName="text-[#f2efe9]"
          className="px-3.5 py-2.5 lg:px-4"
        />
        <MetricCell
          label="Best GW"
          value={histUnavailable ? '—' : `${metrics?.best_gw ?? 0} PTS`}
          valueClassName={histUnavailable ? 'text-[#8a978f]' : 'text-[#3fd697]'}
          className="px-3.5 py-2.5 lg:px-4"
        />
        <MetricCell
          label="Worst GW"
          value={histUnavailable ? '—' : `${metrics?.worst_gw ?? 0} PTS`}
          valueClassName={histUnavailable ? 'text-[#8a978f]' : 'text-[#f39aa4]'}
          className="px-3.5 py-2.5 lg:px-4"
        />
        <MetricCell
          label="Overall Rank"
          value={renderRank(metrics?.current_rank, metrics?.current_rank_is_fresh)}
          valueClassName={histUnavailable ? 'text-[#8a978f]' : 'text-[#ebc274]'}
          className="px-3.5 py-2.5 lg:px-4"
        />
        <MetricCell
          label="Total Transfers"
          value={histUnavailable ? '—' : String(metrics?.total_transfers ?? 0)}
          valueClassName={histUnavailable ? 'text-[#8a978f]' : 'text-[#f2efe9]'}
          className="px-3.5 py-2.5 lg:px-4"
        />
      </div>

      {/* History Table */}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[680px] border-collapse text-left text-[13.5px]">
          <thead>
            <tr className="border-b border-[#f2efe9]/[0.09] font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
              <th className="px-4 py-2.5">GW</th>
              <th className="px-3 py-2.5">Status</th>
              <th className="px-3 py-2.5">GW Points</th>
              <th className="px-3 py-2.5">Captain</th>
              <th className="px-3 py-2.5">Bench Pts</th>
              <th className="px-3 py-2.5">Transfers</th>
              <th className="px-3 py-2.5">Chip</th>
              <th className="px-3 py-2.5">Overall Pts</th>
              <th className="px-3 py-2.5">Overall Rank</th>
              <th className="px-4 py-2.5">Team Value</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#f2efe9]/[0.06] font-body tabular-nums">
            {visibleRows.length === 0 ? (
              <tr>
                <td
                  colSpan={10}
                  className="px-4 py-6 text-center text-[13.5px] font-medium text-[#9aa79f]"
                >
                  {seasonHistory?.history_unavailable_reason ??
                    'Historical gameweek results, overall rank, and chip history are unavailable for this squad.'}
                </td>
              </tr>
            ) : (
              visibleRows.map((row) => {
                const isSelected = row.gw === selectedGw;
                return (
                  <tr
                    key={row.gw}
                    onClick={() => onSelectGw(row.gw)}
                    className={cn(
                      'cursor-pointer transition-colors hover:bg-[#f2efe9]/[0.035]',
                      isSelected && 'bg-[#112a1f]/65 font-semibold',
                    )}
                  >
                    <td className="px-4 py-2.5 font-display font-bold text-[#f2efe9]">
                      GW{row.gw}
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge
                        tone={
                          row.status === 'LIVE'
                            ? 'rose'
                            : row.status === 'COMPLETED'
                              ? 'emerald'
                              : 'neutral'
                        }
                      >
                        {row.status === 'COMPLETED' ? '✓ COMPLETED' : row.status}
                      </Badge>
                    </td>
                    <td className="px-3 py-2.5 font-extrabold text-[#3fd697]">
                      {row.net_gw_score !== null && row.net_gw_score !== undefined
                        ? row.net_gw_score
                        : '—'}
                    </td>
                    <td className="px-3 py-2.5 font-bold text-[#f2efe9]">
                      {row.captain_name ?? '—'}
                    </td>
                    <td className="px-3 py-2.5 font-medium text-[#b3beb7]">
                      {row.bench_points !== null && row.bench_points !== undefined
                        ? `${row.bench_points} pts`
                        : '—'}
                    </td>
                    <td className="px-3 py-2.5 font-medium text-[#b3beb7]">
                      {row.status !== 'UPCOMING'
                        ? `${row.transfers_count ?? 0} (-${row.points_cost ?? 0}pts)`
                        : '—'}
                    </td>
                    <td className="px-3 py-2.5 font-bold text-[#ebc274]">
                      {row.active_chip ?? 'None'}
                    </td>
                    <td className="px-3 py-2.5 font-bold text-[#f2efe9]">
                      {row.overall_points !== null && row.overall_points !== undefined
                        ? `${row.overall_points} pts`
                        : '—'}
                    </td>
                    <td className="px-3 py-2.5 font-medium text-[#b3beb7]">
                      {renderRank(row.overall_rank, row.rank_is_fresh)}
                    </td>
                    <td className="px-4 py-2.5 font-medium text-[#b3beb7]">
                      {row.team_value_str ?? '—'}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
