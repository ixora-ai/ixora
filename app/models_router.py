"""The model catalog routes and the live team model-override route.

``install_models_routes`` runs after ``AgentOS.get_app()`` (same pattern as
``app.cors.restore_cors``): it adds ixora's catalog routes and the
``PATCH /teams/{id}/model`` route for switching a team leader's or member's
model at runtime.

- ``GET /models`` returns the catalog (:func:`runtime.models.catalog_entries`):
  exactly the models ``--model``, ``set-model`` and manifest ``model`` values
  accept, each with the ``provider_source`` that serves its prefix.
- ``POST /models`` adds a model (201 ``created``, or 200 ``unchanged``);
  it must build, and an unknown prefix must name a stored provider.
- ``DELETE /models/{model}`` removes one the API added. An environment entry
  is ``model_from_environment`` (409); the stored default model, or a model an
  existing agent overrides with, is ``model_in_use`` (409, ``agents``).
- ``GET /models/embedder`` returns the knowledge bases' embedder
  (``IXORA_EMBEDDING_MODEL``) and its dimensions; it changes only with a
  restart.
- ``GET /models/default`` returns the platform default and its ``source``
  (``api`` when an admin stored it, else ``environment``). ``PUT`` stores one
  (it must be in the catalog and build); ``DELETE`` returns to the
  environment default. Each ``GET /models`` entry carries ``default``.

The writes need ``config:write`` (``auth/scopes.py``) and apply on the next
request in every process on the database; a default change applies to the
live agents at once in the writing process and within
``runtime.models.DEFAULT_MODEL_TTL`` seconds in the others. Agno has no
``GET /models`` of its own.

The team route mutates the live component in place and does not persist
across restarts. An agent's model override is wiring that persists:
``PUT /agents/{id}/model`` in :mod:`runtime.router`.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from agno.os.schema import Model as ModelSchema
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Mount

from app.errors import ApiError, ApiRoute
from app.manifest.guard import _managed
from auth.dependencies import current_principal
from auth.principals import Principal
from runtime.models import (
    CatalogEntry,
    ModelFromEnvironment,
    ModelInUse,
    ModelNotFound,
    ModelNotInCatalog,
    ModelUnavailable,
    catalog_entries,
    catalog_model,
    default_model,
    get_model_catalog,
    provider_source,
    swap_model,
)

if TYPE_CHECKING:
    from agno.os import AgentOS

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class SetTeamModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str  # "provider:model-id", e.g. "anthropic:claude-sonnet-4-6"
    # When set, retarget this member (by agent/team id) instead of the leader.
    member_id: str | None = None


class SetModelResponse(BaseModel):
    component_id: str
    member_id: str | None = None
    model: ModelSchema


# A provider name, ':', then the model id: no whitespace, comma, NUL, control
# characters, or ? # % \ (the entry could not move into IXORA_MODELS otherwise).
MODEL_PATTERN = r"^[a-z][a-z0-9_-]{0,31}:[A-Za-z0-9._:/@+-]{1,200}$"


class CatalogModel(BaseModel):
    model: str  # "provider:model-id"
    provider: str
    id: str
    source: Literal["environment", "api"]
    provider_source: Literal["api", "environment", "agno"] | None
    added_by: str | None
    added_at: datetime | None
    default: bool  # the platform default (exactly one entry)


class AddedModel(CatalogModel):
    action: Literal["created", "unchanged"]


class AddModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(pattern=MODEL_PATTERN)


class DefaultModelBody(BaseModel):
    model: str  # "provider:model-id"
    source: Literal["api", "environment"]


class EmbedderBody(BaseModel):
    model: str  # "provider:model-id"
    dimensions: int | None  # None: no built-in knowledge base embeds with it


class SetDefaultModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str


class SetDefaultModelResponse(BaseModel):
    model: str
    source: Literal["api"]
    previous: str  # the default before this change


def _catalog_model(
    entry: CatalogEntry, sources: dict[str, Any], default: str
) -> CatalogModel:
    if entry.provider not in sources:
        sources[entry.provider] = provider_source(entry.provider)
    return CatalogModel(
        model=entry.model,
        provider=entry.provider,
        id=entry.id,
        source=entry.source,
        provider_source=sources[entry.provider],
        added_by=entry.added_by,
        added_at=entry.added_at,
        default=entry.model == default,
    )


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


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_models_router(agent_os: AgentOS) -> APIRouter:
    """Routes closed over one AgentOS instance.

    Authenticated like every other route; ``auth/scopes.py`` holds their scopes.
    """
    router = APIRouter(tags=["Core"], route_class=ApiRoute)

    @router.get(
        "/models",
        response_model=list[CatalogModel],
        operation_id="get_models",
        summary="Get the Model Catalog",
        description=(
            "The models agents may run: the instance's environment entries, "
            "then the ones admins added."
        ),
    )
    def get_models() -> list[CatalogModel]:
        sources: dict[str, Any] = {}
        default = default_model(fresh=True).model
        return [_catalog_model(e, sources, default) for e in catalog_entries()]

    @router.post(
        "/models",
        status_code=201,
        response_model=AddedModel,
        operation_id="add_model",
        summary="Add a Model to the Catalog",
    )
    def add_model(
        body: AddModelRequest,
        response: Response,
        principal: Principal = Depends(current_principal),
    ) -> AddedModel:
        try:
            entry, action = get_model_catalog().add(principal, body.model)
        except ModelUnavailable as exc:
            raise ApiError(400, "model_unavailable", str(exc)) from None
        if action == "unchanged":
            response.status_code = 200
        default = default_model(fresh=True).model
        return AddedModel(
            **_catalog_model(entry, {}, default).model_dump(), action=action
        )

    # Before ``DELETE /models/{model:path}``, which would take "default".
    @router.get(
        "/models/default",
        response_model=DefaultModelBody,
        operation_id="get_default_model",
        summary="Get the Default Model",
        description=(
            "The model agents run on when nothing else sets one: the model an "
            "admin stored (source api), else the environment default."
        ),
    )
    def get_default_model() -> DefaultModelBody:
        model, source = default_model(fresh=True)
        return DefaultModelBody(model=model, source=source)

    @router.get(
        "/models/embedder",
        response_model=EmbedderBody,
        operation_id="get_embedder",
        summary="Get the Embedder",
        description=(
            "The embedding model of the built-in knowledge bases "
            "(IXORA_EMBEDDING_MODEL) and its dimensions."
        ),
    )
    def get_embedder() -> EmbedderBody:
        from agents.base import EMBEDDER_MODEL
        from agents.config import EMBEDDING_MODEL
        from registry.databases import create_knowledge_entries

        dimensions = next(
            (
                getattr(k.vector_db, "dimensions", None)
                for k in create_knowledge_entries()
                if getattr(getattr(k.vector_db, "embedder", None), EMBEDDER_MODEL, None)
                == EMBEDDING_MODEL
            ),
            None,
        )
        return EmbedderBody(model=EMBEDDING_MODEL, dimensions=dimensions)

    @router.put(
        "/models/default",
        response_model=SetDefaultModelResponse,
        operation_id="set_default_model",
        summary="Set the Default Model",
        description=(
            "Store a catalog model as the default. Agents on the default use it "
            "on their next request, with no restart."
        ),
    )
    def set_default_model(
        body: SetDefaultModelRequest, principal: Principal = Depends(current_principal)
    ) -> SetDefaultModelResponse:
        try:
            previous = get_model_catalog().set_default(principal, body.model)
        except ModelNotInCatalog as exc:
            raise ApiError(400, "model_not_in_catalog", str(exc)) from None
        except ModelUnavailable as exc:
            raise ApiError(400, "model_unavailable", str(exc)) from None
        return SetDefaultModelResponse(
            model=body.model, source="api", previous=previous
        )

    @router.delete(
        "/models/default",
        status_code=204,
        operation_id="clear_default_model",
        summary="Clear the Default Model",
        description="Return to the environment default.",
    )
    def clear_default_model(
        principal: Principal = Depends(current_principal),
    ) -> Response:
        get_model_catalog().clear_default(principal)
        return Response(status_code=204)

    @router.delete(
        "/models/{model:path}",
        status_code=204,
        operation_id="remove_model",
        summary="Remove a Model from the Catalog",
    )
    def remove_model(
        model: str, principal: Principal = Depends(current_principal)
    ) -> Response:
        try:
            get_model_catalog().remove(principal, model)
        except ModelFromEnvironment as exc:
            raise ApiError(409, "model_from_environment", str(exc)) from None
        except ModelNotFound as exc:
            raise ApiError(404, "model_not_found", str(exc)) from None
        except ModelInUse as exc:
            raise ApiError(
                409, "model_in_use", str(exc), agents=exc.agent_ids
            ) from None
        return Response(status_code=204)

    @router.patch(
        "/teams/{team_id}/model",
        response_model=SetModelResponse,
        response_model_exclude_none=True,
        operation_id="set_team_model",
        summary="Set Team Model",
        description=(
            "Switch a team leader's model at runtime, or a member's via "
            "member_id. The model must be in the catalog. Takes effect on the "
            "next run; does not persist across restarts. A team defined by a "
            "manifest answers 409 definition_managed: its model is set in "
            "the manifest."
        ),
    )
    def set_team_model(team_id: str, body: SetTeamModelRequest) -> SetModelResponse:
        team = _find_component(agent_os.teams, team_id)
        if team is None:
            if _managed(team_id) == "team":
                raise ApiError(
                    409,
                    "definition_managed",
                    f"Team {team_id} is defined by a manifest: set model: in its "
                    "manifest and run ixora teams apply.",
                )
            raise HTTPException(status_code=404, detail=f"Team '{team_id}' not found")
        target = team
        if body.member_id is not None:
            target = _find_member(team, body.member_id)
            if target is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Member '{body.member_id}' not found in team '{team_id}'",
                )
        try:
            model = catalog_model(body.model)
        except ModelNotInCatalog as exc:
            raise ApiError(400, "model_not_in_catalog", str(exc)) from None
        except ModelUnavailable as exc:
            raise ApiError(400, "model_unavailable", str(exc)) from None
        swap_model(target, model)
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
    """Add ixora's catalog routes and the team model-override ``PATCH`` route.

    Must run after ``AgentOS.get_app()``: that is what mounts the MCP server at
    the root, and AgentOS apps end with that root ``Mount``, which swallows
    every request reaching it. The routes are therefore spliced in ahead of
    the first ``Mount`` — never appended — and only land at the end when the
    app has no mount at all.
    """
    routes = app.router.routes
    insert_at = next(
        (i for i, route in enumerate(routes) if isinstance(route, Mount)),
        len(routes),
    )
    routes[insert_at:insert_at] = list(build_models_router(agent_os).routes)
