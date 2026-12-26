# -*- mode: python ; coding: utf-8 -*-
'''PyInstaller spec for the standalone LIBS Viewer Windows desktop app (`--onedir`).

Build via:
    python scripts/build_exe.py
or directly (after `python scripts/build_frontend.py`):
    pyinstaller --clean --noconfirm packaging/libs_viewer.spec
'''

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

REPO_ROOT = Path(SPECPATH).resolve().parent
APP_ROOT = REPO_ROOT / 'src' / 'libs_viewer' / 'app'
STATIC_DIR = APP_ROOT / 'static'
ASSETS_DIR = APP_ROOT / 'assets'
ICON_PATH = ASSETS_DIR / 'icon.ico'
SPLASH_PATH = ASSETS_DIR / 'splash.png'

if not (STATIC_DIR / 'index.html').is_file():
    raise SystemExit(
        f'Missing built frontend at {STATIC_DIR}. Run `python scripts/build_frontend.py` first.'
    )

datas = [
    (str(STATIC_DIR), 'libs_viewer/app/static'),
    (str(ASSETS_DIR), 'libs_viewer/app/assets'),
]
binaries = []
hiddenimports = [
    'uvicorn.logging',
    'uvicorn.loops',
    'uvicorn.loops.auto',
    'uvicorn.loops.asyncio',
    'uvicorn.protocols',
    'uvicorn.protocols.http',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.http.h11_impl',
    'uvicorn.protocols.websockets',
    'uvicorn.protocols.websockets.auto',
    'uvicorn.lifespan',
    'uvicorn.lifespan.on',
    'uvicorn.lifespan.off',
    'anyio._backends._asyncio',
    'starlette.staticfiles',
    'nptdms',
    'openpyxl',
]

# pywebview (WebView2 / WinForms DLLs), clr_loader/pythonnet, and pybaselines load dynamically.
for pkg in ('webview', 'clr_loader', 'pythonnet'):
    pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_bins
    hiddenimports += pkg_hidden

hiddenimports += collect_submodules('pybaselines')

a = Analysis(
    [str(REPO_ROOT / 'packaging' / 'desktop_entry.py')],
    pathex=[str(REPO_ROOT / 'src')],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'streamlit',
        'matplotlib',
        'plotly',
        'pyarrow',
        'pytest',
        'IPython',
        'jupyter',
        'notebook',
        'tkinter',
        '_tkinter',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

splash = Splash(
    str(SPLASH_PATH),
    a.binaries,
    a.datas,
    text_pos=(38, 331),
    text_size=10,
    text_font='{Segoe UI}',
    text_color='#94a3b8',
    text_default='Starting LIBS Viewer...',
    minify_script=True,
    always_on_top=True,
)

exe = EXE(
    pyz,
    a.scripts,
    splash,
    [],
    exclude_binaries=True,
    name='LIBS_Viewer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    splash.binaries,
    strip=False,
    upx=False,
    name='LIBS_Viewer',
)
