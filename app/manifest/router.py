"""Manifest routes: apply, diff, schema, versions, rollback.

- ``POST /manifests:apply`` — write a bundle as a new published version when
  its definition changed (:mod:`app.manifest.apply`).
- ``POST /manifests:diff`` — the same body and answer, without the write.
- ``GET /manifests/schema`` — the ixora/v3 manifest JSON Schema.
- ``GET /agents/{id}/versions`` — version history with git source
  (``ref``, ``commit``, ``dirty``).
- ``POST /agents/{id}/versions/{version}/current`` — roll back (or forward).
- ``POST /teams:apply`` and ``POST /teams:diff`` — the same for a team
  manifest (``kind: Team``, :mod:`app.manifest.team`).
- ``GET /teams/{id}/members`` — a stored team's members, the version it pins
  of each, their current versions and the state the team runs each in.

The first apply makes the caller the agent's owner (agno's ``components.
user_id``); only its owner or an admin may apply to it or roll it back
(:func:`runtime.agents.require_owner`), and an agent with no owner only an
admin. Versions and rollback read the agent as agno's routes do (its catalog
rule: own, unowned, or published), so another caller's draft is
``agent_not_found``. Versions lists draft versions only to the agent's owner
or an admin, or to anyone when it has no owner, as agno's ``GET
/components/{id}/configs`` does; other callers read its published versions.
Mounted before AgentOS so these paths win.

Refusals: ``manifest_invalid`` (400), ``not_agent_owner`` (403),
``member_run_denied`` (403, a team apply whose applier may not run a member),
``version_conflict`` (409, with ``current_version``; also ``agent_id_taken`` /
``agent_archived`` for an id no manifest may take), ``agent_not_found`` /
``version_not_found`` (404), ``invalid_version`` (400, a draft or a version
pinning an archived member), ``sources_changed`` (409: the version declares
other sources than the current one; apply its manifest instead, which stores
their secrets and connections). An ixora/v3 apply also answers the sources'
refusals (:mod:`sources.service`).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from agno.db.base import ComponentType, project_config_identity
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.utils import may_read_draft_configs
from fastapi import APIRouter, Depends, Path, Request

from app.errors import ApiError, ApiRoute
from app.manifest.apply import ApplyConflict, run, stamp_source
from app.manifest.compile import DEFINITION_KEY
from app.manifest.schema import (
    API_VERSION_V3,
    ApplyResult,
    Bundle,
    ManifestError,
    MemberPin,
    RollbackRequest,
    RollbackResult,
    TeamApplyResult,
    TeamBundle,
    VersionInfo,
    manifest_json_schema_v3,
)
from auth.context import caller_scopes
from auth.dependencies import current_principal
from auth.principals import Principal
from db import get_postgres_db
from runtime.agents import (
    NotAgentOwner,
    is_manifest_managed,
    ixora_metadata,
    require_owner,
)
from filesystems.stores import StorePrivate
from runtime.models import MODEL_ROLES

manifest_router = APIRouter(tags=["manifests"], route_class=ApiRoute)


async def _run(
    request: Request, body: Bundle, principal: Principal, *, write: bool
) -> Any:
    scoped_user_id = get_scoped_user_id(request)
    try:
        return await run(
            body,
            principal,
            write=write,
            scoped_user_id=scoped_user_id,
            # Who owns what the apply creates, as agno's create route stamps it.
            creator=scoped_user_id or getattr(request.state, "user_id", None),
            state=request.scope.get("state"),
        )
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from exc
    except StorePrivate as exc:
        raise ApiError(403, "file_store_private", str(exc)) from exc
    except ManifestError as exc:
        raise ApiError(400, "manifest_invalid", exc.detail) from exc
    except ApplyConflict as exc:
        raise ApiError(
            409, exc.error_id, exc.detail, current_version=exc.current_version
        ) from exc


@manifest_router.post("/manifests:apply", response_model=ApplyResult)
async def apply_manifest(
    request: Request,
    body: Bundle,
    principal: Principal = Depends(current_principal),
) -> Any:
    """Apply a bundle: a new published version only when the definition changed."""
    return await _run(request, body, principal, write=True)


@manifest_router.post("/manifests:diff", response_model=ApplyResult)
async def diff_manifest(
    request: Request,
    body: Bundle,
    principal: Principal = Depends(current_principal),
) -> Any:
    """What ``/manifests:apply`` would do with this bundle; writes nothing."""
    return await _run(request, body, principal, write=False)


@manifest_router.get("/manifests/schema")
async def get_manifest_schema() -> dict[str, Any]:
    """The JSON Schema for an ixora/v3 agent manifest (editor completion)."""
    return manifest_json_schema_v3()


def _agent_component(agent_id: str, scoped_user_id: str | None) -> dict[str, Any]:
    """The agent's component row if the caller may see it (agno's catalog
    rule); 404 otherwise."""
    component = get_postgres_db().get_component(
        agent_id, component_type=ComponentType.AGENT, user_id=scoped_user_id
    )
    if component is None:
        raise ApiError(404, "agent_not_found", f"Agent '{agent_id}' not found")
    return component


def _versions(agent_id: str, scoped_user_id: str | None) -> list[VersionInfo]:
    component = _agent_component(agent_id, scoped_user_id)
    current = component.get("current_version")
    rows = get_postgres_db().list_configs(agent_id, include_config=True)
    if not may_read_draft_configs(component, scoped_user_id):
        rows = [row for row in rows if row.get("stage") == "published"]
    infos: list[VersionInfo] = []
    for row in rows:
        config = row.get("config") or {}
        source = ixora_metadata(config).get("source") or {}
        definition = config.get(DEFINITION_KEY)
        models = {
            key: value
            for key in ("model", *MODEL_ROLES)
            if isinstance(definition, dict)
            and isinstance(value := definition.get(key), str)
        }
        infos.append(
            VersionInfo(
                version=row["version"],
                stage=row["stage"],
                ref=source.get("ref"),
                commit=source.get("commit"),
                dirty=source.get("dirty"),
                created_at=datetime.fromtimestamp(row["created_at"], tz=UTC),
                current=row["version"] == current,
                **models,
            )
        )
    return infos


@manifest_router.get(
    "/agents/{agent_id}/versions",
    response_model=list[VersionInfo],
    dependencies=[Depends(current_principal)],
)
async def list_versions(
    request: Request,
    agent_id: str = Path(description="Agent id"),
) -> list[VersionInfo]:
    """An agent's versions, newest first, with stage and git source."""
    return await asyncio.to_thread(_versions, agent_id, get_scoped_user_id(request))


def _is_v3(row: Any) -> bool:
    config = row.get("config") if isinstance(row, dict) else None
    return (
        isinstance(config, dict)
        and ixora_metadata(config).get("manifest") == API_VERSION_V3
    )


def _set_current(
    agent_id: str,
    version: int,
    principal: Principal,
    scoped_user_id: str | None,
    confirm_lend: list[str] | None = None,
) -> RollbackResult:
    db = get_postgres_db()
    component = _agent_component(agent_id, scoped_user_id)
    try:
        require_owner(agent_id, component.get("user_id"), scoped_user_id)
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from exc
    previous = component.get("current_version")
    now = db.get_config(agent_id, version=previous) if previous is not None else None
    target = db.get_config(agent_id, version=version)
    # A missing target is answered below (version_not_found).
    target_config = (target or {}).get("config") or {}
    if is_manifest_managed(target_config.get("metadata")) and not _is_v3(target):
        raise ApiError(
            409,
            "agent_needs_conversion",
            f"Version {version} of '{agent_id}' was applied as an ixora/v2 "
            "manifest, which no longer runs. Convert its manifest to ixora/v3 "
            "with a sources: block and apply it again.",
        )
    if target and _is_v3(target):
        # Rules 2 to 4 (docs/agent-runtime): its named connections exist with
        # their types, its inline sources are the current ones, and it lends
        # only the caller's own personal connection, once confirmed.
        from sources.service import get_sources_service

        get_sources_service().rollback_check(
            principal,
            agent_id,
            target["config"],
            (now or {}).get("config"),
            confirm_lend or [],
        )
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
    config = row.get("config") or {}
    projection = project_config_identity(config)
    if projection:
        db.upsert_component(component_id=agent_id, **projection)
    if ixora_metadata(config).get("manifest") == API_VERSION_V3:
        # Its rows point at the version's connections.
        from sources.service import get_sources_service

        get_sources_service().restore(principal, agent_id, config)
    return RollbackResult(
        agent_id=agent_id,
        version=version,
        previous_version=previous,
        source=stamp_source(config),
    )


@manifest_router.post(
    "/agents/{agent_id}/versions/{version}/current",
    response_model=RollbackResult,
)
async def set_current_version(
    request: Request,
    agent_id: str = Path(description="Agent id"),
    version: int = Path(description="Published version to make current"),
    body: RollbackRequest | None = None,
    principal: Principal = Depends(current_principal),
) -> RollbackResult:
    """Make a published version current: rollback, by the agent's owner or an
    admin. ``confirm_lend`` confirms lending the caller's
    personal connections that the version names and the agent does not use
    now."""
    return await asyncio.to_thread(
        _set_current,
        agent_id,
        version,
        principal,
        get_scoped_user_id(request),
        body.confirm_lend if body is not None else [],
    )


async def _run_team(
    request: Request, body: TeamBundle, principal: Principal, *, write: bool
) -> TeamApplyResult:
    from app.manifest.team import MemberRunDenied
    from app.manifest.team import run as run_team

    scoped_user_id = get_scoped_user_id(request)
    try:
        return await run_team(
            body,
            principal,
            write=write,
            scoped_user_id=scoped_user_id,
            creator=scoped_user_id or getattr(request.state, "user_id", None),
            scopes=caller_scopes(request.state),
        )
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from exc
    except MemberRunDenied as exc:
        raise ApiError(403, "member_run_denied", str(exc)) from exc
    except ManifestError as exc:
        raise ApiError(400, "manifest_invalid", exc.detail) from exc
    except ApplyConflict as exc:
        raise ApiError(
            409, exc.error_id, exc.detail, current_version=exc.current_version
        ) from exc


@manifest_router.post("/teams:apply", response_model=TeamApplyResult)
async def apply_team(
    request: Request,
    body: TeamBundle,
    principal: Principal = Depends(current_principal),
) -> TeamApplyResult:
    """Apply a team bundle: a new published version when the definition
    changed or a member moved on since the team pinned it."""
    return await _run_team(request, body, principal, write=True)


@manifest_router.post("/teams:diff", response_model=TeamApplyResult)
async def diff_team(
    request: Request,
    body: TeamBundle,
    principal: Principal = Depends(current_principal),
) -> TeamApplyResult:
    """What ``/teams:apply`` would do with this bundle; writes nothing."""
    return await _run_team(request, body, principal, write=False)


@manifest_router.get(
    "/teams/{team_id}/members",
    response_model=list[MemberPin],
    dependencies=[Depends(current_principal)],
)
async def list_team_members(
    request: Request,
    team_id: str = Path(description="Team id"),
) -> list[MemberPin]:
    """A stored team's member agents: the version its current version pins
    of each, the member's current version, and the state the team runs it
    in. 404 for a code-defined team and for a team the caller may not see."""
    from app.manifest.team import team_members

    members = await asyncio.to_thread(
        team_members, team_id, get_scoped_user_id(request)
    )
    if members is None:
        raise ApiError(404, "team_not_found", f"Stored team '{team_id}' not found")
    return members
