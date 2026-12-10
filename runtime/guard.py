"""Refuse runs that cannot run, and schedules that could not.

IBM i without a connection (:func:`_builtin_refusal`), first on a run, a
continue and a schedule create or retarget, for agents, teams and workflows:
a code-defined component with IBM i tools (the built-in team, its members)
runs on source ``system`` of the manifest agent ``ibmi-agent``, so while no
admin has applied it the run is refused with 409 ``connection_required``; a
stored agent with IBM i tools that no manifest defines, or a stored team or
workflow that carries the IBM i toolkit or runs such an agent, has no
connection and is refused with 409 ``agent_needs_conversion``. A run that
pins a version does not pass these two.

Runs, before agno loads the component (``POST /{agents|teams|workflows}/{id}/runs``):

- from the scheduler loopback (a principal whose ``via`` is ``__scheduler__``):
  scheduled runs never use a default connection, so every profile slot of a
  stored agent needs a binding in force, else 409 ``bindings_required``;
- from anyone else, for a stored agent: every slot no binding fills must be
  filled by the caller's default connection (they applied its current
  version), else 409 ``profile_unbound``. A run that pins
  a version (agno's ``version`` form field) passes: that version's own author
  and surface decide, at each tool call. The agent is read as agno's run
  route reads it (its catalog rule: own, unowned, or published), so an agent
  the caller cannot see (another caller's draft) passes, and agno answers
  404.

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

Evals: ``POST /eval-runs`` with both ``model_id`` and ``model_provider`` runs
the agent or team on that model, which agno builds as
``<provider>:<model_id>`` lowercased. That model must be in the instance
catalog, else 400 ``model_not_in_catalog``. The body is read and replayed.

Schedules: ``POST /schedules``, and ``PATCH /schedules/{id}`` that sets the
endpoint or method, are refused with 409 ``bindings_required`` when the
schedule then POSTs to the run endpoint of an agent, or a code-defined team or
workflow, with a slot no binding fills. The endpoint is percent-decoded first,
as the server decodes the path the schedule fires at. The stored schedule and
the agent are read as agno's schedule routes read them, scoped to the caller,
so another caller's schedule or draft passes and agno answers. The request
body is read here and replayed to agno. A stored team or workflow names its members by
reference, resolved only when it runs: its unbound slots are refused at fire
time, by each tool call.

A caller never chooses a run's id: agno passes every undeclared form field of a
run route to the run (``get_request_kwargs``), and stores a run row on its
``run_id`` alone, so a chosen id overwrote another user's row (a Company
Task's next id is predictable). :func:`_drop_caller_run_ids` adds ``run_id`` to
the options agno drops from a caller's form, on every run route, the
scheduler's loopback included. Continue routes take the id from the path.

Toolbox (:func:`toolbox.runtime.run_refusal`): a new or continued run of an
agent, or of a stored team or workflow, whose Toolbox child cannot start is
refused with 502 ``toolbox_unavailable`` (501 ``toolbox_not_installed``)
before agno loads it, because agno would run on without the tools. A run that
would load an agent at a version whose Toolbox sources or tools differ from
the current ones is refused with 409 ``sources_changed``: a run pinned with
``version`` (read as agno reads the field), a continued run stamped with a
version (agno continues it there), and a team member or workflow step whose
link pins such a version. The body of a team or workflow run, and of every
continue, is read and replayed to agno. An agent, team or workflow the caller
may not see passes, and agno answers 404.

Refusals carry ``unbound`` (slots; ``<agent>/<slot>`` for a team or workflow)
and ``bind_command``. A slot whose binding no longer covers the agent's
current surface counts as unbound. Paths may carry a mount prefix, for an
app mounted under a path prefix. Continuing a paused run is not a new run
and passes, apart from the Toolbox check. Whatever passes here, each tool call still
resolves its own connection (:mod:`runtime.resolve`), against the version
that actually runs.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, RUN_ENDPOINT_RE
from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import HTTPException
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
from auth.principals import Principal
from db.session import get_postgres_db
from runtime.agents import (
    ConnectionRequired,
    code_components,
    code_ibmi_runners,
    stored_agent,
)
from runtime.bindings import (
    bind_command,
    bind_fix,
    get_bindings_service,
    profiles_phrase,
    unbound_slots,
)
from runtime.models import (
    ModelNotInCatalog,
    ModelUnavailable,
    catalog_model,
    catalog_model_ids,
    run_model,
)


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
        if scope["type"] == "http":
            method, path = scope["method"], scope["path"]
            runs = _RUNS.search(path) if method == "POST" else None
            schedules = _SCHEDULES.search(path)
            if runs is not None:
                kind, component_id = runs.groups()
                principal = _principal(scope)
                refusal = await run_in_threadpool(
                    _builtin_refusal, kind, component_id, scope
                )
                unbound: ApiError | None = None
                if refusal is None:
                    refusal = unbound = await run_in_threadpool(
                        _run_refusal, kind, component_id, principal, Request(scope)
                    )
                if kind == "agents":
                    body, receive = await buffered(receive)
                    if (
                        refusal is not None
                        and refusal is unbound
                        and not _scheduled(principal)
                        and await form_field(scope, body, "version")
                    ):
                        refusal = None
                    model = await form_field(scope, body, "model")
                    if model is not None:
                        scope, receive = without_form_field(
                            scope, body, "model", receive
                        )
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
                    if refusal is None:
                        version = await form_field(scope, body, "version")
                        refusal = await run_in_threadpool(
                            _toolbox_refusal, kind, component_id, version, scope
                        )
                elif refusal is None:
                    body, receive = await buffered(receive)
                    version = await form_field(scope, body, "version")
                    refusal = await run_in_threadpool(
                        _toolbox_refusal, kind, component_id, version, scope
                    )
            elif method == "POST" and (resumed := _CONTINUE.search(path)):
                kind, component_id, run_id = resumed.groups()
                body, receive = await buffered(receive)
                session_id = await form_field(scope, body, "session_id")
                refusal = await run_in_threadpool(
                    _builtin_refusal, kind, component_id, scope
                ) or await run_in_threadpool(
                    _continue_refusal, kind, component_id, run_id, session_id, scope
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
        try:
            await self.app(scope, receive, send)
        finally:
            run_model.reset(reset)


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
    return ApiError(
        409,
        "agent_needs_conversion",
        f"Agent {unconverted} uses IBM i tools without a sources: block. "
        "Write it as an ixora/v3 manifest and apply it.",
        agent=unconverted,
    )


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
        if current is not None and current.carries_ibmi and not current.from_manifest:
            return agent_id
    return None


def _toolbox_refusal(
    kind: str, component_id: str, version: str | None, scope: Scope
) -> ApiError | None:
    """The Toolbox refusal of a new run; ``version`` is its form field."""
    from toolbox.runtime import pinned_version, run_refusal

    known, user_id = _scoped_user(scope)
    if not known:
        return None
    refusal: ApiError | None = run_refusal(
        kind, component_id, pinned_version(version), user_id
    )
    return refusal


def _continue_refusal(
    kind: str, component_id: str, run_id: str, session_id: str | None, scope: Scope
) -> ApiError | None:
    """The Toolbox refusal of a continued run, on the version agno continues
    it on: the one stamped on the run, else the current one."""
    from toolbox.runtime import run_refusal, stamped_version

    known, user_id = _scoped_user(scope)
    if not known:
        return None
    version = stamped_version(kind, run_id, session_id, user_id)
    refusal: ApiError | None = run_refusal(kind, component_id, version, user_id)
    return refusal


def _principal(scope: Scope) -> Principal | None:
    principal = scope.get("state", {}).get("principal")
    return principal if isinstance(principal, Principal) else None


def _queue_up(app: Any) -> bool:
    """Whether agno's durable queue worker is up (agno puts it on app state)."""
    return getattr(getattr(app, "state", None), "queue_worker", None) is not None


async def _queued(scope: Scope, body: bytes) -> bool:
    """Whether agno runs this request in its durable queue's worker: a
    background run while the worker is up, with no uploaded files (agno runs
    a run with media in-process)."""
    if not _queue_up(scope.get("app")):
        return False
    background = await form_field(scope, body, "background")
    if (background or "").strip().lower() not in ("true", "1", "yes", "on"):
        return False
    return not await form_has_file(scope, body)


def _scheduled(principal: Principal | None) -> bool:
    return principal is not None and principal.via == INTERNAL_SCHEDULER_USER_ID


def _run_refusal(
    kind: str, component_id: str, principal: Principal | None, request: Request
) -> ApiError | None:
    if _scheduled(principal):
        # Schedules, Routines, Company Task starts, the background runs Ixora
        # Assistant starts and the finished-work reports AgentOS starts all
        # arrive here.
        return _bindings_required(kind, component_id, "Run refused")
    if kind != "agents" or code_components(component_id):
        # A code component runs on ibmi-agent's connection (_builtin_refusal).
        return None
    try:
        user_id = get_scoped_user_id(request)
    except HTTPException:
        return None  # agno's run route refuses the caller itself
    view = get_bindings_service().for_caller(component_id, principal, user_id)
    if view is None or view.runnable:  # agno answers an unknown or unseen agent
        return None
    unbound = view.unbound
    command = bind_command(component_id, [s.name for s in view.slots], unbound)
    fix = bind_fix(command, covered=view.covered, has_default=view.default is not None)
    return ApiError(
        409,
        "profile_unbound",
        f"{component_id} is not runnable: {profiles_phrase(unbound)}. {fix}",
        unbound=unbound,
        bind_command=command,
    )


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
    body, if the schedule it leaves runs something with a slot no binding
    fills. The stored schedule and the agent are read as agno's schedule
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
    if refusal is not None:
        return refusal
    return _bindings_required(kind, component_id, "Cannot schedule", user_id)


def _bindings_required(
    kind: str, component_id: str, lead: str, user_id: str | None = None
) -> ApiError | None:
    """409 ``bindings_required`` when running the stored agent
    ``/agents/{component_id}/runs`` on a schedule would reach a slot no
    binding fills; ``None`` otherwise, for a code component, and for a team
    or workflow. With ``user_id`` (agno's scoped user id), an agent that
    caller may not see (another caller's draft) is ``None``."""
    if kind != "agents" or code_components(component_id):
        # Code components run on ibmi-agent's connection (_builtin_refusal);
        # a stored team's or workflow's agents are checked at each call.
        return None
    service = get_bindings_service()
    bound = service.bindings(component_id, user_id)
    unbound = unbound_slots(bound)
    if not unbound:
        return None
    command = bind_command(component_id, list(bound), unbound)
    return ApiError(
        409,
        "bindings_required",
        f"{lead}: {component_id} has {profiles_phrase(unbound)}, and scheduled "
        "and Company runs use bindings only, never a default connection. "
        f"Run: {command}",
        unbound=unbound,
        bind_command=command,
    )
