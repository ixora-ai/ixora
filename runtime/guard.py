"""Refuse runs that cannot run, and schedules that could not.

Runs, before agno loads the component (``POST /{agents|teams|workflows}/{id}/runs``):

- from the scheduler loopback (a principal whose ``via`` is ``__scheduler__``):
  scheduled runs never use a default connection, so every profile slot needs
  a binding in force — of the agent, or of every IBM i agent a code-defined
  team or workflow runs — else 409 ``bindings_required``. A Company Task or
  Routine run (agno's authority restored from the request) of a person who is
  not an admin, on an agent, is then refused with 403
  ``connection_not_owned`` when a bound slot sits on a connection that person
  does not own (``runtime.resolve.company_member``);
- from anyone else, for an agent: every slot no binding fills must be filled
  by the caller's default connection (the agent is code-defined, or they
  applied its current version), else 409 ``profile_unbound``. A run that pins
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

Refusals carry ``unbound`` (slots; ``<agent>/<slot>`` for a team or workflow)
and ``bind_command``. A slot whose binding no longer covers the agent's
current surface counts as unbound. Paths may carry a mount prefix
(``multi_main`` mounts each AgentOS under its own path). Continuing a paused
run is not a new run and passes. Whatever passes here, each tool call still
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
from runtime.agents import code_ibmi_runners
from runtime.bindings import (
    bind_command,
    bind_fix,
    get_bindings_service,
    profiles_phrase,
    unbound_slots,
)
from runtime.resolve import COMPANY_OWN_CONNECTIONS, company_member
from runtime.models import (
    ModelNotInCatalog,
    ModelUnavailable,
    catalog_model,
    catalog_model_ids,
    run_model,
)

_RUNS = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs/?$")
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
                    _run_refusal, kind, component_id, principal, Request(scope)
                )
                if kind == "agents":
                    body, receive = await buffered(receive)
                    if (
                        refusal is not None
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
        # Schedules, Routines and Company Task starts all arrive here.
        refusal = _bindings_required(kind, component_id, "Run refused")
        if refusal is None and kind == "agents":
            refusal = _connection_not_owned(component_id, request)
        return refusal
    if kind != "agents":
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


def _connection_not_owned(component_id: str, request: Request) -> ApiError | None:
    """403 ``connection_not_owned`` when a member's Company run (agno restores
    its authority from the run request) reaches an agent whose bound slots
    sit on a connection the member does not own."""
    from agno.os.authz.run_context import request_authorization

    person = company_member(request_authorization(request))
    if person is None:
        return None
    bound = get_bindings_service().bindings(component_id)
    slots = [
        slot
        for slot, connection in bound.items()
        if connection is not None and connection.owner != person
    ]
    if not slots:
        return None
    return ApiError(
        403,
        "connection_not_owned",
        f"Run refused: {component_id} has {'profile' if len(slots) == 1 else 'profiles'} "
        f"{', '.join(slots)} bound to a connection {person} does not own. "
        f"{COMPANY_OWN_CONNECTIONS}",
        slots=slots,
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
    return _bindings_required(kind, component_id, "Cannot schedule", user_id)


def _bindings_required(
    kind: str, component_id: str, lead: str, user_id: str | None = None
) -> ApiError | None:
    """409 ``bindings_required`` when running ``/{kind}/{component_id}/runs``
    on a schedule would reach a slot no binding fills; ``None`` otherwise, and
    for a stored team or workflow (its members are known only when it runs).
    With ``user_id`` (agno's scoped user id), an agent that caller may not see
    (another caller's draft) is ``None``; a code team's or workflow's agents
    are code-defined, so every caller sees them."""
    runners = (
        [component_id] if kind == "agents" else code_ibmi_runners(kind, component_id)
    )
    scoped = user_id if kind == "agents" else None
    service = get_bindings_service()
    unbound: list[str] = []
    commands: list[str] = []
    for agent_id in runners or ():
        bound = service.bindings(agent_id, scoped)
        slots = unbound_slots(bound)
        if slots:
            unbound += slots if kind == "agents" else [f"{agent_id}/{s}" for s in slots]
            commands.append(bind_command(agent_id, list(bound), slots))
    if not unbound:
        return None
    command = " && ".join(commands)
    return ApiError(
        409,
        "bindings_required",
        f"{lead}: {component_id} has {profiles_phrase(unbound)}, and scheduled "
        "and Company runs use bindings only, never a default connection. "
        f"Run: {command}",
        unbound=unbound,
        bind_command=command,
    )
