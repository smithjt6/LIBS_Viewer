"""Run the local FastAPI backend for Vite frontend development.

Usage (from the repo root, in the libs_viewer env):

    python scripts/dev_api.py

Then in a second terminal:

    cd frontend
    npm run dev

The fixed dev token (`dev-local-token`) matches `frontend/.env.development`.
Production desktop launches (`pywebview`) generate a fresh random token per launch.
"""

import argparse
import uvicorn

from libs_viewer.api import create_app


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=8765, help="Loopback port (default: 8765)")
    p.add_argument("--token", default="dev-local-token", help="Dev X-Session-Token")
    args = p.parse_args()

    app = create_app(session_token=args.token, port=args.port)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
