"""The definition guard: manifest agents are read-only through agno's
component routes, and deleting an agent forgets its bindings."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

import app.agents_builder_router as builder_mod
import app.manifest.guard as guard_mod
from app.manifest.guard import DefinitionGuardMiddleware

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
    """Stand-ins for agno's component routes: they succeed for known ids."""

    def ok(component_id: str) -> Response:
        return Response(status_code=200 if component_id in _ROWS else 404)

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
