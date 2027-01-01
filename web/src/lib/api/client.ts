import type { ZodType } from 'zod';

/**
 * Single typed HTTP client for the FPL Decision Engine FastAPI backend.
 * Handles configurable base URLs, AbortSignal cancellation, FastAPI error envelopes,
 * and optional Zod runtime schema validation for endpoints returning OpenAPI `unknown`.
 */

export class ApiError extends Error {
  readonly status: number;
  readonly statusText: string;
  readonly endpoint: string;
  readonly detail: unknown;

  constructor(options: {
    message: string;
    status: number;
    statusText: string;
    endpoint: string;
    detail?: unknown;
  }) {
    super(options.message);
    this.name = 'ApiError';
    this.status = options.status;
    this.statusText = options.statusText;
    this.endpoint = options.endpoint;
    this.detail = options.detail;
  }

  get isClientError(): boolean {
    return this.status >= 400 && this.status < 500;
  }

  get isServerError(): boolean {
    return this.status >= 500;
  }
}

export class ApiValidationError extends Error {
  readonly endpoint: string;
  readonly issues: unknown;

  constructor(endpoint: string, message: string, issues: unknown) {
    super(`Response validation failed for ${endpoint}: ${message}`);
    this.name = 'ApiValidationError';
    this.endpoint = endpoint;
    this.issues = issues;
  }
}

export interface ApiRequestOptions<TResponse, TBody = unknown> {
  readonly method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  readonly body?: TBody;
  readonly query?: Record<string, string | number | boolean | null | undefined>;
  readonly signal?: AbortSignal;
  readonly headers?: Record<string, string>;
  readonly baseUrl?: string;
  readonly schema?: ZodType<TResponse>;
}

const DEFAULT_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '');

export function buildApiUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>,
  baseUrl = DEFAULT_BASE_URL,
): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const normalizedBase = baseUrl.replace(/\/+$/, '');
  const rawUrl = `${normalizedBase}${normalizedPath}`;

  if (!query) {
    return rawUrl;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null) {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return qs ? `${rawUrl}?${qs}` : rawUrl;
}

function extractErrorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    if (typeof record.detail === 'string' && record.detail.trim().length > 0) {
      return record.detail;
    }
    if (Array.isArray(record.detail) && record.detail.length > 0) {
      const first = record.detail[0] as Record<string, unknown> | undefined;
      if (first && typeof first.msg === 'string') {
        return first.msg;
      }
    }
    if (typeof record.message === 'string' && record.message.trim().length > 0) {
      return record.message;
    }
  }
  if (typeof payload === 'string' && payload.trim().length > 0) {
    return payload.trim();
  }
  return fallback;
}

export async function apiFetch<TResponse, TBody = unknown>(
  endpoint: string,
  options: ApiRequestOptions<TResponse, TBody> = {},
): Promise<TResponse> {
  const { method = 'GET', body, query, signal, headers = {}, baseUrl, schema } = options;
  const url = buildApiUrl(endpoint, query, baseUrl);

  const requestHeaders: Record<string, string> = {
    Accept: 'application/json',
    ...headers,
  };

  let serializedBody: string | undefined;
  if (body !== undefined) {
    requestHeaders['Content-Type'] = 'application/json';
    serializedBody = JSON.stringify(body);
  }

  const response = await fetch(url, {
    method,
    headers: requestHeaders,
    body: serializedBody,
    signal,
  });

  const contentType = response.headers.get('content-type') ?? '';
  const isJson = contentType.includes('application/json');
  const rawPayload: unknown =
    response.status === 204
      ? undefined
      : isJson
        ? await response.json().catch(() => undefined)
        : await response.text().catch(() => undefined);

  if (!response.ok) {
    const fallbackMessage = `Request failed (${response.status} ${response.statusText || 'Error'})`;
    throw new ApiError({
      message: extractErrorMessage(rawPayload, fallbackMessage),
      status: response.status,
      statusText: response.statusText,
      endpoint: url,
      detail: rawPayload,
    });
  }

  if (schema) {
    const parsed = schema.safeParse(rawPayload);
    if (!parsed.success) {
      const firstIssue = parsed.error.issues[0];
      const summary = firstIssue
        ? `${firstIssue.path.join('.') || '(root)'}: ${firstIssue.message}`
        : parsed.error.message;
      throw new ApiValidationError(url, summary, parsed.error.issues);
    }
    return parsed.data;
  }

  return rawPayload as TResponse;
}
