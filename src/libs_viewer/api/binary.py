'''Binary Float32 frames for spectrum / baseline responses (Chunk 2.4).

Wire format (`application/octet-stream`, everything little-endian):

    [uint32 header_len][UTF-8 JSON header][wl float32 x n][series 0 float32 x n][series 1 ...]

Header keys: `dtype` ('float32'), `n_points`, `series_names` (in payload order), `thinned`,
`saturated_ranges_nm` ([[lo, hi], ...]).

The JSON header is padded with trailing spaces so that `header_len` is a multiple of 4.
`new Float32Array(buf, offset, n)` throws a RangeError in the browser when `offset` is not a
multiple of 4, so without the padding whether a frame decodes would depend on its series names.

TypeScript side:

    const n = new DataView(buf).getUint32(0, true)
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)))
    const wl = new Float32Array(buf, 4 + n, header.n_points)
'''

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import json
import numpy as np
import struct

from libs_viewer import libs

FRAME_MEDIA_TYPE = 'application/octet-stream'
HEADER_LEN_STRUCT = struct.Struct("<I")

@dataclass(frozen=True)
class Float32Frame:
    '''A decoded frame.'''
    header: dict[str, Any]
    wl: np.ndarray                      # float32, length header['n_points']
    series: dict[str, np.ndarray]       # {name: float32 array}, in header['series_names'] order


def encode_float32_frame(wl: np.ndarray, series: Mapping[str, np.ndarray], *,
                         saturated_ranges_nm: Iterable[tuple[float, float]] = (),
                         thinned: bool = False) -> bytes:
    '''
    Encode one wavelength axis and the series sharing it.

    Raises:
        ValueError: `wl` or a series is not 1-D, or a series' length differs from `wl`'s.
    '''
    
    wl_arr = np.asarray(wl, dtype='<f4')
    if wl_arr.ndim != 1:
        raise ValueError(f"wl must be 1-D, got shape {wl_arr.shape}")
    n_points = wl_arr.shape[0]

    series_arrs = {}
    for name, s in series.items():
        s_arr = np.asarray(s, dtype='<f4')
        if s_arr.ndim != 1:
            raise ValueError(f"series '{name}' must be 1-D, got shape {s_arr.shape}")
        if s_arr.shape[0] != n_points:
            raise ValueError(f"series '{name}' must have {n_points} points, got {s_arr.shape[0]}")
        series_arrs[name] = s_arr

    # Build the header
    header = {
        "dtype": "float32",
        "n_points": n_points,
        "series_names": list(series_arrs.keys()),
        "thinned": thinned,
        "saturated_ranges_nm": list(saturated_ranges_nm)
    }

    # Encode the header
    header_json = json.dumps(header, separators=(',', ':'), allow_nan=False)
    header_bytes = header_json.encode('utf-8')
    # Pad with spaces to a multiple of 4
    while len(header_bytes) % 4 != 0:
        header_bytes += b' '
    
    # Create the final buffer
    buffer = bytearray()
    buffer.extend(HEADER_LEN_STRUCT.pack(len(header_bytes)))
    buffer.extend(header_bytes)
    
    # Add the wavelength array
    buffer.extend(wl_arr.tobytes())
    
    # Add each series array
    for s in series_arrs.values():
        buffer.extend(s.tobytes())

    return bytes(buffer)


def decode_float32_frame(data: bytes) -> Float32Frame:
    '''
    Inverse of `encode_float32_frame` (for tests, notebooks and Python clients).

    Raises:
        ValueError: `data` is truncated, or its length does not match its header.
    '''
    total_len = len(data)
    if total_len < HEADER_LEN_STRUCT.size:
        raise ValueError(
            f"Truncated frame: expected at least {HEADER_LEN_STRUCT.size} bytes "
            f"for header length, got {total_len}.")

    header_len = HEADER_LEN_STRUCT.unpack_from(data)[0] #unpack_from(data, 0) maybe check
    header_start = HEADER_LEN_STRUCT.size
    header_end = header_start + header_len
    if total_len < header_end:
        raise ValueError(
            f"Truncated frame: expected at least {header_end} bytes "
            f"for header, got {total_len}.")
    
    header = json.loads(data[header_start:header_end].decode("utf-8"))
    n_points: int = header["n_points"]
    series_names: list[str] = header["series_names"]

    # 4. Validate the exact total byte length before reading arrays
    n_arrays = 1 + len(series_names)  # wl + all series
    array_nbytes = n_points * 4       # 4 bytes per '<f4'
    expected_total = header_end + (n_arrays * array_nbytes)

    if total_len != expected_total:
        raise ValueError(
            f"Frame length mismatch: header expects {expected_total} bytes "
            f"({n_arrays} arrays x {n_points} float32), got {total_len}."
        )

    # 5. Read `wl` and each `series` array via zero-copy np.frombuffer
    offset = header_end

    wl = np.frombuffer(data, dtype="<f4", count=n_points, offset=offset)
    offset += array_nbytes

    series: dict[str, np.ndarray] = {}
    for name in series_names:
        series[name] = np.frombuffer(data, dtype="<f4", count=n_points, offset=offset)
        offset += array_nbytes

    return Float32Frame(header=header, wl=wl, series=series)

def thin_series(wl: np.ndarray, series: Mapping[str, np.ndarray],
                max_buckets: int) -> tuple[np.ndarray, dict[str, np.ndarray], bool]:
    '''
    Peak-preserving thinning of several series onto ONE shared wavelength axis.

    `libs.thin_minmax` picks different pixels for every series, but a frame has a single `wl`.
    Keep the union of the pixels it picks for each series, so no series loses a peak.

    Returns:
        (wl, series, thinned). With `len(wl) <= 2 * max_buckets` the input comes back unchanged
        and `thinned` is False; otherwise at most `2 * max_buckets * len(series)` pixels remain.
    '''
    n = len(wl)
    if n <= 2 * max_buckets or not series:
        return wl, dict(series), False 

    pixel_idx = np.arange(n)
    per_series_idx = [
        libs.thin_minmax(pixel_idx, np.asarray(s), max_buckets)[0].astype(int)
        for s in series.values()
    ]

    keep = np.unique(np.concatenate(per_series_idx))
    thinned_wl = wl[keep]
    thinned_series = {name: s[keep] for name, s in series.items()}

    return thinned_wl, thinned_series, True
