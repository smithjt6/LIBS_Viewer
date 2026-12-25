/**
 * Typed HTTP client for the local LIBS Viewer FastAPI backend.
 *
 * All request/response types come straight from `schema.d.ts`, which is generated from
 * FastAPI's OpenAPI schema (`npm run gen:api`). Never hand-copy backend Pydantic models!
 */

import { decodeFloat32Frame, type Float32Frame } from './binary';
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
export type BaselineMethodInfo = components['schemas']['BaselineMethodInfo'];
export type BaselineMethodsResponse = components['schemas']['BaselineMethodsResponse'];
export type BaselineFitRequest = components['schemas']['BaselineFitRequest'];
export type FileSummaryResponse = components['schemas']['FileSummaryResponse'];
export type DraftManifestFillRequest = components['schemas']['DraftManifestFillRequest'];
export type DraftManifestResponse = components['schemas']['DraftManifestResponse'];
export type ManifestRow = components['schemas']['ManifestRow'];
export type NISTElementsResponse = components['schemas']['NISTElementsResponse'];
export type NISTLineRecord = components['schemas']['NISTLineRecord'];
export type NISTLinesResponse = components['schemas']['NISTLinesResponse'];
export type LIBSRecipe = components['schemas']['LIBSRecipe'];
export type SpectrumView = 'mean' | 'locations' | 'single_shot';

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

/**
 * URL-encode a nested file key (like `Ce/1_wt%/Ce1_300C.tdms`) segment-by-segment so
 * `%` becomes `%25` while `/` path separators remain intact for FastAPI's `{file_key:path}`.
 */
export function encodeFileKey(fileKey: string): string {
  return fileKey.split('/').map(encodeURIComponent).join('/');
}

/**
 * Like `apiFetch`, but reads a binary `application/octet-stream` Float32 frame and decodes
 * it into `{ header, wl, series }` with zero-copy `Float32Array` views.
 */
export async function apiFetchFrame(path: string, init: RequestInit = {}): Promise<Float32Frame> {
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
  return decodeFloat32Frame(await res.arrayBuffer());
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

// ---------------------------------------------------------------------------
// Inspect & NIST endpoints (Chunk 3.2)
// ---------------------------------------------------------------------------

/** Every registered baseline method with its defaults and slider hints. */
export function listBaselines(): Promise<BaselineMethodsResponse> {
  return apiFetch<BaselineMethodsResponse>('/api/libs/baselines');
}

/** Elements present in the local NIST Handbook database. */
export function listNistElements(): Promise<NISTElementsResponse> {
  return apiFetch<NISTElementsResponse>('/api/nist/elements');
}

/**
 * Fetch ALL strong lines for one element across the full DB (filtered client-side in Inspect
 * so zooming and toggling ion stages never hit the server again).
 */
export function getNistLines(element: string): Promise<NISTLinesResponse> {
  const params = new URLSearchParams({
    element,
    wl_min: '0',
    wl_max: '1000000',
  });
  return apiFetch<NISTLinesResponse>(`/api/nist/lines?${params.toString()}`);
}

/** Suggest element / sample / temperature labels from file names using a pattern. */
export function fillDraftManifest(
  datasetId: string,
  body: DraftManifestFillRequest,
): Promise<DraftManifestResponse> {
  return apiFetch<DraftManifestResponse>(
    `/api/libs/datasets/${encodeURIComponent(datasetId)}/draft-manifest/fill`,
    { method: 'POST', body: JSON.stringify(body) },
  );
}

export interface SpectrumQueryOptions {
  view?: SpectrumView;
  maxShots?: number | null;
  thinMinmax?: number | null;
  signal?: AbortSignal;
}

/** Fetch layout, acquisition parameters, and saturation summary for one loaded file. */
export async function getFileSummary(
  datasetId: string,
  fileKey: string,
): Promise<FileSummaryResponse> {
  return apiFetch<FileSummaryResponse>(
    `/api/libs/datasets/${encodeURIComponent(datasetId)}/files/${encodeFileKey(fileKey)}/summary`,
  );
}

/** Fetch per-shot spectra as a binary Float32 frame from `GET /api/libs/datasets/{id}/files/{key}/spectrum`. */
export async function getFileSpectrum(
  datasetId: string,
  fileKey: string,
  opts: SpectrumQueryOptions = {},
): Promise<Float32Frame> {
  const params = new URLSearchParams({ view: opts.view ?? 'mean' });
  if (opts.maxShots !== undefined && opts.maxShots !== null) {
    params.set('max_shots', String(opts.maxShots));
  }
  if (opts.thinMinmax !== undefined && opts.thinMinmax !== null) {
    params.set('thin_minmax', String(opts.thinMinmax));
  }
  return apiFetchFrame(
    `/api/libs/datasets/${encodeURIComponent(datasetId)}/files/${encodeFileKey(fileKey)}/spectrum?${params.toString()}`,
    { signal: opts.signal },
  );
}

/** Fit (or fetch from server LRU cache) continuum baselines as a binary Float32 frame. */
export async function fitFileBaseline(
  datasetId: string,
  fileKey: string,
  body: BaselineFitRequest,
  signal?: AbortSignal,
): Promise<Float32Frame> {
  return apiFetchFrame(
    `/api/libs/datasets/${encodeURIComponent(datasetId)}/files/${encodeFileKey(fileKey)}/baseline`,
    { method: 'POST', body: JSON.stringify(body), signal },
  );
}
