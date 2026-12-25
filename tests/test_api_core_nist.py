'''FastAPI TestClient tests for Chunk 2.3: loopback security, /api/core, and /api/nist.'''

import json
import shutil
import subprocess
import sys
import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import NIST_FIXTURES
from libs_viewer.api import SESSION_TOKEN_HEADER, create_app, loopback_hosts
from libs_viewer.api.security import StrictHostMiddleware
from libs_viewer.core import JobCancelled, JobRunner, SessionStore
from libs_viewer.nist import build as nist_build

TOKEN = 'test-session-token-12345'
TEST_HOST = '127.0.0.1:8765'


def _make_client(*, db_path=None, cache_dir=None, store=None, runner=None, port=8765):
    app = create_app(
        session_token=TOKEN,
        port=port,
        store=store if store is not None else SessionStore(),
        runner=runner,
        db_path=db_path,
        cache_dir=cache_dir,
    )
    return app, TestClient(
        app,
        base_url=f'http://{TEST_HOST}',
        headers={SESSION_TOKEN_HEADER: TOKEN},
    )


# --------------------------------------------------------------------------- #
# Security: session token, strict Host header, no CORS, docs hidden
# --------------------------------------------------------------------------- #
class TestSecurity:
    def test_missing_wrong_and_query_session_token_rejected(self, nist_db):
        app = create_app(session_token=TOKEN, port=8765, store=SessionStore(), db_path=nist_db)
        with TestClient(app, base_url=f'http://{TEST_HOST}') as client:
            assert client.get('/api/core/status').status_code == 401
            assert client.get('/api/core/status', headers={SESSION_TOKEN_HEADER: 'wrong'}).status_code == 401
            # Never accepted in query string
            assert client.get(f'/api/core/status?token={TOKEN}').status_code == 401
            assert client.get(f'/api/core/status?{SESSION_TOKEN_HEADER}={TOKEN}').status_code == 401
            # Exact header passes
            r = client.get('/api/core/status', headers={SESSION_TOKEN_HEADER: TOKEN})
            assert r.status_code == 200

    def test_strict_host_header_rejects_disallowed_hosts(self, nist_db):
        app = create_app(session_token=TOKEN, port=8765, store=SessionStore(), db_path=nist_db)
        with TestClient(app, base_url=f'http://{TEST_HOST}',
                        headers={SESSION_TOKEN_HEADER: TOKEN}) as client:
            for bad_host in ('evil.example.com', '127.0.0.1:9999', 'localhost:9999', '127.0.0.1'):
                r = client.get('/api/core/status', headers={'Host': bad_host})
                assert r.status_code == 403, f'expected 403 for Host={bad_host!r}'

            for good_host in ('127.0.0.1:8765', 'localhost:8765', 'LOCALHOST:8765'):
                r = client.get('/api/core/status', headers={'Host': good_host})
                assert r.status_code == 200

    def test_no_cors_headers_on_requests_or_preflight(self, nist_db):
        _, client = _make_client(db_path=nist_db)
        with client:
            r = client.get('/api/core/status', headers={'Origin': 'https://evil.example'})
            assert r.status_code == 200
            assert 'access-control-allow-origin' not in {k.lower() for k in r.headers}

            pre = client.options(
                '/api/core/status',
                headers={
                    'Origin': 'https://evil.example',
                    'Access-Control-Request-Method': 'GET',
                },
            )
            assert 'access-control-allow-origin' not in {k.lower() for k in pre.headers}

    def test_docs_routes_disabled_by_default_but_openapi_schema_generates(self, nist_db):
        app, client = _make_client(db_path=nist_db)
        with client:
            for path in ('/docs', '/redoc', '/openapi.json'):
                assert client.get(path).status_code == 404
        schema = app.openapi()
        assert '/api/core/status' in schema['paths']
        assert '/api/nist/lines' in schema['paths']
        assert '/api/nist/build' in schema['paths']

    def test_security_helper_validation(self):
        with pytest.raises(ValueError):
            loopback_hosts(0)
        with pytest.raises(ValueError):
            loopback_hosts(70000)
        with pytest.raises(ValueError):
            loopback_hosts(True)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            StrictHostMiddleware(None, [])
        with pytest.raises(ValueError):
            StrictHostMiddleware(None, ['*'])
        with pytest.raises(ValueError):
            create_app(session_token='')


# --------------------------------------------------------------------------- #
# Core routes (/api/core/status, /api/core/jobs/...)
# --------------------------------------------------------------------------- #
class TestCoreRoutes:
    def test_core_status_reports_version_paths_and_session_stats(self, tmp_path, nist_db):
        store = SessionStore(max_datasets=4, max_studies=6, max_bytes=10_000)
        store.put_dataset(np.zeros(100, dtype=np.uint8), kind='libs', dataset_id='ds1')
        _, client = _make_client(db_path=nist_db, cache_dir=tmp_path / 'cache', store=store)
        with client:
            r = client.get('/api/core/status')
            assert r.status_code == 200
            body = r.json()
            assert body['version']
            assert body['paths']['nist_db'] == str(nist_db)
            assert body['session']['counts_by_bucket'] == {'datasets': 1, 'studies': 0}
            assert body['session']['counts_by_kind'] == {'libs': 1}
            assert body['session']['total_estimated_bytes'] == 100

    def test_job_status_404_and_410_expired(self, nist_db):
        with JobRunner(max_workers=1, max_history=1) as runner:
            j1 = runner.submit(lambda p, c: {'n': 1})
            runner.wait(j1, timeout=5.0)
            j2 = runner.submit(lambda p, c: {'n': 2})
            runner.wait(j2, timeout=5.0)

            _, client = _make_client(db_path=nist_db, runner=runner)
            with client:
                assert client.get('/api/core/jobs/does-not-exist').status_code == 404
                assert client.get(f'/api/core/jobs/{j1}').status_code == 410
                assert client.get(f'/api/core/jobs/{j1}/events').status_code == 410
                r2 = client.get(f'/api/core/jobs/{j2}')
                assert r2.status_code == 200
                data = r2.json()
                assert data['state'] == 'succeeded'
                assert data['result'] == {'n': 2}

                listing = client.get('/api/core/jobs').json()['jobs']
                assert [j['job_id'] for j in listing] == [j2]

    def test_job_events_streams_ndjson_and_cancel_stops_running_job(self, nist_db):
        with JobRunner(max_workers=2) as runner:
            _, client = _make_client(db_path=nist_db, runner=runner)
            with client:
                # 1. Streamed progress to completion
                def work(progress, cancel):
                    progress(1, 2, 'step one')
                    progress(2, 2, 'step two')
                    return {'ok': True}

                jid = runner.submit(work, kind='test.stream')
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as resp:
                    assert resp.status_code == 200
                    assert resp.headers['content-type'].startswith('application/x-ndjson')
                    frames = [json.loads(line) for line in resp.iter_lines() if line]
                assert frames
                assert frames[-1]['state'] == 'succeeded'
                assert frames[-1]['result'] == {'ok': True}

                # 2. Cooperative cancel via DELETE
                started = threading.Event()

                def slow(progress, cancel):
                    started.set()
                    cancel.wait(timeout=5.0)
                    if cancel.is_set():
                        raise JobCancelled('stopped via API')
                    return 'done'

                slow_id = runner.submit(slow, kind='test.cancel')
                assert started.wait(timeout=5.0)
                c = client.delete(f'/api/core/jobs/{slow_id}')
                assert c.status_code == 200
                final = runner.wait(slow_id, timeout=5.0)
                assert final.state == 'cancelled'


# --------------------------------------------------------------------------- #
# NIST routes (/api/nist/status, elements, lines, build)
# --------------------------------------------------------------------------- #
class TestNistRoutes:
    def test_status_and_errors_when_db_missing(self, tmp_path):
        missing = tmp_path / 'missing.sqlite'
        _, client = _make_client(db_path=missing, cache_dir=tmp_path / 'cache')
        with client:
            st = client.get('/api/nist/status')
            assert st.status_code == 200
            body = st.json()
            assert body['handbook']['exists'] is False
            assert body['asd']['exists'] is False

            assert client.get('/api/nist/elements').status_code == 503
            assert client.get('/api/nist/atomic-data').status_code == 503
            assert client.get('/api/nist/lines', params={'element': 'Ce'}).status_code == 503

    def test_status_elements_and_lines_against_offline_fixture(self, nist_db):
        _, client = _make_client(db_path=nist_db)
        with client:
            st = client.get('/api/nist/status').json()
            assert st['handbook']['exists'] is True
            assert st['handbook']['elements'] == 2
            assert st['handbook']['rows']['strong_lines'] > 0
            assert st['asd']['exists'] is False

            els = client.get('/api/nist/elements').json()['elements']
            assert els == ['Ce', 'Gd']

            # Table 1 atomic_data (all elements and single-element filter)
            ad_all = client.get('/api/nist/atomic-data')
            assert ad_all.status_code == 200
            ad_payload = ad_all.json()
            assert {row['element'] for row in ad_payload['records']} == {'Ce', 'Gd'}
            json.dumps(ad_payload, allow_nan=False)

            ad_ce = client.get('/api/nist/atomic-data', params={'element': 'Ce'})
            assert ad_ce.status_code == 200
            ce_recs = ad_ce.json()['records']
            assert len(ce_recs) >= 2
            assert all(row['element'] == 'Ce' for row in ce_recs)
            assert any(row['atomic_number'] == 58 and row['atomic_weight'] for row in ce_recs)

            ad_missing = client.get('/api/nist/atomic-data', params={'element': 'Xx'})
            assert ad_missing.status_code == 200
            assert ad_missing.json()['records'] == []

            r = client.get('/api/nist/lines', params={'element': 'Ce', 'wl_min': 390, 'wl_max': 430})
            assert r.status_code == 200
            payload = r.json()
            assert payload['element'] == 'Ce'
            assert payload['source'] == 'handbook'
            assert len(payload['lines']) > 0
            assert all(390.0 <= row['wavelength_nm'] <= 430.0 for row in payload['lines'])
            json.dumps(payload, allow_nan=False)

            # Single ion stage filter
            r_ii = client.get('/api/nist/lines', params={'element': 'Ce', 'species': ['II']})
            assert r_ii.status_code == 200
            assert all(row['species'] == 'Ce II' for row in r_ii.json()['lines'])

            # Validation & future ASD placeholder
            assert client.get('/api/nist/lines', params={'element': 'Ce', 'source': 'asd'}).status_code == 501
            assert client.get('/api/nist/lines', params={'element': 'Ce', 'wl_min': 500, 'wl_max': 400}).status_code == 400

    def test_build_offline_from_cached_fixtures_and_stream_progress(self, tmp_path, monkeypatch):
        db_file = tmp_path / 'nist_handbook.sqlite'
        cache_dir = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache_dir)

        def no_network(self, url):
            raise AssertionError(f'unexpected network fetch: {url}')

        monkeypatch.setattr(nist_build.PoliteNISTFetcher, '_fetch', no_network)

        _, client = _make_client(db_path=db_file, cache_dir=cache_dir)
        with client:
            resp = client.post('/api/nist/build', json={'elements': ['Ce', 'Gd'], 'use_cache': True})
            assert resp.status_code == 202
            job_id = resp.json()['job_id']

            with client.stream('GET', f'/api/core/jobs/{job_id}/events') as stream:
                assert stream.status_code == 200
                frames = [json.loads(line) for line in stream.iter_lines() if line]

            assert frames[-1]['state'] == 'succeeded'
            assert frames[-1]['done'] == 2 and frames[-1]['total'] == 2
            assert frames[-1]['result']['exists'] is True
            assert frames[-1]['result']['elements'] == 2

            # Newly built DB is immediately queryable
            assert client.get('/api/nist/elements').json()['elements'] == ['Ce', 'Gd']

    def test_build_can_be_cancelled_mid_run(self, tmp_path, monkeypatch):
        db_file = tmp_path / 'nist_cancel.sqlite'
        cache_dir = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache_dir)

        entered_first = threading.Event()
        release_first = threading.Event()
        orig_get = nist_build.PoliteNISTFetcher.get

        def paused_get(self, url):
            if 'ceriumtable1_a.htm' in url:
                entered_first.set()
                release_first.wait(timeout=5.0)
            return orig_get(self, url)

        def no_network(self, url):
            raise AssertionError(f'unexpected network fetch: {url}')

        monkeypatch.setattr(nist_build.PoliteNISTFetcher, '_fetch', no_network)
        monkeypatch.setattr(nist_build.PoliteNISTFetcher, 'get', paused_get)

        with JobRunner(max_workers=1) as runner:
            _, client = _make_client(db_path=db_file, cache_dir=cache_dir, runner=runner)
            with client:
                r = client.post('/api/nist/build', json={'elements': ['Ce', 'Gd']})
                assert r.status_code == 202
                job_id = r.json()['job_id']
                assert entered_first.wait(timeout=5.0)
                assert client.delete(f'/api/core/jobs/{job_id}').status_code == 200
                release_first.set()
                final = runner.wait(job_id, timeout=5.0)
                assert final.state == 'cancelled'

    def test_build_validation_and_asd_501(self, tmp_path):
        _, client = _make_client(db_path=tmp_path / 'x.sqlite', cache_dir=tmp_path / 'c')
        with client:
            assert client.post('/api/nist/build', json={'source': 'asd'}).status_code == 501
            assert client.post('/api/nist/build', json={'elements': []}).status_code == 400
            assert client.post('/api/nist/build', json={'elements': ['NotAnElement']}).status_code == 400
            assert client.post('/api/nist/build', json={'unexpected_field': 1}).status_code == 422


# --------------------------------------------------------------------------- #
# Architecture boundary (CLAUDE.md rule)
# --------------------------------------------------------------------------- #
def test_non_api_packages_do_not_import_fastapi():
    code = (
        "import sys, libs_viewer, libs_viewer.core, libs_viewer.nist, libs_viewer.libs\n"
        "bad = {'fastapi', 'uvicorn', 'starlette'} & set(sys.modules)\n"
        "assert not bad, bad\n"
    )
    proc = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
