import { apiFetch } from '@/lib/api/client';
import type { ApiPath } from '@/lib/api/endpoints';
import {
  CurrentGwLeadersResponseSchema,
  ExplorerPlayersListSchema,
  type CurrentGwLeadersResponse,
  type ExplorerPlayerItem,
} from './schemas';

export const explorerApi = {
  /**
   * Fetch the full player explorer pool without arbitrary truncation.
   * Deduplicates by numeric player id to match legacy contract.
   */
  async getExplorerPlayers(options?: {
    position?: string;
    query?: string;
    signal?: AbortSignal;
  }): Promise<ExplorerPlayerItem[]> {
    const path: ApiPath = '/api/v1/players/explorer';
    const raw = await apiFetch(path, {
      query: {
        position: options?.position && options.position !== 'ALL' ? options.position : undefined,
        query: options?.query?.trim() || undefined,
      },
      signal: options?.signal,
      schema: ExplorerPlayersListSchema,
    });

    const seen = new Set<number>();
    const deduped: ExplorerPlayerItem[] = [];
    for (const player of raw) {
      if (seen.has(player.id)) continue;
      seen.add(player.id);
      deduped.push(player);
    }
    return deduped;
  },

  /**
   * Fetch Current Gameweek Leaders ranked exclusively by ACTUAL current-GW points.
   */
  getCurrentGwLeaders(limit = 10, signal?: AbortSignal): Promise<CurrentGwLeadersResponse> {
    const path: ApiPath = '/api/v1/players/leaders';
    return apiFetch(path, {
      query: { limit },
      signal,
      schema: CurrentGwLeadersResponseSchema,
    });
  },
} as const;
