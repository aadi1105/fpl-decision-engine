import type {
  GameweekItem,
  PositionCode,
  SeasonStateResponse,
  SquadPlayer,
  UserSquadResponse,
} from '@/types/domain';

export type CanonicalGwStatus = 'LIVE' | 'COMPLETED' | 'UPCOMING';

export interface DemoModeContext {
  readonly isPublicSnapshotDemo: boolean;
  readonly isSyntheticDemo: boolean;
  readonly isAnyDemo: boolean;
  readonly syncDisabled: boolean;
  readonly baselineLabel: string;
  readonly baselineShortLabel: string;
}

export function resolveDemoMode(
  seasonState?: SeasonStateResponse | null,
  squad?: UserSquadResponse | null,
): DemoModeContext {
  const demoKind = String(seasonState?.demo_kind ?? squad?.demo_kind ?? '').toLowerCase();
  const isPublicSnapshotDemo = Boolean(
    seasonState?.public_snapshot_mode ||
      demoKind === 'public_snapshot' ||
      (seasonState?.demo_mode && demoKind.includes('public')),
  );
  const isAnyDemo = Boolean(
    isPublicSnapshotDemo || seasonState?.is_demo_mode || seasonState?.demo_mode || demoKind,
  );
  const isSyntheticDemo = isAnyDemo && !isPublicSnapshotDemo;
  const syncDisabled = Boolean(seasonState?.sync_disabled || isAnyDemo);

  const baselineLabel = isPublicSnapshotDemo
    ? 'Demo Reference'
    : isSyntheticDemo
      ? 'Demo Baseline'
      : 'Actual Squad';
  const baselineShortLabel = isPublicSnapshotDemo
    ? 'Reference'
    : isSyntheticDemo
      ? 'Baseline'
      : 'Official';

  return {
    isPublicSnapshotDemo,
    isSyntheticDemo,
    isAnyDemo,
    syncDisabled,
    baselineLabel,
    baselineShortLabel,
  };
}

export function resolveCanonicalGwStatus(gw?: GameweekItem | null): CanonicalGwStatus {
  if (!gw) return 'UPCOMING';
  const raw = String(gw.status ?? '').toUpperCase();
  if (raw === 'LIVE' || raw === 'COMPLETED' || raw === 'UPCOMING') {
    return raw;
  }
  if (gw.finished) return 'COMPLETED';
  return 'UPCOMING';
}

export interface GameweekBounds {
  readonly activeGw: number;
  readonly confirmedGw: number;
  readonly actionableGw: number;
}

export function resolveGameweekBounds(
  seasonState?: SeasonStateResponse | null,
  gameweeks?: readonly GameweekItem[] | null,
  draftSquad?: UserSquadResponse | null,
): GameweekBounds {
  const currentFromList = gameweeks?.find((g) => g.is_current)?.id;
  const nextFromList = gameweeks?.find((g) => g.is_next)?.id;

  const confirmedGw = Number(
    seasonState?.active_gameweek ??
      seasonState?.last_completed_gameweek ??
      seasonState?.latest_completed_gameweek ??
      draftSquad?.confirmed_gw ??
      currentFromList ??
      1,
  );

  const activeGw = Number(seasonState?.active_gameweek ?? currentFromList ?? confirmedGw);

  const actionableGw = Number(
    seasonState?.next_actionable_gameweek ??
      draftSquad?.target_gw ??
      nextFromList ??
      Math.min(38, confirmedGw + 1),
  );

  return { activeGw, confirmedGw, actionableGw };
}

export function resolvePlayerId(player: SquadPlayer): number {
  return Number(player.id ?? player.player_id ?? 0);
}

export function resolvePlayerPos(player: SquadPlayer): PositionCode {
  const raw = String(player.position ?? player.element_type ?? 'MID').toUpperCase();
  if (raw === 'GKP' || raw === 'DEF' || raw === 'MID' || raw === 'FWD') {
    return raw;
  }
  return 'MID';
}

export function extractStartersAndBench(squad?: UserSquadResponse | null): {
  readonly starters: SquadPlayer[];
  readonly bench: SquadPlayer[];
  readonly all15: SquadPlayer[];
  readonly formation: string;
} {
  if (!squad) {
    return { starters: [], bench: [], all15: [], formation: '—' };
  }
  const picks = squad.picks ?? [];
  const starters =
    squad.starting_11 && squad.starting_11.length > 0
      ? [...squad.starting_11]
      : picks.filter((p) => p.is_starter !== false);
  const bench =
    squad.bench && squad.bench.length > 0
      ? [...squad.bench]
      : picks.filter((p) => p.is_starter === false);

  let def = 0;
  let mid = 0;
  let fwd = 0;
  for (const p of starters) {
    const pos = resolvePlayerPos(p);
    if (pos === 'DEF') def += 1;
    else if (pos === 'MID') mid += 1;
    else if (pos === 'FWD') fwd += 1;
  }

  const formation = def + mid + fwd > 0 ? `${def}-${mid}-${fwd}` : '—';
  return { starters, bench, all15: [...starters, ...bench], formation };
}

export function groupStartersByPosition(
  starters: readonly SquadPlayer[],
): Record<PositionCode, SquadPlayer[]> {
  const grouped: Record<PositionCode, SquadPlayer[]> = {
    GKP: [],
    DEF: [],
    MID: [],
    FWD: [],
  };
  for (const p of starters) {
    grouped[resolvePlayerPos(p)].push(p);
  }
  return grouped;
}

export function resolveIsOfficialSnapshotView(
  snapshot: UserSquadResponse | null | undefined,
  selectedGw: number | null,
  actionableGw: number,
): boolean {
  if (!snapshot) {
    return selectedGw !== null && selectedGw < actionableGw;
  }
  return Boolean(
    snapshot.squad_kind === 'ACTUAL_FPL_SQUAD' ||
      snapshot.is_completed === true ||
      snapshot.is_live === true ||
      (typeof snapshot.gw === 'number' && snapshot.gw < actionableGw),
  );
}

/**
 * UI-only formation preview hint for swap buttons; backend `validate_formation=true`
 * on POST /api/v1/user-squad remains authoritative.
 */
export function checkSubstitutionFormationHint(
  starter: SquadPlayer,
  benchPlayer: SquadPlayer,
  starters: readonly SquadPlayer[],
): { readonly legal: boolean; readonly reason: string } {
  const starterId = resolvePlayerId(starter);
  const benchId = resolvePlayerId(benchPlayer);

  if (!starters.some((p) => resolvePlayerId(p) === starterId)) {
    return { legal: false, reason: 'Selected player is not in the Starting XI.' };
  }
  if (starters.some((p) => resolvePlayerId(p) === benchId)) {
    return { legal: false, reason: 'Replacement is already in the Starting XI.' };
  }

  const nextStarters = starters.map((p) =>
    resolvePlayerId(p) === starterId ? benchPlayer : p,
  );
  let gkp = 0;
  let def = 0;
  let mid = 0;
  let fwd = 0;

  for (const p of nextStarters) {
    const pos = resolvePlayerPos(p);
    if (pos === 'GKP') gkp += 1;
    else if (pos === 'DEF') def += 1;
    else if (pos === 'MID') mid += 1;
    else if (pos === 'FWD') fwd += 1;
  }

  if (gkp !== 1) return { legal: false, reason: 'Formation must have exactly 1 Goalkeeper.' };
  if (def < 3) return { legal: false, reason: 'Formation requires at least 3 Defenders.' };
  if (def > 5) return { legal: false, reason: 'Formation cannot exceed 5 Defenders.' };
  if (mid < 2) return { legal: false, reason: 'Formation requires at least 2 Midfielders.' };
  if (mid > 5) return { legal: false, reason: 'Formation cannot exceed 5 Midfielders.' };
  if (fwd < 1) return { legal: false, reason: 'Formation requires at least 1 Forward.' };
  if (fwd > 3) return { legal: false, reason: 'Formation cannot exceed 3 Forwards.' };
  return { legal: true, reason: '' };
}
