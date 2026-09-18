"""
Agents Builder Router
=====================

The two builder routes agno's native ``/components`` surface does not cover:

- ``DELETE /agents/{id}`` — archive a DB-backed agent **and** disable every
  schedule aimed at it in the same transaction (agno's own delete leaves the
  schedules armed).
- ``GET /toolsets`` / ``GET /toolsets/{name}`` — the curated IBM i toolset
  catalog manifests validate against.

Creating and updating agents is ``POST /components:compile`` (``app/manifest``)
followed by agno's native ``POST /components`` / ``POST /components/{id}/configs``
from the ``ixora`` CLI — see docs/agent-builder.md and ixora#275.

Auth: inherits the app-wide ``APIKeyAuthMiddleware`` exactly like agno's own
routes; no route-level scope, so the unauthenticated local stack keeps working.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agno.db.base import ComponentDependencyError
from fastapi import APIRouter, HTTPException, Path

from db import get_postgres_db

logger = logging.getLogger(__name__)

agents_builder_router = APIRouter(tags=["agents-builder"])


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
