"""``/agents/{id}/bindings``, ``/agents/{id}/model``,
``/agents/{id}/approval-mode``, ``/approval-mode``, ``/agents/{id}/runtime``,
``/agents:runtime``, ``/agents/{id}/inspect``, ``/agents/{id}/sources``,
``/agents/{id}/sources:check``, ``/agents/{id}/tools/{tool}:call``.

Wiring routes: they change which connection fills an agent's profile slots and
which model it runs, never its definition. Only a connection's owner may bind
it (:mod:`runtime.bindings`). Only the agent's owner or an admin may set or
clear (``{"model": null}``) its default model (:func:`runtime.agents.
require_owner`): a code-defined agent's is admin-only. The same rule holds
for an agent's approval mode (``{"mode": "bypass"}``, ``{"mode": null}``
clears it), which, unlike the model, every stored agent accepts (Studio ones
too): it is wiring, not definition. A team id is ``agent_not_found``. A
``bypass`` an owner sets (not an admin) applies to the owner's own runs only
(:mod:`runtime.approvals`), and each view shows the mode the caller's runs
get. The instance default approval mode
(``GET``/``PUT``/``DELETE /approval-mode``) is read with ``config:read`` and
changed with ``config:write`` (``auth/scopes.py``), as the default model
(:mod:`runtime.approvals`).

Each profile row shows its binding (``connection``), whether that binding
allows override (``allow_override``), and what the slot runs on for the caller
(``effective``: the binding, or the caller's default connection by override
or when the agent is theirs or code-defined). Both show a connection in full
only to an admin or to its owner holding ``connections:read``, as ``GET
/connections/{ref}`` does; anyone else sees its owner and name
(:class:`ConnectionRef`). The runtime view adds
``runnable`` (for the caller), ``schedulable`` (every slot bound: scheduled
runs use bindings only), ``can_bind`` (the caller is the agent's owner or an
admin), ``override_ignored`` (a personal toolkit keeps every caller on the
binding), ``approval`` (the approval mode and whether the agent's own setting
or the instance default chose it), and ``schedules`` (the caller's own that run the agent, as agno's
``GET /schedules`` scopes them; an admin's lists everyone's). ``/agents:runtime`` is the runtime view of every agent ``GET
/agents`` lists for the caller, read in a fixed number of queries: a caller
who may read only some agents (``agents:<id>:read``) gets those. Every route
reads a stored agent as agno's routes do (its catalog rule: own, unowned, or
published), so another caller's draft is ``agent_not_found``.

An ixora/v3 agent's sources (:mod:`sources.service`) show in its runtime view
(``sources``) and on ``GET /agents/{id}/sources``: each source's type, its
managed connection or Toolbox child state, and the tools it runs. Its owner or
an admin may connect to each source now (``sources:check``) and run one of its
Toolbox tools without a model (``tools/{tool}:call``, for testing a tool:
the call does not pause for ``confirm``, because the caller is the agent's
owner and runs it directly). A Toolbox call refusal is ``tool_error`` (422),
no Toolbox binary ``toolbox_not_installed`` (501), and a child that cannot
start ``toolbox_unavailable`` (502); a tool the agent's Toolbox sources do not
run is ``tool_not_found`` (404).

Refusals: ``agent_not_found`` / ``connection_not_found`` (404),
``agent_not_loadable`` (422, a stored agent agno cannot rebuild in full),
``connection_not_owned`` / ``not_agent_owner`` (403), ``unknown_slot`` /
``not_an_ibmi_agent`` / ``override_personal_toolkit`` /
``model_not_in_catalog`` / ``model_unavailable`` (400), ``profile_bound``
(409, with ``owner``) for a slot another principal's connection fills, and
``model_not_overridable`` (409) for a Studio agent.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal

from agno.exceptions import ComponentRehydrationError
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.team import Team
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ApiRoute
from app.manifest.schema import MAX_PROFILES, Name, within_limits
from auth.dependencies import current_principal
from auth.principals import Principal
from auth.scopes import holds, readable
from connections.service import (
    Connection,
    ConnectionManaged,
    ConnectionNotFound,
    InvalidConnection,
)
from db.session import get_postgres_db
from filesystems.stores import FileStore
from filesystems.stores import list_stores as list_file_stores
from filesystems.views import (
    AttachedAgent,
    FileSystemView,
    attachments,
    filesystem_view,
    marker_of,
)
from sources.service import SourceCheck, SourceView, get_sources_service, source_tools
from runtime.agents import (
    CodeComponent,
    NotAgentOwner,
    StoredAgent,
    code_components,
    copied_agent,
    require_owner,
    stored_agent,
    stored_agents,
)
from runtime import approvals as approval_modes
from runtime.approvals import (
    ApprovalMode,
    ApprovalRule,
    DefaultSource,
    EffectiveMode,
)
from runtime.authority import (
    Finding,
    allobj_note,
    check_slots,
    checks_running,
    take_check_place,
    too_many_requirements,
)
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
from runtime.inspection import InspectView, build_agent, inspect_view
from runtime.models import (
    ModelNotInCatalog,
    ModelRule,
    ModelUnavailable,
    catalog_model_ids,
    code_model,
    get_model_wiring,
    model_candidates,
    model_ref,
)

Definition = list[CodeComponent] | StoredAgent

# The ``app.state`` key of the code-defined agents the instance's ``GET /agents``
# lists, in its order (``app.factory.create_agent_os`` sets it).
CODE_AGENT_IDS = "code_agent_ids"
# The ``app.state`` key of the instance's agno registry, which a stored agent
# is rebuilt with (``app.factory.create_agent_os`` sets it).
AGENT_REGISTRY = "agent_registry"

runtime_router = APIRouter(
    tags=["runtime"], route_class=ApiRoute, dependencies=[Depends(current_principal)]
)

_SCHEDULE_PAGE = 100


class ConnectionRef(BaseModel):
    """A connection the caller may not read (``GET /connections/{ref}``): whose
    it is and its name, as ``409 profile_bound`` names it."""

    owner: str
    name: str


class EffectiveConnection(BaseModel):
    connection: Connection | ConnectionRef
    via: Via


class BindingRow(BaseModel):
    slot: str
    description: str | None
    requires: dict[str, Any]
    connection: Connection | ConnectionRef | None = Field(
        description=(
            "The connection bound to the slot, if a binding is in force: in "
            "full for its owner (with connections:read) and admins, else its "
            "owner and name."
        )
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

    bindings: dict[Name, Name] = Field(
        min_length=1,
        max_length=MAX_PROFILES,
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

    @model_validator(mode="before")
    @classmethod
    def _within_limits(cls, data: Any) -> Any:
        return within_limits(cls, data)


class BindResponse(BaseModel):
    bindings: list[BindingRow]
    findings: list[Finding]
    notes: list[str] = Field(
        description=(
            "Notes on the findings: a slot checked as a profile with *ALLOBJ, "
            "whose findings say nothing about least privilege, or why some or "
            "all requirements were not checked."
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


class ApprovalModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ApprovalMode | None = Field(
        description=(
            "confirm: confirmation-required tools pause for approval; bypass: "
            "they run without pausing; null clears the agent's own setting."
        ),
    )


class ApprovalInfo(BaseModel):
    mode: ApprovalMode
    rule: ApprovalRule = Field(
        description=(
            "override: the agent's own setting; default: the instance default."
        )
    )


class DefaultApprovalModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ApprovalMode


class DefaultApprovalMode(BaseModel):
    mode: ApprovalMode
    source: DefaultSource = Field(
        description="api: an admin stored it; builtin: nothing stored (confirm)."
    )


class SetDefaultApprovalModeResponse(DefaultApprovalMode):
    previous: ApprovalMode


class ScheduleInfo(BaseModel):
    id: str
    name: str
    cron: str
    enabled: bool


class RuntimeView(BaseModel):
    id: str
    name: str | None
    description: str | None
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
    approval: ApprovalInfo
    schedules: list[ScheduleInfo]
    filesystem: FileSystemView = Field(
        description="The Company file access and the store the agent attaches."
    )
    sources: list[SourceView] = Field(
        default_factory=list, description="An ixora/v3 agent's sources."
    )


class ToolCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: dict[str, Any] = Field(default_factory=dict)


class ToolCallResult(BaseModel):
    tool: str
    source: str
    rows: list[dict[str, Any]]


def _agent_not_found(agent_id: str) -> ApiError:
    return ApiError(404, "agent_not_found", f"Agent '{agent_id}' not found")


def _run_user_id(principal: Principal) -> str:
    """agno's ``user_id`` on the caller's runs."""
    return principal.via or principal.name


def _definition(agent_id: str, scoped_user_id: str | None) -> Definition:
    """The agent's code components (AgentOS prefers them), else its stored
    component if the caller may see it (agno's catalog rule, as on agno's own
    routes: another caller's draft is not found); 404 otherwise."""
    code = code_components(agent_id)
    if code:
        return code
    stored = stored_agent(agent_id, scoped_user_id)
    if stored is None:
        raise _agent_not_found(agent_id)
    return stored


def _require_owner(
    agent_id: str, definition: Definition, scoped_user_id: str | None
) -> None:
    """403 unless the caller is the agent's owner or an admin."""
    owner = definition.owner if isinstance(definition, StoredAgent) else None
    try:
        require_owner(agent_id, owner, scoped_user_id)
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from None


def _refuse_studio_agent(agent_id: str, definition: Definition) -> None:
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


Shown = Callable[[Connection], Connection | ConnectionRef]


def _connection_view(request: Request, principal: Principal) -> Shown:
    """How a binding row shows the caller a connection: in full when
    ``GET /connections/{ref}`` would (an admin, or its owner holding
    ``connections:read``), else only its owner and name."""
    scopes = getattr(request.state, "scopes", None) or []
    reader = principal.name if holds(scopes, "connections:read") else None

    def shown(connection: Connection) -> Connection | ConnectionRef:
        if principal.is_admin or connection.owner == reader:
            return connection
        return ConnectionRef(owner=connection.owner, name=connection.name)

    return shown


def _rows(view: CallerWiring, shown: Shown) -> list[BindingRow]:
    return [
        BindingRow(
            slot=slot.name,
            description=slot.description,
            requires=slot.requires,
            connection=(
                None if (bound := view.bound.get(slot.name)) is None else shown(bound)
            ),
            allow_override=slot.name in view.override,
            effective=(
                None
                if (effective := view.effective.get(slot.name)) is None
                else EffectiveConnection(
                    connection=shown(effective.connection), via=effective.via
                )
            ),
        )
        for slot in view.slots
    ]


def _bind_command(agent_id: str, view: CallerWiring) -> str | None:
    unbound = view.unbound
    return bind_command(agent_id, list(view.bound), unbound) if unbound else None


def _models(
    definitions: Mapping[str, Definition],
) -> dict[str, tuple[str | None, ModelRule]]:
    """The model each agent runs with and the rule that chose it: the
    overrides and the catalog read once for all of them."""
    overrides = get_model_wiring().overrides_of(definitions)
    hints = {
        agent_id: hint if isinstance(hint := d.ixora.get("model_hint"), str) else None
        for agent_id, d in definitions.items()
        if isinstance(d, StoredAgent) and d.from_manifest
    }
    catalog = catalog_model_ids() if any(hints.values()) else []
    models: dict[str, tuple[str | None, ModelRule]] = {}
    for agent_id, definition in definitions.items():
        if not isinstance(definition, StoredAgent):
            override = overrides.get(agent_id)
            models[agent_id] = (
                (override, "override")
                if override
                else (model_ref(code_model(definition[0])), "default")
            )
        elif definition.from_manifest:
            override = overrides.get(agent_id)
            models[agent_id] = model_candidates(override, hints[agent_id], catalog)[0]
        else:
            models[agent_id] = model_ref(definition.config.get("model")), "default"
    return models


def _schedules(
    agent_ids: Iterable[str], scoped_user_id: str | None
) -> dict[str, list[ScheduleInfo]]:
    """The caller's agno schedules that run each agent (``POST
    /agents/{id}/runs``), as agno's ``GET /schedules`` scopes them (an admin,
    ``None``, reads every schedule): one pass over the schedules, whatever the
    number of agents."""
    endpoints = {f"/agents/{agent_id}/runs": agent_id for agent_id in agent_ids}
    db = get_postgres_db()
    found: dict[str, list[ScheduleInfo]] = {}
    page = 1
    while True:
        rows, total = db.get_schedules(
            limit=_SCHEDULE_PAGE, page=page, user_id=scoped_user_id
        )
        for row in rows:
            agent_id = endpoints.get(str(row.get("endpoint") or "").rstrip("/"))
            if agent_id is not None:
                found.setdefault(agent_id, []).append(
                    ScheduleInfo(
                        id=row["id"],
                        name=row["name"],
                        cron=row["cron_expr"],
                        enabled=bool(row["enabled"]),
                    )
                )
        if not rows or page * _SCHEDULE_PAGE >= total:
            return found
        page += 1


@runtime_router.get("/agents/{agent_id}/bindings", response_model=list[BindingRow])
def get_bindings(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> list[BindingRow]:
    """Each profile slot of the agent, the connection bound to it, and what it
    runs on for the caller."""
    _definition(agent_id, get_scoped_user_id(request))
    return _rows(_for_caller(agent_id, principal), _connection_view(request, principal))


@runtime_router.put("/agents/{agent_id}/bindings", response_model=BindResponse)
async def put_bindings(
    agent_id: str,
    body: BindRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> BindResponse:
    """Bind slots to connections the caller owns; report their authority.

    A binding is wiring every caller runs on, so, like the default model, only
    the agent's owner or an admin sets it: code agents are admin-only. The
    authority checks run in one of the caller's check places
    (:func:`runtime.authority.take_check_place`), kept until the response has
    been read; with none free, the bind is made unchecked."""
    scoped_user_id = get_scoped_user_id(request)
    definition = await run_in_threadpool(_definition, agent_id, scoped_user_id)
    _require_owner(agent_id, definition, scoped_user_id)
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
    except InvalidConnection as exc:
        raise ApiError(422, "invalid_connection", str(exc)) from None
    except NotConnectionOwner as exc:
        raise ApiError(403, "connection_not_owned", str(exc)) from None
    except ConnectionManaged as exc:
        raise ApiError(
            409, "connection_managed", str(exc), agent=exc.agent_id
        ) from None
    except SlotHeld as exc:
        raise ApiError(409, "profile_bound", str(exc), owner=exc.owner) from None
    except NotAnIbmiAgent as exc:
        raise ApiError(400, "not_an_ibmi_agent", str(exc)) from None
    except InvalidBinding as exc:
        raise ApiError(400, "unknown_slot", str(exc)) from None
    except OverrideRefused as exc:
        raise ApiError(400, "override_personal_toolkit", str(exc)) from None
    targets, _ = await run_in_threadpool(service.targets, agent_id, result.assigned)
    requires = {
        slot.name: slot.requires for slot in result.slots if slot.name in targets
    }
    findings: list[Finding] = []
    notes: list[str] = []
    release = take_check_place(principal) if targets else None
    try:
        if targets and release is None:
            notes.append(checks_running("bind again for its findings"))
        elif targets:
            findings = await check_slots(targets, requires)
            if (note := too_many_requirements(targets, requires)) is not None:
                notes.append(note)
    finally:
        if release is not None:
            # Here, not at the top: connections.explore imports app.manifest.
            from connections.explore import give_back_after_response

            give_back_after_response(request.scope.get("state"), release)
    view = await run_in_threadpool(_for_caller, agent_id, principal)
    notes += [
        note
        for slot in result.assigned
        if any(f.slot == slot for f in findings)
        and (connection := view.bound.get(slot)) is not None
        and (note := allobj_note(slot, connection)) is not None
    ]
    return BindResponse(
        bindings=_rows(view, _connection_view(request, principal)),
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
    scoped_user_id = get_scoped_user_id(request)
    definition = _definition(agent_id, scoped_user_id)
    _require_owner(agent_id, definition, scoped_user_id)
    _refuse_studio_agent(agent_id, definition)
    wiring = get_model_wiring()
    if body.model is None:
        wiring.clear(agent_id)
        model, rule = _models({agent_id: definition})[agent_id]
        return ModelResponse(model=model, rule=rule)
    try:
        wiring.set(principal, agent_id, body.model)
    except ModelNotInCatalog as exc:
        raise ApiError(400, "model_not_in_catalog", str(exc)) from None
    except ModelUnavailable as exc:
        raise ApiError(400, "model_unavailable", str(exc)) from None
    return ModelResponse(model=body.model, rule="override")


@runtime_router.put("/agents/{agent_id}/approval-mode", response_model=ApprovalInfo)
def put_approval_mode(
    agent_id: str,
    body: ApprovalModeRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ApprovalInfo:
    """Set whether the agent's confirmation-required tools pause for approval
    (from its next run), or clear its own setting with ``null`` so the
    instance default applies; returns the mode the agent now runs with."""
    scoped_user_id = get_scoped_user_id(request)
    definition = _definition(agent_id, scoped_user_id)
    if isinstance(definition, list) and all(
        isinstance(component.obj, Team) for component in definition
    ):
        # A team takes no setting of its own: each member has its own, and
        # the leader's tools follow the instance default.
        raise _agent_not_found(agent_id)
    if copied_agent(agent_id):
        # A built-in agent's team-member copy runs with that agent's mode.
        raise _agent_not_found(agent_id)
    _require_owner(agent_id, definition, scoped_user_id)
    wiring = approval_modes.get_approval_wiring()
    if body.mode is None:
        wiring.clear(principal, agent_id)
    else:
        # An owner who is not an admin (``scoped_user_id`` set) removes the
        # pause from their own runs only.
        only_for = scoped_user_id if body.mode == "bypass" else None
        wiring.set(principal, agent_id, body.mode, only_for)
    mode, rule = wiring.effective_mode(agent_id, _run_user_id(principal))
    return ApprovalInfo(mode=mode, rule=rule)


@runtime_router.get("/approval-mode", response_model=DefaultApprovalMode)
def get_default_approval_mode() -> DefaultApprovalMode:
    """The approval mode of every agent without its own setting."""
    mode, source = approval_modes.get_approval_wiring().default()
    return DefaultApprovalMode(mode=mode, source=source)


@runtime_router.put("/approval-mode", response_model=SetDefaultApprovalModeResponse)
def put_default_approval_mode(
    body: DefaultApprovalModeRequest,
    principal: Principal = Depends(current_principal),
) -> SetDefaultApprovalModeResponse:
    """Store the instance default approval mode; agents without their own
    setting use it from their next run."""
    previous = approval_modes.get_approval_wiring().set_default(principal, body.mode)
    return SetDefaultApprovalModeResponse(
        mode=body.mode, source="api", previous=previous
    )


@runtime_router.delete("/approval-mode", status_code=204)
def clear_default_approval_mode(
    principal: Principal = Depends(current_principal),
) -> Response:
    """Drop the stored default: ``confirm`` applies again."""
    approval_modes.get_approval_wiring().clear_default(principal)
    return Response(status_code=204)


def _runtime_views(
    definitions: Mapping[str, Definition],
    principal: Principal,
    scoped_user_id: str | None,
    shown: Shown,
) -> list[RuntimeView]:
    """The runtime view of each agent for the caller, in ``definitions``
    order: its bindings, models and schedules read once for all of them."""
    wirings = get_bindings_service().for_callers(definitions, principal)
    models = _models(definitions)
    # A team-member copy shows the mode of the agent it copies.
    mode_ids = {a: copied_agent(a) or a for a in definitions}
    approvals = approval_modes.get_approval_wiring().modes_of(
        set(mode_ids.values()), _run_user_id(principal)
    )
    schedules = _schedules(definitions, scoped_user_id)
    stores, attached = _file_stores(definitions, scoped_user_id)
    # Read only when one of the agents is an ixora/v3 one.
    v3 = {
        agent_id: d.config
        for agent_id, d in definitions.items()
        if isinstance(d, StoredAgent) and d.ixora.get("manifest") == "ixora/v3"
    }
    sources = get_sources_service().views_of(v3) if v3 else {}
    return [
        _runtime_view(
            agent_id,
            definition,
            wirings[agent_id],
            models[agent_id],
            approvals[mode_ids[agent_id]],
            schedules.get(agent_id, []),
            scoped_user_id,
            shown,
            filesystem_view(
                agent_id,
                definition.config if isinstance(definition, StoredAgent) else None,
                stores,
                attached,
            ),
            sources.get(agent_id, []),
        )
        for agent_id, definition in definitions.items()
    ]


def _file_stores(
    definitions: Mapping[str, Definition], scoped_user_id: str | None
) -> tuple[dict[str, FileStore], dict[str, list[AttachedAgent]]]:
    """The shared stores the agents attach, and the agents the caller may see
    that attach each; read only when one of ``definitions`` attaches one."""
    if not any(
        (marker_of(d.config).get("store") or {}).get("scope") == "shared"
        for d in definitions.values()
        if isinstance(d, StoredAgent)
    ):
        return {}, {}
    visible = stored_agents(scoped_user_id, exclude=())
    stores = {store.name: store for store in list_file_stores()}
    return stores, attachments((agent.id, agent.config) for agent in visible)


def _runtime_view(
    agent_id: str,
    definition: Definition,
    view: CallerWiring,
    model: tuple[str | None, ModelRule],
    approval: EffectiveMode,
    schedules: list[ScheduleInfo],
    scoped_user_id: str | None,
    shown: Shown,
    filesystem: FileSystemView,
    sources: list[SourceView],
) -> RuntimeView:
    if isinstance(definition, StoredAgent):
        stored, name = definition, definition.name
        description = definition.config.get("description")
    else:
        stored, name = None, definition[0].obj.name
        description = getattr(definition[0].obj, "description", None)
    try:
        require_owner(
            agent_id, None if stored is None else stored.owner, scoped_user_id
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
        description=description,
        source=source,
        version=stored.version if stored is not None else None,
        source_ref=origin.get("ref"),
        source_commit=origin.get("commit"),
        dirty=origin.get("dirty"),
        profiles=_rows(view, shown),
        unbound=view.unbound,
        bind_command=_bind_command(agent_id, view),
        runnable=view.runnable,
        schedulable=view.schedulable,
        can_bind=can_bind,
        override_ignored=view.override_ignored,
        model=ModelInfo(id=model[0], rule=model[1]),
        approval=ApprovalInfo(mode=approval.mode, rule=approval.rule),
        schedules=schedules,
        filesystem=filesystem,
        sources=sources,
    )


@runtime_router.get("/agents:runtime", response_model=list[RuntimeView])
def list_runtime(
    request: Request, principal: Principal = Depends(current_principal)
) -> list[RuntimeView]:
    """The runtime view of every agent ``GET /agents`` lists for the caller,
    in its order: the code-defined agents, then the stored ones they may see
    (their own, shared, and published), each one the caller may read (a
    caller scoped to ``agents:<id>:read`` sees that agent)."""
    scoped_user_id = get_scoped_user_id(request)
    # This instance's own: another mounted AgentOS may run other agents.
    code_ids = list(getattr(request.app.state, CODE_AGENT_IDS, ()))
    definitions: dict[str, Definition] = {
        agent_id: code_components(agent_id) for agent_id in code_ids
    }
    for stored in stored_agents(scoped_user_id, exclude=code_ids):
        # A code-defined team member or step agent wins over a stored agent
        # with its id, as in the single view.
        definitions[stored.id] = code_components(stored.id) or stored
    ids = readable(getattr(request.state, "scopes", None) or [], "agents")
    if "*" not in ids:
        definitions = {k: v for k, v in definitions.items() if k in ids}
    return _runtime_views(
        definitions, principal, scoped_user_id, _connection_view(request, principal)
    )


@runtime_router.get("/agents/{agent_id}/runtime", response_model=RuntimeView)
def get_runtime(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> RuntimeView:
    """The agent's version, bindings (and what each slot runs on for the
    caller), resolved model, and schedules (J5)."""
    scoped_user_id = get_scoped_user_id(request)
    definitions = {agent_id: _definition(agent_id, scoped_user_id)}
    [view] = _runtime_views(
        definitions, principal, scoped_user_id, _connection_view(request, principal)
    )
    return view


@runtime_router.get("/agents/{agent_id}/inspect", response_model=InspectView)
def inspect_agent(agent_id: str, request: Request) -> InspectView:
    """Every agno setting of the agent as this instance builds it, with agno's
    default and where each value comes from (:mod:`runtime.inspection`)."""
    definition = _definition(agent_id, get_scoped_user_id(request))
    registry = getattr(request.app.state, AGENT_REGISTRY, None)
    try:
        agent = build_agent(agent_id, definition, registry)
    except ComponentRehydrationError as exc:
        raise ApiError(422, "agent_not_loadable", str(exc)) from None
    if agent is None:
        raise _agent_not_found(agent_id)
    _, rule = _models({agent_id: definition})[agent_id]
    return inspect_view(agent_id, agent, definition, rule)


def _v3_agent(agent_id: str, request: Request, *, owner: bool) -> StoredAgent:
    """The stored ixora/v3 agent (404 for another), checked for its owner
    or an admin when ``owner``."""
    scoped_user_id = get_scoped_user_id(request)
    definition = _definition(agent_id, scoped_user_id)
    if owner:
        _require_owner(agent_id, definition, scoped_user_id)
    if not isinstance(definition, StoredAgent):
        raise _agent_not_found(agent_id)
    return definition


@runtime_router.get("/agents/{agent_id}/sources", response_model=list[SourceView])
def get_sources(agent_id: str, request: Request) -> list[SourceView]:
    """The agent's sources ([] for an agent whose manifest declares none);
    each ibmi source's endpoint for its owner or an admin."""
    agent = _v3_agent(agent_id, request, owner=False)
    try:
        _require_owner(agent_id, agent, get_scoped_user_id(request))
    except ApiError:
        endpoints = False
    else:
        endpoints = True
    views = get_sources_service().views_of(
        {agent_id: agent.config}, endpoints=endpoints
    )
    return views.get(agent_id, [])


@runtime_router.post(
    "/agents/{agent_id}/sources:check", response_model=list[SourceCheck]
)
def check_sources(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> list[SourceCheck]:
    """Connect to each of the agent's sources now (its owner or an admin)."""
    agent = _v3_agent(agent_id, request, owner=True)
    return get_sources_service().check(principal, agent_id, agent.config)


@runtime_router.post(
    "/agents/{agent_id}/tools/{tool}:call", response_model=ToolCallResult
)
def call_tool(
    agent_id: str,
    tool: str,
    body: ToolCallRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ToolCallResult:
    """Run one of the agent's Toolbox tools with ``params``, without a model
    (its owner or an admin); returns its rows."""
    import toolbox.service as toolbox

    agent = _v3_agent(agent_id, request, owner=True)
    from app.manifest.compile import DEFINITION_KEY

    definition = agent.config.get(DEFINITION_KEY) or {}
    types = {n: d.get("type") for n, d in (definition.get("sources") or {}).items()}
    source = next(
        (
            name
            for name, tools in source_tools(definition).items()
            if tool in tools and types.get(name) != "ibmi"
        ),
        None,
    )
    if source is None:
        raise ApiError(
            404,
            "tool_not_found",
            f"{agent_id} runs no Toolbox tool named {tool!r}",
        )
    try:
        rows = toolbox.call(agent_id, tool, body.params)
    except toolbox.ToolError as exc:
        raise ApiError(422, "tool_error", exc.detail) from None
    except toolbox.ToolboxNotInstalled as exc:
        raise ApiError(501, "toolbox_not_installed", exc.detail) from None
    except toolbox.ToolboxError as exc:
        raise ApiError(502, "toolbox_unavailable", exc.detail) from None
    return ToolCallResult(tool=tool, source=source, rows=rows)
