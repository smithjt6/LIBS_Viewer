'''In-memory session store for loaded datasets and finished studies (Chunk 2.2).

Holds datasets (dataset_id -> LoadLIBSData) and studies (study_id -> StudyResult) in two
buckets behind one threading.RLock. Used by the API and UI, not by analysis code.

Rules:
  * Every entry is tagged kind: 'libs' | 'icpms' and carries label, source, created,
    access_tick and an estimated size in bytes, so ICP-MS fits in later without a redesign.
  * Limits: max_datasets and max_studies apply per bucket; max_bytes is one optional
    budget shared by both. Sizes come from estimate_nbytes (numpy / pandas buffers).
  * Eviction is LRU. put_* and get_* mark an entry most recently used. Over the count
    limit, a bucket drops its own oldest entry. Over the byte budget, whichever bucket's
    oldest entry has the smaller access_tick goes first.
  * The entry just inserted is never evicted, so one entry larger than max_bytes is kept
    (everything else is evicted) and stats()['over_budget'] is True.
  * access_tick is a counter, not a clock, so rapid calls never tie. created is
    wall-clock time. Compare access_tick values only with each other.
  * get_* raises KeyError for a missing id. put_* raises ValueError for an id already in
    use in that bucket (unload it first). unload_* returns False if absent (idempotent).
  * stats() is JSON-serializable, for GET /api/core/status in Chunk 2.3.
'''

from __future__ import annotations

import threading
import time
import numpy as np
import pandas as pd
import uuid
import sys
import itertools

from collections import OrderedDict
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal, Optional

Kind = Literal['libs', 'icpms']
Bucket = Literal['dataset', 'study']
VALID_KINDS: tuple[Kind, ...] = ('libs', 'icpms')


# --------------------------------------------------------------------------- #
# Entry: one stored thing plus its metadata
# --------------------------------------------------------------------------- #
@dataclass
class Entry:
    """A stored dataset or study result and everything we track about it."""
    id: str
    kind: Kind                      # instrument tag
    value: Any                      # LoadLIBSData / StudyResult / (later) ICP-MS object
    nbytes: int = 0                 # estimated memory footprint
    label: Optional[str] = None     # human-friendly name
    source: Optional[str] = None    # folder / file path it came from
    created: float = field(default_factory=time.time)
    access_tick: int = 0              # recency counter (not a time); set by _touch

    def info(self) -> dict:
        """JSON-serializable summary"""
        return {
        f.name: getattr(self, f.name)
        for f in fields(self)
        if f.name != "value"
    }


# --------------------------------------------------------------------------- #
# Size estimation
# --------------------------------------------------------------------------- #
def estimate_nbytes(obj: Any, _seen: set[int] | None = None) -> int:
    """Estimate memory of a LoadLIBSData / StudyResult from its numpy/pandas buffers.

    Recurses into containers and object attributes while tracking visited object ids
    so cyclic references do not loop and shared buffers are not double-counted.
    """
    seen = set() if _seen is None else _seen
    obj_id = id(obj)
    if obj_id in seen:
        return 0
    seen.add(obj_id)

    if isinstance(obj, np.ndarray):
        return int(obj.nbytes)
    if isinstance(obj, pd.DataFrame):
        return int(obj.memory_usage(deep=True).sum())
    if isinstance(obj, pd.Series):
        return int(obj.memory_usage(deep=True))

    total_size = 0
    if isinstance(obj, dict):
        for v in obj.values():
            total_size += estimate_nbytes(v, seen)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for v in obj:
            total_size += estimate_nbytes(v, seen)
    elif hasattr(obj, '__dict__'):
        for v in vars(obj).values():
            total_size += estimate_nbytes(v, seen)
    else:
        try:
            total_size += sys.getsizeof(obj)
        except Exception:
            pass  # If we can't estimate, just skip it
    return int(total_size)


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #
class SessionStore:
    """LRU-bounded, thread-safe store for datasets and studies.

    Two buckets (datasets, studies), each an OrderedDict[id, Entry] where the
    FIRST item is least recently used and the LAST is most recently used
    (use `move_to_end` on read). One RLock guards everything.
    """

    def __init__(self, max_datasets: int = 8, max_studies: int = 16,
                 max_bytes: Optional[int] = None):
        if max_datasets < 1:
            raise ValueError(f"max_datasets must be >= 1, got {max_datasets}")
        if max_studies < 1:
            raise ValueError(f"max_studies must be >= 1, got {max_studies}")
        if max_bytes is not None and max_bytes < 0:
            raise ValueError(f"max_bytes must be >= 0 or None, got {max_bytes}")
        self.max_datasets = max_datasets
        self.max_studies = max_studies
        self.max_bytes = max_bytes          # None = no byte budget
        self._lock = threading.RLock()
        self._datasets: OrderedDict[str, Entry] = OrderedDict()
        self._studies: OrderedDict[str, Entry] = OrderedDict()
        self._tick = itertools.count()      # monotonic recency counter

    # -- internals ---------------------------------------------------------- #
    def _bucket(self, which: Bucket) -> OrderedDict[str, Entry]:
        if which == 'dataset':
            return self._datasets
        elif which == 'study':
            return self._studies
        else:
            raise ValueError("Invalid bucket")

    def _limit(self, which: Bucket) -> int:
        if which == 'dataset':
            return self.max_datasets
        elif which == 'study':
            return self.max_studies
        else:
            raise ValueError("Invalid bucket")

    def _total_bytes(self) -> int:
        """Return the total estimated bytes of all entries in both buckets."""
        return int(sum(e.nbytes for e in self._datasets.values())
                   + sum(e.nbytes for e in self._studies.values()))

    def _touch(self, entry: Entry) -> None:
        """Stamp the entry as just used. A counter never ties (time.time() can on Windows)."""
        entry.access_tick = next(self._tick)

    def _evict(self, which: Bucket, keep: str) -> list[str]:
        """Pop LRU entries until count AND byte budget are satisfied.

        `which` is the bucket just inserted into; `keep` is the id just inserted,
        which is never evicted (so one oversized entry is allowed to sit over budget).
        Return the evicted ids.
        """
        evicted_ids = []

        # Phase 1: per-bucket count limit. keep is the newest (last), so the
        # front is never keep unless the limit is 0.
        bucket = self._bucket(which)
        while len(bucket) > self._limit(which):
            evicted_id, _ = bucket.popitem(last=False)
            evicted_ids.append(evicted_id)

        # Phase 2: shared byte budget.
        while self.max_bytes is not None and self._total_bytes() > self.max_bytes:
            # Candidates = the oldest entry of each bucket, minus the protected one.
            candidates = []
            for name in ('dataset', 'study'):
                b = self._bucket(name)
                if not b:
                    continue
                oldest_id = next(iter(b))      # first key = least recently used
                if name == which and oldest_id == keep:
                    continue
                candidates.append((b[oldest_id].access_tick, name, oldest_id))

            if not candidates:
                break  # only the protected entry is left: stay over budget

            _, name, victim_id = min(candidates)   # smallest access_tick = oldest
            self._bucket(name).pop(victim_id)
            evicted_ids.append(victim_id)
        return evicted_ids

    # -- shared implementation (one copy for both buckets) ------------------ #
    def _put(self, which: Bucket, value: Any, kind: Kind, item_id: Optional[str],
             label: Optional[str], source: Optional[str | Path]) -> str:
        if kind not in VALID_KINDS:
            raise ValueError(f"kind must be one of {VALID_KINDS}, got {kind!r}")
        source_str = str(source) if source is not None else None
        nbytes = estimate_nbytes(value)
        with self._lock:
            bucket = self._bucket(which)
            if item_id is None:
                item_id = uuid.uuid4().hex
            elif item_id in bucket:
                raise ValueError(f"{which} id already in use: {item_id!r}; unload it first")
            entry = Entry(id=item_id, kind=kind, value=value,
                          nbytes=nbytes, label=label, source=source_str)
            self._touch(entry)
            bucket[item_id] = entry
            bucket.move_to_end(item_id)          # most recently used = last
            self._evict(which, keep=item_id)
            return item_id

    def _get(self, which: Bucket, item_id: str) -> Any:
        with self._lock:
            bucket = self._bucket(which)
            entry = bucket[item_id]              # KeyError if missing
            bucket.move_to_end(item_id)
            self._touch(entry)
            return entry.value

    def _unload(self, which: Bucket, item_id: str) -> bool:
        with self._lock:
            return self._bucket(which).pop(item_id, None) is not None

    # -- datasets ----------------------------------------------------------- #
    def put_dataset(self, dataset: Any, *, kind: Kind = 'libs', dataset_id: Optional[str] = None,
                    label: Optional[str] = None, source: Optional[str | Path] = None) -> str:
        """Store a dataset, evict if needed, return its id (uuid4 hex if not given)."""
        return self._put('dataset', dataset, kind, dataset_id, label, source)

    def get_dataset(self, dataset_id: str) -> Any:
        """Return the dataset and refresh recency. Raises KeyError when missing."""
        return self._get('dataset', dataset_id)

    def unload_dataset(self, dataset_id: str) -> bool:
        return self._unload('dataset', dataset_id)

    # -- studies ------------------------------------------------------------ #
    def put_study(self, result: Any, *, kind: Kind = 'libs', study_id: Optional[str] = None,
                  label: Optional[str] = None, source: Optional[str | Path] = None) -> str:
        return self._put('study', result, kind, study_id, label, source)

    def get_study(self, study_id: str) -> Any:
        return self._get('study', study_id)

    def unload_study(self, study_id: str) -> bool:
        return self._unload('study', study_id)

    # -- housekeeping ------------------------------------------------------- #
    def clear(self) -> None:
        """Remove all datasets and studies."""
        with self._lock:
            self._datasets.clear()
            self._studies.clear()

    def list_datasets(self) -> list[dict]:
        return self._list('dataset')

    def list_studies(self) -> list[dict]:
        return self._list('study')

    def _list(self, which: Bucket) -> list[dict]:
        """Return a JSON-serializable summary of all entries in the given bucket."""
        with self._lock:
            return [entry.info() for entry in self._bucket(which).values()]

    def stats(self) -> dict:
        with self._lock:
            all_entries = list(self._datasets.values()) + list(self._studies.values())
            by_kind = {}
            for e in all_entries:
                by_kind[e.kind] = by_kind.get(e.kind, 0) + 1
            return {
                "counts_by_bucket": {"datasets": len(self._datasets), "studies": len(self._studies)},
                "counts_by_kind": by_kind,      # across both buckets, e.g. {"libs": 3}
                "total_estimated_bytes": self._total_bytes(),
                "over_budget": self.max_bytes is not None and self._total_bytes() > self.max_bytes,
                "limits": {
                    "max_datasets": self.max_datasets,
                    "max_studies": self.max_studies,
                    "max_bytes": self.max_bytes,
                },
            }


# --------------------------------------------------------------------------- #
# Shared process-wide store (what the API / UI will import)
# --------------------------------------------------------------------------- #
store = SessionStore()
