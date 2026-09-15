"""
Agents Builder Router
=====================

First-class HTTP surface for creating/updating IBM i agents from a friendly,
git-committable manifest — the server side of ``ixora agents create|apply|
update|delete``.

A single upsert endpoint (``POST /agents:apply``) expands the friendly spec
into the agno component config (reusing the assembly/validation contract in
``agents.tools.ibmi_studio_shared`` — shared with the StudioTools-backed
``IBMiStudioTools`` so both paths produce byte-identical configs), storing any
IBM i SQL tools in ``config.dependencies.ibmi_tools`` (the CLI backend
materializes them per run), and persists the component via the agno ``db`` layer
directly — no self-HTTP round-trip (which would re-enter the auth middleware) and
no restart (DB-backed agents rehydrate per run via ``Agent.from_dict``).

Auth: the router inherits the app-wide ``APIKeyAuthMiddleware`` exactly like
agno's own ``/components`` route. It deliberately adds no route-level scope
dependency — that would 403 the local unauthenticated stack, which is the
primary path.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from agno.db.base import ComponentDependencyError
from agno.db.base import ComponentType as DbComponentType

# agno's own create-component handler runs this to enrich ``config["db"]`` with
# the resolved db's connection details. Reusing it keeps our stored config
# byte-identical to the proven ``POST /components`` path. If agno renames it,
# the integration rehydration test fails loudly.
from agno.os.routers.components.components import _resolve_db_in_config
from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field

from agents.config import DEFAULT_MODEL_ID
from agents.tools.ibmi_studio_shared import (
    _IBMI_CLI_TOOLS,
    _LEGACY_MEMORY_KEYS,
    _apply_learning,
    _build_agent_config,
    _build_dependencies,
    _canonicalize_tools_dict,
    _coerce_json_object,
    _resolve_model_dict,
)
from db import get_postgres_db
from learning import LEARNING_MACHINE_NAME

logger = logging.getLogger(__name__)

agents_builder_router = APIRouter(tags=["agents-builder"])

# Knobs `_build_agent_config` accepts as named params; anything else under
# `options` falls through to `config_overrides`.
_KNOWN_OPTION_KEYS: tuple[str, ...] = (
    "num_history_runs",
    "add_history_to_context",
    "session_state",
    "add_session_state_to_context",
    "enable_agentic_state",
    "enable_agentic_memory",
    "update_memory_on_run",
    "learning_name",
    "enable_learning",
)
# The learning knobs are authored into ``config["learning"]`` by
# ``_apply_learning``, never stored under their own names.
_LEARNING_OPTION_KEYS: tuple[str, ...] = ("learning_name", "enable_learning")

_VALID_MODES: tuple[str, ...] = ("create", "apply", "update")
_VALID_STAGES: tuple[str, ...] = ("published", "draft")


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class ApplyAgentRequest(BaseModel):
    """Friendly agent manifest. All fields optional so a sparse ``update`` can
    use ``model_fields_set`` to touch only what the caller provided.

    ``extra="forbid"`` so an unknown/typo'd key (e.g. ``instructionz``) is
    rejected with a 422 rather than silently dropped — the CLI catches this
    client-side first, this guards every other caller.
    """

    model_config = ConfigDict(extra="forbid")

    kind: str = "Agent"
    id: str | None = None
    name: str | None = None
    description: str | None = None
    model: str | None = None
    db: str | None = None
    knowledge: str | None = None
    stage: str | None = None
    instructions: str | None = None
    toolsets: list[str] | None = None
    ibmiTools: list[dict[str, Any]] | None = None
    options: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    mode: str = "apply"


class ApplyAgentResponse(BaseModel):
    component_id: str
    stage: str
    version: int | None = None
    action: str  # created | updated | unchanged
    config_keys: list[str] = Field(default_factory=list)
    stripped_overrides: list[str] = Field(default_factory=list)
    tools_written: int = 0


# ---------------------------------------------------------------------------
# Helpers (pure-ish; no event-loop concerns — called inside asyncio.to_thread)
# ---------------------------------------------------------------------------


def _slug(name: str) -> str:
    """Deterministic slug: lowercase, non-alnum runs → '-', trimmed."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


def _primary_db_id() -> str:
    """Registry primary db id (``agentos-db``) — the only ``create_db_entries`` entry."""
    return get_postgres_db().id


def _validate_db_id(db_id: str) -> None:
    from registry.databases import create_db_entries

    available = [getattr(d, "id", None) for d in create_db_entries()]
    if db_id not in available:
        names = ", ".join(a for a in available if a)
        raise _bad_request(f"Unknown db {db_id!r}. Available: {names}.")


def _validate_knowledge_name(name: str) -> None:
    from registry.databases import create_knowledge_entries

    available = [k.name for k in create_knowledge_entries()]
    if name not in available:
        names = ", ".join(a for a in available if a)
        raise _bad_request(f"Unknown knowledge base {name!r}. Available: {names}.")


def _validate_learning_name(name: str | None) -> None:
    """Refuse a ``learning_name`` the registry does not declare.

    ``None`` (omitted) and ``""`` (detach) pass. The platform declares exactly
    one machine, so the check is against its name rather than a registry
    build — a stored reference to any other name would fail strict dispatch.
    """
    if name and name != LEARNING_MACHINE_NAME:
        raise _bad_request(
            f"Unknown learning machine {name!r}. Available: {LEARNING_MACHINE_NAME}."
        )


def _validate_toolsets(toolsets: list[str]) -> None:
    from agents.utils.tools import list_toolsets

    available = list_toolsets()
    unknown = [ts for ts in toolsets if ts not in available]
    if unknown:
        raise _bad_request(
            f"Unknown toolsets: {', '.join(unknown)}. "
            f"Available: {', '.join(sorted(available))}."
        )


def _merge_ibmi_tools(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge ``ibmiTools`` entries (file fragments and/or inline defs) into a
    single sql-tools-config mapping ``{sources?, tools}``.

    An entry with a top-level ``tools``/``sources`` key is a tools-file
    fragment; otherwise its top-level keys are taken as inline tool names.
    """
    combined_tools: dict[str, Any] = {}
    combined_sources: dict[str, Any] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise _bad_request("Each ibmiTools entry must be a mapping.")
        if "tools" in entry or "sources" in entry:
            tools = entry.get("tools") or {}
            sources = entry.get("sources") or {}
            if not isinstance(tools, dict) or not isinstance(sources, dict):
                raise _bad_request("ibmiTools 'tools'/'sources' must be mappings.")
            combined_tools.update(tools)
            combined_sources.update(sources)
        else:
            combined_tools.update(entry)
    merged: dict[str, Any] = {}
    if combined_sources:
        merged["sources"] = combined_sources
    if combined_tools:
        merged["tools"] = combined_tools
    return merged


def _canonicalize_ibmi_tools(
    ibmi_tools: list[dict[str, Any]],
) -> tuple[str | None, int]:
    """Merge + validate ``ibmiTools`` into a canonical YAML string for storage.

    Returns ``(canonical_yaml | None, tool_count)``. The YAML is stored in
    ``config.dependencies.ibmi_tools`` (not written to disk); the CLI backend
    materializes it per run, injecting default sources then — so the stored
    string carries no credential-shaped placeholders.
    """
    merged = _merge_ibmi_tools(ibmi_tools)
    if not merged.get("tools"):
        return None, 0
    canonical, errors = _canonicalize_tools_dict(merged)
    if errors:
        raise _bad_request("Invalid IBM i tool YAML: " + "; ".join(errors))
    return canonical, len(merged["tools"])


def _split_options(
    options: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split ``options`` into (known builder kwargs, config_overrides)."""
    options = options or {}
    known = {k: options[k] for k in _KNOWN_OPTION_KEYS if k in options}
    overrides = {k: v for k, v in options.items() if k not in _KNOWN_OPTION_KEYS}
    return known, overrides


def _resolved_model_dict(model_id: str) -> dict[str, Any]:
    model_dict, err = _resolve_model_dict(model_id)
    if model_dict is None:
        raise _bad_request(err or f"Bad model {model_id!r}.")
    return model_dict


def _check_memory_exclusivity(known: dict[str, Any]) -> None:
    """Reject options that ask for two writers of the same user memory.

    The legacy pair excludes each other, and either excludes learning: a
    learning machine with user_memory and the legacy flags both register
    ``update_user_memory``, and the legacy tool would shadow the store's.
    """
    legacy = [k for k in _LEGACY_MEMORY_KEYS if known.get(k)]
    if len(legacy) == 2:
        raise _bad_request(
            "enable_agentic_memory and update_memory_on_run are mutually exclusive."
        )
    if legacy and (known.get("learning_name") or known.get("enable_learning")):
        raise _bad_request(
            f"{legacy[0]} and learning are mutually exclusive: both register "
            "update_user_memory. Use learning (enable_learning / learning_name) "
            "for user memory."
        )
    _validate_learning_name(known.get("learning_name"))


def _build_dependencies_checked(
    agent_id: str, toolsets: list[str], ibmi_tools_yaml: str | None = None
) -> dict[str, Any]:
    """Shared :func:`_build_dependencies`, surfacing scope errors as HTTP 400."""
    try:
        return _build_dependencies(agent_id, toolsets, ibmi_tools_yaml=ibmi_tools_yaml)
    except ValueError as exc:
        raise _bad_request(str(exc)) from exc


def _build_full_config(
    body: ApplyAgentRequest, agent_id: str
) -> tuple[dict[str, Any], list[str], int]:
    """Assemble the complete component config from a full manifest (create/
    apply). Returns ``(config, stripped_overrides, tools_written)``.
    """
    name = (body.name or "").strip()
    if not name:
        raise _bad_request("'name' is required.")

    db_id = body.db if body.db and body.db != "default" else _primary_db_id()
    _validate_db_id(db_id)

    toolsets = body.toolsets or []
    _validate_toolsets(toolsets)

    model_dict = _resolved_model_dict(body.model or DEFAULT_MODEL_ID)

    known, overrides = _split_options(body.options)
    _check_memory_exclusivity(known)

    session_state, err = _coerce_json_object(
        known.get("session_state"), "session_state"
    )
    if err is not None:
        raise _bad_request(err)
    metadata, err = _coerce_json_object(body.metadata, "metadata")
    if err is not None:
        raise _bad_request(err)
    overrides_c, err = _coerce_json_object(overrides, "options")
    if err is not None:
        raise _bad_request(err)
    overrides = overrides_c or {}

    # Custom tools travel in the config (dependencies.ibmi_tools), not on disk;
    # the scope extras are derived from the same canonical YAML.
    ibmi_tools_yaml, tools_written = _canonicalize_ibmi_tools(body.ibmiTools or [])
    dependencies = _build_dependencies_checked(agent_id, toolsets, ibmi_tools_yaml)

    config, stripped = _build_agent_config(
        name=name,
        description=body.description or "",
        instructions=body.instructions or "",
        model_dict=model_dict,
        db_id=db_id,
        dependencies=dependencies,
        num_history_runs=known.get("num_history_runs"),
        add_history_to_context=known.get("add_history_to_context"),
        session_state=session_state or None,
        add_session_state_to_context=known.get("add_session_state_to_context"),
        enable_agentic_state=known.get("enable_agentic_state"),
        enable_agentic_memory=known.get("enable_agentic_memory"),
        update_memory_on_run=known.get("update_memory_on_run"),
        learning_name=known.get("learning_name"),
        enable_learning=known.get("enable_learning"),
        metadata=metadata or None,
        config_overrides=overrides,
    )
    config = _resolve_db_in_config(config, get_postgres_db(), None)
    if body.knowledge:
        _validate_knowledge_name(body.knowledge)
        config["knowledge"] = {"name": body.knowledge}
    return config, stripped, tools_written


def _merge_partial_config(
    current: dict[str, Any], body: ApplyAgentRequest, agent_id: str
) -> tuple[dict[str, Any], list[str], int]:
    """Apply only the fields the caller actually set onto the current config
    (sparse ``update``). Mirrors ``IBMiStudioTools.edit_agent``.
    """
    provided = body.model_fields_set
    new_config: dict[str, Any] = dict(current)
    stripped: list[str] = []
    tools_written = 0

    if "name" in provided:
        name = (body.name or "").strip()
        if not name:
            raise _bad_request("'name' cannot be empty.")
        new_config["name"] = name
    if "description" in provided:
        new_config["description"] = body.description or ""
    if "instructions" in provided:
        new_config["instructions"] = body.instructions or ""
    if "model" in provided and body.model:
        new_config["model"] = _resolved_model_dict(body.model)
    if "db" in provided:
        db_id = body.db if body.db and body.db != "default" else _primary_db_id()
        _validate_db_id(db_id)
        new_config["db"] = {"id": db_id}
    if "knowledge" in provided:
        if body.knowledge:
            _validate_knowledge_name(body.knowledge)
            new_config["knowledge"] = {"name": body.knowledge}
        else:
            new_config.pop("knowledge", None)
    if "metadata" in provided:
        metadata, err = _coerce_json_object(body.metadata, "metadata")
        if err is not None:
            raise _bad_request(err)
        new_config["metadata"] = metadata

    if "options" in provided:
        known, overrides = _split_options(body.options)
        _check_memory_exclusivity(known)
        for key, val in known.items():
            if key in _LEARNING_OPTION_KEYS:
                continue
            if key == "session_state":
                val, err = _coerce_json_object(val, "session_state")
                if err is not None:
                    raise _bad_request(err)
            new_config[key] = val
        # Switching an agent to learning drops the legacy pair it carried
        # (mirrors agno Studio); adding a legacy flag to a learning agent is
        # refused below instead.
        _apply_learning(
            new_config, known.get("learning_name"), known.get("enable_learning")
        )
        overrides_c, err = _coerce_json_object(overrides, "options")
        if err is not None:
            raise _bad_request(err)
        for k, v in (overrides_c or {}).items():
            if k in ("tools", "dependencies", "db"):
                stripped.append(k)
                continue
            new_config[k] = v

    # Validate everything that can fail BEFORE writing tools.yaml to disk, so a
    # rejected update never leaves an orphaned tool file out of sync with the
    # (un-persisted) config.
    if new_config.get("enable_agentic_memory") and new_config.get(
        "update_memory_on_run"
    ):
        raise _bad_request(
            "Resulting config has both enable_agentic_memory and "
            "update_memory_on_run set — they are mutually exclusive."
        )
    if new_config.get("learning") and any(
        new_config.get(k) for k in _LEGACY_MEMORY_KEYS
    ):
        raise _bad_request(
            "Resulting config has both learning and a legacy memory flag "
            "(enable_agentic_memory / update_memory_on_run) set — they are "
            "mutually exclusive; both register update_user_memory."
        )
    if "toolsets" in provided and body.toolsets is not None:
        _validate_toolsets(body.toolsets)

    # Rebuild scope when tools or toolsets change. Custom tools live in the
    # config; a toolsets-only change preserves the existing ibmi_tools YAML.
    if "ibmiTools" in provided or "toolsets" in provided:
        cur_deps = current.get("dependencies") or {}
        if "ibmiTools" in provided:
            ibmi_tools_yaml, tools_written = _canonicalize_ibmi_tools(
                body.ibmiTools or []
            )
        else:
            ibmi_tools_yaml = cur_deps.get("ibmi_tools")
        toolsets = body.toolsets
        if toolsets is None:
            toolsets = cur_deps.get("ibmi_toolsets", [])
        new_config["dependencies"] = _build_dependencies_checked(
            agent_id, list(toolsets), ibmi_tools_yaml
        )

    # The fixed IBM i CLI toolkit is not user-editable, so it is re-stamped
    # rather than carried over — that is what heals a pre-agno-3.0 agent whose
    # stored config still holds unresolvable name-only tool dicts.
    new_config["tools"] = [dict(t) for t in _IBMI_CLI_TOOLS]
    new_config = _resolve_db_in_config(new_config, get_postgres_db(), None)
    return new_config, stripped, tools_written


# ---------------------------------------------------------------------------
# Sync workers (run inside asyncio.to_thread — blocking db + fs I/O)
# ---------------------------------------------------------------------------


def _apply_agent_sync(body: ApplyAgentRequest) -> dict[str, Any]:
    if body.kind != "Agent":
        raise _bad_request(f"Unsupported kind {body.kind!r}; only 'Agent' in v1.")
    if body.mode not in _VALID_MODES:
        raise _bad_request(f"mode must be one of {_VALID_MODES}, got {body.mode!r}.")

    # Resolve identity.
    component_id = (body.id or "").strip()
    if not component_id:
        if not (body.name or "").strip():
            raise _bad_request("Provide an 'id' or a 'name' to derive it from.")
        component_id = _slug(body.name or "")
    if not component_id:
        raise _bad_request("Resolved id is empty; pass an explicit 'id'.")

    db = get_postgres_db()
    existing = db.get_component(component_id)
    stage = body.stage or "published"
    if stage not in _VALID_STAGES:
        raise _bad_request(
            f"stage must be one of {', '.join(_VALID_STAGES)}, got {stage!r}."
        )

    # An archived agent keeps its id reserved (agno 3.0 archive semantics) but
    # is invisible to the plain read above; name the real cause rather than
    # letting it surface as "already exists" / "not found".
    if existing is None and db.get_component(component_id, include_deleted=True):
        raise HTTPException(
            status_code=409,
            detail=f"Agent '{component_id}' is archived; restore it first "
            f"(POST /components/{component_id}/restore)",
        )

    if body.mode == "create" and existing is not None:
        raise HTTPException(
            status_code=409, detail=f"Agent '{component_id}' already exists"
        )
    if body.mode == "update" and existing is None:
        raise HTTPException(status_code=404, detail=f"Agent '{component_id}' not found")

    # --- update: sparse merge onto the current config ---
    if body.mode == "update":
        current = db.get_config(component_id)
        if current is None:
            raise HTTPException(
                status_code=404,
                detail=f"Agent '{component_id}' has no current config",
            )
        new_config, stripped, tools_written = _merge_partial_config(
            current.get("config") or {}, body, component_id
        )
        result = db.upsert_config(
            component_id=component_id,
            config=new_config,
            version=None,
            stage=stage,
            notes="update via /agents:apply",
        )
        return {
            "component_id": component_id,
            "stage": stage,
            "version": result.get("version"),
            "action": "updated",
            "config_keys": sorted(new_config.keys()),
            "stripped_overrides": stripped,
            "tools_written": tools_written,
        }

    # --- create / apply: build the full config ---
    config, stripped, tools_written = _build_full_config(body, component_id)

    if existing is None:
        try:
            _, config_row = db.create_component_with_config(
                component_id=component_id,
                component_type=DbComponentType.AGENT,
                name=config["name"],
                description=body.description or "",
                metadata=body.metadata or None,
                config=config,
                stage=stage,
            )
        except ValueError as exc:
            # agno raises ValueError on a duplicate component_id (e.g. a row
            # soft-deleted by another path still occupies the id). Surface a
            # clean 409 instead of an unhandled 500.
            raise HTTPException(
                status_code=409, detail=f"Agent '{component_id}' already exists"
            ) from exc
        logger.info("Created agent '%s' stage=%s", component_id, stage)
        return {
            "component_id": component_id,
            "stage": stage,
            "version": config_row.get("version"),
            "action": "created",
            "config_keys": sorted(config.keys()),
            "stripped_overrides": stripped,
            "tools_written": tools_written,
        }

    # apply onto an existing component: new version only on a real diff
    # (config bytes AND the requested stage both unchanged).
    current = db.get_config(component_id)
    if (
        current is not None
        and current.get("config") == config
        and current.get("stage") == stage
    ):
        return {
            "component_id": component_id,
            "stage": current.get("stage", stage),
            "version": current.get("version"),
            "action": "unchanged",
            "config_keys": sorted(config.keys()),
            "stripped_overrides": stripped,
            "tools_written": tools_written,
        }
    result = db.upsert_config(
        component_id=component_id,
        config=config,
        version=None,
        stage=stage,
        notes="apply via /agents:apply",
    )
    logger.info("Applied new config version for agent '%s'", component_id)
    return {
        "component_id": component_id,
        "stage": stage,
        "version": result.get("version"),
        "action": "updated",
        "config_keys": sorted(config.keys()),
        "stripped_overrides": stripped,
        "tools_written": tools_written,
    }


def _delete_agent_sync(component_id: str) -> None:
    db = get_postgres_db()
    # Archive (agno 3.0 ``DELETE /components/{id}`` semantics), never hard
    # delete: the cascade disables every schedule aimed at the agent, and
    # agno's enable route refuses to re-arm them only while the archived row
    # still exists. A hard delete left nothing for that guard to see, so a
    # schedule disabled by the cascade could be re-enabled against a target
    # that was gone (#254). Restore via ``POST /components/{id}/restore``
    # brings the agent and its schedules back; the legacy ``user_tools/<id>``
    # directory is left in place for the same reason.
    try:
        archived = db.delete_component(component_id)
    except ComponentDependencyError as exc:
        # A live team still pins this agent; agno's own delete route answers 409.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not archived:
        raise HTTPException(status_code=404, detail=f"Agent '{component_id}' not found")
    logger.info("Archived agent '%s'", component_id)


# ---------------------------------------------------------------------------
# Routes (async shells; blocking work offloaded to a worker thread)
# ---------------------------------------------------------------------------


@agents_builder_router.post("/agents:apply", response_model=ApplyAgentResponse)
async def apply_agent(body: ApplyAgentRequest) -> dict[str, Any]:
    """Create, apply (upsert), or update an IBM i agent from a friendly manifest."""
    return await asyncio.to_thread(_apply_agent_sync, body)


@agents_builder_router.delete("/agents/{component_id}", status_code=204)
async def delete_agent(
    component_id: str = Path(description="Agent / component id"),
) -> None:
    """Archive a DB-backed agent component (restore via ``POST /components/{id}/restore``)."""
    await asyncio.to_thread(_delete_agent_sync, component_id)


def _list_toolsets_sync() -> list[dict[str, Any]]:
    from agents.utils.tools import get_toolsets_metadata, list_toolsets

    return get_toolsets_metadata(*list_toolsets())


def _get_toolset_sync(name: str) -> dict[str, Any]:
    from agents.utils.tools import get_toolset_raw

    try:
        return get_toolset_raw(name)
    except KeyError:
        raise HTTPException(
            status_code=404, detail=f"Toolset '{name}' not found"
        ) from None


@agents_builder_router.get("/toolsets")
async def list_toolsets_route() -> list[dict[str, Any]]:
    """List the curated IBM i toolset catalog (name, title, description, tool_count)."""
    return await asyncio.to_thread(_list_toolsets_sync)


@agents_builder_router.get("/toolsets/{name}")
async def get_toolset_route(
    name: str = Path(description="Toolset name"),
) -> dict[str, Any]:
    """Return one toolset's raw entry (tools, source, title, description, tool_metadata)."""
    return await asyncio.to_thread(_get_toolset_sync, name)
