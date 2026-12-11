"""HTTP-tier tests for the models router: the catalog routes (``GET``,
``POST`` and ``DELETE /models``), the default model (``GET``, ``PUT`` and
``DELETE /models/default``) and ``PATCH /teams/{id}/model``.

The catalog service and the AgentOS are faked; ``tests/integration/
test_model_catalog.py`` runs the catalog against Postgres. An agent's
persistent override (``PUT /agents/{id}/model``) is tested in
``test_runtime_router.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.models_router as router_mod
import runtime.models as models_mod
from app.models_router import install_models_routes
from auth.principals import Principal
from runtime.models import (
    CatalogEntry,
    DefaultModel,
    ModelFromEnvironment,
    ModelInUse,
    ModelNotFound,
    ModelNotInCatalog,
    ModelUnavailable,
)

ADMIN = Principal(uuid4(), "admin", "admin", is_admin=True)
ADDED_AT = datetime(2026, 9, 24, 18, 2, 11, tzinfo=UTC)


def _model(model_id: str, provider: str = "Anthropic") -> SimpleNamespace:
    return SimpleNamespace(id=model_id, provider=provider)


def _agent(agent_id: str, model: Any) -> SimpleNamespace:
    return SimpleNamespace(id=agent_id, model=model, members=None)


def _team(team_id: str, model: Any, members: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(id=team_id, model=model, members=members)


def _os(teams: list[Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(agents=[], teams=teams or [], registry=None)


#: The catalog ``PATCH /teams/{id}/model`` checks against.
TEAM_CATALOG = [
    "anthropic:claude-haiku-4-5",
    "anthropic:claude-sonnet-4-6",
    "anthropic:claude-opus-4-6",
]


@pytest.fixture(autouse=True)
def _team_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(TEAM_CATALOG))


#: The stored components a manifest defines, by id, as ``_managed`` reads them.
STORED: dict[str, str] = {"shop-team": "team", "postgres-sales": "agent"}


@pytest.fixture(autouse=True)
def _stored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(router_mod, "_managed", STORED.get)


def _as_admin(app: FastAPI) -> None:
    """Stand in for the caller middleware: every request is ``admin``."""

    @app.middleware("http")
    async def _principal(request: Request, call_next: Any) -> Any:
        request.state.principal = ADMIN
        return await call_next(request)


def _client(agent_os: SimpleNamespace) -> TestClient:
    app = FastAPI()
    install_models_routes(app, agent_os)
    _as_admin(app)
    return TestClient(app)


class _FakeCatalog:
    def __init__(self) -> None:
        self.error: Exception | None = None
        self.action = "created"
        self.calls: list[tuple[str, str, str]] = []
        self.default = DefaultModel("anthropic:claude-sonnet-4-6", "environment")

    def add(self, principal: Principal, model: str) -> tuple[CatalogEntry, str]:
        self.calls.append(("add", principal.name, model))
        if self.error:
            raise self.error
        return CatalogEntry(model, "api", principal.name, ADDED_AT), self.action

    def remove(self, principal: Principal, model: str) -> None:
        self.calls.append(("remove", principal.name, model))
        if self.error:
            raise self.error

    def set_default(self, principal: Principal, model: str) -> str:
        self.calls.append(("set_default", principal.name, model))
        if self.error:
            raise self.error
        previous, self.default = self.default.model, DefaultModel(model, "api")
        return previous

    def clear_default(self, principal: Principal) -> None:
        self.calls.append(("clear_default", principal.name, ""))


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> _FakeCatalog:
    fake = _FakeCatalog()
    entries = [
        CatalogEntry("anthropic:claude-sonnet-4-6", "environment"),
        CatalogEntry("vllm-lab:llama", "api", "admin", ADDED_AT),
        CatalogEntry("vllm:qwen", "api", "admin", ADDED_AT),
    ]
    sources = {
        "anthropic": "environment",
        "openai": "api",
        "vllm-lab": None,
        "vllm": "agno",
    }
    monkeypatch.setattr(router_mod, "catalog_entries", lambda: list(entries))
    monkeypatch.setattr(router_mod, "provider_source", sources.__getitem__)
    monkeypatch.setattr(router_mod, "get_model_catalog", lambda: fake)
    monkeypatch.setattr(router_mod, "default_model", lambda fresh: fake.default)
    return fake


# ---------------------------------------------------------------------------
# GET /models
# ---------------------------------------------------------------------------


def test_get_returns_the_catalog(catalog: _FakeCatalog) -> None:
    resp = _client(_os()).get("/models")

    assert resp.status_code == 200
    assert resp.json() == [
        {
            "model": "anthropic:claude-sonnet-4-6",
            "provider": "anthropic",
            "id": "claude-sonnet-4-6",
            "source": "environment",
            "provider_source": "environment",
            "added_by": None,
            "added_at": None,
            "default": True,
        },
        {
            "model": "vllm-lab:llama",
            "provider": "vllm-lab",
            "id": "llama",
            "source": "api",
            "provider_source": None,
            "added_by": "admin",
            "added_at": "2026-09-24T18:02:11Z",
            "default": False,
        },
        {
            "model": "vllm:qwen",
            "provider": "vllm",
            "id": "qwen",
            "source": "api",
            "provider_source": "agno",
            "added_by": "admin",
            "added_at": "2026-09-24T18:02:11Z",
            "default": False,
        },
    ]


def test_routes_land_before_a_root_mount(catalog: _FakeCatalog) -> None:
    """Regression: AgentOS apps end with a root Mount (the MCP server) that
    swallows every request reaching it — appended routes would 404."""
    app = FastAPI()
    app.mount("", FastAPI())

    install_models_routes(app, _os(teams=[_team("t1", _model("m1"), [])]))
    _as_admin(app)
    client = TestClient(app)

    assert client.get("/models").status_code == 200
    assert client.post("/models", json={"model": "openai:gpt-x"}).status_code == 201
    assert client.delete("/models/openai:gpt-x").status_code == 204
    assert client.get("/models/default").status_code == 200
    patch = client.patch(
        "/teams/t1/model", json={"model": "anthropic:claude-haiku-4-5"}
    )
    assert patch.status_code == 200


# ---------------------------------------------------------------------------
# POST /models
# ---------------------------------------------------------------------------


def test_post_creates(catalog: _FakeCatalog) -> None:
    resp = _client(_os()).post("/models", json={"model": "vllm-lab:llama"})

    assert resp.status_code == 201
    assert resp.json()["action"] == "created"
    assert resp.json()["added_by"] == "admin"
    assert resp.json()["provider_source"] is None
    assert catalog.calls == [("add", "admin", "vllm-lab:llama")]


def test_post_of_a_model_already_there_is_unchanged(catalog: _FakeCatalog) -> None:
    catalog.action = "unchanged"

    resp = _client(_os()).post("/models", json={"model": "vllm-lab:llama"})

    assert resp.status_code == 200
    assert resp.json()["action"] == "unchanged"


@pytest.mark.parametrize(
    "body",
    [
        {"model": "no-colon"},
        {"model": "Upper:x"},
        {"model": "openai:has space"},
        {"model": "openai:a,b"},
        {"model": "openai:a?b"},
        {"model": "openai:x", "extra": 1},
        {},
    ],
)
def test_post_with_the_wrong_shape_is_invalid_request(
    catalog: _FakeCatalog, body: dict[str, Any]
) -> None:
    resp = _client(_os()).post("/models", json=body)

    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"
    assert catalog.calls == []


def test_post_with_an_unknown_prefix_is_model_unavailable(
    catalog: _FakeCatalog,
) -> None:
    catalog.error = ModelUnavailable(
        "No model provider 'nowhere' on this instance. An admin adds one: "
        "ixora models providers add nowhere --base-url <url>"
    )

    resp = _client(_os()).post("/models", json={"model": "nowhere:m"})

    assert resp.status_code == 400
    assert resp.json() == {
        "detail": str(catalog.error),
        "error_id": "model_unavailable",
    }


# ---------------------------------------------------------------------------
# DELETE /models/{model}
# ---------------------------------------------------------------------------


def test_delete_keeps_a_slashed_id_in_one_segment(catalog: _FakeCatalog) -> None:
    resp = _client(_os()).delete("/models/vllm-lab:meta-llama%2FLlama-3.1-8B")

    assert resp.status_code == 204
    assert catalog.calls == [("remove", "admin", "vllm-lab:meta-llama/Llama-3.1-8B")]


@pytest.mark.parametrize(
    ("error", "status", "error_id", "extra"),
    [
        (
            ModelNotFound("Model 'x:y' is not in the catalog"),
            404,
            "model_not_found",
            {},
        ),
        (
            ModelFromEnvironment("Model 'x:y' comes from IXORA_MODELS"),
            409,
            "model_from_environment",
            {},
        ),
        (
            ModelInUse("x:y", ["order-holds", "triage"]),
            409,
            "model_in_use",
            {"agents": ["order-holds", "triage"]},
        ),
    ],
)
def test_delete_refusals(
    catalog: _FakeCatalog,
    error: Exception,
    status: int,
    error_id: str,
    extra: dict[str, Any],
) -> None:
    catalog.error = error

    resp = _client(_os()).delete("/models/x:y")

    assert resp.status_code == status
    assert resp.json() == {"detail": str(error), "error_id": error_id, **extra}


# ---------------------------------------------------------------------------
# /models/default
# ---------------------------------------------------------------------------


def test_the_default_is_marked_in_the_catalog(catalog: _FakeCatalog) -> None:
    catalog.default = DefaultModel("vllm:qwen", "api")

    resp = _client(_os()).get("/models")

    marked = [entry["model"] for entry in resp.json() if entry["default"]]
    assert marked == ["vllm:qwen"]


def test_get_default_names_its_source(catalog: _FakeCatalog) -> None:
    resp = _client(_os()).get("/models/default")

    assert resp.status_code == 200
    assert resp.json() == {
        "model": "anthropic:claude-sonnet-4-6",
        "source": "environment",
    }


def test_get_embedder_names_the_model_and_its_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agents.config
    import registry.databases
    from agents.base import EMBEDDER_MODEL

    embedder = SimpleNamespace(**{EMBEDDER_MODEL: "ollama:nomic-embed-text"})
    knowledge = SimpleNamespace(
        vector_db=SimpleNamespace(embedder=embedder, dimensions=768)
    )
    monkeypatch.setattr(agents.config, "EMBEDDING_MODEL", "ollama:nomic-embed-text")
    monkeypatch.setattr(
        registry.databases, "create_knowledge_entries", lambda: [knowledge]
    )

    resp = _client(_os()).get("/models/embedder")

    assert resp.status_code == 200
    assert resp.json() == {"model": "ollama:nomic-embed-text", "dimensions": 768}


def test_put_default_returns_the_previous_one(catalog: _FakeCatalog) -> None:
    client = _client(_os())

    resp = client.put("/models/default", json={"model": "vllm:qwen"})

    assert resp.status_code == 200
    assert resp.json() == {
        "model": "vllm:qwen",
        "source": "api",
        "previous": "anthropic:claude-sonnet-4-6",
    }
    assert catalog.calls == [("set_default", "admin", "vllm:qwen")]
    assert client.get("/models/default").json() == {
        "model": "vllm:qwen",
        "source": "api",
    }


@pytest.mark.parametrize(
    ("error", "error_id"),
    [
        (
            ModelNotInCatalog(
                "Model 'openai:gpt-x' is not in this instance's catalog. Add it "
                "first: ixora models add openai:gpt-x"
            ),
            "model_not_in_catalog",
        ),
        (
            ModelUnavailable("Model 'openai:gpt-x' cannot be built: no provider"),
            "model_unavailable",
        ),
    ],
)
def test_put_default_refusals(
    catalog: _FakeCatalog, error: Exception, error_id: str
) -> None:
    catalog.error = error

    resp = _client(_os()).put("/models/default", json={"model": "openai:gpt-x"})

    assert resp.status_code == 400
    assert resp.json() == {"detail": str(error), "error_id": error_id}


def test_delete_default_is_not_a_catalog_remove(catalog: _FakeCatalog) -> None:
    resp = _client(_os()).delete("/models/default")

    assert resp.status_code == 204
    assert catalog.calls == [("clear_default", "admin", "")]


def test_removing_the_default_model_is_model_in_use(catalog: _FakeCatalog) -> None:
    catalog.error = ModelInUse("vllm:qwen", [], default=True)

    resp = _client(_os()).delete("/models/vllm:qwen")

    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "Model 'vllm:qwen' is this instance's default model. Change the "
            "default (ixora models default <model>) or clear it "
            "(ixora models default --clear) first."
        ),
        "error_id": "model_in_use",
        "agents": [],
    }


# ---------------------------------------------------------------------------
# PATCH /teams/{id}/model
# ---------------------------------------------------------------------------


def test_set_team_model_resyncs_memory_manager() -> None:
    """Agno pins manager models at startup; the switch must re-sync them."""
    manager = SimpleNamespace(model=_model("claude-sonnet-4-6"))
    team = _team("t1", _model("claude-sonnet-4-6"), [])
    team.memory_manager = manager
    client = _client(_os(teams=[team]))

    resp = client.patch("/teams/t1/model", json={"model": "anthropic:claude-haiku-4-5"})

    assert resp.status_code == 200
    assert team.model.id == "claude-haiku-4-5"
    assert manager.model.id == "claude-haiku-4-5"


def test_set_team_model_unresolvable_model_400() -> None:
    team = _team("t1", _model("claude-sonnet-4-6"), [])
    client = _client(_os(teams=[team]))

    resp = client.patch("/teams/t1/model", json={"model": "not a model"})

    assert resp.status_code == 400
    assert team.model.id == "claude-sonnet-4-6"


def test_set_team_model_outside_the_catalog_is_refused() -> None:
    """F33: the team route takes only catalog models, as every other way of
    choosing a model does."""
    leader_model = _model("claude-sonnet-4-6")
    member = _agent("member-a", _model("claude-sonnet-4-6"))
    team = _team("t1", leader_model, [member])
    client = _client(_os(teams=[team]))

    for payload in (
        {"model": "anthropic:claude-not-in-catalog"},
        {"model": "anthropic:claude-not-in-catalog", "member_id": "member-a"},
    ):
        resp = client.patch("/teams/t1/model", json=payload)

        assert resp.status_code == 400
        assert resp.json()["error_id"] == "model_not_in_catalog"
    assert team.model is leader_model
    assert member.model.id == "claude-sonnet-4-6"


def test_the_agent_patch_route_is_gone() -> None:
    """An agent's override is persistent wiring now (``PUT``, runtime router)."""
    client = _client(_os())

    resp = client.patch("/agents/a1/model", json={"model": "anthropic:m2"})

    assert resp.status_code in (404, 405)


def test_set_team_leader_model() -> None:
    team = _team("t1", _model("claude-opus-4-6"), [])
    client = _client(_os(teams=[team]))

    resp = client.patch(
        "/teams/t1/model", json={"model": "anthropic:claude-sonnet-4-6"}
    )

    assert resp.status_code == 200
    # response_model_exclude_none drops the null member_id for leader updates
    assert "member_id" not in resp.json()
    assert team.model.id == "claude-sonnet-4-6"


def test_set_team_member_model_targets_member_only() -> None:
    leader_model = _model("claude-opus-4-6")
    member = _agent("member-a", _model("claude-sonnet-4-6"))
    team = _team("t1", leader_model, [member])
    client = _client(_os(teams=[team]))

    resp = client.patch(
        "/teams/t1/model",
        json={"model": "anthropic:claude-haiku-4-5", "member_id": "member-a"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["member_id"] == "member-a"
    assert member.model.id == "claude-haiku-4-5"
    assert team.model is leader_model


def test_set_team_member_model_finds_nested_member() -> None:
    deep = _agent("deep", _model("claude-sonnet-4-6"))
    inner = _team("inner", _model("claude-haiku-4-5"), [deep])
    outer = _team("outer", _model("claude-opus-4-6"), [inner])
    client = _client(_os(teams=[outer]))

    resp = client.patch(
        "/teams/outer/model",
        json={"model": "anthropic:claude-haiku-4-5", "member_id": "deep"},
    )

    assert resp.status_code == 200
    assert deep.model.id == "claude-haiku-4-5"


@pytest.mark.parametrize(
    ("team_id", "member_id", "detail_fragment"),
    [
        ("nope", None, "Team 'nope'"),
        ("t1", "ghost", "Member 'ghost'"),
    ],
)
def test_set_team_model_unknown_targets_404(
    team_id: str, member_id: str | None, detail_fragment: str
) -> None:
    # Non-empty members so the ghost case exercises _find_member's matching
    # loop rather than short-circuiting on an empty team.
    team = _team("t1", _model("claude-opus-4-6"), [_agent("real", _model("m"))])
    client = _client(_os(teams=[team]))
    payload: dict[str, Any] = {"model": "anthropic:claude-haiku-4-5"}
    if member_id is not None:
        payload["member_id"] = member_id

    resp = client.patch(f"/teams/{team_id}/model", json=payload)

    assert resp.status_code == 404
    assert detail_fragment in resp.json()["detail"]


@pytest.mark.parametrize(
    ("team_id", "status"),
    [("shop-team", 409), ("postgres-sales", 404), ("nope", 404), ("superagent", 200)],
)
def test_set_team_model_on_a_manifest_team_names_the_manifest(
    team_id: str, status: int
) -> None:
    """A team a manifest defines takes its model from the manifest; an id
    that is no team stays 404, and a team served from code takes the
    switch."""
    team = _team("superagent", _model("claude-sonnet-4-6"), [])
    client = _client(_os(teams=[team]))

    resp = client.patch(
        f"/teams/{team_id}/model", json={"model": "anthropic:claude-haiku-4-5"}
    )

    assert resp.status_code == status, resp.text
    if status == 409:
        assert resp.json() == {
            "detail": "Team shop-team is defined by a manifest: set model: in its "
            "manifest and run ixora teams apply.",
            "error_id": "definition_managed",
        }


# ---------------------------------------------------------------------------
# Named endpoints (IXORA_ENDPOINTS)
# ---------------------------------------------------------------------------


def test_set_team_model_to_named_endpoint_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live switching to a named-endpoint model resolves through the ixora
    resolver: base_url from IXORA_ENDPOINTS, identity stamped to the prefix."""
    from config import settings
    from config.models import EndpointConfig

    monkeypatch.setattr(
        settings.models,
        "endpoints",
        {"vllm": EndpointConfig(base_url="http://vllm:8000/v1")},
    )
    monkeypatch.setattr(
        models_mod,
        "catalog_model_ids",
        lambda: [*TEAM_CATALOG, "vllm:meta-llama/Llama-3.1-8B-Instruct"],
    )
    team = _team("t1", _model("claude-sonnet-4-6"), [])
    client = _client(_os(teams=[team]))

    resp = client.patch(
        "/teams/t1/model", json={"model": "vllm:meta-llama/Llama-3.1-8B-Instruct"}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"]["id"] == "meta-llama/Llama-3.1-8B-Instruct"
    assert body["model"]["provider"] == "vllm"
    assert team.model.base_url == "http://vllm:8000/v1"
    assert team.model.provider == "vllm"
