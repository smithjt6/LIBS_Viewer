import { describe, expect, it } from 'vitest';
import { decodeFloat32Frame } from './binary';

/** Build a synthetic binary frame using the exact same layout as Python's `encode_float32_frame`. */
function makeFrame(
  wl: number[],
  series: Record<string, number[]>,
  saturated: [number, number][] = [],
  thinned = false,
): ArrayBuffer {
  const header = {
    dtype: 'float32',
    n_points: wl.length,
    series_names: Object.keys(series),
    thinned,
    saturated_ranges_nm: saturated,
  };
  let headerBytes = new TextEncoder().encode(JSON.stringify(header));
  // Pad with spaces so header length is a multiple of 4 bytes.
  const pad = (4 - (headerBytes.byteLength % 4)) % 4;
  if (pad > 0) {
    const padded = new Uint8Array(headerBytes.byteLength + pad);
    padded.set(headerBytes);
    padded.fill(0x20, headerBytes.byteLength);
    headerBytes = padded;
  }

  const arrays = [wl, ...Object.values(series)];
  const totalBytes = 4 + headerBytes.byteLength + arrays.length * wl.length * 4;
  const buf = new ArrayBuffer(totalBytes);
  new DataView(buf).setUint32(0, headerBytes.byteLength, true);
  new Uint8Array(buf, 4, headerBytes.byteLength).set(headerBytes);

  const f32 = new Float32Array(buf, 4 + headerBytes.byteLength);
  arrays.forEach((arr, i) => f32.set(arr, i * wl.length));
  return buf;
}

describe('decodeFloat32Frame', () => {
  it('decodes wavelength, series, and metadata matching api/binary.py', () => {
    const buf = makeFrame(
      [400.0, 400.5, 401.0],
      { Mean: [10.0, 20.5, 30.0], 'baseline:Mean': [5.0, 5.0, 5.0] },
      [[400.0, 400.5]],
      true,
    );
    const frame = decodeFloat32Frame(buf);
    expect(frame.header.n_points).toBe(3);
    expect(frame.header.thinned).toBe(true);
    expect(frame.header.saturated_ranges_nm).toEqual([[400.0, 400.5]]);
    expect(Array.from(frame.wl)).toEqual([400.0, 400.5, 401.0]);
    expect(Array.from(frame.series['Mean'])).toEqual([10.0, 20.5, 30.0]);
    expect(Array.from(frame.series['baseline:Mean'])).toEqual([5.0, 5.0, 5.0]);
  });

  it('throws on truncated frames', () => {
    expect(() => decodeFloat32Frame(new ArrayBuffer(2))).toThrow(/Truncated/);
  });
});
