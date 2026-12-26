"""Build the TypeScript frontend and stage `frontend/dist` into `src/libs_viewer/app/static/`.

Usage (from the repo root):

    python scripts/build_frontend.py

End users who install a built wheel or run the Windows `.exe` never need Node.js;
only developers rebuilding the frontend run this script.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"
DIST_DIR = FRONTEND_DIR / "dist"
STATIC_DIR = ROOT / "src" / "libs_viewer" / "app" / "static"


def _find_npm() -> str:
    npm = shutil.which("npm")
    if npm:
        return npm
    if sys.platform == "win32":
        candidate = Path(r"C:\Program Files\nodejs\npm.cmd")
        if candidate.is_file():
            return str(candidate)
    raise SystemExit("npm was not found on PATH. Install Node.js (LTS) to build the frontend.")


def main() -> int:
    npm = _find_npm()
    env = os.environ.copy()
    npm_dir = str(Path(npm).parent)
    if npm_dir not in env.get("PATH", ""):
        env["PATH"] = npm_dir + os.pathsep + env.get("PATH", "")

    print(f"Building frontend in {FRONTEND_DIR} ...")
    subprocess.run([npm, "run", "build"], cwd=FRONTEND_DIR, env=env, check=True)

    if not (DIST_DIR / "index.html").is_file():
        raise SystemExit(f"Expected {DIST_DIR / 'index.html'} after Vite build.")

    if STATIC_DIR.exists():
        shutil.rmtree(STATIC_DIR)
    shutil.copytree(DIST_DIR, STATIC_DIR)
    print(f"Staged frontend assets -> {STATIC_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
