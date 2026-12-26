'''Build the standalone Windows desktop app (`dist/LIBS_Viewer/LIBS_Viewer.exe`) and installer.

Steps:
  1. Build and stage the TypeScript frontend (`scripts/build_frontend.py`), unless `--skip-frontend`.
  2. Freeze `packaging/libs_viewer.spec` via PyInstaller (`--onedir`), unless `--skip-pyinstaller`.
  3. Optionally package `dist/LIBS_Viewer/` into a portable zip (`--zip`).
  4. Optionally compile `packaging/installer.iss` with Inno Setup (`--installer`) to produce
     `dist/LIBS_Viewer-<version>-Setup.exe`.
'''

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / 'packaging' / 'libs_viewer.spec'
ISS_PATH = REPO_ROOT / 'packaging' / 'installer.iss'
DIST_DIR = REPO_ROOT / 'dist' / 'LIBS_Viewer'


def _read_version() -> str:
    sys.path.insert(0, str(REPO_ROOT / 'src'))
    import libs_viewer

    return libs_viewer.__version__


def _find_iscc() -> Path | None:
    '''Locate Inno Setup 6 compiler (`ISCC.exe`) on PATH or standard Windows install locations.'''
    on_path = shutil.which('iscc') or shutil.which('ISCC')
    if on_path:
        return Path(on_path)
    candidates = [
        Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Inno Setup 6' / 'ISCC.exe',
        Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Inno Setup 6' / 'ISCC.exe',
        Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs' / 'Inno Setup 6' / 'ISCC.exe',
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _build_env() -> dict[str, str]:
    '''Ensure Conda's `Library\\bin` precedes system PATH so PyInstaller bundles matching DLLs.

    Without this, running `python scripts/build_exe.py` outside an activated Conda shell can
    cause PyInstaller to pick up older system `libssl-3-x64.dll` / `libcrypto-3-x64.dll` /
    `sqlite3.dll` files, triggering `_ssl` DLL load failures at runtime.
    '''
    env = os.environ.copy()
    if sys.platform == 'win32':
        prefix = Path(sys.prefix)
        conda_bins = [
            prefix,
            prefix / 'Library' / 'bin',
            prefix / 'Library' / 'usr' / 'bin',
            prefix / 'Scripts',
        ]
        prepend = [str(p) for p in conda_bins if p.is_dir()]
        if prepend:
            env['PATH'] = os.pathsep.join(prepend + [env.get('PATH', '')])
    return env


def main() -> None:
    parser = argparse.ArgumentParser(description='Build standalone LIBS_Viewer desktop executable.')
    parser.add_argument(
        '--skip-frontend',
        action='store_true',
        help='Skip rebuilding frontend/dist (reuse existing src/libs_viewer/app/static).',
    )
    parser.add_argument(
        '--skip-pyinstaller',
        action='store_true',
        help='Skip PyInstaller (reuse existing dist/LIBS_Viewer for --zip or --installer).',
    )
    parser.add_argument(
        '--zip',
        action='store_true',
        help='Also create dist/LIBS_Viewer-<version>-windows-x64.zip for portable distribution.',
    )
    parser.add_argument(
        '--installer',
        action='store_true',
        help='Also build dist/LIBS_Viewer-<version>-Setup.exe using Inno Setup 6.',
    )
    parser.add_argument(
        '--no-clean',
        action='store_true',
        help='Reuse PyInstaller build cache for faster incremental rebuilds.',
    )
    args = parser.parse_args()

    version = _read_version()

    if not args.skip_frontend and not args.skip_pyinstaller:
        subprocess.run(
            [sys.executable, str(REPO_ROOT / 'scripts' / 'build_frontend.py')],
            cwd=REPO_ROOT,
            check=True,
        )

    exe_path = DIST_DIR / ('LIBS_Viewer.exe' if sys.platform == 'win32' else 'LIBS_Viewer')

    if not args.skip_pyinstaller:
        if exe_path.is_file():
            try:
                exe_path.open('a+b').close()
            except PermissionError:
                raise SystemExit(
                    f'{exe_path.name} is currently running and locking {DIST_DIR}. '
                    'Please close LIBS Viewer first, then re-run scripts/build_exe.py.'
                ) from None

        pyi_cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm']
        if not args.no_clean:
            pyi_cmd.append('--clean')
        pyi_cmd.append(str(SPEC_PATH))

        subprocess.run(
            pyi_cmd,
            cwd=REPO_ROOT,
            env=_build_env(),
            check=True,
        )

    if not exe_path.is_file():
        raise SystemExit(f'Expected executable not found at {exe_path}')

    print(f'\nBuilt standalone app -> {exe_path}')

    if args.zip:
        archive_base = REPO_ROOT / 'dist' / f'LIBS_Viewer-{version}-windows-x64'
        zip_path = shutil.make_archive(
            str(archive_base), 'zip', root_dir=DIST_DIR.parent, base_dir=DIST_DIR.name
        )
        print(f'Packaged portable archive -> {zip_path}')

    if args.installer:
        if sys.platform != 'win32':
            raise SystemExit('--installer is only supported on Windows (Inno Setup).')
        iscc = _find_iscc()
        if iscc is None:
            raise SystemExit(
                'Inno Setup 6 (ISCC.exe) not found. Install it with:\n'
                '  winget install JRSoftware.InnoSetup'
            )
        subprocess.run(
            [str(iscc), f'/DAppVersion={version}', str(ISS_PATH)],
            cwd=REPO_ROOT,
            check=True,
        )
        setup_exe = REPO_ROOT / 'dist' / f'LIBS_Viewer-{version}-Setup.exe'
        print(f'Built Windows installer -> {setup_exe}')


if __name__ == '__main__':
    main()
