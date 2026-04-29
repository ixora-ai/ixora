"""Parallel MCP connect/close during FastAPI lifespan.

Agno's stock ``mcp_lifespan`` (``agno/os/app.py``) iterates ``mcp_tools``
sequentially, awaiting ``connect()`` on each one. Ixora collects ~30
``MCPTools`` instances (one per agent + one per team-member clone), and a
sequential connect loop dominates cold-start lifespan (~7 seconds on a
warm docker, longer when an exa probe times out).

This module replaces ``mcp_lifespan`` with a bounded ``asyncio.gather``
version. The semaphore caps concurrency so we don't overwhelm
``ibmi-mcp-server`` with simultaneous initialize calls. ``return_exceptions=True``
mirrors the stock loop's "best-effort" semantics — ``MCPTools.connect()``
already swallows and logs its own errors.

Remove this patch once Agno upstream parallelizes the lifespan.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import agno.os.app as _agno_app

_MAX_CONCURRENCY = 8


@asynccontextmanager
async def parallel_mcp_lifespan(_: Any, mcp_tools: list[Any]):
    """Connect MCP tools in parallel, bounded by ``_MAX_CONCURRENCY``."""
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)

    async def _connect(tool: Any) -> None:
        async with sem:
            await tool.connect()

    await asyncio.gather(
        *(_connect(tool) for tool in mcp_tools),
        return_exceptions=True,
    )

    yield

    await asyncio.gather(
        *(tool.close() for tool in mcp_tools),
        return_exceptions=True,
    )


_agno_app.mcp_lifespan = parallel_mcp_lifespan
