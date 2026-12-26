'''Tests for Chunk 3.4: serving bundled frontend assets from FastAPI, desktop launcher & bridge.'''

from __future__ import annotations

import http.server
import subprocess
import sys
import threading
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from libs_viewer.api import SESSION_TOKEN_HEADER, create_app
from libs_viewer.core import SessionStore

TOKEN = 'desktop-test-token'
HOST = '127.0.0.1:8765'


def _make_fake_dist(tmp_path):
    dist = tmp_path / 'dist'
    assets = dist / 'assets'
    assets.mkdir(parents=True)
    (dist / 'index.html').write_text('<!doctype html><div id="root"></div>', encoding='utf-8')
    (assets / 'app.js').write_text('console.log("ok");', encoding='utf-8')
    (dist / 'favicon.ico').write_bytes(b'ico')
    return dist


class TestBundledStaticFrontend:
    def test_serves_index_and_assets_while_keeping_api_auth_and_host_guard(self, tmp_path, nist_db):
        dist = _make_fake_dist(tmp_path)
        app = create_app(
            session_token=TOKEN,
            port=8765,
            store=SessionStore(),
            db_path=nist_db,
            static_dir=dist,
        )
        with TestClient(app, base_url=f'http://{HOST}') as client:
            # Index & assets load without X-Session-Token (normal browser asset requests),
            # and the HTML never leaks the session token.
            r = client.get('/')
            assert r.status_code == 200
            assert '<div id="root"></div>' in r.text
            assert TOKEN not in r.text

            js = client.get('/assets/app.js')
            assert js.status_code == 200
            assert 'console.log("ok")' in js.text

            ico = client.get('/favicon.ico')
            assert ico.status_code == 200
            assert ico.content == b'ico'

            # Strict Host guard still blocks foreign Host headers on static files too.
            assert client.get('/', headers={'Host': 'evil.example.com'}).status_code == 403

            # /api/* still requires X-Session-Token and unknown /api/* stays 404.
            assert client.get('/api/core/status').status_code == 401
            assert client.get('/api/core/status', headers={SESSION_TOKEN_HEADER: TOKEN}).status_code == 200
            assert client.get('/api/nope', headers={SESSION_TOKEN_HEADER: TOKEN}).status_code == 404
            assert client.get('/does-not-exist.txt').status_code == 404

    def test_missing_static_dir_raises_clear_error(self, tmp_path):
        with pytest.raises(FileNotFoundError, match='build_frontend.py'):
            create_app(session_token=TOKEN, port=8765, static_dir=tmp_path / 'empty')

    def test_non_app_packages_do_not_import_webview(self):
        code = (
            "import sys, libs_viewer, libs_viewer.core, libs_viewer.nist, libs_viewer.libs, libs_viewer.api\n"
            "assert 'webview' not in sys.modules\n"
        )
        proc = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr


class TestDesktopLauncher:
    def test_find_free_port_returns_valid_ephemeral_port(self):
        from libs_viewer.app.launcher import find_free_port

        port = find_free_port()
        assert isinstance(port, int)
        assert 1024 <= port <= 65535

    def test_resolve_static_dir_prefers_explicit_override_and_meipass(self, tmp_path, monkeypatch):
        from libs_viewer.app.launcher import resolve_static_dir

        custom = tmp_path / 'custom'
        custom.mkdir()
        assert resolve_static_dir(custom) == custom.resolve()

        frozen_root = tmp_path / 'meipass'
        frozen_static = frozen_root / 'libs_viewer' / 'app' / 'static'
        frozen_static.mkdir(parents=True)
        (frozen_static / 'index.html').write_text('<html></html>', encoding='utf-8')
        monkeypatch.setattr(sys, '_MEIPASS', str(frozen_root), raising=False)
        assert resolve_static_dir() == frozen_static

    def test_resolve_icon_path_finds_bundled_icon(self):
        from libs_viewer.app.launcher import resolve_icon_path

        icon = resolve_icon_path()
        assert icon is not None
        assert icon.is_file()
        assert icon.suffix == ('.ico' if sys.platform == 'win32' else '.png')

    def test_desktop_bridge_token_and_dialogs(self):
        webview = pytest.importorskip('webview')
        from libs_viewer.app.launcher import LIBS_FILE_TYPES, DesktopBridge

        bridge = DesktopBridge('secret-launch-token')
        assert bridge.get_session_token() == 'secret-launch-token'
        # Before a window is attached, dialogs degrade cleanly to None.
        assert bridge.pick_file() is None
        assert bridge.pick_folder() is None

        win = MagicMock()
        bridge._attach_window(win)

        win.create_file_dialog.return_value = (r'C:\data\Ce_300C.tdms',)
        assert bridge.pick_file() == r'C:\data\Ce_300C.tdms'
        win.create_file_dialog.assert_called_with(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=LIBS_FILE_TYPES,
        )

        # Cancelled dialog returns None (or empty tuple).
        win.create_file_dialog.return_value = None
        assert bridge.pick_file() is None

        win.create_file_dialog.return_value = (r'C:\data\study',)
        assert bridge.pick_folder() == r'C:\data\study'
        win.create_file_dialog.assert_called_with(webview.FileDialog.FOLDER)

        win.create_file_dialog.return_value = ()
        assert bridge.pick_folder() is None

    def test_wait_for_server_succeeds_and_times_out(self):
        from libs_viewer.app.launcher import _wait_for_server, find_free_port

        expected_token = 'wait-test-token'

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == '/api/core/status' and self.headers.get(SESSION_TOKEN_HEADER) == expected_token:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"ok": true}')
                else:
                    self.send_response(401)
                    self.end_headers()

            def log_message(self, format, *args):  # noqa: A002
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            _wait_for_server(port, expected_token, timeout=2.0)
            with pytest.raises(RuntimeError, match='did not start'):
                _wait_for_server(port, 'wrong-token', timeout=0.25)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

        unused_port = find_free_port()
        with pytest.raises(RuntimeError, match='did not start'):
            _wait_for_server(unused_port, expected_token, timeout=0.2)
