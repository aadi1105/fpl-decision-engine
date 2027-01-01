import { ChevronDown, ChevronUp } from 'lucide-react';
import { ClubKit } from '@/components/squad/ClubKit';
import { UpcomingFixtureRunway } from '@/components/squad/UpcomingFixtureRunway';
import { Badge } from '@/components/ui/Badge';
import { usePlayerDetailQuery } from '@/features/my-team/hooks/useMyTeamQueries';
import { cn } from '@/lib/cn';
import type { ExplorerPlayerItem } from '../schemas';
import {
  buildOutlookFromExplorerPlayer,
  classifyPlayerAvailability,
  resolveExplorerPosition,
  resolveExplorerPriceStr,
  resolveExplorerXMins,
  resolveExplorerXp,
} from '../utils/explorerFilters';

const POS_BADGE_CLASS: Record<string, string> = {
  GKP: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  DEF: 'bg-blue-500/20 text-blue-300 border-blue-500/40',
  MID: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  FWD: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
};

export interface ExplorerPlayerCardProps {
  readonly player: ExplorerPlayerItem;
  readonly isExpanded: boolean;
  readonly onToggleExpand: (playerId: number) => void;
  readonly onSelectPlayer: (player: ExplorerPlayerItem) => void;
}

function ExplorerOutlookDrawer({ player }: { readonly player: ExplorerPlayerItem }) {
  const hasDgw = Boolean(player.next_3_fixtures?.some((fx) => fx.is_double));
  const hasBaseSlots = Boolean(player.next_3_fixtures && player.next_3_fixtures.length > 0);
  const needsDetailFetch = hasDgw || !hasBaseSlots;

  const detailQuery = usePlayerDetailQuery(needsDetailFetch ? player.id : null);

  if (needsDetailFetch && detailQuery.isPending) {
    return (
      <p className="py-1.5 text-[11px] text-slate-400">Loading per-fixture model outlook…</p>
    );
  }

  if (needsDetailFetch && detailQuery.isError) {
    return (
      <p className="py-1.5 text-[11px] text-rose-300">Unable to load detailed fixture outlook.</p>
    );
  }

  const outlook =
    detailQuery.data?.upcoming_gw_outlook ??
    detailQuery.data?.upcoming_fixtures ??
    buildOutlookFromExplorerPlayer(player);

  return <UpcomingFixtureRunway outlook={outlook} maxGws={3} compact />;
}

export function ExplorerPlayerCard({
  player,
  isExpanded,
  onToggleExpand,
  onSelectPlayer,
}: ExplorerPlayerCardProps) {
  const pos = resolveExplorerPosition(player);
  const priceStr = resolveExplorerPriceStr(player);
  const xp = resolveExplorerXp(player);
  const xMins = resolveExplorerXMins(player);
  const availability = classifyPlayerAvailability(player);
  const fixtures = player.next_3_fixtures ?? [];

  const totalPtsStr =
    player.total_points !== null && player.total_points !== undefined
      ? `${player.total_points} pts`
      : 'Unavailable';
  const gwPtsStr =
    player.event_points !== null && player.event_points !== undefined
      ? `${player.event_points} pts`
      : 'N/A';

  return (
    <article
      className="group flex flex-col gap-2.5 rounded-xl border border-white/10 bg-white/[0.028] p-3 transition-all hover:border-[#00d2ff]/55 hover:bg-white/[0.05]"
    >
      {/* Clickable Main Identity & Projection Row */}
      <button
        type="button"
        onClick={() => onSelectPlayer(player)}
        className="flex w-full items-start justify-between gap-2.5 text-left cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#00d2ff] rounded-lg"
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <ClubKit
            club={{ team_id: player.team_id, team_name: player.team_name }}
            isGoalkeeper={pos === 'GKP'}
            size="sm"
          />
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="truncate text-sm font-extrabold text-white group-hover:text-[#00d2ff]">
                {player.web_name}
              </span>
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
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
              <span
                className={cn(
                  'rounded border px-1.5 py-0 text-[10px] font-extrabold',
                  POS_BADGE_CLASS[pos] ?? 'bg-slate-600/30 text-slate-200 border-slate-500/40',
                )}
              >
                {pos || '—'}
              </span>
              <span className="font-semibold text-slate-300">{player.team_name ?? '—'}</span>
              <span>·</span>
              <span className="font-bold text-slate-200 tabular-nums">{priceStr}</span>
            </div>
          </div>
        </div>

        {/* Model Projections Right Column */}
        <div className="shrink-0 text-right tabular-nums">
          <div className="font-[var(--font-display)] text-sm font-black text-[#00ff87]">
            {xp !== null ? `${xp.toFixed(2)} xP` : 'Unavailable'}
          </div>
          <div className="text-[11px] font-bold text-[#00d2ff]">
            {xMins !== null ? `${xMins.toFixed(1)} xMins` : 'xMins N/A'}
          </div>
        </div>
      </button>

      {/* Observed Season Stats Strip (strictly separated from Model Projections above) */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-[#0d1422]/80 px-2.5 py-1.5 text-[11px] tabular-nums">
        <span className="text-slate-400">
          Observed:{' '}
          <strong className="font-bold text-slate-100">{totalPtsStr}</strong>
          <span className="mx-1.5 text-slate-600">·</span>
          GW: <strong className="font-semibold text-amber-200">{gwPtsStr}</strong>
        </span>
        <span className="text-slate-400">
          xG/xA:{' '}
          <strong className="font-semibold text-slate-200">
            {player.expected_goals !== null && player.expected_goals !== undefined
              ? player.expected_goals.toFixed(2)
              : '—'}
            /
            {player.expected_assists !== null && player.expected_assists !== undefined
              ? player.expected_assists.toFixed(2)
              : '—'}
          </strong>
        </span>
      </div>

      {/* Next 3 Fixtures Pills + Expandable 3-GW Outlook Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex flex-wrap items-center gap-1">
          {fixtures.length === 0 ? (
            <span className="text-[10px] font-semibold text-slate-500">Fixtures unavailable</span>
          ) : (
            fixtures.map((fx) => {
              const isBlank = Boolean(fx.is_blank || fx.status === 'BLANK');
              const isDouble = Boolean(fx.is_double || fx.status === 'DOUBLE');
              const isHome = fx.is_home !== false;
              const pillClass = isBlank
                ? 'border-dashed border-amber-500/45 bg-amber-500/12 text-amber-300'
                : isDouble
                  ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                  : isHome
                    ? 'border-emerald-500/35 bg-emerald-500/12 text-emerald-200'
                    : 'border-slate-500/35 bg-slate-500/15 text-slate-200';
              const label = isBlank
                ? `GW${fx.gw}: BLANK`
                : `GW${fx.gw}: ${fx.opponent ?? fx.display ?? 'TBD'}`;

              return (
                <span
                  key={`${player.id}-gw${fx.gw}`}
                  className={cn(
                    'rounded border px-1.5 py-0.5 text-[10px] font-extrabold leading-tight',
                    pillClass,
                  )}
                >
                  {label}
                </span>
              );
            })
          )}
        </div>

        <button
          type="button"
          aria-expanded={isExpanded}
          onClick={(e) => {
            e.stopPropagation();
            onToggleExpand(player.id);
          }}
          className="inline-flex items-center gap-1 rounded-md border border-[#00d2ff]/30 bg-[#00d2ff]/10 px-2 py-0.5 text-[10px] font-extrabold text-[#00d2ff] transition-colors hover:bg-[#00d2ff]/20 cursor-pointer whitespace-nowrap"
        >
          {isExpanded ? (
            <>
              <ChevronUp className="h-3 w-3" aria-hidden="true" />
              Hide 3-GW
            </>
          ) : (
            <>
              <ChevronDown className="h-3 w-3" aria-hidden="true" />
              3-GW Outlook
            </>
          )}
        </button>
      </div>

      {/* Expandable 3-GW Outlook Runway Drawer */}
      {isExpanded && (
        <div
          className="border-t border-white/10 pt-2.5"
          onClick={(e) => e.stopPropagation()}
        >
          <ExplorerOutlookDrawer player={player} />
        </div>
      )}
    </article>
  );
}
