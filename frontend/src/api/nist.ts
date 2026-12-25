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

/** Fetch local NIST Handbook & ASD database status and row counts (`GET /api/nist/status`). */
export async function getNistStatus(): Promise<NISTStatusResponse> {
  return apiFetch<NISTStatusResponse>('/api/nist/status');
}

/**
 * Fetch Handbook Table 1 atomic data (atomic weights, ground states, ionization energies I & II)
 * from `GET /api/nist/atomic-data` (optionally filtered to one `?element=...`).
 */
export async function getNistAtomicData(element?: string): Promise<NISTAtomicDataResponse> {
  let url = '/api/nist/atomic-data';
  if (element) {
    url += `?element=${encodeURIComponent(element)}`;
  }
  return apiFetch<NISTAtomicDataResponse>(url);
}

/**
 * Tier 3 (user-only): start a background NIST DB build via `POST /api/nist/build`.
 * Follow the returned `job_id` with `streamJobEvents(...)`.
 */
export async function startNistBuild(body: NISTBuildRequest): Promise<JobSubmittedResponse> {
  return apiFetch<JobSubmittedResponse>('/api/nist/build', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}
