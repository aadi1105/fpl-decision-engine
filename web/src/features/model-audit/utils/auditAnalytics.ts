import type { ConsensusAuditRow } from '../schemas';

export type AuditPositionFilter = 'ALL' | 'GKP' | 'DEF' | 'MID' | 'FWD';
export type AuditSortMode =
  | 'xp_desc'
  | 'xmins_desc'
  | 'gap_desc'
  | 'gap_asc'
  | 'price_desc'
  | 'adj_desc';

export type ClassificationBucket =
  | 'agreement'
  | 'model_higher'
  | 'fpl_higher'
  | 'minutes_extrapolation'
  | 'other';

export interface AuditFilterState {
  readonly position: AuditPositionFilter;
  readonly classification: string;
  readonly fallbackOnly: boolean;
  readonly search: string;
  readonly sortBy: AuditSortMode;
}

export const DEFAULT_AUDIT_FILTERS: AuditFilterState = {
  position: 'ALL',
  classification: 'ALL',
  fallbackOnly: false,
  search: '',
  sortBy: 'xp_desc',
};

export function classifyAuditBucket(classification?: string | null): ClassificationBucket {
  const c = (classification ?? '').toLowerCase();
  if (c.includes('general consensus agreement')) return 'agreement';
  if (c.includes('low ownership opportunity') || c.includes('high model differential')) {
    return 'model_higher';
  }
  if (c.includes('high template ownership') || c.includes('legitimate model differential')) {
    return 'fpl_higher';
  }
  if (c.includes('expected-minutes') || c.includes('per-90 extrapolation')) {
    return 'minutes_extrapolation';
  }
  return 'other';
}

export const BUCKET_META: Record<
  ClassificationBucket,
  { readonly shortLabel: string; readonly color: string; readonly badgeClass: string }
> = {
  agreement: {
    shortLabel: 'Consensus Agreement',
    color: '#00d2ff',
    badgeClass: 'border-cyan-500/35 bg-cyan-500/12 text-cyan-200',
  },
  model_higher: {
    shortLabel: 'Model Higher (Opportunity)',
    color: '#00ff87',
    badgeClass: 'border-emerald-500/35 bg-emerald-500/12 text-emerald-200',
  },
  fpl_higher: {
    shortLabel: 'FPL Template Higher',
    color: '#f59e0b',
    badgeClass: 'border-amber-500/35 bg-amber-500/12 text-amber-200',
  },
  minutes_extrapolation: {
    shortLabel: 'Minutes / Per-90 Flag',
    color: '#f43f5e',
    badgeClass: 'border-rose-500/40 bg-rose-500/15 text-rose-200',
  },
  other: {
    shortLabel: 'Unclassified',
    color: '#94a3b8',
    badgeClass: 'border-slate-500/35 bg-slate-500/15 text-slate-300',
  },
};

export function formatProbOrUnavailable(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) {
    return 'Unavailable';
  }
  return `${(Number(val) * 100).toFixed(1)}%`;
}

export function resolveAuditPrice(row: ConsensusAuditRow): number | null {
  if (typeof row.price === 'number' && !Number.isNaN(row.price)) return row.price;
  if (typeof row.now_cost === 'number' && !Number.isNaN(row.now_cost)) return row.now_cost / 10;
  return null;
}

export function resolveAuditPriceStr(row: ConsensusAuditRow): string {
  if (row.price_str) return row.price_str;
  const p = resolveAuditPrice(row);
  return p !== null ? `£${p.toFixed(1)}m` : 'Unavailable';
}

export function rowUsesAnyFallback(row: ConsensusAuditRow): boolean {
  return Boolean(
    row.used_fallback || row.used_xg_fallback || row.used_xa_fallback || row.used_cs_fallback,
  );
}

export function extractClassifications(rows: readonly ConsensusAuditRow[]): string[] {
  const set = new Set<string>();
  for (const r of rows) {
    if (r.classification) set.add(r.classification);
  }
  return Array.from(set).sort((a, b) => a.localeCompare(b));
}

function compareNullable(
  a: number | null | undefined,
  b: number | null | undefined,
  dir: 'asc' | 'desc',
): number {
  const av = typeof a === 'number' && !Number.isNaN(a);
  const bv = typeof b === 'number' && !Number.isNaN(b);
  if (!av && !bv) return 0;
  if (!av) return 1;
  if (!bv) return -1;
  return dir === 'desc' ? b - a : a - b;
}

export function filterAndSortAuditRows(
  rows: readonly ConsensusAuditRow[],
  filters: AuditFilterState,
): ConsensusAuditRow[] {
  const q = filters.search.trim().toLowerCase();

  const filtered = rows.filter((row) => {
    if (filters.position !== 'ALL' && row.position !== filters.position) return false;
    if (filters.classification !== 'ALL' && (row.classification ?? '') !== filters.classification) {
      return false;
    }
    if (filters.fallbackOnly && !rowUsesAnyFallback(row)) return false;
    if (q) {
      const hay = `${row.web_name} ${row.team_name} ${row.classification ?? ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  return filtered.sort((a, b) => {
    let cmp = 0;
    switch (filters.sortBy) {
      case 'xmins_desc':
        cmp = compareNullable(a.xMins ?? a.expected_minutes, b.xMins ?? b.expected_minutes, 'desc');
        break;
      case 'gap_desc':
        cmp = compareNullable(a.rank_gap, b.rank_gap, 'desc');
        break;
      case 'gap_asc':
        cmp = compareNullable(a.rank_gap, b.rank_gap, 'asc');
        break;
      case 'price_desc':
        cmp = compareNullable(resolveAuditPrice(a), resolveAuditPrice(b), 'desc');
        break;
      case 'adj_desc':
        cmp = compareNullable(
          typeof a.adjustment === 'number' ? Math.abs(a.adjustment) : null,
          typeof b.adjustment === 'number' ? Math.abs(b.adjustment) : null,
          'desc',
        );
        break;
      case 'xp_desc':
      default:
        cmp = compareNullable(a.total_xp, b.total_xp, 'desc');
        break;
    }
    if (cmp !== 0) return cmp;
    return a.web_name.localeCompare(b.web_name);
  });
}

export interface AuditEvidenceSummary {
  readonly totalAudited: number;
  readonly bucketCounts: Record<ClassificationBucket, number>;
  readonly positionCounts: Record<'GKP' | 'DEF' | 'MID' | 'FWD', number>;
  readonly fallbackCounts: {
    readonly any: number;
    readonly minutes: number;
    readonly xg: number;
    readonly xa: number;
    readonly cs: number;
  };
  readonly arithmeticValidCount: number;
  readonly arithmeticCheckedCount: number;
  readonly calibrationAdjustedCount: number;
  readonly maxAbsAdjustment: number | null;
  readonly modelVersions: {
    readonly minutes: string | null;
    readonly xg: string | null;
    readonly xa: string | null;
    readonly cs: string | null;
    readonly defcon: string | null;
  };
  readonly targetGw: number | null;
}

/**
 * Pure aggregation directly summarizing backend-returned consensus_audit records.
 * Never fabricates accuracy metrics or reproduces Python model calculations.
 */
export function summarizeAuditEvidence(rows: readonly ConsensusAuditRow[]): AuditEvidenceSummary {
  const bucketCounts: Record<ClassificationBucket, number> = {
    agreement: 0,
    model_higher: 0,
    fpl_higher: 0,
    minutes_extrapolation: 0,
    other: 0,
  };
  const positionCounts: Record<'GKP' | 'DEF' | 'MID' | 'FWD', number> = {
    GKP: 0,
    DEF: 0,
    MID: 0,
    FWD: 0,
  };

  let anyFallback = 0;
  let minutesFallback = 0;
  let xgFallback = 0;
  let xaFallback = 0;
  let csFallback = 0;
  let arithmeticValidCount = 0;
  let arithmeticCheckedCount = 0;
  let calibrationAdjustedCount = 0;
  let maxAbsAdjustment: number | null = null;

  let minutesVersion: string | null = null;
  let xgVersion: string | null = null;
  let xaVersion: string | null = null;
  let csVersion: string | null = null;
  let defconVersion: string | null = null;
  let targetGw: number | null = null;

  for (const row of rows) {
    bucketCounts[classifyAuditBucket(row.classification)] += 1;

    if (
      row.position === 'GKP' ||
      row.position === 'DEF' ||
      row.position === 'MID' ||
      row.position === 'FWD'
    ) {
      positionCounts[row.position] += 1;
    }

    if (rowUsesAnyFallback(row)) anyFallback += 1;
    if (row.used_fallback) minutesFallback += 1;
    if (row.used_xg_fallback) xgFallback += 1;
    if (row.used_xa_fallback) xaFallback += 1;
    if (row.used_cs_fallback) csFallback += 1;

    if (typeof row.arithmetic_valid === 'boolean') {
      arithmeticCheckedCount += 1;
      if (row.arithmetic_valid) arithmeticValidCount += 1;
    }

    if (typeof row.adjustment === 'number' && !Number.isNaN(row.adjustment)) {
      const absAdj = Math.abs(row.adjustment);
      if (absAdj >= 0.01) calibrationAdjustedCount += 1;
      if (maxAbsAdjustment === null || absAdj > maxAbsAdjustment) {
        maxAbsAdjustment = absAdj;
      }
    }

    if (!minutesVersion && row.model_version) minutesVersion = row.model_version;
    if (!xgVersion && row.xg_model_version) xgVersion = row.xg_model_version;
    if (!xaVersion && row.xa_model_version) xaVersion = row.xa_model_version;
    if (!csVersion && row.cs_model_version) csVersion = row.cs_model_version;
    if (!defconVersion && row.defcon_model_version) defconVersion = row.defcon_model_version;
    if (targetGw === null && row.horizon_gws && row.horizon_gws.length > 0) {
      targetGw = row.horizon_gws[0] ?? null;
    }
  }

  return {
    totalAudited: rows.length,
    bucketCounts,
    positionCounts,
    fallbackCounts: {
      any: anyFallback,
      minutes: minutesFallback,
      xg: xgFallback,
      xa: xaFallback,
      cs: csFallback,
    },
    arithmeticValidCount,
    arithmeticCheckedCount,
    calibrationAdjustedCount,
    maxAbsAdjustment,
    modelVersions: {
      minutes: minutesVersion,
      xg: xgVersion,
      xa: xaVersion,
      cs: csVersion,
      defcon: defconVersion,
    },
    targetGw,
  };
}
