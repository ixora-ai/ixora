"""Learned knowledge by namespace, and promotion into the instance base
(:mod:`learning.promote`).

- ``GET /learnings/knowledge?namespace=<ns>|agent_id=<id>&limit&page``:
  ``{"data": [{content_id, namespace, title, learning, context, tags,
  created_at}], "meta": {page, limit, total}}``. Without either parameter it
  lists ``shared``. An admin lists any namespace. Anyone else lists
  ``shared``, or with ``agent_id`` the namespace of an agent they may run
  (``agents:<id>:run``) whose learning is ``true`` (its own namespace) or
  ``shared``; anything else is ``404 learning_not_found``, so an ``isolated``
  agent's learnings and those of an agent the caller may not run stay
  unreadable here.
- ``POST /learnings/{learning_id}:promote`` ``{"replace"?: false}``: copies
  one entity learning into ``shared``, ``{learning_id, namespace,
  replaced}``. Admin.
- ``POST /learnings/knowledge/{content_id}:promote``: copies one learned
  knowledge into ``shared``, ``{content_id, namespace}``. Admin.

Refusals: ``403 admin_required``, ``404 learning_not_found``, ``400
learning_already_shared``, ``409 learning_exists`` (the base already has that
entity and ``replace`` is not true), ``400 invalid_request`` (both
``namespace`` and ``agent_id``). The routes take the scope agno's
``/learnings`` routes take (``auth.scopes``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from learning import promote
from learning.namespaces import SHARED_NAMESPACE, agent_namespace

_REFUSALS: dict[type[Exception], tuple[int, str, str]] = {
    promote.LearningNotFound: (404, "learning_not_found", "No learning {0!r}."),
    promote.LearningAlreadyShared: (
        400,
        "learning_already_shared",
        "Learning {0!r} is already in the instance base.",
    ),
    promote.LearningExists: (
        409,
        "learning_exists",
        "The instance base already holds {0!r}; promote with replace to overwrite it.",
    ),
}


def _refusal(exc: Exception) -> ApiError:
    status, error_id, detail = _REFUSALS[type(exc)]
    return ApiError(status, error_id, detail.format(exc.args[0] if exc.args else ""))


def _not_found(what: str) -> ApiError:
    return ApiError(404, "learning_not_found", f"No learned knowledge for {what}.")


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise ApiError(
            403,
            "admin_required",
            "Only an admin promotes a learning to the instance base.",
        )


def _agent_mode(agent_id: str) -> str | None:
    """The learning mode the stored agent ``agent_id`` runs, ``None`` when it
    learns nothing; :class:`LookupError` when there is no such agent."""
    from runtime.agents import is_manifest_managed, stored_agent

    stored = stored_agent(agent_id)
    if stored is None:
        raise LookupError(agent_id)
    if not stored.config.get("learning"):
        return None
    if not is_manifest_managed(stored.config.get("metadata")):
        return "shared"
    return (stored.config.get("dependencies") or {}).get("learning") or "shared"


def _namespace(
    request: Request,
    principal: Principal,
    namespace: str | None,
    agent_id: str | None,
) -> str:
    """The namespace the caller asked for, when they may list it."""
    from auth.scopes import holds

    if namespace is not None and agent_id is not None:
        raise ApiError(400, "invalid_request", "Give namespace or agent_id, not both.")
    if agent_id is None:
        wanted = namespace or SHARED_NAMESPACE
        if not principal.is_admin and wanted != SHARED_NAMESPACE:
            raise _not_found(f"namespace {wanted!r}")
        return wanted
    scopes = list(getattr(request.state, "scopes", None) or [])
    may_run = principal.is_admin or holds(scopes, f"agents:{agent_id}:run")
    try:
        mode = _agent_mode(agent_id) if may_run else None
    except LookupError:
        raise _not_found(f"agent {agent_id!r}") from None
    if mode == "shared":
        return SHARED_NAMESPACE
    if principal.is_admin or mode == "own":
        return agent_namespace(agent_id)
    raise _not_found(f"agent {agent_id!r}")


learnings_router = APIRouter(
    prefix="/learnings",
    tags=["learnings"],
    route_class=ApiRoute,
    dependencies=[Depends(current_principal)],
)


@learnings_router.get("/knowledge")
def list_learned_knowledge(
    request: Request,
    namespace: str | None = None,
    agent_id: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    page: int = Query(1, ge=1),
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """One namespace's learned knowledge (module docs)."""
    wanted = _namespace(request, principal, namespace, agent_id)
    data, total = promote.list_knowledge(wanted, limit, page)
    return {"data": data, "meta": {"page": page, "limit": limit, "total": total}}


class PromoteRequest(BaseModel):
    replace: bool = False


@learnings_router.post("/knowledge/{content_id}:promote")
def promote_knowledge(
    content_id: str, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    """Copy one learned knowledge into the instance base."""
    _require_admin(principal)
    try:
        return promote.promote_knowledge(content_id)
    except (promote.LearningNotFound, promote.LearningAlreadyShared) as exc:
        raise _refusal(exc) from exc


@learnings_router.post("/{learning_id}:promote")
def promote_entity(
    learning_id: str,
    body: PromoteRequest | None = None,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """Copy one entity learning into the instance base."""
    _require_admin(principal)
    try:
        return promote.promote_entity(learning_id, (body or PromoteRequest()).replace)
    except (
        promote.LearningNotFound,
        promote.LearningAlreadyShared,
        promote.LearningExists,
    ) as exc:
        raise _refusal(exc) from exc
