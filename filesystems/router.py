"""``/file-stores``: the shared file stores agents attach by name.

A shared store appears here once an agent is applied with its name
(``filesystem.store.scope: shared``). Each lists its owner, whether it is
private, and the agents the caller may see that attach it.

- ``GET /file-stores`` and ``GET /file-stores/{name}``: any caller who may read
  agents (404 ``file_store_not_found`` for a name no agent was applied with).
- ``PUT /file-stores/{name}`` with ``{"private": true|false}``: the store's
  owner or an admin (403 ``not_file_store_owner``). A private store attaches
  only to its owner's agents, from their next run (:mod:`filesystems.stores`).
  The instance's ``notes`` store is refused (403 ``file_store_reserved``).

The files themselves are read through agno's ``/filesystem`` routes.
"""

from __future__ import annotations

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from filesystems import stores
from filesystems.views import FileStoreView, attachments, store_view

file_stores_router = APIRouter(
    prefix="/file-stores",
    tags=["file-stores"],
    route_class=ApiRoute,
    dependencies=[Depends(current_principal)],
)


class PrivacyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    private: bool


def _attached(request: Request) -> dict:
    from runtime.agents import stored_agents

    visible = stored_agents(get_scoped_user_id(request), exclude=())
    return attachments((agent.id, agent.config) for agent in visible)


def _get(name: str) -> stores.FileStore:
    store = stores.get(name)
    if store is None:
        raise ApiError(
            404,
            "file_store_not_found",
            f"No agent has been applied with the file store {name!r}.",
        )
    return store


@file_stores_router.get("", response_model=list[FileStoreView])
async def list_file_stores(request: Request) -> list[FileStoreView]:
    """Every shared store, by name."""

    def run() -> list[FileStoreView]:
        attached = _attached(request)
        return [store_view(store, attached) for store in stores.list_stores()]

    return await run_in_threadpool(run)


@file_stores_router.get("/{name}", response_model=FileStoreView)
async def get_file_store(name: str, request: Request) -> FileStoreView:
    def run() -> FileStoreView:
        return store_view(_get(name), _attached(request))

    return await run_in_threadpool(run)


@file_stores_router.put("/{name}", response_model=FileStoreView)
async def put_file_store(
    name: str, body: PrivacyRequest, request: Request
) -> FileStoreView:
    """Make the store private (only its owner's agents attach it) or open."""

    def run() -> FileStoreView:
        try:
            store = stores.set_private(name, body.private, get_scoped_user_id(request))
        except stores.StoreNotFound as exc:
            raise ApiError(404, "file_store_not_found", str(exc)) from exc
        except stores.StoreReserved as exc:
            raise ApiError(403, "file_store_reserved", str(exc)) from exc
        except stores.NotStoreOwner as exc:
            raise ApiError(403, "not_file_store_owner", str(exc)) from exc
        return store_view(store, _attached(request))

    return await run_in_threadpool(run)
