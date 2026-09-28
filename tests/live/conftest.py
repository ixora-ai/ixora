"""Live tier: tests that talk to a real Mapepire daemon on an IBM i.

Opt-in via ``@pytest.mark.requires_ibmi``. Every test in this directory is
skipped unless ``DB2i_HOST`` / ``DB2i_USER`` / ``DB2i_PASS`` are set *and*
the daemon's port accepts a TCP connection within two seconds, so a plain
``uv run pytest`` on a laptop without credentials stays green. CI never sets
the credentials. Run it from inside the API container (which carries the
stack's ``.env``) or with the variables exported in the shell.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator

import pytest

from mapepire import DaemonServer

_SKIP_REASON = (
    "live IBM i not configured: set DB2i_HOST/DB2i_USER/DB2i_PASS "
    "(and DB2_PORT if not 8076)"
)


def _live_server() -> DaemonServer | None:
    host, user, password = (
        os.environ.get("DB2i_HOST"),
        os.environ.get("DB2i_USER"),
        os.environ.get("DB2i_PASS"),
    )
    if not (host and user and password):
        return None
    port = int(os.environ.get("DB2_PORT") or os.environ.get("DB2i_PORT") or 8076)
    try:
        with socket.create_connection((host, port), timeout=2.0):
            pass
    except OSError:
        return None
    # Test only: the live tier trusts whatever certificate the daemon presents.
    return DaemonServer(
        host=host, port=port, user=user, password=password, ignore_unauthorized=True
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if _live_server() is not None:
        return
    skip = pytest.mark.skip(reason=_SKIP_REASON)
    for item in items:
        if "requires_ibmi" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def live_server() -> Iterator[DaemonServer]:
    server = _live_server()
    if server is None:
        pytest.skip(_SKIP_REASON)
    yield server
