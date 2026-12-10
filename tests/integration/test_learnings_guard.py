"""agno's /learnings routes follow ixora's namespace rules for a member
(``learning.guard``), on the test database's agno_learnings table."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from starlette.types import ASGIApp, Receive, Scope, Send

import learning.router as learning_router
from auth.principals import Principal
from learning.guard import LearningsGuardMiddleware

MEMBER = Principal(uuid4(), "bob", "member", False)
ADMIN = Principal(uuid4(), "root", "admin", True)
# The agents bob may run, and their learning modes.
MODES = {"reader": "own", "audit-bot": "isolated", "teller": "own"}
SCOPES = ["agents:reader:run", "agents:audit-bot:run"]


class _As:
    def __init__(self, app: ASGIApp, principal: Principal, isolated: bool) -> None:
        self.app = app
        self.principal = principal
        self.isolated = isolated

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {}).update(
                principal=self.principal,
                user_id=self.principal.name,
                user_isolation_enabled=self.isolated,
                scopes=SCOPES,
            )
        await self.app(scope, receive, send)


@pytest.fixture
def rows(bound_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from db.session import get_postgres_db

    def mode(agent_id: str) -> str | None:
        if agent_id not in MODES:
            raise LookupError(agent_id)
        return MODES[agent_id]

    monkeypatch.setattr(learning_router, "_agent_mode", mode)
    db = get_postgres_db()
    with bound_engine.begin() as conn:
        if conn.execute(text("SELECT to_regclass('ai.agno_learnings')")).scalar():
            conn.execute(text("DELETE FROM ai.agno_learnings"))
    for learning_id, namespace, user in [
        ("e_shared", "shared", None),
        ("e_reader", "agent:reader", None),
        ("e_audit", "agent:audit-bot", None),
        ("e_teller", "agent:teller", None),
        ("e_bob_shared", "shared", "bob"),
        ("e_bob_global", "global", "bob"),
        ("e_alice", "global", "alice"),
        ("e_carol_shared", "shared", "carol"),
    ]:
        db.upsert_learning(
            id=learning_id,
            learning_type="entity_memory",
            content={"facts": [learning_id]},
            user_id=user,
            namespace=namespace,
            entity_id=learning_id,
            entity_type="project",
        )


def _client(principal: Principal, isolated: bool | None = None) -> TestClient:
    app = FastAPI()

    @app.api_route("/learnings", methods=["GET", "POST"])
    @app.api_route("/learnings/{learning_id}", methods=["GET", "PATCH", "DELETE"])
    @app.api_route("/learnings/users/{user_id}", methods=["DELETE"])
    def _agno(request: Request) -> dict[str, Any]:
        return {"agno": request.url.path}

    app.add_middleware(LearningsGuardMiddleware)
    app.add_middleware(
        _As,
        principal=principal,
        isolated=not principal.is_admin if isolated is None else isolated,
    )
    return TestClient(app)


def test_a_member_lists_only_the_namespaces_they_may_read(rows: None) -> None:
    page = _client(MEMBER).get("/learnings", params={"limit": 2}).json()
    assert page["meta"]["total_count"] == 4
    assert page["meta"]["total_pages"] == 2
    every = _client(MEMBER).get("/learnings").json()["data"]
    assert {r["learning_id"] for r in every} == {
        "e_shared",
        "e_reader",
        "e_bob_shared",
        "e_bob_global",
    }
    only = _client(MEMBER).get("/learnings", params={"entity_id": "e_reader"}).json()
    assert [r["learning_id"] for r in only["data"]] == ["e_reader"]


@pytest.mark.parametrize("namespace", ["agent:audit-bot", "agent:teller"])
def test_a_member_cannot_name_an_agent_namespace_they_may_not_list(
    rows: None, namespace: str
) -> None:
    response = _client(MEMBER).get("/learnings", params={"namespace": namespace})
    assert (response.status_code, response.json()["error_id"]) == (
        404,
        "learning_not_found",
    )
    allowed = _client(MEMBER).get("/learnings", params={"namespace": "agent:reader"})
    assert allowed.json() == {"agno": "/learnings"}


def test_a_member_cannot_read_or_change_a_hidden_row(rows: None) -> None:
    client = _client(MEMBER)
    for method in ("GET", "PATCH", "DELETE"):
        response = client.request(method, "/learnings/e_audit", json={})
        assert response.status_code == 404, method
    assert client.get("/learnings/e_reader").json() == {"agno": "/learnings/e_reader"}


@pytest.mark.parametrize("learning_id", ["e_bob_shared", "e_reader"])
def test_a_member_cannot_change_a_row_in_the_base_or_an_agent_namespace(
    rows: None, learning_id: str
) -> None:
    client = _client(MEMBER)
    for method in ("PATCH", "DELETE"):
        response = client.request(method, f"/learnings/{learning_id}", json={})
        assert (response.status_code, response.json()["error_id"]) == (
            403,
            "admin_required",
        )
    own = client.patch("/learnings/e_bob_global", json={})
    assert own.json() == {"agno": "/learnings/e_bob_global"}


@pytest.mark.parametrize("namespace", ["shared", "agent:reader", "agent:audit-bot"])
def test_a_member_cannot_write_into_the_base_or_an_agent_namespace(
    rows: None, namespace: str
) -> None:
    body = {"learning_type": "entity_memory", "namespace": namespace, "content": {}}
    response = _client(MEMBER).post("/learnings", json=body)
    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "admin_required",
    )
    body["namespace"] = "global"
    assert _client(MEMBER).post("/learnings", json=body).status_code == 200


def test_a_member_cannot_delete_their_rows_in_the_base_through_the_user_route(
    rows: None,
) -> None:
    """agno's DELETE /learnings/users/{id} deletes the user's rows in every
    namespace: refused while bob owns one in ``shared``."""
    client = _client(MEMBER)
    response = client.delete("/learnings/users/bob")
    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "admin_required",
    )
    # Only rows of another type: nothing in the base would go.
    other = client.delete(
        "/learnings/users/bob", params={"learning_type": "user_profile"}
    )
    assert other.json() == {"agno": "/learnings/users/bob"}
    # Another user's id is agno's to refuse, whatever that user owns.
    assert client.delete("/learnings/users/carol").json() == {
        "agno": "/learnings/users/carol"
    }
    # Unscoped, alice owns rows only in her own namespace.
    unscoped = _client(MEMBER, isolated=False)
    assert unscoped.delete("/learnings/users/alice").json() == {
        "agno": "/learnings/users/alice"
    }
    assert unscoped.delete("/learnings/users/bob").status_code == 403
    admin = _client(ADMIN).delete("/learnings/users/bob")
    assert admin.json() == {"agno": "/learnings/users/bob"}


def test_an_admin_reaches_agno(rows: None) -> None:
    client = _client(ADMIN)
    assert client.get("/learnings").json() == {"agno": "/learnings"}
    assert client.delete("/learnings/e_audit").json() == {"agno": "/learnings/e_audit"}
    body = {"learning_type": "entity_memory", "namespace": "shared", "content": {}}
    assert client.post("/learnings", json=body).status_code == 200


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "x"},
        {"limit": 0},
        {"limit": 1001},
        {"limit": ""},
        {"limit": "1e1"},
        {"page": "0"},
        {"page": "1.5"},
        {"sort_order": "up"},
        {"sort_order": "DESC"},
    ],
)
def test_paging_that_does_not_parse_is_refused_not_passed_to_agno(
    rows: None, params: dict[str, Any]
) -> None:
    response = _client(MEMBER).get("/learnings", params=params)
    assert (response.status_code, response.json()["error_id"]) == (
        422,
        "invalid_request",
    )


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "5.0"},
        {"page": "1.0"},
        {"limit": " 5"},
        {"limit": "+5", "page": "01"},
    ],
)
def test_paging_agno_parses_gets_the_filtered_page(
    rows: None, params: dict[str, Any]
) -> None:
    """agno parses ``5.0`` as 5: the guard answers such a list itself, so
    the hidden agent namespaces stay out."""
    page = _client(MEMBER).get("/learnings", params=params).json()
    assert "agno" not in page
    assert {r["learning_id"] for r in page["data"]} == {
        "e_shared",
        "e_reader",
        "e_bob_shared",
        "e_bob_global",
    }


def test_a_list_agno_does_not_scope_is_agnos(rows: None) -> None:
    """A caller agno does not scope to their own rows reaches agno: the
    guard never answers with every user's rows."""
    unscoped = _client(MEMBER, isolated=False)
    assert unscoped.get("/learnings").json() == {"agno": "/learnings"}
