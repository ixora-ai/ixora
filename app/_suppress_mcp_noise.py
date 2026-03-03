"""Suppress noisy MCP streamable-http async generator cleanup errors.

The MCP Python SDK (<= 1.26.0) has a race condition where ``GeneratorExit``
is thrown into the ``streamable_http_client`` async generator while a
``TaskGroup`` is still running.  This produces harmless but noisy
``RuntimeError`` and ``GeneratorExit`` tracebacks on stderr.

See: https://github.com/modelcontextprotocol/python-sdk/pull/1856

This module installs a custom ``sys.unraisablehook`` on import that
silently drops those specific errors.  Remove once mcp ships the fix.
"""

from __future__ import annotations

import sys
from typing import Any

_default_hook = sys.unraisablehook


def _quiet_hook(args: Any) -> None:
    exc = args.exc_value
    if isinstance(
        exc, RuntimeError
    ) and "asynchronous generator is already running" in str(exc):
        return
    if isinstance(exc, GeneratorExit):
        obj_str = repr(args.object) if args.object is not None else ""
        if "streamable_http" in obj_str:
            return
    _default_hook(args)


sys.unraisablehook = _quiet_hook
