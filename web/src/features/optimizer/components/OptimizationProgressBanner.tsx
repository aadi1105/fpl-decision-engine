import { CheckCircle2, Clock, Cpu, Loader2, Square, XCircle } from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { ErrorState } from '@/components/ui/StateFeedback';
import type { OptimizationJobProgressState } from '../hooks/useOptimizerQueries';
import { getModeMetadata, type OptimizationMode } from '../types';

export interface OptimizationProgressBannerProps {
  readonly progress: OptimizationJobProgressState;
  readonly activeMode?: OptimizationMode;
  readonly nextActionableGw?: number | null;
  readonly onRetry: () => void;
  readonly onCancel?: () => void;
}

export function OptimizationProgressBanner({
  progress,
  activeMode,
  nextActionableGw,
  onRetry,
  onCancel,
}: OptimizationProgressBannerProps) {
  if (progress.phase === 'idle') {
    return null;
  }

  if (progress.phase === 'failed' || progress.phase === 'timed_out') {
    return (
      <ErrorState
        compact
        title={
          progress.phase === 'timed_out' ? 'Optimization timed out' : 'Optimization solver failed'
        }
        message={progress.error ?? progress.message}
        onRetry={onRetry}
        retryLabel="Retry Optimization"
      />
    );
  }

  if (progress.phase === 'cancelled') {
    return (
      <div
        role="status"
        className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#f2efe9]/[0.12] bg-[#131715] px-4 py-2.5 text-[13px] font-semibold text-[#c5d0c9]"
      >
        <div className="flex items-center gap-2">
          <XCircle className="h-4 w-4 shrink-0 text-[#9aa79f]" aria-hidden="true" />
          <span>{progress.message}</span>
        </div>
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Run Again
        </Button>
      </div>
    );
  }

  const isCompleted = progress.phase === 'completed';
  const clampedPct = Math.min(100, Math.max(0, progress.progressPercent));
  const modeMeta = activeMode ? getModeMetadata(activeMode) : null;

  if (isCompleted) {
    return (
      <div
        id="progress-card"
        role="status"
        aria-live="polite"
        className="flex flex-wrap items-center justify-between gap-2 rounded-[7px] border border-[#29bf80]/28 bg-[#0f2018]/90 px-3 py-1.5 text-[12px]"
      >
        <div className="flex items-center gap-2 font-bold text-[#d9f5e8]">
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#3fd697]" aria-hidden="true" />
          <span>{progress.message}</span>
        </div>
        <div className="flex items-center gap-3 font-mono text-[10.5px] font-bold text-[#9aa79f] tabular-nums">
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3 text-[#3fd697]" aria-hidden="true" />
            Elapsed: {progress.elapsedSeconds.toFixed(1)}s
          </span>
          <span className="text-[#3fd697]">100%</span>
        </div>
      </div>
    );
  }

  return (
    <div
      id="progress-card"
      role="status"
      aria-live="polite"
      className="rounded-[10px] border border-[#29bf80]/45 border-l-[3px] border-l-[#29bf80] bg-[#101c16] px-4 py-3.5 shadow-[0_8px_24px_rgba(0,0,0,0.45)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[#3fd697]" aria-hidden="true" />
          <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#3fd697]">
            MILP Solver Active
          </span>
          {modeMeta && (
            <Badge tone="amber" className="text-[10px]">
              <Cpu className="h-2.5 w-2.5" aria-hidden="true" />
              {modeMeta.shortLabel}
              {nextActionableGw ? ` · GW${nextActionableGw}` : ''}
            </Badge>
          )}
          <span className="font-body text-[13.5px] font-bold text-[#f2efe9]">
            {progress.message}
          </span>
        </div>

        <div className="flex items-center gap-3 tabular-nums">
          <span className="inline-flex items-center gap-1 font-mono text-[11px] font-bold text-[#a3b0a8]">
            <Clock className="h-3 w-3 text-[#3fd697]" aria-hidden="true" />
            Elapsed: {progress.elapsedSeconds.toFixed(1)}s
          </span>
          <span className="font-display text-[17px] font-bold text-[#3fd697]">{clampedPct}%</span>
          {onCancel && (
            <Button variant="danger" size="sm" onClick={onCancel}>
              <Square className="h-3 w-3" aria-hidden="true" />
              Cancel
            </Button>
          )}
        </div>
      </div>

      {/* Authoritative Backend Progress Track */}
      <div className="mt-2.5 h-2 w-full overflow-hidden rounded-[3px] bg-[#090c0a]">
        <div
          className="h-full rounded-[3px] bg-[#29bf80] transition-all duration-300"
          style={{ width: `${Math.max(8, clampedPct)}%` }}
        />
      </div>
    </div>
  );
}
