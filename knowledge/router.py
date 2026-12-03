"""``/knowledge-bases`` routes: create, list, change and remove knowledge bases.

A knowledge base is named by its id (slug), its display name (any case), or
agno's ``knowledge_id`` for it. The listing and ``GET`` show the built-in
knowledge bases too (``builtin: true``). Uploads, status and search stay on
agno's ``/knowledge/*`` routes, with the ``knowledge_id`` these routes return.

Anyone signed in creates, changes and removes a knowledge base
(``knowledge:write``, ``knowledge:delete``); every person sees every one
(``knowledge:read``). Refusals: a bad name, description or embedder string
``invalid_knowledge_base`` / ``invalid_embedder`` (422); an embedder that did
not answer a test embedding ``embedder_unreachable`` (400); a name in use
``knowledge_base_name_taken`` (409); a limit reached ``knowledge_base_limit``
(409); a built-in knowledge base ``knowledge_base_builtin`` (409); another
change running ``knowledge_base_busy`` (409); an unknown one
``knowledge_base_not_found`` (404).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import asdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from knowledge import bases
from knowledge.bases import (
    MAX_DESCRIPTION,
    MAX_NAME,
    EmbedderUnreachable,
    InvalidEmbedder,
    InvalidKnowledgeBase,
    KnowledgeBase,
    KnowledgeBaseBuiltin,
    KnowledgeBaseBusy,
    KnowledgeBaseLimit,
    KnowledgeBaseNameTaken,
    KnowledgeBaseNotFound,
)

_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    InvalidKnowledgeBase: (422, "invalid_knowledge_base"),
    InvalidEmbedder: (422, "invalid_embedder"),
    EmbedderUnreachable: (400, "embedder_unreachable"),
    KnowledgeBaseNotFound: (404, "knowledge_base_not_found"),
    KnowledgeBaseNameTaken: (409, "knowledge_base_name_taken"),
    KnowledgeBaseLimit: (409, "knowledge_base_limit"),
    KnowledgeBaseBuiltin: (409, "knowledge_base_builtin"),
    KnowledgeBaseBusy: (409, "knowledge_base_busy"),
}


class _KnowledgeBasesRoute(ApiRoute):
    """Also answers the service's refusals with their status and body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except tuple(_REFUSALS) as exc:
                status, error_id = _REFUSALS[type(exc)]
                return ApiError(status, error_id, str(exc)).response()

        return route_handler


knowledge_bases_router = APIRouter(
    prefix="/knowledge-bases",
    tags=["knowledge-bases"],
    route_class=_KnowledgeBasesRoute,
    dependencies=[Depends(current_principal)],
)


class KnowledgeBaseBody(BaseModel):
    id: str = Field(description="The id agents and the CLI name it by (a slug).")
    name: str
    description: str
    embedder: str | None = Field(description="provider:model")
    dimensions: int | None
    table_name: str
    builtin: bool
    knowledge_id: str | None = Field(
        description="agno's id for it: the knowledge_id of the /knowledge routes."
    )
    created_by: str | None
    created_at: datetime | None
    updated_at: datetime | None
    available: bool = Field(
        description="False when its embedder could not be built at boot."
    )
    documents: int | None = Field(description="Content rows, every person's.")
    agents: list[str] = Field(
        description="Agents and teams that use it (on GET of one only)."
    )


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=MAX_NAME)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    embedder: str | None = Field(
        default=None,
        max_length=256,
        description="provider:model; default IXORA_EMBEDDING_MODEL.",
    )


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=MAX_NAME)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)


class EmbedderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    embedder: str = Field(max_length=256, description="provider:model")


class SetEmbedderResponse(KnowledgeBaseBody):
    reembedded: int = Field(description="Chunks embedded again.")


class RemoveResponse(BaseModel):
    id: str
    removed: bool
    agents: list[str] = Field(description="Agents that used it.")


def _body(base: KnowledgeBase) -> KnowledgeBaseBody:
    return KnowledgeBaseBody(**asdict(base))


@knowledge_bases_router.get(
    "",
    response_model=list[KnowledgeBaseBody],
    operation_id="list_knowledge_bases",
    summary="List Knowledge Bases",
)
def list_knowledge_bases() -> list[KnowledgeBaseBody]:
    return [_body(base) for base in bases.list_bases()]


@knowledge_bases_router.post(
    "",
    response_model=KnowledgeBaseBody,
    status_code=201,
    operation_id="create_knowledge_base",
    summary="Create a Knowledge Base",
    description=(
        "Embeds one test string first, which checks the embedder's key and finds "
        "its dimensions. The knowledge base is usable at once, with no restart."
    ),
)
def create_knowledge_base(
    body: CreateBody, principal: Principal = Depends(current_principal)
) -> KnowledgeBaseBody:
    return _body(
        bases.create(
            principal,
            name=body.name,
            description=body.description,
            embedder=body.embedder,
        )
    )


@knowledge_bases_router.get(
    "/{ref}",
    response_model=KnowledgeBaseBody,
    operation_id="get_knowledge_base",
    summary="Get a Knowledge Base",
)
def get_knowledge_base(ref: str) -> KnowledgeBaseBody:
    return _body(bases.get_base(ref))


@knowledge_bases_router.patch(
    "/{ref}",
    response_model=KnowledgeBaseBody,
    operation_id="update_knowledge_base",
    summary="Update a Knowledge Base",
    description="Change the display name or the description. The id stays.",
)
def update_knowledge_base(
    ref: str, body: UpdateBody, principal: Principal = Depends(current_principal)
) -> KnowledgeBaseBody:
    return _body(
        bases.update_base(principal, ref, name=body.name, description=body.description)
    )


@knowledge_bases_router.post(
    "/{ref}/embedder",
    response_model=SetEmbedderResponse,
    operation_id="set_knowledge_base_embedder",
    summary="Set a Knowledge Base's Embedder",
    description=(
        "Embeds every stored chunk again with the new embedder (no re-upload), "
        "then searches with it. A failure changes nothing."
    ),
)
def set_knowledge_base_embedder(
    ref: str, body: EmbedderBody, principal: Principal = Depends(current_principal)
) -> SetEmbedderResponse:
    base, chunks = bases.set_embedder(principal, ref, body.embedder)
    return SetEmbedderResponse(**asdict(base), reembedded=chunks)


@knowledge_bases_router.delete(
    "/{ref}",
    response_model=RemoveResponse,
    operation_id="remove_knowledge_base",
    summary="Remove a Knowledge Base",
    description=(
        "Drops its vectors and contents. Agents that use it find it missing on "
        "their next run."
    ),
)
def remove_knowledge_base(
    ref: str, principal: Principal = Depends(current_principal)
) -> RemoveResponse:
    base, agents = bases.remove(principal, ref)
    return RemoveResponse(id=base.id, removed=True, agents=agents)
