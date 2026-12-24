'''Bounded server-side cache of baseline fits (Chunk 2.4).

Lives on `app.state.baseline_cache`, outside the SessionStore's byte budget, so it is bounded by
entry count. Cache one entry per *series* (not per request): entries then stay small, and
changing `max_shots` or the thinning does not refit anything.
'''

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import NamedTuple

import numpy as np

BaselineFit = tuple[np.ndarray, np.ndarray]     # (corrected, baseline), as global_baseline returns

class BaselineKey(NamedTuple):
    '''Identifies one fit. `dataset_id` comes first so an unload can drop its entries.'''
    dataset_id: str
    file_key: str
    view: str           # a stored spectrum may be named like a location, so the series is not enough
    series: str
    method: str
    params: tuple[tuple[str, int | float], ...]     # sorted items of the FULL baseline_settings()


class BaselineCache:
    '''Thread-safe LRU cache of baseline fits.'''

    def __init__(self, max_entries: int = 256) -> None:
        if max_entries < 1:
            raise ValueError(f'max_entries must be >= 1, got {max_entries}')
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: OrderedDict[BaselineKey, BaselineFit] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get_or_fit(self, key: BaselineKey, fit: Callable[[], BaselineFit]) -> BaselineFit:
        '''The cached fit for `key`, or `fit()` stored under it. A `fit` that raises stores nothing.'''
        #fast lookup under lock 
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]

        # outside lock, compute the fit (may be slow and/or raise)
        fit_result = fit()

        # Fast store & LRU trim under the lock
        with self._lock:
            self._entries[key] = fit_result
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
            return fit_result

    def evict_dataset(self, dataset_id: str) -> int:
        '''Drop every fit of one dataset; returns how many were dropped.'''
        with self._lock:
            to_drop = [k for k in self._entries if k.dataset_id == dataset_id]
            for k in to_drop:
                del self._entries[k]
            return len(to_drop)
