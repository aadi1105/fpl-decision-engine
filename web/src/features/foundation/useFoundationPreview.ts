import { useQuery } from '@tanstack/react-query';
import { apiEndpoints } from '@/lib/api/endpoints';
import { queryKeys } from '@/lib/query/keys';

export function useSeasonStateQuery() {
  return useQuery({
    queryKey: queryKeys.season.state(),
    queryFn: ({ signal }) => apiEndpoints.getSeasonState({ signal }),
  });
}

export function useDraftSquadQuery() {
  return useQuery({
    queryKey: queryKeys.squad.draft(),
    queryFn: ({ signal }) => apiEndpoints.getUserSquadDraft(signal),
  });
}
