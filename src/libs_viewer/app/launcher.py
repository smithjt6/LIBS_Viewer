'''Native desktop launcher: local FastAPI server + pywebview WebView2 window (Chunk 3.4).

How the pieces fit together:
  1. `find_free_port()` asks the OS for an unused TCP port on `127.0.0.1`.
  2. `generate_session_token()` creates a fresh random token for this launch only.
  3. FastAPI (`create_app(..., static_dir=...)`) runs inside a daemon `threading.Thread`
     via `uvicorn.Server` — serving the built React UI at `/` and the JSON/binary API at `/api/*`.
  4. `_wait_for_server()` polls `/api/core/status` until uvicorn is listening.
  5. `webview.create_window(..., js_api=bridge)` opens a native OS window (Edge WebView2 on
     Windows). JavaScript calls Python directly via `window.pywebview.api.<method>()`:
       - `get_session_token()` hands the token to the window WITHOUT ever serving it in HTML.
       - `pick_file()` / `pick_folder()` open native OS file/folder dialogs so users never have
         to copy-paste `.tdms` paths.
  6. When the user closes the window, `webview.start()` returns and we set
     `server.should_exit = True` so uvicorn shuts down cleanly.
'''

from __future__ import annotations

import ctypes
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import uvicorn
import webview

from ..api import SESSION_TOKEN_HEADER, create_app, generate_session_token

# File-picker filter syntax for pywebview 6 (`Description (*.ext1;*.ext2)`).
LIBS_FILE_TYPES: tuple[str, ...] = (
    'LIBS & Manifests (*.tdms;*.csv;*.xlsx;*.xlsm)',
    'TDMS files (*.tdms)',
    'Manifests (*.csv;*.xlsx;*.xlsm)',
    'All files (*.*)',
)


def resolve_static_dir(override: str | Path | None = None) -> Path:
    '''Locate the built Vite frontend (`index.html` + `assets/`).

    Checks, in order:
      1. Explicit `override` path (CLI `--static-dir`).
      2. PyInstaller frozen bundle (`sys._MEIPASS/libs_viewer/app/static`).
      3. Packaged `src/libs_viewer/app/static/` (created by `scripts/build_frontend.py`).
      4. Dev fallback `frontend/dist/` inside a repo clone.
    '''
    if override is not None:
        return Path(override).resolve()

    meipass = getattr(sys, '_MEIPASS', None)
    if meipass is not None:
        frozen = Path(meipass) / 'libs_viewer' / 'app' / 'static'
        if (frozen / 'index.html').is_file():
            return frozen

    packaged = Path(__file__).resolve().parent / 'static'
    if (packaged / 'index.html').is_file():
        return packaged

    repo_dist = Path(__file__).resolve().parents[3] / 'frontend' / 'dist'
    if (repo_dist / 'index.html').is_file():
        return repo_dist

    raise FileNotFoundError(
        f'Built frontend not found in {packaged} or {repo_dist}. '
        'Run `python scripts/build_frontend.py` first.'
    )


def resolve_icon_path() -> Path | None:
    '''Locate the bundled desktop app icon (`.ico` on Windows, `.png` elsewhere).'''
    filename = 'icon.ico' if sys.platform == 'win32' else 'icon.png'
    candidates: list[Path] = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass is not None:
        candidates.append(Path(meipass) / 'libs_viewer' / 'app' / 'assets' / filename)
    candidates.append(Path(__file__).resolve().parent / 'assets' / filename)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _set_windows_app_id(app_id: str = 'libs_viewer.desktop.app') -> None:
    '''Give the process its own Windows taskbar AppUserModelID so our custom icon displays.'''
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _update_splash(text: str) -> None:
    '''Update PyInstaller's native splash screen text when running from a frozen `.exe`.'''
    try:
        import pyi_splash  # type: ignore[import-not-found]

        if pyi_splash.is_alive():
            pyi_splash.update_text(text)
    except Exception:
        pass


def _close_splash() -> None:
    '''Dismiss PyInstaller's native splash screen if it is still visible.'''
    try:
        import pyi_splash  # type: ignore[import-not-found]

        if pyi_splash.is_alive():
            pyi_splash.close()
    except Exception:
        pass


def find_free_port() -> int:
    '''Ask the OS for an available loopback TCP port on `127.0.0.1`.'''
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


class DesktopBridge:
    '''Python methods exposed to the frontend as `window.pywebview.api.<name>()`.

    Important pywebview rule: attributes and methods starting with `_` are kept PRIVATE to
    Python and are NOT serialized or exposed to JavaScript.
    '''

    def __init__(self, session_token: str) -> None:
        self._token = session_token
        self._window: Any = None

    def _attach_window(self, window: Any) -> None:
        '''Store the pywebview Window reference once `webview.create_window()` returns it.'''
        self._window = window

    def get_session_token(self) -> str:
        '''Return the per-launch `X-Session-Token` directly to the native window.'''
        return self._token

    def pick_file(self) -> str | None:
        '''Open a native OS file picker for `.tdms` / manifest files; return path or `None`.'''
        if self._window is None:
            return None

        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=LIBS_FILE_TYPES,
        )

        return str(result[0]) if result else None

    def pick_folder(self) -> str | None:
        '''Open a native OS folder picker; return the chosen folder path or `None`.'''
        if self._window is None:
            return None

        result = self._window.create_file_dialog(webview.FileDialog.FOLDER)

        return str(result[0]) if result else None


def _wait_for_server(port: int, token: str, *, timeout: float = 10.0) -> None:
    '''Poll `http://127.0.0.1:<port>/api/core/status` until uvicorn replies 200.'''
    url = f'http://127.0.0.1:{port}/api/core/status'
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        req = urllib.request.Request(url, headers={SESSION_TOKEN_HEADER: token})
        try:
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.05)

    raise RuntimeError(f'Local API did not start on port {port} within {timeout}s')

def launch(
    *,
    port: int | None = None,
    static_dir: str | Path | None = None,
    debug: bool = False,
) -> None:
    '''Start the local FastAPI server on a background thread and open the native desktop window.'''
    _update_splash('Starting local API server...')
    resolved_static = resolve_static_dir(static_dir)
    active_port = port if port is not None else find_free_port()
    token = generate_session_token()

    app = create_app(
        session_token=token,
        port=active_port,
        static_dir=resolved_static,
        expose_docs=False,
    )

    config = uvicorn.Config(
        app,
        host='127.0.0.1',
        port=active_port,
        log_level='info' if debug else 'warning',
    )
    server = uvicorn.Server(config)
    # Disable uvicorn's signal handlers because it runs on a non-main thread.
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(target=server.run, name='libs-viewer-api', daemon=True)
    thread.start()

    try:
        _wait_for_server(active_port, token)
        _update_splash('Opening workspace...')
        _set_windows_app_id()
        icon_path = resolve_icon_path()

        bridge = DesktopBridge(token)
        window = webview.create_window(
            title='LIBS Viewer',
            url=f'http://127.0.0.1:{active_port}/',
            js_api=bridge,
            width=1360,
            height=880,
            min_size=(960, 640),
            background_color='#0f141b',
            text_select=True,
            maximized=True,
            shadow=False,
        )
        bridge._attach_window(window)
        if window is not None:
            window.events.loaded += _close_splash
        webview.start(debug=debug, icon=str(icon_path) if icon_path else None)
    finally:
        _close_splash()
        server.should_exit = True
        thread.join(timeout=5.0)
