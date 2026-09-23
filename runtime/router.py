"""``/agents/{id}/bindings``, ``/agents/{id}/model``, ``/agents/{id}/runtime``.

Wiring routes: they change which connection fills an agent's profile slots and
which model it runs, never its definition. Any principal may call them; only a
connection's owner may bind it (:mod:`runtime.bindings`).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from auth.dependencies import current_principal
from auth.principals import Principal
from connections.service import Connection, ConnectionNotFound
from db.session import get_postgres_db
from runtime.agents import CodeComponent, StoredAgent, code_components, stored_agent
from runtime.authority import Finding
from runtime.bindings import (
    AgentNotFound,
    InvalidBinding,
    NotAnIbmiAgent,
    NotConnectionOwner,
    Slot,
    get_bindings_service,
)
from runtime.models import ModelRule, ModelUnavailable, get_model_wiring, model_ref

runtime_router = APIRouter(tags=["runtime"], dependencies=[Depends(current_principal)])

_SCHEDULE_PAGE = 100


class BindingRow(BaseModel):
    slot: str
    description: str | None
    requires: dict[str, Any]
    connection: Connection | None


class BindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bindings: dict[str, str] = Field(
        min_length=1,
        description=(
            'Slot → connection name or id. The key "" names the only slot of a '
            "single-slot agent."
        ),
    )


class BindResponse(BaseModel):
    bindings: list[BindingRow]
    findings: list[Finding]


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, description="`provider:model-id` in the catalog.")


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
    label: str | None
    source_ref: str | None
    source_commit: str | None
    dirty: bool | None
    profiles: list[BindingRow]
    unbound: list[str]
    model: ModelInfo
    schedules: list[ScheduleInfo]


def _definition(agent_id: str) -> list[CodeComponent] | StoredAgent:
    """The agent's code components (AgentOS prefers them), else its stored
    component; 404 when neither exists."""
    code = code_components(agent_id)
    if code:
        return code
    stored = stored_agent(agent_id)
    if stored is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
    return stored


def _refuse_studio_agent(
    agent_id: str, definition: list[CodeComponent] | StoredAgent
) -> None:
    if isinstance(definition, StoredAgent) and not definition.from_manifest:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{agent_id} was built in Studio: its model is part of its "
                "definition. Model overrides apply to manifest and code agents."
            ),
        )


def _rows(agent_id: str, slots: list[Slot]) -> list[BindingRow]:
    bound = get_bindings_service().bindings(agent_id)
    return [
        BindingRow(
            slot=slot.name,
            description=slot.description,
            requires=slot.requires,
            connection=bound.get(slot.name),
        )
        for slot in slots
    ]


def _model(
    agent_id: str, definition: list[CodeComponent] | StoredAgent
) -> tuple[str | None, ModelRule]:
    """The model the agent runs with and the rule that chose it."""
    wiring = get_model_wiring()
    if not isinstance(definition, StoredAgent):
        override = wiring.override(agent_id)
        if override:
            return override, "override"
        return model_ref(definition[0].default_model), "default"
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
def get_bindings(agent_id: str) -> list[BindingRow]:
    """Each profile slot of the agent and the connection bound to it."""
    slots = get_bindings_service().slots(agent_id)
    if slots is None:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
    return _rows(agent_id, slots)


@runtime_router.put("/agents/{agent_id}/bindings", response_model=BindResponse)
async def put_bindings(
    agent_id: str,
    body: BindRequest,
    principal: Principal = Depends(current_principal),
) -> BindResponse:
    """Bind slots to connections the caller owns; report their authority."""
    service = get_bindings_service()
    assignments: dict[str | None, str] = {
        slot or None: ref for slot, ref in body.bindings.items()
    }
    try:
        await run_in_threadpool(service.bind, principal, agent_id, assignments)
    except (AgentNotFound, ConnectionNotFound) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except NotConnectionOwner as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except NotAnIbmiAgent as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except InvalidBinding as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    slots = await run_in_threadpool(service.slots, agent_id) or []
    # A "" key was accepted only for a single-slot agent.
    assigned = [slot or slots[0].name for slot in body.bindings]
    findings = await service.check_authority(agent_id, assigned)
    rows = await run_in_threadpool(_rows, agent_id, slots)
    return BindResponse(bindings=rows, findings=findings)


@runtime_router.put("/agents/{agent_id}/model", response_model=ModelResponse)
def put_model(
    agent_id: str,
    body: ModelRequest,
    principal: Principal = Depends(current_principal),
) -> ModelResponse:
    """Override the agent's model (persists across applies and restarts)."""
    _refuse_studio_agent(agent_id, _definition(agent_id))
    try:
        get_model_wiring().set(principal, agent_id, body.model)
    except ModelUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return ModelResponse(model=body.model, rule="override")


@runtime_router.delete("/agents/{agent_id}/model", response_model=ModelResponse)
def delete_model(agent_id: str) -> ModelResponse:
    """Drop the override; returns the model the agent now resolves to."""
    definition = _definition(agent_id)
    _refuse_studio_agent(agent_id, definition)
    get_model_wiring().clear(agent_id)
    model, rule = _model(agent_id, definition)
    return ModelResponse(model=model, rule=rule)


@runtime_router.get("/agents/{agent_id}/runtime", response_model=RuntimeView)
def get_runtime(agent_id: str) -> RuntimeView:
    """The agent's version, bindings, resolved model, and schedules (J5)."""
    definition = _definition(agent_id)
    rows = _rows(agent_id, get_bindings_service().slots(agent_id) or [])
    model, rule = _model(agent_id, definition)
    if isinstance(definition, StoredAgent):
        stored, name = definition, definition.name
    else:
        stored, name = None, definition[0].obj.name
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
        label=stored.label if stored is not None else None,
        source_ref=origin.get("ref"),
        source_commit=origin.get("commit"),
        dirty=origin.get("dirty"),
        profiles=rows,
        unbound=[row.slot for row in rows if row.connection is None],
        model=ModelInfo(id=model, rule=rule),
        schedules=_schedules(agent_id),
    )
