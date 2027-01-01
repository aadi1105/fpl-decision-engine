import { useQuery } from '@tanstack/react-query';
import { queryKeys } from '@/lib/query/keys';
import { modelAuditApi } from '../api';

export function useConsensusAuditQuery() {
  return useQuery({
    queryKey: queryKeys.audit.consensus(),
    queryFn: ({ signal }) => modelAuditApi.getConsensusAudit(signal),
    staleTime: 120_000,
    gcTime: 10 * 60_000,
  });
}

export function useProjectionBenchmarkQuery() {
  return useQuery({
    queryKey: queryKeys.audit.benchmark(),
    queryFn: ({ signal }) => modelAuditApi.getProjectionBenchmark(signal),
    staleTime: 120_000,
    gcTime: 10 * 60_000,
  });
}
