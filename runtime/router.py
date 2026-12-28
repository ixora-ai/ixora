"""``/agents/{id}/model``, ``/agents/{id}/approval-mode``, ``/approval-mode``,
``/agents/{id}/runtime``, ``/agents:runtime``, ``/agents/{id}/inspect``,
``/agents/{id}/sources``, ``/agents/{id}/sources:check``,
``/agents/{id}/tools/{tool}:call``.

Wiring routes: they change which model an agent runs and whether its tools
pause, never its definition. Only the agent's owner or an admin may set or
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

The runtime view shows ``runnable`` (a code agent: it has no IBM i tools; a
manifest agent: it is ixora/v3 and every source's
connection exists with its owner enabled; a Studio agent: it has no IBM i
tools), ``approval`` (the approval mode and whether the agent's own setting
or the instance default chose it), ``schedules`` (the caller's own that run
the agent, as agno's ``GET /schedules`` scopes them; an admin's lists
everyone's) and ``sources``. ``/agents:runtime`` is the runtime view of every
agent ``GET /agents`` lists for the caller, read in a fixed number of
queries: a caller who may read only some agents (``agents:<id>:read``) gets
those. Every route reads a stored agent as agno's routes do (its catalog
rule: own, unowned, or published), so another caller's draft is
``agent_not_found``.

A manifest agent's sources (:mod:`sources.service`) show in its runtime view
(``sources``) and on ``GET /agents/{id}/sources``: each source's type, its
connection or Toolbox child state, and the tools it runs. Its owner or an
admin may connect to each source now (``sources:check``) and run one of its
tools without a model (``tools/{tool}:call``, for testing a tool). The call
has no pause, so it refuses with 409 ``tool_needs_approval`` every IBM i tool
that pauses in a run (``validate_and_run_sql``, ``run_cl`` and every YAML
tool declared ``confirm: true``), before any connection opens; the carriers
``list_tools``, ``describe_tool``, ``run_tool`` and ``run_write_tool`` are not
tools of the agent here (404 ``tool_not_found``). A YAML IBM i tool runs
through ``run_tool``'s path, under its statement gate and the connection's
access. A Toolbox tool runs without a pause. A refusal from the IBM i or a
Toolbox call is ``tool_error`` (422), no Toolbox binary
``toolbox_not_installed`` (501), and a child that cannot start
``toolbox_unavailable`` (502); a tool the agent does not run is
``tool_not_found`` (404).

Refusals: ``agent_not_found`` (404), ``agent_not_loadable`` (422, a stored
agent agno cannot rebuild in full), ``not_agent_owner`` (403),
``model_not_in_catalog`` / ``model_unavailable`` (400), and
``model_not_overridable`` (409) for a Studio agent.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal

from agno.exceptions import ComponentRehydrationError
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.schema import PaginatedResponse, paginate_list
from agno.team import Team
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from auth.scopes import readable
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
    file_markers,
    personal_toolkits,
    require_owner,
    served_components,
    stored_agent,
    stored_agents,
    stored_components,
)
from runtime import approvals as approval_modes
from runtime.approvals import (
    ApprovalMode,
    ApprovalRule,
    DefaultSource,
    EffectiveMode,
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
    runnable: bool = Field(
        description=(
            "The agent runs as it is: every source's connection exists and "
            "its owner is enabled (module docs)."
        )
    )
    model: ModelInfo
    approval: ApprovalInfo
    schedules: list[ScheduleInfo]
    filesystem: FileSystemView = Field(
        description="The Company file access and the store the agent attaches."
    )
    sources: list[SourceView] = Field(
        default_factory=list, description="A manifest agent's sources."
    )
    allow_override: bool = Field(
        default=False,
        description="The manifest's allow_override: a person may name other "
        "connections for one run.",
    )
    override_available: bool = Field(
        default=False,
        description="An override is possible now: allow_override is on and the "
        "agent uses no personal toolkit.",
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
    """What agno serves at ``/agents/{agent_id}``: a top-level code agent
    (agno prefers it), else the stored component if the caller may see it
    (agno's catalog rule, as on agno's own routes: another caller's draft is
    not found), else any other code component with the id (a team member, a
    step agent, a team); 404 otherwise."""
    served = served_components("agents", agent_id)
    if served:
        return served
    stored = stored_agent(agent_id, scoped_user_id)
    if stored is not None:
        return stored
    code = code_components(agent_id)
    if not code:
        raise _agent_not_found(agent_id)
    return code


def _require_owner(
    agent_id: str, definition: Definition, scoped_user_id: str | None
) -> None:
    """403 unless the caller is the agent's owner or an admin. An id a
    code-defined component has (a team member, say, beside a stored agent
    agno serves) is admin-only: a setting kept by the id reaches the code
    component too."""
    owner = (
        definition.owner
        if isinstance(definition, StoredAgent) and not code_components(agent_id)
        else None
    )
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


def _runnable(definitions: Mapping[str, Definition]) -> dict[str, bool]:
    """Whether each agent runs as it is (module docs): the sources'
    connections read once for all of them."""
    from uuid import UUID

    from connections.service import get_connections_service
    from runtime.agents import ixora_metadata
    from toolbox.runtime import needs_apply

    ids: dict[str, list[UUID | None]] = {}
    out: dict[str, bool] = {}
    for agent_id, definition in definitions.items():
        if not isinstance(definition, StoredAgent):
            out[agent_id] = not any(c.carries_ibmi for c in definition)
        elif not definition.from_manifest:
            out[agent_id] = not definition.carries_ibmi
        elif ixora_metadata(definition.config).get("manifest") != "ixora/v3" or (
            needs_apply(definition.config)
        ):
            out[agent_id] = False
        else:
            sources = (definition.config.get("dependencies") or {}).get("sources")
            ids[agent_id] = [
                UUID(str(e["connection"])) if e.get("connection") else None
                for e in (sources or {}).values()
            ]
    found = get_connections_service().by_ids(
        i for wanted in ids.values() for i in wanted if i is not None
    )
    for agent_id, wanted in ids.items():
        out[agent_id] = all(
            i is not None
            and (row := found.get(i)) is not None
            and (row.scope == "instance" or not row.owner_disabled)
            for i in wanted
        )
    return out


def _runtime_views(
    definitions: Mapping[str, Definition],
    principal: Principal,
    scoped_user_id: str | None,
    attached: bool = False,
) -> list[RuntimeView]:
    """The runtime view of each agent for the caller, in ``definitions``
    order: its connections, models and schedules read once for all of them.
    ``attached`` adds the agents that attach each one's shared store."""
    runnable = _runnable(definitions)
    models = _models(definitions)
    approvals = approval_modes.get_approval_wiring().modes_of(
        set(definitions), _run_user_id(principal)
    )
    schedules = _schedules(definitions, scoped_user_id)
    stores, by_store = _file_stores(definitions, scoped_user_id, attached)
    # Read only when one of the agents is a manifest one.
    v3 = {
        agent_id: d.config
        for agent_id, d in definitions.items()
        if isinstance(d, StoredAgent) and d.ixora.get("manifest") == "ixora/v3"
    }
    sources = get_sources_service().views_of(v3, principal) if v3 else {}
    return [
        _runtime_view(
            agent_id,
            definition,
            runnable[agent_id],
            models[agent_id],
            approvals[agent_id],
            schedules.get(agent_id, []),
            filesystem_view(
                agent_id,
                definition.config if isinstance(definition, StoredAgent) else None,
                stores,
                by_store,
            ),
            sources.get(agent_id, []),
        )
        for agent_id, definition in definitions.items()
    ]


def _file_stores(
    definitions: Mapping[str, Definition], scoped_user_id: str | None, attached: bool
) -> tuple[dict[str, FileStore], dict[str, list[AttachedAgent]] | None]:
    """The shared stores the agents attach, and with ``attached`` the agents
    the caller may see that attach each; read only when one of
    ``definitions`` attaches one."""
    if not any(
        (marker_of(d.config).get("store") or {}).get("scope") == "shared"
        for d in definitions.values()
        if isinstance(d, StoredAgent)
    ):
        return {}, {}
    stores = {store.name: store for store in list_file_stores()}
    return stores, attachments(file_markers(scoped_user_id)) if attached else None


def _runtime_view(
    agent_id: str,
    definition: Definition,
    runnable: bool,
    model: tuple[str | None, ModelRule],
    approval: EffectiveMode,
    schedules: list[ScheduleInfo],
    filesystem: FileSystemView,
    sources: list[SourceView],
) -> RuntimeView:
    if isinstance(definition, StoredAgent):
        stored, name = definition, definition.name
        description = definition.config.get("description")
    else:
        stored, name = None, definition[0].obj.name
        description = getattr(definition[0].obj, "description", None)
    source: Literal["manifest", "code", "stored"] = (
        "code" if stored is None else "manifest" if stored.from_manifest else "stored"
    )
    origin = stored.ixora.get("source") if stored is not None else None
    origin = origin if isinstance(origin, dict) else {}
    dependencies = stored.config.get("dependencies") if stored is not None else None
    deps = dependencies if isinstance(dependencies, dict) else {}
    allow_override = source == "manifest" and deps.get("allow_override") is True
    return RuntimeView(
        id=agent_id,
        name=name,
        description=description,
        source=source,
        version=stored.version if stored is not None else None,
        source_ref=origin.get("ref"),
        source_commit=origin.get("commit"),
        dirty=origin.get("dirty"),
        runnable=runnable,
        model=ModelInfo(id=model[0], rule=model[1]),
        approval=ApprovalInfo(mode=approval.mode, rule=approval.rule),
        schedules=schedules,
        filesystem=filesystem,
        sources=sources,
        allow_override=allow_override,
        override_available=allow_override and not personal_toolkits(deps),
    )


@runtime_router.get(
    "/agents:runtime", response_model=list[RuntimeView] | PaginatedResponse[RuntimeView]
)
def list_runtime(
    request: Request,
    page: int | None = Query(default=None, ge=1, description="Page number, from 1."),
    limit: int | None = Query(default=None, ge=1, le=100, description="Per page."),
    principal: Principal = Depends(current_principal),
) -> list[RuntimeView] | PaginatedResponse[RuntimeView]:
    """The runtime view of every agent ``GET /agents`` lists for the caller,
    in its order: the code-defined agents, then the stored ones they may see
    (their own, shared, and published), each one the caller may read (a
    caller scoped to ``agents:<id>:read`` sees that agent). ``page`` or
    ``limit`` answers one page with its ``meta``, as ``GET /agents`` does. A
    shared store's ``agents`` is null here: the view of one agent and
    ``GET /file-stores`` list them."""
    scoped_user_id = get_scoped_user_id(request)
    # This instance's own: another mounted AgentOS may run other agents.
    code_ids = list(getattr(request.app.state, CODE_AGENT_IDS, ()))
    # agno serves the stored agent over a code-defined team member or step
    # agent with its id, as in the single view.
    components = stored_components(scoped_user_id, exclude=code_ids)
    ids = readable(getattr(request.state, "scopes", None) or [], "agents")
    listed = [i for i in [*code_ids, *components] if "*" in ids or i in ids]
    # Slice before reading configs, sources and schedules, as agno does.
    paged, meta = paginate_list(listed, page, limit)
    wanted = set(paged)
    definitions: dict[str, Definition] = {
        agent_id: code_components(agent_id)
        for agent_id in code_ids
        if agent_id in wanted
    }
    for stored in stored_agents({k: v for k, v in components.items() if k in wanted}):
        definitions[stored.id] = stored
    views = _runtime_views(definitions, principal, scoped_user_id)
    return views if meta is None else PaginatedResponse(data=views, meta=meta)


@runtime_router.get("/agents/{agent_id}/runtime", response_model=RuntimeView)
def get_runtime(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> RuntimeView:
    """The agent's version, whether it runs, resolved model, approval mode,
    schedules and sources."""
    scoped_user_id = get_scoped_user_id(request)
    definitions = {agent_id: _definition(agent_id, scoped_user_id)}
    [view] = _runtime_views(definitions, principal, scoped_user_id, attached=True)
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
def get_sources(
    agent_id: str, request: Request, principal: Principal = Depends(current_principal)
) -> list[SourceView]:
    """The agent's sources ([] for an agent whose manifest declares none);
    a connection's document only for a caller who may read it."""
    agent = _v3_agent(agent_id, request, owner=False)
    views = get_sources_service().views_of({agent_id: agent.config}, principal)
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


# The IBM i carriers: not tools of the agent for ``:call``.
_CARRIERS = frozenset({"list_tools", "describe_tool", "run_tool", "run_write_tool"})
# Built-in IBM i tools that pause for approval in a run.
_PAUSING = frozenset({"validate_and_run_sql", "run_cl"})


def _needs_approval(agent_id: str, tool: str) -> ApiError:
    return ApiError(
        409,
        "tool_needs_approval",
        f"{tool} pauses for approval in a run of {agent_id}, and a direct call "
        "has no pause. Run it through the agent.",
    )


def _ibmi_call(
    agent_id: str, config: Mapping[str, Any], tool: str
) -> Callable[[Any, Any, dict[str, Any]], Any] | None:
    """How ``:call`` runs ``tool`` when it is one of the agent's IBM i tools
    (a coroutine maker over the toolkit, the stand-in agent and the
    params), else None. Raises the 404 for a carrier and the 409 for a tool
    that pauses: both before any connection opens."""
    from agents.tools.ibmi.backends.mapepire import find_yaml_tool, is_write_tool
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME
    from agents.utils.tools import get_toolsets

    dependencies = config.get("dependencies") or {}
    builtins = {
        str(t.get("name"))
        for t in config.get("tools") or []
        if isinstance(t, dict) and t.get("toolkit") == IBMI_TOOLKIT_NAME
    }
    # The agent's ibmi-sql tools and the tools of its YAML toolsets.
    yaml_tools = set(dependencies.get("ibmi_tool_sources") or {}) | set(
        get_toolsets(*(dependencies.get("ibmi_toolsets") or []))
    )
    if tool in _CARRIERS:
        raise ApiError(
            404,
            "tool_not_found",
            f"{tool} carries other tools in a run; call the tool itself",
        )
    if tool in yaml_tools:
        spec = find_yaml_tool(tool, _Caller(agent_id, dependencies))
        if spec is not None and is_write_tool(spec):
            raise _needs_approval(agent_id, tool)
        return lambda kit, agent, params: kit.run_tool(
            tool, params, run_context=_CallContext(), agent=agent
        )
    if tool in builtins:
        if tool in _PAUSING:
            raise _needs_approval(agent_id, tool)
        return lambda kit, agent, params: getattr(kit, tool)(
            **params, run_context=_CallContext(), agent=agent
        )
    return None


class _Caller:
    """What :func:`find_yaml_tool` reads of a calling agent."""

    def __init__(self, agent_id: str, dependencies: Mapping[str, Any]) -> None:
        self.id = agent_id
        self.dependencies = dict(dependencies)


class _CallContext:
    """The run context of a direct call: no run."""

    run_id = None
    user_id = None
    metadata = None
    session_state: dict[str, Any] = {}


async def _run_ibmi(
    agent_id: str,
    config: Mapping[str, Any],
    call: Callable[[Any, Any, dict[str, Any]], Any],
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run an IBM i tool of the agent as its stored version (the agent
    object agno would load, without a model); its rows, or 422
    ``tool_error`` with the envelope's message."""
    from agno.agent import Agent

    from agents.tools.ibmi import IBMiToolkit
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME
    from runtime.agents import MANIFEST_KEY

    agent = Agent(
        id=agent_id,
        dependencies={**(config.get("dependencies") or {}), MANIFEST_KEY: True},
    )
    envelope = await call(IBMiToolkit(name=IBMI_TOOLKIT_NAME), agent, params)
    if not envelope.ok:
        error = envelope.get("error") or {}
        raise ApiError(
            422, "tool_error", f"{envelope.error_code}: {error.get('message')}"
        )
    data = envelope.data
    if isinstance(data, list):
        return [r if isinstance(r, dict) else {"value": r} for r in data]
    return [data if isinstance(data, dict) else {"value": data}]


def _toolbox_call(
    agent_id: str,
    version: int | None,
    config: dict[str, Any],
    tool: str,
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run one Toolbox tool of the agent's current version, on its process."""
    import toolbox.service as toolbox
    from auth.context import current_principal
    from runtime.resolve import SourceConnectionGone
    from sources.service import get_sources_service
    from toolbox.runtime import owner_refusal

    try:
        key = get_sources_service().agent_key(agent_id, version, config)
    except SourceConnectionGone as exc:
        raise ApiError(
            409, "source_connection_gone", str(exc), agent=agent_id
        ) from None
    if key is None:
        raise ApiError(404, "tool_not_found", f"{agent_id} runs no Toolbox tool")
    # As a run's call would be refused: before any process starts.
    refusal = owner_refusal(agent_id, key)
    if refusal is not None:
        raise ApiError(409, "connection_owner_disabled", refusal, agent=agent_id)
    return toolbox.call(key, tool, params, actor=current_principal.get())


@runtime_router.post(
    "/agents/{agent_id}/tools/{tool}:call", response_model=ToolCallResult
)
async def call_tool(
    agent_id: str,
    tool: str,
    body: ToolCallRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ToolCallResult:
    """Run one of the agent's tools with ``params``, without a model (its
    owner or an admin); returns its rows (module docs)."""
    import toolbox.service as toolbox
    from app.manifest.compile import DEFINITION_KEY
    from runtime.guard import connection_refusal
    from runtime.resolve import tool_source

    agent = await run_in_threadpool(_v3_agent, agent_id, request, owner=True)
    ibmi = _ibmi_call(agent_id, agent.config, tool)
    if ibmi is not None:
        refusal = await run_in_threadpool(connection_refusal, agent_id, agent.config)
        if refusal is not None:
            raise refusal
        rows = await _run_ibmi(agent_id, agent.config, ibmi, body.params)
        dependencies = agent.config.get("dependencies") or {}
        yaml_tool = tool in (dependencies.get("ibmi_tool_sources") or {})
        source = tool_source(dependencies, tool if yaml_tool else None)
        return ToolCallResult(tool=tool, source=source or "", rows=rows)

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
            f"{agent_id} runs no tool named {tool!r}",
        )
    try:
        rows = await run_in_threadpool(
            _toolbox_call, agent_id, agent.version, agent.config, tool, body.params
        )
    except toolbox.ToolError as exc:
        # Toolbox's call-time text does not name the source.
        raise ApiError(
            422, "tool_error", f"{source}: {exc.detail}", source=source
        ) from None
    except toolbox.ToolboxAtCapacity as exc:
        raise ApiError(
            503, "toolbox_at_capacity", exc.detail, headers={"Retry-After": "5"}
        ) from None
    except toolbox.ToolboxNotInstalled as exc:
        raise ApiError(501, "toolbox_not_installed", exc.detail) from None
    except toolbox.ToolboxError as exc:
        raise ApiError(502, "toolbox_unavailable", exc.detail) from None
    return ToolCallResult(tool=tool, source=source, rows=rows)
