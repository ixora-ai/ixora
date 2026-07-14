"""HTTP-tier tests for the models router (``GET /models`` replacement +
``PATCH /agents/{id}/model`` / ``PATCH /teams/{id}/model``).

The AgentOS is faked with ``SimpleNamespace`` components — these exercise the
catalog walk (agents + teams + members + registry), the stale-route
replacement, and the live model-override branches. The real end-to-end swap is
proven against the live stack.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models_router import install_models_routes


def _model(model_id: str, provider: str = "Anthropic") -> SimpleNamespace:
    return SimpleNamespace(id=model_id, provider=provider)


def _agent(agent_id: str, model: Any) -> SimpleNamespace:
    return SimpleNamespace(id=agent_id, model=model, members=None)


def _team(team_id: str, model: Any, members: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(id=team_id, model=model, members=members)


def _os(
    agents: list[Any] | None = None,
    teams: list[Any] | None = None,
    registry_models: list[Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        agents=agents or [],
        teams=teams or [],
        registry=SimpleNamespace(models=registry_models or []),
    )


def _client(agent_os: SimpleNamespace) -> TestClient:
    app = FastAPI()

    # Simulate agno's route so install proves the replacement.
    @app.get("/models")
    async def stale_models() -> list[dict[str, str]]:  # pragma: no cover
        return [{"id": "stale", "provider": "stale"}]

    install_models_routes(app, agent_os)
    return TestClient(app)


def _ids(response: Any) -> set[tuple[str, str]]:
    return {(m["id"], m["provider"]) for m in response.json()}


# ---------------------------------------------------------------------------
# GET /models
# ---------------------------------------------------------------------------


def test_catalog_includes_team_member_models() -> None:
    """Regression: member-only models must not be dropped (agno #get_models)."""
    leader = _model("claude-opus-4-6")
    member_model = _model("claude-sonnet-4-6")
    team = _team("ibmi-team", leader, [_agent("member-a", member_model)])
    client = _client(_os(teams=[team]))

    resp = client.get("/models")

    assert resp.status_code == 200
    assert _ids(resp) == {
        ("claude-opus-4-6", "Anthropic"),
        ("claude-sonnet-4-6", "Anthropic"),
    }


def test_catalog_unions_agents_teams_and_registry_deduped() -> None:
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    team = _team("t1", _model("claude-opus-4-6"), [])
    registry_models = [_model("claude-sonnet-4-6"), _model("gpt-4o", "OpenAI")]
    client = _client(_os(agents=[agent], teams=[team], registry_models=registry_models))

    resp = client.get("/models")

    assert _ids(resp) == {
        ("claude-sonnet-4-6", "Anthropic"),
        ("claude-opus-4-6", "Anthropic"),
        ("gpt-4o", "OpenAI"),
    }


def test_catalog_walks_nested_teams() -> None:
    inner = _team(
        "inner",
        _model("claude-haiku-4-5"),
        [_agent("deep", _model("gpt-4o-mini", "OpenAI"))],
    )
    outer = _team("outer", _model("claude-opus-4-6"), [inner])
    client = _client(_os(teams=[outer]))

    resp = client.get("/models")

    assert _ids(resp) == {
        ("claude-opus-4-6", "Anthropic"),
        ("claude-haiku-4-5", "Anthropic"),
        ("gpt-4o-mini", "OpenAI"),
    }


def test_catalog_replaces_stale_route_and_skips_modelless_components() -> None:
    client = _client(_os(agents=[_agent("a1", None), _agent("a2", _model("m1"))]))

    resp = client.get("/models")

    assert ("stale", "stale") not in _ids(resp)
    assert _ids(resp) == {("m1", "Anthropic")}


def test_routes_land_before_a_root_mount() -> None:
    """Regression: AgentOS apps end with a root Mount that swallows every
    request reaching it — appended routes would 404."""
    app = FastAPI()

    @app.get("/models")
    async def stale_models() -> list[dict[str, str]]:  # pragma: no cover
        return [{"id": "stale", "provider": "stale"}]

    catch_all = FastAPI()
    app.mount("", catch_all)

    install_models_routes(app, _os(agents=[_agent("a1", _model("m1"))]))
    client = TestClient(app)

    assert _ids(client.get("/models")) == {("m1", "Anthropic")}
    patch = client.patch(
        "/agents/a1/model", json={"model": "anthropic:claude-haiku-4-5"}
    )
    assert patch.status_code == 200


def test_routes_land_before_a_root_mount_without_stale_route() -> None:
    """The fallback splice (no stale GET /models to replace) must also land
    before a root Mount."""
    app = FastAPI()
    app.mount("", FastAPI())

    install_models_routes(app, _os(agents=[_agent("a1", _model("m1"))]))
    client = TestClient(app)

    assert _ids(client.get("/models")) == {("m1", "Anthropic")}


def test_routes_enforce_os_security_key() -> None:
    """Parity with agno's core router: OS_SECURITY_KEY must gate the
    replacement routes even when ixora's own auth middleware is off."""
    agent_os = _os(agents=[_agent("a1", _model("m1"))])
    agent_os.settings = SimpleNamespace(
        os_security_key="sekrit", authorization_enabled=False
    )
    client = _client(agent_os)

    assert client.get("/models").status_code == 401
    assert (
        client.patch(
            "/agents/a1/model", json={"model": "anthropic:claude-haiku-4-5"}
        ).status_code
        == 401
    )
    ok = client.get("/models", headers={"Authorization": "Bearer sekrit"})
    assert ok.status_code == 200
    assert _ids(ok) == {("m1", "Anthropic")}


def test_set_agent_model_resyncs_memory_manager() -> None:
    """Agno pins manager models at startup; the switch must re-sync them."""
    manager = SimpleNamespace(model=_model("claude-sonnet-4-6"))
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    agent.memory_manager = manager
    client = _client(_os(agents=[agent]))

    resp = client.patch(
        "/agents/a1/model", json={"model": "anthropic:claude-haiku-4-5"}
    )

    assert resp.status_code == 200
    assert agent.model.id == "claude-haiku-4-5"
    assert manager.model.id == "claude-haiku-4-5"


# ---------------------------------------------------------------------------
# PATCH /agents/{id}/model
# ---------------------------------------------------------------------------


def test_set_agent_model_swaps_live_instance() -> None:
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    client = _client(_os(agents=[agent]))

    resp = client.patch(
        "/agents/a1/model", json={"model": "anthropic:claude-haiku-4-5"}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["component_id"] == "a1"
    assert body["model"]["id"] == "claude-haiku-4-5"
    assert agent.model.id == "claude-haiku-4-5"


def test_set_agent_model_unknown_agent_404() -> None:
    client = _client(_os(agents=[]))

    resp = client.patch(
        "/agents/nope/model", json={"model": "anthropic:claude-haiku-4-5"}
    )

    assert resp.status_code == 404


def test_set_agent_model_unresolvable_model_400() -> None:
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    client = _client(_os(agents=[agent]))

    resp = client.patch("/agents/a1/model", json={"model": "bogus:model"})

    assert resp.status_code == 400
    assert agent.model.id == "claude-sonnet-4-6"


def test_set_agent_model_rejects_member_id() -> None:
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    client = _client(_os(agents=[agent]))

    resp = client.patch(
        "/agents/a1/model",
        json={"model": "anthropic:claude-haiku-4-5", "member_id": "x"},
    )

    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# PATCH /teams/{id}/model
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Named endpoints (IXORA_ENDPOINTS)
# ---------------------------------------------------------------------------


def test_set_agent_model_to_named_endpoint_model(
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
    agent = _agent("a1", _model("claude-sonnet-4-6"))
    client = _client(_os(agents=[agent]))

    resp = client.patch(
        "/agents/a1/model", json={"model": "vllm:meta-llama/Llama-3.1-8B-Instruct"}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"]["id"] == "meta-llama/Llama-3.1-8B-Instruct"
    assert body["model"]["provider"] == "vllm"
    assert agent.model.base_url == "http://vllm:8000/v1"
    assert agent.model.provider == "vllm"


def test_endpoint_models_surface_in_catalog() -> None:
    """Registry-registered endpoint instances appear as (id, endpoint-name),
    disambiguated from real OpenAI entries with the same served id."""
    registry_models = [
        _model("gpt-4o", provider="OpenAI"),
        _model("gpt-4o", provider="litellm"),
    ]
    client = _client(_os(registry_models=registry_models))

    assert _ids(client.get("/models")) == {
        ("gpt-4o", "OpenAI"),
        ("gpt-4o", "litellm"),
    }
