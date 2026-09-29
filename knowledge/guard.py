"""Keep members' knowledge URL ingestion off private addresses (SSRF guard).

agno's knowledge routes fetch URLs from the API server: ``POST
/knowledge/content`` takes a ``url`` form field (one URL, or a JSON list of
URLs), and ``POST /knowledge/content/{id}/refresh`` fetches the stored
``source_url`` of a content row again. For a caller who is not an admin, every
such URL must pass :func:`toolkits.ssrf.check_url` without ``allow_private``:
https, not a service of this stack, and resolving only to public addresses.
Otherwise the request is refused with 400 ``knowledge_url_refused`` before
agno sees it. Admins are not restricted, and ``IXORA_AUTH=none`` runs as the
local admin.

The check covers the URL a request names. It does not follow what agno then
fetches from that URL: redirects, and the pages a sitemap or ``llms.txt``
lists. DNS can also change between the check and agno's fetch.

The refresh check reads the row the way agno will: the knowledge base the
``knowledge_id`` / ``db_id`` query names, among agno's knowledge bases
(``app.state.knowledge``, set by the entry points), and the caller's own rows. A row it cannot find passes: agno
answers 404. Paths may carry a mount prefix.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs

from agno.knowledge import Knowledge
from agno.knowledge.utils import get_agno_metadata
from agno.os.utils import get_knowledge_instance
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, form_field
from app.errors import ApiError
from auth.principals import Principal
from toolkits.ssrf import UrlRefused, check_url

_UPLOAD = re.compile(r"/knowledge/content/?$")
_REFRESH = re.compile(r"/knowledge/content/(?P<id>[^/]+)/refresh/?$")


def _refused(reason: str) -> ApiError:
    return ApiError(
        400,
        "knowledge_url_refused",
        f"{reason}. Members ingest only public https URLs; an admin can add this one.",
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


def refresh_refusal(
    knowledge: list[Any], content_id: str, query: dict[str, list[str]], user_id: str
) -> ApiError | None:
    """The refusal of refreshing content ``content_id``: its stored URL."""
    try:
        base = get_knowledge_instance(
            knowledge,
            db_id=next(iter(query.get("db_id", [])), None),
            knowledge_id=next(iter(query.get("knowledge_id", [])), None),
        )
    except HTTPException:
        return None  # agno answers
    if not isinstance(base, Knowledge):
        return None  # agno refuses to refresh remote knowledge
    content = base.get_content_by_id(content_id, user_id=user_id)
    if content is None:
        return None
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
            or scope["method"] != "POST"
            or not isinstance(principal, Principal)
            or principal.is_admin
        ):
            await self.app(scope, receive, send)
            return
        refusal: ApiError | None = None
        path = scope["path"]
        if _UPLOAD.search(path):
            body, receive = await buffered(receive)
            raw = await form_field(scope, body, "url")
            refusal = await run_in_threadpool(url_refusal, raw)
        elif (refresh := _REFRESH.search(path)) is not None:
            refusal = await run_in_threadpool(
                refresh_refusal,
                getattr(scope["app"].state, "knowledge", []),
                refresh["id"],
                parse_qs(scope.get("query_string", b"").decode("latin-1")),
                scope["state"].get("user_id") or principal.name,
            )
        if refusal is not None:
            await refusal.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)
