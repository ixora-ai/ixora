"""Minimal asyncio Mapepire client — Ixora's in-process path to Db2 for i.

Built directly on the published wire protocol
(https://github.com/Mapepire-IBMi/mapepire-protocol) with ``websockets`` +
``pydantic``; no dependency on ``mapepire-python``.

- :mod:`.protocol` — request/response models (the wire contract)
- :mod:`.connection` — one job: socket + reader task + correlated futures
- :mod:`.pool` — bounded pool of jobs per ``DaemonServer``, shared registry
"""

from __future__ import annotations

from .connection import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnection,
    MapepireConnectionError,
    MapepireError,
    MapepireQueryError,
    MapepireTimeoutError,
    parse_jdbc_options,
)
from .pool import (
    MapepirePool,
    close_all_pools,
    close_pool,
    get_pool,
    pool_stats,
    start_sweeper,
    sweep_idle_pools,
)
from .protocol import ColumnMetaData, QueryMetaData, QueryResult

__all__ = [
    "ColumnMetaData",
    "DaemonServer",
    "MapepireAuthError",
    "MapepireConnection",
    "MapepireConnectionError",
    "MapepireError",
    "MapepirePool",
    "MapepireQueryError",
    "MapepireTimeoutError",
    "QueryMetaData",
    "QueryResult",
    "close_all_pools",
    "close_pool",
    "get_pool",
    "parse_jdbc_options",
    "pool_stats",
    "start_sweeper",
    "sweep_idle_pools",
]
