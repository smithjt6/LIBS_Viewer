"""Write the API's OpenAPI schema as JSON, for `openapi-typescript`. Dev tool, not in the package.

Usage (from the repo root, in the libs_viewer env):

    python scripts/export_openapi.py openapi.json
    python scripts/export_openapi.py                 # to stdout

The output must be deterministic: CI (Chunk 3.1) regenerates it and fails on any diff.
"""

import argparse
import sys
from pathlib import Path


def openapi_json() -> str:
    """The schema as sorted, indented JSON ending in a newline."""
    # TODO: create_app().openapi() -> json.dumps(..., indent=2, sort_keys=True) + "\n".
    #   Nothing per-launch (session token, paths, port) may end up in it.
    raise NotImplementedError("Chunk 2.4: openapi_json")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("out", type=Path, nargs="?", help="output file (default: stdout)")
    args = p.parse_args()
    data = openapi_json().encode("utf-8")
    # Bytes, not text: Windows would otherwise write CRLF and the CI diff would never be clean.
    if args.out is None:
        sys.stdout.buffer.write(data)
    else:
        args.out.write_bytes(data)


if __name__ == "__main__":
    main()
