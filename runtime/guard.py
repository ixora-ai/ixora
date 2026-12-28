"""Refuse runs that cannot run, and schedules that could not.

IBM i without a connection (:func:`_conversion_refusal`), first on a run, a
continue and a schedule create or retarget, for agents, teams and workflows:
a stored agent with IBM i tools that no manifest defines, a stored team or
workflow that carries the IBM i toolkit or runs such an agent, and a
code-defined agent or team whose tools, or whose members' tools, include
``IBMiToolkit`` have no connection and are refused with 409
``agent_needs_conversion``. agno serves the deployment's top-level code agents
and teams ahead of a stored row with their id, so the conversion check and the
per-member check (:func:`member_refusal`) judge such a code component, and the
Toolbox stage (:func:`toolbox.runtime.run_refusal`) and a schedule's check
(:func:`toolbox.runtime.schedule_refusal`) leave it alone. A team member or
step agent is not served at ``/agents/{id}`` or ``/teams/{id}``: a stored row
with its id is the one judged.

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
catalog, else 400 ``model_not_in_catalog``; so must the ``judge_model_provider``
and ``judge_model_id`` of each case that ``POST /eval-suites`` posts. The body
is read and replayed.

Approvals: ``POST /approvals/{id}/resolve`` with ``tool_args`` in its
``resolution_data``, which agno takes as the approver's own arguments for the
approved call, is refused with 400 ``tool_args_not_editable``: a call runs with
the arguments the approval showed, or not at all.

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

Members: a team or workflow run, and every continue, is refused with 403
``member_run_denied`` unless the caller also holds ``agents:<id>:run`` for
every stored agent it runs (nested teams' members and workflow steps
included), so a role limited to named agents cannot run another agent through
a team or workflow. :func:`run_member_refusal` makes the check when agno
starts the run: this module wraps agno's team run and continue dispatch and
the Workflow run methods (:func:`_install_member_gate`), which every run path
reaches (REST, the run queue's background runs, schedules and Company Tasks,
``/mcp``, A2A, Ixora Assistant's ``run_team``). It judges the loaded object,
so only agents agno loaded from the store count, and building a team (inspect,
apply, boot) is never checked. The scopes come from
:func:`auth.caller.run_scopes`: the request's, else those of the caller the
run's agno authority names; a run whose scopes cannot be found is refused.
This middleware also makes the check for a stored team on the REST run routes
(:func:`member_refusal`), at the version the run loads, so a streamed or
background run answers 403 instead of an error event or a failed queued run.
A code-defined team, which agno serves ahead of any stored row with its id,
and Ixora Assistant (``superagent``), which has no stored row, are not checked
by the middleware; the run-time check covers the stored agents they run.

Refusals of an agent carry ``agent``. Paths may carry a mount prefix, for an
app mounted under a path prefix. Whatever passes here, each tool call still
resolves its own connection (:mod:`runtime.resolve`), against the version
that actually runs.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote
from uuid import UUID

from agno.db.schemas.scheduler import RUN_ENDPOINT_RE
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.run.approval import EDITED_TOOL_ARGS_KEY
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
    is_manifest_managed,
    ixora_metadata,
    served_components,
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

logger = logging.getLogger(__name__)

_RUNS = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs/?$")
_CONTINUE = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs/([^/]+)/continue/?$")
_EVAL_RUNS = re.compile(r"/eval-(?:runs|suites)/?$")
_RESOLVE = re.compile(r"/approvals/[^/]+/resolve/?$")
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
                    _conversion_refusal, kind, component_id, scope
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
                        _conversion_refusal, kind, component_id, scope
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
            elif method == "POST" and _RESOLVE.search(path):
                body, receive = await buffered(receive)
                refusal = _edited_args_refusal(body)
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


def _conversion_refusal(kind: str, component_id: str, scope: Scope) -> ApiError | None:
    """The IBM i refusal of a run or continue (module docs)."""
    known, user_id = _scoped_user(scope)
    if not known:
        return None
    return conversion_refusal(kind, component_id, user_id)


def conversion_refusal(
    kind: str, component_id: str, user_id: str | None
) -> ApiError | None:
    """409 ``agent_needs_conversion`` when ``/{kind}/{component_id}`` is,
    or runs, a component with IBM i tools that no manifest defines (module
    docs); else None. ``user_id`` is agno's scoped user id: a component that caller
    may not see passes, and agno answers 404."""
    unconverted = _unconverted(kind, component_id, user_id)
    if unconverted is None:
        return None
    return ApiError(
        409,
        "agent_needs_conversion",
        f"Agent {unconverted} uses IBM i tools without a sources: block. "
        "Write it as an ixora/v3 manifest and apply it.",
        agent=unconverted,
    )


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
    do not hold ``agents:<id>:run`` for it. None for a top-level code-defined
    team, which agno serves ahead of a stored row with its id, for a team with no
    stored row (agno's manager team, Ixora Assistant) and for a team the
    caller may not see (agno answers 404)."""
    from auth.scopes import holds
    from toolbox.runtime import runs_agents

    if served_components("teams", team_id):
        return None
    db = get_postgres_db()
    team = db.get_component(team_id, user_id=user_id)
    if team is None or team.get("component_type") != "team":
        return None
    for agent_id, _ in runs_agents(team_id, version):
        member = db.get_component(agent_id)
        if member is None or member.get("component_type") != "agent":
            continue  # not a stored agent: agno refuses or runs it
        if not holds(scopes, f"agents:{agent_id}:run"):
            return _member_denied("Team", team_id, agent_id)
    return None


def _member_denied(kind: str, component_id: str, agent_id: str) -> ApiError:
    return ApiError(
        403,
        "member_run_denied",
        f"{kind} {component_id} runs agent {agent_id}, which you may not run: "
        f"running the {kind.lower()} needs agents:{agent_id}:run as well as the "
        f"{kind.lower()}'s run scope.",
        agent=agent_id,
    )


def _stored_agents_run_by(root: Any) -> list[str]:
    """The ids of the stored agents a run of team or workflow ``root``
    reaches, as agno loaded them for it: members at any depth, and the
    agents, teams and workflows behind workflow steps, conditions, loops and
    routers. A stored agent is one agno loaded from the store
    (:data:`runtime.agents.SURFACE_KEY`)."""
    from agno.agent import Agent
    from agno.team import Team
    from agno.workflow import Workflow

    from runtime.agents import SURFACE_KEY

    found: list[str] = []
    stack, seen = [root], set()
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        dependencies = getattr(node, "dependencies", None)
        if (
            isinstance(node, Agent)
            and isinstance(dependencies, dict)
            and SURFACE_KEY in dependencies
            and node.id
            and node.id not in found
        ):
            found.append(node.id)
        for attr in ("members", "steps", "else_steps", "choices"):
            children = getattr(node, attr, None)
            if isinstance(children, list | tuple):
                stack.extend(reversed(children))
        for attr in ("agent", "team", "workflow"):
            child = getattr(node, attr, None)
            if isinstance(child, Agent | Team | Workflow):
                stack.append(child)
    return found


def run_member_refusal(component: Any) -> ApiError | None:
    """403 ``member_run_denied`` when a run of the team or workflow
    ``component`` (the object agno is about to run or continue) reaches a
    stored agent its caller may not run: the scopes the caller acts with
    (:func:`auth.caller.run_scopes`) do not hold ``agents:<id>:run`` for it.
    Scopes that cannot be found hold nothing, so such a run is refused."""
    from agno.team import Team

    from auth.caller import run_scopes
    from auth.scopes import holds

    agents = _stored_agents_run_by(component)
    if not agents:
        return None
    scopes = run_scopes()
    if scopes is None:
        logger.warning(
            "member check: no caller scopes for a run of %s; refusing it",
            getattr(component, "id", None),
        )
    for agent_id in agents:
        if not holds(scopes or [], f"agents:{agent_id}:run"):
            kind = "Team" if isinstance(component, Team) else "Workflow"
            return _member_denied(kind, str(component.id), agent_id)
    return None


def _gated(original: Any) -> Any:
    """``original`` (agno's run or continue of a team or workflow), refusing
    first when :func:`run_member_refusal` refuses the component."""
    import functools
    import inspect

    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def gated_async(component: Any, *args: Any, **kwargs: Any) -> Any:
            if (refusal := run_member_refusal(component)) is not None:
                raise refusal
            return await original(component, *args, **kwargs)

        return gated_async

    @functools.wraps(original)
    def gated(component: Any, *args: Any, **kwargs: Any) -> Any:
        if (refusal := run_member_refusal(component)) is not None:
            raise refusal
        return original(component, *args, **kwargs)

    return gated


# agno's run and continue entry points of a team (``agno.team._run``, which
# ``Team.run``, ``arun``, ``continue_run`` and ``acontinue_run`` call through
# the module) and of a workflow (``Workflow``'s methods).
TEAM_ENTRIES = (
    "run_dispatch",
    "arun_dispatch",
    "continue_run_dispatch",
    "acontinue_run_dispatch",
)
WORKFLOW_ENTRIES = ("run", "arun", "continue_run", "acontinue_run")


def _install_member_gate() -> None:
    """Check every run and continue of a team or workflow, whatever started
    it, before agno runs it (module docs). Stops the boot when an entry
    point is gone."""
    import inspect

    from agno.team import _run as team_run
    from agno.team import team as team_module
    from agno.workflow import Workflow

    source = inspect.getsource(team_module.Team)
    for name in TEAM_ENTRIES:
        if not callable(getattr(team_run, name, None)) or f"_run.{name}(" not in source:
            raise RuntimeError(
                f"agno's Team no longer runs through agno.team._run.{name}: a team "
                "run would skip the member check (runtime.guard)"
            )
    for name in WORKFLOW_ENTRIES:
        if not callable(getattr(Workflow, name, None)):
            raise RuntimeError(
                f"agno's Workflow.{name} is gone: a workflow run would skip the "
                "member check (runtime.guard)"
            )
    if getattr(team_run, "_ixora_member_gate", False):
        return
    for name in TEAM_ENTRIES:
        setattr(team_run, name, _gated(getattr(team_run, name)))
    for name in WORKFLOW_ENTRIES:
        setattr(Workflow, name, _gated(getattr(Workflow, name)))
    team_run._ixora_member_gate = True  # type: ignore[attr-defined]


_install_member_gate()


def _carries_ibmi(config: Any) -> bool:
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME

    tools = config.get("tools") if isinstance(config, dict) else None
    return any(
        isinstance(tool, dict) and tool.get("toolkit") == IBMI_TOOLKIT_NAME
        for tool in tools or []
    )


def _unconverted(kind: str, component_id: str, user_id: str | None) -> str | None:
    """The component with IBM i tools and no manifest that a run of
    ``/{kind}/{component_id}`` reaches (the component itself, or an agent of
    a stored team's or workflow's current version), else None. A top-level
    code-defined agent or team, which agno serves ahead of a stored row with
    its id, is judged by its own tools and its members', not by that row."""
    from toolbox.runtime import runs_agents

    if code := served_components(kind, component_id):
        return component_id if any(c.carries_ibmi for c in code) else None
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
    """The refusal of an eval run or a posted eval suite that names a model, as
    agno builds it, outside the catalog."""
    request = json_object(body) or {}
    # agno lowercases an eval run's model, and takes a judge's id as it is.
    named: list[str] = []
    model_id, provider = request.get("model_id"), request.get("model_provider")
    if isinstance(model_id, str) and isinstance(provider, str):
        named.append(f"{provider}:{model_id}".lower())
    cases = request.get("cases")
    for case in cases if isinstance(cases, list) else []:
        judge = case if isinstance(case, dict) else {}
        model_id, provider = (
            judge.get("judge_model_id"),
            judge.get("judge_model_provider"),
        )
        if isinstance(model_id, str) and isinstance(provider, str):
            named.append(f"{provider.lower()}:{model_id}")
    if not named:
        return None  # agno keeps the agent's model, or answers 422
    catalog = catalog_model_ids()
    model = next((m for m in named if m not in catalog), None)
    if model is None:
        return None
    return ApiError(
        400,
        "model_not_in_catalog",
        f"Model '{model}' is not in this instance's catalog. An admin can add it "
        f"with 'ixora models add {model}', or choose one of: {', '.join(catalog)}",
    )


def _edited_args_refusal(body: bytes) -> ApiError | None:
    """The refusal of an approval that would change the call it approves."""
    resolution = (json_object(body) or {}).get("resolution_data")
    if not isinstance(resolution, dict) or EDITED_TOOL_ARGS_KEY not in resolution:
        return None
    return ApiError(
        400,
        "tool_args_not_editable",
        "An approval does not change a tool call's arguments. Approve the call as "
        "it is, or reject it with a note that says what to change.",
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

    refusal: ApiError | None = conversion_refusal(
        kind, component_id, user_id
    ) or schedule_refusal(kind, component_id, user_id)
    return refusal


def connection_refusal(agent_id: str, config: Any) -> ApiError | None:
    """The refusal of running the stored agent ``agent_id`` at ``config``,
    the version that runs (module docs), else None: for a config no manifest
    defines (:func:`conversion_refusal` judges those) and for one that runs."""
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
