"""Block until Postgres accepts connections — the entrypoint's ``WAIT_FOR_DB`` step.

``scripts/entrypoint.sh`` used to run ``dockerize -wait tcp://$DB_HOST:$DB_PORT``
here, but the runtime image never shipped ``dockerize``, so the wait was a silent
no-op and the API raced the database at boot (#245). This probes the server with
libpq's ``PQping`` through psycopg — the same check ``pg_isready`` makes — which
needs no credentials and keeps waiting while Postgres is still starting up, a
window a bare TCP check would pass.

Usage: ``python scripts/wait_for_db.py``. Reads ``DB_HOST``/``DB_PORT`` and exits
1 after :data:`TIMEOUT` seconds without a ready server.
"""

from __future__ import annotations

import os
import sys
import time

from psycopg import pq
from psycopg.conninfo import make_conninfo

TIMEOUT = 300.0
INTERVAL = 1.0


def _ping(conninfo: bytes) -> pq.Ping:
    return pq.Ping(pq.PGconn.ping(conninfo))


def wait_for_db(host: str, port: str, timeout: float = TIMEOUT) -> bool:
    """Return ``True`` once ``host:port`` answers a libpq ping, ``False`` on timeout."""
    conninfo = make_conninfo(host=host, port=port, connect_timeout=3).encode()
    deadline = time.monotonic() + timeout
    while (status := _ping(conninfo)) != pq.Ping.OK:
        if time.monotonic() >= deadline:
            return False
        print(
            f"    database not ready ({status.name}), retrying in {INTERVAL:g}s",
            flush=True,
        )
        time.sleep(INTERVAL)
    return True


def main() -> int:
    host = os.environ.get("DB_HOST", "localhost")
    port = os.environ.get("DB_PORT", "5432")
    if wait_for_db(host, port):
        return 0
    print(
        f"Timed out after {TIMEOUT:g}s waiting for database at {host}:{port}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
