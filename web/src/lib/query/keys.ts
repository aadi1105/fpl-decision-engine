/**
 * Centralized TanStack Query key factory.
 * Keeps cache keys deterministic and makes targeted invalidation safe across features.
 */
export const queryKeys = {
  health: ['health'] as const,
  season: {
    all: ['season'] as const,
    state: () => ['season', 'state'] as const,
    gameweeks: () => ['season', 'gameweeks'] as const,
  },
  squad: {
    all: ['squad'] as const,
    draft: () => ['squad', 'draft'] as const,
    official: () => ['squad', 'official'] as const,
    gameweek: (gw: number) => ['squad', 'gameweek', gw] as const,
    seasonHistory: () => ['squad', 'season-history'] as const,
  },
  decision: {
    all: ['decision'] as const,
    rollVsTransfer: (targetGw: number | null, useDraft: boolean, mode = 'MEDIUM_TERM') =>
      ['decision', 'roll-vs-transfer', { targetGw, useDraft, mode }] as const,
    transferPlanner: (
      targetGw: number | null,
      useDraft: boolean,
      mode = 'MEDIUM_TERM',
      includeHits = true,
    ) => ['decision', 'transfer-planner', { targetGw, useDraft, mode, includeHits }] as const,
    lineupIntelligence: (targetGw: number | null, useDraft: boolean) =>
      ['decision', 'lineup-intelligence', { targetGw, useDraft }] as const,
  },
  players: {
    all: ['players'] as const,
    pool: () => ['players', 'pool'] as const,
    explorer: (position?: string) => ['players', 'explorer', position ?? 'ALL'] as const,
    leaders: (limit = 10) => ['players', 'leaders', { limit }] as const,
    detail: (playerId: number) => ['players', 'detail', playerId] as const,
  },
  optimizer: {
    all: ['optimizer'] as const,
    diagnostics: (mode: string, limit = 100) =>
      ['optimizer', 'diagnostics', { mode, limit }] as const,
    whyNot: (playerId: number, mode: string) =>
      ['optimizer', 'why-not', { playerId, mode }] as const,
  },
  audit: {
    all: ['audit'] as const,
    consensus: () => ['audit', 'consensus'] as const,
    benchmark: () => ['audit', 'benchmark'] as const,
  },
  miniLeague: {
    all: ['mini-league'] as const,
    strategy: (
      leagueId: number | null,
      strategyMode: string,
      horizonMode: string,
      useDraft: boolean,
    ) => ['mini-league', 'strategy', { leagueId, strategyMode, horizonMode, useDraft }] as const,
  },
} as const;
