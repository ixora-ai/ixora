"""One continue at a time for each agent or team run.

agno continues a paused run without claiming it first. Two continues of one
run that arrive together both read it PAUSED with its confirmed calls not yet
run, and both execute those calls. A sequential repeat is safe: agno keeps a
call that already has a result and does not run it again.

:class:`RunClaim` claims a run for the duration of one continue:

- On Postgres (every deployment): a session-level advisory lock keyed on the
  run id, taken with ``pg_try_advisory_lock`` on a connection held until the
  continue ends. It holds across API processes, and Postgres releases it if
  the process dies. The connections come from a pool of their own
  (:data:`CLAIM_CONNECTIONS` per process), so claims never take connections
  from the request pool; when it is full, a claim is refused with
  :class:`ClaimsBusy`.
- On any other database (the test suite's SQLite): a set in this process.

One person holds at most :data:`CLAIMS_PER_PERSON` claims at once in a
process, so one person's continues cannot take the whole pool; a claim over
that is refused with :class:`TooManyClaims`. The person is the request's
principal (a service account counts as its owner), else the run's caller.

A claim is released when the continue ends, whether it ran, failed or was
refused, so a later continue of the same run can claim it again. A claim
taken where one on that run is already held (the same task, or a task it
started) is the held one.

Who claims:

- :class:`ContinueClaimMiddleware`, for the REST continue routes
  (``POST /agents/{id}/runs/{run_id}/continue`` and ``/teams/...``, streamed,
  non-streamed and background), including runs that rode the durable queue.
  A second continue of a claimed run is refused with 409
  ``run_continue_in_progress``, a claim over the person's cap with 429
  ``run_continue_limit``.
- :func:`install_continue_claim`, around agno's ``continue_paused_run``
  service: the MCP ``continue_run`` tool and the A2A continue. The claim is
  held where the continue executes, so it outlives an MCP request whose
  client left. A second continue is a tool error, or, sent to the same
  process over MCP, gets the first one's result (agno's ``_continue_once``).
- :mod:`app.assistant_approvals`, around each continue of a child run that
  Ixora Assistant approves or rejects (the service claim inside it is the
  same claim).
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any
from urllib.parse import unquote

from agno.agent import Agent
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.services import runs as run_service
from agno.team import Team
from agno.workflow import Workflow
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, form_field
from app.errors import ApiError
from app.queued_runs import (
    CONTINUING,
    ContinueRefused,
    hand_over_answers,
    settled,
    ticket_status,
)
from auth.context import current_principal
from db.session import get_postgres_db
from runtime.override import RunRoute, run_route

logger = logging.getLogger(__name__)

_LOCK = text(
    "SELECT pg_try_advisory_lock(hashtext('ixora.continue_run'), hashtext(:run_id))"
)
_UNLOCK = text(
    "SELECT pg_advisory_unlock(hashtext('ixora.continue_run'), hashtext(:run_id))"
)
_HELD_HERE: set[str] = set()
_HELD_HERE_LOCK = threading.Lock()
# The runs the current task holds a claim on.
_HELD_BY_TASK: ContextVar[frozenset[str]] = ContextVar(
    "ixora_run_claims", default=frozenset()
)

#: Claims (continues in flight) one API process can hold on Postgres. An Ixora
#: Assistant approval holds two: its own run's and the child run's.
CLAIM_CONNECTIONS = 20
_CLAIM_WAIT_SECONDS = 1
#: Claims one person can hold at once in one API process: four Ixora
#: Assistant approvals, or eight plain continues, in flight together.
CLAIMS_PER_PERSON = 8
_HELD_BY_PERSON: Counter[str] = Counter()


class RunClaimed(Exception):
    """Another continue of the run holds its claim."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            f"Run {run_id} is already being continued by another request. Wait "
            "for that continue to finish, then read the run: its calls run once."
        )


class ClaimsBusy(Exception):
    """Every claim connection of this process is held."""

    def __init__(self) -> None:
        super().__init__(
            "This server is continuing as many runs as it can at once. Retry the "
            "continue in a moment: nothing of this run was continued."
        )


class TooManyClaims(ClaimsBusy):
    """The person holds :data:`CLAIMS_PER_PERSON` claims already."""

    def __init__(self) -> None:
        Exception.__init__(
            self,
            f"You are continuing {CLAIMS_PER_PERSON} runs at once, the most one "
            "person can. Retry when one of them finishes: nothing of this run "
            "was continued.",
        )


class RunClaim:
    """The claim on ``run_id`` for the request's person, else ``user_id``
    (outside a request, as in agno's queue worker): :meth:`acquire`
    raises :class:`RunClaimed` when another continue holds it,
    :class:`TooManyClaims` when the person holds as many claims as they can,
    and :class:`ClaimsBusy` when this process holds as many claims as it can;
    :meth:`release` gives it back. Also an async context manager."""

    def __init__(self, run_id: str, user_id: str | None = None) -> None:
        self.run_id = run_id
        principal = current_principal.get()
        self.user_id = principal.name if principal is not None else user_id
        self._counted: str | None = None
        self._connection: Connection | None = None
        self._held_here = False
        self._held_before: frozenset[str] | None = None

    async def acquire(self) -> None:
        held = _HELD_BY_TASK.get()
        if self.run_id in held:
            return  # this task's own claim
        self._count()
        try:
            await self._take()
        except BaseException:
            self._uncount()
            raise
        self._held_before = held
        _HELD_BY_TASK.set(held | {self.run_id})

    def _count(self) -> None:
        user = self.user_id
        if user is None:
            return
        with _HELD_HERE_LOCK:
            if _HELD_BY_PERSON[user] >= CLAIMS_PER_PERSON:
                raise TooManyClaims()
            _HELD_BY_PERSON[user] += 1
        self._counted = user

    def _uncount(self) -> None:
        user, self._counted = self._counted, None
        if user is not None:
            with _HELD_HERE_LOCK:
                _HELD_BY_PERSON[user] -= 1
                if _HELD_BY_PERSON[user] <= 0:
                    del _HELD_BY_PERSON[user]

    async def _take(self) -> None:
        engine = getattr(get_postgres_db(), "db_engine", None)
        if not isinstance(engine, Engine) or engine.dialect.name != "postgresql":
            with _HELD_HERE_LOCK:
                if self.run_id in _HELD_HERE:
                    raise RunClaimed(self.run_id)
                _HELD_HERE.add(self.run_id)
            self._held_here = True
        else:
            locking = asyncio.get_running_loop().run_in_executor(
                None, _lock, _claims_engine(engine), self.run_id
            )
            try:
                self._connection = await asyncio.shield(locking)
            except asyncio.CancelledError:
                # The thread may still take the lock: give it back when it does.
                locking.add_done_callback(self._release_late)
                raise
            except PoolTimeout:
                raise ClaimsBusy() from None

    async def release(self) -> None:
        if self._held_before is not None:
            _HELD_BY_TASK.set(self._held_before)
            self._held_before = None
        if self._held_here:
            with _HELD_HERE_LOCK:
                _HELD_HERE.discard(self.run_id)
            self._held_here = False
        self._uncount()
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


@functools.cache
def _claims_engine(engine: Engine) -> Engine:
    """The pool claims take their connections from, on ``engine``'s database:
    at most :data:`CLAIM_CONNECTIONS`, waiting :data:`_CLAIM_WAIT_SECONDS` for
    one before the claim is refused."""
    return create_engine(
        engine.url,
        pool_pre_ping=True,
        pool_size=CLAIM_CONNECTIONS,
        max_overflow=0,
        pool_timeout=_CLAIM_WAIT_SECONDS,
    )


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
_ANSWERS = {"agents": "tools", "teams": "requirements"}
_IN_FLIGHT = ("PENDING", "RUNNING")


def _in_flight_detail(run_id: str, status: str) -> str:
    return (
        f"Run {run_id} is stored as {status}, so its requirements cannot be "
        "answered now. If a continue of it is executing, read the run when it "
        "finishes. If nothing is executing (the process that continued it "
        "stopped), send a continue with no answers: it resumes the run from "
        "its stored state, runs a call stored as confirmed that has no result, "
        "and rejects each call still waiting for a confirmation. A run that rode "
        "the durable queue resumes on a queue worker, and the continue answers "
        "202 with status PENDING when no worker starts it within 30 seconds."
    )


def _in_flight(row: dict[str, Any] | None) -> str | None:
    status = str((row or {}).get("status") or "").upper()
    return status if status in _IN_FLIGHT else None


class ContinueClaimMiddleware:
    """Claim the run for the whole of a REST continue request; refuse a
    second one.

    Handles ``POST .../(agents|teams)/{id}/runs/{run_id}/continue``. The run
    is claimed only when it exists and the caller may read it (agno's data
    scope: the caller owns it, or the caller is unscoped); otherwise the
    request passes on and agno answers it, so a refusal never tells a caller
    about another caller's run.

    A continue that answers requirements is also refused while the run, read
    under the claim, is stored as PENDING or RUNNING: a background continue
    keeps running after its client leaves, and its claim ends with the
    request.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        match = _CONTINUE.search(scope["path"])
        if match is None:
            await self.app(scope, receive, send)
            return
        body, receive = await buffered(receive)
        kind, _, run_id = match.groups()
        run_id = unquote(run_id)
        answers = _answers(await form_field(scope, body, _ANSWERS[kind]))
        request = Request(scope)
        if await run_in_threadpool(_readable_run, run_id, request) is None:
            await self.app(scope, receive, send)
            return
        claim = RunClaim(run_id, getattr(request.state, "user_id", None))
        try:
            await claim.acquire()
        except RunClaimed as exc:
            await _refuse(409, "run_continue_in_progress", str(exc))(
                scope, receive, send
            )
            return
        except TooManyClaims as exc:
            await _refuse(429, "run_continue_limit", str(exc), retry_after=True)(
                scope, receive, send
            )
            return
        except ClaimsBusy as exc:
            await _refuse(503, "run_continue_busy", str(exc), retry_after=True)(
                scope, receive, send
            )
            return
        try:
            # Read again under the claim: a continue that held it before may
            # have left a background continue running.
            row = await run_in_threadpool(_readable_run, run_id, request)
            status = _in_flight(row) if answers else None
            if status is not None:
                await _refuse(409, "run_running", _in_flight_detail(run_id, status))(
                    scope, receive, send
                )
                return
            await self.app(scope, receive, send)
        finally:
            await claim.release()


def _refuse(
    status: int, error_id: str, detail: str, retry_after: bool = False
) -> JSONResponse:
    headers = {"Retry-After": "1"} if retry_after else None
    return ApiError(status, error_id, detail, headers=headers).response()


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


# --------------------------------------------------------------------------
# agno's continue service (MCP continue_run, A2A)
# --------------------------------------------------------------------------


ContinueService = Callable[..., Awaitable[Any]]


def claimed(continue_paused_run: ContinueService) -> ContinueService:
    """``continue_paused_run`` with the run claimed while it executes, for an
    agent or team run.

    agno's service refuses a run that rode the durable queue. Its answers go
    to its ticket instead, and a queue worker continues it. The claim is held
    for the hand-over alone, since the ticket takes one continue; then the
    call waits for the run, and returns it as stored, still running if it is.
    """

    @functools.wraps(continue_paused_run)
    async def claimed_continue(component: Any, *, run_id: str, **kwargs: Any) -> Any:
        if isinstance(component, Workflow):
            return await continue_paused_run(component, run_id=run_id, **kwargs)
        try:
            async with RunClaim(run_id, kwargs.get("user_id")):
                if kwargs.get("requirements"):
                    row = await asyncio.to_thread(
                        get_postgres_db().get_run, run_id, deserialize=False
                    )
                    status = _in_flight(row if isinstance(row, dict) else None)
                    if status is not None:
                        raise ContinueRefused(
                            "run_running", _in_flight_detail(run_id, status)
                        )
                route = None
                if not isinstance(component, Team):
                    route = await _continue_route(component, run_id, kwargs)
                if not await _handed_over(component, run_id, kwargs):
                    reset = run_route.set(route)
                    CONTINUING.add(run_id)
                    try:
                        return await continue_paused_run(
                            component, run_id=run_id, **kwargs
                        )
                    finally:
                        CONTINUING.discard(run_id)
                        run_route.reset(reset)
        except RunClaimed as exc:
            raise ContinueRefused("run_continue_in_progress", str(exc)) from None
        except TooManyClaims as exc:
            raise ContinueRefused("run_continue_limit", str(exc)) from None
        except ClaimsBusy as exc:
            raise ContinueRefused("run_continue_busy", str(exc)) from None
        session_id, user_id = kwargs.get("session_id"), kwargs.get("user_id")
        run = await settled(component, run_id, session_id, user_id)
        if run is None:
            run = await component.aget_run_output(
                run_id=run_id, session_id=session_id, user_id=user_id
            )
        return run

    claimed_continue.__ixora_claimed__ = True  # type: ignore[attr-defined]
    return claimed_continue


async def _handed_over(component: Any, run_id: str, kwargs: dict[str, Any]) -> bool:
    """Whether the run's queue ticket took the answers of this continue."""
    if not isinstance(component, (Agent, Team)):
        return False
    requirements = kwargs.get("requirements")
    if not requirements:
        if await ticket_status(run_id) == "paused":
            raise ContinueRefused(
                "run_needs_answers",
                f"Run {run_id} waits for a decision. Send its requirements with "
                "an answer in each one.",
            )
        return False
    # agno's service makes this check for a run it continues itself.
    await run_service._refuse_a_replayed_answer(
        component,  # type: ignore[arg-type]
        run_id,
        kwargs.get("session_id"),
        kwargs.get("user_id"),
        requirements,
    )
    parsed = run_service.parse_run_requirements(requirements) or []
    if not await hand_over_answers(component, run_id, parsed):
        return False
    if (accepted := kwargs.get("on_accepted")) is not None:
        accepted()
    return True


async def _continue_route(
    agent: Any, run_id: str, kwargs: dict[str, Any]
) -> RunRoute | None:
    """The route an agent run paused on, which the REST continue's guard
    publishes: without it an overridden Toolbox run would continue on the
    agent's own process and every call would be refused. Raises
    :class:`ContinueRefused` when the run's override connection is gone or
    its owner is disabled."""
    from runtime.guard import continue_route

    refusal, route = await asyncio.to_thread(
        continue_route,
        str(agent.id),
        run_id,
        kwargs.get("session_id"),
        kwargs.get("user_id"),
    )
    if refusal is not None:
        raise ContinueRefused(refusal.error_id, refusal.detail)
    return route


def install_continue_claim() -> None:
    """Claim every continue through agno's ``continue_paused_run`` service.

    agno's MCP ``continue_run`` tool and A2A continue look the service up on
    its module when they run, so replacing it there covers both.
    """
    if not getattr(run_service.continue_paused_run, "__ixora_claimed__", False):
        setattr(  # noqa: B010 — a module attribute agno looks up at call time
            run_service,
            "continue_paused_run",
            claimed(run_service.continue_paused_run),
        )
