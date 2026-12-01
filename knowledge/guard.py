"""Keep members' knowledge ingestion off private addresses and server paths.

agno's knowledge routes fetch URLs from the API server: ``POST
/knowledge/content`` takes a ``url`` form field (one URL, or a JSON list of
URLs), and ``POST /knowledge/content/{id}/refresh`` fetches the stored
``source_url`` of a content row again. For a caller who is not an admin, every
such URL must pass :func:`toolkits.ssrf.check_url` without ``allow_private``:
https, not a service of this stack, and resolving only to public addresses.
Otherwise the request is refused with 400 ``knowledge_url_refused`` before
agno sees it. Admins are not restricted. Under ``IXORA_AUTH=none`` every
caller is the local admin, the scheduler too (it runs as ``__scheduler__``,
which is not an admin, but only the local admin can have made the schedule).

The check covers the URL a request names. It does not follow what agno then
fetches from that URL: redirects, and the pages a sitemap or ``llms.txt``
lists. DNS can also change between the check and agno's fetch.

agno keeps a row's source under the reserved ``_agno`` metadata key, and a
refresh reads it again: a ``source_path`` is a file or folder on the server.
A non-admin may not write that key (an object under ``_agno`` in the
``metadata`` form field of an upload, a remote upload, or ``PATCH
/knowledge/content/{id}``: 400 ``knowledge_metadata_refused``), nor refresh a
row that has a ``source_path`` (400 ``knowledge_url_refused``).

The refresh check reads the row the way agno will: the knowledge base the
``knowledge_id`` / ``db_id`` query names (the last of a repeated one, as
FastAPI reads it for agno), among agno's knowledge bases
(``app.state.knowledge``, set by the entry points), and the rows agno scopes
the caller to (for a schedule agno fires, its owner's). A row it cannot find
passes: agno answers 404. Paths may carry a mount prefix.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agno.knowledge import Knowledge
from agno.knowledge.utils import RESERVED_AGNO_KEY, get_agno_metadata
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.utils import get_knowledge_instance
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, form_field
from app.errors import ApiError
from auth.principals import Principal
from config import settings
from toolkits.ssrf import UrlRefused, check_url

_UPLOAD = re.compile(r"/knowledge/content/?$")
_REMOTE_UPLOAD = re.compile(r"/knowledge/remote-content/?$")
_CONTENT = re.compile(r"/knowledge/content/[^/]+/?$")
_REFRESH = re.compile(r"/knowledge/content/(?P<id>[^/]+)/refresh/?$")


def _refused(reason: str) -> ApiError:
    return ApiError(
        400,
        "knowledge_url_refused",
        f"{reason}. Members ingest only public https URLs; an admin can add this one.",
    )


def _refresh_refused(reason: str) -> ApiError:
    return ApiError(
        400, "knowledge_url_refused", f"{reason}. Only an admin can refresh it."
    )


def _restricted(principal: object) -> bool:
    """Whether ``principal`` is held to these rules: a caller who is not an
    admin, outside ``IXORA_AUTH=none``."""
    return (
        isinstance(principal, Principal)
        and not principal.is_admin
        and settings.auth.mode != "none"
    )


def url_refusal(raw: str | None) -> ApiError | None:
    """The refusal of an upload's ``url`` form field, read as agno reads it:
    JSON (a URL or a list of them) when it parses, else one URL."""
    if raw is None or not raw.strip():
        return None
    try:
        parsed: Any = json.loads(raw)
    except json.JSONDecodeError:
        parsed = raw
    for url in parsed if isinstance(parsed, list) else [parsed]:
        if not isinstance(url, str):
            return _refused("url must be a URL or a JSON list of URLs")
        try:
            check_url(url, allow_private=False)
        except UrlRefused as exc:
            return _refused(f"{url}: {exc.reason}")
    return None


def metadata_refusal(raw: str | None) -> ApiError | None:
    """The refusal of a ``metadata`` form field that writes agno's reserved
    ``_agno`` object. agno reads and merges ``_agno`` only when it is an
    object, so another value (the UI sends the row's metadata back with it
    flattened to a string) passes."""
    if raw is None:
        return None
    try:
        parsed: Any = json.loads(raw)
    except json.JSONDecodeError:
        return None  # agno refuses it, or keeps it as {"value": raw}
    if isinstance(parsed, dict) and isinstance(parsed.get(RESERVED_AGNO_KEY), dict):
        return ApiError(
            400,
            "knowledge_metadata_refused",
            f"metadata key {RESERVED_AGNO_KEY} holds agno's record of where content "
            "came from; only an admin can set it.",
        )
    return None


def refresh_refusal(
    knowledge: list[Any],
    content_id: str,
    query: QueryParams,
    user_id: str | None,
) -> ApiError | None:
    """The refusal of refreshing content ``content_id``: its stored server
    path, or its stored URL."""
    try:
        base = get_knowledge_instance(
            knowledge,
            db_id=query.get("db_id"),
            knowledge_id=query.get("knowledge_id"),
        )
    except HTTPException:
        return None  # agno answers
    if not isinstance(base, Knowledge):
        return None  # agno refuses to refresh remote knowledge
    content = base.get_content_by_id(content_id, user_id=user_id)
    if content is None:
        return None
    if get_agno_metadata(content.metadata, "source_path") is not None:
        return _refresh_refused("The content's source is a path on the server")
    source_url = get_agno_metadata(content.metadata, "source_url")
    if not isinstance(source_url, str) or not source_url:
        return None
    return url_refusal(source_url)


class KnowledgeUrlGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        principal = scope.get("state", {}).get("principal")
        if (
            scope["type"] != "http"
            or scope["method"] not in ("POST", "PATCH")
            or not _restricted(principal)
        ):
            await self.app(scope, receive, send)
            return
        refusal: ApiError | None = None
        path = scope["path"]
        post = scope["method"] == "POST"
        if (post and (_UPLOAD.search(path) or _REMOTE_UPLOAD.search(path))) or (
            not post and _CONTENT.search(path)
        ):
            body, receive = await buffered(receive)
            refusal = metadata_refusal(await form_field(scope, body, "metadata"))
            if refusal is None and post and _UPLOAD.search(path):
                raw = await form_field(scope, body, "url")
                refusal = await run_in_threadpool(url_refusal, raw)
        elif post and (refresh := _REFRESH.search(path)) is not None:
            request = Request(scope)
            try:
                user_id = get_scoped_user_id(request)
            except HTTPException:
                pass  # agno refuses the caller itself
            else:
                refusal = await run_in_threadpool(
                    refresh_refusal,
                    getattr(scope["app"].state, "knowledge", []),
                    refresh["id"],
                    request.query_params,  # as FastAPI reads them for agno
                    user_id,
                )
        if refusal is not None:
            await refusal.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)
