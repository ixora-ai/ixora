"""Members' knowledge URL ingestion reaches only public https URLs
(``knowledge.guard``)."""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, Form, Request
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from auth.principals import Principal
import knowledge.guard as guard_mod
from knowledge.guard import KnowledgeUrlGuardMiddleware

MEMBER = Principal(uuid4(), "bob", "member", False)
ADMIN = Principal(uuid4(), "root", "admin", True)
PUBLIC = "https://93.184.215.14/guide.html"  # an address literal: no DNS


class _As:
    """Sets the principal the caller middleware would have resolved."""

    def __init__(self, app: ASGIApp, principal: Principal) -> None:
        self.app = app
        self.principal = principal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(
                principal=self.principal, user_id=self.principal.name
            )
        await self.app(scope, receive, send)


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


def test_refresh_checks_the_stored_url(
    client_as: Callable[[Principal], TestClient], knowledge: FakeKnowledge
) -> None:
    knowledge.rows["public"] = ("bob", PUBLIC)
    knowledge.rows["private"] = ("bob", "https://10.0.0.8/")
    member = client_as(MEMBER)

    assert member.post("/knowledge/content/public/refresh").status_code == 200
    refused = member.post("/knowledge/content/private/refresh")
    assert refused.json()["error_id"] == "knowledge_url_refused"
    # Another user's row, and an unknown one: agno answers (404).
    knowledge.rows["theirs"] = ("carol", "https://10.0.0.8/")
    assert member.post("/knowledge/content/theirs/refresh").status_code == 200
    assert (
        client_as(ADMIN).post("/knowledge/content/private/refresh").status_code == 200
    )
