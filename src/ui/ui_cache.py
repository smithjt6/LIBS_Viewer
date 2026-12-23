# ui/ui_cache.py

'''
Shared @st.cache_data helpers for the Streamlit UI pages.

Heavy objects (LIBSFile, numpy arrays) are passed with a leading underscore so Streamlit
keys the cache on cheap string/tuple identifiers instead of hashing full spectra tables.
'''

import numpy as np
import pandas as pd
import streamlit as st

from libs_viewer.libs import mask_ranges, saturated_pixels
from libs_viewer.libs.processing import global_baseline
from libs_viewer.nist.query import elements as nist_elements, strong_lines


@st.cache_data(max_entries=256)
def cached_baseline(cache_key: str, _wl: np.ndarray, _intensities: np.ndarray,
                    method: str,
                    param_items: tuple[tuple[str, int | float], ...]) -> tuple[np.ndarray, np.ndarray]:
    '''Cached continuum removal keyed on (cache_key, method, params).'''
    corrected, baseline = global_baseline(_wl, _intensities, method=method, **dict(param_items))
    return np.asarray(corrected, dtype=float), np.asarray(baseline, dtype=float)


@st.cache_data(max_entries=128)
def cached_saturated_ranges(file_key: str, _f) -> list[tuple[float, float]]:
    '''Cached saturated wavelength intervals for one file, keyed on file_key.'''
    saturated = saturated_pixels(_f).to_numpy().any(axis=1)
    return mask_ranges(_f.wavelengths, saturated)


@st.cache_data(max_entries=4)
def cached_nist_elements() -> list[str]:
    '''Cached list of elements available in the local NIST database.'''
    return nist_elements()


@st.cache_data(max_entries=256)
def cached_strong_lines(element: str, species: tuple[str, ...]) -> pd.DataFrame:
    '''
    Cached NIST strong lines for one element across the full wavelength range.
    Filter by wavelength in memory so zooming never triggers a cache miss or SQLite query.
    '''
    if not species:
        return pd.DataFrame(columns=["species", "intensity", "wavelength_nm"])
    return strong_lines(element, species=species, wl_range=(0.0, 1e6))
