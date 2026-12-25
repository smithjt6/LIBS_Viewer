/**
 * Shared low-level HTTP / binary / NDJSON streaming transport helpers.
 *
 * All domain API modules (`core.ts`, `nist.ts`, `libs.ts`, and future `icpms.ts`)
 * build on top of these primitives so `X-Session-Token` and error parsing live in one place.
 */

import { decodeFloat32Frame, type Float32Frame } from './binary';
import type { components } from './schema';

export type JobStatusResponse = components['schemas']['JobStatusResponse'];
export type JobSubmittedResponse = components['schemas']['JobSubmittedResponse'];
export type TableResponse = components['schemas']['TableResponse'];
export type SessionEntryInfo = components['schemas']['SessionEntryInfo'];
export type UnloadResponse = components['schemas']['UnloadResponse'];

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
 * URL-encode a nested file key (like `Ce/1_wt%/Ce1_300C.tdms`) segment-by-segment so
 * `%` becomes `%25` while `/` path separators remain intact for FastAPI's `{file_key:path}`.
 */
export function encodeFileKey(fileKey: string): string {
  return fileKey.split('/').map(encodeURIComponent).join('/');
}

async function parseErrorDetail(res: Response): Promise<string> {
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
  return detail;
}

/** Fetch JSON with `X-Session-Token` attached and FastAPI `detail` errors turned into `ApiError`. */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set('X-Session-Token', getSessionToken());
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    throw new ApiError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as T;
}

/** Fetch a binary `application/octet-stream` Float32 frame and decode it with zero-copy views. */
export async function apiFetchFrame(path: string, init: RequestInit = {}): Promise<Float32Frame> {
  const headers = new Headers(init.headers);
  headers.set('X-Session-Token', getSessionToken());
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    throw new ApiError(res.status, await parseErrorDetail(res));
  }
  return decodeFloat32Frame(await res.arrayBuffer());
}

/** Fetch binary file bytes (e.g. a `.zip` export) with `X-Session-Token` attached. */
export async function apiFetchBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const headers = new Headers(init.headers);
  headers.set('X-Session-Token', getSessionToken());

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    throw new ApiError(res.status, await parseErrorDetail(res));
  }
  return res.blob();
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
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        if (line.trim()) {
          const event = JSON.parse(line) as JobStatusResponse;
          onEvent(event);
          finalEvent = event;
        }
      }
    }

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
