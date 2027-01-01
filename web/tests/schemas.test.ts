import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiValidationError, apiFetch } from '@/lib/api/client';
import {
  RollVsTransferSchema,
  TransferPreviewSchema,
  UserSquadResponseSchema,
} from '@/types/schemas';

describe('Runtime Zod response validation', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates well-formed UserSquadResponse payloads with passthrough tolerance', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          squad_kind: 'EDITABLE_DRAFT',
          target_gw: 14,
          bank: 15,
          bank_str: '£1.5m',
          free_transfers: 2,
          starting_11: [{ id: 1, web_name: 'Saka', position: 'MID', team_name: 'ARS' }],
          bench: [],
          future_backend_field: 'allowed',
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      ),
    );

    const data = await apiFetch('/api/v1/user-squad', { schema: UserSquadResponseSchema });
    expect(data.bank_str).toBe('£1.5m');
    expect(data.starting_11?.[0]?.web_name).toBe('Saka');
  });

  it('throws ApiValidationError when backend payload violates required schema contract', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          is_legal: 'not-a-boolean',
          player_out: null,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      ),
    );

    await expect(
      apiFetch('/api/v1/user-squad/draft/transfer-preview', {
        method: 'POST',
        body: { player_out_id: 1, player_in_id: 2 },
        schema: TransferPreviewSchema,
      }),
    ).rejects.toBeInstanceOf(ApiValidationError);
  });

  it('validates RollVsTransfer recommendation payloads', () => {
    const parsed = RollVsTransferSchema.parse({
      target_gameweek: 14,
      mode: 'MEDIUM_TERM',
      recommendation: {
        recommended_action: 'ROLL',
        explanation: 'Banking 1 FT yields higher expected value.',
        details: { delta_vs_roll: 0, transfer_cost_pts: 0 },
      },
      roll_baseline: {
        net_projected_xp: 145.2,
        resulting_free_transfers: 3,
      },
      ranked_transfers: [],
    });

    expect(parsed.recommendation?.recommended_action).toBe('ROLL');
    expect(parsed.roll_baseline?.resulting_free_transfers).toBe(3);
  });
});
