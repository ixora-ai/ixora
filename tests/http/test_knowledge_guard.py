"""Members' knowledge URL ingestion reaches only public https URLs
(``knowledge.guard``)."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from html.parser import HTMLParser
from types import ModuleType, SimpleNamespace
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx
import pytest
from agno.db.in_memory import InMemoryDb
from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, SCHEDULE_OWNER_HEADER
from agno.knowledge import Knowledge
from agno.os.routers.knowledge.knowledge import get_knowledge_router
from agno.os.utils import _generate_knowledge_id
from fastapi import FastAPI, Form, Request
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from auth.context import current_principal
from auth.principals import SCHEDULER_PRINCIPAL, Principal
import config
import knowledge.guard as guard_mod
from knowledge.guard import KnowledgeUrlGuardMiddleware

MEMBER = Principal(uuid4(), "bob", "member", False)
ADMIN = Principal(uuid4(), "root", "admin", True)
PUBLIC = "https://93.184.215.14/guide.html"  # an address literal: no DNS


class _As:
    """Sets the principal the caller middleware would have resolved."""

    def __init__(
        self, app: ASGIApp, principal: Principal, user_id: str | None = None
    ) -> None:
        self.app = app
        self.principal = principal
        self.user_id = user_id or principal.name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            # What agno's auth middleware sets in token mode: a member's data
            # is scoped to them, an admin's is not.
            scope.setdefault("state", {}).update(
                principal=self.principal,
                user_id=self.user_id,
                user_isolation_enabled=not self.principal.is_admin,
            )
        reset = current_principal.set(self.principal)  # as auth.caller does
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(reset)


class FakeKnowledge:
    """One knowledge base: rows by id, owned by a user."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[str, str]] = {}  # id -> (user_id, source_url)

    def get_content_by_id(self, content_id: str, user_id: str | None = None) -> Any:
        row = self.rows.get(content_id)
        if row is None or row[0] != user_id:
            return None
        return SimpleNamespace(metadata={"_agno": {"source_url": row[1]}})


@pytest.fixture
def knowledge(monkeypatch: pytest.MonkeyPatch) -> FakeKnowledge:
    monkeypatch.setattr(guard_mod, "Knowledge", FakeKnowledge)
    return FakeKnowledge()


@pytest.fixture
def client_as(knowledge: FakeKnowledge) -> Callable[[Principal], TestClient]:
    def _client(principal: Principal) -> TestClient:
        app = FastAPI()
        app.state.knowledge = [knowledge]

        @app.post("/knowledge/content")
        def _upload(url: str | None = Form(None)) -> dict[str, Any]:
            return {"url": url}

        @app.post("/knowledge/content/{content_id}/refresh")
        def _refresh(content_id: str, request: Request) -> dict[str, str]:
            return {"refreshed": content_id}

        app.add_middleware(KnowledgeUrlGuardMiddleware)
        app.add_middleware(_As, principal=principal)
        return TestClient(app)

    return _client


@pytest.mark.parametrize(
    "url",
    [
        PUBLIC,
        json.dumps([PUBLIC, "https://93.184.215.15/b"]),
        json.dumps(PUBLIC),
        "",
    ],
)
def test_a_member_ingests_public_https_urls(
    client_as: Callable[[Principal], TestClient], url: str
) -> None:
    response = client_as(MEMBER).post("/knowledge/content", data={"url": url})

    assert response.status_code == 200


def test_a_member_uploads_text_without_a_url(
    client_as: Callable[[Principal], TestClient],
) -> None:
    response = client_as(MEMBER).post(
        "/knowledge/content", files={"file": ("a.txt", b"hello")}
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "http://93.184.215.14/plain-http",
        "https://127.0.0.1/admin",
        "https://10.0.0.8/intranet",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::ffff:10.0.0.8]/mapped",
        "https://agentos-db/",
        "https://localhost:8000/auth/users",
        json.dumps([PUBLIC, "https://192.168.1.1/"]),
        json.dumps(json.dumps("https://10.0.0.8/")),
        json.dumps({"url": PUBLIC}),
        "file:///etc/passwd",
    ],
)
def test_a_member_is_refused_private_and_non_https_urls(
    client_as: Callable[[Principal], TestClient], url: str
) -> None:
    response = client_as(MEMBER).post("/knowledge/content", data={"url": url})

    assert response.status_code == 400
    assert response.json()["error_id"] == "knowledge_url_refused"


def test_a_multipart_url_field_is_checked_too(
    client_as: Callable[[Principal], TestClient],
) -> None:
    response = client_as(MEMBER).post(
        "/knowledge/content",
        data={"url": "https://10.0.0.8/"},
        files={"file": ("a.txt", b"hello")},
    )

    assert response.status_code == 400


def test_an_admin_is_not_restricted(
    client_as: Callable[[Principal], TestClient],
) -> None:
    response = client_as(ADMIN).post(
        "/knowledge/content", data={"url": "http://10.0.0.8/intranet"}
    )

    assert response.json() == {"url": "http://10.0.0.8/intranet"}


def test_a_member_refreshes_no_url_row(
    client_as: Callable[[Principal], TestClient], knowledge: FakeKnowledge
) -> None:
    knowledge.rows["public"] = ("bob", PUBLIC)
    knowledge.rows["private"] = ("bob", "https://10.0.0.8/")
    member = client_as(MEMBER)

    for row in ("public", "private"):
        refused = member.post(f"/knowledge/content/{row}/refresh")
        assert refused.json()["error_id"] == "knowledge_url_refused"
    # Another user's row, and an unknown one: agno answers (404).
    knowledge.rows["theirs"] = ("carol", "https://10.0.0.8/")
    assert member.post("/knowledge/content/theirs/refresh").status_code == 200
    assert (
        client_as(ADMIN).post("/knowledge/content/private/refresh").status_code == 200
    )


# ---------------------------------------------------------------------------
# agno's own knowledge routes, on a real knowledge base
# ---------------------------------------------------------------------------


class Served:
    """agno's knowledge router over one real ``Knowledge``, behind the guard.
    ``paths`` records every server path agno is asked to read."""

    def __init__(self) -> None:
        self.kb = Knowledge(name="docs", contents_db=InMemoryDb())
        self.bases: list[Knowledge] = [self.kb]  # what agno serves
        self.paths: list[str] = []
        self.stored: list[str] = []

        async def read_path(content: Any, *args: Any, **kwargs: Any) -> None:
            self.paths.append(content.path)

        async def store(
            content: Any, documents: Any, *args: Any, **kwargs: Any
        ) -> None:
            self.stored.extend(document.content for document in documents)

        self.kb._aload_from_path = read_path  # type: ignore[method-assign]
        self.kb._ahandle_vector_db_insert = store  # type: ignore[method-assign]

    def client(self, principal: Principal, user_id: str | None = None) -> TestClient:
        app = FastAPI()
        app.include_router(get_knowledge_router(self.bases))
        app.state.knowledge = self.bases
        app.add_middleware(KnowledgeUrlGuardMiddleware)
        app.add_middleware(_As, principal=principal, user_id=user_id)
        return TestClient(app)

    def metadata(self, content_id: str) -> dict[str, Any]:
        row = self.kb.get_content_by_id(content_id)
        assert row is not None
        return row.metadata or {}

    def status_message(self, content_id: str) -> str | None:
        row = self.kb.get_content_by_id(content_id)
        assert row is not None
        return row.status_message


@pytest.fixture
def served() -> Served:
    return Served()


def _source_path(path: str) -> str:
    return json.dumps({"_agno": {"source_path": path}})


def test_a_member_cannot_make_agno_read_a_server_path(
    served: Served, tmp_path: Any
) -> None:
    """F2: upload a file named after a server path, point the row's source at
    that path, refresh it."""
    server_path = str(tmp_path)
    member = served.client(MEMBER)
    upload = member.post("/knowledge/content", files={"file": (server_path, b"x")})
    content_id = upload.json()["id"]

    patch = member.patch(
        f"/knowledge/content/{content_id}", data={"metadata": _source_path(server_path)}
    )
    member.post(f"/knowledge/content/{content_id}/refresh")

    assert patch.status_code == 400
    assert patch.json()["error_id"] == "knowledge_metadata_refused"
    assert "source_path" not in served.metadata(content_id).get("_agno", {})
    assert served.paths == []


def test_an_upload_records_no_server_path(served: Served, tmp_path: Any) -> None:
    """A file named after a server path stays a file: agno records no path to
    read it from again."""
    member = served.client(MEMBER)
    upload = member.post("/knowledge/content", files={"file": (str(tmp_path), b"x")})

    assert upload.status_code == 202
    assert "source_path" not in served.metadata(upload.json()["id"]).get("_agno", {})


@pytest.mark.parametrize(
    ("route", "data"),
    [
        ("/knowledge/content", {"text_content": "hello"}),
        ("/knowledge/remote-content", {"config_id": "s3", "path": "a.txt"}),
    ],
)
def test_a_member_cannot_upload_agnos_source_records(
    served: Served, route: str, data: dict[str, str]
) -> None:
    response = served.client(MEMBER).post(
        route, data={**data, "metadata": _source_path("/data")}
    )

    assert response.status_code == 400
    assert response.json()["error_id"] == "knowledge_metadata_refused"


def test_a_member_still_edits_their_own_metadata(served: Served) -> None:
    """The UI sends a row's whole metadata back, ``_agno`` flattened to a
    string; agno ignores a ``_agno`` that is not an object."""
    member = served.client(MEMBER)
    content_id = member.post(
        "/knowledge/content",
        data={"text_content": "hello", "metadata": '{"team": "a"}'},
    ).json()["id"]

    response = member.patch(
        f"/knowledge/content/{content_id}",
        data={"metadata": json.dumps({"team": "b", "_agno": "[object Object]"})},
    )

    assert response.status_code == 200
    assert response.json()["metadata"]["team"] == "b"


def test_a_member_cannot_refresh_a_row_with_a_server_path(
    served: Served, tmp_path: Any
) -> None:
    """A row given a path before the guard refused it (or by an admin)."""
    server_path = str(tmp_path)
    member = served.client(MEMBER)
    content_id = member.post(
        "/knowledge/content", files={"file": (server_path, b"x")}
    ).json()["id"]
    served.client(ADMIN).patch(
        f"/knowledge/content/{content_id}", data={"metadata": _source_path(server_path)}
    )

    refused = member.post(f"/knowledge/content/{content_id}/refresh")

    assert refused.status_code == 400
    assert refused.json()["error_id"] == "knowledge_url_refused"
    assert refused.json()["detail"] == (
        "The content's source is a path on the server. Only an admin can refresh it."
    )
    assert served.paths == []


def test_an_admin_still_writes_agnos_source_records(
    served: Served, tmp_path: Any
) -> None:
    admin = served.client(ADMIN)
    content_id = admin.post(
        "/knowledge/content", files={"file": (str(tmp_path), b"x")}
    ).json()["id"]

    patch = admin.patch(
        f"/knowledge/content/{content_id}",
        data={"metadata": _source_path(str(tmp_path))},
    )
    admin.post(f"/knowledge/content/{content_id}/refresh")

    assert patch.status_code == 200
    assert served.paths == [str(tmp_path)]


@pytest.mark.parametrize("agno_last", [True, False])
def test_a_repeated_metadata_field_is_read_as_agno_reads_it(
    served: Served, agno_last: bool
) -> None:
    """agno, like the guard, reads the last of repeated fields."""
    member = served.client(MEMBER)
    content_id = member.post(
        "/knowledge/content", data={"text_content": "hello"}
    ).json()["id"]
    values = ['{"team": "a"}', _source_path("/data")]
    body = "&".join(
        f"metadata={quote(value)}" for value in (values if agno_last else values[::-1])
    )

    response = member.patch(
        f"/knowledge/content/{content_id}",
        content=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == (400 if agno_last else 200)
    assert "source_path" not in served.metadata(content_id).get("_agno", {})


def test_a_metadata_file_part_never_reaches_agno(served: Served) -> None:
    member = served.client(MEMBER)
    content_id = member.post(
        "/knowledge/content", data={"text_content": "hello"}
    ).json()["id"]

    response = member.patch(
        f"/knowledge/content/{content_id}",
        files={"metadata": ("m.json", _source_path("/data").encode())},
    )

    assert response.status_code == 422
    assert "source_path" not in served.metadata(content_id).get("_agno", {})


def test_a_members_schedule_cannot_refresh_a_row_with_a_server_path(
    served: Served, tmp_path: Any
) -> None:
    """agno's scheduler fires the refresh as ``__scheduler__`` and agno reads
    the row as the schedule's owner (``X-Schedule-Owner``): so does the guard."""
    server_path = str(tmp_path)
    content_id = (
        served.client(MEMBER)
        .post("/knowledge/content", files={"file": (server_path, b"x")})
        .json()["id"]
    )
    served.client(ADMIN).patch(
        f"/knowledge/content/{content_id}", data={"metadata": _source_path(server_path)}
    )
    scheduled = served.client(
        replace(MEMBER, via=INTERNAL_SCHEDULER_USER_ID),
        user_id=INTERNAL_SCHEDULER_USER_ID,
    )

    refused = scheduled.post(
        f"/knowledge/content/{content_id}/refresh",
        headers={SCHEDULE_OWNER_HEADER: MEMBER.name},
    )

    assert refused.status_code == 400
    assert refused.json()["error_id"] == "knowledge_url_refused"
    assert served.paths == []


def _poisoned(served: Served, server_path: str, query: str = "") -> str:
    """A member's row with a server path: planted before the guard refused
    it, or by an admin."""
    content_id = str(
        served.client(MEMBER)
        .post(f"/knowledge/content{query}", files={"file": (server_path, b"x")})
        .json()["id"]
    )
    served.client(ADMIN).patch(
        f"/knowledge/content/{content_id}{query}",
        data={"metadata": _source_path(server_path)},
    )
    assert "source_path" in served.metadata(content_id)["_agno"]
    return content_id


@pytest.mark.parametrize("name", ["knowledge_id", "db_id"])
def test_a_repeated_query_parameter_is_read_as_agno_reads_it(
    served: Served, tmp_path: Any, name: str
) -> None:
    """FastAPI hands agno the last of a repeated query parameter, and so the
    guard reads it: here the first one names no knowledge base."""
    content_id = _poisoned(served, str(tmp_path))
    db = served.kb.contents_db
    assert db is not None
    real = (
        db.id
        if name == "db_id"
        else _generate_knowledge_id(
            served.kb.name or "", db.id, db.knowledge_table_name or ""
        )
    )

    refused = served.client(MEMBER).post(
        f"/knowledge/content/{content_id}/refresh?{name}=nope&{name}={real}"
    )

    assert refused.status_code == 400
    assert refused.json()["error_id"] == "knowledge_url_refused"
    assert served.paths == []


def test_a_repeated_db_id_names_the_base_agno_refreshes(
    served: Served, tmp_path: Any
) -> None:
    """Two knowledge bases: the first ``db_id`` names one without the row,
    the last the one agno refreshes."""
    other = Knowledge(name="other", contents_db=InMemoryDb())
    served.bases.insert(0, other)
    assert served.kb.contents_db is not None and other.contents_db is not None
    db_id = served.kb.contents_db.id
    content_id = _poisoned(served, str(tmp_path), f"?db_id={db_id}")

    refused = served.client(MEMBER).post(
        f"/knowledge/content/{content_id}/refresh"
        f"?db_id={other.contents_db.id}&db_id={db_id}"
    )

    assert refused.status_code == 400
    assert refused.json()["error_id"] == "knowledge_url_refused"
    assert served.paths == []


@pytest.mark.parametrize(("mode", "status"), [("none", 202), ("token", 400)])
def test_under_no_auth_the_scheduler_is_the_local_admin(
    served: Served,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    status: int,
) -> None:
    """``IXORA_AUTH=none``: a schedule fires as ``__scheduler__`` (not an
    admin), and only the local admin can have made it. In token mode an
    unowned schedule stays held to the rules."""
    monkeypatch.setenv("IXORA_AUTH", mode)
    config.reload()
    admin = served.client(ADMIN)
    content_id = admin.post(
        "/knowledge/content", files={"file": (str(tmp_path), b"x")}
    ).json()["id"]
    admin.patch(
        f"/knowledge/content/{content_id}",
        data={"metadata": _source_path(str(tmp_path))},
    )

    response = served.client(SCHEDULER_PRINCIPAL).post(
        f"/knowledge/content/{content_id}/refresh"
    )

    assert response.status_code == status
    assert served.paths == ([str(tmp_path)] if status == 202 else [])


# ---------------------------------------------------------------------------
# What agno fetches for a member's URL (F10)
# ---------------------------------------------------------------------------

PUBLIC_IP = "93.184.215.14"
PRIVATE_IP = "10.0.0.8"
# Names the fake DNS answers with a private address.
PRIVATE_NAMES = {"inside.public.example", "www.public.example"}
HTML = {"content-type": "text/html"}


def _answer(address: str, port: Any) -> list[tuple[Any, ...]]:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (address, int(port or 0)))]


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Fake DNS: a name answers its addresses in turn, then the last one for
    good (``[public, private]`` is a rebinding name)."""
    names = {"public.example": [PUBLIC_IP]}
    names.update({name: [PRIVATE_IP] for name in PRIVATE_NAMES})

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        host = host.decode() if isinstance(host, bytes) else host
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            return _answer(host, port)
        answers = names.get(host)
        if not answers:
            raise socket.gaierror(socket.EAI_NONAME, f"{host} is unknown")
        return _answer(answers.pop(0) if len(answers) > 1 else answers[0], port)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return names


class Web:
    """Answers every request agno's async HTTP clients send, from ``pages``
    (by ``Host`` header and path), and records where each one went."""

    def __init__(self) -> None:
        self.pages: dict[tuple[str, str], tuple[int, dict[str, str], bytes]] = {}
        self.sent: list[tuple[str, str, str]] = []  # (connect host, Host, path)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        self.sent.append((request.url.host, host, request.url.path))
        status, headers, body = self.pages.get((host, request.url.path), (404, {}, b""))
        # A stream, as from a server: a body given as content counts as read.
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))

    def private(self) -> list[tuple[str, str, str]]:
        """The requests sent to a private address."""
        return [sent for sent in self.sent if sent[0] in {PRIVATE_IP, *PRIVATE_NAMES}]


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    web = Web()
    init = httpx.AsyncClient.__init__

    def mocked(client: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        init(client, *args, **{**kwargs, "transport": httpx.MockTransport(web)})

    monkeypatch.setattr(httpx.AsyncClient, "__init__", mocked)
    return web


class _Tag:
    def __init__(self, name: str, attrs: list[tuple[str, str | None]]) -> None:
        self.name = name
        self.attrs = dict(attrs)

    def __getitem__(self, key: str) -> Any:
        return self.attrs[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.attrs.get(key, default)


class _Soup(HTMLParser):
    """As much of ``bs4.BeautifulSoup`` as agno's website reader uses: a
    page's links and its text."""

    def __init__(self, markup: bytes | str, features: str | None = None) -> None:
        super().__init__()
        self.links: list[_Tag] = []
        self.text: list[str] = []
        self.feed(markup.decode() if isinstance(markup, bytes) else markup)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a" and dict(attrs).get("href"):
            self.links.append(_Tag(tag, attrs))

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.text.append(data.strip())

    def find(self, *args: Any, **kwargs: Any) -> None:
        return None

    def find_all(self, name: Any = None, **kwargs: Any) -> list[_Tag]:
        return self.links if name == "a" else []

    def get_text(self, strip: bool = False, separator: str = "") -> str:
        return separator.join(self.text)


@pytest.fixture
def bs4(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """agno's web readers import ``bs4``, which the image does not ship: a
    stand-in, and no agno reader module imported under it outlives the test."""
    module = ModuleType("bs4")
    module.BeautifulSoup = _Soup  # type: ignore[attr-defined]
    module.Tag = _Tag  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "bs4", module)
    before = set(sys.modules)
    from agno.knowledge.reader.website_reader import WebsiteReader

    async def no_delay(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(WebsiteReader, "async_delay", no_delay)
    yield
    for name in set(sys.modules) - before:
        if name.startswith("agno.knowledge.reader."):
            del sys.modules[name]


def _upload(served: Served, principal: Principal, url: str, **data: str) -> str:
    response = served.client(principal).post(
        "/knowledge/content", data={"url": url, **data}
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


@pytest.mark.parametrize(
    "target", [f"http://{PRIVATE_IP}/secret", "https://inside.public.example/secret"]
)
def test_a_members_page_follows_no_redirect_to_a_private_address(
    served: Served, dns: Any, web: Web, bs4: None, target: str
) -> None:
    web.pages[("public.example", "/start")] = (302, {"location": target}, b"")
    for host in (PRIVATE_IP, "inside.public.example"):
        web.pages[(host, "/secret")] = (200, HTML, b"<p>SECRET</p>")

    _upload(served, MEMBER, "https://public.example/start")

    assert web.private() == []
    assert "SECRET" not in " ".join(served.stored)


def test_a_members_page_is_read_alone_not_crawled(
    served: Served, dns: Any, web: Web, bs4: None
) -> None:
    web.pages[("public.example", "/start")] = (
        200,
        HTML,
        b'<p>Hello</p><a href="https://inside.public.example/secret">more</a>',
    )
    web.pages[("inside.public.example", "/secret")] = (200, HTML, b"<p>SECRET</p>")

    _upload(served, MEMBER, "https://public.example/start")

    assert web.private() == []
    assert "Hello" in " ".join(served.stored)
    # Fetched from the address that was checked, under its own name.
    assert web.sent == [(PUBLIC_IP, "public.example", "/start")]


def test_a_members_sitemap_entries_are_not_fetched(
    served: Served, dns: Any, web: Web, bs4: None
) -> None:
    web.pages[("public.example", "/sitemap.xml")] = (
        200,
        {"content-type": "application/xml"},
        b"<urlset><url><loc>https://www.public.example/secret</loc></url></urlset>",
    )
    web.pages[("www.public.example", "/secret")] = (200, HTML, b"<p>SECRET</p>")

    _upload(served, MEMBER, "https://public.example/sitemap.xml")

    assert web.private() == []
    assert "SECRET" not in " ".join(served.stored)


def test_a_members_page_with_a_chunker_is_read_alone_and_chunked(
    served: Served, dns: Any, web: Web, bs4: None
) -> None:
    """With a chunker, agno sets its website reader on the upload before the
    load; a member's page is still read alone, with the member's chunker."""
    web.pages[("public.example", "/start")] = (
        200,
        HTML,
        b'<p>Hello</p><a href="https://inside.public.example/secret">more</a>',
    )
    web.pages[("inside.public.example", "/secret")] = (200, HTML, b"<p>SECRET</p>")

    _upload(served, MEMBER, "https://public.example/start", chunker="FixedSizeChunker")

    assert web.private() == []
    assert "Hello" in " ".join(served.stored)
    assert web.sent == [(PUBLIC_IP, "public.example", "/start")]


def test_a_members_sitemap_with_a_chunker_fetches_no_entries(
    served: Served, dns: Any, web: Web, bs4: None
) -> None:
    """With a chunker, agno sets its sitemap reader on the upload; a member's
    sitemap is still fetched once, as a file, and its entries are not. The
    file is chunked with the member's chunker."""
    web.pages[("public.example", "/sitemap.xml")] = (
        200,
        {"content-type": "application/xml"},
        b"<urlset><url><loc>https://www.public.example/secret</loc></url></urlset>",
    )
    web.pages[("www.public.example", "/secret")] = (200, HTML, b"<p>SECRET</p>")

    _upload(
        served,
        MEMBER,
        "https://public.example/sitemap.xml",
        chunker="FixedSizeChunker",
        chunk_size="20",
    )

    assert web.private() == []
    assert web.sent == [(PUBLIC_IP, "public.example", "/sitemap.xml")]
    assert "SECRET" not in " ".join(served.stored)
    assert len(served.stored) > 1
    assert all(len(chunk) <= 20 for chunk in served.stored)


@pytest.mark.parametrize(
    "reader_id",
    ["website", "sitemap", "llms_txt", "web_search", "firecrawl", "Website Reader"],
)
def test_a_member_cannot_name_a_reader_that_fetches_urls(
    served: Served, dns: Any, web: Web, reader_id: str
) -> None:
    response = served.client(MEMBER).post(
        "/knowledge/content",
        data={"url": "https://public.example/start", "reader_id": reader_id},
    )

    assert response.status_code == 400
    assert response.json()["error_id"] == "knowledge_url_refused"
    assert web.sent == []


def test_a_member_names_a_parser_for_a_url(served: Served, dns: Any, web: Web) -> None:
    web.pages[("public.example", "/notes")] = (200, {}, b"Plain notes")

    _upload(served, MEMBER, "https://public.example/notes", reader_id="text")

    assert "Plain notes" in " ".join(served.stored)
    assert web.sent == [(PUBLIC_IP, "public.example", "/notes")]


def test_a_members_file_url_is_still_read_without_bs4(
    served: Served, dns: Any, web: Web
) -> None:
    web.pages[("public.example", "/notes.txt")] = (200, {}, b"Plain notes")

    _upload(served, MEMBER, "https://public.example/notes.txt")

    assert "Plain notes" in " ".join(served.stored)
    assert web.sent == [(PUBLIC_IP, "public.example", "/notes.txt")]


def test_a_members_file_url_probes_no_internal_port(dns: dict[str, list[str]]) -> None:
    """A name that answers a public address to the guard's check, then
    127.0.0.1 to the fetch (DNS rebinding), on a port the member chose: the
    row's status reads the same whether that port is open or closed."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(0.05)
    port = listener.getsockname()[1]
    accepted: list[int] = []
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            accepted.append(1)
            with conn:
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\nnot tls")

    def probe() -> str | None:
        dns["rebind.example"] = [PUBLIC_IP, "127.0.0.1"]
        served = Served()
        content_id = _upload(served, MEMBER, f"https://rebind.example:{port}/x.pdf")
        return served.status_message(content_id)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        open_port = probe()
    finally:
        stop.set()
        thread.join()
        listener.close()
    closed_port = probe()

    assert open_port == closed_port
    assert open_port is not None and "standard port" in open_port
    assert accepted == []


@pytest.mark.parametrize(
    "rebound",
    [
        PRIVATE_IP,
        "64:ff9b::a00:8",  # NAT64, carrying 10.0.0.8
        "::10.0.0.8",  # IPv4-compatible
    ],
)
def test_a_members_url_is_fetched_only_from_a_public_address(
    served: Served, dns: dict[str, list[str]], web: Web, rebound: str
) -> None:
    """The fetch resolves the name again, and connects to that answer only
    when it is public: a rebinding name is refused, on the standard port too."""
    dns["rebind.example"] = [PUBLIC_IP, rebound]

    content_id = _upload(served, MEMBER, "https://rebind.example/x.txt")

    assert web.sent == []
    assert "private network addresses" in (served.status_message(content_id) or "")


@pytest.mark.parametrize(
    ("principal", "mode"), [(ADMIN, "token"), (SCHEDULER_PRINCIPAL, "none")]
)
def test_an_admins_page_is_still_crawled(
    served: Served,
    dns: Any,
    web: Web,
    bs4: None,
    monkeypatch: pytest.MonkeyPatch,
    principal: Principal,
    mode: str,
) -> None:
    """An admin, and under ``IXORA_AUTH=none`` the scheduler too (the local
    admin's schedule)."""
    monkeypatch.setenv("IXORA_AUTH", mode)
    config.reload()
    web.pages[("public.example", "/start")] = (
        200,
        HTML,
        b'<p>Hello</p><a href="https://public.example/more">more</a>',
    )
    web.pages[("public.example", "/more")] = (200, HTML, b"<p>More</p>")

    _upload(served, principal, "https://public.example/start")

    assert ("public.example", "public.example", "/more") in web.sent


def test_a_member_cannot_refresh_a_url_row(served: Served, dns: Any, web: Web) -> None:
    """agno refreshes a URL row by running the reader that built it again: a
    crawl, a sitemap or an llms.txt, which fetch further URLs."""
    content_id = _upload(served, MEMBER, "https://public.example/start")
    served.client(ADMIN).patch(
        f"/knowledge/content/{content_id}",
        data={"metadata": json.dumps({"_agno": {"reader_id": "website"}})},
    )
    web.sent.clear()

    refused = served.client(MEMBER).post(f"/knowledge/content/{content_id}/refresh")

    assert refused.status_code == 400
    assert refused.json()["error_id"] == "knowledge_url_refused"
    assert refused.json()["detail"].endswith("Only an admin can refresh it.")
    assert web.sent == []


async def _resolve_by_name(name: str, port: int) -> list[Any]:
    return []


async def _fetch_without_a_cap(url: str) -> Any:
    return None


@pytest.mark.parametrize(
    ("symbol", "replacement", "named"),
    [
        ("afetch_public_page", lambda url: None, "public_fetch.afetch_public_page"),
        ("afetch_public_page", _fetch_without_a_cap, "afetch_public_page(max_bytes)"),
        ("_resolve", None, "public_fetch._resolve"),
        ("_resolve", _resolve_by_name, "public_fetch._resolve(host, port)"),
    ],
)
def test_the_boot_stops_when_agno_moved_what_a_members_fetch_needs(
    monkeypatch: pytest.MonkeyPatch, symbol: str, replacement: Any, named: str
) -> None:
    """A moved (or no longer async) symbol, or one whose parameters changed."""
    from agno.knowledge.reader.utils import public_fetch

    monkeypatch.setattr(Knowledge, "_ixora_member_url_fetch", False)
    # Restored after the test, should _install() wrongly patch anyway.
    monkeypatch.setattr(Knowledge, "_aload_from_url", Knowledge._aload_from_url)
    if replacement is None:
        monkeypatch.delattr(public_fetch, symbol)
    else:
        monkeypatch.setattr(public_fetch, symbol, replacement)

    with pytest.raises(RuntimeError, match=re.escape(named)):
        guard_mod._install()


def _base(name: str, table: str) -> Any:
    """A knowledge base as agno's ``get_knowledge_instance`` reads it."""
    return SimpleNamespace(
        name=name,
        contents_db=SimpleNamespace(id="os-db", knowledge_table_name="knowledge"),
        vector_db=SimpleNamespace(table_name=table),
    )


@pytest.fixture
def two_bases() -> Callable[[Principal], tuple[TestClient, str, str]]:
    learned = _base("Learned Knowledge", guard_mod.LEARNED_TABLE)
    user = _base("User Documents", "user_knowledge")
    learned_id = _generate_knowledge_id(learned.name, "os-db", "knowledge")
    user_id = _generate_knowledge_id(user.name, "os-db", "knowledge")

    def _client(principal: Principal) -> tuple[TestClient, str, str]:
        app = FastAPI()
        app.state.knowledge = [learned, user]

        @app.get("/knowledge/content")
        def _list() -> dict[str, str]:
            return {"listed": "yes"}

        @app.post("/knowledge/search")
        def _search() -> dict[str, str]:
            return {"searched": "yes"}

        @app.get("/knowledge/{knowledge_id}/sources")
        def _sources(knowledge_id: str) -> dict[str, str]:
            return {"sources": knowledge_id}

        @app.get("/knowledge/config")
        def _config() -> dict[str, str]:
            return {"config": "yes"}

        app.add_middleware(KnowledgeUrlGuardMiddleware)
        app.add_middleware(_As, principal=principal)
        return TestClient(app), learned_id, user_id

    return _client


def test_a_member_cannot_read_the_learned_knowledge_base_through_agno(
    two_bases: Callable[[Principal], tuple[TestClient, str, str]],
) -> None:
    """It holds the learned knowledge of every namespace, isolated agents'
    included; a member reads learned knowledge through GET
    /learnings/knowledge, under its rules."""
    client, learned, user = two_bases(MEMBER)
    refused = [
        client.get("/knowledge/content", params={"knowledge_id": learned}),
        client.post("/knowledge/search", json={"query": "x", "knowledge_id": learned}),
        client.get(f"/knowledge/{learned}/sources"),
    ]
    for response in refused:
        assert (response.status_code, response.json()["error_id"]) == (
            403,
            "admin_required",
        )
    assert (
        client.get("/knowledge/content", params={"knowledge_id": user}).status_code
        == 200
    )
    assert (
        client.post("/knowledge/search", json={"knowledge_id": user}).status_code == 200
    )
    assert client.get("/knowledge/config").status_code == 200

    admin, learned, _ = two_bases(ADMIN)
    assert (
        admin.get("/knowledge/content", params={"knowledge_id": learned}).status_code
        == 200
    )
    assert admin.get(f"/knowledge/{learned}/sources").status_code == 200
