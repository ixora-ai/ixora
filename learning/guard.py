"""Hold agno's ``/learnings`` routes to the namespace rules of
:mod:`learning.router` for a caller who is not an admin.

agno scopes these routes by user only: a member reads their own rows and
every row with no owner, and writes rows they own under any namespace. That
lets a member read an ``isolated`` agent's entity memory, and write into the
instance base or an agent's namespace, which only promotion by an admin may
do. For a caller who is not an admin (outside ``IXORA_AUTH=none``):

- ``POST /learnings`` with namespace ``shared`` or ``agent:<id>`` is refused
  with 403 ``admin_required``.
- ``GET``, ``PATCH`` and ``DELETE /learnings/{id}`` answer 404
  ``learning_not_found`` for a row in an agent namespace the caller may not
  list (the rule of ``GET /learnings/knowledge?agent_id=``: an agent they may
  run whose learning is ``true``). ``PATCH`` and ``DELETE`` of a row in
  ``shared`` or an agent namespace are refused with 403 ``admin_required``,
  and so is ``DELETE /learnings/users/{id}`` while that user owns such a row
  (agno would delete it with the rest).
- ``GET /learnings?namespace=agent:<id>`` answers 404 for a namespace the
  caller may not list. Without a namespace this module answers the list
  itself, with agno's filters and the caller's user scope, leaving out the
  agent namespaces the caller may not list in the query, so the counts stay
  right. Paging it cannot parse as agno does is answered with 422
  ``invalid_request``, never passed to agno.

A member keeps their own rows in any other namespace.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from agno.db.postgres.utils import apply_sorting
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.routers.learnings.schema import LearningResponse
from agno.os.schema import PaginatedResponse, PaginationInfo, SortOrder
from fastapi import HTTPException, Request
from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import func, or_, select
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, json_object
from app.errors import ApiError
from knowledge.guard import _restricted
from learning.namespaces import AGENT_NAMESPACE_PREFIX, SHARED_NAMESPACE

_LIST = re.compile(r"/learnings/?$")
_ONE = re.compile(r"/learnings/(?P<id>[^/]+)/?$")
_USER = re.compile(r"/learnings/users/(?P<id>[^/]+)/?$")
# ixora's own routes under /learnings (learning.router), and agno's users stats.
_NOT_A_ROW = frozenset({"knowledge", "users"})
_FILTERS = (
    "learning_type",
    "agent_id",
    "team_id",
    "session_id",
    "entity_id",
    "entity_type",
)


def _db() -> Any:
    from db.session import get_postgres_db

    return get_postgres_db()


def _admin_only() -> ApiError:
    return ApiError(
        403,
        "admin_required",
        "Only an admin writes learnings into the instance base (shared) or an "
        "agent's namespace; promote one with ixora learnings promote.",
    )


def _not_found(what: str) -> ApiError:
    return ApiError(404, "learning_not_found", f"No learning {what}.")


def _admin_namespace(namespace: object) -> bool:
    return isinstance(namespace, str) and (
        namespace == SHARED_NAMESPACE or namespace.startswith(AGENT_NAMESPACE_PREFIX)
    )


def listable(scopes: list[str], namespace: str | None) -> bool:
    """Whether a caller who is not an admin, holding ``scopes``, may read
    ``namespace``: any namespace but an agent's, and an agent's own
    namespace when they may run the agent and its learning is ``true``."""
    from auth.scopes import holds
    from learning.router import _agent_mode

    if not namespace or not namespace.startswith(AGENT_NAMESPACE_PREFIX):
        return True
    # agent_namespace writes each "_" of the id as "."; an id with "." is
    # refused for true and isolated at apply, so this reads it back.
    agent_id = namespace[len(AGENT_NAMESPACE_PREFIX) :].replace(".", "_")
    if not holds(scopes, f"agents:{agent_id}:run"):
        return False
    try:
        return _agent_mode(agent_id) == "own"
    except LookupError:
        return False


def _row_namespace(learning_id: str) -> tuple[bool, str | None]:
    """Whether row ``learning_id`` exists, and its namespace."""
    record = _db().get_learning_by_id(learning_id)
    if record is None:
        return False, None
    return True, record.get("namespace")


def _holds_admin_rows(user_id: str, learning_type: str | None) -> bool:
    """Whether ``user_id`` owns a row (of ``learning_type``, when given) in
    ``shared`` or an agent namespace."""
    db = _db()
    table = db._get_table(table_type="learnings")
    if table is None:
        return False
    stmt = select(table.c.learning_id).where(
        table.c.user_id == user_id,
        (table.c.namespace == SHARED_NAMESPACE)
        | table.c.namespace.like(AGENT_NAMESPACE_PREFIX + "%"),
    )
    if learning_type is not None:
        stmt = stmt.where(table.c.learning_type == learning_type)
    with db.Session() as sess:
        return sess.execute(stmt.limit(1)).first() is not None


def _hidden(db: Any, table: Any, scopes: list[str]) -> list[str]:
    with db.Session() as sess:
        present = sess.execute(
            select(table.c.namespace)
            .where(table.c.namespace.like(AGENT_NAMESPACE_PREFIX + "%"))
            .distinct()
        ).scalars()
        return [ns for ns in present if not listable(scopes, ns)]


# agno's list_learnings parameters: limit ge=1 le=1000, page ge=1, SortOrder.
_LIMIT: TypeAdapter[int] = TypeAdapter(Annotated[int, Field(ge=1, le=1000)])
_PAGE: TypeAdapter[int] = TypeAdapter(Annotated[int, Field(ge=1)])
_ORDER = TypeAdapter(SortOrder)


def _paging(query: dict[str, str]) -> tuple[int, int, str] | None:
    """``(limit, page, sort order)`` parsed as agno's query parameters parse
    them; ``None`` when they do not parse (agno would answer 422)."""
    try:
        limit = _LIMIT.validate_python(query.get("limit", 100))
        page = _PAGE.validate_python(query.get("page", 1))
        order = _ORDER.validate_python(query.get("sort_order", SortOrder.DESC))
    except ValidationError:
        return None
    return limit, page, order.value


def visible_learnings(
    scopes: list[str], user_id: str, query: dict[str, str], paging: tuple[int, int, str]
) -> dict[str, Any]:
    """agno's ``GET /learnings`` page for a scoped caller, without the rows of
    the agent namespaces they may not list."""
    db = _db()
    table = db._get_table(table_type="learnings")
    limit, page, order = paging
    if table is None:
        rows: list[dict[str, Any]] = []
        total = 0
    else:
        stmt = select(table).where(
            (table.c.user_id == user_id) | table.c.user_id.is_(None)
        )
        for name in _FILTERS:
            if query.get(name) is not None:
                stmt = stmt.where(table.c[name] == query[name])
        hidden = _hidden(db, table, scopes)
        if hidden:
            stmt = stmt.where(
                or_(table.c.namespace.is_(None), table.c.namespace.notin_(hidden))
            )
        with db.Session() as sess:
            total = sess.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
            stmt = apply_sorting(
                stmt,
                table,
                query.get("sort_by") or "updated_at",
                order,
            )
            stmt = stmt.limit(limit).offset((page - 1) * limit)
            rows = [dict(row._mapping) for row in sess.execute(stmt).fetchall()]
    return PaginatedResponse(
        data=[LearningResponse.model_validate(r) for r in rows],
        meta=PaginationInfo(
            page=page,
            limit=limit,
            total_pages=(total + limit - 1) // limit if total else 0,
            total_count=total,
        ),
    ).model_dump(mode="json")


class LearningsGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        state = scope.get("state", {}) if scope["type"] == "http" else {}
        if scope["type"] != "http" or not _restricted(state.get("principal")):
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], scope["path"]
        scopes = list(state.get("scopes") or [])
        refusal: ApiError | None = None
        if _LIST.search(path):
            if method == "POST":
                body, receive = await buffered(receive)
                if _admin_namespace((json_object(body) or {}).get("namespace")):
                    refusal = _admin_only()
            elif method == "GET":
                request = Request(scope)
                query = dict(request.query_params)  # the last of a repeated one
                namespace = query.get("namespace")
                if namespace is not None:
                    if not await run_in_threadpool(listable, scopes, namespace):
                        refusal = _not_found(f"in namespace {namespace!r}")
                else:
                    # A caller agno does not scope, or scopes to another
                    # user, is agno's to answer (it refuses both).
                    try:
                        user_id = get_scoped_user_id(request)
                    except HTTPException:
                        user_id = None
                    if user_id is not None and query.get("user_id", user_id) == user_id:
                        paging = _paging(query)
                        if paging is None:
                            refusal = ApiError(
                                422,
                                "invalid_request",
                                "limit must be 1 to 1000, page at least 1, and "
                                "sort_order asc or desc.",
                            )
                        else:
                            page = await run_in_threadpool(
                                visible_learnings, scopes, user_id, query, paging
                            )
                            await JSONResponse(page)(scope, receive, send)
                            return
        elif method == "DELETE" and (user := _USER.search(path)):
            # agno deletes every row the user owns, in every namespace. Another
            # user's id is agno's to refuse; checking it here would tell the
            # caller whether that user owns rows in the base.
            request = Request(scope)
            try:
                scoped = get_scoped_user_id(request)
            except HTTPException:
                scoped = None
            learning_type = request.query_params.get("learning_type")
            if scoped in (None, user["id"]) and await run_in_threadpool(
                _holds_admin_rows, user["id"], learning_type
            ):
                refusal = _admin_only()
        elif method in ("GET", "PATCH", "DELETE") and (one := _ONE.search(path)):
            learning_id = one["id"]
            if learning_id not in _NOT_A_ROW:
                found, namespace = await run_in_threadpool(_row_namespace, learning_id)
                if found and not await run_in_threadpool(listable, scopes, namespace):
                    refusal = _not_found(repr(learning_id))
                elif found and method != "GET" and _admin_namespace(namespace):
                    refusal = _admin_only()
        if refusal is not None:
            await refusal.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)
