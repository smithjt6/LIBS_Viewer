"""Tests for core/session.py (SessionStore).

Values stored are numpy byte blobs so their size is exact: `blob(n).nbytes == n`, and
estimate_nbytes() must report that for an ndarray.

Behaviour these tests pin down:
  * max_datasets / max_studies are per bucket; max_bytes is shared by both.
  * Over budget: pop whichever bucket's least-recently-used entry is older.
  * The entry just inserted is never evicted, even if it alone exceeds max_bytes;
    stats()['over_budget'] then reports True.
  * get_* raises KeyError for a missing id; put_* raises ValueError for an id already
    in use in that bucket; unload_* returns bool (idempotent).
  * Recency must not depend on clock resolution (rapid inserts on Windows can share a
    time.time() value); the store uses a counter.
  * stats() is JSON-serializable and safe to call while other threads write.
"""

import ast
import json
import threading
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from libs_viewer.core import session as session_mod
from libs_viewer.core.session import SessionStore, estimate_nbytes
from libs_viewer.libs.loading import LoadLIBSData


def blob(n: int) -> np.ndarray:
    """An object whose estimated size is exactly n bytes."""
    return np.zeros(n, dtype=np.uint8)


# --------------------------------------------------------------------------- #
# estimate_nbytes
# --------------------------------------------------------------------------- #
class TestEstimateNbytes:
    def test_ndarray(self):
        assert estimate_nbytes(np.zeros(100, dtype=np.float64)) == 800

    def test_dataframe_counts_at_least_its_numeric_buffers(self):
        df = pd.DataFrame({'a': np.zeros(1000), 'b': np.zeros(1000)})
        assert estimate_nbytes(df) >= 16_000

    def test_recurses_into_containers(self):
        obj = {'x': blob(100), 'y': [blob(50), blob(25)]}
        assert estimate_nbytes(obj) >= 175

    def test_object_with_array_attributes(self):
        class Thing:
            def __init__(self):
                self.spectra = np.zeros((12288, 20))
                self.table = pd.DataFrame({'a': np.zeros(20)})

        assert estimate_nbytes(Thing()) >= 12288 * 20 * 8

    def test_series_counts_its_buffer(self):
        ser = pd.Series(np.zeros(1000, dtype=np.float64))
        assert estimate_nbytes(ser) >= 8_000

    def test_cyclic_reference_does_not_crash(self):
        lst: list = []
        lst.append(lst)
        assert estimate_nbytes(lst) >= 0

        class Node:
            def __init__(self):
                self.self_ref = self
                self.data = blob(64)

        assert estimate_nbytes(Node()) >= 64

    def test_shared_reference_is_not_double_counted(self):
        shared = blob(1000)
        container = {'first': shared, 'second': shared}
        size = estimate_nbytes(container)
        assert 1000 <= size < 2000

    def test_real_load_libs_data_estimate_and_store(self, tdms_file):
        path, _ = tdms_file
        ds = LoadLIBSData(path)
        f = ds[0]
        min_expected = int(f.spectra.memory_usage(deep=True).sum())
        est = estimate_nbytes(ds)
        assert est >= min_expected

        s = SessionStore()
        did = s.put_dataset(ds, label='synth', source=str(path))
        assert s.get_dataset(did) is ds
        assert s.list_datasets()[0]['nbytes'] == est
        json.dumps(s.stats())


# --------------------------------------------------------------------------- #
# Basic put / get / unload
# --------------------------------------------------------------------------- #
class TestBasics:
    def test_put_returns_id_and_get_returns_value(self):
        s = SessionStore()
        value = blob(10)
        did = s.put_dataset(value)
        assert isinstance(did, str) and did
        assert s.get_dataset(did) is value

    def test_generated_ids_are_unique(self):
        s = SessionStore()
        assert len({s.put_dataset(blob(1)) for _ in range(20)}) == 20

    def test_explicit_id_is_used(self):
        s = SessionStore()
        assert s.put_dataset(blob(1), dataset_id='ds-1') == 'ds-1'
        assert s.put_study(blob(1), study_id='st-1') == 'st-1'

    def test_datasets_and_studies_are_separate_namespaces(self):
        s = SessionStore()
        s.put_dataset(blob(1), dataset_id='same')
        with pytest.raises(KeyError):
            s.get_study('same')

    def test_get_missing_raises_keyerror(self):
        s = SessionStore()
        with pytest.raises(KeyError):
            s.get_dataset('nope')
        with pytest.raises(KeyError):
            s.get_study('nope')

    def test_reusing_an_id_raises_and_keeps_the_original(self):
        s = SessionStore()
        original = blob(1)
        s.put_dataset(original, dataset_id='a')
        s.put_study(blob(1), study_id='s')
        with pytest.raises(ValueError):
            s.put_dataset(blob(2), dataset_id='a')
        with pytest.raises(ValueError):
            s.put_study(blob(2), study_id='s')
        assert s.get_dataset('a') is original

    def test_id_can_be_reused_after_unload(self):
        s = SessionStore()
        s.put_dataset(blob(1), dataset_id='a')
        s.unload_dataset('a')
        new = blob(2)
        s.put_dataset(new, dataset_id='a')
        assert s.get_dataset('a') is new

    def test_study_roundtrip(self):
        s = SessionStore()
        value = blob(10)
        sid = s.put_study(value)
        assert s.get_study(sid) is value

    @pytest.mark.parametrize('kwargs', [
        {'max_datasets': 0},
        {'max_datasets': -1},
        {'max_studies': 0},
        {'max_studies': -2},
        {'max_bytes': -1},
    ])
    def test_invalid_limits_raise(self, kwargs):
        with pytest.raises(ValueError):
            SessionStore(**kwargs)

    def test_list_order_reflects_lru_recency(self):
        s = SessionStore()
        s.put_dataset(blob(1), dataset_id='a')
        s.put_dataset(blob(1), dataset_id='b')
        s.get_dataset('a')
        assert [e['id'] for e in s.list_datasets()] == ['b', 'a']


# --------------------------------------------------------------------------- #
# Explicit unload / clear
# --------------------------------------------------------------------------- #
class TestUnload:
    def test_unload_dataset(self):
        s = SessionStore()
        did = s.put_dataset(blob(10))
        assert s.unload_dataset(did) is True
        with pytest.raises(KeyError):
            s.get_dataset(did)

    def test_unload_study(self):
        s = SessionStore()
        sid = s.put_study(blob(10))
        assert s.unload_study(sid) is True
        with pytest.raises(KeyError):
            s.get_study(sid)

    def test_unload_is_idempotent(self):
        s = SessionStore()
        did = s.put_dataset(blob(10))
        assert s.unload_dataset(did) is True
        assert s.unload_dataset(did) is False
        assert s.unload_study('never-existed') is False

    def test_clear_empties_both_buckets(self):
        s = SessionStore()
        s.put_dataset(blob(10))
        s.put_study(blob(10))
        s.clear()
        assert s.list_datasets() == []
        assert s.list_studies() == []

    def test_unload_frees_byte_budget(self):
        s = SessionStore(max_bytes=100)
        a = s.put_dataset(blob(60), dataset_id='a')
        s.unload_dataset(a)
        s.put_dataset(blob(60), dataset_id='b')
        assert [e['id'] for e in s.list_datasets()] == ['b']


# --------------------------------------------------------------------------- #
# Count-based LRU eviction (per bucket)
# --------------------------------------------------------------------------- #
class TestCountEviction:
    def test_oldest_dataset_evicted_past_max_datasets(self):
        s = SessionStore(max_datasets=2)
        s.put_dataset(blob(1), dataset_id='a')
        s.put_dataset(blob(1), dataset_id='b')
        s.put_dataset(blob(1), dataset_id='c')
        with pytest.raises(KeyError):
            s.get_dataset('a')
        assert s.get_dataset('b') is not None
        assert s.get_dataset('c') is not None

    def test_oldest_study_evicted_past_max_studies(self):
        s = SessionStore(max_studies=2)
        for name in 'abc':
            s.put_study(blob(1), study_id=name)
        with pytest.raises(KeyError):
            s.get_study('a')
        assert {e['id'] for e in s.list_studies()} == {'b', 'c'}

    def test_get_refreshes_recency(self):
        s = SessionStore(max_datasets=2)
        s.put_dataset(blob(1), dataset_id='a')
        s.put_dataset(blob(1), dataset_id='b')
        s.get_dataset('a')                      # 'b' is now the oldest
        s.put_dataset(blob(1), dataset_id='c')
        with pytest.raises(KeyError):
            s.get_dataset('b')
        assert s.get_dataset('a') is not None

    def test_buckets_do_not_evict_each_other_on_count(self):
        s = SessionStore(max_datasets=1, max_studies=1)
        s.put_dataset(blob(1), dataset_id='d')
        s.put_study(blob(1), study_id='s')
        assert s.get_dataset('d') is not None
        assert s.get_study('s') is not None

    def test_newest_entry_always_survives(self):
        s = SessionStore(max_datasets=1)
        for name in 'abcde':
            s.put_dataset(blob(1), dataset_id=name)
        assert [e['id'] for e in s.list_datasets()] == ['e']


# --------------------------------------------------------------------------- #
# Byte budget (shared across datasets and studies)
# --------------------------------------------------------------------------- #
class TestByteBudget:
    def test_no_budget_means_no_byte_eviction(self):
        s = SessionStore(max_bytes=None)
        for i in range(5):
            s.put_dataset(blob(10_000_000), dataset_id=str(i))
        assert len(s.list_datasets()) == 5

    def test_evicts_lru_dataset_to_fit_budget(self):
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(60), dataset_id='a')
        s.put_dataset(blob(60), dataset_id='b')
        with pytest.raises(KeyError):
            s.get_dataset('a')
        assert s.get_dataset('b') is not None

    def test_budget_is_shared_across_buckets(self):
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(60), dataset_id='d')
        s.put_study(blob(60), study_id='s')        # together 120 > 100
        with pytest.raises(KeyError):
            s.get_dataset('d')                     # 'd' is the older entry
        assert s.get_study('s') is not None

    def test_evicts_older_front_across_buckets(self):
        s = SessionStore(max_bytes=100)
        s.put_study(blob(40), study_id='old_study')       # oldest overall
        s.put_dataset(blob(40), dataset_id='newer_ds')
        s.put_dataset(blob(40), dataset_id='newest_ds')   # 120 > 100
        with pytest.raises(KeyError):
            s.get_study('old_study')
        assert s.get_dataset('newer_ds') is not None
        assert s.get_dataset('newest_ds') is not None

    def test_reading_a_study_protects_it_from_byte_eviction(self):
        s = SessionStore(max_bytes=100)
        s.put_study(blob(40), study_id='st')
        s.put_dataset(blob(40), dataset_id='ds')
        s.get_study('st')                                 # now 'ds' is older
        s.put_dataset(blob(40), dataset_id='ds2')         # 120 > 100
        with pytest.raises(KeyError):
            s.get_dataset('ds')
        assert s.get_study('st') is not None

    def test_may_evict_several_to_fit(self):
        s = SessionStore(max_bytes=100)
        for name in 'abc':
            s.put_dataset(blob(30), dataset_id=name)      # 90, fits
        s.put_dataset(blob(80), dataset_id='big')         # must drop a, b, c
        assert [e['id'] for e in s.list_datasets()] == ['big']

    def test_exact_fit_is_not_evicted(self):
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(50), dataset_id='a')
        s.put_dataset(blob(50), dataset_id='b')           # total == max_bytes
        assert len(s.list_datasets()) == 2

    def test_same_id_in_other_bucket_is_still_evicted(self):
        """Datasets and studies have separate namespaces, so `keep` must check bucket too."""
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(60), dataset_id='same')        # older
        s.put_study(blob(60), study_id='same')            # newer; 120 > 100
        with pytest.raises(KeyError):
            s.get_dataset('same')
        assert s.get_study('same') is not None
        assert s.stats()['over_budget'] is False

    def test_count_and_byte_limits_interact_cleanly(self):
        s = SessionStore(max_datasets=2, max_bytes=100)
        s.put_study(blob(40), study_id='st')              # tick 0 (oldest overall)
        s.put_dataset(blob(30), dataset_id='d1')          # tick 1
        s.put_dataset(blob(30), dataset_id='d2')          # tick 2 -> total 100
        s.put_dataset(blob(50), dataset_id='d3')          # count drops d1; byte budget drops st
        assert [e['id'] for e in s.list_datasets()] == ['d2', 'd3']
        assert s.list_studies() == []
        assert s.stats()['total_estimated_bytes'] == 80
        assert s.stats()['over_budget'] is False


class TestOversizedEntry:
    def test_oversized_entry_kept_after_evicting_everything_else(self):
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(30), dataset_id='a')
        s.put_study(blob(30), study_id='s')
        s.put_dataset(blob(500), dataset_id='huge')
        assert [e['id'] for e in s.list_datasets()] == ['huge']
        assert s.list_studies() == []

    def test_oversized_entry_is_replaced_by_the_next_insert(self):
        s = SessionStore(max_bytes=100)
        s.put_dataset(blob(500), dataset_id='huge')
        s.put_dataset(blob(10), dataset_id='small')
        with pytest.raises(KeyError):
            s.get_dataset('huge')
        assert s.get_dataset('small') is not None

    def test_oversized_study_also_survives(self):
        s = SessionStore(max_bytes=100)
        s.put_study(blob(500), study_id='huge')
        assert s.get_study('huge') is not None


# --------------------------------------------------------------------------- #
# kind tagging and metadata
# --------------------------------------------------------------------------- #
class TestKindAndMetadata:
    def test_kind_defaults_to_libs(self):
        s = SessionStore()
        s.put_dataset(blob(1))
        assert s.list_datasets()[0]['kind'] == 'libs'

    def test_kind_is_recorded_per_entry(self):
        s = SessionStore()
        s.put_dataset(blob(1), kind='libs', dataset_id='a')
        s.put_dataset(blob(1), kind='icpms', dataset_id='b')
        kinds = {e['id']: e['kind'] for e in s.list_datasets()}
        assert kinds == {'a': 'libs', 'b': 'icpms'}

    def test_study_kind_is_recorded(self):
        s = SessionStore()
        s.put_study(blob(1), kind='icpms', study_id='x')
        assert s.list_studies()[0]['kind'] == 'icpms'

    def test_invalid_kind_raises(self):
        s = SessionStore()
        with pytest.raises(ValueError):
            s.put_dataset(blob(1), kind='xrd')            # type: ignore[arg-type]

    def test_source_path_is_normalized_for_json(self):
        s = SessionStore()
        s.put_dataset(blob(1), dataset_id='p', source=Path('data/Ce'))
        info = s.list_datasets()[0]
        assert info['source'] == str(Path('data/Ce'))
        json.dumps(info)

    def test_info_has_metadata_and_no_value(self):
        s = SessionStore()
        s.put_dataset(blob(123), dataset_id='a', label='Ce 300C', source='data/Ce')
        info = s.list_datasets()[0]
        assert info['id'] == 'a'
        assert info['label'] == 'Ce 300C'
        assert info['source'] == 'data/Ce'
        assert info['nbytes'] == 123
        assert 'created' in info and 'access_tick' in info
        assert 'value' not in info
        json.dumps(info)                                  # JSON-serializable

    def test_access_tick_advances_on_get(self):
        s = SessionStore()
        s.put_dataset(blob(1), dataset_id='a')
        before = s.list_datasets()[0]['access_tick']
        s.get_dataset('a')
        after = s.list_datasets()[0]['access_tick']
        assert after > before


# --------------------------------------------------------------------------- #
# stats()
# --------------------------------------------------------------------------- #
class TestStats:
    def test_stats_is_json_serializable(self):
        s = SessionStore(max_datasets=4, max_studies=5, max_bytes=1000)
        s.put_dataset(blob(10), kind='libs')
        s.put_dataset(blob(10), kind='icpms')
        s.put_study(blob(10))
        json.dumps(s.stats())

    def test_stats_on_empty_store(self):
        json.dumps(SessionStore().stats())

    def test_stats_reports_limits_and_memory(self):
        """Loose check: limits and the byte total show up somewhere in stats()."""
        s = SessionStore(max_datasets=4, max_studies=5, max_bytes=1000)
        s.put_dataset(blob(123))
        text = json.dumps(s.stats())
        for expected in ('4', '5', '1000', '123'):
            assert expected in text

    def test_counts_are_split_by_bucket_and_by_kind(self):
        s = SessionStore()
        s.put_dataset(blob(1), kind='libs')
        s.put_dataset(blob(1), kind='icpms')
        s.put_study(blob(1), kind='libs')
        st = s.stats()
        assert st['counts_by_bucket'] == {'datasets': 2, 'studies': 1}
        assert st['counts_by_kind'] == {'libs': 2, 'icpms': 1}

    def test_over_budget_flag(self):
        s = SessionStore(max_bytes=100)
        assert s.stats()['over_budget'] is False
        s.put_dataset(blob(60))
        assert s.stats()['over_budget'] is False
        s.put_dataset(blob(500))            # oversized: kept, store is over budget
        assert s.stats()['over_budget'] is True
        assert SessionStore().stats()['over_budget'] is False   # no budget set


# --------------------------------------------------------------------------- #
# Thread safety (smoke test)
# --------------------------------------------------------------------------- #
class TestThreads:
    def test_concurrent_puts_and_gets_do_not_corrupt_store(self):
        s = SessionStore(max_datasets=5, max_studies=5, max_bytes=500)
        errors: list[BaseException] = []

        def worker(n: int):
            try:
                for i in range(100):
                    did = s.put_dataset(blob(20), dataset_id=f'd{n}-{i}')
                    s.put_study(blob(20), study_id=f's{n}-{i}')
                    try:
                        s.get_dataset(did)
                    except KeyError:
                        pass                              # evicted by another thread
                    s.stats()
            except BaseException as exc:                  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == []
        assert len(s.list_datasets()) <= 5
        assert len(s.list_studies()) <= 5

    def test_concurrent_puts_unloads_and_clear(self):
        s = SessionStore(max_datasets=5, max_studies=5, max_bytes=150)
        errors: list[BaseException] = []

        def worker(n: int):
            try:
                for i in range(60):
                    did = s.put_dataset(blob(40), dataset_id=f'd{n}-{i}')
                    sid = s.put_study(blob(40), study_id=f's{n}-{i}')
                    if i % 3 == 0:
                        s.unload_dataset(did)
                    if i % 4 == 0:
                        s.unload_study(sid)
                    if i % 15 == 0:
                        s.clear()
                    s.list_datasets()
                    s.stats()
            except BaseException as exc:                  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        st = s.stats()
        assert errors == []
        assert st['counts_by_bucket']['datasets'] <= 5
        assert st['counts_by_bucket']['studies'] <= 5
        assert st['over_budget'] is False


# --------------------------------------------------------------------------- #
# Architecture boundary (CLAUDE.md rule)
# --------------------------------------------------------------------------- #
def test_session_module_has_no_forbidden_imports():
    """core/ must never import FastAPI, MCP, Streamlit, or matplotlib."""
    forbidden = {'fastapi', 'mcp', 'streamlit', 'matplotlib'}
    tree = ast.parse(Path(session_mod.__file__).read_text(encoding='utf-8'))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split('.')[0])
    assert imported.isdisjoint(forbidden)
