import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  apiFetch,
  loadDataset,
  streamJobEvents,
  unloadDataset,
  type JobStatusResponse,
} from './client';

function makeStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

function sampleJob(overrides: Partial<JobStatusResponse> = {}): JobStatusResponse {
  return {
    job_id: 'job-1',
    kind: 'libs.study',
    state: 'running',
    done: 1,
    total: 3,
    message: 'Working...',
    error: null,
    created: 1.0,
    started: 1.1,
    finished: null,
    seq: 1,
    result: null,
    result_error: null,
    ...overrides,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('API client', () => {
  it('attaches X-Session-Token and extracts FastAPI detail errors', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'No .tdms files loaded' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    await expect(apiFetch('/api/libs/datasets', { method: 'POST', body: '{}' })).rejects.toThrow(
      new ApiError(400, 'No .tdms files loaded'),
    );

    const [, init] = fetchSpy.mock.calls[0];
    const headers = new Headers(init?.headers);
    expect(headers.has('X-Session-Token')).toBe(true);
    expect(headers.get('Content-Type')).toBe('application/json');
  });

  it('sends loadDataset POST and URL-encoded unloadDataset DELETE requests', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            dataset_id: 'd/1',
            label: null,
            source: 'data/end_to_end',
            files: ['a.tdms'],
            overview: { index_names: [null], index: [['a.tdms']], columns: [], data: [[]] },
            warnings: [],
            has_manifest: false,
          }),
          { status: 201 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 'd/1', unloaded: true }), { status: 200 }),
      );

    const loaded = await loadDataset({ path: 'data/end_to_end', recursive: true });
    expect(loaded.dataset_id).toBe('d/1');
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/libs/datasets');
    expect(fetchSpy.mock.calls[0][1]?.method).toBe('POST');

    const unloaded = await unloadDataset('d/1');
    expect(unloaded).toEqual({ id: 'd/1', unloaded: true });
    expect(fetchSpy.mock.calls[1][0]).toBe('/api/libs/datasets/d%2F1');
    expect(fetchSpy.mock.calls[1][1]?.method).toBe('DELETE');
  });

  it('streams split NDJSON chunks and flushes trailing lines in streamJobEvents', async () => {
    const ev1 = sampleJob({ seq: 1, done: 1, total: 2, state: 'running' });
    const ev2 = sampleJob({
      seq: 2,
      done: 2,
      total: 2,
      state: 'succeeded',
      result: { study_id: 's1' },
    });
    const line1 = JSON.stringify(ev1);
    const line2 = JSON.stringify(ev2);

    // Deliberately split line1 across two chunks and omit trailing newline on line2.
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(makeStream([line1.slice(0, 15), line1.slice(15) + '\n' + line2]), {
        status: 200,
        headers: { 'Content-Type': 'application/x-ndjson' },
      }),
    );

    const seen: JobStatusResponse[] = [];
    const final = await streamJobEvents('job-1', (e) => seen.push(e));
    expect(seen).toHaveLength(2);
    expect(seen[0].seq).toBe(1);
    expect(final.state).toBe('succeeded');
    expect(final.result).toEqual({ study_id: 's1' });
  });

  it('throws on HTTP failure or empty stream in streamJobEvents', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('not found', { status: 404 }))
      .mockResolvedValueOnce(new Response(makeStream([]), { status: 200 }));

    await expect(streamJobEvents('missing', () => {})).rejects.toThrow(ApiError);
    await expect(streamJobEvents('empty', () => {})).rejects.toThrow(/without any events/);
  });
});
