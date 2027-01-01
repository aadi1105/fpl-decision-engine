import { Flame } from 'lucide-react';
import { ClubKit } from '@/components/squad/ClubKit';
import { Badge } from '@/components/ui/Badge';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { cn } from '@/lib/cn';
import type { CurrentGwLeaderItem, CurrentGwLeadersResponse } from '../schemas';

export interface CurrentGwLeadersPanelProps {
  readonly data?: CurrentGwLeadersResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly leaderLimit: 5 | 10;
  readonly onChangeLimit: (limit: 5 | 10) => void;
  readonly onSelectPlayer: (leader: CurrentGwLeaderItem) => void;
}

export function CurrentGwLeadersPanel({
  data,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  leaderLimit,
  onChangeLimit,
  onSelectPlayer,
}: CurrentGwLeadersPanelProps) {
  const gwNum = data?.current_gw ?? null;
  const leaders = (data?.leaders ?? []).slice(0, leaderLimit);
  const isAvailable = Boolean(data && data.is_available !== false && leaders.length > 0);
  const isAllZero = Boolean(isAvailable && data?.has_nonzero_gw_points === false);

  return (
    <section
      aria-label="Current Gameweek Leaders"
      className="fpl-panel rounded-2xl p-4"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="inline-flex items-center gap-1.5 font-[var(--font-display)] text-base font-extrabold tracking-tight text-amber-300">
              <Flame className="h-4 w-4 text-amber-400" aria-hidden="true" />
              <span>CURRENT GAMEWEEK LEADERS</span>
            </h3>
            <Badge tone="amber">CURRENT GW ACTUAL POINTS</Badge>
            {gwNum !== null && (
              <span className="text-[11px] font-extrabold text-slate-400 tabular-nums">
                GW{gwNum}
              </span>
            )}
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Top actual scorers in the active Gameweek — strictly observed points (never xP or
            season totals).
          </p>
        </div>

        <div className="flex items-center gap-1.5" role="group" aria-label="Leader count">
          {([5, 10] as const).map((limit) => (
            <button
              key={limit}
              type="button"
              aria-pressed={leaderLimit === limit}
              onClick={() => onChangeLimit(limit)}
              className={cn(
                'rounded-lg border px-2.5 py-1 text-[11px] font-extrabold uppercase tracking-wider transition-all cursor-pointer',
                leaderLimit === limit
                  ? 'border-amber-400/50 bg-amber-400/15 text-amber-200'
                  : 'border-white/10 bg-[#121824] text-slate-400 hover:border-white/20 hover:text-white',
              )}
            >
              TOP {limit}
            </button>
          ))}
        </div>
      </div>

      {isLoading ? (
        <LoadingState compact label="Loading Current Gameweek Leaders…" />
      ) : isError ? (
        <ErrorState
          compact
          title="Current Gameweek Leaders unavailable"
          message={errorMessage ?? 'Unable to load actual gameweek leaders.'}
          onRetry={onRetry}
        />
      ) : !isAvailable ? (
        <div className="rounded-xl border border-white/10 bg-[#0d1422] px-4 py-4 text-center text-xs text-slate-400">
          Current GW{gwNum !== null ? ` (GW${gwNum})` : ''} actual points unavailable (pre-deadline
          or live data not yet published).
        </div>
      ) : (
        <div className="space-y-2.5">
          {isAllZero && (
            <div className="rounded-xl border border-slate-500/30 bg-slate-500/10 px-3.5 py-2 text-center text-xs font-semibold text-slate-300">
              GW{gwNum ?? ''} actual points are currently 0 pts across listed players (matches not
              yet scored or all 0-point scores).
            </div>
          )}

          <div
            className="grid gap-2.5"
            style={{
              gridTemplateColumns: 'repeat(auto-fill, minmax(var(--leader-card-min), 1fr))',
            }}
          >
            {leaders.map((leader) => {
              const hasPts =
                leader.gw_points_status !== 'UNAVAILABLE' &&
                leader.actual_gw_points !== null &&
                leader.actual_gw_points !== undefined;
              const ptsVal = hasPts ? Number(leader.actual_gw_points) : null;
              const ptsDisplay = ptsVal !== null ? `${ptsVal} pts` : 'N/A';

              return (
                <button
                  key={leader.id}
                  type="button"
                  onClick={() => onSelectPlayer(leader)}
                  className="group flex items-center justify-between gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.05] px-2.5 py-2.5 text-left transition-all hover:border-amber-400/50 hover:bg-amber-500/[0.11] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400 cursor-pointer"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="font-[var(--font-display)] text-xs font-black text-amber-400 tabular-nums">
                      #{leader.rank}
                    </span>
                    <ClubKit
                      club={{ team_name: leader.team_name }}
                      isGoalkeeper={leader.position === 'GKP'}
                      size="sm"
                    />
                    <div className="min-w-0">
                      <div className="truncate text-xs font-extrabold text-white group-hover:text-amber-200">
                        {leader.web_name}
                      </div>
                      <div className="text-[10px] text-slate-400 whitespace-nowrap">
                        {leader.position} · {leader.team_name}
                      </div>
                    </div>
                  </div>

                  <div className="shrink-0 text-right tabular-nums">
                    <div
                      className={cn(
                        'font-[var(--font-display)] text-sm font-black leading-tight',
                        ptsVal === null
                          ? 'text-slate-500'
                          : ptsVal > 0
                            ? 'text-[#00ff87]'
                            : 'text-slate-300',
                      )}
                    >
                      {ptsDisplay}
                    </div>
                    <div className="text-[9px] font-bold uppercase tracking-wide text-slate-400 whitespace-nowrap">
                      {ptsVal === null ? 'UNAVAILABLE' : `GW${gwNum ?? ''} ACTUAL`}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
