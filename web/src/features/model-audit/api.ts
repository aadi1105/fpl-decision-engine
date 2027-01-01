import { apiFetch } from '@/lib/api/client';
import type { ApiPath } from '@/lib/api/endpoints';
import {
  ConsensusAuditListSchema,
  ProjectionBenchmarkResponseSchema,
  type ConsensusAuditRow,
  type ProjectionBenchmarkResponse,
} from './schemas';

export const modelAuditApi = {
  getConsensusAudit(signal?: AbortSignal): Promise<ConsensusAuditRow[]> {
    const path: ApiPath = '/api/v1/projections/consensus_audit';
    return apiFetch(path, {
      signal,
      schema: ConsensusAuditListSchema,
    });
  },

  getProjectionBenchmark(signal?: AbortSignal): Promise<ProjectionBenchmarkResponse> {
    const path: ApiPath = '/api/v1/projections/benchmark';
    return apiFetch(path, {
      signal,
      schema: ProjectionBenchmarkResponseSchema,
    });
  },
} as const;
