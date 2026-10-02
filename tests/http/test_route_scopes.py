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
from uuid import uuid4

import pytest
from agno.db.in_memory import InMemoryDb
from agno.os.utils import flatten_routes
from agno.registry import Registry
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Mount, WebSocketRoute

import app.factory as factory
from app.cors import add_cors
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from app.packs import Deployment
from auth.caller import CallerMiddleware
from auth.principals import Principal
from auth.scopes import route_policy
from providers.service import ProviderResult
from runtime.guard import RunGuardMiddleware
from runtime.models import CatalogEntry, DefaultModel
from tests.http.conftest import Callers

_RESULT = ProviderResult(
    id=None,
    name="x",
    kind="openai-compatible",
    source="api",
    active=True,
    base_url=None,
    has_key=False,
    credential_version=None,
    added_by=None,
    created_at=None,
    updated_at=None,
    last_checked_at=None,
    served_models=None,
    warning=None,
)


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
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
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
        "GZipMiddleware",
    ]
    auth = next(m for m in app.user_middleware if m.cls.__name__ == "AuthMiddleware")
    assert auth.kwargs["authorization"] is True
    assert auth.kwargs["user_isolation"] is True
    assert auth.kwargs["admin_scope"] == "agent_os:admin"
    assert "/auth/login" in auth.kwargs["excluded_route_paths"]
    assert "/mcp/server-card" in auth.kwargs["excluded_route_paths"]


def test_token_mode_boots_without_an_agno_warning(
    build: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """AgentOS warns at construction about a deprecated spelling (such as
    ``authorization_config=``) or an unenforced isolation flag."""
    warnings: list[str] = []
    monkeypatch.setattr("agno.os.app.log_warning", warnings.append)

    build()

    assert warnings == []


def test_none_mode_installs_no_agno_auth(
    build: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    monkeypatch.setenv("OS_SECURITY_KEY", "ignored")

    names = [m.cls.__name__ for m in build().user_middleware]

    assert "AuthMiddleware" not in names
    # ``user_isolation`` without authorization would add this one, which
    # scopes data by a self-asserted ``user_id``.
    assert "NoAuthIdentityMiddleware" not in names
    assert "CallerMiddleware" in names


_ADMIN_ONLY = [
    ("GET", "/model-providers"),
    ("GET", "/model-providers/supported"),
    ("POST", "/model-providers"),
    ("PATCH", "/model-providers/vllm-lab"),
    ("POST", "/model-providers/vllm-lab/check"),
    ("DELETE", "/model-providers/vllm-lab"),
    ("POST", "/models"),
    ("DELETE", "/models/vllm-lab:llama"),
    ("PUT", "/models/default"),
    ("DELETE", "/models/default"),
]


@pytest.mark.parametrize(("method", "path"), _ADMIN_ONLY)
def test_providers_and_catalog_writes_need_config_write(method: str, path: str) -> None:
    policy = route_policy(method, path)

    assert (policy.kind, policy.scopes) == ("ixora", ("config:write",))
    assert route_policy("GET", "/models").scopes == ("config:read",)
    assert route_policy("GET", "/models/default").scopes == ("config:read",)


@pytest.mark.parametrize(("method", "path"), _ADMIN_ONLY)
def test_a_member_is_refused_and_an_admin_allowed(
    callers: Callers, monkeypatch: pytest.MonkeyPatch, method: str, path: str
) -> None:
    import app.models_router as models_router
    import providers.router as providers_router

    handled: list[str] = []
    service = SimpleNamespace(
        list=lambda: handled.append("list") or [],
        add=lambda *a, **k: handled.append("add") or _RESULT,
        update=lambda *a, **k: handled.append("update") or _RESULT,
        check=lambda *a, **k: handled.append("check") or _RESULT,
        remove=lambda *a, **k: handled.append("remove"),
    )
    catalog = SimpleNamespace(
        add=lambda *a: handled.append("add") or (CatalogEntry("x:y", "api"), "created"),
        remove=lambda *a: handled.append("remove"),
        set_default=lambda *a: handled.append("set_default") or "x:y",
        clear_default=lambda *a: handled.append("clear_default"),
    )
    monkeypatch.setattr(providers_router, "get_providers_service", lambda: service)
    monkeypatch.setattr(
        providers_router,
        "supported_providers",
        lambda: handled.append("supported") or [],
    )
    monkeypatch.setattr(models_router, "get_model_catalog", lambda: catalog)
    monkeypatch.setattr(models_router, "provider_source", lambda prefix: None)
    monkeypatch.setattr(
        models_router, "default_model", lambda fresh: DefaultModel("x:y", "api")
    )
    app = FastAPI()
    app.include_router(providers_router.providers_router)
    install_models_routes(app, SimpleNamespace(teams=[]))  # type: ignore[arg-type]
    body = {"model": "vllm-lab:llama"} if path.startswith("/models") else {"name": "x"}
    if method == "PATCH":
        body = {"api_key": "k"}
    kwargs = {"json": body} if method in ("POST", "PATCH", "PUT") else {}
    member = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
    admin = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))

    client = TestClient(callers.app(app))

    refused = client.request(method, path, headers=callers.headers(member), **kwargs)
    assert refused.status_code == 403
    assert handled == []

    allowed = client.request(method, path, headers=callers.headers(admin), **kwargs)
    assert allowed.status_code in (200, 201, 204)
    assert len(handled) == 1
