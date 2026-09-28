"""A second, plain-HTTP listener on 127.0.0.1 for the in-process scheduler.

agno's scheduler fires a schedule by calling the server's own API over HTTP
(``IXORA_SCHEDULER_BASE_URL``, loopback only). When the main uvicorn listener
serves TLS (an OpenShift re-encrypt route), that call would need TLS to
loopback too, and one listener has one TLS setting. With
``IXORA_LOOPBACK_PORT`` set, :func:`loopback_listener` serves the same app on
``127.0.0.1:<port>`` without TLS for as long as the app runs, and the
scheduler URL defaults to it.

agno's ``ScheduleExecutor`` builds its own ``httpx.AsyncClient`` and takes no
transport, so an in-process ``httpx.ASGITransport`` would mean patching agno;
a socket on loopback does not.

The listener runs the app with ``lifespan="off"``: the pools, the scheduler
and the context providers start once, in the main listener's lifespan. Signals:
the listener's ``serve()`` takes over SIGINT/SIGTERM while it runs, and on one
it stops, puts the main listener's handlers back and raises the signal again
(uvicorn's ``capture_signals``), so the main listener stops too; its lifespan
shutdown then finds the listener stopped. A shutdown that starts elsewhere
stops the listener on the way out.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from starlette.types import ASGIApp

from config import settings


@asynccontextmanager
async def loopback_listener(app: ASGIApp) -> AsyncIterator[uvicorn.Server | None]:
    """Serve ``app`` on ``127.0.0.1:IXORA_LOOPBACK_PORT`` while the context is
    open; yields the server, or ``None`` when the port is not set."""
    port = settings.runtime.loopback_port
    if port is None:
        yield None
        return
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            lifespan="off",
            # The main listener configured logging; don't redo it.
            log_config=None,
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started and not task.done():
        await asyncio.sleep(0.01)
    if task.done():  # it could not bind: uvicorn exits
        task.result()
    try:
        yield server
    finally:
        server.should_exit = True
        await task
