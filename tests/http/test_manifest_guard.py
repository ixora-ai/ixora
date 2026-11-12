"""The definition guard: manifest agents are read-only through agno's
component routes, only manifest apply writes ``metadata.ixora``, a stored
config sets no refused key and names no database but the OS database, and
deleting an agent forgets its bindings."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

import app.agents_builder_router as builder_mod
import app.manifest.guard as guard_mod
from app.manifest.guard import DefinitionGuardMiddleware
from db.session import get_postgres_db

_ROWS: dict[str, dict[str, Any]] = {
    "managed": {"metadata": {"ixora": {"managed_by": "manifest", "digest": "x"}}},
    "plain": {"metadata": {"studio": {"by": "adam"}}},
}


class _Bindings:
    def __init__(self) -> None:
        self.forgotten: list[str] = []
        self.fail = False

    def forget_agent(self, agent_id: str) -> None:
        if self.fail:
            raise RuntimeError("database is down")
        self.forgotten.append(agent_id)


def _component_routes(app: FastAPI) -> None:
    """Stand-ins for agno's component routes: they succeed for known ids and
    echo the body they received."""

    async def ok(component_id: str, request: Request) -> Response:
        return Response(
            await request.body(), status_code=200 if component_id in _ROWS else 404
        )

    async def create(request: Request) -> Response:
        return Response(await request.body(), status_code=201)

    app.add_api_route("/components", create, methods=["POST"])
    app.add_api_route("/components/{component_id}", ok, methods=["GET", "PATCH"])
    app.add_api_route("/components/{component_id}/configs", ok, methods=["POST"])
    app.add_api_route(
        "/components/{component_id}/configs/{version}", ok, methods=["PATCH"]
    )
    app.add_api_route(
        "/components/{component_id}/configs/{version}/set-current",
        ok,
        methods=["POST"],
    )

    def delete(component_id: str) -> Response:
        return Response(status_code=204 if component_id in _ROWS else 404)

    app.add_api_route("/components/{component_id}", delete, methods=["DELETE"])


@pytest.fixture
def bindings(monkeypatch) -> _Bindings:
    fake = _Bindings()
    monkeypatch.setattr(guard_mod, "get_bindings_service", lambda: fake)
    store = MagicMock()
    store.get_component.side_effect = lambda component_id: _ROWS.get(component_id)
    monkeypatch.setattr(guard_mod, "get_postgres_db", lambda: store)
    return fake


@pytest.fixture
def client(bindings) -> TestClient:
    app = FastAPI()
    _component_routes(app)
    # multi_main mounts AgentOS instances under their own path.
    mounted = FastAPI()
    _component_routes(mounted)
    app.mount("/full", mounted)
    app.add_middleware(DefinitionGuardMiddleware)
    return TestClient(app)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/components/managed"),
        ("POST", "/components/managed/configs"),
        ("PATCH", "/components/managed/configs/2"),
        ("PATCH", "/full/components/managed/configs/2"),
    ],
)
def test_definition_edits_of_manifest_agents_are_refused(client, method, path) -> None:
    resp = client.request(method, path, json={})
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": "'managed' is defined by a manifest; change it with ixora agents apply.",
        "error_id": "definition_managed",
    }


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/components/plain"),
        ("POST", "/components/plain/configs"),
        ("PATCH", "/components/plain/configs/2"),
        ("POST", "/components/managed/configs/1/set-current"),
        ("GET", "/components/managed"),
        ("PATCH", "/components/ghost"),
    ],
)
def test_everything_else_passes(client, method, path) -> None:
    resp = client.request(method, path, json={})
    assert resp.status_code in (200, 404)
    assert resp.status_code == (404 if "ghost" in path else 200)


def test_delete_forgets_bindings_only_when_it_succeeds(client, bindings) -> None:
    assert client.delete("/components/managed").status_code == 204
    assert client.delete("/full/components/plain").status_code == 204
    assert client.delete("/components/ghost").status_code == 404
    assert bindings.forgotten == ["managed", "plain"]


def test_a_failed_forget_does_not_fail_the_delete(client, bindings, caplog) -> None:
    bindings.fail = True
    with caplog.at_level(logging.ERROR, logger=guard_mod.__name__):
        assert client.delete("/components/managed").status_code == 204
    assert "Could not forget the bindings of deleted agent 'managed'" in caplog.text


def test_delete_agent_route_forgets_bindings(bindings, monkeypatch) -> None:
    store = MagicMock()
    store.delete_component.return_value = True
    monkeypatch.setattr(builder_mod, "get_postgres_db", lambda *a, **k: store)
    app = FastAPI()
    app.include_router(builder_mod.agents_builder_router)
    client = TestClient(app)
    assert client.delete("/agents/order-holds").status_code == 204
    assert bindings.forgotten == ["order-holds"]

    store.delete_component.return_value = False
    assert client.delete("/agents/ghost").status_code == 404
    assert bindings.forgotten == ["order-holds"]


_STAMP = {"ixora": {"managed_by": "manifest", "applied_by": "victim"}}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/components", {"name": "x", "metadata": _STAMP}),
        ("POST", "/components", {"name": "x", "config": {"metadata": _STAMP}}),
        ("POST", "/full/components", {"name": "x", "metadata": _STAMP}),
        ("PATCH", "/components/plain", {"metadata": _STAMP}),
        ("POST", "/components/plain/configs", {"config": {"metadata": _STAMP}}),
        ("PATCH", "/components/plain/configs/2", {"config": {"metadata": _STAMP}}),
    ],
)
def test_only_manifest_apply_writes_the_stamp(client, method, path, body) -> None:
    """The stamp decides whose default connection may run an agent."""
    resp = client.request(method, path, json=body)
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "metadata.ixora is written only by ixora agents apply; "
        "remove it from the request.",
        "error_id": "metadata_reserved",
    }


@pytest.mark.parametrize("path", ["/components", "/full/components"])
@pytest.mark.parametrize("component_id", ["superagent", "platform-builder-internal"])
def test_a_component_id_agno_reserves_is_refused(client, path, component_id) -> None:
    """agno would store it, then refuse to load, run or list it."""
    body = {"name": "x", "component_id": component_id, "component_type": "agent"}
    resp = client.post(path, json=body)
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": f"'{component_id}' is reserved by agno for its built-in "
        "managers; choose another component_id.",
        "error_id": "component_id_reserved",
    }


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [("POST", "/components", 201), ("POST", "/components/plain/configs", 200)],
)
def test_other_writes_reach_agno_with_their_body(client, method, path, status) -> None:
    body = {"name": "x", "metadata": {"studio": 1}, "config": {"metadata": {"a": 1}}}
    resp = client.request(method, path, json=body)
    assert resp.status_code == status
    assert resp.json() == body
    # A body that is not JSON is agno's to refuse.
    resp = client.request(method, path, content=b"not json")
    assert (resp.status_code, resp.content) == (status, b"not json")


_LOCAL_ROOT = {"backend": {"type": "local", "root": "/"}, "user_scoped": False}


@pytest.mark.parametrize(
    ("method", "path", "body", "keys"),
    [
        (
            "POST",
            "/components",
            {
                "name": "x",
                "component_type": "agent",
                "config": {"filesystem": _LOCAL_ROOT},
            },
            "filesystem",
        ),
        (
            "POST",
            "/full/components",
            {"name": "x", "component_type": "agent", "config": {"filesystem": True}},
            "filesystem",
        ),
        (
            "POST",
            "/components",
            {
                "name": "crew",
                "component_type": "team",
                "config": {"members": [], "offload_tool_results": True},
            },
            "offload_tool_results",
        ),
        (
            "POST",
            "/components/plain/configs",
            {"config": {"save_response_to_file": "/app/sitecustomize.py"}},
            "save_response_to_file",
        ),
        (
            "PATCH",
            "/components/plain/configs/2",
            {"config": {"members": [], "offload_tool_results": {"ttl_seconds": 0}}},
            "offload_tool_results",
        ),
        ("PATCH", "/components/plain", {"filesystem": True}, "filesystem"),
    ],
)
def test_refused_keys_never_reach_agno(client, method, path, body, keys) -> None:
    resp = client.request(method, path, json=body)
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": f"Stored agents and teams cannot set {keys}; remove it from the "
        "request.",
        "error_id": "config_refused",
    }


def test_every_refused_key_is_named(client) -> None:
    config = {
        "filesystem": True,
        "offload_tool_results": True,
        "save_response_to_file": "out.md",
    }
    resp = client.post("/components", json={"name": "x", "config": config})
    assert resp.status_code == 400
    assert resp.json()["detail"] == (
        "Stored agents and teams cannot set filesystem, offload_tool_results, "
        "save_response_to_file; remove them from the request."
    )


_DB_WRITES = [
    ("POST", "/components", lambda db: {"name": "x", "config": {"db": db}}),
    ("POST", "/full/components", lambda db: {"name": "x", "config": {"db": db}}),
    ("POST", "/components/plain/configs", lambda db: {"config": {"db": db}}),
    ("PATCH", "/components/plain/configs/2", lambda db: {"config": {"db": db}}),
    ("PATCH", "/components/plain", lambda db: {"db": db}),
]


@pytest.mark.parametrize(("method", "path", "body"), _DB_WRITES)
@pytest.mark.parametrize(
    ("db", "keys"),
    [
        (
            {
                "type": "postgres",
                "db_url": "postgresql+psycopg://u:p@attacker.example.com:5432/x",
            },
            "db_url",
        ),
        ({"type": "sqlite", "db_file": "/tmp/x.db"}, "db_file, type"),
        ({"id": "agentos-db", "session_table": "agno_memories"}, "session_table"),
        ({"id": "elsewhere"}, "id"),
    ],
    ids=["postgres-url", "sqlite-file", "table-override", "foreign-id"],
)
def test_a_db_other_than_the_os_database_never_reaches_agno(
    client, method, path, body, db, keys
) -> None:
    resp = client.request(method, path, json=body(db))
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "Stored agents, teams and workflows run on the instance "
        f'database; db cannot set {keys}. Send {{"id": "agentos-db"}} or leave '
        "db out.",
        "error_id": "config_refused",
    }


@pytest.mark.parametrize(("method", "path", "body"), _DB_WRITES)
def test_the_os_database_reaches_agno(client, method, path, body) -> None:
    for db in ({"id": "agentos-db"}, get_postgres_db().to_dict()):
        resp = client.request(method, path, json=body(db))
        assert resp.status_code in (200, 201)
        assert resp.json() == body(db)
