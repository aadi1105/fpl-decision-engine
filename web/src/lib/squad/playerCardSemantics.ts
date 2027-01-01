import type { CardState, FixtureStatus, GameweekFixture, SquadPlayer } from '@/types/domain';

export interface PitchCardFixtureMeta {
  readonly fxStatus: string;
  readonly hasPlayedOrStartedFixture: boolean;
  readonly hasActualPts: boolean;
  readonly hasLiveFixture: boolean;
  readonly hasFinishedProvisionalFixture: boolean;
  readonly hasProvisionalFixture: boolean;
  readonly isPostponedFixture: boolean;
  readonly officialLiveBonus: number;
  readonly estimatedProvisionalBonus: number | null;
  readonly bonusConfirmed: boolean;
  readonly liveBps: number | null;
  readonly bonusSource: string;
  readonly isPendingSub: boolean;
  readonly isDnp: boolean;
  readonly gwFixtures: readonly GameweekFixture[];
  readonly perFixtureStatuses: readonly FixtureStatus[];
  readonly cardState: CardState;
}

export function normalizeSingleFixtureStatus(
  fx: GameweekFixture | null | undefined,
  fallbackStatus: FixtureStatus = 'UPCOMING',
): FixtureStatus {
  if (!fx || typeof fx !== 'object') {
    return fallbackStatus;
  }

  const raw = String(fx.status ?? '').toUpperCase();
  if (raw === 'FINISHED_PROVISIONAL') return 'FINISHED_PROVISIONAL';
  if (raw === 'FINISHED' || raw === 'FT') return 'FINISHED';
  if (raw === 'LIVE' || raw === 'IN_PLAY') return 'LIVE';
  if (raw === 'POSTPONED' || raw === 'PPD') return 'POSTPONED';
  if (raw === 'UPCOMING' || raw === 'NOT_STARTED' || raw === 'SCHEDULED') return 'UPCOMING';
  if (fx.finished === true) return 'FINISHED';
  if (fx.finished_provisional === true) return 'FINISHED_PROVISIONAL';
  if (fx.started === true) return 'LIVE';

  return fallbackStatus;
}

export function resolvePitchCardFixtureMeta(player: SquadPlayer): PitchCardFixtureMeta {
  const fxStatus = String(player.fixture_status ?? '').toUpperCase();
  const pointsStatus = String(player.points_status ?? '').toUpperCase();
  const hasPlayedOrStartedFixture = !['NOT_STARTED', 'POSTPONED', 'BLANK'].includes(fxStatus);
  const gwFixtures = Array.isArray(player.gw_fixtures) ? player.gw_fixtures : [];
  const fallbackSingleStatus: FixtureStatus =
    fxStatus === 'FINISHED'
      ? 'FINISHED'
      : fxStatus === 'FINISHED_PROVISIONAL'
        ? 'FINISHED_PROVISIONAL'
        : fxStatus === 'LIVE'
          ? 'LIVE'
          : fxStatus === 'POSTPONED'
            ? 'POSTPONED'
            : 'UPCOMING';

  const perFixtureStatuses = gwFixtures.map((fx) =>
    normalizeSingleFixtureStatus(fx, fallbackSingleStatus),
  );
  const hasLiveFixture = perFixtureStatuses.includes('LIVE') || fxStatus === 'LIVE';
  const hasFinishedProvisionalFixture =
    perFixtureStatuses.includes('FINISHED_PROVISIONAL') || fxStatus === 'FINISHED_PROVISIONAL';
  const hasProvisionalFixture =
    hasFinishedProvisionalFixture ||
    (hasLiveFixture && player.bonus_confirmed !== true) ||
    player.is_provisional === true;
  const isPostponedFixture =
    fxStatus === 'POSTPONED' ||
    (perFixtureStatuses.length > 0 && perFixtureStatuses.every((status) => status === 'POSTPONED'));
  const hasAnyUpcoming = perFixtureStatuses.includes('UPCOMING') || fxStatus === 'NOT_STARTED';
  const allFixturesFinished =
    perFixtureStatuses.length > 0 && perFixtureStatuses.every((status) => status === 'FINISHED');
  const hasActualPts =
    player.actual_pts !== undefined && player.actual_pts !== null && hasPlayedOrStartedFixture;

  const bonusConfirmed =
    player.bonus_confirmed === true ||
    (!hasLiveFixture &&
      !hasFinishedProvisionalFixture &&
      player.is_provisional !== true &&
      (allFixturesFinished || fxStatus === 'FINISHED'));

  const rawOfficialBonus = player.official_live_bonus ?? player.live_bonus ?? 0;
  const officialLiveBonus =
    Number.isFinite(Number(rawOfficialBonus)) && Number(rawOfficialBonus) > 0
      ? Math.round(Number(rawOfficialBonus))
      : 0;

  const rawEstimatedBonus = player.estimated_provisional_bonus;
  const estimatedProvisionalBonus =
    !bonusConfirmed &&
    rawEstimatedBonus !== undefined &&
    rawEstimatedBonus !== null &&
    Number.isFinite(Number(rawEstimatedBonus))
      ? Math.round(Number(rawEstimatedBonus))
      : null;

  const liveBps =
    player.live_bps !== undefined &&
    player.live_bps !== null &&
    Number.isFinite(Number(player.live_bps))
      ? Math.round(Number(player.live_bps))
      : null;

  const bonusSource =
    String(player.bonus_source ?? '').toUpperCase() ||
    (bonusConfirmed
      ? 'CONFIRMED'
      : estimatedProvisionalBonus !== null
        ? 'BPS_ESTIMATE'
        : officialLiveBonus > 0
          ? 'OFFICIAL_LIVE'
          : hasLiveFixture || hasFinishedProvisionalFixture
            ? 'PENDING'
            : 'NONE');

  const isPendingSub = pointsStatus === 'PENDING_SUB';
  const isDnp = pointsStatus === 'PROVISIONAL_DNP' || pointsStatus === 'FINAL_DNP';

  let cardState: CardState = 'upcoming';
  if (hasLiveFixture || hasFinishedProvisionalFixture || player.is_provisional === true) {
    // Keep active and provisional-FT fixtures distinct from finalized FINISHED state
    cardState = 'live';
  } else if (hasActualPts && hasAnyUpcoming) {
    // Mixed DGW (e.g. Match 1 finished, Match 2 still upcoming): keep card active/in-progress
    cardState = 'live';
  } else if (
    hasActualPts &&
    (allFixturesFinished ||
      fxStatus === 'FINISHED' ||
      (perFixtureStatuses.length === 0 && hasPlayedOrStartedFixture))
  ) {
    cardState = 'finished';
  } else if (!hasActualPts && allFixturesFinished) {
    cardState = 'finished';
  }

  return {
    fxStatus,
    hasPlayedOrStartedFixture,
    hasActualPts,
    hasLiveFixture,
    hasFinishedProvisionalFixture,
    hasProvisionalFixture,
    isPostponedFixture,
    officialLiveBonus,
    estimatedProvisionalBonus,
    bonusConfirmed,
    liveBps,
    bonusSource,
    isPendingSub,
    isDnp,
    gwFixtures,
    perFixtureStatuses,
    cardState,
  };
}

export function resolvePlayerXp(player: SquadPlayer): number | null {
  const candidates = [
    player.projected_xp,
    player.gw_xp,
    player.expected_points_gw,
    player.gw0_xp,
    player.total_xp,
  ];
  for (const raw of candidates) {
    if (raw !== undefined && raw !== null) {
      const numeric = Number(raw);
      if (!Number.isNaN(numeric)) {
        return numeric;
      }
    }
  }
  return null;
}

/**
 * Calibrated single-gameweek FPL xP ceiling for the player-card strength bar.
 * Anchoring at 8.00 xP keeps single-GW proportions honest across all 15 players
 * (preventing tiny 0.1–0.2 xP deltas from appearing exaggerated), while expanding
 * uniformly if any player in a Double Gameweek squad exceeds 8.00 xP.
 */
export const XP_STRENGTH_BASELINE_CEILING = 8.0;

export const XP_TIER_HIGH_THRESHOLD = 4.0;
export const XP_TIER_MEDIUM_THRESHOLD = 3.0;

export type XpStrengthTier = 'high' | 'medium' | 'low';

/**
 * Maps an absolute single-gameweek xP projection to its semantic strength-bar colour tier:
 * - high   (>= 4.00): Turf Emerald (#29BF80)
 * - medium (3.00–3.99): Burnished Gold (#DFA946)
 * - low    (< 3.00): Muted Rose (#C96B70)
 */
export function resolvePlayerXpTier(xp: number | null): XpStrengthTier | null {
  if (xp === null || !Number.isFinite(xp)) {
    return null;
  }
  if (xp >= XP_TIER_HIGH_THRESHOLD) {
    return 'high';
  }
  if (xp >= XP_TIER_MEDIUM_THRESHOLD) {
    return 'medium';
  }
  return 'low';
}

export function resolveSquadXpScaleCeiling(players: readonly SquadPlayer[]): number {
  let maxXp = 0;
  for (const player of players) {
    const xp = resolvePlayerXp(player);
    if (xp !== null && Number.isFinite(xp) && xp > maxXp) {
      maxXp = xp;
    }
  }
  return Math.max(XP_STRENGTH_BASELINE_CEILING, maxXp);
}

export function resolvePlayerXpStrengthPct(
  xp: number | null,
  scaleCeiling: number = XP_STRENGTH_BASELINE_CEILING,
): number | null {
  if (xp === null || !Number.isFinite(xp)) {
    return null;
  }
  const safeCeiling =
    Number.isFinite(scaleCeiling) && scaleCeiling > 0
      ? scaleCeiling
      : XP_STRENGTH_BASELINE_CEILING;
  const clamped = Math.min(100, Math.max(0, (xp / safeCeiling) * 100));
  return Math.round(clamped * 10) / 10;
}

export function resolveDisplayScoredPoints(player: SquadPlayer): number | null {
  if (player.actual_pts === undefined || player.actual_pts === null) {
    return null;
  }
  const isEffStarter =
    player.effective_starter !== undefined ? player.effective_starter : player.is_starter !== false;
  if (isEffStarter) {
    const mult =
      player.effective_multiplier !== undefined
        ? player.effective_multiplier
        : player.is_captain
          ? 2
          : (player.multiplier ?? 1);
    return player.actual_pts * (mult > 0 ? mult : 1);
  }
  return player.actual_pts;
}

export function formatPlayerPrice(player: SquadPlayer): string {
  if (player.now_cost_str) return player.now_cost_str;
  if (player.price_str) return player.price_str;
  if (player.now_cost !== undefined && player.now_cost !== null) {
    return `£${(player.now_cost / 10).toFixed(1)}m`;
  }
  return '';
}
