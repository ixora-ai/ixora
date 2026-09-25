"""``/agents/{id}/bindings``, ``/agents/{id}/model``, ``/agents/{id}/runtime``.

Wiring routes: they change which connection fills an agent's profile slots and
which model it runs, never its definition. Only a connection's owner may bind
it (:mod:`runtime.bindings`). Only the agent's owner or an admin may set or
clear (``{"model": null}``) its default model (:func:`runtime.agents.
require_owner`): a code-defined agent's is admin-only.

Each profile row shows its binding (``connection``), whether that binding
allows override (``allow_override``), and what the slot runs on for the caller
(``effective``: the binding, or the caller's default connection by override
or when the agent is theirs or code-defined). The runtime view adds
``runnable`` (for the caller), ``schedulable`` (every slot bound: scheduled
runs use bindings only), ``can_bind`` (the caller is the agent's owner or an
admin), and ``override_ignored`` (a personal toolkit keeps every caller on the
binding).

Refusals: ``agent_not_found`` / ``connection_not_found`` (404),
``connection_not_owned`` / ``not_agent_owner`` (403), ``unknown_slot`` /
``not_an_ibmi_agent`` / ``override_personal_toolkit`` /
``model_not_in_catalog`` / ``model_unavailable`` (400), ``profile_bound``
(409, with ``owner``) for a slot another principal's connection fills, and
``model_not_overridable`` (409) for a Studio agent.
"""

from __future__ import annotations

from typing import Any, Literal

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from connections.service import Connection, ConnectionNotFound
from db.session import get_postgres_db
from runtime.agents import (
    CodeComponent,
    NotAgentOwner,
    StoredAgent,
    code_components,
    require_owner,
    stored_agent,
)
from runtime.authority import Finding, allobj_note, check_slots
from runtime.bindings import (
    AgentNotFound,
    CallerWiring,
    InvalidBinding,
    NotAnIbmiAgent,
    NotConnectionOwner,
    OverrideRefused,
    SlotHeld,
    Via,
    bind_command,
    get_bindings_service,
)
from runtime.models import (
    ModelNotInCatalog,
    ModelRule,
    ModelUnavailable,
    code_model,
    get_model_wiring,
    model_ref,
)

runtime_router = APIRouter(
    tags=["runtime"], route_class=ApiRoute, dependencies=[Depends(current_principal)]
)

_SCHEDULE_PAGE = 100


class EffectiveConnection(BaseModel):
    connection: Connection
    via: Via


class BindingRow(BaseModel):
    slot: str
    description: str | None
    requires: dict[str, Any]
    connection: Connection | None = Field(
        description="The connection bound to the slot, if a binding is in force."
    )
    allow_override: bool = Field(
        description=(
            "The binding in force allows override: a person with a default "
            "connection runs the slot on it instead."
        )
    )
    effective: EffectiveConnection | None = Field(
        description=(
            "What the slot runs on for the caller: its binding (their default "
            "connection when the binding allows override), else their default "
            "when the agent is theirs or code-defined."
        )
    )


class BindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bindings: dict[str, str] = Field(
        min_length=1,
        description=(
            'Slot → connection name or id. The key "" names the only slot of a '
            "single-slot agent."
        ),
    )
    allow_override: bool = Field(
        default=False,
        description=(
            "Let a person with a default connection run these slots on it "
            "instead. Binding without it turns override off for these slots."
        ),
    )


class BindResponse(BaseModel):
    bindings: list[BindingRow]
    findings: list[Finding]
    notes: list[str] = Field(
        description=(
            "Notes on the findings: a slot checked as a profile with *ALLOBJ, "
            "whose findings say nothing about least privilege."
        )
    )
    bind_command: str | None = Field(
        description="The `ixora agents bind` line for the slots still unbound."
    )


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(
        min_length=1,
        description="`provider:model-id` in the catalog; null clears the override.",
    )


class ModelResponse(BaseModel):
    model: str | None
    rule: ModelRule


class ModelInfo(BaseModel):
    id: str | None
    rule: ModelRule


class ScheduleInfo(BaseModel):
    id: str
    name: str
    cron: str
    enabled: bool


class RuntimeView(BaseModel):
    id: str
    name: str | None
    source: Literal["manifest", "code", "stored"]
    version: int | None
    source_ref: str | None
    source_commit: str | None
    dirty: bool | None
    profiles: list[BindingRow]
    unbound: list[str]
    bind_command: str | None
    runnable: bool = Field(description="Every slot runs on something for the caller.")
    schedulable: bool = Field(
        description="Every slot is bound: scheduled runs use bindings only."
    )
    can_bind: bool = Field(
        description="The caller may bind the agent: its owner or an admin."
    )
    override_ignored: bool = Field(
        description=(
            "A binding allows override, but the current version uses a "
            "personal toolkit, so every caller runs on the binding."
        )
    )
    model: ModelInfo
    schedules: list[ScheduleInfo]


def _agent_not_found(agent_id: str) -> ApiError:
    return ApiError(404, "agent_not_found", f"Agent '{agent_id}' not found")


def _definition(agent_id: str) -> list[CodeComponent] | StoredAgent:
    """The agent's code components (AgentOS prefers them), else its stored
    component; 404 when neither exists."""
    code = code_components(agent_id)
    if code:
        return code
    stored = stored_agent(agent_id)
    if stored is None:
        raise _agent_not_found(agent_id)
    return stored


def _refuse_studio_agent(
    agent_id: str, definition: list[CodeComponent] | StoredAgent
) -> None:
    if isinstance(definition, StoredAgent) and not definition.from_manifest:
        raise ApiError(
            409,
            "model_not_overridable",
            f"{agent_id} was built in Studio: its model is part of its "
            "definition. Model overrides apply to manifest and code agents.",
        )


def _for_caller(agent_id: str, principal: Principal) -> CallerWiring:
    view = get_bindings_service().for_caller(agent_id, principal)
    if view is None:
        raise _agent_not_found(agent_id)
    return view


def _rows(view: CallerWiring) -> list[BindingRow]:
    return [
        BindingRow(
            slot=slot.name,
            description=slot.description,
            requires=slot.requires,
            connection=view.bound.get(slot.name),
            allow_override=slot.name in view.override,
            effective=(
                None
                if (effective := view.effective.get(slot.name)) is None
                else EffectiveConnection(
                    connection=effective.connection, via=effective.via
                )
            ),
        )
        for slot in view.slots
    ]


def _bind_command(agent_id: str, view: CallerWiring) -> str | None:
    unbound = view.unbound
    return bind_command(agent_id, list(view.bound), unbound) if unbound else None


def _model(
    agent_id: str, definition: list[CodeComponent] | StoredAgent
) -> tuple[str | None, ModelRule]:
    """The model the agent runs with and the rule that chose it."""
    wiring = get_model_wiring()
    if not isinstance(definition, StoredAgent):
        override = wiring.override(agent_id)
        if override:
            return override, "override"
        return model_ref(code_model(definition[0])), "default"
    if definition.from_manifest:
        hint = definition.ixora.get("model_hint")
        return wiring.resolve(agent_id, hint if isinstance(hint, str) else None)
    return model_ref(definition.config.get("model")), "default"


def _schedules(agent_id: str) -> list[ScheduleInfo]:
    """agno schedules that run this agent (``POST /agents/{id}/runs``)."""
    endpoint = f"/agents/{agent_id}/runs"
    db = get_postgres_db()
    found: list[ScheduleInfo] = []
    page = 1
    while True:
        rows, total = db.get_schedules(limit=_SCHEDULE_PAGE, page=page)
        found += [
            ScheduleInfo(
                id=row["id"],
                name=row["name"],
                cron=row["cron_expr"],
                enabled=bool(row["enabled"]),
            )
            for row in rows
            if str(row.get("endpoint") or "").rstrip("/") == endpoint
        ]
        if not rows or page * _SCHEDULE_PAGE >= total:
            return found
        page += 1


@runtime_router.get("/agents/{agent_id}/bindings", response_model=list[BindingRow])
def get_bindings(
    agent_id: str, principal: Principal = Depends(current_principal)
) -> list[BindingRow]:
    """Each profile slot of the agent, the connection bound to it, and what it
    runs on for the caller."""
    return _rows(_for_caller(agent_id, principal))


@runtime_router.put("/agents/{agent_id}/bindings", response_model=BindResponse)
async def put_bindings(
    agent_id: str,
    body: BindRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> BindResponse:
    """Bind slots to connections the caller owns; report their authority.

    A binding is wiring every caller runs on, so, like the default model, only
    the agent's owner or an admin sets it: code agents are admin-only."""
    definition = await run_in_threadpool(_definition, agent_id)
    owner = definition.owner if isinstance(definition, StoredAgent) else None
    try:
        require_owner(agent_id, owner, get_scoped_user_id(request))
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from None
    service = get_bindings_service()
    assignments: dict[str | None, str] = {
        slot or None: ref for slot, ref in body.bindings.items()
    }
    try:
        result = await run_in_threadpool(
            service.bind,
            principal,
            agent_id,
            assignments,
            allow_override=body.allow_override,
        )
    except AgentNotFound as exc:
        raise ApiError(404, "agent_not_found", str(exc)) from None
    except ConnectionNotFound as exc:
        raise ApiError(404, "connection_not_found", str(exc)) from None
    except NotConnectionOwner as exc:
        raise ApiError(403, "connection_not_owned", str(exc)) from None
    except SlotHeld as exc:
        raise ApiError(409, "profile_bound", str(exc), owner=exc.owner) from None
    except NotAnIbmiAgent as exc:
        raise ApiError(400, "not_an_ibmi_agent", str(exc)) from None
    except InvalidBinding as exc:
        raise ApiError(400, "unknown_slot", str(exc)) from None
    except OverrideRefused as exc:
        raise ApiError(400, "override_personal_toolkit", str(exc)) from None
    targets, _ = await run_in_threadpool(service.targets, agent_id, result.assigned)
    findings = await check_slots(
        targets,
        {slot.name: slot.requires for slot in result.slots if slot.name in targets},
    )
    view = await run_in_threadpool(_for_caller, agent_id, principal)
    notes = [
        note
        for slot in result.assigned
        if any(f.slot == slot for f in findings)
        and (connection := view.bound.get(slot)) is not None
        and (note := allobj_note(slot, connection)) is not None
    ]
    return BindResponse(
        bindings=_rows(view),
        findings=findings,
        notes=notes,
        bind_command=_bind_command(agent_id, view),
    )


@runtime_router.put("/agents/{agent_id}/model", response_model=ModelResponse)
def put_model(
    agent_id: str,
    body: ModelRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ModelResponse:
    """Set the agent's default model (persists across applies and restarts),
    or clear it with ``null``; returns the model the agent now runs with."""
    definition = _definition(agent_id)
    owner = definition.owner if isinstance(definition, StoredAgent) else None
    try:
        require_owner(agent_id, owner, get_scoped_user_id(request))
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from None
    _refuse_studio_agent(agent_id, definition)
    wiring = get_model_wiring()
    if body.model is None:
        wiring.clear(agent_id)
        model, rule = _model(agent_id, definition)
        return ModelResponse(model=model, rule=rule)
    try:
        wiring.set(principal, agent_id, body.model)
    except ModelNotInCatalog as exc:
        raise ApiError(400, "model_not_in_catalog", str(exc)) from None
    except ModelUnavailable as exc:
        raise ApiError(400, "model_unavailable", str(exc)) from None
    return ModelResponse(model=body.model, rule="override")


@runtime_router.get("/agents/{agent_id}/runtime", response_model=RuntimeView)
def get_runtime(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> RuntimeView:
    """The agent's version, bindings (and what each slot runs on for the
    caller), resolved model, and schedules (J5)."""
    definition = _definition(agent_id)
    view = _for_caller(agent_id, principal)
    model, rule = _model(agent_id, definition)
    if isinstance(definition, StoredAgent):
        stored, name = definition, definition.name
    else:
        stored, name = None, definition[0].obj.name
    try:
        require_owner(
            agent_id,
            None if stored is None else stored.owner,
            get_scoped_user_id(request),
        )
        can_bind = True
    except NotAgentOwner:
        can_bind = False
    source: Literal["manifest", "code", "stored"] = (
        "code" if stored is None else "manifest" if stored.from_manifest else "stored"
    )
    origin = stored.ixora.get("source") if stored is not None else None
    origin = origin if isinstance(origin, dict) else {}
    return RuntimeView(
        id=agent_id,
        name=name,
        source=source,
        version=stored.version if stored is not None else None,
        source_ref=origin.get("ref"),
        source_commit=origin.get("commit"),
        dirty=origin.get("dirty"),
        profiles=_rows(view),
        unbound=view.unbound,
        bind_command=_bind_command(agent_id, view),
        runnable=view.runnable,
        schedulable=view.schedulable,
        can_bind=can_bind,
        override_ignored=view.override_ignored,
        model=ModelInfo(id=model, rule=rule),
        schedules=_schedules(agent_id),
    )
