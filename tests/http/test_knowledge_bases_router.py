"""``/knowledge-bases`` routes: scopes, status codes, refusal bodies, and what
reaches the service (``knowledge.bases``, faked here). Each request
authenticates as in token mode (the ``callers`` fixture).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import knowledge.bases as bases
from auth.principals import Principal
from auth.scopes import route_policy
from knowledge.bases import (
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
from knowledge.router import knowledge_bases_router
from tests.http.conftest import Callers

NOW = datetime(2026, 12, 2, tzinfo=UTC)
DEVUSER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
OPSUSER = Principal(uuid4(), "opsuser", "member", False, credential_id=str(uuid4()))


def _base(**fields: Any) -> KnowledgeBase:
    values: dict[str, Any] = {
        "id": "sales-docs",
        "name": "Sales Docs",
        "description": "Product sheets",
        "embedder": "ollama:nomic-embed-text",
        "dimensions": 768,
        "table_name": "kb_0123456789ab",
        "builtin": False,
        "knowledge_id": "63e9cf5f-7722-1926-1944-df321b87893d",
        "created_by": "devuser",
        "created_at": NOW,
        "updated_at": NOW,
        "documents": 2,
        "agents": ["sales-helper"],
    }
    values.update(fields)
    return KnowledgeBase(**values)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """The service, faked: each call is recorded with its caller."""
    seen: list[tuple[Any, ...]] = []

    def create(principal: Principal, **kw: Any) -> KnowledgeBase:
        seen.append(("create", principal.name, kw))
        return _base(name=kw["name"], created_by=principal.name, agents=[])

    def update_base(principal: Principal, ref: str, **kw: Any) -> KnowledgeBase:
        seen.append(("update", principal.name, ref, kw))
        return _base(name=kw.get("name") or "Sales Docs")

    def set_embedder(
        principal: Principal, ref: str, model: str
    ) -> tuple[KnowledgeBase, int]:
        seen.append(("set_embedder", principal.name, ref, model))
        return _base(embedder=model), 7

    def remove(principal: Principal, ref: str) -> tuple[KnowledgeBase, list[str]]:
        seen.append(("remove", principal.name, ref))
        return _base(), ["sales-helper"]

    monkeypatch.setattr(bases, "list_bases", lambda: [_base(agents=[])])
    monkeypatch.setattr(bases, "get_base", lambda ref: _base())
    monkeypatch.setattr(bases, "create", create)
    monkeypatch.setattr(bases, "update_base", update_base)
    monkeypatch.setattr(bases, "set_embedder", set_embedder)
    monkeypatch.setattr(bases, "remove", remove)
    return seen


@pytest.fixture
def client_as(callers: Callers) -> Callable[[Principal | None], TestClient]:
    def _client(principal: Principal | None) -> TestClient:
        app = FastAPI()
        app.include_router(knowledge_bases_router)
        if principal is None:
            return TestClient(callers.app(app))
        return callers.client(app, principal)

    return _client


# --------------------------------------------------------------------------
# scopes
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "scope"),
    [
        ("GET", "/knowledge-bases", "knowledge:read"),
        ("GET", "/knowledge-bases/sales-docs", "knowledge:read"),
        ("POST", "/knowledge-bases", "knowledge:write"),
        ("PATCH", "/knowledge-bases/sales-docs", "knowledge:write"),
        ("POST", "/knowledge-bases/sales-docs/embedder", "knowledge:write"),
        ("DELETE", "/knowledge-bases/sales-docs", "knowledge:delete"),
    ],
)
def test_each_route_needs_its_knowledge_scope(
    method: str, path: str, scope: str
) -> None:
    assert route_policy(method, path).scopes == (scope,)


def test_without_a_credential_is_401(client_as, calls) -> None:
    assert client_as(None).get("/knowledge-bases").status_code == 401


# --------------------------------------------------------------------------
# members: any one creates, changes and removes
# --------------------------------------------------------------------------


def test_a_member_lists_and_reads(client_as, calls) -> None:
    client = client_as(OPSUSER)
    listed = client.get("/knowledge-bases")
    one = client.get("/knowledge-bases/sales-docs")

    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()] == ["sales-docs"]
    assert one.status_code == 200
    assert one.json()["agents"] == ["sales-helper"]
    assert one.json()["knowledge_id"] == "63e9cf5f-7722-1926-1944-df321b87893d"


def test_a_member_creates(client_as, calls) -> None:
    response = client_as(DEVUSER).post(
        "/knowledge-bases",
        json={"name": "Sales Docs", "embedder": "gpu-box:nomic-embed-text"},
    )

    assert response.status_code == 201
    assert response.json()["created_by"] == "devuser"
    assert calls == [
        (
            "create",
            "devuser",
            {
                "name": "Sales Docs",
                "description": None,
                "embedder": "gpu-box:nomic-embed-text",
            },
        )
    ]


def test_another_member_changes_and_removes(client_as, calls) -> None:
    client = client_as(OPSUSER)

    renamed = client.patch("/knowledge-bases/sales-docs", json={"name": "Sales"})
    embedded = client.post(
        "/knowledge-bases/sales-docs/embedder", json={"embedder": "local:nomic"}
    )
    removed = client.delete("/knowledge-bases/sales-docs")

    assert renamed.status_code == 200 and renamed.json()["name"] == "Sales"
    assert embedded.status_code == 200
    assert embedded.json()["reembedded"] == 7
    assert embedded.json()["embedder"] == "local:nomic"
    assert removed.json() == {
        "id": "sales-docs",
        "removed": True,
        "agents": ["sales-helper"],
    }
    assert [c[:3] for c in calls] == [
        ("update", "opsuser", "sales-docs"),
        ("set_embedder", "opsuser", "sales-docs"),
        ("remove", "opsuser", "sales-docs"),
    ]


# --------------------------------------------------------------------------
# validation and refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": "x" * (bases.MAX_NAME + 1)},
        {"name": "ok", "description": "d" * (bases.MAX_DESCRIPTION + 1)},
        {"name": "ok", "unknown": True},
    ],
)
def test_a_bad_create_body_is_422_before_the_service(client_as, calls, body) -> None:
    response = client_as(DEVUSER).post("/knowledge-bases", json=body)

    assert response.status_code == 422
    assert calls == []


@pytest.mark.parametrize(
    ("exc", "status", "error_id"),
    [
        (
            InvalidKnowledgeBase("name: must not be empty"),
            422,
            "invalid_knowledge_base",
        ),
        (InvalidEmbedder("must be provider:model"), 422, "invalid_embedder"),
        (EmbedderUnreachable("no answer"), 400, "embedder_unreachable"),
        (KnowledgeBaseNotFound("nope"), 404, "knowledge_base_not_found"),
        (KnowledgeBaseNameTaken("taken"), 409, "knowledge_base_name_taken"),
        (KnowledgeBaseLimit("too many"), 409, "knowledge_base_limit"),
        (
            KnowledgeBaseBuiltin("user-knowledge", "removed"),
            409,
            "knowledge_base_builtin",
        ),
        (KnowledgeBaseBusy("sales-docs"), 409, "knowledge_base_busy"),
    ],
)
def test_refusals_carry_their_status_and_id(
    client_as, monkeypatch: pytest.MonkeyPatch, exc, status, error_id
) -> None:
    def refuse(*a: Any, **k: Any) -> Any:
        raise exc

    monkeypatch.setattr(bases, "remove", refuse)
    response = client_as(DEVUSER).delete("/knowledge-bases/sales-docs")

    assert response.status_code == status
    assert response.json() == {"detail": str(exc), "error_id": error_id}
