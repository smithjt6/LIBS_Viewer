/**
 * Browser-side decoder for the binary Float32 frames produced by `libs_viewer/api/binary.py`.
 *
 * Wire format (all little-endian):
 *   [uint32 header_len][UTF-8 JSON header padded to 4 bytes][wl float32 x n][series 0 x n]...
 */

export interface Float32FrameHeader {
  dtype: 'float32';
  n_points: number;
  series_names: string[];
  thinned: boolean;
  saturated_ranges_nm: [number, number][];
}

export interface Float32Frame {
  header: Float32FrameHeader;
  wl: Float32Array;
  series: Record<string, Float32Array>;
}

/**
 * Decode an `application/octet-stream` frame returned by `/api/libs/.../spectrum` or `/baseline`.
 * Uses zero-copy `Float32Array` views directly over the ArrayBuffer (sub-ms for 12k+ points).
 */
export function decodeFloat32Frame(buf: ArrayBuffer): Float32Frame {
  if (buf.byteLength < 4) {
    throw new Error(`Truncated frame: expected at least 4 bytes, got ${buf.byteLength}`);
  }

  // `true` = little-endian uint32, matching Python's `struct.Struct('<I')`.
  const headerLen = new DataView(buf).getUint32(0, true);
  const headerEnd = 4 + headerLen;
  if (buf.byteLength < headerEnd) {
    throw new Error(`Truncated frame: expected ${headerEnd} header bytes, got ${buf.byteLength}`);
  }
  if (headerEnd % 4 !== 0) {
    throw new Error(`Unaligned frame: header end (${headerEnd}) is not a multiple of 4`);
  }

  const headerText = new TextDecoder('utf-8').decode(new Uint8Array(buf, 4, headerLen));
  const header = JSON.parse(headerText) as Float32FrameHeader;

  const n = header.n_points;
  const nArrays = 1 + header.series_names.length;
  const expectedBytes = headerEnd + nArrays * n * 4;
  if (buf.byteLength !== expectedBytes) {
    throw new Error(
      `Frame length mismatch: expected ${expectedBytes} bytes, got ${buf.byteLength}`,
    );
  }

  // One contiguous Float32Array view over all numeric payloads, then cheap `.subarray()` slices.
  const payload = new Float32Array(buf, headerEnd, nArrays * n);
  const wl = payload.subarray(0, n);
  const series: Record<string, Float32Array> = {};
  header.series_names.forEach((name, idx) => {
    series[name] = payload.subarray((idx + 1) * n, (idx + 2) * n);
  });

  return { header, wl, series };
}
