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

What agno then fetches for a member goes through agno's pinned public fetch
(``agno.knowledge.reader.utils.public_fetch``). It resolves the host once and
connects to that address only when every answer is public (agno's rule, and
:mod:`toolkits.ssrf`'s, which this module adds). It follows a redirect only
within the URL's origin, and resolves and checks each hop again. A member's
URL is read alone: a web page (no file suffix) with agno's
``WebsiteReader(public_only=True)``, which does not crawl; a file, or a URL
with a parser named, as bytes for that parser (or agno's reader for the
suffix). The row fails on a port other than 443, a compressed response, a
file over 32 MiB or a page over 4 MiB, or after 30 seconds. This module sets
that reader on a member's URL load (``Knowledge._aload_from_url``, called
with the caller in :data:`auth.context.current_principal`); the boot stops
if an agno symbol it uses moved. When an upload names a chunker, agno sets
its own reader for the URL before the load; the load keeps it only when it
is a parser, and otherwise keeps only its chunker.

For a URL, a member may name only a parser as ``reader_id``
(:data:`MEMBER_URL_READERS`): a crawl, sitemap, ``llms.txt`` or search reader
fetches further URLs. A member cannot refresh a URL row either: agno
refreshes one by running the reader that built it (a crawl, a sitemap or an
``llms.txt``) again.

agno keeps a row's source under the reserved ``_agno`` metadata key, and a
refresh reads it again: a ``source_path`` is a file or folder on the server.
A non-admin may not write that key (an object under ``_agno`` in the
``metadata`` form field of an upload, a remote upload, or ``PATCH
/knowledge/content/{id}``: 400 ``knowledge_metadata_refused``), nor refresh a
row that has a ``source_path`` or a ``source_url`` (400
``knowledge_url_refused``).

The refresh check reads the row the way agno will: the knowledge base the
``knowledge_id`` / ``db_id`` query names (the last of a repeated one, as
FastAPI reads it for agno), among agno's knowledge bases
(``app.state.knowledge``, set by the entry points), and the rows agno scopes
the caller to (for a schedule agno fires, its owner's). A row it cannot find
passes: agno answers 404. Paths may carry a mount prefix.
"""

from __future__ import annotations

import copy
import functools
import inspect
import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agno.knowledge import Knowledge
from agno.knowledge.chunking.strategy import ChunkingStrategy
from agno.knowledge.document.base import Document
from agno.knowledge.reader.base import Reader
from agno.knowledge.reader.reader_factory import ReaderFactory
from agno.knowledge.reader.utils import public_fetch
from agno.knowledge.types import ContentType
from agno.knowledge.utils import RESERVED_AGNO_KEY, get_agno_metadata
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.utils import get_knowledge_instance
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams
from starlette.types import ASGIApp, Receive, Scope, Send

from app.asgi import buffered, form_field, json_object
from app.errors import ApiError
from auth.context import current_principal
from auth.principals import Principal
from config import settings
from toolkits.ssrf import UrlRefused, _public, check_url

_UPLOAD = re.compile(r"/knowledge/content/?$")
_REMOTE_UPLOAD = re.compile(r"/knowledge/remote-content/?$")
_CONTENT = re.compile(r"/knowledge/content/[^/]+/?$")
_REFRESH = re.compile(r"/knowledge/content/(?P<id>[^/]+)/refresh/?$")
# agno's knowledge routes that read or change one knowledge base's rows: the
# base is named by the knowledge_id or db_id query (a JSON body for search,
# the path for sources). /knowledge/config lists the bases, not their rows.
_ROWS = re.compile(
    r"/knowledge/(?:content|remote-content|search)(?:/.*)?$"
    r"|/knowledge/(?P<kid>[^/]+)/sources(?:/.*)?$"
)
_SEARCH = re.compile(r"/knowledge/search/?$")
# The vector table of the learned-knowledge base (``learning.knowledge``).
LEARNED_TABLE = "learned_knowledge"

# The readers a member may name for a URL (agno's ReaderFactory keys): each
# parses the bytes fetched for it and fetches nothing itself.
MEMBER_URL_READERS = frozenset(
    {
        "csv",
        "docx",
        "excel",
        "field_labeled_csv",
        "json",
        "markdown",
        "pdf",
        "pptx",
        "text",
    }
)
# The largest file a member's URL downloads (agno caps a web page at 4 MiB).
_MAX_FILE_BYTES = 32 * 1024 * 1024
_PATCHED = "_ixora_member_url_fetch"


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


def url_refusal(raw: str | None, person: str) -> ApiError | None:
    """The refusal of an upload's ``url`` form field, read as agno reads it:
    JSON (a URL or a list of them) when it parses, else one URL. ``person``
    is the member who sent it."""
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
            check_url(url, person=person, allow_private=False)
        except UrlRefused as exc:
            return _refused(f"{url}: {exc.reason}")
    return None


def reader_refusal(raw: str | None) -> ApiError | None:
    """The refusal of a URL upload's ``reader_id`` that is not a parser.
    agno also resolves other spellings of a key, so the match is exact."""
    if not raw or raw in MEMBER_URL_READERS:
        return None
    return _refused(
        f"reader_id {raw!r} can fetch URLs itself; for a URL, name none or one "
        f"of {', '.join(sorted(MEMBER_URL_READERS))}"
    )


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
    path, or its stored URL, which agno fetches again with the crawl, sitemap
    or ``llms.txt`` reader that built the row."""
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
    if isinstance(source_url, str) and source_url:
        return _refresh_refused(
            "The content's source is a URL, and a refresh runs the crawl, "
            "sitemap or llms.txt reader that built it again, which fetches "
            "further URLs"
        )
    return None


def learned_refusal(
    knowledge: list[Any], db_id: str | None, knowledge_id: str | None
) -> ApiError | None:
    """403 ``admin_required`` when the knowledge base a request names, as
    agno resolves it, is the learned-knowledge store: it holds the learned
    knowledge of every namespace, ``isolated`` agents' included, which a
    member reads through ``GET /learnings/knowledge`` under its rules."""
    try:
        base = get_knowledge_instance(knowledge, db_id=db_id, knowledge_id=knowledge_id)
    except HTTPException:
        return None  # agno answers
    table = getattr(getattr(base, "vector_db", None), "table_name", None)
    if table != LEARNED_TABLE:
        return None
    return ApiError(
        403,
        "admin_required",
        "The learned-knowledge base is read and changed by admins only; read "
        "learned knowledge with GET /learnings/knowledge (ixora learnings "
        "knowledge).",
    )


class KnowledgeUrlGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        principal = scope.get("state", {}).get("principal")
        if scope["type"] != "http" or not _restricted(principal):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        rows = _ROWS.search(path)
        if rows is not None:
            query = Request(scope).query_params  # as FastAPI reads them for agno
            db_id, knowledge_id = query.get("db_id"), query.get("knowledge_id")
            if rows["kid"] is not None:
                knowledge_id = rows["kid"]
            elif scope["method"] == "POST" and _SEARCH.search(path):
                body, receive = await buffered(receive)
                search = json_object(body) or {}
                found_db, found = search.get("db_id"), search.get("knowledge_id")
                db_id = found_db if isinstance(found_db, str) else None
                knowledge_id = found if isinstance(found, str) else None
            learned = learned_refusal(
                getattr(scope["app"].state, "knowledge", []), db_id, knowledge_id
            )
            if learned is not None:
                await learned.response()(scope, receive, send)
                return
        if scope["method"] not in ("POST", "PATCH"):
            await self.app(scope, receive, send)
            return
        refusal: ApiError | None = None
        post = scope["method"] == "POST"
        if (post and (_UPLOAD.search(path) or _REMOTE_UPLOAD.search(path))) or (
            not post and _CONTENT.search(path)
        ):
            body, receive = await buffered(receive)
            refusal = metadata_refusal(await form_field(scope, body, "metadata"))
            if refusal is None and post and _UPLOAD.search(path):
                raw = await form_field(scope, body, "url")
                refusal = await run_in_threadpool(url_refusal, raw, principal.name)
                if refusal is None and raw is not None and raw.strip():
                    refusal = reader_refusal(await form_field(scope, body, "reader_id"))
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


class _PublicUrlReader(Reader):
    """Reads a member's URL through agno's pinned public fetch: a web page
    with agno's single-page public website reader; a file, or any URL with a
    ``parser`` (the member's ``reader_id``), as bytes for that parser or agno's
    reader for the URL's suffix. Declaring URL content makes agno leave the
    fetch to this reader: no download of its own, no sitemap or crawl.

    ``chunking`` is the chunker of an upload that named one when agno's
    preset reader reads URLs itself (its website or sitemap reader). It
    applies to the page reader, and to agno's reader for the suffix of a file
    URL such as a sitemap; a parser carries its own."""

    def __init__(
        self,
        knowledge: Knowledge,
        parser: Reader | None,
        chunking: ChunkingStrategy | None = None,
    ) -> None:
        super().__init__()
        self.knowledge = knowledge
        self.parser = parser
        self.chunking = chunking

    @classmethod
    def get_supported_content_types(cls) -> list[ContentType]:
        return [ContentType.URL]

    async def async_read(
        self, obj: Any, name: str | None = None, password: str | None = None
    ) -> list[Document]:
        path = Path(urlparse(obj).path)
        suffix = path.suffix.lower()
        if self.parser is None and not suffix:
            page = ReaderFactory.create_reader("website", public_only=True)
            if self.chunking is not None:
                page.chunking_strategy = self.chunking
            return list(await page.async_read(obj, name=name))
        _, body = await public_fetch.afetch_public_page(obj, max_bytes=_MAX_FILE_BYTES)
        parser, default_name = self.knowledge._select_reader_by_extension(
            suffix, self.parser
        )
        if parser is None:
            return []
        if self.parser is None and self.chunking is not None:
            # A copy, as agno's ``_reader_with_chunker`` makes: the knowledge
            # base's own reader stays untouched.
            parser = copy.copy(parser)
            parser.chunking_strategy = self.chunking
        if default_name:  # as agno names a CSV it downloads
            name = path.name or default_name
        return list(await parser.async_read(BytesIO(body), name=name))


def _members_read_public(load: Any) -> Any:
    @functools.wraps(load)
    async def _aload_from_url(
        self: Knowledge, content: Any, *args: Any, **kwargs: Any
    ) -> Any:
        if _restricted(current_principal.get()):
            # With a chunker, agno sets the reader it would pick for the URL
            # before the load: a parser for a file suffix, else its website
            # or sitemap reader. Only a parser is kept; a reader that reads
            # URLs itself fetches, so only its chunker is kept, for the page
            # or the file the public fetch reads.
            preset = content.reader
            if preset is not None and ContentType.URL in (
                preset.get_supported_content_types()
            ):
                content.reader = _PublicUrlReader(self, None, preset.chunking_strategy)
            else:
                content.reader = _PublicUrlReader(self, preset)
        return await load(self, content, *args, **kwargs)

    return _aload_from_url


def _public_addresses_only(resolve: Any) -> Any:
    """agno's address check counts NAT64 and IPv4-compatible IPv6 addresses
    as public whatever IPv4 address they carry; add :mod:`toolkits.ssrf`'s."""

    @functools.wraps(resolve)
    async def _resolve(host: str, port: int) -> Any:
        infos = await resolve(host, port)
        if not all(_public(str(info[4][0])) for info in infos):
            raise ValueError("Website Sources cannot read private network addresses")
        return infos

    return _resolve


def _install() -> None:
    """Send members' URL loads through the pinned public fetch, once per
    process. Stops the boot when an agno symbol this relies on moved."""
    if getattr(Knowledge, _PATCHED, False):
        return
    moved = [
        name
        for name, value in (
            ("public_fetch._resolve", getattr(public_fetch, "_resolve", None)),
            (
                "public_fetch.afetch_public_page",
                getattr(public_fetch, "afetch_public_page", None),
            ),
            ("Knowledge._aload_from_url", getattr(Knowledge, "_aload_from_url", None)),
        )
        if not inspect.iscoroutinefunction(value)
    ]
    resolve = getattr(public_fetch, "_resolve", None)
    if resolve is not None and list(inspect.signature(resolve).parameters) != [
        "host",
        "port",
    ]:
        moved.append("public_fetch._resolve(host, port)")
    load = getattr(Knowledge, "_aload_from_url", None)
    if load is not None and "content" not in inspect.signature(load).parameters:
        moved.append("Knowledge._aload_from_url(content)")
    fetch = getattr(public_fetch, "afetch_public_page", None)
    if fetch is not None and "max_bytes" not in inspect.signature(fetch).parameters:
        moved.append("public_fetch.afetch_public_page(max_bytes)")
    if not callable(getattr(Knowledge, "_select_reader_by_extension", None)):
        moved.append("Knowledge._select_reader_by_extension")
    try:
        from agno.knowledge.reader.website_reader import WebsiteReader
    except ImportError:
        pass  # no bs4: agno reads no web page for anyone
    else:
        if "public_only" not in inspect.signature(WebsiteReader.__init__).parameters:
            moved.append("WebsiteReader(public_only=...)")
    if moved:
        raise RuntimeError(
            "Members' knowledge URLs could not be held to public addresses: agno "
            f"no longer has {', '.join(moved)} as expected."
        )
    public_fetch._resolve = _public_addresses_only(public_fetch._resolve)
    Knowledge._aload_from_url = _members_read_public(Knowledge._aload_from_url)  # type: ignore[method-assign]
    setattr(Knowledge, _PATCHED, True)


_install()
