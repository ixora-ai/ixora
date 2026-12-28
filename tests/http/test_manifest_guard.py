"""The definition guard: manifest agents are read-only through agno's
component routes, only manifest apply writes ``metadata.ixora``, a stored
config sets no refused key or inline learning config and names no database
but the OS database, and deleting an agent forgets its wiring and sources."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from starlette.middleware.gzip import GZipMiddleware

import app.agents_builder_router as builder_mod
import app.manifest.guard as guard_mod
import sources.service as sources_mod
from app.manifest.guard import DefinitionGuardMiddleware
from db.session import get_postgres_db

_ROWS: dict[str, dict[str, Any]] = {
    "managed": {"metadata": {"ixora": {"managed_by": "manifest", "digest": "x"}}},
    "managed-v3": {"metadata": {"ixora": {"managed_by": "manifest", "digest": "y"}}},
    "plain": {"metadata": {"studio": {"by": "adam"}}},
    "shop-team": {
        "component_type": "team",
        "metadata": {"ixora": {"managed_by": "manifest", "kind": "Team"}},
    },
}


def _v3(version: int) -> dict[str, Any]:
    stamp = {"managed_by": "manifest", "manifest": "ixora/v3"}
    return {"version": version, "config": {"metadata": {"ixora": stamp}}}


def _v2(version: int) -> dict[str, Any]:
    stamp = {"managed_by": "manifest", "manifest": "ixora/v2"}
    return {"version": version, "config": {"metadata": {"ixora": stamp}}}


# (component, version) -> config row; version None is the current one.
_CONFIGS: dict[tuple[str, int | None], dict[str, Any]] = {
    ("managed", None): _v2(2),
    ("managed", 1): _v2(1),
    ("managed-v3", None): _v3(2),
    ("managed-v3", 1): _v3(1),
    ("shop-team", None): _v3(2),
    ("shop-team", 1): _v3(1),
}


_FORGET_SOURCES = sources_mod.forget_sources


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
def forgotten(monkeypatch) -> list[str]:
    """The agents whose wiring and sources were forgotten."""
    fake: list[str] = []
    monkeypatch.setattr(sources_mod, "forget_sources", fake.append)
    store = MagicMock()
    store.get_component.side_effect = lambda component_id: _ROWS.get(component_id)
    store.get_config.side_effect = lambda component_id, version=None: _CONFIGS.get(
        (component_id, version)
    )
    monkeypatch.setattr(guard_mod, "get_postgres_db", lambda: store)
    return fake


@pytest.fixture
def client(forgotten) -> TestClient:
    app = FastAPI()
    _component_routes(app)
    # An AgentOS app mounted under its own path.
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


@pytest.mark.parametrize(
    "path",
    [
        "/components/managed-v3/configs/1/set-current",
        "/full/components/managed-v3/configs/1/set-current",
        "/components/managed-v3/configs/x/set-current",
    ],
)
def test_agnos_rollback_of_a_v3_agent_is_refused(client, path) -> None:
    """agno's set-current would move a v3 agent past ixora's sources check
    and leave its Toolbox process on the old tools; ixora's rollback route
    (``ixora agents rollback``) does both."""
    resp = client.post(path)
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "definition_managed"
    assert "ixora agents rollback managed-v3 <version>" in resp.json()["detail"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/components/shop-team"),
        ("POST", "/components/shop-team/configs"),
        ("PATCH", "/components/shop-team/configs/2"),
        ("POST", "/components/shop-team/configs/1/set-current"),
    ],
)
def test_a_manifest_team_changes_only_through_teams_apply(client, method, path) -> None:
    """A team manifest's team has no rollback route: it is rolled back by
    applying its earlier file."""
    resp = client.request(method, path, json={})
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": "'shop-team' is defined by a team manifest; change it with "
        "ixora teams apply, and roll it back by applying its earlier file.",
        "error_id": "definition_managed",
    }


def test_agnos_rollback_to_a_v3_version_is_refused(client) -> None:
    _CONFIGS[("managed", 3)] = _v3(3)
    try:
        resp = client.post("/components/managed/configs/3/set-current")
    finally:
        del _CONFIGS[("managed", 3)]
    assert resp.status_code == 409


def test_delete_forgets_sources_only_when_it_succeeds(client, forgotten) -> None:
    assert client.delete("/components/managed").status_code == 204
    assert client.delete("/full/components/plain").status_code == 204
    assert client.delete("/components/ghost").status_code == 404
    assert forgotten == ["managed", "plain"]


def test_a_failed_forget_does_not_fail_the_delete(client, monkeypatch, caplog) -> None:
    monkeypatch.setattr(sources_mod, "forget_sources", _FORGET_SOURCES)

    def down() -> None:
        raise RuntimeError("database is down")

    monkeypatch.setattr(sources_mod, "get_engine", down)
    with caplog.at_level(logging.ERROR, logger=sources_mod.__name__):
        assert client.delete("/components/managed").status_code == 204
    assert "Could not forget the sources of deleted agent 'managed'" in caplog.text


def test_delete_agent_route_forgets_sources(forgotten, monkeypatch) -> None:
    store = MagicMock()
    store.delete_component.return_value = True
    monkeypatch.setattr(builder_mod, "get_postgres_db", lambda *a, **k: store)
    app = FastAPI()
    app.include_router(builder_mod.agents_builder_router)
    client = TestClient(app)
    assert client.delete("/agents/order-holds").status_code == 204
    assert forgotten == ["order-holds"]

    store.delete_component.return_value = False
    assert client.delete("/agents/ghost").status_code == 404
    assert forgotten == ["order-holds"]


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
    """The stamp marks an agent a manifest defines and names who applied it,
    which decides whose personal toolkits the agent may use."""
    resp = client.request(method, path, json=body)
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "metadata.ixora is written only by ixora agents apply; "
        "remove it from the request.",
        "error_id": "metadata_reserved",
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
        ({"id": "agentos-db", "metrics_table": "other_metrics"}, "metrics_table"),
    ],
    ids=[
        "postgres-url",
        "sqlite-file",
        "table-override",
        "foreign-id",
        "metrics-table-override",
    ],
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
    # agno 3.1 serialized metrics_table even at its default; a config
    # stored on 3.1 still names the OS database.
    serialized_31 = {**get_postgres_db().to_dict(), "metrics_table": "agno_metrics"}
    for db in ({"id": "agentos-db"}, get_postgres_db().to_dict(), serialized_31):
        resp = client.request(method, path, json=body(db))
        assert resp.status_code in (200, 201)
        assert resp.json() == body(db)


_INLINE_LEARNING = {"user_profile": {"schema": "os.system"}}
_LEARNING_WRITES = [
    ("POST", "/components", lambda v: {"name": "x", "config": {"learning": v}}),
    ("POST", "/full/components", lambda v: {"name": "x", "config": {"learning": v}}),
    ("POST", "/components/plain/configs", lambda v: {"config": {"learning": v}}),
    ("PATCH", "/components/plain/configs/2", lambda v: {"config": {"learning": v}}),
    ("PATCH", "/components/plain", lambda v: {"learning": v}),
]


@pytest.mark.parametrize(("method", "path", "body"), _LEARNING_WRITES)
@pytest.mark.parametrize(
    "learning",
    [_INLINE_LEARNING, {}, {"name": "ixora", "user_profile": True}, "ixora", 1],
    ids=["inline-schema", "empty", "named-inline", "string", "int"],
)
def test_an_inline_learning_config_never_reaches_agno(
    client, method, path, body, learning
) -> None:
    """agno rebuilds an inline learning config and imports each store's
    ``schema`` by the path it names."""
    resp = client.request(method, path, json=body(learning))
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "learning must be true, false, or a learning machine of the "
        'instance ({"name": "<machine>"}); remove the inline learning config.',
        "error_id": "config_refused",
    }


@pytest.mark.parametrize(("method", "path", "body"), _LEARNING_WRITES)
@pytest.mark.parametrize("learning", [True, False, None, {"name": "ixora"}])
def test_a_learning_reference_reaches_agno(
    client, method, path, body, learning
) -> None:
    resp = client.request(method, path, json=body(learning))
    assert resp.status_code in (200, 201)
    assert resp.json() == body(learning)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/components"),
        ("POST", "/components/plain/configs"),
        ("PATCH", "/full/components/plain/configs/2"),
    ],
)
def test_a_model_outside_the_catalog_never_reaches_agno(
    client, monkeypatch, method, path
) -> None:
    """F34: a stored agent or team runs only a catalog model, as the run form
    and ``PUT /agents/{id}/model`` require."""
    import runtime.models as models_mod

    monkeypatch.setattr(
        models_mod, "catalog_model_ids", lambda: ["anthropic:claude-allowed"]
    )
    for model in (
        {"provider": "Anthropic", "id": "claude-pricey"},
        {"provider": "Ollama", "id": "llama3"},
        "anthropic:claude-pricey",
    ):
        resp = client.request(method, path, json={"config": {"model": model}})
        assert resp.status_code == 400
        assert resp.json()["error_id"] == "model_not_in_catalog"

    body = {"config": {"model": {"provider": "Anthropic", "id": "claude-allowed"}}}
    resp = client.request(method, path, json=body)
    assert resp.status_code in (200, 201)
    assert resp.json() == body


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/components"),
        ("POST", "/components/plain/configs"),
        ("PATCH", "/full/components/plain/configs/2"),
    ],
)
@pytest.mark.parametrize(
    "roles",
    [
        {"reasoning_model": {"provider": "OpenAI", "id": "o3"}},
        {"reasoning_model": "openai:o3"},
        {"followup_model": {"provider": "Anthropic", "id": "claude-pricey"}},
        {"followups": {"model": "ollama:llama3"}},
    ],
)
def test_a_role_model_outside_the_catalog_never_reaches_agno(
    client, monkeypatch, method, path, roles
) -> None:
    """The reasoning and follow-up models of a stored agent or team are held to
    the catalog, as its model is, with or without a model beside them."""
    import runtime.models as models_mod

    monkeypatch.setattr(
        models_mod, "catalog_model_ids", lambda: ["anthropic:claude-allowed"]
    )
    allowed = {"provider": "Anthropic", "id": "claude-allowed"}
    for config in (roles, {"model": allowed, **roles}):
        resp = client.request(method, path, json={"config": config})
        assert resp.status_code == 400
        assert resp.json()["error_id"] == "model_not_in_catalog"

    body = {
        "config": {
            "model": allowed,
            "reasoning_model": allowed,
            "followup_model": "anthropic:claude-allowed",
            "followups": {"model": allowed},
        }
    }
    resp = client.request(method, path, json=body)
    assert resp.status_code in (200, 201)
    assert resp.json() == body


_LITERAL = {
    "type": "http",
    "baseUrl": "https://u:Hunter2@secret@example.invalid/api",
    "headers": {"Cookie": "session=COOKIESECRET"},
    "password": "${SHOP_PASSWORD}",
}
_MASKED = {
    "type": "http",
    "baseUrl": "https://u:***@example.invalid/api",
    "headers": {"Cookie": "***"},
    "password": "${SHOP_PASSWORD}",
}


@pytest.fixture
def config_reader(tmp_path, monkeypatch) -> Any:
    """agno's own config routes behind the guard, on a published ixora/v3 agent
    of adam's. Returns ``read(path, caller)``; ``None`` is an unscoped admin."""
    from agno.db.base import ComponentType
    from agno.db.sqlite import SqliteDb
    from agno.os.routers.components.components import get_components_router

    db = SqliteDb(db_file=str(tmp_path / "components.db"))
    db.create_component_with_config(
        component_id="sales",
        component_type=ComponentType.AGENT,
        name="sales",
        user_id="adam",
        stage="published",
        config={
            "id": "sales",
            "name": "sales é",
            "instructions": "long enough to be compressed " * 100,
            "ixora_definition": {"sources": {"api": _LITERAL}},
            "dependencies": {"toolbox": {"sources": {"api": _LITERAL}}},
        },
    )
    monkeypatch.setattr(guard_mod, "get_postgres_db", lambda: db)
    app = FastAPI()
    app.include_router(get_components_router(os_db=db))
    app.add_middleware(GZipMiddleware, minimum_size=1000)  # inside, as in app.main
    app.add_middleware(DefinitionGuardMiddleware)

    @app.middleware("http")
    async def sign_in(request: Request, call_next: Any) -> Response:
        caller = request.headers.get("x-caller")
        request.state.authenticated = True
        request.state.authorization_enabled = True
        request.state.user_isolation_enabled = True
        request.state.user_id = caller or "root"
        request.state.scopes = ["components:read"] if caller else ["agent_os:admin"]
        request.state.admin_scope = "agent_os:admin"
        return await call_next(request)

    http = TestClient(app)

    def read(path: str, caller: str | None) -> dict[str, Any]:
        response = http.get(path, headers={"x-caller": caller} if caller else {})
        assert response.status_code == 200, response.text
        if "content-encoding" not in response.headers:
            assert int(response.headers["content-length"]) == len(response.content)
        answer = response.json()
        [row] = answer if isinstance(answer, list) else [answer]
        config: dict[str, Any] = row["config"]
        return config

    return read


@pytest.mark.parametrize("which", ["", "/current", "/1"])
@pytest.mark.parametrize(
    ("caller", "shown"), [("eve", _MASKED), ("adam", _LITERAL), (None, _LITERAL)]
)
def test_a_non_owner_reads_a_v3_agents_configs_with_credentials_masked(
    config_reader: Any, which: str, caller: str | None, shown: dict[str, Any]
) -> None:
    """A credential written as literal text reads ``***`` for a caller who does
    not own the component; its owner and an admin read it whole."""
    config = config_reader(f"/components/sales/configs{which}", caller)

    assert config["name"] == "sales é"
    assert config["ixora_definition"]["sources"]["api"] == shown
    assert config["dependencies"]["toolbox"]["sources"]["api"] == shown


def test_a_config_read_that_cannot_be_masked_is_an_error(forgotten) -> None:
    app = FastAPI()

    @app.get("/components/{component_id}/configs")
    def configs(component_id: str) -> Response:
        return Response(b"COOKIESECRET", media_type="application/json")

    app.add_middleware(DefinitionGuardMiddleware)

    @app.middleware("http")
    async def sign_in(request: Request, call_next: Any) -> Response:
        request.state.authorization_enabled = True
        request.state.user_isolation_enabled = True
        request.state.user_id = "eve"
        request.state.scopes = ["components:read"]
        return await call_next(request)

    response = TestClient(app, raise_server_exceptions=False).get(
        "/components/plain/configs"
    )

    assert response.status_code == 500
    assert "COOKIESECRET" not in response.text


@pytest.mark.parametrize("path", ["/components", "/full/components"])
def test_a_member_creates_a_component_with_an_ibmi_example_id(client, path) -> None:
    """The ids of the IBM i example agents are ordinary ids: no rule keeps
    them for an admin."""
    from auth.context import current_principal
    from auth.principals import Principal
    from uuid import uuid4

    body = {"name": "x", "component_id": "ibmi-agent", "component_type": "agent"}
    member = current_principal.set(Principal(uuid4(), "devuser", "member", False))
    try:
        assert client.post(path, json=body).status_code == 201
    finally:
        current_principal.reset(member)
