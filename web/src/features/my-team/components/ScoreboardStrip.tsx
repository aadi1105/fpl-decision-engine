import { MetricCell } from '@/components/ui/SurfacePrimitives';
import type { SeasonHistoryResponse, UserSquadResponse } from '@/types/domain';
import {
  extractStartersAndBench,
  type DemoModeContext,
  type GameweekBounds,
} from '../utils/myTeamSelectors';

export interface ScoreboardStripProps {
  readonly squad: UserSquadResponse;
  readonly draftSquad?: UserSquadResponse | null;
  readonly seasonHistory?: SeasonHistoryResponse | null;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly selectedGw: number;
}

function formatLiveRefreshTime(isoUtc?: string | null): string | null {
  if (!isoUtc) return null;
  const parsed = new Date(isoUtc);
  if (Number.isNaN(parsed.getTime())) return null;
  try {
    return parsed.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return isoUtc.slice(11, 16) + ' UTC';
  }
}

export function ScoreboardStrip({
  squad,
  draftSquad,
  seasonHistory,
  demo,
  bounds,
  selectedGw,
}: ScoreboardStripProps) {
  const gwNum = squad.gw ?? selectedGw;
  const isFuture = Boolean(
    squad.is_future || squad.squad_kind === 'EDITABLE_DRAFT' || gwNum >= bounds.actionableGw,
  );
  const isLive = Boolean(squad.is_live);
  const liveFetchedAt = squad.live_fetched_at_utc ?? squad.fetched_at_utc ?? null;
  const formattedRefreshTime = isLive && !isFuture ? formatLiveRefreshTime(liveFetchedAt) : null;
  const isLiveDataStale = Boolean(isLive && !isFuture && squad.live_data_stale);
  const hasActiveLiveFixtures = Boolean(squad.has_live_fixtures);
  const hasProvisionalFixtures = Boolean(squad.has_provisional_fixtures);
  const isProvisionalTotal = Boolean(
    !isFuture &&
      !squad.historical_manager_data_unavailable &&
      (squad.gw_points_provisional === true ||
        hasProvisionalFixtures ||
        hasActiveLiveFixtures ||
        (isLive && squad.live_refresh_window !== 'ALL_FINISHED')),
  );
  const officialLiveBonusTotal = Number(squad.official_live_bonus_total ?? 0);
  const estimatedProvBonusTotal = Number(squad.estimated_provisional_bonus_total ?? 0);
  const histUnavailable = Boolean(
    seasonHistory?.history_available === false ||
      seasonHistory?.summary_metrics?.is_available === false,
  );

  let heroTitlePrefix = isFuture ? 'PROJECTED TOTAL' : 'GAMEWEEK SCOREBOARD';
  let heroNumber = '—';
  let heroUnit = 'PTS';
  let heroBreakdown: string | null = null;

  const captainLabel = 'CAPTAIN BONUS';
  let captainValue = '—';
  let benchLabel = 'BENCH';
  let benchValue = '—';
  let thirdLabel = 'TRANSFERS';
  let thirdValue = '—';
  let thirdAccentClass = 'text-[#f2efe9]';
  let seasonTotalValue = '—';
  const rawChip =
    squad.active_chip_display ??
    (squad.active_chip && squad.active_chip !== 'none' ? squad.active_chip.toUpperCase() : 'NONE');
  let chipValue = rawChip;
  const hasActiveChip = chipValue !== 'NONE' && chipValue !== 'Unavailable';

  if (isFuture) {
    const { starters, bench } = extractStartersAndBench(squad);
    const capPlayer = starters.find((p) => p.is_captain);
    const computedBaseXiXp = starters.reduce(
      (sum, p) => sum + Number(p.gw_xp ?? p.projected_xp ?? p.total_xp ?? 0),
      0,
    );
    const computedCapXp = starters.reduce((sum, p) => {
      const xp = Number(p.gw_xp ?? p.projected_xp ?? p.total_xp ?? 0);
      const mult = Number(p.multiplier ?? (p.is_captain ? 2 : 1));
      return sum + xp * Math.max(0, mult - 1);
    }, 0);

    const baseXiXp =
      typeof squad.starting_xi_base_xp === 'number'
        ? squad.starting_xi_base_xp
        : computedBaseXiXp;
    const capXp =
      typeof squad.captain_bonus_xp === 'number' ? squad.captain_bonus_xp : computedCapXp;
    const totalProjXp =
      typeof squad.total_projected_xp === 'number'
        ? squad.total_projected_xp
        : typeof squad.starting_xi_xp === 'number'
          ? squad.starting_xi_xp
          : baseXiXp + capXp;
    const benchXp =
      typeof squad.bench_xp === 'number'
        ? squad.bench_xp
        : bench.reduce((sum, p) => sum + Number(p.gw_xp ?? p.projected_xp ?? p.total_xp ?? 0), 0);

    const isDraftMod = Boolean(squad.is_local_draft || draftSquad?.is_local_draft);
    const seasonTot =
      squad.overall_points ?? seasonHistory?.summary_metrics?.total_points ?? null;

    heroTitlePrefix = 'PROJECTED TOTAL';
    heroNumber = totalProjXp.toFixed(2);
    heroUnit = 'XP (INCL. CAP)';
    heroBreakdown = `Base XI ${baseXiXp.toFixed(2)} + Cap ${capXp.toFixed(2)}`;

    captainValue = capPlayer
      ? `+${capXp.toFixed(2)} xP (${capPlayer.web_name})`
      : `+${capXp.toFixed(2)} xP`;
    benchLabel = 'BENCH XP';
    benchValue = `${benchXp.toFixed(2)} xP`;
    thirdLabel = 'DRAFT STATUS';
    thirdValue = isDraftMod
      ? 'Local Edits Saved'
      : demo.isPublicSnapshotDemo
        ? 'Matches Reference'
        : `Matches GW${bounds.confirmedGw}`;
    thirdAccentClass = isDraftMod ? 'text-[#ebc274]' : 'text-[#3fd697]';
    seasonTotalValue =
      seasonTot !== null
        ? `${seasonTot} pts`
        : histUnavailable || demo.isPublicSnapshotDemo
          ? 'N/A (Demo)'
          : 'Pre-season';
  } else if (squad.historical_manager_data_unavailable) {
    heroNumber = 'N/A';
    heroUnit = 'DEMO (NO MANAGER HISTORY)';
    captainValue = 'Unavailable';
    benchValue = 'Unavailable';
    thirdValue = 'Unavailable';
    thirdAccentClass = 'text-[#8a978f]';
    seasonTotalValue = 'N/A (Demo)';
    chipValue = 'Unavailable';
  } else {
    const score = squad.net_gw_score ?? squad.starting_xi_points;
    heroNumber = score !== undefined && score !== null ? String(score) : '—';
    heroUnit = isProvisionalTotal
      ? hasActiveLiveFixtures
        ? 'LIVE PTS'
        : 'PROV. PTS'
      : 'PTS';
    if (isProvisionalTotal) {
      const breakdownParts: string[] = [];
      if (officialLiveBonusTotal > 0) {
        breakdownParts.push(`Incl. +${officialLiveBonusTotal}B prov.`);
      }
      if (estimatedProvBonusTotal > 0) {
        breakdownParts.push(`~+${estimatedProvBonusTotal}B BPS est. (not added)`);
      }
      heroBreakdown =
        breakdownParts.length > 0
          ? breakdownParts.join(' · ')
          : hasActiveLiveFixtures
            ? 'Live matchday scoring · bonus provisional'
            : 'Provisional total · awaiting official FT';
    }
    captainValue = `+${squad.captain_bonus ?? 0} pts`;
    benchValue = `${squad.bench_points ?? 0} pts`;
    thirdValue = `${squad.transfers_count ?? 0} (-${squad.points_cost ?? 0} pts)`;
    seasonTotalValue =
      squad.overall_points !== undefined && squad.overall_points !== null
        ? `${squad.overall_points} pts`
        : 'N/A';
  }

  return (
    <section
      aria-label="Gameweek Scoreboard"
      className="fpl-panel overflow-hidden rounded-[10px]"
    >
      <div className="flex flex-col lg:flex-row lg:items-stretch">
        {/* Purposeful Colour-Blocked Hero Score Block (Space Grotesk + Editorial Italic GW Accent) */}
        <div className="flex items-center justify-between gap-3 border-b border-[#f2efe9]/[0.08] border-l-[3px] border-l-[#29bf80] bg-gradient-to-br from-[#10241b] via-[#0e1914] to-[#0e1310] px-4 py-3.5 lg:w-[292px] lg:shrink-0 lg:border-b-0 lg:border-r xl:w-[312px]">
          <div className="min-w-0">
            <div className="flex items-baseline gap-1.5">
              <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#9aa79f]">
                {heroTitlePrefix}
              </span>
              <span className="fpl-editorial-italic text-[14px] font-semibold text-[#dfa946]">
                · GW{gwNum}
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              <span className="font-display text-[length:var(--text-kpi-hero)] font-bold leading-[0.92] tracking-[-0.01em] text-[#f2efe9] tabular-nums">
                {heroNumber}
              </span>
              <span
                data-testid="gw-score-unit"
                data-provisional={isProvisionalTotal ? 'true' : 'false'}
                className={
                  isProvisionalTotal && !hasActiveLiveFixtures
                    ? 'fpl-chamfer-sm inline-flex items-center bg-[#332711] pl-2 pr-2.5 py-0.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.055em] text-[#ebc274]'
                    : 'fpl-chamfer-sm inline-flex items-center bg-[#153626] pl-2 pr-2.5 py-0.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.055em] text-[#3fd697]'
                }
              >
                {heroUnit}
              </span>
            </div>
            {heroBreakdown && (
              <div className="mt-1.5 font-body text-[13.5px] font-semibold text-[#c0cbc4] tabular-nums">
                {heroBreakdown}
              </div>
            )}
            {isLive && !isFuture && (formattedRefreshTime || isLiveDataStale) && (
              <div
                data-testid="live-refresh-meta"
                className="mt-1.5 flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] font-semibold text-[#9aa79f] tabular-nums"
                title={
                  isLiveDataStale
                    ? squad.live_upstream_error ?? 'Serving cached live snapshot while upstream refreshes'
                    : liveFetchedAt
                      ? `Last live refresh: ${liveFetchedAt}`
                      : undefined
                }
              >
                {isLiveDataStale && (
                  <span className="rounded-[3px] border border-[#dfa946]/40 bg-[#dfa946]/14 px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-[0.06em] text-[#ebc274]">
                    Cached
                  </span>
                )}
                {formattedRefreshTime && <span>Updated {formattedRefreshTime}</span>}
              </div>
            )}
          </div>

          {isLive && (
            <div
              data-testid="live-status-pill-mobile"
              className={
                hasProvisionalFixtures && !hasActiveLiveFixtures
                  ? 'inline-flex shrink-0 items-center gap-1.5 rounded-[4px] border border-[#dfa946]/42 bg-[#dfa946]/14 px-2 py-1 font-mono text-[10px] font-bold tracking-wide text-[#ebc274] lg:hidden'
                  : 'inline-flex shrink-0 items-center gap-1.5 rounded-[4px] border border-[#e05263]/42 bg-[#e05263]/14 px-2 py-1 font-mono text-[10px] font-bold tracking-wide text-[#f39aa4] lg:hidden'
              }
            >
              <span
                className={
                  hasProvisionalFixtures && !hasActiveLiveFixtures
                    ? 'h-1.5 w-1.5 rounded-full bg-[#dfa946]'
                    : 'h-1.5 w-1.5 rounded-full bg-[#e05263]'
                }
                style={{ animation: 'fpl-live-pulse 1.5s infinite' }}
                aria-hidden="true"
              />
              {hasProvisionalFixtures && !hasActiveLiveFixtures ? 'PROVISIONAL' : 'LIVE'}
            </div>
          )}
        </div>

        {/* 5-Cell Secondary Telemetry Strip (Space Grotesk Bold Values + Space Mono Micro-Labels) */}
        <div className="grid flex-1 grid-cols-2 divide-x divide-y divide-[#f2efe9]/[0.07] sm:grid-cols-3 lg:grid-cols-5 lg:divide-y-0">
          <MetricCell
            label={captainLabel}
            value={captainValue}
            valueClassName="text-[#ebc274]"
            className="px-3.5 py-3 lg:flex lg:flex-col lg:justify-center lg:px-4"
          />
          <MetricCell
            label={benchLabel}
            value={benchValue}
            className="px-3.5 py-3 lg:flex lg:flex-col lg:justify-center lg:px-4"
          />
          <MetricCell
            label={thirdLabel}
            value={thirdValue}
            valueClassName={thirdAccentClass}
            className="px-3.5 py-3 lg:flex lg:flex-col lg:justify-center lg:px-4"
          />
          <MetricCell
            label="SEASON TOTAL"
            value={seasonTotalValue}
            valueClassName={
              seasonTotalValue.includes('N/A') ? 'text-[#92a098]' : 'text-[#f2efe9]'
            }
            className="px-3.5 py-3 lg:flex lg:flex-col lg:justify-center lg:px-4"
          />
          <MetricCell
            label="ACTIVE CHIP"
            value={chipValue}
            valueClassName={
              hasActiveChip ? 'text-[#ebc274] uppercase' : 'text-[#8a978f] uppercase'
            }
            className="col-span-2 px-3.5 py-3 sm:col-span-1 lg:flex lg:flex-col lg:justify-center lg:px-4"
          />
        </div>

        {isLive && (
          <div className="hidden items-center border-l border-[#f2efe9]/[0.08] px-4 lg:flex">
            <div
              data-testid="live-status-pill"
              className={
                hasProvisionalFixtures && !hasActiveLiveFixtures
                  ? 'inline-flex items-center gap-2 rounded-[4px] border border-[#dfa946]/42 bg-[#dfa946]/14 px-2.5 py-1 font-mono text-[10px] font-bold tracking-wide text-[#ebc274] whitespace-nowrap'
                  : 'inline-flex items-center gap-2 rounded-[4px] border border-[#e05263]/42 bg-[#e05263]/14 px-2.5 py-1 font-mono text-[10px] font-bold tracking-wide text-[#f39aa4] whitespace-nowrap'
              }
            >
              <span
                className={
                  hasProvisionalFixtures && !hasActiveLiveFixtures
                    ? 'h-2 w-2 rounded-full bg-[#dfa946]'
                    : 'h-2 w-2 rounded-full bg-[#e05263]'
                }
                style={{ animation: 'fpl-live-pulse 1.5s infinite' }}
                aria-hidden="true"
              />
              {hasProvisionalFixtures && !hasActiveLiveFixtures
                ? 'PROVISIONAL · BONUS PENDING'
                : 'LIVE SCORING ACTIVE'}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
