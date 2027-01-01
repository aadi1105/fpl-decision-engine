import { ClubKit } from '@/components/squad/ClubKit';
import { Badge } from '@/components/ui/Badge';
import { cn } from '@/lib/cn';
import type { ConsensusAuditRow } from '../schemas';
import {
  BUCKET_META,
  classifyAuditBucket,
  formatProbOrUnavailable,
  resolveAuditPriceStr,
  rowUsesAnyFallback,
} from '../utils/auditAnalytics';

const POS_BADGE_CLASS: Record<string, string> = {
  GKP: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  DEF: 'bg-blue-500/20 text-blue-300 border-blue-500/40',
  MID: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  FWD: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
};

export interface RoleAuditTableProps {
  readonly rows: readonly ConsensusAuditRow[];
  readonly onSelectPlayer: (row: ConsensusAuditRow) => void;
}

export function RoleAuditTable({ rows, onSelectPlayer }: RoleAuditTableProps) {
  return (
    <div className="overflow-x-auto rounded-xl border border-white/10 bg-[#0d1320]">
      <table className="w-full min-w-[940px] border-collapse text-left text-xs">
        <thead>
          <tr className="border-b border-white/10 bg-[#0b101b] text-[10px] font-extrabold uppercase tracking-wider">
            <th colSpan={4} className="px-3 py-2 text-slate-400">
              Player Profile
            </th>
            <th
              colSpan={5}
              className="border-l border-white/10 px-3 py-2 text-[#00d2ff]"
            >
              Model Predictions
            </th>
            <th
              colSpan={2}
              className="border-l border-white/10 px-3 py-2 text-amber-300"
            >
              Consensus Comparison &amp; Diagnostics
            </th>
          </tr>
          <tr className="border-b border-white/10 bg-[#101828] text-[11px] font-bold text-slate-400">
            <th className="px-3 py-2">Player</th>
            <th className="px-2 py-2">Pos</th>
            <th className="px-2 py-2">Club</th>
            <th className="px-2 py-2 text-right">Price</th>
            <th className="border-l border-white/10 px-2.5 py-2 text-right">xMins</th>
            <th className="px-2.5 py-2 text-right">P(Start)</th>
            <th className="px-2.5 py-2 text-right">P(60+)</th>
            <th className="px-2.5 py-2 text-right">P(0)</th>
            <th className="px-2.5 py-2 text-right">Total xP</th>
            <th className="border-l border-white/10 px-3 py-2">Model vs Consensus Rank</th>
            <th className="px-3 py-2">Audit Classification</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.06] tabular-nums">
          {rows.map((row) => {
            const xMins = row.xMins ?? row.expected_minutes;
            const totalXp = row.total_xp;
            const gap = row.rank_gap ?? 0;
            const gapStr = gap > 0 ? `+${gap}` : `${gap}`;
            const gapColor =
              gap > 0 ? 'text-[#00ff87]' : gap < 0 ? 'text-rose-400' : 'text-slate-400';
            const bucket = classifyAuditBucket(row.classification);
            const usesFallback = rowUsesAnyFallback(row);
            const hasCalibrationAdj =
              typeof row.adjustment === 'number' && Math.abs(row.adjustment) >= 0.01;

            const pStartStr = formatProbOrUnavailable(row.p_start);
            const p60Str = formatProbOrUnavailable(row.p_60_plus);
            const pZeroStr = formatProbOrUnavailable(row.p_zero);

            return (
              <tr
                key={row.id}
                tabIndex={0}
                onClick={() => onSelectPlayer(row)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectPlayer(row);
                  }
                }}
                className="cursor-pointer transition-colors hover:bg-white/[0.045] focus-visible:bg-white/[0.06] focus-visible:outline-none"
              >
                <td className="px-3 py-2 font-bold text-white whitespace-nowrap">
                  <div className="flex items-center gap-2">
                    <ClubKit
                      club={{ team_name: row.team_name }}
                      isGoalkeeper={row.position === 'GKP'}
                      size="xs"
                    />
                    <span>{row.web_name}</span>
                    {usesFallback && (
                      <Badge
                        tone="amber"
                        className="px-1.5 py-0 text-[9px]"
                        title="One or more sub-models used heuristic fallback for this player"
                      >
                        FALLBACK
                      </Badge>
                    )}
                  </div>
                </td>
                <td className="px-2 py-2">
                  <span
                    className={cn(
                      'rounded border px-1.5 py-0.5 text-[10px] font-extrabold',
                      POS_BADGE_CLASS[row.position] ??
                        'bg-slate-600/30 text-slate-200 border-slate-500/40',
                    )}
                  >
                    {row.position}
                  </span>
                </td>
                <td className="px-2 py-2 font-semibold text-slate-300">{row.team_name}</td>
                <td className="px-2 py-2 text-right font-semibold text-slate-200 whitespace-nowrap">
                  {resolveAuditPriceStr(row)}
                </td>
                <td className="border-l border-white/10 px-2.5 py-2 text-right font-bold text-[#00d2ff]">
                  {xMins !== null && xMins !== undefined ? `${Number(xMins).toFixed(1)}m` : (
                    <span className="font-normal text-slate-500">Unavailable</span>
                  )}
                </td>
                <td
                  className={cn(
                    'px-2.5 py-2 text-right',
                    pStartStr === 'Unavailable' ? 'text-slate-500' : 'text-slate-200',
                  )}
                >
                  {pStartStr}
                </td>
                <td
                  className={cn(
                    'px-2.5 py-2 text-right',
                    p60Str === 'Unavailable' ? 'text-slate-500' : 'text-slate-200',
                  )}
                >
                  {p60Str}
                </td>
                <td
                  className={cn(
                    'px-2.5 py-2 text-right',
                    pZeroStr === 'Unavailable' ? 'text-slate-500' : 'text-slate-200',
                  )}
                >
                  {pZeroStr}
                </td>
                <td className="px-2.5 py-2 text-right whitespace-nowrap">
                  <div className="font-black text-[#00ff87]">
                    {totalXp !== null && totalXp !== undefined ? (
                      Number(totalXp).toFixed(2)
                    ) : (
                      <span className="font-normal text-slate-500">Unavailable</span>
                    )}
                  </div>
                  {hasCalibrationAdj && typeof row.adjustment === 'number' && (
                    <div
                      className="text-[10px] font-semibold text-slate-400"
                      title={`Raw ${Number(row.raw_xp ?? totalXp ?? 0).toFixed(2)} → Calibrated ${Number(row.calibrated_xp ?? totalXp ?? 0).toFixed(2)}`}
                    >
                      cal {row.adjustment > 0 ? `+${row.adjustment.toFixed(2)}` : row.adjustment.toFixed(2)}
                    </div>
                  )}
                </td>
                <td
                  className={cn(
                    'border-l border-white/10 px-3 py-2 font-bold whitespace-nowrap',
                    gapColor,
                  )}
                >
                  Model #{row.model_rank ?? '—'} vs FPL #{row.consensus_rank ?? '—'} ({gapStr})
                </td>
                <td className="px-3 py-2">
                  <span
                    className={cn(
                      'inline-block rounded-md border px-2 py-0.5 text-[11px] font-semibold',
                      BUCKET_META[bucket].badgeClass,
                    )}
                  >
                    {row.classification || 'Unclassified'}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
