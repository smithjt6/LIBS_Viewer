'''
Inspection helpers shared by the UI, the internal API, notebooks and MCP tools.

Moves view selection (`mean` / `locations` / `single_shot`), peak-preserving decimation,
JSON-serializable file summaries, and baseline method metadata into the library so UI layers
stay thin and never duplicate selection or formatting logic.

Nothing here imports matplotlib, plotly, Streamlit, FastAPI or MCP.
'''

from typing import Any, Literal

import numpy as np
import pandas as pd

from .loading import LIBSFile
from .processing import (
    BASELINES,
    location_spectra,
    mask_ranges,
    per_shot_columns,
    per_shot_spectrum,
    saturated_pixels,
    saturation_summary,
)

SpectrumView = Literal['mean', 'locations', 'single_shot']

_VIEW_ALIASES: dict[str, SpectrumView] = {
    'mean': 'mean',
    'locations': 'locations',
    'single_shot': 'single_shot',
    'single shot': 'single_shot',
    'single-shot': 'single_shot',
}


def normalize_view(view: str) -> SpectrumView:
    '''Normalize a spectrum view name (e.g. "Single shot" or "single_shot") to canonical form.'''
    key = view.strip().lower()
    if key not in _VIEW_ALIASES:
        raise ValueError(f"view must be one of ('mean', 'locations', 'single_shot'), got {view!r}")
    return _VIEW_ALIASES[key]


def select_spectra(f: LIBSFile, view: str = 'mean', *,
                   max_shots: int | None = None) -> dict[str, np.ndarray]:
    '''
    Extract per-shot spectra from one `LIBSFile` according to `view`.

    Args:
        f: loaded `LIBSFile`.
        view: `'mean'` (one per-shot average), `'locations'` (one per-shot mean per grid
            location), or `'single_shot'` (every stored spectrum scaled to counts per shot).
            Display labels like `'Mean'`, `'Locations'`, `'Single shot'` are also accepted.
        max_shots: optional cap on the number of stored spectra returned when `view` is
            `'single_shot'`. Ignored for other views.

    Returns:
        Ordered dict `{label: 1-D float64 intensity array}` aligned with `f.wavelengths`.
    '''
    canonical = normalize_view(view)
    if max_shots is not None and max_shots < 1:
        raise ValueError(f'max_shots must be >= 1, got {max_shots}')

    if canonical == 'mean':
        return {'Mean': per_shot_spectrum(f)}
    if canonical == 'locations':
        table = location_spectra(f)
        return {f'Location {col}': table[col].to_numpy(dtype=float) for col in table.columns}

    table = per_shot_columns(f)
    cols = list(table.columns[:max_shots]) if max_shots is not None else list(table.columns)
    return {str(col): table[col].to_numpy(dtype=float) for col in cols}


def thin_minmax(x: np.ndarray, y: np.ndarray,
                max_buckets: int = 2000) -> tuple[np.ndarray, np.ndarray]:
    '''
    Reduce a dense spectrum to at most `2 * max_buckets` points by keeping each bucket's
    minimum and maximum in wavelength order, so narrow emission peaks never disappear.
    NaN pixels are skipped unless a whole bucket is NaN.

    If `len(x) <= 2 * max_buckets`, the arrays are returned unchanged (as float arrays).
    '''
    if max_buckets < 1:
        raise ValueError(f'max_buckets must be >= 1, got {max_buckets}')
    x_arr = np.asarray(x, dtype=float)
    y_arr = np.asarray(y, dtype=float)
    if x_arr.ndim != 1 or y_arr.ndim != 1 or len(x_arr) != len(y_arr):
        raise ValueError('x and y must be 1-D arrays of equal length')
    n = len(x_arr)
    if n <= 2 * max_buckets:
        return x_arr, y_arr

    nan = np.isnan(y_arr)                # argmin / argmax would return the NaN, not the peak
    y_lo, y_hi = np.where(nan, np.inf, y_arr), np.where(nan, -np.inf, y_arr)
    # NOTE: vectorised (one padded buckets x max_len grid) instead of a Python loop per bucket:
    # ~10-20x faster at UI sizes (12k points, 500-1000 buckets: ~0.15 ms vs 2-3 ms), identical
    # output including NaN buckets. The grid costs a few temporaries of ~n elements each.
    # TODO: past ~1e6 points it measured slower than the loop (~17 ms vs ~9 ms). Fall back to
    # the per-bucket loop (or np.minimum.reduceat) above a size threshold if such inputs appear.
    edges = np.linspace(0, n, max_buckets + 1, dtype=int)
    starts = edges[:-1]
    lengths = edges[1:] - starts         # every bucket has length >= 2 since n > 2 * max_buckets
    offsets = np.arange(int(lengths.max()))
    valid = offsets[None, :] < lengths[:, None]
    grid = np.minimum(starts[:, None] + offsets[None, :], n - 1)

    i_min = starts + np.argmin(np.where(valid, y_lo[grid], np.inf), axis=1)
    i_max = starts + np.argmax(np.where(valid, y_hi[grid], -np.inf), axis=1)
    idx = np.empty(2 * max_buckets, dtype=int)
    idx[0::2] = np.minimum(i_min, i_max)
    idx[1::2] = np.maximum(i_min, i_max)
    return x_arr[idx], y_arr[idx]


def _native_scalar(value: Any) -> int | float | str | bool | None:
    '''Convert numpy / pandas scalars to plain JSON values (NaN and infinity become None).'''
    if value is None or (isinstance(value, (float, np.floating)) and not np.isfinite(value)):
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value)
    return str(value)


def describe_file(f: LIBSFile, key: str | None = None) -> dict[str, Any]:
    '''
    JSON-serializable summary of one `LIBSFile` (parameters, layout, saturation ranges).

    Designed for both the local FastAPI backend and Tier-0 MCP inspection tools.
    '''
    wl = np.asarray(f.wavelengths, dtype=float)
    sat_px = saturated_pixels(f).to_numpy().any(axis=1)
    sat_ranges = [[lo, hi] for lo, hi in mask_ranges(wl, sat_px)]
    sat_df = saturation_summary(f)
    varying = [str(name) for name in f.varying_params().index]

    return {
        'key': key if key is not None else (f.path.name if f.path is not None else None),
        'path': str(f.path) if f.path is not None else None,
        'summary': f.describe(),
        'storage': f.storage,
        'n_locations': int(f.n_locations),
        'n_spectra': int(f.spectra.shape[1]),
        'n_pixels': int(len(wl)),
        'wavelength_range_nm': [float(wl.min()), float(wl.max())] if len(wl) else [],
        'shots_per_location': {str(loc): float(n) for loc, n in f.shots_per_location().items()},
        'params': {str(k): _native_scalar(v) for k, v in f.params.items()},
        'varying_params': varying,
        'saturated_ranges_nm': sat_ranges,
        'n_saturated_spectra': int(sat_df['saturated'].sum()),
        'max_peak_counts': _native_scalar(sat_df['peak'].max()) if len(sat_df) else 0.0,
    }


def _param_ui_hints(name: str, default: Any) -> dict[str, Any]:
    '''Suggested UI control metadata for a baseline parameter; its range always holds `default`.'''
    if name == 'lam':
        return {'scale': 'log', 'options': sorted({1e4, 1e5, 1e6, 1e7, 1e8, 1e9, float(default)})}
    if isinstance(default, int) and not isinstance(default, bool):
        if name == 'max_half_window':
            return {'min': min(1, default), 'max': max(100, default), 'step': 1}
        return {'min': min(0, default), 'max': max(1_000_000, default), 'step': 1}
    if isinstance(default, float):
        if name == 'p':
            # an asymmetry weight: the fit raises at exactly 0 or 1
            return {'min': min(0.01, default), 'max': max(0.99, default), 'step': 0.01}
        return {'min': min(0.0, default), 'max': max(1_000_000.0, default),
                'step': abs(default) / 100 or 0.01}
    return {}


def baseline_methods_info() -> list[dict[str, Any]]:
    '''
    JSON-serializable metadata for every baseline method registered in `BASELINES`.

    Drives dynamic baseline parameter controls in both Streamlit and the TypeScript UI.
    '''
    methods = []
    for bm in BASELINES.values():
        params = []
        for pname, default in bm.defaults.items():
            ptype = 'int' if isinstance(default, int) and not isinstance(default, bool) else 'float'
            params.append({
                'name': pname,
                'type': ptype,
                'default': _native_scalar(default),
                **_param_ui_hints(pname, default),
            })
        methods.append({
            'name': bm.name,
            'description': bm.description,
            'defaults': {k: _native_scalar(v) for k, v in bm.defaults.items()},
            'params': params,
        })
    return methods
