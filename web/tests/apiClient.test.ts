import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiFetch, buildApiUrl } from '@/lib/api/client';

describe('API client', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('builds URLs with query parameters while ignoring nullish values', () => {
    expect(
      buildApiUrl('/api/v1/players', {
        position: 'MID',
        limit: 20,
        unused: undefined,
        empty: null,
      }),
    ).toBe('/api/v1/players?position=MID&limit=20');

    expect(buildApiUrl('api/v1/season/state', undefined, 'http://127.0.0.1:8011/')).toBe(
      'http://127.0.0.1:8011/api/v1/season/state',
    );
  });

  it('parses JSON responses on 200 OK', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ status: 'ok', current_gw: 14 }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    );

    const data = await apiFetch<{ status: string; current_gw: number }>('/api/v1/season/state');
    expect(data).toEqual({ status: 'ok', current_gw: 14 });
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/season/state',
      expect.objectContaining({
        method: 'GET',
        headers: expect.objectContaining({ Accept: 'application/json' }),
      }),
    );
  });

  it('throws structured ApiError with FastAPI detail message on 4xx/5xx responses', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Maximum 3 players per club exceeded.' }), {
        status: 400,
        statusText: 'Bad Request',
        headers: { 'content-type': 'application/json' },
      }),
    );

    await expect(
      apiFetch('/api/v1/user-squad/draft/transfer', {
        method: 'POST',
        body: { player_out_id: 1, player_in_id: 2 },
      }),
    ).rejects.toSatisfy((error: unknown) => {
      expect(error).toBeInstanceOf(ApiError);
      const apiErr = error as ApiError;
      expect(apiErr.status).toBe(400);
      expect(apiErr.isClientError).toBe(true);
      expect(apiErr.isServerError).toBe(false);
      expect(apiErr.message).toBe('Maximum 3 players per club exceeded.');
      return true;
    });
  });

  it('propagates AbortSignal to fetch for request cancellation', async () => {
    const controller = new AbortController();
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementationOnce((_input, init) => {
      expect(init?.signal).toBe(controller.signal);
      return Promise.reject(new DOMException('The operation was aborted.', 'AbortError'));
    });

    controller.abort();
    await expect(
      apiFetch('/api/v1/user-squad', { signal: controller.signal }),
    ).rejects.toThrow(/aborted/i);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});
