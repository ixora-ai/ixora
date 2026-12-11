"""Every route of a real AgentOS app has an access policy.

The app is built by ``app.factory.create_agent_os`` exactly as ``app.main``
builds it, with no components and an in-memory database: routes do not depend on either. Each
(method, path) must be public, in ixora's scope map, in agno's default map, or
an any-caller route (:func:`auth.scopes.route_policy`). A new route with none
of these fails here; until it gets one, it is admin-only at runtime. The one
exception is a write to agno's ``/authz`` role API: the caller middleware
refuses every one, for every caller.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os.middleware.jwt import AuthMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Mount, WebSocketRoute

import config
from app.models_router import install_models_routes
from auth.caller import _authz_write
from auth.principals import Principal
from auth.scopes import Policy, route_policy
from providers.service import ProviderResult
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


def _served(routes: list[Any], prefix: str = "") -> list[tuple[Any, str]]:
    """Each route with the path the app serves it at. agno's
    ``flatten_routes`` drops the prefix of a router that agno includes into a
    router with a prefix of its own (the Company attention routes, served
    under ``/company``); FastAPI keeps that prefix on the include."""
    served = []
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            served += _served(included.routes, prefix + route.include_context.prefix)
        else:
            served.append((route, prefix + getattr(route, "path", "")))
    return served


def _http_routes(app: FastAPI) -> list[tuple[str, str]]:
    routes = []
    for route, path in _served(app.routes):
        if isinstance(route, WebSocketRoute | Mount):
            continue  # WebSockets authenticate in-band; the MCP mount is below
        path = re.sub(r"\{[^}]+\}", "x", path)
        routes += [(method, path) for method in sorted(route.methods or ())]
    return routes


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param(
            {
                "scheduler": True,
                "scheduler_base_url": "http://127.0.0.1:8000",
                "company": True,
                "durable_queue": True,
            },
            id="app.main",
        ),
        pytest.param(
            {"scheduler": True, "scheduler_base_url": "http://127.0.0.1:8000"},
            id="app.main without Company or the queue",
        ),
        pytest.param(
            {"scheduler": False},
            id="app.main without the scheduler, Company or the queue",
        ),
    ],
)
def test_every_route_has_a_policy(
    build: Callable[..., FastAPI], kwargs: dict[str, object]
) -> None:
    routes = _http_routes(build(**kwargs))

    unmapped = [
        f"{m} {p}"
        for m, p in routes
        if route_policy(m, p).kind == "unmapped" and not _authz_write(m, p)
    ]

    assert len(routes) > 150  # the walk saw agno's routes, not just ixora's
    assert unmapped == []
    # agno's role API is mounted: reads are admin-only, writes refused.
    assert ("GET", "/authz/roles") in routes
    assert route_policy("GET", "/authz/roles").scopes == ("agent_os:admin",)
    assert any(_authz_write(m, p) for m, p in routes)
    assert route_policy("POST", "/mcp").kind == "any_caller"


def test_company_and_queue_routes_have_their_own_policies(
    build: Callable[..., FastAPI],
) -> None:
    """With Company and the durable queue on, every /company route is in
    agno's map (agno's gate checks it, and the caller middleware checks a
    schedule owner's scopes against it), except the attention items and
    counts, which agno's map leaves out and ixora's asks ``tasks:read`` for.
    The /queue operator routes are admin-only. Ixora Assistant adds no route:
    it is served under /teams."""
    app = build(
        scheduler=True,
        scheduler_base_url="http://127.0.0.1:8000",
        company=True,
        durable_queue=True,
    )
    routes = _http_routes(app)
    company = [(m, p) for m, p in routes if p.startswith("/company")]
    queue = [(m, p) for m, p in routes if p.startswith("/queue")]

    attention = {
        ("GET", "/company/attention/counts"),
        ("GET", "/company/attention/items"),
    }

    assert len(company) >= 50
    assert attention <= set(company)
    assert {route_policy(m, p).kind for m, p in company if (m, p) not in attention} == {
        "agno"
    }
    assert {route_policy(m, p) for m, p in attention} == {
        Policy("ixora", ("tasks:read",))
    }
    assert route_policy("GET", "/company/attention").scopes == ("tasks:read",)
    assert route_policy("POST", "/company/tasks/x/runs").scopes == (
        "tasks:write",
        "wiki:read",
    )
    assert route_policy("DELETE", "/company/routines/x").scopes == ("agent_os:admin",)
    assert ("GET", "/queue/jobs") in queue
    assert {route_policy(m, p).scopes for m, p in queue} == {("agent_os:admin",)}
    assert not any(p.startswith("/manager") for _, p in routes)
    # agno's gate reads the same /company entries.
    assert app.state.scope_mappings["POST /company/goals"] == ["goals:write"]


def test_the_routes_served_without_sign_in(build: Callable[..., FastAPI]) -> None:
    """The whole set, with everything on: an agno bump that serves a new
    route without a credential fails here. ``/filesystem`` asks
    ``agents:read``, its 3.3 ``namespaces`` route included."""
    routes = _http_routes(
        build(
            scheduler=True,
            scheduler_base_url="http://127.0.0.1:8000",
            company=True,
            durable_queue=True,
        )
    )

    public = {p for m, p in routes if route_policy(m, p).kind == "public"}
    assert public == {
        "/",
        "/health",
        "/info",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
        "/auth/login",
        "/auth/logout",
        "/auth/token",
    }
    filesystem = {p for _, p in routes if p.startswith("/filesystem")}
    assert "/filesystem/namespaces" in filesystem
    assert {route_policy("GET", p) for p in filesystem} == {
        Policy("ixora", ("agents:read",))
    }


def test_token_mode_wires_agnos_auth_outside_ixoras(
    build: Callable[..., FastAPI],
) -> None:
    app = build()

    assert [m.cls.__name__ for m in app.user_middleware] == [
        "CORSMiddleware",
        "MCPRoutingMiddleware",
        "TrailingSlashMiddleware",
        "RunAuthorizationMiddleware",
        "_AppAuthMiddleware",
        "CallerMiddleware",
        "DefinitionGuardMiddleware",
        "RunGuardMiddleware",
        "ContinueClaimMiddleware",
        "GZipMiddleware",
    ]
    auth = next(
        m for m in app.user_middleware if m.cls.__name__ == "_AppAuthMiddleware"
    )
    assert auth.kwargs["authorization"] is True
    assert auth.kwargs["user_isolation"] is True
    assert auth.kwargs["admin_scope"] == "agent_os:admin"
    assert "/auth/login" in auth.kwargs["excluded_route_paths"]
    assert "/mcp/server-card" in auth.kwargs["excluded_route_paths"]
    # agno's gate asks no scope on /filesystem: the caller middleware refuses
    # every caller there alike. agno's middleware reads its map from app state.
    assert app.state.scope_mappings["GET /filesystem/*"] == []
    assert app.state.scope_mappings["GET /agents"] == ["agents:read"]


def test_the_a2a_routes_reach_agnos_in_route_check(
    build: Callable[..., FastAPI],
) -> None:
    """With the A2A interface on, agno maps no scope on its routes and
    authorizes each A2A method inside the route; the caller middleware lets
    any caller through to it."""
    app = build(agents=[Agent(id="a", name="a")], a2a_interface=True)

    a2a = [(m, p) for m, p in _http_routes(app) if p.startswith("/a2a/")]
    assert ("POST", "/a2a/agents/a") in a2a
    assert all(route_policy(m, p).kind == "any_caller" for m, p in a2a)
    assert not any(
        route.startswith(("POST /a2a", "GET /a2a"))
        for route in app.state.scope_mappings
    )
    assert app.state.scope_mappings["GET /filesystem/*"] == []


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
    config.reload()  # the build fixtures already read the settings
    assert config.settings.auth.mode == "none"

    middleware = build().user_middleware
    names = [m.cls.__name__ for m in middleware]

    # agno installs a subclass of its AuthMiddleware (``_AppAuthMiddleware``).
    assert not any(issubclass(m.cls, AuthMiddleware) for m in middleware)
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
    assert route_policy("GET", "/models/embedder").scopes == ("config:read",)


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
