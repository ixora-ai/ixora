"""Refuse runs that cannot run, and schedules that could not.

IBM i without a connection (:func:`_builtin_refusal`), first on a run, a
continue and a schedule create or retarget, for agents, teams and workflows:
a code-defined component with IBM i tools (the built-in team, its members)
runs on source ``system`` of the manifest agent ``ibmi-agent``, so while no
admin has applied it the run is refused with 409 ``connection_required``; a
stored agent with IBM i tools that no manifest defines, or a stored team or
workflow that carries the IBM i toolkit or runs such an agent, has no
connection and is refused with 409 ``agent_needs_conversion``.

A manifest agent's version (:func:`connection_refusal`), on a run, a continue
and a schedule, at the version that runs (the pinned one, the one a continued
run is stamped with, the one a team's or workflow's link pins, else the
current one), before its Toolbox child starts (:func:`toolbox.runtime.
run_refusal`): an ixora/v2 version is 409 ``agent_needs_conversion``; an
ixora/v3 version applied before its sources, or the source of each IBM i
tool, were stored is 409 ``agent_needs_apply``; a source whose connection was
removed is 409 ``source_connection_gone``; and a source whose connection's
owner is disabled is 409 ``connection_owner_disabled``.

An agent run may pick its model (form field ``model``): a model not in the
instance catalog, or one that cannot be built, is refused with 400
``model_not_in_catalog`` / ``model_unavailable``. Otherwise the field is taken
out of the body before agno reads it (agno would pass it on to the agent's
``arun``), and :data:`runtime.models.run_model` carries the model for the
request (``app._agent_load`` puts it on agno's per-request copy of the agent).
A background run (``background=true``) while agno's durable queue worker is up
runs in that worker, outside the request, so a ``model`` there is refused with
400 ``model_not_supported_in_background``; one that uploads files is not
refused, as agno runs it in-process (media do not ride the queue). The
scheduler always sends ``background=true``, so a schedule whose payload names
a ``model`` for an agent run is refused the same way when it is created or
its payload changes. An agent run's body is read, and replayed to agno.

Override (:mod:`runtime.override`): an agent run may name other connections
for its sources (form field ``connections``, a JSON object from source name to
connection name). The field is taken out of the body before agno reads it,
checked (:func:`runtime.override.route_for`) against the version the run
loads, and published in :data:`runtime.override.run_route` for the agent's
pre-hook to record. A
background run, a team or workflow run and a continue take no
``connections`` (400 ``override_not_supported``); a schedule whose payload
names them is refused when it is created or its payload changes (403
``override_people_only``). A continue of an agent run checks the connections
the run paused on and publishes them the same way
(:func:`runtime.override.continue_refusal`).

Evals: ``POST /eval-runs`` with both ``model_id`` and ``model_provider`` runs
the agent or team on that model, which agno builds as
``<provider>:<model_id>`` lowercased. That model must be in the instance
catalog, else 400 ``model_not_in_catalog``. The body is read and replayed.

Schedules: ``POST /schedules``, and ``PATCH /schedules/{id}`` that sets the
endpoint or method, are refused as a run would be when the schedule then
POSTs to the run endpoint of a component that cannot run. The endpoint is
percent-decoded first, as the server decodes the path the schedule fires at.
The stored schedule and the agent are read as agno's schedule routes read
them, scoped to the caller, so another caller's schedule or draft passes and
agno answers. The request body is read here and replayed to agno.

A caller never chooses a run's id: agno passes every undeclared form field of a
run route to the run (``get_request_kwargs``), and stores a run row on its
``run_id`` alone, so a chosen id overwrote another user's row (a Company
Task's next id is predictable). :func:`_drop_caller_run_ids` adds ``run_id`` to
the options agno drops from a caller's form, on every run route, the
scheduler's loopback included. Continue routes take the id from the path.

Toolbox (:func:`toolbox.runtime.run_refusal`): a new or continued run of an
agent, or of a stored team or workflow, takes a lease on each Toolbox process
it needs and publishes the leases (:data:`toolbox.runtime.guard_leases`) for
the agents' pre-hooks to adopt; a lease no run adopted is released when the
request ends. A run whose process cannot start is refused with 502
``toolbox_unavailable`` (501 ``toolbox_not_installed``, 503
``toolbox_at_capacity`` with ``Retry-After: 5`` at the ceiling) before agno
loads it, because agno would run on without the tools. An agent run that
overrides a Toolbox source, and the continue of one, lease the ``override``
process of the route's connections. A run that
would load an agent at a version whose Toolbox sources or tools differ from
the current ones is refused with 409 ``sources_changed``: a run pinned with
``version`` (read as agno reads the field), a continued run stamped with a
version (agno continues it there), and a team member or workflow step whose
link pins such a version, or a version whose tools of any kind differ
(:func:`toolbox.runtime.pin_blocked`). The body of a team or workflow run, and of every
continue, is read and replayed to agno. An agent, team or workflow the caller
may not see passes, and agno answers 404.

Members (:func:`member_refusal`): a run or a continue of a stored team, at
the version it loads, is refused with 403 ``member_run_denied`` unless the
caller also holds ``agents:<id>:run`` for every stored agent the team runs
(nested teams' members included), so a role limited to named agents cannot
run another agent through a team over REST (a team run over ``/mcp``, A2A or
Ixora Assistant does not pass this middleware). The scopes are the ones the caller acts
with (:func:`auth.context.caller_scopes`): a scheduled run's are its owner's.
A code-defined team (the built-in IBM i team) and agno's manager team
(Ixora Assistant, ``superagent``) are not checked here.

Refusals of an agent carry ``agent``. Paths may carry a mount prefix, for an
app mounted under a path prefix. Whatever passes here, each tool call still
resolves its own connection (:mod:`runtime.resolve`), against the version
that actually runs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote
from uuid import UUID

from agno.db.schemas.scheduler import RUN_ENDPOINT_RE
from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import (
    buffered,
    form_field,
    form_has_file,
    json_object,
    without_form_field,
)
from app.errors import ApiError
from auth.context import caller_scopes
from db.session import get_postgres_db
from runtime.agents import (
    ConnectionRequired,
    code_carries_ibmi,
    code_components,
    code_ibmi_runners,
    is_manifest_managed,
    ixora_metadata,
    stored_agent,
)
from runtime.models import (
    ModelNotInCatalog,
    ModelUnavailable,
    catalog_model,
    catalog_model_ids,
    run_model,
)
from runtime.override import FIELD as OVERRIDE_FIELD
from runtime.override import (
    RunRoute,
    continue_refusal,
    not_supported,
    parse,
    route_for,
    run_route,
)
from toolbox.runtime import guard_leases
from toolbox.supervisor import Lease


def _drop_caller_run_ids() -> None:
    """Drop a caller's ``run_id`` form field like agno's own internal options.
    Stops the boot if agno no longer reads them that way."""
    import inspect

    from agno.os import utils

    options = getattr(utils, "INTERNAL_RUN_OPTIONS", None)
    reader = getattr(utils, "get_request_kwargs", None)
    if not isinstance(options, frozenset) or "INTERNAL_RUN_OPTIONS" not in (
        inspect.getsource(reader) if callable(reader) else ""
    ):
        raise RuntimeError(
            "agno.os.utils.get_request_kwargs no longer drops INTERNAL_RUN_OPTIONS: "
            "a caller could choose a run's id (runtime.guard)"
        )
    utils.INTERNAL_RUN_OPTIONS = options | {"run_id"}


_drop_caller_run_ids()

_RUNS = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs/?$")
_CONTINUE = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs/([^/]+)/continue/?$")
_EVAL_RUNS = re.compile(r"/eval-runs/?$")
_SCHEDULES = re.compile(r"/schedules(?:/(?P<id>[^/]+))?/?$")


class RunGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refusal: ApiError | None = None
        chosen: tuple[str, Any] | None = None
        route: RunRoute | None = None
        leases: dict[str, Lease] = {}
        if scope["type"] == "http":
            method, path = scope["method"], scope["path"]
            runs = _RUNS.search(path) if method == "POST" else None
            schedules = _SCHEDULES.search(path)
            if runs is not None:
                kind, component_id = runs.groups()
                refusal = await run_in_threadpool(
                    _builtin_refusal, kind, component_id, scope
                )
                if kind == "agents":
                    body, receive = await buffered(receive)
                    model = await form_field(scope, body, "model")
                    requested = await form_field(scope, body, OVERRIDE_FIELD)
                    taken = tuple(
                        name
                        for name, value in (
                            ("model", model),
                            (OVERRIDE_FIELD, requested),
                        )
                        if value is not None
                    )
                    if taken:
                        scope, receive = without_form_field(scope, body, taken, receive)
                    if model and await _queued(scope, body):
                        refusal = ApiError(
                            400,
                            "model_not_supported_in_background",
                            "A background run executes in the durable queue's "
                            "worker, which runs the agent's own model. Drop the "
                            "model, or run in the foreground.",
                        )
                    elif model:
                        try:
                            built = await run_in_threadpool(catalog_model, model)
                        except ModelNotInCatalog as exc:
                            refusal = ApiError(400, "model_not_in_catalog", str(exc))
                        except ModelUnavailable as exc:
                            refusal = ApiError(400, "model_unavailable", str(exc))
                        else:
                            chosen = (component_id, built)
                    version = await form_field(scope, body, "version")
                    if refusal is None and requested is not None:
                        if await _background(scope, body):
                            refusal = not_supported(
                                "A background run takes no connections: run in "
                                "the foreground to name other connections."
                            )
                        else:
                            refusal, route = await run_in_threadpool(
                                _override_route,
                                component_id,
                                version,
                                requested,
                                scope,
                            )
                    if refusal is None:
                        refusal, leases = await run_in_threadpool(
                            _toolbox_refusal,
                            kind,
                            component_id,
                            version,
                            scope,
                            None if route is None else route.overrides,
                        )
                elif refusal is None:
                    body, receive = await buffered(receive)
                    if await form_field(scope, body, OVERRIDE_FIELD) is not None:
                        refusal = not_supported(
                            f"A {kind[:-1]} run takes no connections: only an "
                            "agent's run can name other connections."
                        )
                    else:
                        version = await form_field(scope, body, "version")
                        refusal = await run_in_threadpool(
                            _member_refusal, kind, component_id, scope, version
                        )
                        if refusal is None:
                            refusal, leases = await run_in_threadpool(
                                _toolbox_refusal, kind, component_id, version, scope
                            )
            elif method == "POST" and (resumed := _CONTINUE.search(path)):
                kind, component_id, run_id = resumed.groups()
                body, receive = await buffered(receive)
                session_id = await form_field(scope, body, "session_id")
                if await form_field(scope, body, OVERRIDE_FIELD) is not None:
                    refusal = not_supported(
                        "A continue takes no connections: a paused run continues "
                        "on the connections it paused on."
                    )
                else:
                    refusal = await run_in_threadpool(
                        _builtin_refusal, kind, component_id, scope
                    )
                if refusal is None and kind == "agents":
                    refusal, route = await run_in_threadpool(
                        _override_continue, component_id, run_id, session_id, scope
                    )
                if refusal is None:
                    refusal = await run_in_threadpool(
                        _member_refusal,
                        kind,
                        component_id,
                        scope,
                        None,
                        run_id,
                        session_id,
                    )
                if refusal is None:
                    refusal, leases = await run_in_threadpool(
                        _continue_refusal,
                        kind,
                        component_id,
                        run_id,
                        session_id,
                        scope,
                        None if route is None else route.overrides,
                    )
            elif method == "POST" and _EVAL_RUNS.search(path):
                body, receive = await buffered(receive)
                refusal = await run_in_threadpool(_eval_refusal, body)
            elif schedules is not None and (
                (method == "POST" and schedules["id"] is None)
                or (method == "PATCH" and schedules["id"] is not None)
            ):
                body, receive = await buffered(receive)
                refusal = await run_in_threadpool(
                    _schedule_refusal, body, schedules["id"], Request(scope)
                )
        if refusal is not None:
            await refusal.response()(scope, receive, send)
            return
        reset = run_model.set(chosen)
        reset_route = run_route.set(route)
        reset_leases = guard_leases.set(leases or None)
        try:
            await self.app(scope, receive, send)
        finally:
            guard_leases.reset(reset_leases)
            run_route.reset(reset_route)
            run_model.reset(reset)
            # A lease no run adopted (a background run takes its own).
            for lease in leases.values():
                if not lease.adopted:
                    lease.release()


def _scoped_user(scope: Scope) -> tuple[bool, str | None]:
    """agno's scoped user id for the request; ``(False, None)`` when agno's
    route refuses the caller itself."""
    try:
        return True, get_scoped_user_id(Request(scope))
    except HTTPException:
        return False, None


def _builtin_refusal(kind: str, component_id: str, scope: Scope) -> ApiError | None:
    """The IBM i refusal of a run or continue (module docs)."""
    known, user_id = _scoped_user(scope)
    if not known:
        return None
    return builtin_refusal(kind, component_id, user_id)


def builtin_refusal(
    kind: str, component_id: str, user_id: str | None
) -> ApiError | None:
    """409 ``connection_required`` when ``/{kind}/{component_id}`` is a
    code-defined component with IBM i tools and ``ibmi-agent`` is not
    applied; 409 ``agent_needs_conversion`` when it is, or runs, a stored
    component with IBM i tools that no manifest defines; else None.
    ``user_id`` is agno's scoped user id: a component that caller may not
    see passes, and agno answers 404."""
    from sources.service import builtin_connection

    runners: list[str] | None
    if kind == "agents":
        code = code_components(component_id)
        runners = [component_id for c in code if c.carries_ibmi] if code else None
    else:
        runners = code_ibmi_runners(kind, component_id)
    if runners is not None:
        if not runners:
            return None
        try:
            builtin_connection()
        except ConnectionRequired as exc:
            return ApiError(409, "connection_required", str(exc))
        return None
    unconverted = _unconverted(kind, component_id, user_id)
    if unconverted is None:
        return None
    if unconverted != component_id and code_carries_ibmi(unconverted):
        detail = (
            f"{kind[:-1].capitalize()} {component_id} runs the built-in "
            f"{unconverted}, which uses IBM i tools; a stored team or workflow "
            "cannot run a built-in IBM i component. Name an applied manifest "
            "agent in its place."
        )
    else:
        detail = (
            f"Agent {unconverted} uses IBM i tools without a sources: block. "
            "Write it as an ixora/v3 manifest and apply it."
        )
    return ApiError(409, "agent_needs_conversion", detail, agent=unconverted)


def _member_refusal(
    kind: str,
    component_id: str,
    scope: Scope,
    version: str | None = None,
    run_id: str | None = None,
    session_id: str | None = None,
) -> ApiError | None:
    """The per-member refusal (:func:`member_refusal`) of a team run, at the
    version it loads: the ``version`` form field of a new run, the version a
    continued run (``run_id``) is stamped with."""
    from toolbox.runtime import pinned_version, stamped_version

    if kind != "teams":
        return None
    known, user_id = _scoped_user(scope)
    if not known:
        return None
    at = (
        stamped_version(kind, run_id, session_id, user_id)
        if run_id is not None
        else pinned_version(version)
    )
    return member_refusal(
        component_id, at, user_id, caller_scopes(scope.get("state") or {})
    )


def member_refusal(
    team_id: str, version: int | None, user_id: str | None, scopes: list[str]
) -> ApiError | None:
    """403 ``member_run_denied`` when the stored team ``team_id``, at
    ``version`` (None: its current one), runs a stored agent the caller may
    not run: ``scopes`` (the caller's, :func:`auth.context.caller_scopes`)
    do not hold ``agents:<id>:run`` for it. None for a code-defined team
    (the built-in IBM i team), for agno's manager team, which has no stored
    row, and for a team the caller may not see (agno answers 404)."""
    from agno.team import Team

    from auth.scopes import holds
    from toolbox.runtime import runs_agents

    # Only a code-defined *team* runs in place of a stored row: a stored team
    # whose id matches a code-defined agent (a built-in team's member copy,
    # ``ibm-i-agent``) is loaded from the store and is checked like any other.
    if any(isinstance(c.obj, Team) for c in code_components(team_id)):
        return None
    db = get_postgres_db()
    team = db.get_component(team_id, user_id=user_id)
    if team is None or team.get("component_type") != "team":
        return None
    for agent_id, _ in runs_agents(team_id, version):
        member = db.get_component(agent_id)
        if member is None or member.get("component_type") != "agent":
            continue  # a code-defined component, refused or run as built in
        if not holds(scopes, f"agents:{agent_id}:run"):
            return ApiError(
                403,
                "member_run_denied",
                f"Team {team_id} runs agent {agent_id}, which you may not run: "
                f"running the team needs agents:{agent_id}:run as well as the "
                "team's run scope.",
                agent=agent_id,
            )
    return None


def _carries_ibmi(config: Any) -> bool:
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME

    tools = config.get("tools") if isinstance(config, dict) else None
    return any(
        isinstance(tool, dict) and tool.get("toolkit") == IBMI_TOOLKIT_NAME
        for tool in tools or []
    )


def _unconverted(kind: str, component_id: str, user_id: str | None) -> str | None:
    """The stored component with IBM i tools and no manifest that a run of
    ``/{kind}/{component_id}`` reaches (the component itself, or an agent of
    its current version), else None."""
    from toolbox.runtime import runs_agents

    if kind == "agents":
        current = stored_agent(component_id, user_id)
        if current is not None and current.carries_ibmi and not current.from_manifest:
            return component_id
        return None
    db = get_postgres_db()
    if db.get_component(component_id, user_id=user_id) is None:
        return None
    row = db.get_config(component_id)
    if _carries_ibmi((row or {}).get("config")):
        return component_id
    for agent_id, _ in runs_agents(component_id):
        current = stored_agent(agent_id)
        if current is None and code_carries_ibmi(agent_id):
            return agent_id
        if current is not None and current.carries_ibmi and not current.from_manifest:
            return agent_id
    return None


def _toolbox_refusal(
    kind: str,
    component_id: str,
    version: str | None,
    scope: Scope,
    overrides: Mapping[str, UUID] | None = None,
) -> tuple[ApiError | None, dict[str, Lease]]:
    """The Toolbox refusal of a new run (``version`` is its form field), or
    the leases taken for it (:func:`toolbox.runtime.run_refusal`)."""
    from toolbox.runtime import pinned_version, run_refusal

    known, user_id = _scoped_user(scope)
    if not known:
        return None, {}
    refused: tuple[ApiError | None, dict[str, Lease]] = run_refusal(
        kind, component_id, pinned_version(version), user_id, overrides
    )
    return refused


def _continue_refusal(
    kind: str,
    component_id: str,
    run_id: str,
    session_id: str | None,
    scope: Scope,
    overrides: Mapping[str, UUID] | None = None,
) -> tuple[ApiError | None, dict[str, Lease]]:
    """The Toolbox refusal of a continued run, on the version agno continues
    it on (the one stamped on the run, else the current one), or the leases
    taken for it."""
    from toolbox.runtime import run_refusal, stamped_version

    known, user_id = _scoped_user(scope)
    if not known:
        return None, {}
    version = stamped_version(kind, run_id, session_id, user_id)
    refused: tuple[ApiError | None, dict[str, Lease]] = run_refusal(
        kind, component_id, version, user_id, overrides
    )
    return refused


def _override_route(
    agent_id: str, version: str | None, requested: str, scope: Scope
) -> tuple[ApiError | None, RunRoute | None]:
    """The override an agent run asks for with ``connections``
    (:func:`runtime.override.route_for`), checked against the version the run
    loads: the pinned one, else the current one."""
    from auth.context import current_principal
    from toolbox.runtime import pinned_version

    known, user_id = _scoped_user(scope)
    if not known:
        return None, None
    try:
        names = parse(requested)
        if not names:
            return None, None
        stored = stored_agent(agent_id, user_id)
        config: Any = None if stored is None else stored.config
        pinned = pinned_version(version)
        if stored is not None and pinned is not None and pinned != stored.version:
            row = get_postgres_db().get_config(agent_id, version=pinned)
            config = (row or {}).get("config")
        return None, route_for(current_principal.get(), agent_id, config, names)
    except ApiError as exc:
        return exc, None


def _override_continue(
    agent_id: str, run_id: str, session_id: str | None, scope: Scope
) -> tuple[ApiError | None, RunRoute | None]:
    """A continued agent run's override (:func:`runtime.override.
    continue_refusal`), with the marker read from the paused run when the
    caller may read it."""

    known, user_id = _scoped_user(scope)
    if not known:
        return None, None
    return continue_route(agent_id, run_id, session_id, user_id)


def continue_route(
    agent_id: str, run_id: str, session_id: str | None, user_id: str | None
) -> tuple[ApiError | None, RunRoute | None]:
    """A continue of agent run ``run_id`` as ``user_id`` may read it: its
    refusal (:func:`runtime.override.continue_refusal`), else the route it
    paused on. The REST continue's guard and the claim around agno's
    ``continue_paused_run`` (MCP ``continue_run``, A2A) both use it."""
    from auth.context import current_principal

    metadata = _paused_run_metadata(run_id, session_id, user_id)
    return continue_refusal(agent_id, run_id, metadata, current_principal.get())


def _paused_run_metadata(
    run_id: str, session_id: str | None, user_id: str | None
) -> Any:
    """The stored metadata of agent run ``run_id`` in session ``session_id``
    as ``user_id`` may read it, else None."""
    from agno.db.base import SessionType

    if not session_id:
        return None
    session = get_postgres_db().get_session(
        session_id, session_type=SessionType.AGENT, user_id=user_id
    )
    get_run = getattr(session, "get_run", None)
    run = get_run(run_id) if callable(get_run) else None
    return getattr(run, "metadata", None)


_BOOL = TypeAdapter(bool)


async def _background(scope: Scope, body: bytes) -> bool:
    """Whether the run form asks for a background run, read as agno reads
    its ``background: bool`` form field (pydantic, so ``t`` and ``y`` too).
    A value pydantic does not read as a bool is not a background run: agno
    answers it with 422."""
    background = await form_field(scope, body, "background")
    if background is None:
        return False
    try:
        return _BOOL.validate_python(background)
    except ValidationError:
        return False


def _queue_up(app: Any) -> bool:
    """Whether agno's durable queue worker is up (agno puts it on app state)."""
    return getattr(getattr(app, "state", None), "queue_worker", None) is not None


async def _queued(scope: Scope, body: bytes) -> bool:
    """Whether agno runs this request in its durable queue's worker: a
    background run while the worker is up, with no uploaded files (agno runs
    a run with media in-process)."""
    if not _queue_up(scope.get("app")):
        return False
    if not await _background(scope, body):
        return False
    return not await form_has_file(scope, body)


def _eval_refusal(body: bytes) -> ApiError | None:
    """The refusal of an eval run whose model, as agno builds it, is not in
    the catalog."""
    request = json_object(body) or {}
    model_id, provider = request.get("model_id"), request.get("model_provider")
    if not isinstance(model_id, str) or not isinstance(provider, str):
        return None  # agno keeps the agent's model, or answers 422
    model = f"{provider.lower()}:{model_id.lower()}"
    catalog = catalog_model_ids()
    if model in catalog:
        return None
    return ApiError(
        400,
        "model_not_in_catalog",
        f"Model '{model}' is not in this instance's catalog. An admin can add it "
        f"with 'ixora models add {model}', or choose one of: {', '.join(catalog)}",
    )


def _schedule_refusal(
    body: bytes, schedule_id: str | None, request: Request
) -> ApiError | None:
    """The refusal of a schedule create (``schedule_id`` ``None``) or update
    body, if the schedule it leaves runs something that cannot run. The stored schedule and the agent are read as agno's schedule
    routes read them, scoped to the caller: another caller's schedule or
    draft passes, and agno answers."""
    schedule = json_object(body)
    if schedule is None:
        return None
    try:
        user_id = get_scoped_user_id(request)
    except HTTPException:
        return None  # agno's schedule route refuses the caller itself
    retargets = schedule_id is None or "endpoint" in schedule or "method" in schedule
    if schedule_id is not None:
        # An update runs the stored endpoint, method and payload unless it
        # sets them.
        changes = {
            key: schedule[key]
            for key in ("endpoint", "method", "payload")
            if key in schedule
        }
        if not changes:
            return None
        stored = get_postgres_db().get_schedule(schedule_id, user_id=user_id)
        if stored is None:  # agno answers 404
            return None
        current = {key: stored.get(key) for key in ("endpoint", "method", "payload")}
        schedule = {**current, **changes}
    endpoint = schedule.get("endpoint")
    # Only a POST runs anything.
    if (
        not isinstance(endpoint, str)
        or str(schedule.get("method") or "POST").upper() != "POST"
    ):
        return None
    # The path the run guard sees when the schedule fires: percent-decoded.
    match = RUN_ENDPOINT_RE.match(unquote(endpoint))
    if match is None:
        return None
    kind, component_id = match.groups()
    payload = schedule.get("payload")
    if isinstance(payload, dict) and OVERRIDE_FIELD in payload:
        return ApiError(
            403,
            "override_people_only",
            "A schedule runs as nobody in person, so its payload cannot name "
            "connections: drop connections from the payload.",
        )
    if (
        kind == "agents"
        and isinstance(payload, dict)
        and payload.get("model")
        and _queue_up(request.app)
    ):
        return ApiError(
            400,
            "model_not_supported_in_background",
            "A schedule's run executes in the durable queue's worker, which "
            "runs the agent's own model. Drop model from the payload.",
        )
    if not retargets:
        return None
    from toolbox.runtime import schedule_refusal

    refusal: ApiError | None = builtin_refusal(
        kind, component_id, user_id
    ) or schedule_refusal(kind, component_id, user_id)
    return refusal


def connection_refusal(agent_id: str, config: Any) -> ApiError | None:
    """The refusal of running the stored agent ``agent_id`` at ``config``,
    the version that runs (module docs), else None: for a config no manifest
    defines (:func:`builtin_refusal` judges those) and for one that runs."""
    from runtime.resolve import ConnectionOwnerDisabled, SourceConnectionGone
    from toolbox.runtime import needs_apply, needs_apply_refusal

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return None
    if ixora_metadata(config).get("manifest") != "ixora/v3":
        return ApiError(
            409,
            "agent_needs_conversion",
            f"Agent {agent_id} was applied as an ixora/v2 manifest, which no "
            "longer runs. Convert its manifest to ixora/v3 with a sources: "
            "block and apply it again.",
            agent=agent_id,
        )
    if needs_apply(config):
        refusal: ApiError = needs_apply_refusal(agent_id)
        return refusal
    sources = (config.get("dependencies") or {}).get("sources") or {}
    ids: dict[str, UUID] = {}
    for name, entry in sources.items():
        connection = entry.get("connection") if isinstance(entry, dict) else None
        if not connection:
            return _gone(SourceConnectionGone(agent_id, name))
        ids[name] = UUID(str(connection))
    from connections.service import get_connections_service

    found = get_connections_service().by_ids(ids.values())
    for name, connection_id in ids.items():
        row = found.get(connection_id)
        if row is None:
            return _gone(SourceConnectionGone(agent_id, name))
        if row.scope != "instance" and row.owner_disabled:
            return ApiError(
                409,
                "connection_owner_disabled",
                str(ConnectionOwnerDisabled(agent_id, name, row.owner, row.name)),
                agent=agent_id,
            )
    return None


def _gone(exc: Exception) -> ApiError:
    agent_id = getattr(exc, "agent_id", None)
    return ApiError(409, "source_connection_gone", str(exc), agent=agent_id)
