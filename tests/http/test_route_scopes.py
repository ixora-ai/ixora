"""Every route of a real AgentOS app has an access policy.

The app is built by ``app.factory.create_agent_os`` exactly as ``app.main``
builds it (and as ``app.multi_main`` builds each mounted instance), with no
components and an in-memory database: routes do not depend on either. Each
(method, path) must be public, in ixora's scope map, in agno's default map, or
an any-caller route (:func:`auth.scopes.route_policy`). A new route with none
of these fails here; until it gets one, it is admin-only at runtime.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from agno.db.in_memory import InMemoryDb
from agno.os.utils import flatten_routes
from agno.registry import Registry
from fastapi import FastAPI
from starlette.routing import Mount, WebSocketRoute

import app.factory as factory
from app.cors import add_cors
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from app.packs import Deployment
from auth.caller import CallerMiddleware
from auth.scopes import route_policy
from runtime.guard import RunGuardMiddleware


@pytest.fixture
def build(
    signing_keys: None, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., FastAPI]:
    empty = Deployment([], [], [], [], {}, [])
    monkeypatch.setattr(factory, "load_deployment", lambda path: empty)
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "create_registry", Registry)
    monkeypatch.setattr(factory, "get_postgres_db", InMemoryDb)

    def _build(**kwargs: object) -> FastAPI:
        base = factory.ixora_base_app()
        base.add_middleware(RunGuardMiddleware)
        base.add_middleware(DefinitionGuardMiddleware)
        base.add_middleware(CallerMiddleware)
        add_cors(base, ["http://localhost:13000"])
        agent_os, _ = factory.create_agent_os(
            name="routes", deployment_config_path=None, base_app=base, **kwargs
        )
        app = agent_os.get_app()
        install_models_routes(app, agent_os)
        return app

    return _build


def _http_routes(app: FastAPI) -> list[tuple[str, str]]:
    routes = []
    for route in flatten_routes(app.routes):
        if isinstance(route, WebSocketRoute | Mount):
            continue  # WebSockets authenticate in-band; the MCP mount is below
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        routes += [(method, path) for method in sorted(route.methods or ())]
    return routes


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param(
            {"scheduler": True, "scheduler_base_url": "http://127.0.0.1:8000"},
            id="app.main",
        ),
        pytest.param({"scheduler": False}, id="app.multi_main instance"),
    ],
)
def test_every_route_has_a_policy(
    build: Callable[..., FastAPI], kwargs: dict[str, object]
) -> None:
    routes = _http_routes(build(**kwargs))

    unmapped = [f"{m} {p}" for m, p in routes if route_policy(m, p).kind == "unmapped"]

    assert len(routes) > 150  # the walk saw agno's routes, not just ixora's
    assert unmapped == []
    assert route_policy("POST", "/mcp").kind == "any_caller"


def test_token_mode_wires_agnos_auth_outside_ixoras(
    build: Callable[..., FastAPI],
) -> None:
    app = build()

    assert [m.cls.__name__ for m in app.user_middleware] == [
        "MCPRoutingMiddleware",
        "TrailingSlashMiddleware",
        "AuthMiddleware",
        "CORSMiddleware",
        "CallerMiddleware",
        "DefinitionGuardMiddleware",
        "RunGuardMiddleware",
    ]
    auth = next(m for m in app.user_middleware if m.cls.__name__ == "AuthMiddleware")
    assert auth.kwargs["authorization"] is True
    assert auth.kwargs["user_isolation"] is True
    assert auth.kwargs["admin_scope"] == "agent_os:admin"
    assert "/auth/login" in auth.kwargs["excluded_route_paths"]
    assert "/mcp/server-card" in auth.kwargs["excluded_route_paths"]


def test_none_mode_installs_no_agno_auth(
    build: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    monkeypatch.setenv("OS_SECURITY_KEY", "ignored")

    names = [m.cls.__name__ for m in build().user_middleware]

    assert "AuthMiddleware" not in names
    assert "CallerMiddleware" in names
