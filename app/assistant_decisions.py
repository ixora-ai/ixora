"""Decision rows for the schedule changes Ixora Assistant makes from the chat.

agno 3.3's ``ScheduleControlTools`` (``pause_schedule``, ``resume_schedule``,
``delete_schedule``, ``run_routine``) and its Routine auto-accept tool change
or run a schedule or a Company Routine by calling the API handlers agno
publishes on the
``AgentOS`` (``_schedule_api_*``, ``_routine_api_*``) with a request built in
the process, not over HTTP. No gate records those calls, while the same
change over REST has its row (agno's route gate, or
:class:`auth.caller.CallerMiddleware`). This module writes the row the REST
call would have:

- each handler call with a request built in the process (no route matched
  it) records ``access.allowed``, or ``access.denied`` when the handler
  refuses: a ``PermissionError`` such as Ixora's ``not_owner``, or a 401 or
  403. The REST routes call the same handlers with their own request, which
  is already recorded, so those are left alone;
- a change the tool refuses before any handler, for a scope the person lacks
  or a Company schedule only an admin may change, records ``access.denied``,
  and so does a Routine run that ``run_routine`` refuses for a scope the
  person lacks.
  The Routine auto-accept tools check the person's scopes before they read
  the Routine (``CompanyTaskTools._named_routine``); that refusal records
  ``access.denied`` (``insufficient_scope``) for the Routine's ``PATCH``.

A row's actor is the person in the chat, its target the route the call
stands for with :data:`ASSISTANT` after it, for example
``POST /company/routines/<id>/pause [Ixora Assistant]``, and its required
scopes that route's. The token reference is the chat token's ``jti``.

Installed by :func:`install_assistant_decisions` with Company, which brings
Ixora Assistant. The boot stops when a patched agno symbol is missing.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from agno.os.authz.audit import arecord_decision
from fastapi import HTTPException
from starlette.requests import Request

from auth.decisions import required_scopes
from auth.scopes import ADMIN_SCOPE, route_policy

# The mark a decision row of Ixora Assistant's tools carries in its target.
ASSISTANT = "[Ixora Assistant]"

_SCHEDULE_HANDLERS = (
    "_schedule_api_disable",
    "_schedule_api_enable",
    "_schedule_api_delete",
)
_RECORDED = "_ixora_recorded"

# One schedule tool call: what it found, and whether it reached a handler.
_tool_call: ContextVar[dict[str, Any] | None] = ContextVar(
    "assistant_schedule_call", default=None
)


async def _record(
    app: Any,
    method: str,
    path: str,
    *,
    allowed: bool,
    principal: Any,
    scopes: Any,
    claims: Any,
    required: list[str] | None = None,
    reason: str | None = None,
) -> None:
    await arecord_decision(
        app,
        allowed=allowed,
        target=f"{method} {path} {ASSISTANT}",
        principal=principal,
        required_scopes=required
        if required is not None
        else required_scopes(route_policy(method, path)),
        scopes=scopes,
        claims=claims,
        reason=reason,
    )


def _built_request(arguments: tuple[Any, ...]) -> Request | None:
    """The handler call's request when it was built in the process: a
    request a route matched carries its endpoint."""
    for argument in arguments:
        if isinstance(argument, Request):
            return None if "endpoint" in argument.scope else argument
    return None


def recorded(handler: Any) -> Any:
    """``handler``, recording each call made with a request built in the
    process (see the module docs)."""

    @functools.wraps(handler)
    async def call(*args: Any, **kwargs: Any) -> Any:
        request = _built_request((*args, *kwargs.values()))
        if request is None:
            return await handler(*args, **kwargs)
        if (seen := _tool_call.get()) is not None:
            seen["reached"] = True
        allowed, reason = True, None
        try:
            return await handler(*args, **kwargs)
        except PermissionError as exc:
            allowed, reason = False, getattr(exc, "error_id", None)
            raise
        except HTTPException as exc:
            allowed = exc.status_code not in (401, 403)
            raise
        finally:
            state = request.scope["state"]
            await _record(
                request.app,
                request.method,
                request.url.path,
                allowed=allowed,
                principal=state.get("user_id"),
                scopes=state.get("scopes"),
                claims=state.get("claims"),
                reason=reason,
            )

    setattr(call, _RECORDED, True)
    return call


def _recorded_schedule_router(function: Callable[..., Any]) -> Callable[..., Any]:
    """agno's schedule router build, which publishes the handlers of
    :data:`_SCHEDULE_HANDLERS` on the ``AgentOS``: each is wrapped with
    :func:`recorded`."""

    @functools.wraps(function)
    def get_schedule_router(*args: Any, **kwargs: Any) -> Any:
        router = function(*args, **kwargs)
        agent_os = kwargs.get("agent_os")
        if agent_os is None or kwargs.get("managed_by") is not None:
            return router  # agno publishes no handler from this build
        for name in _SCHEDULE_HANDLERS:
            handler = getattr(agent_os, name, None)
            if not inspect.iscoroutinefunction(handler):
                raise RuntimeError(
                    f"agno's schedule router no longer sets AgentOS.{name}, so "
                    "Ixora Assistant's schedule changes would not be recorded."
                )
            if not getattr(handler, _RECORDED, False):
                setattr(agent_os, name, recorded(handler))
        return router

    return get_schedule_router


def _found(function: Callable[..., Any]) -> Callable[..., Any]:
    """``ScheduleControlTools._find``, keeping what it found for
    :func:`_refusals_recorded`."""

    @functools.wraps(function)
    async def find(self: Any, caller: Any, *args: Any, **kwargs: Any) -> Any:
        found = await function(self, caller, *args, **kwargs)
        if (seen := _tool_call.get()) is not None:
            # The first is the schedule the call acts on; a delete's
            # confirmation step can look up its confirmed name after it.
            seen.setdefault("found", (caller, found))
        return found

    return find


def _refusals_recorded(function: Callable[..., Any]) -> Callable[..., Any]:
    """``ScheduleControlTools._change``, recording a change it refuses before
    any handler because the person lacks a scope, or because only an admin
    changes a Company schedule. A delete's confirmation step (``prepare``)
    refuses these before the person is asked, so its refusal is recorded;
    the details it hands the confirmation are not."""
    from agno.os.manager.schedule_control import _kind

    @functools.wraps(function)
    async def change(self: Any, action: str, *args: Any, **kwargs: Any) -> Any:
        seen: dict[str, Any] = {}
        token = _tool_call.set(seen)
        try:
            result = await function(self, action, *args, **kwargs)
        finally:
            _tool_call.reset(token)
        if "found" not in seen or seen.get("reached") or not isinstance(result, str):
            return result
        caller, (schedule, route, _, denied) = seen["found"]
        kind = _kind(schedule)
        if (kind, action) in (("automation", "delete"), ("company", "resume")):
            return result  # no one may; not a permission refusal
        if kind in ("company", "automation") and not caller.admin:
            required, reason = [ADMIN_SCOPE], "admin_only"
        elif denied:
            required, reason = list(denied), None
        else:
            return result  # a stale delete confirmation
        await _record_refusal(caller, route, required, reason)
        return result

    return change


async def _record_refusal(
    caller: Any, route: Any, required: list[str], reason: str | None
) -> None:
    """The ``access.denied`` row of a tool call refused before any handler."""
    context = getattr(caller.authority, "context", None)
    await _record(
        caller.app,
        *route.method_path,
        allowed=False,
        principal=caller.user_id,
        scopes=getattr(context, "scopes", None),
        claims=getattr(context, "claims", None),
        required=required,
        reason=reason,
    )


def _run_refusals_recorded(function: Callable[..., Any]) -> Callable[..., Any]:
    """``ScheduleControlTools._run`` (``run_routine``), recording a run it
    refuses before the handler because the person lacks a scope. The
    handler's own call, owner refusal included, is recorded by
    :func:`recorded`."""

    @functools.wraps(function)
    async def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen: dict[str, Any] = {}
        token = _tool_call.set(seen)
        try:
            result = await function(self, *args, **kwargs)
        finally:
            _tool_call.reset(token)
        if "found" not in seen or seen.get("reached") or not isinstance(result, str):
            return result
        caller, (_, route, _, denied) = seen["found"]
        if denied:
            await _record_refusal(caller, route, list(denied), None)
        return result

    return run


def _scope_refusals_recorded(function: Callable[..., Any]) -> Callable[..., Any]:
    """``CompanyTaskTools._named_routine``, which the Routine auto-accept
    tools call first. It raises ``PermissionError`` only for a scope the
    person lacks, checked before it reads the Routine: that refusal records
    ``access.denied`` for the Routine's ``PATCH``, as the REST call's 403
    would be. Turning auto-accept on (a ``goal_name``) also needs
    ``goals:read``, so the row's required scopes name it."""

    @functools.wraps(function)
    async def named_routine(
        self: Any,
        agent_os: Any,
        authority: Any,
        user_id: Any,
        routine_id: str,
        routine_name: str,
        goal_name: Any,
    ) -> Any:
        try:
            return await function(
                self, agent_os, authority, user_id, routine_id, routine_name, goal_name
            )
        except PermissionError:
            request = self._routine_request(
                agent_os, authority, user_id, "PATCH", routine_id
            )
            state = request.scope["state"]
            required = required_scopes(route_policy("PATCH", request.url.path))
            await _record(
                request.app,
                request.method,
                request.url.path,
                allowed=False,
                principal=state.get("user_id"),
                scopes=state.get("scopes"),
                claims=state.get("claims"),
                required=required if goal_name is None else [*required, "goals:read"],
                reason="insufficient_scope",
            )
            raise

    return named_routine


def install_assistant_decisions() -> None:
    """Record Ixora Assistant's schedule changes (see the module docs), once
    per process. Raises ``RuntimeError`` when agno moved a patched symbol."""
    import agno.os.app as os_app
    from agno.os.manager import schedule_control
    from agno.os.manager.company_tasks import CompanyTaskTools
    from agno.os.manager.schedule_control import ScheduleControlTools

    if getattr(ScheduleControlTools, _RECORDED, False):
        return
    missing = [
        f"ScheduleControlTools.{name}"
        for name in ("_find", "_change", "_run")
        if not inspect.iscoroutinefunction(getattr(ScheduleControlTools, name, None))
    ]
    if not inspect.iscoroutinefunction(
        getattr(CompanyTaskTools, "_named_routine", None)
    ):
        missing.append("CompanyTaskTools._named_routine")
    if not callable(getattr(CompanyTaskTools, "_routine_request", None)):
        missing.append("CompanyTaskTools._routine_request")
    if not callable(getattr(os_app, "get_schedule_router", None)):
        missing.append("agno.os.app.get_schedule_router")
    if not callable(getattr(schedule_control, "_kind", None)):
        missing.append("agno.os.manager.schedule_control._kind")
    if missing:
        raise RuntimeError(
            "Ixora Assistant's schedule changes could not be recorded in the "
            f"decision log: agno no longer has {', '.join(missing)} as expected."
        )
    os_app.get_schedule_router = _recorded_schedule_router(os_app.get_schedule_router)  # type: ignore[attr-defined]
    ScheduleControlTools._find = _found(ScheduleControlTools._find)  # type: ignore[method-assign]
    ScheduleControlTools._change = _refusals_recorded(ScheduleControlTools._change)  # type: ignore[method-assign]
    ScheduleControlTools._run = _run_refusals_recorded(ScheduleControlTools._run)  # type: ignore[method-assign]
    CompanyTaskTools._named_routine = _scope_refusals_recorded(  # type: ignore[method-assign]
        CompanyTaskTools._named_routine
    )
    setattr(ScheduleControlTools, _RECORDED, True)
