import * as React from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import type { OptimizationRequest } from '@/lib/api/endpoints';
import { queryKeys } from '@/lib/query/keys';
import { optimizerApi } from '../api';
import type {
  OptimizationMode,
  OptimizationResultPayload,
  OptimizerConfigState,
} from '../types';

export function useProjectionDiagnosticsQuery(mode: OptimizationMode, limit = 100) {
  return useQuery({
    queryKey: queryKeys.optimizer.diagnostics(mode, limit),
    queryFn: ({ signal }) =>
      optimizerApi.getProjectionDiagnostics({ mode, limit, signal }),
    staleTime: 60_000,
  });
}

export function useCompareModesMutation() {
  return useMutation({
    mutationFn: (payload: OptimizationRequest) =>
      optimizerApi.compareOptimizationModes(payload),
  });
}

export function useWhyNotTraceQuery(
  playerId: number | null,
  mode: OptimizationMode,
  enabled: boolean,
) {
  return useQuery({
    queryKey: queryKeys.optimizer.whyNot(playerId ?? 0, mode),
    queryFn: ({ signal }) => optimizerApi.getWhyNotTrace(playerId!, mode, signal),
    enabled: enabled && playerId !== null && playerId > 0,
    staleTime: 60_000,
    retry: false,
  });
}

export type JobExecutionPhase =
  | 'idle'
  | 'submitting'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'timed_out';

export interface OptimizationJobProgressState {
  readonly phase: JobExecutionPhase;
  readonly jobId: string | null;
  readonly stageNumber: number;
  readonly totalStages: number;
  readonly progressPercent: number;
  readonly message: string;
  readonly elapsedSeconds: number;
  readonly error: string | null;
}

export interface CompletedOptimizationSnapshot {
  readonly config: OptimizerConfigState;
  readonly result: OptimizationResultPayload;
  readonly runtimeSeconds: number;
  readonly completedAt: number;
}

const INITIAL_PROGRESS: OptimizationJobProgressState = {
  phase: 'idle',
  jobId: null,
  stageNumber: 0,
  totalStages: 10,
  progressPercent: 0,
  message: 'Ready to solve',
  elapsedSeconds: 0,
  error: null,
};

const POLL_INTERVAL_MS = 650;
const JOB_TIMEOUT_MS = 60_000;

function sleepWithAbort(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Race-safe asynchronous MILP optimization job controller.
 * Keeps job/progress state cleanly separated from configuration and completed server results,
 * cancels superseded polls immediately, enforces timeout bounds, and prevents stale overwrites.
 */
export function useOptimizationJobRunner() {
  const [progress, setProgress] = React.useState<OptimizationJobProgressState>(INITIAL_PROGRESS);
  const [completed, setCompleted] = React.useState<CompletedOptimizationSnapshot | null>(null);

  const activeRunSeqRef = React.useRef(0);
  const abortControllerRef = React.useRef<AbortController | null>(null);

  const cancelRun = React.useCallback((markAsCancelled = true) => {
    activeRunSeqRef.current += 1;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    if (markAsCancelled) {
      setProgress((prev) =>
        prev.phase === 'running' || prev.phase === 'submitting'
          ? {
              ...prev,
              phase: 'cancelled',
              message: 'Optimization cancelled — previous result preserved.',
              error: null,
            }
          : prev,
      );
    }
  }, []);

  React.useEffect(() => {
    return () => {
      activeRunSeqRef.current += 1;
      abortControllerRef.current?.abort();
    };
  }, []);

  const runOptimization = React.useCallback(
    async (config: OptimizerConfigState, currentGw: number | null) => {
      // Cancel any in-flight job polling before starting a newer run
      activeRunSeqRef.current += 1;
      const runSeq = activeRunSeqRef.current;
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      const controller = new AbortController();
      abortControllerRef.current = controller;

      const startedAt = Date.now();
      setProgress({
        phase: 'submitting',
        jobId: null,
        stageNumber: 1,
        totalStages: 10,
        progressPercent: 10,
        message: 'Submitting optimization job…',
        elapsedSeconds: 0,
        error: null,
      });

      const payload: OptimizationRequest = {
        mode: config.mode,
        current_gw: currentGw ?? undefined,
        is_backtest: false,
        total_budget: config.totalBudget,
        max_players_per_team: config.maxPlayersPerTeam,
        projection_source: 'internal',
      };

      try {
        const started = await optimizerApi.startOptimizationJob(payload, controller.signal);
        if (runSeq !== activeRunSeqRef.current) return;

        const jobId = started.job_id;
        setProgress({
          phase: 'running',
          jobId,
          stageNumber: 1,
          totalStages: 10,
          progressPercent: 15,
          message: started.message ?? 'Job queued — loading FPL data…',
          elapsedSeconds: Number(((Date.now() - startedAt) / 1000).toFixed(1)),
          error: null,
        });

        while (runSeq === activeRunSeqRef.current) {
          if (Date.now() - startedAt > JOB_TIMEOUT_MS) {
            setProgress((prev) => ({
              ...prev,
              phase: 'timed_out',
              message: 'Optimization timed out waiting for solver completion.',
              error: `Solver did not complete within ${Math.round(JOB_TIMEOUT_MS / 1000)}s. Try running again.`,
            }));
            return;
          }

          await sleepWithAbort(POLL_INTERVAL_MS, controller.signal);
          if (runSeq !== activeRunSeqRef.current) return;

          const status = await optimizerApi.getOptimizationStatus(jobId, controller.signal);
          if (runSeq !== activeRunSeqRef.current) return;

          const normalizedStatus = String(status.status).toUpperCase();
          if (normalizedStatus === 'COMPLETED') {
            const finalJob = await optimizerApi.getOptimizationResult(jobId, controller.signal);
            if (runSeq !== activeRunSeqRef.current) return;

            if (!finalJob.result) {
              throw new Error('Optimization completed without returning a squad result.');
            }

            const runtime = status.elapsed_seconds ?? finalJob.elapsed_seconds ?? 0;
            setCompleted({
              config,
              result: finalJob.result,
              runtimeSeconds: runtime,
              completedAt: Date.now(),
            });
            setProgress({
              phase: 'completed',
              jobId,
              stageNumber: status.total_stages,
              totalStages: status.total_stages,
              progressPercent: 100,
              message: `Optimization Complete (Runtime: ${runtime.toFixed(2)}s)`,
              elapsedSeconds: runtime,
              error: null,
            });
            return;
          }

          if (normalizedStatus === 'FAILED') {
            const errMsg = status.error ?? status.message ?? 'Solver failed to find a valid squad.';
            setProgress({
              phase: 'failed',
              jobId,
              stageNumber: status.stage_number,
              totalStages: status.total_stages,
              progressPercent: status.progress_percent,
              message: `Optimization Failed`,
              elapsedSeconds: status.elapsed_seconds,
              error: errMsg,
            });
            return;
          }

          setProgress({
            phase: 'running',
            jobId,
            stageNumber: status.stage_number,
            totalStages: status.total_stages,
            progressPercent: status.progress_percent,
            message: `Step ${status.stage_number}/${status.total_stages}: ${status.message}`,
            elapsedSeconds: status.elapsed_seconds,
            error: null,
          });
        }
      } catch (err) {
        if (
          runSeq !== activeRunSeqRef.current ||
          (err instanceof DOMException && err.name === 'AbortError')
        ) {
          return;
        }
        const message = err instanceof Error ? err.message : 'Network error running optimization.';
        setProgress((prev) => ({
          ...prev,
          phase: 'failed',
          message: 'Optimization error occurred.',
          error: message,
        }));
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
      }
    },
    [],
  );

  return {
    progress,
    completed,
    isRunning: progress.phase === 'submitting' || progress.phase === 'running',
    runOptimization,
    cancelRun,
  };
}
