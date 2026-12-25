/**
 * Optical spectroscopy `/api/nist/...` endpoints (Handbook now, ASD ready).
 */

import { apiFetch, type JobSubmittedResponse } from './http';
import type { components } from './schema';

export type NISTStatusResponse = components['schemas']['NISTStatusResponse'];
export type NISTDatabaseStatus = components['schemas']['NISTDatabaseStatus'];
export type NISTElementsResponse = components['schemas']['NISTElementsResponse'];
export type NISTLineRecord = components['schemas']['NISTLineRecord'];
export type NISTLinesResponse = components['schemas']['NISTLinesResponse'];
export type NISTAtomicRecord = components['schemas']['NISTAtomicRecord'];
export type NISTAtomicDataResponse = components['schemas']['NISTAtomicDataResponse'];
export type NISTBuildRequest = components['schemas']['NISTBuildRequest'];

/** Elements present in the local NIST Handbook database. */
export function listNistElements(): Promise<NISTElementsResponse> {
  return apiFetch<NISTElementsResponse>('/api/nist/elements');
}

/**
 * Fetch ALL strong lines for one element across the full DB (filtered client-side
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

/**
 * Fetch local NIST Handbook & ASD database status and row counts (`GET /api/nist/status`).
 *
 * TODO (Chunk 3.3):
 *   Return `apiFetch<NISTStatusResponse>('/api/nist/status')`.
 */
export async function getNistStatus(): Promise<NISTStatusResponse> {
  throw new Error('TODO (Chunk 3.3): implement getNistStatus() in src/api/nist.ts');
}

/**
 * Fetch Handbook Table 1 atomic data (atomic weights, ground states, ionization energies I & II)
 * from `GET /api/nist/atomic-data` (optionally filtered to one `?element=...`).
 *
 * TODO (Chunk 3.3):
 *   If `element` is given, append `?element=${encodeURIComponent(element)}`,
 *   then return `apiFetch<NISTAtomicDataResponse>(url)`.
 */
export async function getNistAtomicData(_element?: string): Promise<NISTAtomicDataResponse> {
  throw new Error('TODO (Chunk 3.3): implement getNistAtomicData() in src/api/nist.ts');
}

/**
 * Tier 3 (user-only): start a background NIST DB build via `POST /api/nist/build`.
 * Follow the returned `job_id` with `streamJobEvents(...)`!
 *
 * TODO (Chunk 3.3):
 *   Return `apiFetch<JobSubmittedResponse>('/api/nist/build', { method: 'POST', body: JSON.stringify(body) })`.
 */
export async function startNistBuild(_body: NISTBuildRequest): Promise<JobSubmittedResponse> {
  throw new Error('TODO (Chunk 3.3): implement startNistBuild() in src/api/nist.ts');
}
