import { ClubKit } from '@/components/squad/ClubKit';
import { Badge } from '@/components/ui/Badge';
import { cn } from '@/lib/cn';
import type { ExplorerPlayerItem } from '../schemas';
import {
  classifyPlayerAvailability,
  resolveExplorerPosition,
  resolveExplorerPriceStr,
  resolveExplorerValue,
  resolveExplorerXMins,
  resolveExplorerXp,
} from '../utils/explorerFilters';

const POS_BADGE_CLASS: Record<string, string> = {
  GKP: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  DEF: 'bg-blue-500/20 text-blue-300 border-blue-500/40',
  MID: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  FWD: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
};

export interface ExplorerPlayerTableProps {
  readonly players: readonly ExplorerPlayerItem[];
  readonly onSelectPlayer: (player: ExplorerPlayerItem) => void;
}

function fmtNum(val: number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return 'Unavailable';
  return val.toFixed(decimals);
}

function fmtInt(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return 'Unavailable';
  return `${Math.round(val)}`;
}

export function ExplorerPlayerTable({ players, onSelectPlayer }: ExplorerPlayerTableProps) {
  return (
    <div className="overflow-x-auto rounded-xl border border-white/10 bg-[#0d1320]">
      <table className="w-full min-w-[920px] border-collapse text-left text-xs">
        <thead>
          <tr className="border-b border-white/10 bg-[#0b101b] text-[10px] font-extrabold uppercase tracking-wider">
            <th colSpan={4} className="px-3 py-2 text-slate-400">
              Player Identity
            </th>
            <th
              colSpan={3}
              className="border-l border-white/10 px-3 py-2 text-[#00d2ff]"
            >
              Model Projections (Next GW)
            </th>
            <th
              colSpan={5}
              className="border-l border-white/10 px-3 py-2 text-amber-300"
            >
              Observed Season Statistics
            </th>
            <th className="border-l border-white/10 px-3 py-2 text-slate-300">
              Next 3 Fixtures
            </th>
          </tr>
          <tr className="border-b border-white/10 bg-[#101828] text-[11px] font-bold text-slate-400">
            <th className="px-3 py-2">Player</th>
            <th className="px-2 py-2">Pos</th>
            <th className="px-2 py-2">Club</th>
            <th className="px-2 py-2 text-right">Price</th>
            <th className="border-l border-white/10 px-2.5 py-2 text-right">xP</th>
            <th className="px-2.5 py-2 text-right">xMins</th>
            <th className="px-2.5 py-2 text-right">xP/£m</th>
            <th className="border-l border-white/10 px-2.5 py-2 text-right">Pts</th>
            <th className="px-2.5 py-2 text-right">GW Pts</th>
            <th className="px-2.5 py-2 text-right">xG</th>
            <th className="px-2.5 py-2 text-right">xA</th>
            <th className="px-2.5 py-2 text-right">DEFCON</th>
            <th className="border-l border-white/10 px-3 py-2">Runway</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.06] tabular-nums">
          {players.map((player) => {
            const pos = resolveExplorerPosition(player);
            const xp = resolveExplorerXp(player);
            const xMins = resolveExplorerXMins(player);
            const val = resolveExplorerValue(player);
            const availability = classifyPlayerAvailability(player);
            const fixtures = player.next_3_fixtures ?? [];

            return (
              <tr
                key={player.id}
                onClick={() => onSelectPlayer(player)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectPlayer(player);
                  }
                }}
                tabIndex={0}
                className="cursor-pointer transition-colors hover:bg-white/[0.045] focus-visible:bg-white/[0.06] focus-visible:outline-none"
              >
                <td className="px-3 py-2 font-bold text-white whitespace-nowrap">
                  <div className="flex items-center gap-2">
                    <ClubKit
                      club={{ team_id: player.team_id, team_name: player.team_name }}
                      isGoalkeeper={pos === 'GKP'}
                      size="xs"
                    />
                    <span>{player.web_name}</span>
                    {availability === 'UNAVAILABLE' && (
                      <Badge tone="rose" className="px-1.5 py-0 text-[9px]">
                        OUT
                      </Badge>
                    )}
                    {availability === 'DOUBTFUL' && (
                      <Badge tone="amber" className="px-1.5 py-0 text-[9px]">
                        {typeof player.chance_of_playing === 'number'
                          ? `${player.chance_of_playing}%`
                          : 'DOUBT'}
                      </Badge>
                    )}
                  </div>
                </td>
                <td className="px-2 py-2">
                  <span
                    className={cn(
                      'rounded border px-1.5 py-0.5 text-[10px] font-extrabold',
                      POS_BADGE_CLASS[pos] ?? 'bg-slate-600/30 text-slate-200 border-slate-500/40',
                    )}
                  >
                    {pos || '—'}
                  </span>
                </td>
                <td className="px-2 py-2 text-slate-300 font-semibold">
                  {player.team_name ?? '—'}
                </td>
                <td className="px-2 py-2 text-right font-semibold text-slate-200 whitespace-nowrap">
                  {resolveExplorerPriceStr(player)}
                </td>
                <td className="border-l border-white/10 px-2.5 py-2 text-right font-black text-[#00ff87]">
                  {fmtNum(xp, 2)}
                </td>
                <td className="px-2.5 py-2 text-right font-bold text-[#00d2ff]">
                  {xMins !== null ? `${xMins.toFixed(1)}m` : 'Unavailable'}
                </td>
                <td className="px-2.5 py-2 text-right font-semibold text-slate-200">
                  {val !== null ? val.toFixed(2) : '—'}
                </td>
                <td className="border-l border-white/10 px-2.5 py-2 text-right font-bold text-white">
                  {fmtInt(player.total_points)}
                </td>
                <td className="px-2.5 py-2 text-right font-semibold text-amber-200">
                  {player.event_points !== null && player.event_points !== undefined
                    ? `${player.event_points}`
                    : 'N/A'}
                </td>
                <td className="px-2.5 py-2 text-right text-slate-200">
                  {fmtNum(player.expected_goals, 2)}
                </td>
                <td className="px-2.5 py-2 text-right text-slate-200">
                  {fmtNum(player.expected_assists, 2)}
                </td>
                <td className="px-2.5 py-2 text-right text-slate-300">
                  {fmtInt(player.defensive_contributions)}
                </td>
                <td className="border-l border-white/10 px-3 py-2 whitespace-nowrap">
                  <div className="flex items-center gap-1">
                    {fixtures.length === 0 ? (
                      <span className="text-slate-500">Unavailable</span>
                    ) : (
                      fixtures.map((fx) => {
                        const isBlank = Boolean(fx.is_blank || fx.status === 'BLANK');
                        const isDouble = Boolean(fx.is_double || fx.status === 'DOUBLE');
                        const cls = isBlank
                          ? 'border-amber-500/40 bg-amber-500/12 text-amber-300'
                          : isDouble
                            ? 'border-cyan-400/45 bg-cyan-500/15 text-cyan-200'
                            : fx.is_home !== false
                              ? 'border-emerald-500/35 bg-emerald-500/12 text-emerald-200'
                              : 'border-slate-500/35 bg-slate-500/15 text-slate-200';
                        return (
                          <span
                            key={`${player.id}-tbl-gw${fx.gw}`}
                            className={cn(
                              'rounded border px-1.5 py-0.5 text-[10px] font-bold',
                              cls,
                            )}
                          >
                            {isBlank ? `GW${fx.gw} BGW` : fx.opponent ?? 'TBD'}
                          </span>
                        );
                      })
                    )}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
