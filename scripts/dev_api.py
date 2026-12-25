"""Run the local FastAPI backend for Vite frontend development.

Usage (from the repo root, in the libs_viewer env):

    python scripts/dev_api.py
    python scripts/dev_api.py --docs --reload    # interactive docs at /docs, restart on edits

Then in a second terminal:

    cd frontend
    npm run dev

In /docs, click Authorize and paste the dev token to use "Try it out". Docs are dev-only: the
installed app never enables them.

The fixed dev token (`dev-local-token`) matches `frontend/.env.development`.
Production desktop launches (`pywebview`) generate a fresh random token per launch.
"""

import argparse
import os
from pathlib import Path

import uvicorn

import libs_viewer
from libs_viewer.api import create_app


def reload_app():
    """App factory for --reload: uvicorn's worker process re-imports it, so options come via env."""
    return create_app(
        session_token=os.environ["LIBS_DEV_API_TOKEN"],
        port=int(os.environ["LIBS_DEV_API_PORT"]),
        expose_docs=os.environ["LIBS_DEV_API_DOCS"] == "1",
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=8765, help="Loopback port (default: 8765)")
    p.add_argument("--token", default="dev-local-token", help="Dev X-Session-Token")
    p.add_argument("--docs", action="store_true", help="Serve interactive API docs at /docs")
    p.add_argument("--reload", action="store_true",
                   help="Restart when package code changes (drops loaded datasets)")
    args = p.parse_args()

    if args.docs:
        print(f"API docs: http://127.0.0.1:{args.port}/docs  (Authorize with: {args.token})")

    if args.reload:
        os.environ["LIBS_DEV_API_TOKEN"] = args.token
        os.environ["LIBS_DEV_API_PORT"] = str(args.port)
        os.environ["LIBS_DEV_API_DOCS"] = "1" if args.docs else "0"
        uvicorn.run("dev_api:reload_app", factory=True, app_dir=str(Path(__file__).parent),
                    reload=True, reload_dirs=[str(Path(libs_viewer.__file__).parent)],
                    host="127.0.0.1", port=args.port, log_level="info")
        return

    app = create_app(session_token=args.token, port=args.port, expose_docs=args.docs)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
