'''Factory building a populated `ToolRegistry` across NIST and LIBS (Chunk 2.5).

Use `build_tool_registry(...)` in FastAPI, the future MCP server, and tests so each
caller gets its own isolated registry bound to its `SessionStore` and NIST paths.
'''

from __future__ import annotations

from pathlib import Path

from .core.session import SessionStore
from .core.tools import ToolRegistry
from .libs.tools import register_libs_tools
from .nist.tools import register_nist_tools


def build_tool_registry(
    *,
    store: SessionStore | None = None,
    db_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
) -> ToolRegistry:
    '''Create a fresh `ToolRegistry` with all NIST and LIBS tools bound.'''
    reg = ToolRegistry()
    register_nist_tools(reg, db_path=db_path, cache_dir=cache_dir)
    register_libs_tools(reg, store=store, db_path=db_path)
    return reg
