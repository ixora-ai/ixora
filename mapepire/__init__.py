"""Minimal asyncio Mapepire client — Ixora's in-process path to Db2 for i.

Built directly on the published wire protocol
(https://github.com/Mapepire-IBMi/mapepire-protocol) with ``websockets`` +
``pydantic``; no dependency on ``mapepire-python``.

- :mod:`.protocol` — request/response models (the wire contract)
- :mod:`.connection` — one job: socket + reader task + correlated futures,
  and TLS certificate pinning (:func:`fetch_certificate` reads a daemon's
  certificate for a person to trust on first use)
- :mod:`.pool` — bounded pool of jobs per ``DaemonServer``, shared registry
"""

from __future__ import annotations

from .connection import (
    DaemonServer,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireConnection,
    MapepireConnectionError,
    MapepireError,
    MapepireLookupBusy,
    MapepireProtocolError,
    MapepireQueryError,
    MapepireResultTooLarge,
    MapepireTimeoutError,
    LOOKUP_BUSY,
    certificate_fingerprint,
    fetch_certificate,
    resolve,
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
    "LOOKUP_BUSY",
    "ColumnMetaData",
    "DaemonServer",
    "MapepireAuthError",
    "MapepireCertificateError",
    "MapepireConnection",
    "MapepireConnectionError",
    "MapepireError",
    "MapepireLookupBusy",
    "MapepirePool",
    "MapepireProtocolError",
    "MapepireQueryError",
    "MapepireResultTooLarge",
    "MapepireTimeoutError",
    "QueryMetaData",
    "QueryResult",
    "certificate_fingerprint",
    "close_all_pools",
    "close_pool",
    "fetch_certificate",
    "get_pool",
    "pool_stats",
    "resolve",
    "start_sweeper",
    "sweep_idle_pools",
]
