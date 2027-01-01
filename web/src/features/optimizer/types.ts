import type { z } from 'zod';
import type {
  DiagnosticsRowSchema,
  ModeComparisonItemSchema,
  ModeComparisonResponseSchema,
  OptimizationJobResultSchema,
  OptimizationJobStartSchema,
  OptimizationJobStatusSchema,
  OptimizationResultPayloadSchema,
  WhyNotTraceResponseSchema,
} from './schemas';

export type OptimizationMode =
  | 'CURRENT_GW_ONLY'
  | 'CURRENT_GW_PLUS_3'
  | 'LONG_TERM'
  | 'STRONG_XI_DUMP_BENCH'
  | 'BALANCED_BENCH';

export type OptimizationJobStart = z.infer<typeof OptimizationJobStartSchema>;
export type OptimizationJobStatus = z.infer<typeof OptimizationJobStatusSchema>;
export type OptimizationResultPayload = z.infer<typeof OptimizationResultPayloadSchema>;
export type OptimizationJobResult = z.infer<typeof OptimizationJobResultSchema>;
export type DiagnosticsRow = z.infer<typeof DiagnosticsRowSchema>;
export type ModeComparisonItem = z.infer<typeof ModeComparisonItemSchema>;
export type ModeComparisonResponse = z.infer<typeof ModeComparisonResponseSchema>;
export type WhyNotTraceResponse = z.infer<typeof WhyNotTraceResponseSchema>;

export interface OptimizerConfigState {
  readonly mode: OptimizationMode;
  /** Budget in tenths of £1m (e.g. 1000 = £100.0m, range 950–1050). */
  readonly totalBudget: number;
  readonly maxPlayersPerTeam: number;
}

export const DEFAULT_OPTIMIZER_CONFIG: OptimizerConfigState = {
  mode: 'CURRENT_GW_PLUS_3',
  totalBudget: 1000,
  maxPlayersPerTeam: 3,
};

export interface ModeMetadata {
  readonly value: OptimizationMode;
  readonly shortLabel: string;
  readonly horizonPill: string;
  readonly description: string;
  readonly formatOptionLabel: (nextGw: number | null) => string;
  readonly formatHorizonTitle: (nextGw: number | null) => string;
  readonly formatDiagnosticsTitle: (nextGw: number | null) => string;
}

export const OPTIMIZATION_MODES: readonly ModeMetadata[] = [
  {
    value: 'CURRENT_GW_ONLY',
    shortLabel: 'Next GW (1-GW)',
    horizonPill: '1-GW HORIZON',
    description: 'Maximizes immediate single-gameweek Starting XI + Captain xP.',
    formatOptionLabel: (gw) =>
      gw ? `NEXT GW (GW${gw} Only / 1-GW Horizon)` : 'NEXT GW (1-GW Horizon)',
    formatHorizonTitle: (gw) => (gw ? `GW${gw} Single-GW Focus` : '1-GW Single-GW Focus'),
    formatDiagnosticsTitle: (gw) =>
      gw ? `GW${gw} Outlook & Diagnostics` : 'Horizon Outlook & Diagnostics',
  },
  {
    value: 'CURRENT_GW_PLUS_3',
    shortLabel: 'Medium Term (4-GW)',
    horizonPill: '4-GW WEIGHTED',
    description: 'Default 4-gameweek weighted horizon balancing near-term upside and fixture runs.',
    formatOptionLabel: (gw) =>
      gw
        ? `MEDIUM TERM (GW${gw}–GW${Math.min(38, gw + 3)} / 4-GW Weighted)`
        : 'MEDIUM TERM (4-GW Weighted)',
    formatHorizonTitle: (gw) =>
      gw ? `4-GW Weighted (GW${gw}–GW${Math.min(38, gw + 3)})` : '4-GW Weighted Horizon',
    formatDiagnosticsTitle: (gw) =>
      gw
        ? `GW${gw}–GW${Math.min(38, gw + 3)} Outlook & Diagnostics`
        : 'Horizon Outlook & Diagnostics',
  },
  {
    value: 'LONG_TERM',
    shortLabel: 'Long Term (7-GW)',
    horizonPill: '7-GW WEIGHTED',
    description: 'Extended 7-gameweek fixture swing weighting for Wildcard and long-range builds.',
    formatOptionLabel: (gw) =>
      gw
        ? `LONG TERM (GW${gw}–GW${Math.min(38, gw + 6)} / 7-GW Weighted)`
        : 'LONG TERM (7-GW Weighted)',
    formatHorizonTitle: (gw) =>
      gw ? `7-GW Weighted (GW${gw}–GW${Math.min(38, gw + 6)})` : '7-GW Weighted Horizon',
    formatDiagnosticsTitle: (gw) =>
      gw
        ? `GW${gw}–GW${Math.min(38, gw + 6)} Outlook & Diagnostics`
        : '7-GW Outlook & Diagnostics',
  },
  {
    value: 'STRONG_XI_DUMP_BENCH',
    shortLabel: 'Strong XI / Budget Bench',
    horizonPill: 'STRONG XI • 4-GW',
    description: 'Concentrates budget into the Starting XI with minimal bench investment.',
    formatOptionLabel: (gw) =>
      gw
        ? `STRONG XI / BUDGET BENCH (GW${gw}–GW${Math.min(38, gw + 3)})`
        : 'STRONG XI / BUDGET BENCH (4-GW)',
    formatHorizonTitle: (gw) =>
      gw ? `4-GW Strong XI (GW${gw}–GW${Math.min(38, gw + 3)})` : '4-GW Strong XI Horizon',
    formatDiagnosticsTitle: (gw) =>
      gw
        ? `GW${gw}–GW${Math.min(38, gw + 3)} Strong XI Diagnostics`
        : 'Strong XI Diagnostics',
  },
  {
    value: 'BALANCED_BENCH',
    shortLabel: 'Balanced Squad / Cover',
    horizonPill: 'BALANCED • 4-GW',
    description: 'Increases bench weighting for stronger rotation cover and Bench Boost setups.',
    formatOptionLabel: (gw) =>
      gw
        ? `BALANCED SQUAD / BENCH COVER (GW${gw}–GW${Math.min(38, gw + 3)})`
        : 'BALANCED SQUAD / BENCH COVER (4-GW)',
    formatHorizonTitle: (gw) =>
      gw ? `4-GW Balanced (GW${gw}–GW${Math.min(38, gw + 3)})` : '4-GW Balanced Horizon',
    formatDiagnosticsTitle: (gw) =>
      gw
        ? `GW${gw}–GW${Math.min(38, gw + 3)} Balanced Diagnostics`
        : 'Balanced Diagnostics',
  },
];

export function getModeMetadata(mode: OptimizationMode): ModeMetadata {
  return OPTIMIZATION_MODES.find((m) => m.value === mode) ?? OPTIMIZATION_MODES[1]!;
}

export function computeHorizonGwsForMode(mode: OptimizationMode, startGw: number | null): number[] {
  if (startGw === null || !Number.isInteger(startGw) || startGw < 1 || startGw > 38) {
    return [];
  }
  if (mode === 'CURRENT_GW_ONLY') {
    return [startGw];
  }
  if (mode === 'LONG_TERM') {
    return [0, 1, 2, 3, 4, 5, 6].map((k) => startGw + k).filter((gw) => gw <= 38);
  }
  return [0, 1, 2, 3].map((k) => startGw + k).filter((gw) => gw <= 38);
}

export function configsEqual(a: OptimizerConfigState, b: OptimizerConfigState): boolean {
  return (
    a.mode === b.mode &&
    a.totalBudget === b.totalBudget &&
    a.maxPlayersPerTeam === b.maxPlayersPerTeam
  );
}
