"""Model catalog and live model-override routes.

``install_models_routes`` runs after ``AgentOS.get_app()`` (same pattern as
``app.cors.restore_wildcard_cors``): it replaces Agno's ``GET /models`` and
adds ``PATCH`` routes for switching an agent's or team member's model at
runtime.

Why replace ``GET /models``: Agno's handler (still in 2.8.5) skips every native
agent — ``AgentProtocol`` is ``@runtime_checkable``, so ``isinstance(agent,
AgentProtocol)`` matches all of them — and never walks ``team.members``, so
member-only models are dropped too. The replacement walks agents, teams
(nested members included), and the registry's configured model catalog
(defaults + ``IXORA_MODELS``), so the endpoint reports every model the
deployment can actually run.

The ``PATCH`` routes mutate the live component in place; they don't persist
across restarts. Persistent defaults stay env-driven (``IXORA_AGENT_MODEL``,
``agent_models.yaml``) — the routes exist so users can A/B models against a
running instance without a restart cycle.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from agno.os.auth import get_authentication_dependency
from agno.os.schema import Model as ModelSchema
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from starlette.routing import Mount

if TYPE_CHECKING:
    from agno.os import AgentOS

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class SetAgentModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str  # "provider:model-id", e.g. "anthropic:claude-sonnet-4-6"


class SetTeamModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    # When set, retarget this member (by agent/team id) instead of the leader.
    member_id: str | None = None


class SetModelResponse(BaseModel):
    component_id: str
    member_id: str | None = None
    model: ModelSchema


# ---------------------------------------------------------------------------
# Catalog helpers
# ---------------------------------------------------------------------------


def _add_model(unique: dict[tuple[str, str], ModelSchema], model: Any) -> None:
    model_id = getattr(model, "id", None)
    provider = getattr(model, "provider", None)
    if model_id is None or provider is None:
        return
    unique.setdefault((model_id, provider), ModelSchema(id=model_id, provider=provider))


def _walk_team(unique: dict[tuple[str, str], ModelSchema], team: Any) -> None:
    _add_model(unique, getattr(team, "model", None))
    for member in getattr(team, "members", None) or []:
        if getattr(member, "members", None):
            _walk_team(unique, member)
        else:
            _add_model(unique, getattr(member, "model", None))


def _catalog(agent_os: AgentOS) -> list[ModelSchema]:
    unique: dict[tuple[str, str], ModelSchema] = {}
    for agent in agent_os.agents or []:
        _add_model(unique, getattr(agent, "model", None))
    for team in agent_os.teams or []:
        _walk_team(unique, team)
    registry = getattr(agent_os, "registry", None)
    for model in getattr(registry, "models", None) or []:
        _add_model(unique, model)
    return list(unique.values())


# ---------------------------------------------------------------------------
# Lookup / resolution helpers
# ---------------------------------------------------------------------------


def _find_component(components: Any, component_id: str) -> Any:
    return next(
        (c for c in components or [] if getattr(c, "id", None) == component_id),
        None,
    )


def _find_member(team: Any, member_id: str) -> Any:
    for member in getattr(team, "members", None) or []:
        if getattr(member, "id", None) == member_id:
            return member
        if getattr(member, "members", None):
            found = _find_member(member, member_id)
            if found is not None:
                return found
    return None


def _resolve_model(model_id: str) -> Any:
    # Lazy import: agents.base builds the shared PostgresDb wrapper at import
    # time, which this module's HTTP-tier tests must not require.
    from agents.base import get_model

    try:
        resolved = get_model(model_id)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Cannot resolve model '{model_id}': {exc}"
        ) from exc
    if resolved is None:
        raise HTTPException(
            status_code=400, detail=f"Cannot resolve model '{model_id}'"
        )
    return resolved


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def _set_model(target: Any, resolved: Any) -> None:
    """Swap a live component's model, re-syncing manager sub-models.

    Agno pins each manager's model at startup (``set_memory_manager`` only
    assigns when ``manager.model is None``), so without the re-sync
    agentic-memory LLM calls would keep using the pre-switch model.
    """
    target.model = resolved
    manager = getattr(target, "memory_manager", None)
    if manager is not None and getattr(manager, "model", None) is not None:
        manager.model = resolved


def build_models_router(agent_os: AgentOS) -> APIRouter:
    """Routes closed over one AgentOS instance (multi_main mounts several).

    Carries the same route-level auth dependency as Agno's core router, so
    replacing ``GET /models`` never weakens auth (``OS_SECURITY_KEY`` is
    enforced independently of ixora's own middleware).
    """
    # agno's dependency treats falsy settings as auth-disabled; cast keeps the
    # duck-typed access (test fakes carry no settings) past the strict hint.
    settings = cast(Any, getattr(agent_os, "settings", None))
    router = APIRouter(
        tags=["Core"],
        dependencies=[Depends(get_authentication_dependency(settings))],
    )

    @router.get(
        "/models",
        response_model=list[ModelSchema],
        response_model_exclude_none=True,
        operation_id="get_models",
        summary="Get Available Models",
        description=(
            "Retrieve every unique model this OS instance can run: models used "
            "by agents and teams (team members included) plus the configured "
            "model catalog."
        ),
    )
    async def get_models() -> list[ModelSchema]:
        return _catalog(agent_os)

    @router.patch(
        "/agents/{agent_id}/model",
        response_model=SetModelResponse,
        response_model_exclude_none=True,
        operation_id="set_agent_model",
        summary="Set Agent Model",
        description=(
            "Switch a code-defined agent's model at runtime. Takes effect on "
            "the next run; does not persist across restarts."
        ),
    )
    async def set_agent_model(
        agent_id: str, body: SetAgentModelRequest
    ) -> SetModelResponse:
        agent = _find_component(agent_os.agents, agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")
        _set_model(agent, _resolve_model(body.model))
        logger.info("Agent %r model set to %r", agent_id, body.model)
        return SetModelResponse(
            component_id=agent_id,
            model=ModelSchema(id=agent.model.id, provider=agent.model.provider),
        )

    @router.patch(
        "/teams/{team_id}/model",
        response_model=SetModelResponse,
        response_model_exclude_none=True,
        operation_id="set_team_model",
        summary="Set Team Model",
        description=(
            "Switch a team leader's model at runtime, or a member's via "
            "member_id. Takes effect on the next run; does not persist across "
            "restarts."
        ),
    )
    async def set_team_model(
        team_id: str, body: SetTeamModelRequest
    ) -> SetModelResponse:
        team = _find_component(agent_os.teams, team_id)
        if team is None:
            raise HTTPException(status_code=404, detail=f"Team '{team_id}' not found")
        target = team
        if body.member_id is not None:
            target = _find_member(team, body.member_id)
            if target is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Member '{body.member_id}' not found in team '{team_id}'",
                )
        _set_model(target, _resolve_model(body.model))
        logger.info(
            "Team %r%s model set to %r",
            team_id,
            f" member {body.member_id!r}" if body.member_id else "",
            body.model,
        )
        return SetModelResponse(
            component_id=team_id,
            member_id=body.member_id,
            model=ModelSchema(id=target.model.id, provider=target.model.provider),
        )

    return router


def install_models_routes(app: FastAPI, agent_os: AgentOS) -> None:
    """Replace Agno's ``GET /models`` and add the model-override routes.

    Must run after ``AgentOS.get_app()`` so the stale route exists to be
    dropped. The new routes are spliced in at the stale route's position —
    NOT appended — because AgentOS apps end with a root ``Mount`` that
    swallows every request reaching it, so appended routes are unreachable.
    """
    insert_at: int | None = None
    kept: list = []
    for route in app.router.routes:
        if (
            isinstance(route, APIRoute)
            and route.path == "/models"
            and "GET" in (route.methods or set())
        ):
            insert_at = len(kept)
            continue
        kept.append(route)
    if insert_at is None:
        # No stale route to replace: land before the first mount so a
        # root-mounted app can't shadow the new routes.
        insert_at = next(
            (i for i, route in enumerate(kept) if isinstance(route, Mount)),
            len(kept),
        )
    new_routes = list(build_models_router(agent_os).routes)
    app.router.routes = kept[:insert_at] + new_routes + kept[insert_at:]
