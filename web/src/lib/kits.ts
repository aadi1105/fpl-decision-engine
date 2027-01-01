export type KitVariant = 'home' | 'gk';

export interface ClubKitEntry {
  readonly teamId: number;
  readonly name: string;
  readonly home: string;
  readonly gk: string;
}

export interface ResolvedKitAsset {
  readonly code: string;
  readonly variant: KitVariant;
  readonly src: string;
  readonly fallbackSrc: string;
  readonly alt: string;
  readonly isFallback: boolean;
}

export interface KitLookupInput {
  readonly team_name?: string | null;
  readonly club_short?: string | null;
  readonly team_id?: number | null;
}

export const CLUB_KIT_FALLBACK: Readonly<Record<KitVariant, string>> = Object.freeze({
  home: '/static/assets/kits/generic-home.svg',
  gk: '/static/assets/kits/generic-gk.svg',
});

/**
 * Authoritative 20-club mapping pointing directly to the promoted Candidate v3 SVG assets
 * served by FastAPI under /static/assets/kits/.
 */
export const CLUB_KIT_ASSETS: Readonly<Record<string, ClubKitEntry>> = Object.freeze({
  ARS: { teamId: 1, name: 'Arsenal', home: '/static/assets/kits/ars-home.svg', gk: '/static/assets/kits/ars-gk.svg' },
  AVL: { teamId: 2, name: 'Aston Villa', home: '/static/assets/kits/avl-home.svg', gk: '/static/assets/kits/avl-gk.svg' },
  BOU: { teamId: 3, name: 'Bournemouth', home: '/static/assets/kits/bou-home.svg', gk: '/static/assets/kits/bou-gk.svg' },
  BRE: { teamId: 4, name: 'Brentford', home: '/static/assets/kits/bre-home.svg', gk: '/static/assets/kits/bre-gk.svg' },
  BHA: { teamId: 5, name: 'Brighton', home: '/static/assets/kits/bha-home.svg', gk: '/static/assets/kits/bha-gk.svg' },
  CHE: { teamId: 6, name: 'Chelsea', home: '/static/assets/kits/che-home.svg', gk: '/static/assets/kits/che-gk.svg' },
  COV: { teamId: 7, name: 'Coventry City', home: '/static/assets/kits/cov-home.svg', gk: '/static/assets/kits/cov-gk.svg' },
  CRY: { teamId: 8, name: 'Crystal Palace', home: '/static/assets/kits/cry-home.svg', gk: '/static/assets/kits/cry-gk.svg' },
  EVE: { teamId: 9, name: 'Everton', home: '/static/assets/kits/eve-home.svg', gk: '/static/assets/kits/eve-gk.svg' },
  FUL: { teamId: 10, name: 'Fulham', home: '/static/assets/kits/ful-home.svg', gk: '/static/assets/kits/ful-gk.svg' },
  HUL: { teamId: 11, name: 'Hull City', home: '/static/assets/kits/hul-home.svg', gk: '/static/assets/kits/hul-gk.svg' },
  IPS: { teamId: 12, name: 'Ipswich Town', home: '/static/assets/kits/ips-home.svg', gk: '/static/assets/kits/ips-gk.svg' },
  LEE: { teamId: 13, name: 'Leeds', home: '/static/assets/kits/lee-home.svg', gk: '/static/assets/kits/lee-gk.svg' },
  LIV: { teamId: 14, name: 'Liverpool', home: '/static/assets/kits/liv-home.svg', gk: '/static/assets/kits/liv-gk.svg' },
  MCI: { teamId: 15, name: 'Man City', home: '/static/assets/kits/mci-home.svg', gk: '/static/assets/kits/mci-gk.svg' },
  MUN: { teamId: 16, name: 'Man Utd', home: '/static/assets/kits/mun-home.svg', gk: '/static/assets/kits/mun-gk.svg' },
  NEW: { teamId: 17, name: 'Newcastle', home: '/static/assets/kits/new-home.svg', gk: '/static/assets/kits/new-gk.svg' },
  NFO: { teamId: 18, name: "Nott'm Forest", home: '/static/assets/kits/nfo-home.svg', gk: '/static/assets/kits/nfo-gk.svg' },
  TOT: { teamId: 19, name: 'Spurs', home: '/static/assets/kits/tot-home.svg', gk: '/static/assets/kits/tot-gk.svg' },
  SUN: { teamId: 20, name: 'Sunderland', home: '/static/assets/kits/sun-home.svg', gk: '/static/assets/kits/sun-gk.svg' },
});

export const FPL_TEAM_ID_TO_CLUB_CODE: Readonly<Record<number, string>> = Object.freeze({
  1: 'ARS',
  2: 'AVL',
  3: 'BOU',
  4: 'BRE',
  5: 'BHA',
  6: 'CHE',
  7: 'COV',
  8: 'CRY',
  9: 'EVE',
  10: 'FUL',
  11: 'HUL',
  12: 'IPS',
  13: 'LEE',
  14: 'LIV',
  15: 'MCI',
  16: 'MUN',
  17: 'NEW',
  18: 'NFO',
  19: 'TOT',
  20: 'SUN',
});

export function resolveClubKitAsset(
  playerOrTeam: string | KitLookupInput | null | undefined,
  isGoalkeeper = false,
): ResolvedKitAsset {
  const variant: KitVariant = isGoalkeeper ? 'gk' : 'home';
  const fallbackSrc = CLUB_KIT_FALLBACK[variant];
  let rawCode = '';
  let rawTeamId: number | null = null;

  if (typeof playerOrTeam === 'string') {
    rawCode = playerOrTeam.trim().toUpperCase();
  } else if (playerOrTeam && typeof playerOrTeam === 'object') {
    rawCode = String(playerOrTeam.team_name ?? playerOrTeam.club_short ?? '').trim().toUpperCase();
    if (playerOrTeam.team_id !== undefined && playerOrTeam.team_id !== null) {
      rawTeamId = Number(playerOrTeam.team_id);
    }
  }

  // 1. Exact canonical 3-letter FPL club code match
  const byCode = rawCode ? CLUB_KIT_ASSETS[rawCode] : undefined;
  if (byCode) {
    return {
      code: rawCode,
      variant,
      src: byCode[variant],
      fallbackSrc,
      alt: `${byCode.name} ${isGoalkeeper ? 'goalkeeper' : 'home'} shirt`,
      isFallback: false,
    };
  }

  // 2. Explicit FPL team_id match only when no conflicting non-FPL code is present
  if (!rawCode && rawTeamId !== null) {
    const mappedCode = FPL_TEAM_ID_TO_CLUB_CODE[rawTeamId];
    const byId = mappedCode ? CLUB_KIT_ASSETS[mappedCode] : undefined;
    if (mappedCode && byId) {
      return {
        code: mappedCode,
        variant,
        src: byId[variant],
        fallbackSrc,
        alt: `${byId.name} ${isGoalkeeper ? 'goalkeeper' : 'home'} shirt`,
        isFallback: false,
      };
    }
  }

  // 3. Generic fallback jersey for unknown or synthetic clubs
  const safeCode = rawCode || 'FPL';
  return {
    code: safeCode,
    variant,
    src: fallbackSrc,
    fallbackSrc,
    alt: `${rawCode || 'Club'} ${isGoalkeeper ? 'goalkeeper' : 'home'} shirt`,
    isFallback: true,
  };
}
