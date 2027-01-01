import * as React from 'react';
import { Info, RefreshCw, ShieldCheck } from 'lucide-react';
import { PlayerCard } from '@/components/squad/PlayerCard';
import { Button, IconButton } from '@/components/ui/Button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { resolveClubKitAsset } from '@/lib/kits';
import {
  formatPlayerPrice,
  resolveDisplayScoredPoints,
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
} from '@/lib/squad/playerCardSemantics';
import type { PositionCode, SquadPlayer } from '@/types/domain';
import { useDraftSquadQuery, useSeasonStateQuery } from './useFoundationPreview';

const PITCH_ROWS: readonly PositionCode[] = ['GKP', 'DEF', 'MID', 'FWD'];

/**
 * Deterministic reference fixtures used solely for the Milestone 1 state showcase strip,
 * allowing visual inspection of Live, Finished, DGW, Blank, GK, and Bench states alongside
 * the live squad fetched from FastAPI.
 */
const CARD_STATE_REFERENCE_PLAYERS: readonly {
  readonly label: string;
  readonly player: SquadPlayer;
}[] = [
  {
    label: 'Upcoming · Cap',
    player: {
      id: 9001,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      now_cost_str: '£10.2m',
      is_starter: true,
      is_captain: true,
      projected_xp: 6.42,
      fixture_gw: 14,
      fixture_status: 'NOT_STARTED',
      gw_fixtures: [{ opponent_short: 'FUL', is_home: true, difficulty: 2, status: 'UPCOMING' }],
    },
  },
  {
    label: 'Live · In-Play',
    player: {
      id: 9002,
      web_name: 'Haaland',
      position: 'FWD',
      team_name: 'MCI',
      now_cost_str: '£14.8m',
      is_starter: true,
      is_vice_captain: true,
      actual_pts: 9,
      projected_xp: 7.15,
      fixture_gw: 14,
      fixture_status: 'LIVE',
      gw_fixtures: [{ opponent_short: 'BRE', is_home: false, difficulty: 3, status: 'LIVE' }],
    },
  },
  {
    label: 'Finished · Final',
    player: {
      id: 9003,
      web_name: 'Raya',
      position: 'GKP',
      team_name: 'ARS',
      now_cost_str: '£5.6m',
      is_starter: true,
      actual_pts: 6,
      projected_xp: 4.18,
      fixture_gw: 13,
      fixture_status: 'FINISHED',
      gw_fixtures: [{ opponent_short: 'EVE', is_home: true, difficulty: 2, status: 'FINISHED' }],
    },
  },
  {
    label: 'Double GW · Mixed',
    player: {
      id: 9004,
      web_name: 'Wirtz',
      position: 'MID',
      team_name: 'LIV',
      now_cost_str: '£9.5m',
      is_starter: true,
      actual_pts: 7,
      projected_xp: 8.94,
      is_double_gw: true,
      gw_fixture_status: 'DOUBLE',
      fixture_gw: 14,
      fixture_display: 'CHE (A) + NEW (H)',
      gw_fixtures: [
        { opponent_short: 'CHE', is_home: false, difficulty: 4, status: 'FINISHED' },
        { opponent_short: 'NEW', is_home: true, difficulty: 3, status: 'UPCOMING' },
      ],
    },
  },
  {
    label: 'Blank GW · Bench',
    player: {
      id: 9005,
      web_name: 'Palmer',
      position: 'MID',
      team_name: 'CHE',
      now_cost_str: '£10.8m',
      is_starter: false,
      is_blank_gw: true,
      gw_fixture_status: 'BLANK',
      fixture_gw: 14,
      fixture_status: 'BLANK',
      projected_xp: 0,
    },
  },
];

function groupStartersByPosition(
  starters: readonly SquadPlayer[],
): Record<PositionCode, SquadPlayer[]> {
  const grouped: Record<PositionCode, SquadPlayer[]> = {
    GKP: [],
    DEF: [],
    MID: [],
    FWD: [],
  };

  for (const player of starters) {
    const pos = String(player.position ?? player.element_type ?? 'MID').toUpperCase();
    if (pos === 'GKP' || pos === 'DEF' || pos === 'MID' || pos === 'FWD') {
      grouped[pos].push(player);
    }
  }
  return grouped;
}

export function FoundationShowcase() {
  const seasonQuery = useSeasonStateQuery();
  const squadQuery = useDraftSquadQuery();
  const [selectedPlayer, setSelectedPlayer] = React.useState<SquadPlayer | null>(null);
  const [showStateDemo, setShowStateDemo] = React.useState<'none' | 'loading' | 'error'>('none');

  const currentGw =
    squadQuery.data?.projection_gw ??
    squadQuery.data?.target_gw ??
    squadQuery.data?.current_gw ??
    seasonQuery.data?.next_actionable_gameweek ??
    seasonQuery.data?.current_gw ??
    null;

  const groupedStarters = React.useMemo(
    () => groupStartersByPosition(squadQuery.data?.starting_11 ?? []),
    [squadQuery.data?.starting_11],
  );

  const formationLabel = React.useMemo(() => {
    const def = groupedStarters.DEF.length;
    const mid = groupedStarters.MID.length;
    const fwd = groupedStarters.FWD.length;
    return def + mid + fwd > 0 ? `${def}-${mid}-${fwd}` : '—';
  }, [groupedStarters]);

  const selectedMeta = selectedPlayer ? resolvePitchCardFixtureMeta(selectedPlayer) : null;
  const selectedKit = selectedPlayer
    ? resolveClubKitAsset(
        selectedPlayer,
        String(selectedPlayer.position ?? selectedPlayer.element_type ?? '') === 'GKP',
      )
    : null;
  const selectedXp = selectedPlayer ? resolvePlayerXp(selectedPlayer) : null;
  const selectedPts = selectedPlayer ? resolveDisplayScoredPoints(selectedPlayer) : null;

  return (
    <div className="min-h-screen text-white">
      {/* Compact Decision Engine Top Bar */}
      <header className="sticky top-0 z-40 border-b border-white/10 bg-[#0b0e14]/92 backdrop-blur-md">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <div className="flex items-center gap-2.5">
            <span className="rounded-md bg-gradient-to-br from-[#00ff87] to-[#00d2ff] px-2 py-0.5 font-[var(--font-display)] text-xs font-black tracking-wide text-[#06130c]">
              FPL AI
            </span>
            <h1 className="font-[var(--font-display)] text-sm font-black tracking-tight text-white">
              2026/27 DECISION ENGINE
            </h1>
            <span className="rounded-full border border-[#00ff87]/35 bg-[#00ff87]/10 px-2.5 py-0.5 text-[11px] font-bold text-[#00ff87]">
              React Foundation · Milestone 1
            </span>
          </div>

          <div className="flex items-center gap-2">
            {currentGw !== null && (
              <span className="rounded-full border border-[#00d2ff]/35 bg-[#00d2ff]/10 px-2.5 py-1 text-xs font-bold text-[#7dd3fc]">
                GW{currentGw}
              </span>
            )}
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-[#121824] px-2.5 py-1 text-xs font-semibold text-slate-300">
              <ShieldCheck className="h-3.5 w-3.5 text-[#00ff87]" aria-hidden="true" />
              Read-Only Preview
            </span>
            <IconButton
              label="Refresh preview queries"
              variant="secondary"
              size="sm"
              onClick={() => {
                void seasonQuery.refetch();
                void squadQuery.refetch();
              }}
            >
              <RefreshCw
                className={squadQuery.isFetching ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'}
                aria-hidden="true"
              />
            </IconButton>
          </div>
        </div>
      </header>

      <main className="mx-auto flex max-w-[1440px] flex-col gap-5 px-4 py-5">
        {/* Live Backend Pitch Preview Section */}
        <section className="rounded-[14px] border border-white/10 bg-[#121824]/85 p-4 shadow-[0_6px_24px_rgba(0,0,0,0.35)]">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-[var(--font-display)] text-base font-extrabold text-white">
                {squadQuery.data?.name || squadQuery.data?.team_name
                  ? `Live Squad Preview · ${squadQuery.data.name ?? squadQuery.data.team_name}${squadQuery.data.manager_name ? ` (${squadQuery.data.manager_name})` : ''}`
                  : 'Live Squad Preview (FastAPI + TanStack Query)'}
              </h2>
              <p className="text-xs text-slate-400">
                Rendered with the React <code className="text-slate-200">PlayerCard</code>,{' '}
                <code className="text-slate-200">FixtureDisplay</code>, and{' '}
                <code className="text-slate-200">PointsDisplay</code> components using promoted
                Candidate v3 club kits served from <code className="text-slate-200">/static/assets/kits/</code>.
              </p>
            </div>

            {squadQuery.data && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <div className="rounded-lg border border-white/10 bg-[#182234] px-3 py-1.5">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Bank
                  </span>
                  <p className="font-[var(--font-display)] text-sm font-black text-[#00ff87]">
                    {squadQuery.data.bank_str ?? '£0.0m'}
                  </p>
                </div>
                <div className="rounded-lg border border-white/10 bg-[#182234] px-3 py-1.5">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Free Transfers
                  </span>
                  <p className="font-[var(--font-display)] text-sm font-black text-white">
                    {squadQuery.data.free_transfers ?? 0} FT
                  </p>
                </div>
                <div className="rounded-lg border border-white/10 bg-[#182234] px-3 py-1.5">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Formation
                  </span>
                  <p className="font-[var(--font-display)] text-sm font-black text-white">
                    {formationLabel}
                  </p>
                </div>
                {squadQuery.data.total_projected_xp !== undefined &&
                  squadQuery.data.total_projected_xp !== null && (
                    <div className="rounded-lg border border-white/10 bg-[#182234] px-3 py-1.5">
                      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                        {currentGw ? `GW${currentGw} Total xP` : 'Total xP'}
                      </span>
                      <p className="font-[var(--font-display)] text-sm font-black text-[#00d2ff]">
                        {Number(squadQuery.data.total_projected_xp).toFixed(2)} xP
                      </p>
                    </div>
                  )}
              </div>
            )}
          </div>

          {squadQuery.isPending ? (
            <LoadingState
              label="Loading squad from FastAPI…"
              detail="Fetching /api/v1/user-squad via TanStack Query."
            />
          ) : squadQuery.isError ? (
            <ErrorState
              title="Backend preview unavailable"
              message={
                squadQuery.error instanceof Error
                  ? squadQuery.error.message
                  : 'Unable to reach /api/v1/user-squad.'
              }
              onRetry={() => void squadQuery.refetch()}
            />
          ) : (
            <div className="flex flex-col gap-3">
              {/* Pitch Surface */}
              <div className="fpl-pitch-surface flex min-h-[440px] flex-col justify-between gap-3.5 px-3 py-4">
                {PITCH_ROWS.map((pos) => (
                  <div
                    key={pos}
                    className="relative z-10 flex flex-wrap justify-center gap-2.5"
                    aria-label={`${pos} row`}
                  >
                    {groupedStarters[pos].map((player) => (
                      <PlayerCard
                        key={player.id ?? player.player_id ?? player.web_name}
                        player={{ ...player, is_starter: true }}
                        fallbackGameweek={currentGw}
                        onSelect={setSelectedPlayer}
                      />
                    ))}
                  </div>
                ))}
              </div>

              {/* Substitutes Bench */}
              <div className="rounded-xl border border-white/10 bg-[#0d1422]/90 p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-[11px] font-extrabold uppercase tracking-wider text-slate-400">
                    Substitutes
                  </span>
                  <span className="text-[11px] text-slate-500">
                    Click any card to open the Radix Dialog inspector
                  </span>
                </div>
                <div className="flex flex-wrap justify-center gap-2.5">
                  {(squadQuery.data.bench ?? []).map((player) => (
                    <PlayerCard
                      key={player.id ?? player.player_id ?? player.web_name}
                      player={{ ...player, is_starter: false }}
                      fallbackGameweek={currentGw}
                      onSelect={setSelectedPlayer}
                    />
                  ))}
                </div>
              </div>
            </div>
          )}
        </section>

        {/* Foundational Card States & UI Primitives Verification Strip */}
        <section className="rounded-[14px] border border-white/10 bg-[#121824]/85 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-[var(--font-display)] text-sm font-extrabold uppercase tracking-wider text-slate-200">
                Foundational Component States Reference
              </h2>
              <p className="text-xs text-slate-400">
                Verifying upcoming, live, finished, mixed Double Gameweek, blank, goalkeeper,
                captaincy, bench, and UI feedback primitives.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant={showStateDemo === 'loading' ? 'primary' : 'secondary'}
                size="sm"
                onClick={() =>
                  setShowStateDemo((prev) => (prev === 'loading' ? 'none' : 'loading'))
                }
              >
                Toggle LoadingState
              </Button>
              <Button
                variant={showStateDemo === 'error' ? 'danger' : 'secondary'}
                size="sm"
                onClick={() => setShowStateDemo((prev) => (prev === 'error' ? 'none' : 'error'))}
              >
                Toggle ErrorState
              </Button>
            </div>
          </div>

          <div className="flex flex-wrap justify-center gap-4 rounded-xl border border-white/10 bg-[#0d1422]/80 p-4">
            {CARD_STATE_REFERENCE_PLAYERS.map(({ label, player }) => (
              <div key={label} className="flex flex-col items-center gap-1.5">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  {label}
                </span>
                <PlayerCard
                  player={player}
                  fallbackGameweek={currentGw ?? 14}
                  onSelect={setSelectedPlayer}
                />
              </div>
            ))}
          </div>

          {showStateDemo === 'loading' && (
            <LoadingState
              compact
              className="mt-3"
              label="Loading projections…"
              detail="Example shared LoadingState primitive."
            />
          )}
          {showStateDemo === 'error' && (
            <ErrorState
              compact
              className="mt-3"
              title="Example API error state"
              message="Demonstrates the shared ErrorState primitive with a retry callback."
              onRetry={() => setShowStateDemo('none')}
              retryLabel="Dismiss Preview"
            />
          )}
        </section>
      </main>

      {/* Accessible Radix Dialog Player Inspector */}
      <Dialog
        open={selectedPlayer !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedPlayer(null);
        }}
      >
        <DialogContent>
          {selectedPlayer && selectedKit && selectedMeta && (
            <>
              <DialogHeader>
                <DialogTitle className="flex items-center gap-2">
                  <span>{selectedPlayer.web_name}</span>
                  {selectedPlayer.is_captain && (
                    <span className="rounded bg-[#00ff87] px-1.5 py-0.5 text-[10px] font-black text-[#06130c]">
                      CAPTAIN
                    </span>
                  )}
                  {selectedPlayer.is_vice_captain && (
                    <span className="rounded bg-[#00d2ff] px-1.5 py-0.5 text-[10px] font-black text-[#06131c]">
                      VICE
                    </span>
                  )}
                </DialogTitle>
                <DialogDescription>
                  {[
                    selectedPlayer.position ?? selectedPlayer.element_type,
                    selectedPlayer.team_name,
                    formatPlayerPrice(selectedPlayer),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </DialogDescription>
              </DialogHeader>

              <div className="mt-4 flex items-center gap-4 rounded-xl border border-white/10 bg-[#0d1422] p-3.5">
                <img
                  src={selectedKit.src}
                  alt={selectedKit.alt}
                  className="h-16 w-16 shrink-0 object-contain drop-shadow-[0_4px_8px_rgba(0,0,0,0.5)]"
                />
                <div className="grid flex-1 grid-cols-2 gap-2 text-xs">
                  <div className="rounded-lg bg-white/5 px-2.5 py-2">
                    <span className="text-[10px] font-bold uppercase text-slate-400">
                      Card State
                    </span>
                    <p className="font-bold capitalize text-white">{selectedMeta.cardState}</p>
                  </div>
                  <div className="rounded-lg bg-white/5 px-2.5 py-2">
                    <span className="text-[10px] font-bold uppercase text-slate-400">
                      {selectedMeta.hasActualPts ? 'Scored Points' : 'Projected xP'}
                    </span>
                    <p className="font-[var(--font-display)] text-sm font-black text-[#00ff87]">
                      {selectedMeta.hasActualPts && selectedPts !== null
                        ? `${selectedPts} pts`
                        : selectedXp !== null
                          ? `${selectedXp.toFixed(2)} xP`
                          : 'N/A'}
                    </p>
                  </div>
                </div>
              </div>

              <div className="mt-3 flex items-start gap-2 rounded-lg border border-[#00d2ff]/25 bg-[#00d2ff]/5 px-3 py-2 text-xs text-slate-300">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#00d2ff]" aria-hidden="true" />
                <span>
                  Accessible Radix Dialog primitive verified. Full player analytics, transfer
                  preview, and Draft actions will migrate in Milestone 2+.
                </span>
              </div>

              <DialogFooter>
                <DialogClose asChild>
                  <Button variant="secondary" size="sm">
                    Close
                  </Button>
                </DialogClose>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
