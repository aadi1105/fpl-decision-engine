import type { UpcomingOutlookGw } from '@/types/domain';
import type { ExplorerPlayerItem } from '../schemas';

export type ExplorerPositionFilter = 'ALL' | 'GKP' | 'DEF' | 'MID' | 'FWD';
export type ExplorerAvailabilityFilter = 'ALL' | 'AVAILABLE' | 'DOUBTFUL' | 'UNAVAILABLE';
export type ExplorerSortMode =
  | 'xp_desc'
  | 'price_desc'
  | 'price_asc'
  | 'xmins_desc'
  | 'points_desc'
  | 'value_desc'
  | 'xg_desc'
  | 'xa_desc'
  | 'gw_pts_desc';
export type ExplorerViewMode = 'cards' | 'table';

export interface ExplorerFilterState {
  readonly search: string;
  readonly position: ExplorerPositionFilter;
  readonly club: string;
  readonly maxPriceTenths: number | null;
  readonly availability: ExplorerAvailabilityFilter;
  readonly sortMode: ExplorerSortMode;
}

export const DEFAULT_EXPLORER_FILTERS: ExplorerFilterState = {
  search: '',
  position: 'ALL',
  club: 'ALL',
  maxPriceTenths: null,
  availability: 'ALL',
  sortMode: 'xp_desc',
};

export interface ClubOption {
  readonly code: string;
  readonly label: string;
}

export function resolveExplorerPosition(p: ExplorerPlayerItem): string {
  return (p.position ?? p.element_type ?? '').toUpperCase();
}

export function resolveExplorerPriceTenths(p: ExplorerPlayerItem): number | null {
  return typeof p.now_cost === 'number' && !Number.isNaN(p.now_cost) ? p.now_cost : null;
}

export function resolveExplorerPriceStr(p: ExplorerPlayerItem): string {
  if (p.price_str) return p.price_str;
  if (p.now_cost_str) return p.now_cost_str;
  const tenths = resolveExplorerPriceTenths(p);
  return tenths !== null ? `£${(tenths / 10).toFixed(1)}m` : 'Unavailable';
}

export function resolveExplorerXp(p: ExplorerPlayerItem): number | null {
  const val = p.total_xp ?? p.expected_points_gw;
  return typeof val === 'number' && !Number.isNaN(val) ? val : null;
}

export function resolveExplorerXMins(p: ExplorerPlayerItem): number | null {
  const val = p.xMins ?? p.expected_minutes;
  return typeof val === 'number' && !Number.isNaN(val) ? val : null;
}

export function resolveExplorerValue(p: ExplorerPlayerItem): number | null {
  const xp = resolveExplorerXp(p);
  const costTenths = resolveExplorerPriceTenths(p);
  if (xp === null || costTenths === null) return null;
  return xp / Math.max(4.0, costTenths / 10.0);
}

export function classifyPlayerAvailability(
  p: ExplorerPlayerItem,
): Exclude<ExplorerAvailabilityFilter, 'ALL'> {
  const status = (p.status ?? 'a').toLowerCase();
  const chance = p.chance_of_playing;
  if (status === 'i' || status === 'u' || status === 's' || status === 'n' || chance === 0) {
    return 'UNAVAILABLE';
  }
  if (status === 'd' || (typeof chance === 'number' && chance > 0 && chance < 100)) {
    return 'DOUBTFUL';
  }
  return 'AVAILABLE';
}

export function extractClubOptions(players: readonly ExplorerPlayerItem[]): ClubOption[] {
  const map = new Map<string, string>();
  for (const p of players) {
    const code = (p.team_name ?? '').trim();
    if (!code) continue;
    if (!map.has(code)) {
      const full = p.team_full_name?.trim();
      map.set(code, full && full !== code ? `${code} — ${full}` : code);
    }
  }
  return Array.from(map.entries())
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => a.code.localeCompare(b.code));
}

function compareNullableNumbers(
  a: number | null | undefined,
  b: number | null | undefined,
  direction: 'asc' | 'desc',
): number {
  const aValid = typeof a === 'number' && !Number.isNaN(a);
  const bValid = typeof b === 'number' && !Number.isNaN(b);
  if (!aValid && !bValid) return 0;
  if (!aValid) return 1;
  if (!bValid) return -1;
  return direction === 'desc' ? b - a : a - b;
}

export function filterAndSortExplorerPlayers(
  players: readonly ExplorerPlayerItem[],
  filters: ExplorerFilterState,
): ExplorerPlayerItem[] {
  const q = filters.search.trim().toLowerCase();

  const filtered = players.filter((p) => {
    if (filters.position !== 'ALL' && resolveExplorerPosition(p) !== filters.position) {
      return false;
    }

    if (filters.club !== 'ALL' && (p.team_name ?? '') !== filters.club) {
      return false;
    }

    if (filters.maxPriceTenths !== null) {
      const cost = resolveExplorerPriceTenths(p);
      if (cost === null || cost > filters.maxPriceTenths) {
        return false;
      }
    }

    if (filters.availability !== 'ALL' && classifyPlayerAvailability(p) !== filters.availability) {
      return false;
    }

    if (q) {
      const web = (p.web_name ?? '').toLowerCase();
      const full = `${p.first_name ?? ''} ${p.second_name ?? ''}`.toLowerCase();
      const team = (p.team_name ?? '').toLowerCase();
      const teamFull = (p.team_full_name ?? '').toLowerCase();
      if (!web.includes(q) && !full.includes(q) && !team.includes(q) && !teamFull.includes(q)) {
        return false;
      }
    }

    return true;
  });

  return filtered.sort((a, b) => {
    let cmp = 0;
    switch (filters.sortMode) {
      case 'price_desc':
        cmp = compareNullableNumbers(resolveExplorerPriceTenths(a), resolveExplorerPriceTenths(b), 'desc');
        break;
      case 'price_asc':
        cmp = compareNullableNumbers(resolveExplorerPriceTenths(a), resolveExplorerPriceTenths(b), 'asc');
        break;
      case 'xmins_desc':
        cmp = compareNullableNumbers(resolveExplorerXMins(a), resolveExplorerXMins(b), 'desc');
        break;
      case 'points_desc':
        cmp = compareNullableNumbers(a.total_points, b.total_points, 'desc');
        break;
      case 'value_desc':
        cmp = compareNullableNumbers(resolveExplorerValue(a), resolveExplorerValue(b), 'desc');
        break;
      case 'xg_desc':
        cmp = compareNullableNumbers(a.expected_goals, b.expected_goals, 'desc');
        break;
      case 'xa_desc':
        cmp = compareNullableNumbers(a.expected_assists, b.expected_assists, 'desc');
        break;
      case 'gw_pts_desc':
        cmp = compareNullableNumbers(a.event_points, b.event_points, 'desc');
        break;
      case 'xp_desc':
      default:
        cmp = compareNullableNumbers(resolveExplorerXp(a), resolveExplorerXp(b), 'desc');
        break;
    }
    if (cmp !== 0) return cmp;
    return a.web_name.localeCompare(b.web_name);
  });
}

export function buildOutlookFromExplorerPlayer(player: ExplorerPlayerItem): UpcomingOutlookGw[] {
  const slots = player.next_3_fixtures ?? [];
  return slots.map((slot) => ({
    gw: slot.gw,
    status: slot.status,
    is_blank: Boolean(slot.is_blank),
    is_double: Boolean(slot.is_double),
    opponent: slot.opponent,
    display: slot.display,
    difficulty: slot.difficulty,
    gw_total_xp: slot.gw_xp,
    fixture_xp_mode: slot.is_blank
      ? 'BLANK_GW'
      : slot.is_double
        ? 'GW_LEVEL_ONLY'
        : 'PER_FIXTURE_MODEL',
    fixtures: (slot.fixtures ?? []).map((fx) => ({
      opponent_short: fx.opponent_short,
      opponent: fx.opponent,
      is_home: fx.is_home,
      difficulty: fx.difficulty,
      display: fx.display,
      projected_xp: slot.is_double ? fx.projected_xp ?? null : slot.gw_xp ?? null,
    })),
  }));
}

export function hasActiveExplorerFilters(filters: ExplorerFilterState): boolean {
  return (
    filters.search.trim().length > 0 ||
    filters.position !== 'ALL' ||
    filters.club !== 'ALL' ||
    filters.maxPriceTenths !== null ||
    filters.availability !== 'ALL'
  );
}
