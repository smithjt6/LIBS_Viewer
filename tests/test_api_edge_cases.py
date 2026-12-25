"""Edge cases for the local API (Chunk 2.3) that test_api_core_nist.py does not cover.

Most of these started life as xfail(strict=True) tests documenting gaps found in review
(non-ASCII token -> 500, double NIST builds, non-JSON job results, corrupt database -> 500,
build_database(elements=[]) building everything). They are regular tests now.
"""

import asyncio
import json
import re
import shutil
import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import NIST_FIXTURES
from libs_viewer.api import SESSION_TOKEN_HEADER, create_app, generate_session_token
from libs_viewer.api.security import StrictHostMiddleware
from libs_viewer.core import JobCancelled, JobRunner, SessionStore
from libs_viewer.nist import build as nist_build

TOKEN = 'edge-case-token'
HOST = '127.0.0.1:8765'


def _client(*, db_path=None, cache_dir=None, runner=None, store=None, token_header=True,
            raise_server_exceptions=False, **app_kwargs):
    """TestClient that returns 500s as responses instead of raising (so we can assert on them)."""
    app = create_app(session_token=TOKEN, port=8765, store=store or SessionStore(),
                     runner=runner, db_path=db_path, cache_dir=cache_dir, **app_kwargs)
    headers = {SESSION_TOKEN_HEADER: TOKEN} if token_header else {}
    return app, TestClient(app, base_url=f'http://{HOST}', headers=headers,
                           raise_server_exceptions=raise_server_exceptions)


def _no_network(monkeypatch):
    def boom(self, url):
        raise AssertionError(f'unexpected network fetch: {url}')

    monkeypatch.setattr(nist_build.PoliteNISTFetcher, '_fetch', boom)


def _ndjson(response) -> list[dict]:
    return [json.loads(line) for line in response.iter_lines() if line]


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
class TestSecurityEdges:
    def test_every_api_route_requires_the_token(self, tmp_path):
        """Sweep all registered /api routes, so a route added later can't skip the guard."""
        app, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        checked = 0
        with client:
            # openapi() lists every route (FastAPI's app.routes wraps included routers privately)
            for path, methods in app.openapi()['paths'].items():
                url = re.sub(r'\{[^}]+\}', 'x', path)
                for method in methods:
                    r = client.request(method.upper(), url, params={'element': 'Ce'}, json={})
                    assert r.status_code == 401, f'{method.upper()} {url} reachable without a token'
                    checked += 1
        assert checked >= 8

    def test_schema_declares_the_token_on_every_route(self, tmp_path):
        """/docs needs the security scheme for its Authorize button to send the header."""
        app, _ = _client(db_path=tmp_path / 'x.sqlite')
        schema = app.openapi()
        scheme = schema['components']['securitySchemes']['SessionToken']
        assert (scheme['type'], scheme['in'], scheme['name']) == ('apiKey', 'header', SESSION_TOKEN_HEADER)
        for path, methods in schema['paths'].items():
            for method, operation in methods.items():
                assert operation['security'] == [{'SessionToken': []}], f'{method.upper()} {path}'

    def test_non_api_routes_do_not_exist(self, tmp_path):
        app, client = _client(db_path=tmp_path / 'x.sqlite')
        with client:
            assert client.get('/').status_code == 404
            assert client.get('/api').status_code == 404
        assert all(path.startswith('/api/') for path in app.openapi()['paths'])

    def test_auth_runs_before_body_validation(self, tmp_path):
        """An unauthenticated caller must not learn the request schema from 422 details."""
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            r = client.post('/api/nist/build', json={'unexpected': 1})
            assert r.status_code == 401
            assert 'unexpected' not in r.text

    def test_host_check_runs_before_token_check(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            r = client.get('/api/core/status', headers={'Host': 'evil.example'})
            assert r.status_code == 403            # not 401: the Host is refused first

    @pytest.mark.parametrize('bad_host', [
        'localhost.:8765',       # trailing dot is a different name
        '127.0.0.1:08765',       # not the exact port string
        '[::1]:8765',            # IPv6 loopback is not allowed
        '127.0.0.1:8765 ',       # (whitespace is stripped by HTTP stacks; still must match)
        ' evil.com',
        '127.0.0.1:8765.evil.com',
        '127.0.0.1:8765@evil.com',
        'localhost:8765:1',
        '',
    ])
    def test_host_header_variants_are_rejected_or_normalised(self, tmp_path, bad_host):
        _, client = _client(db_path=tmp_path / 'x.sqlite')
        with client:
            r = client.get('/api/core/status', headers={'Host': bad_host})
            if bad_host.strip() == '127.0.0.1:8765':
                assert r.status_code == 200          # surrounding whitespace is not significant
            else:
                assert r.status_code == 403

    def test_http_403_body_is_json_with_correct_length(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite')
        with client:
            r = client.get('/api/core/status', headers={'Host': 'evil.example'})
            assert r.json() == {'detail': 'Invalid Host header'}
            assert int(r.headers['content-length']) == len(r.content)

    def test_token_is_not_reflected_in_error_responses(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            r = client.get('/api/core/status', headers={SESSION_TOKEN_HEADER: 'guess-123'})
            assert r.status_code == 401
            assert TOKEN not in r.text and 'guess-123' not in r.text

    def test_empty_token_header_is_rejected(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            assert client.get('/api/core/status',
                              headers={SESSION_TOKEN_HEADER: ''}).status_code == 401

    def test_token_prefix_and_suffix_variants_are_rejected(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            for bad in (TOKEN[:-1], TOKEN + 'x', TOKEN.upper(), f' {TOKEN}x'):
                r = client.get('/api/core/status', headers={SESSION_TOKEN_HEADER: bad})
                assert r.status_code == 401, bad

    def test_non_ascii_token_is_a_401_not_a_500(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            r = client.get('/api/core/status',
                           headers={SESSION_TOKEN_HEADER: 'caf\u00e9'.encode('latin-1')})
            assert r.status_code == 401

    def test_options_preflight_is_not_answered_with_cors(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', token_header=False)
        with client:
            r = client.options('/api/nist/build', headers={
                'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'POST',
                'Access-Control-Request-Headers': 'x-session-token'})
            assert r.status_code in (401, 405)
            assert not any(k.lower().startswith('access-control') for k in r.headers)

    def test_generated_tokens_are_long_and_unique(self):
        tokens = {generate_session_token() for _ in range(50)}
        assert len(tokens) == 50
        assert all(len(t) >= 32 for t in tokens)
        assert create_app().state.session_token != create_app().state.session_token


class TestHostMiddlewareUnit:
    @staticmethod
    def _run(headers, scope_type='http'):
        sent, reached = [], []

        async def app(scope, receive, send):
            reached.append(scope['type'])

        mw = StrictHostMiddleware(app, ['127.0.0.1:8765', 'LocalHost:8765'])

        async def receive():
            return {}

        async def send(message):
            sent.append(message)

        scope = {'type': scope_type, 'headers': headers}
        asyncio.run(mw(scope, receive, send))
        return sent, reached

    def test_allowed_hosts_are_case_insensitive_and_pass_through(self):
        for host in (b'127.0.0.1:8765', b'LOCALHOST:8765', b'localhost:8765'):
            sent, reached = self._run([(b'host', host)])
            assert reached == ['http'] and sent == []

    def test_missing_host_header_is_rejected(self):
        sent, reached = self._run([])
        assert reached == [] and sent[0]['status'] == 403

    def test_header_name_matching_is_case_insensitive(self):
        sent, reached = self._run([(b'Host', b'127.0.0.1:8765')])
        assert reached == ['http']

    def test_websocket_with_bad_host_is_closed_not_accepted(self):
        sent, reached = self._run([(b'host', b'evil.example')], scope_type='websocket')
        assert reached == [] and sent == [{'type': 'websocket.close', 'code': 1008}]

    def test_lifespan_scope_is_never_filtered(self):
        sent, reached = self._run([], scope_type='lifespan')
        assert reached == ['lifespan'] and sent == []

    def test_allowed_hosts_with_blank_entries_are_dropped(self):
        with pytest.raises(ValueError):
            StrictHostMiddleware(None, ['', '  '])


# --------------------------------------------------------------------------- #
# create_app wiring
# --------------------------------------------------------------------------- #
class TestCreateApp:
    def test_default_port_8000_hosts_when_nothing_is_given(self):
        assert create_app(session_token='t').state.allowed_hosts == {
            '127.0.0.1:8000', 'localhost:8000'}

    def test_allowed_hosts_overrides_port(self):
        app = create_app(session_token='t', port=9, allowed_hosts=['127.0.0.1:1234'])
        assert app.state.allowed_hosts == {'127.0.0.1:1234'}

    def test_expose_docs_serves_docs_but_still_behind_the_host_guard(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', expose_docs=True)
        with client:
            assert client.get('/openapi.json').status_code == 200
            assert client.get('/openapi.json', headers={'Host': 'evil.example'}).status_code == 403

    def test_apps_do_not_share_state(self, tmp_path):
        store_a, store_b = SessionStore(), SessionStore()
        store_b.put_dataset(np.zeros(5, dtype=np.uint8))
        _, a = _client(db_path=tmp_path / 'x.sqlite', store=store_a)
        _, b = _client(db_path=tmp_path / 'x.sqlite', store=store_b)
        with a, b:
            ca = a.get('/api/core/status').json()['session']['counts_by_bucket']
            cb = b.get('/api/core/status').json()['session']['counts_by_bucket']
            assert ca == {'datasets': 0, 'studies': 0} and cb == {'datasets': 1, 'studies': 0}

    def test_lifespan_shuts_down_an_owned_runner_but_not_an_injected_one(self):
        app = create_app(session_token='t', port=8765)       # owns its runner
        with TestClient(app, base_url=f'http://{HOST}'):
            pass
        with pytest.raises(RuntimeError):
            app.state.runner.submit(lambda p, c: 1)

        with JobRunner(1) as mine:
            app2 = create_app(session_token='t', port=8765, runner=mine)
            with TestClient(app2, base_url=f'http://{HOST}'):
                pass
            mine.submit(lambda p, c: 1)                       # still usable

    def test_default_paths_follow_the_data_dir_override(self, tmp_path, monkeypatch):
        monkeypatch.setenv('LIBS_VIEWER_DATA', str(tmp_path / 'userdata'))
        _, client = _client()
        with client:
            body = client.get('/api/core/status').json()
            assert str(tmp_path / 'userdata') in body['paths']['data_dir']
            assert body['paths']['nist_db'].startswith(str(tmp_path / 'userdata'))


# --------------------------------------------------------------------------- #
# /api/core jobs
# --------------------------------------------------------------------------- #
class TestJobRoutes:
    def test_failed_job_reports_error_and_no_result(self, tmp_path):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: 1 / 0)
                runner.wait(jid, timeout=5.0)
                body = client.get(f'/api/core/jobs/{jid}').json()
                assert body['state'] == 'failed'
                assert body['error'] == 'ZeroDivisionError: division by zero'
                assert body['result'] is None

    def test_listing_never_includes_results(self, tmp_path):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: {'big': list(range(1000))})
                runner.wait(jid, timeout=5.0)
                (job,) = client.get('/api/core/jobs').json()['jobs']
                assert job['state'] == 'succeeded' and job['result'] is None

    def test_delete_on_a_finished_job_is_a_harmless_200(self, tmp_path):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: 1)
                runner.wait(jid, timeout=5.0)
                r = client.delete(f'/api/core/jobs/{jid}')
                assert r.status_code == 200 and r.json()['state'] == 'succeeded'

    def test_delete_a_queued_job_cancels_it_before_it_runs(self, tmp_path):
        gate, started, ran = threading.Event(), threading.Event(), threading.Event()
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                def blocker(p, c):
                    started.set()
                    gate.wait(5.0)

                runner.submit(blocker)
                assert started.wait(5.0)
                queued = runner.submit(lambda p, c: ran.set())
                r = client.delete(f'/api/core/jobs/{queued}')
                assert r.status_code == 200 and r.json()['state'] == 'cancelled'
                gate.set()
                assert not ran.is_set()

    def test_unknown_methods_on_job_routes(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite')
        with client:
            assert client.post('/api/core/jobs/x').status_code == 405
            assert client.put('/api/core/jobs/x').status_code == 405

    def test_stream_of_a_finished_job_is_one_frame(self, tmp_path):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: {'ok': 1})
                runner.wait(jid, timeout=5.0)
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as s:
                    frames = _ndjson(s)
                assert [f['state'] for f in frames] == ['succeeded']
                assert frames[0]['result'] == {'ok': 1}

    def test_stream_ends_with_the_failed_frame(self, tmp_path):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: 1 / 0)
                runner.wait(jid, timeout=5.0)
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as s:
                    frames = _ndjson(s)
                assert frames[-1]['state'] == 'failed' and frames[-1]['error']

    def test_stream_delivers_intermediate_progress_in_order(self, tmp_path):
        gate = threading.Event()
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                def work(progress, cancel):
                    progress(1, 3, 'one')
                    gate.wait(5.0)
                    progress(2, 3, 'two')
                    return 'done'

                jid = runner.submit(work)
                threading.Timer(0.3, gate.set).start()
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as s:
                    frames = _ndjson(s)
                seqs = [f['seq'] for f in frames]
                assert seqs == sorted(set(seqs))                    # strictly increasing
                assert frames[-1]['state'] == 'succeeded'
                # updates are coalesced (a waiter gets the latest state), so only require
                # that at least one intermediate frame arrives before the terminal one
                assert len(frames) >= 2 and 'one' in {f['message'] for f in frames}

    def test_stream_of_a_cancelled_job_ends_cancelled(self, tmp_path):
        started = threading.Event()
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                def slow(progress, cancel):
                    started.set()
                    cancel.wait(5.0)
                    raise JobCancelled('stop')

                jid = runner.submit(slow)
                assert started.wait(5.0)
                threading.Timer(0.2, lambda: runner.cancel(jid)).start()
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as s:
                    frames = _ndjson(s)
                assert frames[-1]['state'] == 'cancelled'

    @pytest.mark.parametrize('value', [np.arange(3), object(), {'x': float('nan')}])
    def test_unserialisable_job_result_still_reports_succeeded(self, tmp_path, value):
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'x.sqlite', runner=runner)
            with client:
                jid = runner.submit(lambda p, c: value)
                runner.wait(jid, timeout=5.0)
                r = client.get(f'/api/core/jobs/{jid}')
                assert r.status_code == 200 and r.json()['state'] == 'succeeded'
                assert r.json()['result'] is None
                assert 'not JSON-serialisable' in r.json()['result_error']
                with client.stream('GET', f'/api/core/jobs/{jid}/events') as s:
                    frames = _ndjson(s)
                assert frames and frames[-1]['state'] == 'succeeded'


# --------------------------------------------------------------------------- #
# /api/nist
# --------------------------------------------------------------------------- #
class TestNistRouteEdges:
    def test_lines_are_sorted_strongest_first_and_inside_the_window(self, nist_db):
        _, client = _client(db_path=nist_db)
        with client:
            lines = client.get('/api/nist/lines', params={
                'element': 'Ce', 'wl_min': 380, 'wl_max': 440}).json()['lines']
            intens = [row['intensity'] for row in lines if row['intensity'] is not None]
            assert intens == sorted(intens, reverse=True)
            assert all(380 <= row['wavelength_nm'] <= 440 for row in lines)

    def test_lines_window_with_equal_bounds_is_allowed(self, nist_db):
        _, client = _client(db_path=nist_db)
        with client:
            r = client.get('/api/nist/lines', params={'element': 'Ce', 'wl_min': 400, 'wl_max': 400})
            assert r.status_code == 200

    @pytest.mark.parametrize('params', [
        {'element': 'Xx'},                         # not an element
        {'element': 'ce'},                         # wrong case
        {'element': 'Ce', 'species': ['III']},     # not an ion stage
        {'element': "Ce' OR '1'='1"},              # injection attempt is just a name
        {'element': 'Ce"; DROP TABLE strong_lines; --'},
    ])
    def test_unknown_element_or_species_returns_an_empty_list(self, nist_db, params):
        """Documents current behaviour: no 404/400 for names that match nothing."""
        _, client = _client(db_path=nist_db)
        with client:
            r = client.get('/api/nist/lines', params=params)
            assert r.status_code == 200 and r.json()['lines'] == []
            # and the table is still there afterwards
            assert client.get('/api/nist/lines', params={'element': 'Ce'}).json()['lines']

    def test_bad_query_types_are_422(self, nist_db):
        _, client = _client(db_path=nist_db)
        with client:
            assert client.get('/api/nist/lines', params={'element': 'Ce', 'wl_min': 'abc'}).status_code == 422
            assert client.get('/api/nist/lines').status_code == 422
            assert client.get('/api/nist/lines', params={'element': ''}).status_code == 422

    def test_asd_status_reports_an_existing_file(self, nist_db):
        asd = nist_db.parent / 'nist_asd.sqlite'
        asd.write_bytes(b'x' * 10)
        try:
            _, client = _client(db_path=nist_db)
            with client:
                body = client.get('/api/nist/status').json()
                assert body['asd']['exists'] is True and body['asd']['size_bytes'] == 10
        finally:
            asd.unlink()

    @pytest.mark.parametrize('content', [b'', b'not a database at all'])
    def test_status_survives_a_corrupt_or_empty_database_file(self, tmp_path, content):
        bad = tmp_path / 'bad.sqlite'
        bad.write_bytes(content)
        _, client = _client(db_path=bad)
        with client:
            assert client.get('/api/nist/status').status_code == 200

    def test_build_request_validation(self, tmp_path):
        _, client = _client(db_path=tmp_path / 'x.sqlite', cache_dir=tmp_path / 'c')
        with client:
            assert client.post('/api/nist/build', json={'source': 'zzz'}).status_code == 422
            assert client.post('/api/nist/build', json={'elements': 'Ce'}).status_code == 422
            assert client.post('/api/nist/build', json={'force_refresh': 'maybe'}).status_code == 422
            assert client.post('/api/nist/build', json={'elements': ['ce']}).status_code == 400
            assert client.post('/api/nist/build', json={'elements': [None]}).status_code == 422
            assert client.post('/api/nist/build', content=b'not json',
                               headers={'content-type': 'application/json'}).status_code == 422

    def test_build_response_shape(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        _no_network(monkeypatch)
        with JobRunner(1) as runner:
            _, client = _client(db_path=tmp_path / 'n.sqlite', cache_dir=cache, runner=runner)
            with client:
                r = client.post('/api/nist/build', json={'elements': ['Ce']})
                assert r.status_code == 202
                body = r.json()
                assert set(body) == {'job_id', 'kind', 'state'} and body['kind'] == 'nist.build'
                final = runner.wait(body['job_id'], timeout=10.0)
                assert final.state == 'succeeded'
                result = client.get(f"/api/core/jobs/{body['job_id']}").json()['result']
                assert set(result) <= {'path', 'exists', 'size_bytes', 'elements', 'rows'}   # light

    def test_failed_build_reports_the_error_and_releases_the_database_file(self, tmp_path, monkeypatch):
        """A build that blows up must still close its SQLite handle (Windows can't delete
        a file that is still open)."""
        db_file = tmp_path / 'n.sqlite'
        _no_network(monkeypatch)                      # empty cache + no network -> the fetch raises
        with JobRunner(1) as runner:
            _, client = _client(db_path=db_file, cache_dir=tmp_path / 'emptycache', runner=runner)
            with client:
                jid = client.post('/api/nist/build', json={'elements': ['Ce']}).json()['job_id']
                info = runner.wait(jid, timeout=10.0)
                assert info.state == 'failed' and 'unexpected network fetch' in info.error
        db_file.unlink()                              # raises PermissionError on Windows if leaked

    def test_second_build_while_one_is_running_is_rejected(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        _no_network(monkeypatch)
        entered, release = threading.Event(), threading.Event()
        orig_get = nist_build.PoliteNISTFetcher.get

        def paused(self, url):
            entered.set()
            release.wait(5.0)
            return orig_get(self, url)

        monkeypatch.setattr(nist_build.PoliteNISTFetcher, 'get', paused)
        with JobRunner(2) as runner:
            _, client = _client(db_path=tmp_path / 'n.sqlite', cache_dir=cache, runner=runner)
            with client:
                first = client.post('/api/nist/build', json={'elements': ['Ce']})
                assert first.status_code == 202 and entered.wait(5.0)
                try:
                    second = client.post('/api/nist/build', json={'elements': ['Ce']})
                    assert second.status_code == 409
                finally:
                    release.set()


class TestErrorMapping:
    """There are no blanket KeyError/ValueError handlers: unexpected ones must be 500s."""

    def test_unexpected_keyerror_in_a_route_is_a_500_not_a_404(self, nist_db, monkeypatch):
        from libs_viewer.nist import query

        def boom(*a, **k):
            raise KeyError('internal bug')

        monkeypatch.setattr(query, 'elements', boom)
        _, client = _client(db_path=nist_db)
        with client:
            assert client.get('/api/nist/elements').status_code == 500

    def test_unexpected_valueerror_in_a_route_is_a_500_not_a_400(self, nist_db, monkeypatch):
        from libs_viewer.nist import query

        def boom(*a, **k):
            raise ValueError('internal bug')

        monkeypatch.setattr(query, 'strong_lines', boom)
        _, client = _client(db_path=nist_db)
        with client:
            assert client.get('/api/nist/lines', params={'element': 'Ce'}).status_code == 500

    def test_expected_errors_keep_their_status_codes(self, nist_db):
        with JobRunner(1) as runner:
            _, client = _client(db_path=nist_db, runner=runner)
            with client:
                assert client.get('/api/core/jobs/nope').status_code == 404
                assert client.delete('/api/core/jobs/nope').status_code == 404
                assert client.get('/api/core/jobs/nope/events').status_code == 404
                assert client.get('/api/nist/lines', params={
                    'element': 'Ce', 'wl_min': 9, 'wl_max': 1}).status_code == 400
                assert client.post('/api/nist/build', json={'elements': []}).status_code == 400

    @pytest.mark.parametrize('content', [b'', b'not a database at all'])
    def test_unreadable_database_is_503_for_queries(self, tmp_path, content):
        bad = tmp_path / 'bad.sqlite'
        bad.write_bytes(content)
        _, client = _client(db_path=bad)
        with client:
            assert client.get('/api/nist/elements').status_code == 503
            assert client.get('/api/nist/lines', params={'element': 'Ce'}).status_code == 503
            body = client.get('/api/nist/status').json()
            assert body['handbook']['exists'] is True and body['handbook']['error']
            assert body['handbook']['elements'] is None


class TestDatabaseInfoAndCli:
    def test_database_info_reports_error_instead_of_raising(self, tmp_path):
        from libs_viewer.nist import query

        bad = tmp_path / 'bad.sqlite'
        bad.write_bytes(b'garbage')
        info = query.database_info(bad)
        assert info['exists'] is True and info['size_bytes'] == 7 and 'error' in info
        assert 'elements' not in info and 'rows' not in info

    def test_cli_status_handles_an_unreadable_database(self, tmp_path, capsys):
        from libs_viewer import cli

        bad = tmp_path / 'bad.sqlite'
        bad.write_bytes(b'garbage')
        assert cli.main(['nist', 'status', '--db', str(bad)]) == 1
        assert 'unreadable' in capsys.readouterr().out

    def test_cli_elements_flag_without_symbols_means_all(self, monkeypatch):
        import argparse

        seen = {}
        monkeypatch.setattr(nist_build, 'build_database', lambda **kw: seen.update(kw))
        base = dict(db=None, force=False, cache_dir=None, no_cache=False)
        nist_build.run(argparse.Namespace(elements=[], **base))
        assert seen['elements'] is None                 # `--elements` alone -> all, as before
        nist_build.run(argparse.Namespace(elements=['Ce'], **base))
        assert seen['elements'] == ['Ce']


class TestBuildLock:
    def test_a_new_build_is_allowed_once_the_previous_one_finished(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        _no_network(monkeypatch)
        with JobRunner(2) as runner:
            _, client = _client(db_path=tmp_path / 'n.sqlite', cache_dir=cache, runner=runner)
            with client:
                first = client.post('/api/nist/build', json={'elements': ['Ce']})
                assert first.status_code == 202
                runner.wait(first.json()['job_id'], timeout=10.0)
                again = client.post('/api/nist/build', json={'elements': ['Gd']})
                assert again.status_code == 202

    def test_simultaneous_posts_start_exactly_one_build(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        _no_network(monkeypatch)
        release = threading.Event()
        orig_get = nist_build.PoliteNISTFetcher.get

        def paused(self, url):
            release.wait(5.0)
            return orig_get(self, url)

        monkeypatch.setattr(nist_build.PoliteNISTFetcher, 'get', paused)
        codes: list[int] = []
        with JobRunner(4) as runner:
            _, client = _client(db_path=tmp_path / 'n.sqlite', cache_dir=cache, runner=runner)
            with client:
                def post():
                    codes.append(client.post('/api/nist/build', json={'elements': ['Ce']}).status_code)

                threads = [threading.Thread(target=post) for _ in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(10.0)
                release.set()
        assert sorted(codes) == [202, 409, 409, 409, 409, 409]


# --------------------------------------------------------------------------- #
# nist.build.build_database: progress + cancellation
# --------------------------------------------------------------------------- #
class TestBuildDatabaseCancellation:
    @pytest.fixture
    def cache(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        _no_network(monkeypatch)
        return cache

    def test_preset_cancel_raises_before_touching_the_database(self, tmp_path, cache):
        db = tmp_path / 'n.sqlite'
        ev = threading.Event()
        ev.set()
        with pytest.raises(JobCancelled):
            nist_build.build_database(db_path=db, elements=['Ce'], cache_dir=cache, cancel_event=ev)
        assert not db.exists()

    def test_cancel_between_elements_keeps_finished_elements_and_closes_the_db(self, tmp_path, cache):
        from libs_viewer.nist import query

        db = tmp_path / 'n.sqlite'
        ev = threading.Event()
        calls = []

        def progress(done, total, message):
            calls.append((done, total, message))
            if done == 0:                       # during element 1: element 2's check will see it
                ev.set()

        with pytest.raises(JobCancelled):
            nist_build.build_database(db_path=db, elements=['Ce', 'Gd'], cache_dir=cache,
                                      progress=progress, cancel_event=ev)
        assert query.elements(db) == ['Ce']      # Ce committed, Gd never started
        db.unlink()                              # no leaked handle

    def test_progress_reports_every_element_then_done(self, tmp_path, cache):
        calls = []
        nist_build.build_database(db_path=tmp_path / 'n.sqlite', elements=['Ce', 'Gd'],
                                  cache_dir=cache, progress=lambda d, t, m: calls.append((d, t, m)))
        assert [(d, t) for d, t, _ in calls] == [(0, 2), (1, 2), (2, 2)]
        assert calls[-1][2] == 'Done'

    def test_already_built_elements_are_skipped_but_still_reported(self, tmp_path, cache):
        db = tmp_path / 'n.sqlite'
        nist_build.build_database(db_path=db, elements=['Ce'], cache_dir=cache)
        calls = []
        nist_build.build_database(db_path=db, elements=['Ce'], cache_dir=cache,
                                  progress=lambda d, t, m: calls.append(m))
        assert any('already in DB' in m for m in calls) and calls[-1] == 'Done'

    def test_unknown_symbol_is_skipped_with_progress(self, tmp_path, cache):
        calls = []
        nist_build.build_database(db_path=tmp_path / 'n.sqlite', elements=['Zz', 'Ce'],
                                  cache_dir=cache, progress=lambda d, t, m: calls.append(m))
        assert any('unknown element Zz' in m for m in calls)

    def test_exception_mid_build_closes_the_database(self, tmp_path, cache):
        db = tmp_path / 'n.sqlite'

        def explode(done, total, message):
            raise RuntimeError('progress sink failed')

        with pytest.raises(RuntimeError):
            nist_build.build_database(db_path=db, elements=['Ce'], cache_dir=cache, progress=explode)
        db.unlink()

    def test_empty_element_list_builds_nothing(self, tmp_path, cache):
        calls = []
        nist_build.build_database(db_path=tmp_path / 'n.sqlite', elements=[], cache_dir=cache,
                                  progress=lambda d, t, m: calls.append((d, t)))
        assert calls and calls[-1][1] == 0
