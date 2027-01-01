import { apiFetch } from '@/lib/api/client';
import type { ApiPath, OptimizationRequest } from '@/lib/api/endpoints';
import {
  DiagnosticsListSchema,
  ModeComparisonResponseSchema,
  OptimizationJobResultSchema,
  OptimizationJobStartSchema,
  OptimizationJobStatusSchema,
  WhyNotTraceResponseSchema,
} from './schemas';
import type {
  DiagnosticsRow,
  ModeComparisonResponse,
  OptimizationJobResult,
  OptimizationJobStart,
  OptimizationJobStatus,
  WhyNotTraceResponse,
} from './types';

export const optimizerApi = {
  startOptimizationJob(
    payload: OptimizationRequest,
    signal?: AbortSignal,
  ): Promise<OptimizationJobStart> {
    const path: ApiPath = '/api/v1/optimize/job';
    return apiFetch(path, {
      method: 'POST',
      body: payload,
      signal,
      schema: OptimizationJobStartSchema,
    });
  },

  getOptimizationStatus(jobId: string, signal?: AbortSignal): Promise<OptimizationJobStatus> {
    return apiFetch(`/api/v1/optimize/status/${encodeURIComponent(jobId)}`, {
      signal,
      schema: OptimizationJobStatusSchema,
    });
  },

  getOptimizationResult(jobId: string, signal?: AbortSignal): Promise<OptimizationJobResult> {
    return apiFetch(`/api/v1/optimize/result/${encodeURIComponent(jobId)}`, {
      signal,
      schema: OptimizationJobResultSchema,
    });
  },

  getProjectionDiagnostics(options: {
    mode: string;
    limit?: number;
    signal?: AbortSignal;
  }): Promise<DiagnosticsRow[]> {
    const path: ApiPath = '/api/v1/projections/diagnostics';
    return apiFetch(path, {
      query: {
        mode: options.mode,
        limit: options.limit ?? 100,
      },
      signal: options.signal,
      schema: DiagnosticsListSchema,
    });
  },

  compareOptimizationModes(
    payload: OptimizationRequest,
    signal?: AbortSignal,
  ): Promise<ModeComparisonResponse> {
    const path: ApiPath = '/api/v1/optimize/compare_modes';
    return apiFetch(path, {
      method: 'POST',
      body: payload,
      signal,
      schema: ModeComparisonResponseSchema,
    });
  },

  getWhyNotTrace(
    playerQuery: number | string,
    mode: string,
    signal?: AbortSignal,
  ): Promise<WhyNotTraceResponse> {
    return apiFetch(`/api/v1/diagnostics/why-not/${encodeURIComponent(String(playerQuery))}`, {
      query: { mode },
      signal,
      schema: WhyNotTraceResponseSchema,
    });
  },
} as const;
