'''PyInstaller entrypoint for the standalone LIBS Viewer desktop application.

Calls `multiprocessing.freeze_support()` before importing heavy libraries so worker pools
work cleanly in frozen Windows executables, and logs unexpected startup crashes to
`%LOCALAPPDATA%\\libs_viewer\\desktop.log` (with a native message box on Windows) since
the `.exe` runs with `console=False`.
'''

from __future__ import annotations

import ctypes
import multiprocessing
import sys
import traceback


def _update_splash(text: str) -> None:
    try:
        import pyi_splash  # type: ignore[import-not-found]

        if pyi_splash.is_alive():
            pyi_splash.update_text(text)
    except Exception:
        pass


def _close_splash() -> None:
    try:
        import pyi_splash  # type: ignore[import-not-found]

        if pyi_splash.is_alive():
            pyi_splash.close()
    except Exception:
        pass


def _report_fatal_error(exc: BaseException) -> None:
    _close_splash()
    tb = traceback.format_exc()
    log_hint = ''
    try:
        from libs_viewer.core.paths import data_dir

        log_dir = data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / 'desktop.log'
        log_path.write_text(tb, encoding='utf-8')
        log_hint = f'\n\nDetails written to:\n{log_path}'
    except Exception:
        pass

    if sys.platform == 'win32':
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                f'LIBS Viewer failed to start:\n\n{exc}{log_hint}',
                'LIBS Viewer — Startup Error',
                0x10,  # MB_ICONERROR
            )
        except Exception:
            pass
    else:
        sys.stderr.write(tb)


def main() -> None:
    multiprocessing.freeze_support()
    debug = '--debug' in sys.argv
    _update_splash('Loading spectroscopy engine...')
    try:
        from libs_viewer.app.launcher import launch

        launch(debug=debug)
    except Exception as exc:
        _report_fatal_error(exc)
        raise SystemExit(1) from exc


if __name__ == '__main__':
    main()
