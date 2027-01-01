import { cn } from '@/lib/cn';
import type { UpcomingOutlookGw } from '@/types/domain';

export interface UpcomingFixtureRunwayProps {
  readonly outlook: readonly UpcomingOutlookGw[];
  readonly maxGws?: number;
  readonly compact?: boolean;
  readonly className?: string;
}

function fdrPillClass(diff?: number | null): string {
  if (diff === null || diff === undefined) {
    return 'bg-slate-700/60 text-slate-300 border border-slate-600/40';
  }
  if (diff <= 2) return 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40';
  if (diff === 3) return 'bg-slate-500/25 text-slate-200 border border-slate-500/40';
  if (diff === 4) return 'bg-amber-500/20 text-amber-300 border border-amber-500/40';
  return 'bg-rose-500/25 text-rose-300 border border-rose-500/45';
}

function formatXp(val: number | null | undefined, suffix = ' xP'): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'xP unavailable';
  return `${Number(val).toFixed(2)}${suffix}`;
}

/**
 * Shared Upcoming Fixture Runway grid preserving single, double (DGW with per-fixture
 * or GW-level projection disclosure), blank (BGW), and TBD fixture states.
 * Reused in both PlayerProfileView and Player Explorer expandable 3-GW Outlook drawers.
 */
export function UpcomingFixtureRunway({
  outlook,
  maxGws = 4,
  compact = false,
  className,
}: UpcomingFixtureRunwayProps) {
  const slots = outlook.slice(0, maxGws);

  if (slots.length === 0) {
    return (
      <p className="rounded-lg border border-white/10 bg-[#0d1422] px-3 py-2 text-xs text-slate-400">
        No upcoming fixtures available.
      </p>
    );
  }

  return (
    <div
      className={cn(
        'grid gap-2',
        compact
          ? 'grid-cols-1 sm:grid-cols-3'
          : 'grid-cols-2 sm:grid-cols-4',
        className,
      )}
    >
      {slots.map((gwItem) => {
        const isBlank = Boolean(gwItem.is_blank || gwItem.status === 'BLANK');
        const fixtures = gwItem.fixtures ?? [];
        const isDouble = Boolean(
          gwItem.is_double || gwItem.status === 'DOUBLE' || fixtures.length >= 2,
        );
        const xpVal = gwItem.gw_total_xp ?? gwItem.projected_xp ?? gwItem.expected_points ?? gwItem.xp;

        if (isBlank) {
          return (
            <div
              key={gwItem.gw}
              className="flex flex-col justify-between gap-1.5 rounded-xl border border-dashed border-amber-500/45 bg-amber-500/[0.06] p-2.5 text-xs"
            >
              <div className="flex items-center justify-between gap-1">
                <span className="text-[10px] font-extrabold uppercase tracking-wider text-amber-300">
                  GW{gwItem.gw}
                </span>
                <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-extrabold text-amber-300">
                  BLANK
                </span>
              </div>
              <div className="font-extrabold leading-tight text-amber-300">BLANK GW</div>
              <div className="text-[11px] font-bold text-slate-400 tabular-nums">
                No fixture · 0.00 xP
              </div>
            </div>
          );
        }

        if (isDouble && fixtures.length >= 2) {
          const isGwLevelOnly = gwItem.fixture_xp_mode === 'GW_LEVEL_ONLY';
          return (
            <div
              key={gwItem.gw}
              className="flex flex-col justify-between gap-1.5 rounded-xl border border-cyan-400/45 bg-cyan-500/[0.08] p-2.5 text-xs"
            >
              <div className="flex items-center justify-between gap-1">
                <span className="text-[10px] font-extrabold uppercase tracking-wider text-[#00d2ff]">
                  GW{gwItem.gw} · DGW
                </span>
                <span className="font-[var(--font-display)] text-[11px] font-black text-[#00ff87] tabular-nums">
                  {formatXp(xpVal, ' xP')}
                </span>
              </div>

              <div className="space-y-1">
                {fixtures.map((fx, idx) => {
                  const code = fx.opponent_short ?? fx.opponent ?? fx.display ?? 'TBD';
                  const ha = fx.is_home === false ? 'A' : 'H';
                  const label = code.includes('(') ? code : `${code} (${ha})`;
                  const perFxXp =
                    typeof fx.projected_xp === 'number' && !Number.isNaN(fx.projected_xp)
                      ? fx.projected_xp
                      : null;
                  return (
                    <div
                      key={`${gwItem.gw}-${code}-${idx}`}
                      className="flex items-center justify-between gap-1.5 rounded-md bg-black/25 px-1.5 py-1 text-[11px]"
                    >
                      <span className="truncate font-bold text-white">{label}</span>
                      <span className="inline-flex shrink-0 items-center gap-1 tabular-nums">
                        <span
                          className={cn(
                            'rounded px-1 py-0.5 text-[9px] font-extrabold',
                            fdrPillClass(fx.difficulty),
                          )}
                        >
                          {fx.difficulty !== null && fx.difficulty !== undefined
                            ? `FDR ${fx.difficulty}`
                            : 'FDR —'}
                        </span>
                        {perFxXp !== null ? (
                          <span className="font-extrabold text-[#00ff87]">
                            {perFxXp.toFixed(2)}
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-400">GW-lvl</span>
                        )}
                      </span>
                    </div>
                  );
                })}
              </div>

              {isGwLevelOnly && (
                <div className="text-[10px] italic text-slate-400">
                  Gameweek-level projection only
                </div>
              )}
            </div>
          );
        }

        const primaryFx = fixtures[0];
        const oppText = primaryFx
          ? (() => {
              const code = primaryFx.opponent_short ?? primaryFx.opponent ?? primaryFx.display ?? 'TBD';
              const ha = primaryFx.is_home === false ? '(A)' : '(H)';
              return code.includes('(') ? code : `${code} ${ha}`;
            })()
          : (gwItem.display ?? gwItem.opponent ?? 'Fixture TBD');
        const difficulty = gwItem.difficulty ?? primaryFx?.difficulty ?? null;
        const isTbd = gwItem.status === 'UNAVAILABLE' || oppText === 'TBD' || oppText === 'Fixture TBD';

        return (
          <div
            key={gwItem.gw}
            className="flex flex-col justify-between gap-1.5 rounded-xl border border-white/10 bg-[#0d1422] p-2.5 text-xs"
          >
            <div className="flex items-center justify-between gap-1">
              <span className="text-[10px] font-extrabold uppercase tracking-wider text-slate-400 whitespace-nowrap">
                GW{gwItem.gw}
              </span>
              {difficulty !== null && !isTbd && (
                <span
                  className={cn(
                    'rounded font-extrabold tabular-nums whitespace-nowrap',
                    compact ? 'px-1 py-0.5 text-[9px]' : 'px-1.5 py-0.5 text-[10px]',
                    fdrPillClass(difficulty),
                  )}
                >
                  FDR {difficulty}
                </span>
              )}
            </div>

            <div className={cn('font-extrabold leading-tight', isTbd ? 'text-slate-400' : 'text-white')}>
              {oppText}
            </div>

            <div className="font-[var(--font-display)] text-xs font-black text-[#00ff87] tabular-nums">
              {xpVal !== null && xpVal !== undefined ? `${Number(xpVal).toFixed(2)} xP` : '—'}
            </div>
          </div>
        );
      })}
    </div>
  );
}
