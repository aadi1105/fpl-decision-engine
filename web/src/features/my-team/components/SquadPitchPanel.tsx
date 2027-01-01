import { AlertTriangle, Landmark, Lock, Pencil } from 'lucide-react';
import { PlayerCard } from '@/components/squad/PlayerCard';
import { Badge } from '@/components/ui/Badge';
import { cn } from '@/lib/cn';
import {
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
  resolveSquadXpScaleCeiling,
} from '@/lib/squad/playerCardSemantics';
import type { PositionCode, SquadPlayer, UserSquadResponse } from '@/types/domain';
import {
  extractStartersAndBench,
  groupStartersByPosition,
  resolvePlayerId,
  resolvePlayerPos,
  type DemoModeContext,
  type GameweekBounds,
} from '../utils/myTeamSelectors';

const PITCH_ROWS: readonly { readonly pos: PositionCode; readonly zoneLabel: string }[] = [
  { pos: 'GKP', zoneLabel: 'GK' },
  { pos: 'DEF', zoneLabel: 'DEF' },
  { pos: 'MID', zoneLabel: 'MID' },
  { pos: 'FWD', zoneLabel: 'FWD' },
];

export interface SquadPitchPanelProps {
  readonly squad: UserSquadResponse;
  readonly draftSquad?: UserSquadResponse | null;
  readonly officialSquad?: UserSquadResponse | null;
  readonly isOfficialSnapshotView: boolean;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly selectedGw: number;
  readonly onSelectPlayer: (player: SquadPlayer, isStarter: boolean) => void;
}

export function SquadPitchPanel({
  squad,
  draftSquad,
  officialSquad,
  isOfficialSnapshotView,
  demo,
  bounds,
  selectedGw,
  onSelectPlayer,
}: SquadPitchPanelProps) {
  const baseSquad = draftSquad ?? squad;
  const viewGw = Number(
    squad.gw ?? (isOfficialSnapshotView ? bounds.confirmedGw : bounds.actionableGw),
  );
  const isOlderHistoricalGw = isOfficialSnapshotView && viewGw < bounds.confirmedGw;
  const isDraftModified = Boolean(baseSquad.is_local_draft);
  const isStaleVsOfficial =
    !isOfficialSnapshotView &&
    Boolean(squad.draft_based_on_older_official || baseSquad.draft_based_on_older_official);

  const { starters, bench, all15, formation } = extractStartersAndBench(squad);
  const groupedStarters = groupStartersByPosition(starters);
  // Consistent xP bar ceiling shared identically across all 15 starters & substitutes
  const xpScaleCeiling = resolveSquadXpScaleCeiling(all15);
  const hasProjectedXpBars = all15.some(
    (p) => resolvePitchCardFixtureMeta(p).cardState !== 'finished' && resolvePlayerXp(p) !== null,
  );

  // Resolve financial summary strip values accurately for current view state
  let bankLabel = 'Bank Available';
  let bankStr = '£0.0m';
  let ftsLabel = 'Free Transfers';
  let ftsDisplay = '—';
  let fourthLabel = `GW${viewGw} Total xP`;
  let fourthDisplay = '—';

  if (!isOfficialSnapshotView) {
    const draftBankRaw = squad.bank ?? baseSquad.bank ?? 0;
    bankStr = squad.bank_str ?? `£${(draftBankRaw / 10).toFixed(1)}m`;
    const draftFts = squad.free_transfers ?? baseSquad.free_transfers;
    const draftHitPts = Number(
      squad.draft_transfer_hit_pts ?? baseSquad.draft_transfer_hit_pts ?? 0,
    );
    if (draftFts !== undefined && draftFts !== null) {
      ftsDisplay = draftHitPts > 0 ? `${draftFts} FT (-${draftHitPts} pts)` : `${draftFts} FT`;
    }
    const xiXp =
      squad.total_projected_xp ??
      squad.starting_xi_xp ??
      baseSquad.total_projected_xp ??
      baseSquad.starting_xi_xp ??
      null;
    fourthLabel = `GW${viewGw} Total xP`;
    fourthDisplay = xiXp !== null ? `${xiXp.toFixed(2)} xP` : '—';
  } else if (isOlderHistoricalGw) {
    bankLabel = `GW${viewGw} Bank`;
    bankStr =
      squad.bank !== undefined && squad.bank !== null
        ? `£${(squad.bank / 10).toFixed(1)}m`
        : '—';
    ftsLabel = `GW${viewGw} Transfers`;
    if (squad.historical_manager_data_unavailable) {
      ftsDisplay = 'Unavailable';
      fourthLabel = `GW${viewGw} Score`;
      fourthDisplay = 'N/A (Demo)';
    } else {
      const xfers = squad.transfers_count ?? 0;
      const ptsCost = squad.points_cost ?? 0;
      ftsDisplay = ptsCost > 0 ? `${xfers} (-${ptsCost} pts)` : `${xfers} made`;
      fourthLabel = `GW${viewGw} Score`;
      const histScore = squad.net_gw_score ?? squad.starting_xi_points;
      fourthDisplay =
        histScore !== undefined && histScore !== null ? `${histScore} pts` : '—';
    }
  } else {
    const offBankRaw = squad.bank ?? officialSquad?.bank ?? baseSquad.bank ?? 0;
    bankStr = `£${(offBankRaw / 10).toFixed(1)}m`;
    const offFts =
      officialSquad?.free_transfers ?? squad.free_transfers ?? baseSquad.free_transfers;
    ftsDisplay = offFts !== undefined && offFts !== null ? `${offFts} FT` : '—';
    const offXp =
      officialSquad?.total_projected_xp ??
      officialSquad?.starting_xi_xp ??
      squad.starting_xi_xp ??
      null;
    if (offXp !== null) {
      fourthLabel = `GW${bounds.actionableGw} Total xP`;
      fourthDisplay = `${offXp.toFixed(2)} xP`;
    } else {
      fourthLabel = `GW${viewGw} Score`;
      const currScore = squad.net_gw_score ?? squad.starting_xi_points;
      fourthDisplay =
        currScore !== undefined && currScore !== null ? `${currScore} pts` : '—';
    }
  }

  const teamName = squad.team_name ?? squad.name ?? baseSquad.team_name ?? baseSquad.name;
  const managerName = squad.manager_name ?? baseSquad.manager_name;
  const managerSubtitle =
    teamName && managerName
      ? `${teamName} · ${managerName}`
      : teamName || managerName || '';

  const pitchHeadingPrefix = isOfficialSnapshotView
    ? `${demo.baselineLabel} XI`
    : 'Editable Draft XI';

  let outfieldSubIdx = 0;

  return (
    <section
      data-slot="squad-pitch-panel"
      className={cn(
        'fpl-panel overflow-hidden rounded-[10px]',
        isOfficialSnapshotView
          ? 'border-t-2 border-t-[#29bf80]'
          : isStaleVsOfficial
            ? 'border-t-2 border-t-[#e05263]'
            : 'border-t-2 border-t-[#dfa946]',
      )}
    >
      {/* Squad Identity Header (Space Grotesk + Selective Editorial Italic GW Reference) */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-3 sm:px-4">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h2 className="inline-flex items-baseline gap-2 font-display text-[20px] font-bold uppercase tracking-[0.025em] text-[#f2efe9]">
            {isOfficialSnapshotView ? (
              <Landmark className="h-4 w-4 shrink-0 self-center text-[#3fd697]" aria-hidden="true" />
            ) : (
              <Pencil className="h-4 w-4 shrink-0 self-center text-[#dfa946]" aria-hidden="true" />
            )}
            <span>{pitchHeadingPrefix}</span>
            <span
              className={cn(
                'fpl-editorial-italic text-[18.5px] font-semibold normal-case tracking-normal',
                isOfficialSnapshotView ? 'text-[#3fd697]' : 'text-[#dfa946]',
              )}
            >
              · GW{viewGw}
            </span>
          </h2>
          {managerSubtitle && (
            <span className="truncate font-body text-[13.5px] font-semibold text-[#a6b3ab]">
              / {managerSubtitle}
            </span>
          )}
        </div>

        {isOfficialSnapshotView ? (
          <Badge tone="emerald" className="fpl-chamfer-sm rounded-none pr-3">
            <Lock className="h-3 w-3" aria-hidden="true" />
            {demo.isPublicSnapshotDemo
              ? 'Fictional Reference'
              : demo.isSyntheticDemo
                ? 'Read-Only Demo'
                : 'Read-Only Official'}
          </Badge>
        ) : isStaleVsOfficial ? (
          <Badge tone="rose" className="fpl-chamfer-sm rounded-none pr-3">
            <AlertTriangle className="h-3 w-3" aria-hidden="true" />
            Older Official Base
          </Badge>
        ) : (
          <Badge tone="amber" className="fpl-chamfer-sm rounded-none pr-3">
            <Pencil className="h-3 w-3" aria-hidden="true" />
            {isDraftModified ? 'Modified Draft' : 'Editable Sandbox'}
          </Badge>
        )}
      </div>

      {/* Integrated Financial & Tactical Ribbon (Space Grotesk Numerals + Space Mono Labels) */}
      <div
        aria-label="Squad Financial Summary"
        className="grid grid-cols-2 divide-x divide-y divide-[#f2efe9]/[0.07] border-y border-[#f2efe9]/[0.08] bg-[#0e1310] sm:grid-cols-4 sm:divide-y-0"
      >
        <div className="px-3.5 py-2.5 sm:px-4">
          <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
            {bankLabel}
          </div>
          <div className="fpl-display-metric mt-0.5 text-[25px] font-bold leading-tight text-[#3fd697]">
            {bankStr}
          </div>
        </div>

        <div className="px-3.5 py-2.5 sm:px-4">
          <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
            {ftsLabel}
          </div>
          <div className="fpl-display-metric mt-0.5 text-[25px] font-bold leading-tight text-[#f2efe9]">
            {ftsDisplay}
          </div>
        </div>

        <div className="px-3.5 py-2.5 sm:px-4">
          <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
            Formation
          </div>
          <div className="fpl-display-metric mt-0.5 text-[25px] font-bold leading-tight text-[#f2efe9]">
            {formation}
          </div>
        </div>

        <div className="px-3.5 py-2.5 sm:px-4">
          <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#92a098]">
            {fourthLabel}
          </div>
          <div className="fpl-display-metric mt-0.5 text-[25px] font-bold leading-tight text-[#e2e7e3]">
            {fourthDisplay}
          </div>
        </div>
      </div>

      {/* Inlaid Floodlit Stadium Pitch with Tactical Geometry & Zone Markers */}
      <div className="p-2 sm:p-3">
        <div className="fpl-pitch-surface flex min-h-[388px] flex-col justify-between gap-2.5 px-1.5 py-3.5 sm:min-h-[510px] sm:gap-3.5 sm:px-5 sm:py-4 lg:min-h-[540px] 2xl:min-h-[590px] 2xl:py-5">
          <div className="fpl-pitch-markings" aria-hidden="true">
            <div className="fpl-pitch-corner is-tl" />
            <div className="fpl-pitch-corner is-tr" />
            <div className="fpl-pitch-corner is-bl" />
            <div className="fpl-pitch-corner is-br" />
            <div className="fpl-pitch-halfspace-left" />
            <div className="fpl-pitch-halfspace-right" />
            <div className="fpl-pitch-box-top" />
            <div className="fpl-pitch-center-spot" />
            <div className="fpl-pitch-box-bottom" />
          </div>

          {PITCH_ROWS.map(({ pos, zoneLabel }) => (
            <div
              key={pos}
              aria-label={`${pos} row`}
              className="relative z-10 flex flex-nowrap items-start justify-center gap-[var(--pitch-row-gap)]"
            >
              <span className="fpl-pitch-zone-tag" aria-hidden="true">
                {zoneLabel}
              </span>
              {groupedStarters[pos].map((player) => (
                <PlayerCard
                  key={resolvePlayerId(player) || player.web_name}
                  player={{ ...player, is_starter: true }}
                  fallbackGameweek={selectedGw}
                  xpScaleCeiling={xpScaleCeiling}
                  onSelect={(selected) => onSelectPlayer(selected, true)}
                />
              ))}
            </div>
          ))}
        </div>

        {/* Unobtrusive xP Strength-Bar Colour Tier Legend */}
        {hasProjectedXpBars && (
          <div
            data-testid="xp-tier-legend"
            aria-label="xP strength bar tier thresholds"
            className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1"
          >
            <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#7e8b83]">
              xP Bar Tier
            </span>
            <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 font-mono text-[10px] font-bold tracking-[0.02em] text-[#b3beb7]">
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#29bf80]"
                  aria-hidden="true"
                />
                <span>4.00+ xP</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#dfa946]"
                  aria-hidden="true"
                />
                <span>3.00–3.99</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="inline-block h-[3.5px] w-3.5 rounded-[1px] bg-[#c96b70]"
                  aria-hidden="true"
                />
                <span>&lt;3.00</span>
              </span>
            </div>
          </div>
        )}
      </div>

      {/* Docked Technical Substitutes Strip */}
      <div className="border-t border-[#f2efe9]/[0.08] bg-[#0e1310] px-2.5 py-3 sm:px-4">
        <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
          <div className="flex items-baseline gap-2">
            <span className="font-body text-[14.5px] font-extrabold uppercase tracking-[0.055em] text-[#f2efe9]">
              Substitutes
            </span>
            <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
              // BENCH ORDER
            </span>
          </div>
          <span className="fpl-editorial-italic text-[13.5px] text-[#aebcb4]">
            {isOfficialSnapshotView
              ? 'Select any player for profile & fixture runway'
              : 'Select any player to transfer, substitute, or set captaincy'}
          </span>
        </div>

        <div className="flex flex-nowrap items-start justify-center gap-[var(--pitch-row-gap)] sm:gap-3.5">
          {bench.map((player) => {
            const isGk = resolvePlayerPos(player) === 'GKP';
            if (!isGk) outfieldSubIdx += 1;
            const slotLabel = isGk ? 'GKP' : `SUB ${outfieldSubIdx}`;

            return (
              <div
                key={resolvePlayerId(player) || player.web_name}
                className="flex flex-col items-center gap-1"
              >
                <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#92a098] sm:text-[10.5px]">
                  {slotLabel}
                </span>
                <PlayerCard
                  player={{ ...player, is_starter: false }}
                  fallbackGameweek={selectedGw}
                  xpScaleCeiling={xpScaleCeiling}
                  onSelect={(selected) => onSelectPlayer(selected, false)}
                />
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
