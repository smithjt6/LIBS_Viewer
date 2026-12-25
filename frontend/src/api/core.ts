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

/**
 * Request cooperative cancellation of a queued or running background job via
 * `DELETE /api/core/jobs/{jobId}`.
 *
 * TODO (Chunk 3.3):
 *   Call `apiFetch<JobStatusResponse>(\`/api/core/jobs/\${encodeURIComponent(jobId)}\`, { method: 'DELETE' })`.
 */
export async function cancelJob(_jobId: string): Promise<JobStatusResponse> {
  throw new Error('TODO (Chunk 3.3): implement cancelJob() in src/api/core.ts');
}
