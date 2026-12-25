/**
 * Instrument-agnostic `/api/core/...` endpoints (status & background jobs).
 */

import { apiFetch, type JobStatusResponse } from './http';
import type { components } from './schema';

export type CoreStatusResponse = components['schemas']['CoreStatusResponse'];
export type JobListResponse = components['schemas']['JobListResponse'];

/** Check app version, data paths, and SessionStore memory stats. */
export function getCoreStatus(): Promise<CoreStatusResponse> {
  return apiFetch<CoreStatusResponse>('/api/core/status');
}

/** Request cooperative cancellation of a queued or running job (`DELETE /api/core/jobs/{id}`). */
export async function cancelJob(jobId: string): Promise<JobStatusResponse> {
  return apiFetch<JobStatusResponse>(`/api/core/jobs/${encodeURIComponent(jobId)}`, {
    method: 'DELETE',
  });
}
