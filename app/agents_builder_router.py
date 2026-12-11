"""
Agents Builder Router
=====================

The two builder routes agno's native ``/components`` surface does not cover:

- ``DELETE /agents/{id}`` — archive a DB-backed agent (agno disables every
  schedule aimed at it in the same transaction) and forget its wiring and
  sources, so the connections they held can be removed. Only its owner or an admin may
  (:func:`runtime.agents.require_owner`, 403 ``not_agent_owner``). The agent
  is read as agno's routes read it (its catalog rule: own, unowned, or
  published), so another caller's draft is 404 ``agent_not_found``, and so
  is a team or workflow id.
- ``GET /toolsets`` / ``GET /toolsets/{name}`` — the curated IBM i toolset
  catalog manifests validate against; one toolset carries each tool's SQL
  ``statement``, so choosing a toolset over a custom tool rests on the SQL.
  The reserved ``sql``, ``discovery`` and ``cl`` come first: their tools are
  the built-in IBM i tools (``source: builtin``, no statement).

Creating and updating agents is ``POST /manifests:apply`` (``app/manifest``).

Auth: agno's ``AuthMiddleware`` and ixora's ``CallerMiddleware`` apply the
same route scopes as for agno's own routes (``auth/scopes.py``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agno.db.base import ComponentDependencyError, ComponentType
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.routers.components.components import _conflict_detail
from fastapi import APIRouter, HTTPException, Path, Request

from app.errors import ApiError
from app.manifest.guard import forget_agent
from db import get_postgres_db
from runtime.agents import NotAgentOwner, require_owner

logger = logging.getLogger(__name__)

agents_builder_router = APIRouter(tags=["agents-builder"])


def _agent_not_found(component_id: str) -> ApiError:
    return ApiError(404, "agent_not_found", f"Agent '{component_id}' not found")


def _delete_agent_sync(component_id: str, scoped_user_id: str | None) -> None:
    db = get_postgres_db()
    # Agents only: a team or workflow is archived under its own scope
    # (agno's DELETE /components/{id}), not agents:delete.
    existing = db.get_component(
        component_id, component_type=ComponentType.AGENT, user_id=scoped_user_id
    )
    if existing is None:
        raise _agent_not_found(component_id)
    try:
        require_owner(component_id, existing.get("user_id"), scoped_user_id)
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from exc
    # Archive (agno 3.0 ``DELETE /components/{id}`` semantics), never hard
    # delete: the cascade disables every schedule aimed at the agent, and
    # agno's enable route refuses to re-arm them only while the archived row
    # still exists. A hard delete left nothing for that guard to see, so a
    # schedule disabled by the cascade could be re-enabled against a target
    # that was gone (#254). Restore via ``POST /components/{id}/restore``
    # brings the agent back; its schedules stay disabled until resumed. The
    # legacy ``user_tools/<id>`` directory is left in place for the restore.
    try:
        # Scoped as agno's DELETE /components/{id}: only the caller's own live
        # parents veto, and the ownership re-check runs in the transaction.
        archived = db.delete_component(component_id, user_id=scoped_user_id)
    except ComponentDependencyError as exc:
        # A live team still pins this agent; agno's own delete route answers
        # 409, with the ids the caller may not see redacted.
        raise HTTPException(
            status_code=409,
            detail=_conflict_detail(db, component_id, scoped_user_id, exc),
        ) from exc
    if not archived:
        raise _agent_not_found(component_id)
    logger.info("Archived agent '%s'", component_id)
    forget_agent(component_id)


@agents_builder_router.delete("/agents/{component_id}", status_code=204)
async def delete_agent(
    request: Request,
    component_id: str = Path(description="Agent / component id"),
) -> None:
    """Archive a DB-backed agent and forget its wiring and sources (restore
    via ``POST /components/{id}/restore``, then apply its manifest again).
    Owner or admin only."""
    await asyncio.to_thread(
        _delete_agent_sync, component_id, get_scoped_user_id(request)
    )


def _reserved_toolset(name: str) -> dict[str, Any]:
    """A reserved toolset (``sql``, ``discovery``, ``cl``) in the shape of
    a YAML toolset's raw entry: its tools are built-in toolkit methods."""
    from agents.tools.ibmi_studio_shared import (
        _IBMI_TOOLS,
        RESERVED_TOOLSET_DESCRIPTIONS,
        RESERVED_TOOLSETS,
    )

    title, description = RESERVED_TOOLSET_DESCRIPTIONS[name]
    tools = RESERVED_TOOLSETS[name]
    described = {t["name"]: t.get("description") or "" for t in _IBMI_TOOLS}
    return {
        "tools": list(tools),
        "source": "builtin",
        "title": title,
        "description": description,
        "tool_metadata": {tool: {"description": described[tool]} for tool in tools},
    }


def _list_toolsets_sync() -> list[dict[str, Any]]:
    from agents.tools.ibmi_studio_shared import RESERVED_TOOLSETS
    from agents.utils.tools import get_toolsets_metadata, list_toolsets

    reserved = []
    for name in RESERVED_TOOLSETS:
        entry = _reserved_toolset(name)
        reserved.append(
            {
                "name": name,
                "title": entry["title"],
                "description": entry["description"],
                "tool_count": len(entry["tools"]),
            }
        )
    return reserved + get_toolsets_metadata(*list_toolsets())


def _get_toolset_sync(name: str) -> dict[str, Any]:
    from agents.tools.ibmi.backends.mapepire import find_yaml_tool
    from agents.tools.ibmi_studio_shared import RESERVED_TOOLSETS
    from agents.utils.tools import get_toolset_raw

    if name in RESERVED_TOOLSETS:
        return _reserved_toolset(name)
    try:
        raw = get_toolset_raw(name)
    except KeyError:
        raise HTTPException(
            status_code=404, detail=f"Toolset '{name}' not found"
        ) from None
    # New dicts: the raw entry is a shallow copy of the process-wide catalog.
    metadata: dict[str, Any] = {}
    for tool, meta in (raw.get("tool_metadata") or {}).items():
        spec = find_yaml_tool(tool, None)
        statement = spec.get("statement") if spec else None
        metadata[tool] = {**meta, "statement": statement} if statement else dict(meta)
    return {**raw, "tool_metadata": metadata}


@agents_builder_router.get("/toolsets")
async def list_toolsets_route() -> list[dict[str, Any]]:
    """List the curated IBM i toolset catalog (name, title, description, tool_count)."""
    return await asyncio.to_thread(_list_toolsets_sync)


@agents_builder_router.get("/toolsets/{name}")
async def get_toolset_route(
    name: str = Path(description="Toolset name"),
) -> dict[str, Any]:
    """Return one toolset's raw entry (tools, source, title, description,
    tool_metadata), with each tool's SQL ``statement`` in its metadata."""
    return await asyncio.to_thread(_get_toolset_sync, name)
