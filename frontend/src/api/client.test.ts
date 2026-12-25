import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  apiFetch,
  cancelJob,
  downloadStudyZip,
  encodeFileKey,
  fitFileBaseline,
  getDataset,
  getFileSpectrum,
  getFileSummary,
  getNistAtomicData,
  getNistStatus,
  getStudy,
  getStudySpectrum,
  loadDataset,
  startNistBuild,
  streamJobEvents,
  submitStudy,
  unloadDataset,
  unloadStudy,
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

  it('encodes nested file keys and fetches summary, binary spectrum, and baseline frames', async () => {
    expect(encodeFileKey('Ce/1_wt%/Ce1 350.tdms')).toBe('Ce/1_wt%25/Ce1%20350.tdms');

    const header = JSON.stringify({
      dtype: 'float32',
      n_points: 2,
      series_names: ['Mean'],
      thinned: false,
      saturated_ranges_nm: [],
    });
    const rawHdr = new TextEncoder().encode(header);
    const pad = (4 - (rawHdr.byteLength % 4)) % 4;
    const hdr = new Uint8Array(rawHdr.byteLength + pad);
    hdr.set(rawHdr);
    hdr.fill(0x20, rawHdr.byteLength);
    const frameBuf = new ArrayBuffer(4 + hdr.byteLength + 2 * 2 * 4);
    new DataView(frameBuf).setUint32(0, hdr.byteLength, true);
    new Uint8Array(frameBuf, 4, hdr.byteLength).set(hdr);
    new Float32Array(frameBuf, 4 + hdr.byteLength).set([400, 401, 10, 20]);

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            key: 'Ce/1_wt%/Ce1.tdms',
            path: '/data/Ce1.tdms',
            summary: '1 location x 10 shots',
            storage: 'accumulated',
            n_locations: 1,
            n_spectra: 1,
            n_pixels: 2,
            wavelength_range_nm: [400, 401],
            shots_per_location: { '1': 10 },
            params: {},
            varying_params: [],
            saturated_ranges_nm: [],
            n_saturated_spectra: 0,
            max_peak_counts: 20,
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(new Response(frameBuf.slice(0), { status: 200 }))
      .mockResolvedValueOnce(new Response(frameBuf.slice(0), { status: 200 }));

    const sum = await getFileSummary('ds1', 'Ce/1_wt%/Ce1.tdms');
    expect(sum.n_pixels).toBe(2);
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/libs/datasets/ds1/files/Ce/1_wt%25/Ce1.tdms/summary');

    const spec = await getFileSpectrum('ds1', 'Ce/1_wt%/Ce1.tdms', {
      view: 'single_shot',
      maxShots: 10,
      thinMinmax: 2000,
    });
    expect(Array.from(spec.wl)).toEqual([400, 401]);
    expect(fetchSpy.mock.calls[1][0]).toBe(
      '/api/libs/datasets/ds1/files/Ce/1_wt%25/Ce1.tdms/spectrum?view=single_shot&max_shots=10&thin_minmax=2000',
    );

    const base = await fitFileBaseline('ds1', 'Ce/1_wt%/Ce1.tdms', {
      method: 'snip',
      params: { max_half_window: 40 },
      view: 'mean',
    });
    expect(Array.from(base.series['Mean'])).toEqual([10, 20]);
    expect(fetchSpy.mock.calls[2][0]).toBe(
      '/api/libs/datasets/ds1/files/Ce/1_wt%25/Ce1.tdms/baseline',
    );
    expect(fetchSpy.mock.calls[2][1]?.method).toBe('POST');
  });

  it('calls Chunk 3.3 core & NIST endpoints (cancelJob, status, atomic-data, build)', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify(sampleJob({ state: 'cancelled' }))))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            handbook: { path: '/db/nist.sqlite', exists: true, size_bytes: 100, elements: 2, rows: {} },
            asd: { path: '/db/asd.sqlite', exists: false },
          }),
        ),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({ records: [] })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ records: [] })))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: 'build-1', kind: 'nist.build', state: 'queued' }), {
          status: 202,
        }),
      );

    const cancelled = await cancelJob('j/1');
    expect(cancelled.state).toBe('cancelled');
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/core/jobs/j%2F1');
    expect(fetchSpy.mock.calls[0][1]?.method).toBe('DELETE');

    const status = await getNistStatus();
    expect(status.handbook.exists).toBe(true);
    expect(fetchSpy.mock.calls[1][0]).toBe('/api/nist/status');

    await getNistAtomicData();
    expect(fetchSpy.mock.calls[2][0]).toBe('/api/nist/atomic-data');

    await getNistAtomicData('Ce');
    expect(fetchSpy.mock.calls[3][0]).toBe('/api/nist/atomic-data?element=Ce');

    const build = await startNistBuild({
      source: 'handbook',
      elements: ['Ce'],
      force_refresh: false,
      use_cache: true,
    });
    expect(build.job_id).toBe('build-1');
    expect(fetchSpy.mock.calls[4][0]).toBe('/api/nist/build');
    expect(fetchSpy.mock.calls[4][1]?.method).toBe('POST');
  });

  it('calls Chunk 3.3 dataset & study endpoints (getDataset, submit/get/unload/spectrum/zip)', async () => {
    const header = JSON.stringify({
      dtype: 'float32',
      n_points: 2,
      series_names: ['0'],
      thinned: false,
      saturated_ranges_nm: [],
    });
    const rawHdr = new TextEncoder().encode(header);
    const pad = (4 - (rawHdr.byteLength % 4)) % 4;
    const hdr = new Uint8Array(rawHdr.byteLength + pad);
    hdr.set(rawHdr);
    hdr.fill(0x20, rawHdr.byteLength);
    const frameBuf = new ArrayBuffer(4 + hdr.byteLength + 2 * 2 * 4);
    new DataView(frameBuf).setUint32(0, hdr.byteLength, true);
    new Uint8Array(frameBuf, 4, hdr.byteLength).set(hdr);
    new Float32Array(frameBuf, 4 + hdr.byteLength).set([400, 401, 5, 10]);

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            dataset_id: 'ds/1',
            label: 'Ce',
            source: '/data/Ce',
            files: ['a.tdms'],
            overview: { index_names: [null], index: [['a.tdms']], columns: [], data: [[]] },
            warnings: [],
            has_manifest: false,
          }),
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: 's-job', kind: 'libs.study', state: 'queued' }), {
          status: 202,
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            study_id: 'st/1',
            settings: {},
            notes: [],
            samples: ['Ce 1 wt%'],
            temperatures: { 'Ce 1 wt%': [0, 300] },
            lines: {},
            skipped_lines: {},
            tables: {
              r_rel: { index_names: [], index: [], columns: [], data: [] },
              r_direct: { index_names: [], index: [], columns: [], data: [] },
              areas: { index_names: [], index: [], columns: [], data: [] },
              scatter: { index_names: [], index: [], columns: [], data: [] },
            },
            line_tables: {},
          }),
        ),
      )
      .mockResolvedValueOnce(new Response(frameBuf, { status: 200 }))
      .mockResolvedValueOnce(
        new Response(new Uint8Array([80, 75, 3, 4]), {
          status: 200,
          headers: { 'Content-Type': 'application/zip' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 'st/1', unloaded: true }), { status: 200 }),
      );

    const ds = await getDataset('ds/1');
    expect(ds.dataset_id).toBe('ds/1');
    expect(fetchSpy.mock.calls[0][0]).toBe('/api/libs/datasets/ds%2F1');

    const submitted = await submitStudy({ dataset_id: 'ds/1' });
    expect(submitted.job_id).toBe('s-job');
    expect(fetchSpy.mock.calls[1][0]).toBe('/api/libs/studies');
    expect(fetchSpy.mock.calls[1][1]?.method).toBe('POST');

    const study = await getStudy('st/1');
    expect(study.samples).toEqual(['Ce 1 wt%']);
    expect(fetchSpy.mock.calls[2][0]).toBe('/api/libs/studies/st%2F1');

    // Note temperature: 0 must NOT be dropped as falsy, and thinMinmax sends the integer count.
    const spec = await getStudySpectrum('st/1', {
      sample: 'Ce 1 wt%',
      temperature: 0,
      baseline: true,
      thinMinmax: 2000,
    });
    expect(Array.from(spec.series['0'])).toEqual([5, 10]);
    expect(fetchSpy.mock.calls[3][0]).toBe(
      '/api/libs/studies/st%2F1/spectrum?sample=Ce+1+wt%25&temperature=0&baseline=true&thin_minmax=2000',
    );

    const zip = await downloadStudyZip('st/1');
    expect(zip.size).toBe(4);
    expect(fetchSpy.mock.calls[4][0]).toBe('/api/libs/studies/st%2F1/export.zip');

    const unloaded = await unloadStudy('st/1');
    expect(unloaded.unloaded).toBe(true);
    expect(fetchSpy.mock.calls[5][0]).toBe('/api/libs/studies/st%2F1');
    expect(fetchSpy.mock.calls[5][1]?.method).toBe('DELETE');
  });
});
