"""One continue at a time for each agent or team run.

agno continues a paused run without claiming it first. Two continues of one
run that arrive together both read it PAUSED with its confirmed calls not yet
run, and both execute those calls. A sequential repeat is safe: agno keeps a
call that already has a result and does not run it again.

:class:`RunClaim` claims a run for the duration of one continue:

- On Postgres (every deployment): a session-level advisory lock keyed on the
  run id, taken with ``pg_try_advisory_lock`` on a connection held until the
  continue ends. It holds across API processes, and Postgres releases it if
  the process dies.
- On any other database (the test suite's SQLite): a set in this process.

A claim is released when the continue ends, whether it ran, failed or was
refused, so a later continue of the same run can claim it again.

Who claims:

- :class:`ContinueClaimMiddleware`, for the REST continue routes
  (``POST /agents/{id}/runs/{run_id}/continue`` and ``/teams/...``, streamed,
  non-streamed and background) and agno's MCP ``continue_run`` tool. A second
  continue of a claimed run is refused: 409 ``run_continue_in_progress`` on
  the routes, an error result in the MCP tool.
- :mod:`app.assistant_approvals`, around each continue of a child run that
  Ixora Assistant approves or rejects.

agno's durable queue already claims a run that rode the queue: its continue
moves the run's ticket from paused to queued in one conditional write, and
agno refuses every other door while that ticket is open.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, form_field, json_object
from app.errors import ApiError
from db.session import get_postgres_db

logger = logging.getLogger(__name__)

_LOCK = text(
    "SELECT pg_try_advisory_lock(hashtext('ixora.continue_run'), hashtext(:run_id))"
)
_UNLOCK = text(
    "SELECT pg_advisory_unlock(hashtext('ixora.continue_run'), hashtext(:run_id))"
)
_HELD_HERE: set[str] = set()
_HELD_HERE_LOCK = threading.Lock()


class RunClaimed(Exception):
    """Another continue of the run holds its claim."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            f"Run {run_id} is already being continued by another request. Wait "
            "for that continue to finish, then read the run: its calls run once."
        )


class RunClaim:
    """The claim on ``run_id``: :meth:`acquire` raises :class:`RunClaimed`
    when another continue holds it; :meth:`release` gives it back. Also an
    async context manager."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self._connection: Connection | None = None
        self._held_here = False

    async def acquire(self) -> None:
        engine = getattr(get_postgres_db(), "db_engine", None)
        if not isinstance(engine, Engine) or engine.dialect.name != "postgresql":
            with _HELD_HERE_LOCK:
                if self.run_id in _HELD_HERE:
                    raise RunClaimed(self.run_id)
                _HELD_HERE.add(self.run_id)
            self._held_here = True
            return
        locking = asyncio.get_running_loop().run_in_executor(
            None, _lock, engine, self.run_id
        )
        try:
            self._connection = await asyncio.shield(locking)
        except asyncio.CancelledError:
            # The thread may still take the lock: give it back when it does.
            locking.add_done_callback(self._release_late)
            raise

    async def release(self) -> None:
        if self._held_here:
            with _HELD_HERE_LOCK:
                _HELD_HERE.discard(self.run_id)
            self._held_here = False
        connection, self._connection = self._connection, None
        if connection is not None:
            await asyncio.to_thread(_unlock, connection, self.run_id)

    def _release_late(self, locking: asyncio.Future[Connection]) -> None:
        if not locking.cancelled() and locking.exception() is None:
            threading.Thread(
                target=_unlock, args=(locking.result(), self.run_id), daemon=True
            ).start()

    async def __aenter__(self) -> RunClaim:
        await self.acquire()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.release()


def _lock(engine: Engine, run_id: str) -> Connection:
    """Take the advisory lock on a connection of its own, outside any
    transaction, and return that connection."""
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        taken = connection.execute(_LOCK, {"run_id": run_id}).scalar()
    except BaseException:
        connection.close()
        raise
    if not taken:
        connection.close()
        raise RunClaimed(run_id)
    return connection


def _unlock(connection: Connection, run_id: str) -> None:
    try:
        connection.execute(_UNLOCK, {"run_id": run_id})
    except Exception:
        # Closing the database session releases its locks.
        logger.warning("Failed to release the claim on run %s", run_id, exc_info=True)
        connection.invalidate()
    finally:
        connection.close()


# --------------------------------------------------------------------------
# The continue doors
# --------------------------------------------------------------------------

_CONTINUE = re.compile(r"/(agents|teams)/([^/]+)/runs/([^/]+)/continue/?$")
_MCP = re.compile(r"/mcp/?$")
_ANSWERS = {"agents": "tools", "teams": "requirements"}
_IN_FLIGHT = ("PENDING", "RUNNING")


class ContinueClaimMiddleware:
    """Claim the run for the whole of a continue request; refuse a second one.

    Handles ``POST .../(agents|teams)/{id}/runs/{run_id}/continue`` and a
    ``POST /mcp`` that calls ``continue_run`` for an agent or team run. The run
    is claimed only when it exists and the caller may read it (agno's data
    scope: the caller owns it, or the caller is unscoped); otherwise the
    request passes on and agno answers it, so a refusal never tells a caller
    about another caller's run.

    A continue that answers requirements is also refused while the stored run
    is PENDING or RUNNING: a background continue keeps running after its
    client leaves, and its claim ends with the request.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        rest = _CONTINUE.search(path)
        if rest is None and _MCP.search(path) is None:
            await self.app(scope, receive, send)
            return
        body, receive = await buffered(receive)
        target = await _rest_target(scope, body, rest) if rest else _mcp_target(body)
        if target is None:
            await self.app(scope, receive, send)
            return
        run_id, answers, refuse = target
        row = await run_in_threadpool(_readable_run, run_id, Request(scope))
        if row is None:
            await self.app(scope, receive, send)
            return
        if answers and str(row.get("status") or "").upper() in _IN_FLIGHT:
            await refuse(
                409,
                "run_running",
                f"Run {run_id} is running, so it waits on no requirements; "
                "read the run for its outcome.",
            )(scope, receive, send)
            return
        claim = RunClaim(run_id)
        try:
            await claim.acquire()
        except RunClaimed as exc:
            await refuse(409, "run_continue_in_progress", str(exc))(
                scope, receive, send
            )
            return
        try:
            await self.app(scope, receive, send)
        finally:
            await claim.release()


Refuse = Callable[[int, str, str], JSONResponse]


async def _rest_target(
    scope: Scope, body: bytes, match: re.Match[str]
) -> tuple[str, bool, Refuse]:
    kind, _, run_id = match.groups()
    answers = await form_field(scope, body, _ANSWERS[kind])
    return unquote(run_id), _answers(answers), _rest_refusal


def _rest_refusal(status: int, error_id: str, detail: str) -> JSONResponse:
    return ApiError(status, error_id, detail).response()


def _mcp_target(body: bytes) -> tuple[str, bool, Refuse] | None:
    """The run a JSON-RPC ``tools/call`` of ``continue_run`` names, for an
    agent or team run."""
    message = json_object(body)
    if message is None or message.get("method") != "tools/call":
        return None
    params = message.get("params")
    if not isinstance(params, dict) or params.get("name") != "continue_run":
        return None
    arguments = params.get("arguments")
    if not isinstance(arguments, dict) or arguments.get("workflow_id"):
        return None
    run_id = arguments.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return None
    answers = arguments.get("requirements")

    def refusal(status: int, error_id: str, detail: str) -> JSONResponse:
        # A tool that cannot run answers as a tool error, as FastMCP does.
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "result": {
                    "content": [{"type": "text", "text": f"{error_id}: {detail}"}],
                    "isError": True,
                },
            }
        )

    return run_id, bool(answers), refusal


def _answers(field: str | None) -> bool:
    if not field:
        return False
    try:
        return bool(json.loads(field))
    except ValueError:
        return False  # agno answers the malformed request


def _readable_run(run_id: str, request: Request) -> dict[str, Any] | None:
    """The stored row of ``run_id`` when the caller may read it, else None."""
    try:
        user_id = get_scoped_user_id(request)
    except HTTPException:
        return None  # agno refuses the caller itself
    row = get_postgres_db().get_run(run_id, deserialize=False)
    if not isinstance(row, dict):
        return None
    if user_id is not None and row.get("user_id") != user_id:
        return None
    return row
