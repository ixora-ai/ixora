"""Unit tests for the model resolver (``agents.base.get_model``).

Covers the settings layer (``config.models.parse_endpoints``), endpoint-prefix
routing with secret indirection via ``api_key_var``, which models are tagged
for a stored provider (``providers.refresh``), and the built-in fallback for a
misconfigured default model.
"""

from __future__ import annotations

import json

import pytest

import agents.base as base
from config import settings
from config.models import EndpointConfig, ModelSettings, parse_endpoints
from providers.kinds import ENV_VARIABLES

# ---------------------------------------------------------------------------
# parse_endpoints / ModelSettings
# ---------------------------------------------------------------------------


def test_parse_endpoints_valid_map() -> None:
    raw = json.dumps(
        {
            "vllm": {
                "base_url": "http://host.docker.internal:8000/v1",
                "api_key_var": "IXORA_EP_VLLM_API_KEY",
            },
            "litellm": {"base_url": "http://litellm:4000/v1"},
        }
    )

    endpoints = parse_endpoints(raw)

    assert set(endpoints) == {"vllm", "litellm"}
    assert endpoints["vllm"].api_key_var == "IXORA_EP_VLLM_API_KEY"
    assert endpoints["litellm"].api_key_var is None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_parse_endpoints_empty(raw: str | None) -> None:
    assert parse_endpoints(raw) == {}


def test_parse_endpoints_invalid_json_degrades(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A hand-edited .env must never take settings (and the API) down."""
    assert parse_endpoints("{not json") == {}
    assert "not valid JSON" in caplog.text


def test_parse_endpoints_non_object_degrades(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert parse_endpoints('["vllm"]') == {}
    assert "must be a JSON object" in caplog.text


def test_parse_endpoints_drops_malformed_entry_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = json.dumps(
        {
            "vllm": {"base_url": "http://x:8000/v1"},
            "BAD NAME": {"base_url": "http://y:8000/v1"},
            "noturl": "not-a-config-object",
        }
    )

    endpoints = parse_endpoints(raw)

    assert set(endpoints) == {"vllm"}
    assert "'BAD NAME'" in caplog.text
    assert "'noturl'" in caplog.text


def test_ixora_endpoints_env_alias_binds(monkeypatch: pytest.MonkeyPatch) -> None:
    """IXORA_ENDPOINTS is the cross-repo contract with ixora-cli — prove the
    pydantic alias actually binds it (no .env file involvement)."""
    raw = json.dumps({"vllm": {"base_url": "http://x:8000/v1"}})
    monkeypatch.setenv("IXORA_ENDPOINTS", raw)

    fresh = ModelSettings(_env_file=None)

    assert fresh.configured_endpoints == raw
    assert set(fresh.endpoints) == {"vllm"}


# ---------------------------------------------------------------------------
# Resolver: endpoint branch
# ---------------------------------------------------------------------------


@pytest.fixture
def vllm_endpoint(monkeypatch: pytest.MonkeyPatch) -> EndpointConfig:
    endpoint = EndpointConfig(
        base_url="http://host.docker.internal:8000/v1",
        api_key_var="IXORA_EP_VLLM_API_KEY",
    )
    # cached_property caches per instance — shadow it on the singleton.
    monkeypatch.setattr(settings.models, "endpoints", {"vllm": endpoint})
    return endpoint


def test_get_model_routes_endpoint_prefix(
    monkeypatch: pytest.MonkeyPatch, vllm_endpoint: EndpointConfig
) -> None:
    monkeypatch.setenv("IXORA_EP_VLLM_API_KEY", "sk-local")

    model = base.get_model("vllm:meta-llama/Llama-3.1-8B-Instruct")

    assert model.id == "meta-llama/Llama-3.1-8B-Instruct"
    assert model.base_url == vllm_endpoint.base_url
    assert model.api_key == "sk-local"
    # Stable identity: provider/name carry the endpoint prefix (never the URL)
    # so GET /models round-trips to the CLI and Registry matching survives
    # base-URL changes.
    assert model.provider == "vllm"
    assert model.name == "vllm"


def test_endpoint_model_id_may_contain_slashes_and_colons(
    monkeypatch: pytest.MonkeyPatch, vllm_endpoint: EndpointConfig
) -> None:
    monkeypatch.setenv("IXORA_EP_VLLM_API_KEY", "sk-local")

    model = base.get_model("vllm:org/model:tag")

    assert model.id == "org/model:tag"


def test_dangling_api_key_var_warns_and_degrades(
    monkeypatch: pytest.MonkeyPatch,
    vllm_endpoint: EndpointConfig,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("IXORA_EP_VLLM_API_KEY", raising=False)

    model = base.get_model("vllm:llama-3.1-8b")

    assert model.api_key == "sk-not-required"
    assert "IXORA_EP_VLLM_API_KEY" in caplog.text


def test_endpoint_without_key_var_needs_no_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings.models,
        "endpoints",
        {"local": EndpointConfig(base_url="http://x:8000/v1")},
    )

    model = base.get_model("local:llama-3.1-8b")

    assert model.api_key == "sk-not-required"


# ---------------------------------------------------------------------------
# Resolver: provider tagging + fallback
# ---------------------------------------------------------------------------


def _tag(model: object) -> str | None:
    return getattr(model, "_ixora_provider", None)


@pytest.fixture
def no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building a model never touches the database."""
    import db.engine

    def _refuse() -> None:
        raise AssertionError("building a model opened the database")

    monkeypatch.setattr(db.engine, "get_engine", _refuse)
    monkeypatch.setattr(settings.models, "endpoints", {})


@pytest.mark.parametrize("model_id", ["anthropic:claude-x", "openai:gpt-x", "google:g"])
def test_a_builtin_without_variables_is_tagged(
    model_id: str, no_provider_env: None, no_engine: None
) -> None:
    model = base.get_model(model_id)

    assert _tag(model) == model_id.split(":", 1)[0]
    assert model._ixora_cred is None


@pytest.mark.parametrize(
    ("model_id", "variable"),
    [
        (f"{provider}:m", variable)
        for provider, variables in ENV_VARIABLES.items()
        for variable in variables
    ],
)
def test_a_builtin_the_environment_holds_is_untagged(
    model_id: str,
    variable: str,
    no_provider_env: None,
    no_engine: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(variable, "set")

    assert _tag(base.get_model(model_id)) is None


def test_an_unknown_valid_prefix_is_an_openai_compatible_provider(
    no_provider_env: None, no_engine: None
) -> None:
    from agno.models.openai import OpenAIChat

    model = base.get_model("vllm-lab:meta-llama/Llama-3.1-8B")

    assert type(model) is OpenAIChat
    assert (model.id, model.name, model.provider) == (
        "meta-llama/Llama-3.1-8B",
        "vllm-lab",
        "vllm-lab",
    )
    assert model.api_key == "sk-not-required"
    assert model.base_url is None
    assert _tag(model) == "vllm-lab"


def _sent_role(model: object, role: str) -> str:
    from agno.models.message import Message

    return model._format_message(Message(role=role, content="x"))["role"]  # type: ignore[attr-defined]


def test_an_openai_compatible_provider_gets_the_system_role(
    no_provider_env: None, no_engine: None
) -> None:
    # agno's OpenAIChat default is "developer", which servers other than
    # OpenAI's refuse (SubQ: 400 "messages/0/role: must be equal to one of
    # the allowed values").
    model = base.get_model("vllm-lab:meta-llama/Llama-3.1-8B")

    assert _sent_role(model, "system") == "system"
    assert _sent_role(model, "model") == "assistant"


def test_an_endpoint_gets_the_system_role(vllm_endpoint: EndpointConfig) -> None:
    model = base.get_model("vllm:meta-llama/Llama-3.1-8B-Instruct")

    assert _sent_role(model, "system") == "system"


def test_a_custom_provider_builds_agnos_class_tagged(
    no_provider_env: None, no_engine: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = base.get_model("deepseek:deepseek-chat")

    assert (type(model).__name__, model.id) == ("DeepSeek", "deepseek-chat")
    assert _tag(model) == "deepseek"

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    assert _tag(base.get_model("deepseek:deepseek-chat")) is None


def test_another_agno_provider_stays_with_agno(no_engine: None) -> None:
    model = base.get_model("ollama:llama3")

    assert type(model).__name__ == "Ollama"
    assert _tag(model) is None


def test_endpoint_models_are_untagged(
    monkeypatch: pytest.MonkeyPatch, no_engine: None
) -> None:
    monkeypatch.setattr(
        settings.models, "endpoints", {"mygw": EndpointConfig(base_url="http://x/v1")}
    )

    model = base.get_model("mygw:m")

    assert (model.base_url, _tag(model)) == ("http://x/v1", None)


def test_the_embedder_is_tagged_unless_the_environment_holds_openai(
    no_provider_env: None, no_engine: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _tag(base.get_embedder("openai:text-embedding-3-small")) == "openai"

    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    assert _tag(base.get_embedder("openai:text-embedding-3-small")) is None


def test_an_endpoint_serves_the_embedder_too(
    monkeypatch: pytest.MonkeyPatch, no_engine: None
) -> None:
    # Endpoints apply to the embedder as they do to chat models: an
    # OpenAI-compatible embedder at the endpoint's URL, untagged.
    monkeypatch.setattr(
        settings.models,
        "endpoints",
        {"mygw": EndpointConfig(base_url="http://x/v1", api_key_var="MYGW_KEY")},
    )
    monkeypatch.setenv("MYGW_KEY", "gw-key")
    monkeypatch.setattr(base, "probe_dimensions", lambda embedder: 384)
    monkeypatch.setattr(base, "_probed", {})

    embedder = base.get_embedder("mygw:bge-small")

    assert (embedder.base_url, embedder.api_key, embedder.dimensions) == (
        "http://x/v1",
        "gw-key",
        384,
    )
    assert _tag(embedder) is None


def test_explicit_unresolvable_model_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})

    with pytest.raises(ValueError):
        base.get_model("Bogus:model")


def test_bad_default_model_falls_back_instead_of_raising(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A hand-edited IXORA_AGENT_MODEL must not brick API startup."""
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "DEFAULT_MODEL_ID", "bogus-model")

    model = base.get_model()

    assert model.id == base._FALLBACK_MODEL_ID.split(":", 1)[1]
    assert "falling back" in caplog.text


def test_bad_default_team_model_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "PINNED_TEAM_MODEL_ID", "bogus-model")

    model = base.get_model(team=True)

    assert model.id == base._FALLBACK_MODEL_ID.split(":", 1)[1]
    assert "falling back" in caplog.text


# ---------------------------------------------------------------------------
# Resolver: team-member / team-leader role variants
# ---------------------------------------------------------------------------


def test_team_and_leader_inherit_base_by_default() -> None:
    """One configured model flows to everything: with no override set, the
    team-member and team-leader defaults equal the base model."""
    import os

    from agents.config import (
        DEFAULT_LEADER_MODEL_ID,
        DEFAULT_MODEL_ID,
        DEFAULT_TEAM_MODEL_ID,
    )

    # These constants are computed at import; only meaningful when no override
    # env is active (the CI default). Skip if one is exported locally.
    if not os.environ.get("IXORA_TEAM_MODEL"):
        assert DEFAULT_TEAM_MODEL_ID == DEFAULT_MODEL_ID
    if not os.environ.get("IXORA_LEADER_MODEL"):
        assert DEFAULT_LEADER_MODEL_ID == DEFAULT_MODEL_ID


def test_get_model_leader_uses_the_pinned_leader_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "PINNED_LEADER_MODEL_ID", "anthropic:claude-opus-4-1")

    model = base.get_model(leader=True)

    assert model.id == "claude-opus-4-1"


def test_get_model_team_uses_the_pinned_team_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "PINNED_TEAM_MODEL_ID", "anthropic:claude-haiku-4-5")

    model = base.get_model(team=True)

    assert model.id == "claude-haiku-4-5"


def test_per_agent_leader_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """A per-agent leader_model key (keyed by team id) beats the default."""
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(
        base,
        "AGENT_OVERRIDES",
        {"ibmi-team": {"leader_model": "anthropic:claude-opus-4-1"}},
    )

    model = base.get_model(agent_id="ibmi-team", leader=True)

    assert model.id == "claude-opus-4-1"


def test_per_agent_team_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(
        base,
        "AGENT_OVERRIDES",
        {"sysadmin": {"team_model": "anthropic:claude-haiku-4-5"}},
    )

    model = base.get_model(agent_id="sysadmin", team=True)

    assert model.id == "claude-haiku-4-5"


def test_bad_default_leader_model_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "PINNED_LEADER_MODEL_ID", "bogus-model")

    model = base.get_model(leader=True)

    assert model.id == base._FALLBACK_MODEL_ID.split(":", 1)[1]
    assert "falling back" in caplog.text


# ---------------------------------------------------------------------------
# The platform default: which models follow it, and the stored default
# ---------------------------------------------------------------------------


@pytest.fixture
def stored_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "DEFAULT_MODEL_ID", "anthropic:claude-env")
    monkeypatch.setattr(base, "_stored_default", None)


def test_only_models_built_from_the_default_follow_it(
    stored_default: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base, "PINNED_TEAM_MODEL_ID", "anthropic:claude-team")
    monkeypatch.setattr(
        base, "AGENT_OVERRIDES", {"sysadmin": {"model": "anthropic:claude-yaml"}}
    )

    assert base.on_default(base.get_model())
    assert base.on_default(base.get_model(leader=True))  # not pinned
    assert not base.on_default(base.get_model(team=True))  # pinned
    assert not base.on_default(base.get_model("anthropic:claude-env"))
    assert not base.on_default(base.get_model(agent_id="sysadmin"))


def test_a_stored_default_builds_every_unpinned_default(
    stored_default: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base, "PINNED_LEADER_MODEL_ID", "anthropic:claude-leader")
    base.use_stored_default("anthropic:claude-stored")

    assert base.get_model().id == "claude-stored"
    assert base.get_model(team=True).id == "claude-stored"
    assert base.get_model(leader=True).id == "claude-leader"

    base.use_stored_default(None)

    assert base.get_model().id == "claude-env"
