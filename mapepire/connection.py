"""One Mapepire job: a WebSocket, a reader task, and futures keyed by request id.

The protocol multiplexes on a correlation ``id``, so a single reader task
demultiplexes every inbound frame to the future that is waiting for it. The
server executes requests on a job sequentially, so concurrency comes from
:class:`~mapepire.pool.MapepirePool` (N jobs), not from interleaving on one
socket.

Failure model (every public method raises one of these, never a raw
``websockets`` exception):

- :class:`MapepireConnectionError` — the transport failed (handshake, TCP,
  socket closed mid-request). The connection is unusable afterwards.
- :class:`MapepireTimeoutError` — no response within the deadline. The server
  may still be running the statement, so the pool discards the connection.
- :class:`MapepireQueryError` — the server answered ``success: false``
  (SQL error, bad CL command). The connection stays usable.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import logging
import ssl
import time
from typing import Any

import websockets
from pydantic import BaseModel, ConfigDict, SecretStr
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

from .protocol import (
    ClRequest,
    ConnectRequest,
    ConnectResponse,
    ExitRequest,
    PingRequest,
    PingResponse,
    PrepareSqlExecuteRequest,
    QueryResult,
    Request,
    SqlCloseRequest,
    SqlMoreRequest,
    SqlRequest,
)

logger = logging.getLogger(__name__)

# Mirrors the server's MAX_WS_MESSAGE_SIZE default (50 MB).
MAX_MESSAGE_BYTES = 50 * 1024 * 1024


class MapepireError(Exception):
    """Base class for every error raised by this package."""


class MapepireConnectionError(MapepireError):
    """The WebSocket transport failed; the connection is dead."""


class MapepireTimeoutError(MapepireError):
    """No response within the deadline; the job may still be busy."""


class MapepireQueryError(MapepireError):
    """The server reported ``success: false`` for a request."""

    def __init__(
        self,
        message: str,
        *,
        sql_rc: int | None = None,
        sql_state: str | None = None,
        response: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.sql_rc = sql_rc
        self.sql_state = sql_state
        self.response = response or {}


class DaemonServer(BaseModel):
    """Where and how to reach one Mapepire daemon (one IBM i, one profile)."""

    model_config = ConfigDict(frozen=True)

    host: str
    port: int = 8076
    user: str
    password: SecretStr
    # Skip TLS certificate verification (self-signed daemons). ``ca`` is a PEM
    # bundle to trust instead when verification is on.
    ignore_unauthorized: bool = True
    ca: str | None = None
    # The daemon serves ``ws://`` when started with MP_UNSECURE=true.
    tls: bool = True

    @property
    def uri(self) -> str:
        scheme = "wss" if self.tls else "ws"
        return f"{scheme}://{self.host}:{self.port}/db/"

    def auth_header(self) -> str:
        raw = f"{self.user}:{self.password.get_secret_value()}".encode()
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def ssl_context(self) -> ssl.SSLContext | None:
        if not self.tls:
            return None
        ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
        if self.ignore_unauthorized:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        elif self.ca:
            ctx.load_verify_locations(cadata=self.ca)
        return ctx

    def key(self) -> str:
        """Stable identity for pool sharing — never logs the password."""
        digest = hashlib.sha256(
            f"{self.host}:{self.port}:{self.user}:{self.password.get_secret_value()}".encode()
        ).hexdigest()[:16]
        return f"{self.user}@{self.host}:{self.port}#{digest}"


def jdbc_props(options: dict[str, Any] | None) -> str | None:
    """Render JDBC options as the ``props`` string the ``connect`` message takes."""
    if not options:
        return None
    return ";".join(f"{k}={v}" for k, v in options.items())


class MapepireConnection:
    """A single authenticated job on a Mapepire daemon."""

    def __init__(
        self,
        server: DaemonServer,
        *,
        jdbc_options: dict[str, Any] | None = None,
        application: str = "ixora",
        request_timeout: float = 30.0,
        open_timeout: float = 10.0,
    ) -> None:
        self._server = server
        self._props = jdbc_props(jdbc_options)
        self._application = application
        self._request_timeout = request_timeout
        self._open_timeout = open_timeout
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._ids = itertools.count(1)
        self._closed = False
        self.job: str | None = None
        self.last_used = time.monotonic()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed or self._ws is None

    async def __aenter__(self) -> MapepireConnection:
        return await self.connect()

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def connect(self) -> MapepireConnection:
        """Open the WebSocket (Basic auth on the upgrade) and send ``connect``."""
        try:
            self._ws = await ws_connect(
                self._server.uri,
                additional_headers={"Authorization": self._server.auth_header()},
                ssl=self._server.ssl_context(),
                open_timeout=self._open_timeout,
                max_size=MAX_MESSAGE_BYTES,
            )
        except (
            OSError,
            TimeoutError,
            websockets.InvalidURI,
            websockets.InvalidHandshake,
        ) as exc:
            raise MapepireConnectionError(
                f"WebSocket connect to {self._server.host}:{self._server.port} failed: {exc}"
            ) from exc
        self._closed = False
        self._reader = asyncio.create_task(
            self._read_loop(), name=f"mapepire-reader:{self._server.host}"
        )
        try:
            raw = await self.request(
                ConnectRequest(
                    id=self._next_id(), props=self._props, application=self._application
                )
            )
        except MapepireQueryError as exc:
            # The socket is up but the daemon could not open the JDBC job
            # (bad password, disabled profile, ...): a connection failure, not
            # a statement failure.
            await self.close()
            raise MapepireConnectionError(f"connect rejected by daemon: {exc}") from exc
        self.job = ConnectResponse.model_validate(raw).job
        return self

    async def close(self) -> None:
        """Best-effort ``exit`` then close the socket and stop the reader."""
        ws, self._ws = self._ws, None
        self._closed = True
        if ws is not None:
            try:
                await asyncio.wait_for(
                    ws.send(ExitRequest(id=self._next_id()).model_dump_json()), 2.0
                )
            except Exception:  # noqa: BLE001 — closing; nothing to recover
                pass
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._reader is not None:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        self._fail_pending(MapepireConnectionError("connection closed"))

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    def _next_id(self) -> str:
        return str(next(self._ids))

    async def _read_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    logger.warning("mapepire: dropping non-JSON frame")
                    continue
                fut = self._pending.pop(str(msg.get("id")), None)
                if fut is None:
                    # A late reply to a request that already timed out.
                    logger.debug("mapepire: unmatched response id=%s", msg.get("id"))
                    continue
                if not fut.done():
                    fut.set_result(msg)
        except ConnectionClosed as exc:
            self._fail_pending(MapepireConnectionError(f"connection closed: {exc}"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — surface as a transport failure
            self._fail_pending(MapepireConnectionError(f"reader failed: {exc}"))
        else:
            self._fail_pending(MapepireConnectionError("connection closed by server"))
        finally:
            self._closed = True

    def _fail_pending(self, exc: MapepireError) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def request(
        self, req: Request, *, timeout: float | None = None
    ) -> dict[str, Any]:
        """Send one request and return the raw response dict.

        Raises :class:`MapepireQueryError` when the server answers
        ``success: false``; transport and deadline failures raise their own
        classes. The raw dict is returned (not a model) so callers pick the
        response model that matches the request.
        """
        if self.closed or self._ws is None:
            raise MapepireConnectionError("connection is closed")
        deadline = timeout if timeout is not None else self._request_timeout
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req.id] = fut
        try:
            await self._ws.send(req.model_dump_json(exclude_none=True))
            msg = await asyncio.wait_for(fut, deadline)
        except ConnectionClosed as exc:
            self._pending.pop(req.id, None)
            raise MapepireConnectionError(
                f"connection closed during {req.kind}: {exc}"
            ) from exc
        except TimeoutError:
            self._pending.pop(req.id, None)
            raise MapepireTimeoutError(
                f"{req.kind} request {req.id} timed out after {deadline}s"
            ) from None
        finally:
            self.last_used = time.monotonic()
        if not msg.get("success", False):
            raise MapepireQueryError(
                str(msg.get("error") or f"{req.kind} failed"),
                sql_rc=msg.get("sql_rc"),
                sql_state=msg.get("sql_state"),
                response=msg,
            )
        return msg

    # ------------------------------------------------------------------
    # Protocol operations
    # ------------------------------------------------------------------
    async def sql(self, sql: str, *, rows: int | None = None) -> QueryResult:
        req = SqlRequest(id=self._next_id(), sql=sql, rows=rows)
        return QueryResult.model_validate(await self.request(req))

    async def execute(
        self, sql: str, parameters: list[Any], *, rows: int | None = None
    ) -> QueryResult:
        req = PrepareSqlExecuteRequest(
            id=self._next_id(), sql=sql, parameters=parameters, rows=rows
        )
        return QueryResult.model_validate(await self.request(req))

    async def fetch_more(self, cont_id: str, *, rows: int | None = None) -> QueryResult:
        req = SqlMoreRequest(id=self._next_id(), cont_id=cont_id, rows=rows)
        return QueryResult.model_validate(await self.request(req))

    async def close_cursor(self, cont_id: str) -> None:
        await self.request(SqlCloseRequest(id=self._next_id(), cont_id=cont_id))

    async def cl(self, cmd: str) -> QueryResult:
        req = ClRequest(id=self._next_id(), cmd=cmd)
        return QueryResult.model_validate(await self.request(req))

    async def ping(self, *, timeout: float = 5.0) -> PingResponse:
        raw = await self.request(PingRequest(id=self._next_id()), timeout=timeout)
        return PingResponse.model_validate(raw)

    async def query_all(
        self,
        sql: str,
        parameters: list[Any] | None = None,
        *,
        page_size: int = 1000,
        max_rows: int = 10_000,
    ) -> QueryResult:
        """Run a statement and page through the cursor up to ``max_rows``.

        Uses ``sql`` when there are no binds and ``prepare_sql_execute``
        otherwise, then ``sqlmore`` until ``is_done``. A cursor left open by the
        row cap is closed with ``sqlclose``; ``is_done`` on the returned result
        is ``False`` in that case so callers can flag truncation.
        """
        first_page = min(page_size, max_rows)
        if parameters:
            result = await self.execute(sql, parameters, rows=first_page)
        else:
            result = await self.sql(sql, rows=first_page)
        rows: list[Any] = list(result.data)
        done = result.is_done
        while not done and len(rows) < max_rows:
            more = await self.fetch_more(
                result.id, rows=min(page_size, max_rows - len(rows))
            )
            rows.extend(more.data)
            done = more.is_done
        if not done:
            try:
                await self.close_cursor(result.id)
            except MapepireError:
                logger.debug(
                    "mapepire: sqlclose failed for %s", result.id, exc_info=True
                )
        result.data = rows
        result.is_done = done
        return result
