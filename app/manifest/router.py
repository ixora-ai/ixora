"""Manifest routes: apply, diff, schema, versions, rollback.

- ``POST /manifests:apply`` — write a bundle as a new published version when
  its definition changed (:mod:`app.manifest.apply`).
- ``POST /manifests:diff`` — the same body and answer, without the write.
- ``GET /manifests/schema`` — the v2 manifest JSON Schema.
- ``GET /agents/{id}/versions`` — version history with git source.
- ``POST /agents/{id}/versions/{version}/current`` — roll back (or forward).

Manifest agents are instance-level components (no owner); any principal may
apply or roll them back. Mounted before AgentOS so these paths win.

Refusals: ``manifest_invalid`` (400), ``version_conflict`` (409, with
``current_version``; also ``agent_id_taken`` / ``agent_archived`` for an id
no manifest may take), ``agent_not_found`` / ``version_not_found`` (404),
``invalid_version`` (400, a draft or a version pinning an archived member).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from agno.db.base import ComponentType, project_config_identity
from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, Depends, Path, Request

from app.errors import ApiError, ApiRoute
from app.manifest.apply import ApplyConflict, run
from app.manifest.schema import (
    ApplyResult,
    Bundle,
    ManifestError,
    RollbackResult,
    VersionInfo,
    manifest_json_schema,
)
from auth.dependencies import current_principal
from db import get_postgres_db

manifest_router = APIRouter(tags=["manifests"], route_class=ApiRoute)


async def _run(request: Request, body: Bundle, *, write: bool) -> Any:
    try:
        return await run(body, write=write, scoped_user_id=get_scoped_user_id(request))
    except ManifestError as exc:
        raise ApiError(400, "manifest_invalid", exc.detail) from exc
    except ApplyConflict as exc:
        raise ApiError(
            409, exc.error_id, exc.detail, current_version=exc.current_version
        ) from exc


@manifest_router.post(
    "/manifests:apply",
    response_model=ApplyResult,
    dependencies=[Depends(current_principal)],
)
async def apply_manifest(request: Request, body: Bundle) -> Any:
    """Apply a bundle: a new published version only when the definition changed."""
    return await _run(request, body, write=True)


@manifest_router.post(
    "/manifests:diff",
    response_model=ApplyResult,
    dependencies=[Depends(current_principal)],
)
async def diff_manifest(request: Request, body: Bundle) -> Any:
    """What ``/manifests:apply`` would do with this bundle; writes nothing."""
    return await _run(request, body, write=False)


@manifest_router.get("/manifests/schema")
async def get_manifest_schema() -> dict[str, Any]:
    """The JSON Schema for a v2 agent manifest (editor completion)."""
    return manifest_json_schema()


def _agent_component(agent_id: str) -> dict[str, Any]:
    component = get_postgres_db().get_component(
        agent_id, component_type=ComponentType.AGENT
    )
    if component is None:
        raise ApiError(404, "agent_not_found", f"Agent '{agent_id}' not found")
    return component


def _versions(agent_id: str) -> list[VersionInfo]:
    current = _agent_component(agent_id).get("current_version")
    rows = get_postgres_db().list_configs(agent_id, include_config=True)
    infos: list[VersionInfo] = []
    for row in rows:
        config = row.get("config") or {}
        source = ((config.get("metadata") or {}).get("ixora") or {}).get("source") or {}
        infos.append(
            VersionInfo(
                version=row["version"],
                label=row.get("label"),
                stage=row["stage"],
                created_at=datetime.fromtimestamp(row["created_at"], tz=UTC),
                commit=source.get("commit"),
                dirty=source.get("dirty"),
                current=row["version"] == current,
            )
        )
    return infos


@manifest_router.get(
    "/agents/{agent_id}/versions",
    response_model=list[VersionInfo],
    dependencies=[Depends(current_principal)],
)
async def list_versions(
    agent_id: str = Path(description="Agent id"),
) -> list[VersionInfo]:
    """An agent's versions, newest first, with label, git commit, and dirty flag."""
    return await asyncio.to_thread(_versions, agent_id)


def _set_current(agent_id: str, version: int) -> RollbackResult:
    db = get_postgres_db()
    previous = _agent_component(agent_id).get("current_version")
    try:
        moved = db.set_current_version(agent_id, version)
    except ValueError as exc:  # a draft, or a version pinning an archived child
        raise ApiError(400, "invalid_version", str(exc)) from exc
    if not moved:
        raise ApiError(
            404, "version_not_found", f"Agent '{agent_id}' has no version {version}"
        )
    row = db.get_config(agent_id, version=version) or {}
    # The component row shows the live version's name, description, and
    # metadata, as agno's own set-current route keeps it.
    projection = project_config_identity(row.get("config") or {})
    if projection:
        db.upsert_component(component_id=agent_id, **projection)
    return RollbackResult(
        agent_id=agent_id,
        version=version,
        previous_version=previous,
        label=row.get("label"),
    )


@manifest_router.post(
    "/agents/{agent_id}/versions/{version}/current",
    response_model=RollbackResult,
    dependencies=[Depends(current_principal)],
)
async def set_current_version(
    agent_id: str = Path(description="Agent id"),
    version: int = Path(description="Published version to make current"),
) -> RollbackResult:
    """Make a published version current: rollback. Wiring is unchanged."""
    return await asyncio.to_thread(_set_current, agent_id, version)
