/**
 * Typed HTTP client for the local LIBS Viewer FastAPI backend.
 *
 * All request/response types come straight from `schema.d.ts`, which is generated from
 * FastAPI's OpenAPI schema (`npm run gen:api`). Never hand-copy backend Pydantic models!
 */

import type { components } from './schema';

// Convenience aliases for generated OpenAPI schemas 
export type CoreStatusResponse = components['schemas']['CoreStatusResponse'];
export type DatasetLoadRequest = components['schemas']['DatasetLoadRequest'];
export type DatasetResponse = components['schemas']['DatasetResponse'];
export type DatasetListResponse = components['schemas']['DatasetListResponse'];
export type SessionEntryInfo = components['schemas']['SessionEntryInfo'];
export type TableResponse = components['schemas']['TableResponse'];
export type UnloadResponse = components['schemas']['UnloadResponse'];
export type JobStatusResponse = components['schemas']['JobStatusResponse'];

/**
 * Custom global injected by `pywebview` in production (Chunk 3.4).
 * In Vite dev mode, we fall back to `VITE_SESSION_TOKEN` from `.env.development`.
 */
declare global {
  interface Window {
    __LIBS_VIEWER_TOKEN__?: string;
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function getSessionToken(): string {
  const injected = typeof window !== 'undefined' ? window.__LIBS_VIEWER_TOKEN__ : undefined;
  return injected ?? import.meta.env.VITE_SESSION_TOKEN ?? '';
}

/**
 * Thin wrapper around `fetch` that attaches `X-Session-Token`, checks `res.ok`,
 * and decodes FastAPI's `{"detail": "..."}` error bodies into `ApiError`.
 */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set('X-Session-Token', getSessionToken());
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const payload = (await res.json()) as { detail?: unknown };
      if (typeof payload.detail === 'string') {
        detail = payload.detail;
      } else if (payload.detail !== undefined) {
        detail = JSON.stringify(payload.detail);
      }
    } catch {
      // Non-JSON error body — keep HTTP status text.
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// Core & LIBS endpoints
// ---------------------------------------------------------------------------

/** Check app version, data paths, and SessionStore memory stats. */
export function getCoreStatus(): Promise<CoreStatusResponse> {
  return apiFetch<CoreStatusResponse>('/api/core/status');
}

/** List LIBS datasets currently loaded in the backend SessionStore. */
export function listDatasets(): Promise<DatasetListResponse> {
  return apiFetch<DatasetListResponse>('/api/libs/datasets');
}

/** Load a `.tdms` file, folder, or manifest via `POST /api/libs/datasets`. */
export async function loadDataset(body: DatasetLoadRequest): Promise<DatasetResponse> {
  return apiFetch<DatasetResponse>('/api/libs/datasets', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/** Unload a dataset (and evict its cached baselines) via `DELETE /api/libs/datasets/{datasetId}`. */
export async function unloadDataset(datasetId: string): Promise<UnloadResponse> {
  return apiFetch<UnloadResponse>(`/api/libs/datasets/${encodeURIComponent(datasetId)}`, {
    method: 'DELETE',
  });
}

/**
 * Stream NDJSON job updates from `GET /api/core/jobs/{jobId}/events` using `fetch()`
 * (NOT `EventSource`, so `X-Session-Token` stays in headers rather than query strings).
 */
export async function streamJobEvents(
  jobId: string,
  onEvent: (event: JobStatusResponse) => void,
): Promise<JobStatusResponse> {
  const res = await fetch(`/api/core/jobs/${encodeURIComponent(jobId)}/events`, {
    headers: { 'X-Session-Token': getSessionToken() },
  });
  if (!res.ok || !res.body) {
    throw new ApiError(res.status, `Failed to stream job events for job ${jobId}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let finalEvent: JobStatusResponse | null = null;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? ''; // Keep the last partial line in the buffer
      for (const line of lines) {
        if (line.trim()) {
          const event = JSON.parse(line) as JobStatusResponse;
          onEvent(event);
          finalEvent = event;
        }
      }
    }

    // Flush any remaining UTF-8 bytes and trailing line without a newline.
    buffer += decoder.decode();
    if (buffer.trim()) {
      const event = JSON.parse(buffer) as JobStatusResponse;
      onEvent(event);
      finalEvent = event;
    }
  } finally {
    reader.releaseLock();
  }

  if (finalEvent === null) {
    throw new Error(`Job stream for ${jobId} closed without any events`);
  }
  return finalEvent;
}
