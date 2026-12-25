'''
FastAPI TestClient tests for Chunk 2.4: binary Float32 frames, the baseline cache, /api/libs
(Load -> Inspect -> Baseline -> Study -> Cancel -> Export) and the OpenAPI export script.

Synthetic .tdms files with real Ce II lines and the offline NIST fixture database; no network.
'''

import dataclasses
import inspect
import io
import json
import struct
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from conftest import gaussian, write_tdms
from libs_viewer.api import SESSION_TOKEN_HEADER, create_app
from libs_viewer.api.binary import decode_float32_frame, encode_float32_frame, thin_series
from libs_viewer.api.cache import BaselineCache, BaselineKey
from libs_viewer.api.routes import libs as libs_routes
from libs_viewer.core import JobRunner, SessionStore
from libs_viewer.libs import (BASELINES, LIBSFile, baseline_methods_info, describe_file,
                              global_baseline, select_spectra)

TOKEN = 'libs-api-token'
WL = np.round(np.arange(390.0, 420.0, 0.02), 4)         # 1500 pixels
CE_LINES = [395.2545, 399.9237, 418.6596]
PATTERN = '{element}/{sample}/*{temperature}*'
KEY = 'Ce/1_wt%/Ce_1_300C.tdms'                         # nested, with a '%' to URL-encode
SAMPLE = 'Ce 1_wt%'
SCRIPT = Path(__file__).parents[1] / 'scripts' / 'export_openapi.py'
WAIT = 30.0


# ------------------------------------------------------------------ helpers
def ce_spectrum(scale: float = 1.0) -> np.ndarray:
    return 100.0 + sum(gaussian(WL, c, 20.0 * scale, sigma=0.03) for c in CE_LINES)


def unpack(data: bytes) -> tuple[dict, np.ndarray, dict[str, np.ndarray]]:
    '''The wire format decoded from its description, independently of api/binary.py.'''
    (n_header,) = struct.unpack_from('<I', data)
    header = json.loads(data[4:4 + n_header].decode('utf-8'))
    n = header['n_points']
    payload = np.frombuffer(data[4 + n_header:], dtype='<f4')
    assert payload.size == n * (1 + len(header['series_names']))
    rows = payload.reshape(-1, n)
    return header, rows[0], dict(zip(header['series_names'], rows[1:]))


def frame(response) -> tuple[dict, np.ndarray, dict[str, np.ndarray]]:
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == 'application/octet-stream'
    return unpack(response.content)


def as_frame(table: dict) -> pd.DataFrame:
    '''A TableResponse body as a DataFrame.'''
    assert all(len(row) == len(table['columns']) for row in table['data'])
    assert len(table['index']) == len(table['data'])
    rows = [tuple(i) if len(i) > 1 else i[0] for i in table['index']]
    return pd.DataFrame(table['data'], columns=table['columns'], index=rows)


def f32(a) -> np.ndarray:
    return np.asarray(a, dtype=np.float32)


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def root(tmp_path):
    '''Two Ce samples at 300/350/400 C; the lines of the first double and triple.'''
    folder = tmp_path / 'data'
    for name, scales in {'1': (1, 2, 3), '2': (1, 1, 1)}.items():
        for t, k in zip((300, 350, 400), scales):
            write_tdms(folder / 'Ce' / f'{name}_wt%' / f'Ce_{name}_{t}C.tdms', ce_spectrum(k), wl=WL)
    return folder


@pytest.fixture
def store():
    return SessionStore()


@pytest.fixture
def client(nist_db, store):
    with JobRunner(max_workers=1) as runner:
        app = create_app(session_token=TOKEN, port=8765, store=store, runner=runner, db_path=nist_db)
        with TestClient(app, base_url='http://127.0.0.1:8765',
                        headers={SESSION_TOKEN_HEADER: TOKEN}) as c:
            yield c


def load(client, path, **body) -> dict:
    r = client.post('/api/libs/datasets', json={'path': str(path), **body})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def dataset(client, root) -> str:
    return load(client, root, recursive=True)['dataset_id']


def file_url(dataset_id: str, what: str, key: str = KEY) -> str:
    return f'/api/libs/datasets/{dataset_id}/files/{quote(key)}/{what}'


def follow(client, job_id: str) -> list[dict]:
    '''Every progress line of a job, until it finishes.'''
    with client.stream('GET', f'/api/core/jobs/{job_id}/events') as resp:
        assert resp.status_code == 200
        return [json.loads(line) for line in resp.iter_lines() if line]


def run(client, dataset_id: str, **body) -> str:
    '''Submit a study, wait for it and return its study_id.'''
    r = client.post('/api/libs/studies', json={'dataset_id': dataset_id, **body})
    assert r.status_code == 202, r.text
    last = follow(client, r.json()['job_id'])[-1]
    assert last['state'] == 'succeeded', last['error']
    return last['result']['study_id']


@pytest.fixture
def study(client, dataset) -> str:
    return run(client, dataset, pattern=PATTERN, recipe={'n_lines': 3})


@pytest.fixture
def snip_calls(monkeypatch):
    '''Counts SNIP fits, wherever the code calls them from.'''
    calls = []
    method = BASELINES['snip']

    def counting(wl, y, **params):
        calls.append(params)
        return method.fit(wl, y, **params)

    monkeypatch.setitem(BASELINES, 'snip', dataclasses.replace(method, fit=counting))
    return calls


# --------------------------------------------------------------------------- #
# api/binary.py
# --------------------------------------------------------------------------- #
class TestBinaryFrames:
    def test_layout_matches_the_documented_wire_format(self):
        y = {'Mean': np.array([1.0, np.nan, 3.5]), 'µ-spot': np.array([4.0, 5.0, 6.0])}
        data = encode_float32_frame(np.array([400.0, 400.5, 401.0]), y,
                                    saturated_ranges_nm=[(400.0, 400.5)], thinned=True)
        assert isinstance(data, bytes)
        header, wl, series = unpack(data)
        assert header == {'dtype': 'float32', 'n_points': 3, 'series_names': ['Mean', 'µ-spot'],
                          'thinned': True, 'saturated_ranges_nm': [[400.0, 400.5]]}
        np.testing.assert_array_equal(wl, f32([400.0, 400.5, 401.0]))
        for name in y:
            np.testing.assert_array_equal(series[name], f32(y[name]))      # NaN survives

    @pytest.mark.parametrize('name', ['', 'a', 'ab', 'abc', 'abcd', 'é'])
    def test_payload_is_4_byte_aligned(self, name):
        '''`new Float32Array(buf, offset)` throws unless offset is a multiple of 4.'''
        data = encode_float32_frame(np.arange(3.0), {name: np.arange(3.0)})
        assert struct.unpack_from('<I', data)[0] % 4 == 0
        assert unpack(data)[0]['series_names'] == [name]

    def test_accepts_non_contiguous_and_integer_arrays(self):
        table = np.arange(12).reshape(4, 3)
        _, wl, series = unpack(encode_float32_frame(np.arange(4), {'col': table[:, 1]}))
        np.testing.assert_array_equal(wl, [0, 1, 2, 3])
        np.testing.assert_array_equal(series['col'], [1, 4, 7, 10])

    def test_rejects_mismatched_shapes(self):
        with pytest.raises(ValueError):
            encode_float32_frame(np.arange(3.0), {'a': np.arange(4.0)})
        with pytest.raises(ValueError):
            encode_float32_frame(np.zeros((2, 2)), {})
        with pytest.raises(ValueError):
            encode_float32_frame(np.arange(4.0), {'a': np.zeros((2, 2))})

    def test_decode_round_trip(self):
        series = {'b': np.array([1.0, 2.0]), 'a': np.array([3.0, np.nan])}
        out = decode_float32_frame(encode_float32_frame(np.array([1.0, 2.0]), series))
        assert out.header['thinned'] is False and out.header['saturated_ranges_nm'] == []
        assert list(out.series) == ['b', 'a']
        assert out.wl.dtype == np.float32
        np.testing.assert_array_equal(out.series['a'], f32(series['a']))

    def test_decode_rejects_truncated_or_padded_data(self):
        data = encode_float32_frame(np.arange(3.0), {'a': np.arange(3.0)})
        for bad in (b'', data[:3], data[:10], data[:-4], data[:-1], data + b'\0\0\0\0'):
            with pytest.raises(ValueError):
                decode_float32_frame(bad)

    def test_thin_series_keeps_every_series_peak_on_one_axis(self):
        wl = np.linspace(200.0, 900.0, 10_000)
        a, b = np.zeros_like(wl), np.zeros_like(wl)
        a[1234], b[7777], b[1235] = 50.0, 80.0, -5.0
        out_wl, out, thinned = thin_series(wl, {'a': a, 'b': b}, 100)
        assert thinned is True
        assert len(out_wl) <= 2 * 100 * 2
        assert (np.diff(out_wl) > 0).all()
        px = np.searchsorted(wl, out_wl)
        np.testing.assert_array_equal(wl[px], out_wl)               # real pixels, not resampled
        np.testing.assert_array_equal(out['a'], a[px])
        np.testing.assert_array_equal(out['b'], b[px])
        assert out['a'].max() == 50.0 and out['b'].max() == 80.0 and out['b'].min() == -5.0

    def test_thin_series_keeps_pixels_apart_on_a_repeated_wavelength(self):
        '''The loader allows equal neighbouring wavelengths, so wl alone does not name a pixel.'''
        wl = np.repeat(np.arange(500.0), 2)
        y = np.zeros(1000)
        y[501] = 9.0
        _, out, _ = thin_series(wl, {'y': y}, 10)
        assert out['y'].max() == 9.0

    def test_thin_series_leaves_short_spectra_alone(self):
        wl = np.arange(200.0)
        out_wl, out, thinned = thin_series(wl, {'a': wl * 2}, 100)
        assert thinned is False
        np.testing.assert_array_equal(out_wl, wl)
        np.testing.assert_array_equal(out['a'], wl * 2)


# --------------------------------------------------------------------------- #
# api/cache.py
# --------------------------------------------------------------------------- #
class TestBaselineCache:
    @staticmethod
    def key(dataset='d1', series='Mean', window=40):
        return BaselineKey(dataset, 'f.tdms', 'mean', series, 'snip', (('max_half_window', window),))

    @staticmethod
    def fit(value=0.0):
        return lambda: (np.full(3, value), np.zeros(3))

    @staticmethod
    def must_not_fit():
        raise AssertionError('refitted a cached baseline')

    def test_fits_once_per_key(self):
        cache = BaselineCache()
        first = cache.get_or_fit(self.key(), self.fit(1.0))
        again = cache.get_or_fit(self.key(), self.must_not_fit)
        np.testing.assert_array_equal(first[0], again[0])
        other = cache.get_or_fit(self.key(window=41), self.fit(2.0))
        assert other[0][0] == 2.0 and len(cache) == 2

    def test_bounded_lru(self):
        cache = BaselineCache(max_entries=2)
        cache.get_or_fit(self.key(series='a'), self.fit())
        cache.get_or_fit(self.key(series='b'), self.fit())
        cache.get_or_fit(self.key(series='a'), self.must_not_fit)     # 'b' is now the oldest
        cache.get_or_fit(self.key(series='c'), self.fit())
        assert len(cache) == 2
        cache.get_or_fit(self.key(series='a'), self.must_not_fit)
        with pytest.raises(AssertionError):
            cache.get_or_fit(self.key(series='b'), self.must_not_fit)

    def test_failed_fit_is_not_cached(self):
        cache = BaselineCache()
        with pytest.raises(AssertionError):
            cache.get_or_fit(self.key(), self.must_not_fit)
        assert len(cache) == 0
        assert cache.get_or_fit(self.key(), self.fit(3.0))[0][0] == 3.0

    def test_evict_dataset_drops_only_that_dataset(self):
        cache = BaselineCache()
        for dataset, series in (('d1', 'a'), ('d1', 'b'), ('d2', 'a')):
            cache.get_or_fit(self.key(dataset, series), self.fit())
        assert cache.evict_dataset('d1') == 2
        assert cache.evict_dataset('d1') == 0
        cache.get_or_fit(self.key('d2', 'a'), self.must_not_fit)

    def test_a_slow_fit_does_not_block_other_keys(self):
        cache = BaselineCache()
        entered, release = threading.Event(), threading.Event()

        def slow():
            entered.set()
            release.wait(WAIT)
            return self.fit()()

        slow_thread = threading.Thread(target=cache.get_or_fit, args=(self.key(series='slow'), slow),
                                       daemon=True)
        quick_thread = threading.Thread(target=cache.get_or_fit,
                                        args=(self.key(series='quick'), self.fit()), daemon=True)
        slow_thread.start()
        try:
            assert entered.wait(WAIT)
            quick_thread.start()
            quick_thread.join(5.0)
            assert not quick_thread.is_alive(), 'fit() runs while holding the cache lock'
        finally:
            release.set()
        slow_thread.join(WAIT)
        assert len(cache) == 2

    def test_max_entries_is_validated(self):
        with pytest.raises(ValueError):
            BaselineCache(max_entries=0)


# --------------------------------------------------------------------------- #
# Load / list / unload
# --------------------------------------------------------------------------- #
class TestDatasets:
    def test_load_folder(self, client, root):
        d = load(client, root, recursive=True, label='my data')
        assert len(d['files']) == 6 and KEY in d['files']
        assert d['label'] == 'my data' and d['source'] == str(root)
        assert d['has_manifest'] is False and d['warnings'] == []
        overview = as_frame(d['overview'])
        assert overview.index.tolist() == d['files']
        assert overview.loc[KEY, 'spectra'] == 3 and overview.loc[KEY, 'energy (mJ)'] == 80.0

    def test_load_single_file(self, client, root):
        assert load(client, root / KEY)['files'] == [Path(KEY).name]

    def test_get_dataset_returns_loaded_overview_and_404_when_missing(self, client, root):
        loaded = load(client, root, recursive=True, label='session pick')
        r = client.get(f"/api/libs/datasets/{loaded['dataset_id']}")
        assert r.status_code == 200, r.text
        fetched = r.json()
        assert fetched['dataset_id'] == loaded['dataset_id']
        assert fetched['label'] == 'session pick'
        assert fetched['source'] == str(root)
        assert fetched['files'] == loaded['files']
        assert fetched['overview'] == loaded['overview']
        assert fetched['has_manifest'] is False

        assert client.get('/api/libs/datasets/does-not-exist').status_code == 404

    def test_load_manifest(self, client, root, tmp_path):
        csv = tmp_path / 'manifest.csv'                     # not next to the data: needs folder=
        pd.DataFrame({'file': [KEY], 'element': 'Ce', 'sample': 's', 'temperature': 300}).to_csv(
            csv, index=False)
        d = load(client, csv, folder=str(root))
        assert d['has_manifest'] is True and d['files'] == [KEY]
        assert as_frame(d['overview']).loc[KEY, 'sample'] == 's'

    def test_warnings_are_returned(self, client, tmp_path):
        write_tdms(tmp_path / 'w' / 'mixed.tdms', ce_spectrum(), wl=WL, energies=[80, 80, 10])
        (tmp_path / 'w' / 'broken.tdms').write_bytes(b'not a tdms file')
        d = load(client, tmp_path / 'w')
        assert d['files'] == ['mixed.tdms']
        assert any('settings differ' in w for w in d['warnings'])
        assert any('broken.tdms' in w for w in d['warnings'])

    def test_missing_values_in_the_overview_become_null(self, client, root, tmp_path):
        csv = root / 'manifest.csv'
        files = [KEY, 'Ce/2_wt%/Ce_2_300C.tdms']
        pd.DataFrame({'file': files, 'temperature': [300, None]}).to_csv(csv, index=False)
        table = load(client, csv)['overview']
        column = table['columns'].index('temperature')
        assert [row[column] for row in table['data']] == [300, None]

    def test_load_errors_are_400(self, client, root, store):
        empty = root / 'empty'
        empty.mkdir()
        text = root / 'notes.txt'
        text.write_text('x')
        for path in (root / 'absent', empty, text):
            r = client.post('/api/libs/datasets', json={'path': str(path)})
            assert r.status_code == 400, path
            assert r.json()['detail']
        assert store.list_datasets() == []

    def test_load_request_is_validated(self, client):
        assert client.post('/api/libs/datasets', json={}).status_code == 422
        assert client.post('/api/libs/datasets', json={'path': ''}).status_code == 422
        assert client.post('/api/libs/datasets', json={'path': 'x', 'typo': 1}).status_code == 422

    def test_list_and_unload(self, client, root, dataset, store):
        other = load(client, root / KEY)['dataset_id']
        listed = client.get('/api/libs/datasets').json()['datasets']
        assert {d['id'] for d in listed} == {dataset, other}
        assert all(d['kind'] == 'libs' and d['nbytes'] > 0 for d in listed)

        assert client.delete(f'/api/libs/datasets/{dataset}').json() == {'id': dataset, 'unloaded': True}
        assert client.delete(f'/api/libs/datasets/{dataset}').json() == {'id': dataset, 'unloaded': False}
        assert [d['id'] for d in store.list_datasets()] == [other]
        assert client.get(file_url(dataset, 'summary')).status_code == 404

    def test_other_instruments_are_invisible(self, client, store):
        did = store.put_dataset(np.zeros(4), kind='icpms')
        sid = store.put_study(np.zeros(4), kind='icpms')
        assert client.get('/api/libs/datasets').json()['datasets'] == []
        assert client.get('/api/libs/studies').json()['studies'] == []
        assert client.get(file_url(did, 'summary')).status_code == 404
        assert client.get(f'/api/libs/studies/{sid}').status_code == 404


class TestDraftManifest:
    def fill(self, client, dataset, **body):
        return client.post(f'/api/libs/datasets/{dataset}/draft-manifest/fill', json=body)

    def test_fill_from_pattern(self, client, dataset):
        body = self.fill(client, dataset, pattern=PATTERN).json()
        assert len(body['rows']) == 6 and body['missing'] == {}
        row = next(r for r in body['rows'] if r['file'] == KEY)
        assert row == {'file': KEY, 'element': 'Ce', 'sample': SAMPLE, 'temperature': 300,
                       'use_columns': None}

    def test_unmatched_file_stays_empty(self, client, root):
        write_tdms(root / 'extra.tdms', ce_spectrum(), wl=WL)
        dataset = load(client, root, recursive=True)['dataset_id']
        r = self.fill(client, dataset, pattern=PATTERN)
        assert r.status_code == 200, r.text
        rows = {row['file']: row for row in r.json()['rows']}
        assert len(rows) == 7
        assert rows['extra.tdms'] == {'file': 'extra.tdms', 'element': None, 'sample': None,
                                      'temperature': None, 'use_columns': None}
        assert rows[KEY]['temperature'] == 300
        assert r.json()['missing'] == {}                    # a blank file is "not in this study"

    def test_temperatures_and_missing_labels(self, client, tmp_path):
        write_tdms(tmp_path / 'glued' / 'Ce1400.tdms', ce_spectrum(), wl=WL)
        dataset = load(client, tmp_path / 'glued')['dataset_id']
        body = self.fill(client, dataset, pattern='{element}*{temperature}', temperatures=[300, 400]).json()
        assert body['rows'][0]['temperature'] == 400
        nothing = self.fill(client, dataset, pattern='{element}_{temperature}').json()
        assert set(nothing['missing']) == {'element', 'sample', 'temperature'}

    def test_errors(self, client, dataset):
        assert self.fill(client, dataset, pattern='no placeholders').status_code == 400
        assert self.fill(client, dataset).status_code == 422
        assert self.fill(client, 'absent', pattern=PATTERN).status_code == 404


# --------------------------------------------------------------------------- #
# Inspect
# --------------------------------------------------------------------------- #
class TestInspect:
    def test_baseline_methods(self, client):
        r = client.get('/api/libs/baselines')
        assert r.status_code == 200
        assert r.json()['methods'] == baseline_methods_info()

    def test_file_summary(self, client, dataset, root):
        r = client.get(file_url(dataset, 'summary'))
        assert r.status_code == 200, r.text
        assert r.json() == describe_file(LIBSFile.from_tdms(root / KEY), key=KEY)

    @pytest.mark.parametrize('view', ['mean', 'locations', 'single_shot'])
    def test_spectrum_views(self, client, dataset, root, view):
        header, wl, series = frame(client.get(file_url(dataset, 'spectrum'), params={'view': view}))
        f = LIBSFile.from_tdms(root / KEY)
        expected = select_spectra(f, view)
        assert header['series_names'] == list(expected)
        assert header['thinned'] is False and header['saturated_ranges_nm'] == []
        np.testing.assert_array_equal(wl, f32(f.wavelengths))
        for name, y in expected.items():
            np.testing.assert_array_equal(series[name], f32(y))

    def test_spectrum_max_shots_and_thinning(self, client, dataset, root):
        header, wl, series = frame(client.get(
            file_url(dataset, 'spectrum'),
            params={'view': 'single_shot', 'max_shots': 2, 'thin_minmax': 50}))
        full = select_spectra(LIBSFile.from_tdms(root / KEY), 'single_shot', max_shots=2)
        assert header['series_names'] == list(full) and len(full) == 2
        assert header['thinned'] is True
        assert header['n_points'] == len(wl) <= 2 * 50 * 2
        for name, y in full.items():
            assert series[name].max() == np.float32(y.max())

    def test_saturated_ranges(self, client, tmp_path):
        y = ce_spectrum()
        y[500:505] = 65_000.0                               # clipped, single shots
        path = write_tdms(tmp_path / 'sat' / 'sat.tdms', y, wl=WL, accumulate=0, n_cols=2)
        dataset = load(client, path)['dataset_id']
        summary = client.get(file_url(dataset, 'summary', 'sat.tdms')).json()
        assert summary['saturated_ranges_nm'] == [[pytest.approx(WL[500]), pytest.approx(WL[504])]]
        for params in ({}, {'thin_minmax': 20}):
            header, _, _ = frame(client.get(file_url(dataset, 'spectrum', 'sat.tdms'), params=params))
            assert header['saturated_ranges_nm'] == summary['saturated_ranges_nm']

    def test_errors(self, client, dataset):
        for what in ('summary', 'spectrum'):
            assert client.get(file_url('absent', what)).status_code == 404
            assert client.get(file_url(dataset, what, 'absent.tdms')).status_code == 404
        url = file_url(dataset, 'spectrum')
        for params in ({'view': 'nope'}, {'max_shots': 0}, {'thin_minmax': 0}):
            assert client.get(url, params=params).status_code == 422, params


class TestBaseline:
    def test_fit_matches_the_library(self, client, dataset, root):
        r = client.post(file_url(dataset, 'baseline'),
                        json={'method': 'snip', 'params': {'max_half_window': 30}})
        header, wl, series = frame(r)
        assert header['series_names'] == ['baseline:Mean', 'corrected:Mean']
        f = LIBSFile.from_tdms(root / KEY)
        corrected, baseline = global_baseline(f.wavelengths, select_spectra(f)['Mean'],
                                              max_half_window=30)
        np.testing.assert_array_equal(wl, f32(f.wavelengths))
        np.testing.assert_allclose(series['baseline:Mean'], f32(baseline), rtol=1e-6)
        np.testing.assert_allclose(series['corrected:Mean'], f32(corrected), atol=1e-3)

    def test_one_pair_per_series(self, client, dataset):
        header, _, _ = frame(client.post(file_url(dataset, 'baseline'),
                                         json={'view': 'single_shot', 'max_shots': 2}))
        assert header['series_names'] == ['baseline:Location 1', 'corrected:Location 1',
                                          'baseline:Location 2', 'corrected:Location 2']

    def test_repeated_fit_comes_from_the_cache(self, client, dataset, snip_calls):
        url = file_url(dataset, 'baseline')
        first = client.post(url, json={})
        assert first.status_code == 200 and len(snip_calls) == 1
        # the default spelled out is the same fit; thinning happens after it
        same = client.post(url, json={'method': 'snip', 'params': {'max_half_window': 40}})
        assert same.content == first.content
        thin = frame(client.post(url, json={'thin_minmax': 50}))[0]
        assert thin['thinned'] is True and thin['n_points'] < len(WL)
        assert len(snip_calls) == 1

        client.post(url, json={'params': {'max_half_window': 20}})
        assert len(snip_calls) == 2
        client.post(file_url(dataset, 'baseline', 'Ce/2_wt%/Ce_2_300C.tdms'), json={})
        assert len(snip_calls) == 3

    def test_views_with_the_same_series_name_do_not_collide(self, client, tmp_path):
        '''Two shots per location, stored as 'Location 1..4': the views share names, not data.'''
        path = write_tdms(tmp_path / 'v' / 'v.tdms', ce_spectrum(), wl=WL, n_cols=4, accumulate=0,
                          shots=2, x_positions=[0, 0, 10, 10])
        dataset = load(client, path)['dataset_id']
        f = LIBSFile.from_tdms(path)
        shared = set(select_spectra(f, 'locations')) & set(select_spectra(f, 'single_shot'))
        assert shared, 'fixture no longer has colliding names'
        name = sorted(shared)[0]
        for view in ('locations', 'single_shot'):
            _, _, series = frame(client.post(file_url(dataset, 'baseline', 'v.tdms'), json={'view': view}))
            y = series[f'baseline:{name}'] + series[f'corrected:{name}']
            np.testing.assert_allclose(y, select_spectra(f, view)[name], rtol=1e-5)

    def test_unload_evicts_cached_fits(self, client, dataset):
        client.post(file_url(dataset, 'baseline'), json={})
        cache = client.app.state.baseline_cache
        assert len(cache) == 1
        client.delete(f'/api/libs/datasets/{dataset}')
        assert len(cache) == 0

    def test_errors(self, client, dataset):
        url = file_url(dataset, 'baseline')
        assert client.post(url, json={'method': 'nope'}).status_code == 400
        assert client.post(url, json={'params': {'nope': 1}}).status_code == 400
        assert client.post(url, json={'method': 'airpls', 'params': {'lam': 0}}).status_code == 400
        assert client.post(url, json={'view': 'nope'}).status_code == 422
        assert client.post(url, json={'typo': 1}).status_code == 422
        assert client.post(file_url('absent', 'baseline'), json={}).status_code == 404
        assert client.post(file_url(dataset, 'baseline', 'absent.tdms'), json={}).status_code == 404


# --------------------------------------------------------------------------- #
# Studies
# --------------------------------------------------------------------------- #
class TestStudies:
    def test_submit_streams_progress_and_returns_only_an_id(self, client, dataset, store):
        r = client.post('/api/libs/studies', json={'dataset_id': dataset, 'pattern': PATTERN,
                                                   'label': 'run 1', 'recipe': {'n_lines': 3}})
        assert r.status_code == 202, r.text
        assert r.json()['kind'] == 'libs.study'
        events = follow(client, r.json()['job_id'])
        assert events[-1]['state'] == 'succeeded', events[-1]['error']
        assert events[-1]['done'] == events[-1]['total'] > 6
        assert list(events[-1]['result']) == ['study_id']     # the StudyResult stays in the store

        sid = events[-1]['result']['study_id']
        (listed,) = client.get('/api/libs/studies').json()['studies']
        assert (listed['id'], listed['kind'], listed['label']) == (sid, 'libs', 'run 1')
        assert store.get_study(sid).samples == [SAMPLE, 'Ce 2_wt%']

    def test_study_result(self, client, study, store):
        r = client.get(f'/api/libs/studies/{study}')
        assert r.status_code == 200, r.text
        body, result = r.json(), store.get_study(study)
        assert body['study_id'] == study
        assert body['samples'] == result.samples
        assert body['temperatures'] == {s: [300, 350, 400] for s in result.samples}
        assert body['notes'] == result.notes and body['skipped_lines'] == {}
        assert body['lines'] == result.lines
        assert body['settings']['baseline'] == 'snip' and body['settings']['n_lines'] == 3
        assert list(body['line_tables']) == ['Ce']

        direct = body['tables']['r_direct']
        assert direct['index_names'] == list(result.r_direct.index.names)
        assert direct['columns'] == [300, 350, 400]           # numbers, not strings
        table = as_frame(direct)
        for label in result.lines[SAMPLE]:
            assert table.loc[[(SAMPLE, label)], 400].item() == pytest.approx(3.0, rel=0.03)
        for name in ('plan', 'overview', 'areas', 'r_rel', 'scatter'):
            assert len(body['tables'][name]['data']) == len(getattr(result, name)), name

    def test_nan_becomes_null_and_lists_become_text(self, client, dataset):
        '''Accumulated files have no shot scatter (NaN); a sample may lack a temperature.'''
        rows = [{'file': KEY, 'element': 'Ce', 'sample': 'a', 'temperature': 300,
                 'use_columns': ['Location 1', 'Location 2']},
                {'file': KEY.replace('300', '350'), 'element': 'Ce', 'sample': 'a', 'temperature': 350},
                {'file': 'Ce/2_wt%/Ce_2_300C.tdms', 'element': 'Ce', 'sample': 'b', 'temperature': 300}]
        sid = run(client, dataset, manifest_rows=rows)
        r = client.get(f'/api/libs/studies/{sid}')
        assert r.status_code == 200, r.text
        tables = r.json()['tables']
        shot_cv = tables['scatter']['columns'].index('shot CV, Total (%)')
        assert [row[shot_cv] for row in tables['scatter']['data']] == [None, None, None]
        r_rel = tables['r_rel']
        at_350 = {i[0]: row[r_rel['columns'].index(350)] for i, row in zip(r_rel['index'], r_rel['data'])}
        assert at_350['a'] is not None and at_350['b'] is None
        plan = tables['plan']
        used = [row[plan['columns'].index('use_columns')] for row in plan['data']]
        assert used[0] == 'Location 1; Location 2'

    def test_scatter_off_gives_an_empty_table(self, client, dataset):
        sid = run(client, dataset, pattern=PATTERN, recipe={'scatter': False})
        r = client.get(f'/api/libs/studies/{sid}')
        assert r.status_code == 200, r.text
        assert r.json()['tables']['scatter']['data'] == []

    def test_recipe_and_elements_are_applied(self, client, dataset, store):
        recipe = {'baseline': 'airpls', 'baseline_params': {'lam': 1e7}, 'ref': 350, 'scatter': False,
                  'lines': {'Ce': [418.66]}}
        result = store.get_study(run(client, dataset, pattern=PATTERN, recipe=recipe, elements=['Ce'],
                                     temperatures=[300, 350, 400]))
        assert result.settings['baseline'] == 'airpls'
        assert result.settings['baseline_params'] == {'lam': 1e7}
        assert result.settings['ref'] == 350 and result.scatter.empty
        assert result.settings['temperatures'] == [300, 350, 400]
        assert [len(lines) for lines in result.lines.values()] == [1, 1]

    def test_dataset_manifest_supplies_the_labels(self, client, root, tmp_path, store):
        csv = tmp_path / 'manifest.csv'
        pd.DataFrame({'file': [KEY, KEY.replace('300', '400')], 'element': 'Ce', 'sample': 'mine',
                      'temperature': [300, 400]}).to_csv(csv, index=False)
        dataset = load(client, csv, folder=str(root))['dataset_id']
        assert store.get_study(run(client, dataset)).samples == ['mine']
        # labels sent with the request win over the loaded ones
        rows = [{'file': KEY, 'element': 'Ce', 'sample': 'edited', 'temperature': 300}]
        assert store.get_study(run(client, dataset, manifest_rows=rows)).samples == ['edited']

    def test_draft_manifest_rows_run_as_they_are(self, client, root, store):
        '''The fill response goes straight back in; the unlabelled extra file is left out.'''
        write_tdms(root / 'extra.tdms', ce_spectrum(), wl=WL)
        dataset = load(client, root, recursive=True)['dataset_id']
        rows = client.post(f'/api/libs/datasets/{dataset}/draft-manifest/fill',
                           json={'pattern': PATTERN}).json()['rows']
        assert len(rows) == 7
        assert len(store.get_study(run(client, dataset, manifest_rows=rows)).plan) == 6

    def test_submit_errors(self, client, dataset):
        def submit(**body):
            return client.post('/api/libs/studies', json={'dataset_id': dataset, **body})

        assert submit(dataset_id='absent', pattern=PATTERN).status_code == 404
        assert submit().status_code == 400                                  # no labels at all
        incomplete = submit(manifest_rows=[{'file': KEY, 'element': 'Ce', 'sample': 'a'}])
        assert incomplete.status_code == 400 and 'temperature' in incomplete.text
        assert submit(manifest_rows=[{'file': KEY}]).status_code == 400     # nothing labelled
        assert submit(manifest_rows=[]).status_code == 400
        assert submit(pattern=PATTERN, manifest_rows=[{'file': KEY}]).status_code == 422
        assert submit(pattern=PATTERN, recipe={'baseline': 'nope'}).status_code == 422
        assert client.get('/api/core/jobs').json()['jobs'] == []            # nothing was queued

    def test_failed_study_reports_the_reason(self, client, dataset, store):
        r = client.post('/api/libs/studies', json={'dataset_id': dataset, 'pattern': PATTERN,
                                                   'recipe': {'ref': 999}})
        last = follow(client, r.json()['job_id'])[-1]
        assert last['state'] == 'failed' and 'reference temperature' in last['error']
        assert store.list_studies() == []

    def test_cancel_mid_run(self, client, dataset, store, monkeypatch):
        entered, release = threading.Event(), threading.Event()
        method = BASELINES['snip']

        def paused(wl, y, **params):
            entered.set()
            release.wait(WAIT)
            return method.fit(wl, y, **params)

        monkeypatch.setitem(BASELINES, 'snip', dataclasses.replace(method, fit=paused))
        try:
            job = client.post('/api/libs/studies',
                              json={'dataset_id': dataset, 'pattern': PATTERN}).json()['job_id']
            assert entered.wait(WAIT)
            assert client.delete(f'/api/core/jobs/{job}').status_code == 200
        finally:
            release.set()
        assert follow(client, job)[-1]['state'] == 'cancelled'
        assert store.list_studies() == []

    def test_study_spectrum(self, client, study, store):
        url = f'/api/libs/studies/{study}/spectrum'
        result = store.get_study(study)
        header, wl, series = frame(client.get(url, params={'sample': SAMPLE}))
        assert header['series_names'] == ['300', '350', '400']
        np.testing.assert_array_equal(wl, f32(result.wl))
        np.testing.assert_array_equal(series['400'], f32(result.spectra[SAMPLE][400]))

        header, _, series = frame(client.get(url, params={'sample': SAMPLE, 'temperature': 350,
                                                          'baseline': True}))
        assert header['series_names'] == ['350', 'baseline:350', 'corrected:350']
        _, baseline = global_baseline(result.wl, result.spectra[SAMPLE][350], method='snip',
                                      **result.settings['baseline_params'])
        np.testing.assert_allclose(series['baseline:350'], f32(baseline), rtol=1e-6)

        header, _, series = frame(client.get(url, params={'sample': SAMPLE, 'thin_minmax': 50}))
        assert header['thinned'] is True and header['n_points'] <= 2 * 50 * 3
        assert series['400'].max() == np.float32(result.spectra[SAMPLE][400].max())

    def test_study_spectrum_order_and_mask(self, client, study, store):
        store.get_study(study).sample_data[SAMPLE].mask[100:103] = True
        header, _, _ = frame(client.get(f'/api/libs/studies/{study}/spectrum',
                                        params={'sample': SAMPLE, 'baseline': True}))
        assert header['series_names'] == ['300', '350', '400', 'baseline:300', 'corrected:300',
                                          'baseline:350', 'corrected:350', 'baseline:400',
                                          'corrected:400']
        assert header['saturated_ranges_nm'] == [[pytest.approx(WL[100]), pytest.approx(WL[102])]]

    def test_export_zip(self, client, study):
        r = client.get(f'/api/libs/studies/{study}/export.zip')
        assert r.status_code == 200
        assert r.headers['content-type'] == 'application/zip'
        assert r.headers['content-disposition'].startswith('attachment')
        assert '.zip' in r.headers['content-disposition']
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            assert {'plan.csv', 'areas.csv', 'R_rel.csv', 'settings.json', 'summary.txt'} <= set(z.namelist())
            assert json.loads(z.read('settings.json'))['n_lines'] == 3

    def test_missing_study_sample_or_temperature(self, client, study):
        url = f'/api/libs/studies/{study}/spectrum'
        assert client.get(url).status_code == 422
        assert client.get(url, params={'sample': 'absent'}).status_code == 404
        assert client.get(url, params={'sample': SAMPLE, 'temperature': 999}).status_code == 404
        assert client.get('/api/libs/studies/absent').status_code == 404
        assert client.get('/api/libs/studies/absent/export.zip').status_code == 404
        assert client.get('/api/libs/studies/absent/spectrum', params={'sample': 'x'}).status_code == 404

    def test_study_outlives_its_dataset_and_unloads(self, client, dataset, study):
        client.delete(f'/api/libs/datasets/{dataset}')
        assert client.get(f'/api/libs/studies/{study}').status_code == 200
        assert client.delete(f'/api/libs/studies/{study}').json() == {'id': study, 'unloaded': True}
        assert client.delete(f'/api/libs/studies/{study}').json() == {'id': study, 'unloaded': False}
        assert client.get(f'/api/libs/studies/{study}').status_code == 404


# --------------------------------------------------------------------------- #
# Conventions and the OpenAPI export
# --------------------------------------------------------------------------- #
def test_routes_are_plain_functions():
    '''An `async def` route doing CPU work would freeze every other request.'''
    endpoints = [route.endpoint for route in libs_routes.router.routes]
    assert endpoints
    assert not [e.__name__ for e in endpoints if inspect.iscoroutinefunction(e)]


def test_openapi_describes_binary_and_typed_responses():
    paths = create_app(session_token=TOKEN).openapi()['paths']
    base = '/api/libs/datasets/{dataset_id}/files/{file_key}'
    for path, method, media in ((f'{base}/spectrum', 'get', 'application/octet-stream'),
                                (f'{base}/baseline', 'post', 'application/octet-stream'),
                                ('/api/libs/studies/{study_id}/spectrum', 'get', 'application/octet-stream'),
                                ('/api/libs/studies/{study_id}/export.zip', 'get', 'application/zip')):
        assert list(paths[path][method]['responses']['200']['content']) == [media], path
    submit = paths['/api/libs/studies']['post']
    assert submit['responses']['202']['content']['application/json']['schema']['$ref'].endswith(
        'JobSubmittedResponse')


def test_export_openapi_script_is_deterministic(tmp_path):
    outputs = []
    for name in ('a.json', 'b.json'):
        out = tmp_path / name
        proc = subprocess.run([sys.executable, str(SCRIPT), str(out)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    assert outputs[0].endswith(b'\n') and b'\r' not in outputs[0]
    schema = json.loads(outputs[0])
    assert '/api/libs/studies' in schema['paths'] and 'LIBSRecipe' in schema['components']['schemas']
