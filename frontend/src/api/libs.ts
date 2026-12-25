/**
 * LIBS `/api/libs/...` endpoints (datasets, inspection, baselines, and studies).
 */

import type { Float32Frame } from './binary';
import {
  apiFetch,
  apiFetchFrame,
  encodeFileKey,
  type JobSubmittedResponse,
  type UnloadResponse,
} from './http';
import type { components } from './schema';

export type DatasetLoadRequest = components['schemas']['DatasetLoadRequest'];
export type DatasetResponse = components['schemas']['DatasetResponse'];
export type DatasetListResponse = components['schemas']['DatasetListResponse'];
export type DraftManifestFillRequest = components['schemas']['DraftManifestFillRequest'];
export type DraftManifestResponse = components['schemas']['DraftManifestResponse'];
export type ManifestRow = components['schemas']['ManifestRow'];
export type BaselineMethodInfo = components['schemas']['BaselineMethodInfo'];
export type BaselineMethodsResponse = components['schemas']['BaselineMethodsResponse'];
export type BaselineFitRequest = components['schemas']['BaselineFitRequest'];
export type FileSummaryResponse = components['schemas']['FileSummaryResponse'];
export type LIBSRecipe = components['schemas']['LIBSRecipe'];
export type StudySubmitRequest = components['schemas']['StudySubmitRequest'];
export type StudyListResponse = components['schemas']['StudyListResponse'];
export type StudyResponse = components['schemas']['StudyResponse'];
export type SpectrumView = 'mean' | 'locations' | 'single_shot';

export interface SpectrumQueryOptions {
  view?: SpectrumView;
  maxShots?: number | null;
  thinMinmax?: number | null;
  signal?: AbortSignal;
}

export interface StudySpectrumOptions {
  sample: string;
  temperature?: number | null;
  baseline?: boolean;
  thinMinmax?: number | null;
  signal?: AbortSignal;
}

// ---------------------------------------------------------------------------
// Datasets & Inspect (Chunks 3.1 & 3.2 — complete)
// ---------------------------------------------------------------------------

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

/** Every registered baseline method with its defaults and slider hints. */
export function listBaselines(): Promise<BaselineMethodsResponse> {
  return apiFetch<BaselineMethodsResponse>('/api/libs/baselines');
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

/** Fetch layout, acquisition parameters, and saturation summary for one loaded file. */
export async function getFileSummary(
  datasetId: string,
  fileKey: string,
): Promise<FileSummaryResponse> {
  return apiFetch<FileSummaryResponse>(
    `/api/libs/datasets/${encodeURIComponent(datasetId)}/files/${encodeFileKey(fileKey)}/summary`,
  );
}

/** Fetch per-shot spectra as a binary Float32 frame. */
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

// ---------------------------------------------------------------------------
// Studies (Chunk 3.3 TODOs)
// ---------------------------------------------------------------------------

/** List finished LIBS studies currently stored in the SessionStore. */
export function listStudies(): Promise<StudyListResponse> {
  return apiFetch<StudyListResponse>('/api/libs/studies');
}

/**
 * Submit a background LIBS study via `POST /api/libs/studies` (returns `202` + `job_id`).
 *
 * TODO (Chunk 3.3):
 *   Return `apiFetch<JobSubmittedResponse>('/api/libs/studies', { method: 'POST', body: JSON.stringify(body) })`.
 */
export async function submitStudy(_body: StudySubmitRequest): Promise<JobSubmittedResponse> {
  throw new Error('TODO (Chunk 3.3): implement submitStudy() in src/api/libs.ts');
}

/**
 * Fetch settings, notes, selected lines, and all tables for a finished study (`GET /api/libs/studies/{id}`).
 *
 * TODO (Chunk 3.3):
 *   Return `apiFetch<StudyResponse>(\`/api/libs/studies/\${encodeURIComponent(studyId)}\`)`.
 */
export async function getStudy(_studyId: string): Promise<StudyResponse> {
  throw new Error('TODO (Chunk 3.3): implement getStudy() in src/api/libs.ts');
}

/**
 * Unload a finished LIBS study from the SessionStore (`DELETE /api/libs/studies/{id}`).
 *
 * TODO (Chunk 3.3):
 *   Return `apiFetch<UnloadResponse>(\`/api/libs/studies/\${encodeURIComponent(studyId)}\`, { method: 'DELETE' })`.
 */
export async function unloadStudy(_studyId: string): Promise<UnloadResponse> {
  throw new Error('TODO (Chunk 3.3): implement unloadStudy() in src/api/libs.ts');
}

/**
 * Fetch one sample's mean spectra (and optional baseline/corrected pairs) as a binary Float32 frame
 * from `GET /api/libs/studies/{studyId}/spectrum`.
 *
 * TODO (Chunk 3.3):
 *   1. Build `URLSearchParams({ sample: opts.sample })`; optionally set `temperature`,
 *      `baseline` (`'true'` when `opts.baseline` is true), and `thin_minmax`.
 *   2. Return `apiFetchFrame(\`/api/libs/studies/\${encodeURIComponent(studyId)}/spectrum?\${params}\`, { signal: opts.signal })`.
 */
export async function getStudySpectrum(
  _studyId: string,
  _opts: StudySpectrumOptions,
): Promise<Float32Frame> {
  throw new Error('TODO (Chunk 3.3): implement getStudySpectrum() in src/api/libs.ts');
}

/**
 * Download the study's `.zip` archive (`GET /api/libs/studies/{studyId}/export.zip`) as a `Blob`.
 *
 * TODO (Chunk 3.3):
 *   Import `apiFetchBlob` from `./http` above, then return
 *   `apiFetchBlob(\`/api/libs/studies/\${encodeURIComponent(studyId)}/export.zip\`)`.
 */
export async function downloadStudyZip(_studyId: string): Promise<Blob> {
  throw new Error('TODO (Chunk 3.3): implement downloadStudyZip() in src/api/libs.ts');
}
