"""The catalog (environment entries, then rows), ``provider_source``, and
model resolution (D8): override → manifest hint in the catalog → default."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

import runtime.models as models_mod
from config import settings
from config.models import EndpointConfig
from runtime.models import (
    CatalogEntry,
    ModelNotInCatalog,
    ModelUnavailable,
    ModelWiring,
    catalog_entries,
    catalog_model,
    model_ref,
    provider_source,
    stored_model,
    swap_model,
)

CATALOG = ["anthropic:claude-default", "anthropic:claude-fast", "openai:gpt-x"]


class _Wiring(ModelWiring):
    """ModelWiring with the stored override in memory instead of Postgres."""

    def __init__(self, override: str | None = None) -> None:
        super().__init__()
        self._override = override

    def override(self, agent_id: str) -> str | None:
        return self._override


@pytest.fixture(autouse=True)
def _catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(CATALOG))
    monkeypatch.setattr(models_mod, "default_model_id", lambda: CATALOG[0])


@pytest.mark.parametrize(
    ("override", "hint", "resolved"),
    [
        ("openai:gpt-x", "anthropic:claude-fast", ("openai:gpt-x", "override")),
        (None, "anthropic:claude-fast", ("anthropic:claude-fast", "manifest")),
        (None, "anthropic:not-offered", ("anthropic:claude-default", "default")),
        (None, None, ("anthropic:claude-default", "default")),
    ],
)
def test_resolution_order(
    override: str | None, hint: str | None, resolved: tuple[str, str]
) -> None:
    assert _Wiring(override).resolve("order-holds", hint) == resolved


def test_catalog_model_names_the_admin_command() -> None:
    with pytest.raises(ModelUnavailable) as refused:
        catalog_model("openai:elsewhere")

    assert str(refused.value) == (
        "Model 'openai:elsewhere' is not in this instance's catalog. An admin can "
        "add it with 'ixora models add openai:elsewhere', or choose one of: "
        + ", ".join(CATALOG)
    )


def test_set_refuses_a_model_outside_the_catalog() -> None:
    with pytest.raises(ModelUnavailable, match="not in this instance's catalog"):
        ModelWiring().set(SimpleNamespace(id=None), "a", "anthropic:elsewhere")  # type: ignore[arg-type]


def test_set_refuses_a_catalog_model_that_does_not_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(model_id: str) -> Any:
        raise ValueError("no such provider")

    monkeypatch.setattr(models_mod, "build_model", _broken)
    with pytest.raises(ModelUnavailable, match="cannot be built: no such provider"):
        ModelWiring().set(SimpleNamespace(id=None), "a", "openai:gpt-x")  # type: ignore[arg-type]


def _manifest_config(**stamp: Any) -> dict[str, Any]:
    return {
        "model": {"id": "claude-default", "provider": "Anthropic"},
        "metadata": {"ixora": {"managed_by": "manifest", **stamp}},
        "ixora_definition": {"id": "order-holds"},
    }


def test_stored_model_builds_the_resolved_manifest_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str | None]] = []

    class _Recording(_Wiring):
        def candidates(self, agent_id: str, hint: str | None) -> Any:
            seen.append((agent_id, hint))
            return [("openai:gpt-x", "override"), (CATALOG[0], "default")]

    monkeypatch.setattr(models_mod, "get_model_wiring", lambda: _Recording())
    monkeypatch.setattr(models_mod, "build_model", lambda m: f"live {m}")
    config = _manifest_config(model_hint="anthropic:claude-fast")

    assert stored_model(config) == "live openai:gpt-x"
    assert seen == [("order-holds", "anthropic:claude-fast")]


def test_stored_model_takes_the_first_candidate_that_builds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _build(model_id: str) -> str:
        if model_id == "ibm:granite":
            raise ImportError("ibm_watsonx_ai is not installed")
        return f"live {model_id}"

    monkeypatch.setattr(models_mod, "get_model_wiring", lambda: _Wiring("ibm:granite"))
    monkeypatch.setattr(models_mod, "build_model", _build)

    assert stored_model(_manifest_config()) == f"live {CATALOG[0]}"


def test_candidates_list_override_hint_default() -> None:
    assert _Wiring("openai:gpt-x").candidates("a", "anthropic:claude-fast") == [
        ("openai:gpt-x", "override"),
        ("anthropic:claude-fast", "manifest"),
        (CATALOG[0], "default"),
    ]


@pytest.mark.parametrize(
    ("model", "built"),
    [
        ({"id": "claude-x", "provider": "Anthropic"}, "anthropic:claude-x"),
        ({"id": "llama", "provider": "vllm-lab"}, "vllm-lab:llama"),
        ({"id": "m", "provider": "mygw"}, "mygw:m"),
        ({"id": "llama3", "provider": "Ollama"}, None),  # agno's own
        # A custom provider, by agno's provider and name: xiaomi's class
        # reports "xiaomi mimo", and CometAPI's reports "OpenAI".
        ({"id": "deepseek-chat", "provider": "DeepSeek"}, "deepseek:deepseek-chat"),
        ({"id": "mimo", "provider": "xiaomi mimo", "name": "MiMo"}, "xiaomi:mimo"),
        ({"id": "gpt", "provider": "OpenAI", "name": "CometAPI"}, "cometapi:gpt"),
        # A provider:id string reads as the dict: ixora builds it, so it gets
        # the instance's stored provider key.
        ("anthropic:claude-x", "anthropic:claude-x"),
        ("Anthropic : claude-x", "anthropic:claude-x"),
        ("ollama:llama3", None),  # agno's own
    ],
)
def test_stored_model_of_other_configs(
    monkeypatch: pytest.MonkeyPatch, model: dict[str, str] | str, built: str | None
) -> None:
    monkeypatch.setattr(
        settings.models, "endpoints", {"mygw": EndpointConfig(base_url="http://x")}
    )
    monkeypatch.setattr(models_mod, "build_model", lambda m: m)
    # Each model is in the catalog (F34 refuses one that is not).
    monkeypatch.setattr(
        models_mod, "catalog_model_ids", lambda: [built or "ollama:llama3"]
    )

    assert stored_model({"model": model}) == built


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"model": "ollama:claude-x"},
        {"model": {"provider": "Anthropic"}},
        {"metadata": {"ixora": {"managed_by": "manifest"}}, "ixora_definition": {}},
    ],
)
def test_stored_model_leaves_configs_without_a_model_dict_alone(
    monkeypatch: pytest.MonkeyPatch, config: dict[str, Any]
) -> None:
    # A provider:id string of an agno provider is checked against the catalog
    # (F34), then left to agno; this one is in it.
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["ollama:claude-x"])
    assert stored_model(config) is None


@pytest.mark.parametrize(
    "model",
    [
        {"id": "claude-pricey", "provider": "Anthropic"},
        {"id": "llama3", "provider": "Ollama"},
        {"id": "gpt", "provider": "OpenAI", "name": "CometAPI"},
        {"id": "gpt-x", "name": "OpenAIChat"},
        "Anthropic : claude-pricey",
    ],
)
def test_stored_model_outside_the_catalog_is_refused(
    monkeypatch: pytest.MonkeyPatch, model: Any
) -> None:
    """F34: a non-manifest config's model must be in the catalog; it is never
    built, and nothing falls back to the default."""
    built: list[str] = []
    monkeypatch.setattr(models_mod, "build_model", built.append)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["openai:gpt-4o"])

    with pytest.raises(ModelNotInCatalog, match="not in this instance's catalog"):
        stored_model({"model": model})
    assert built == []


def test_model_ref() -> None:
    assert model_ref(SimpleNamespace(provider="Anthropic", id="claude-x")) == (
        "anthropic:claude-x"
    )
    assert model_ref({"provider": "IBM", "id": "granite"}) == "ibm:granite"
    assert model_ref("openai:gpt-x") == "openai:gpt-x"
    assert model_ref(None) is None


def test_swap_model_resyncs_a_pinned_memory_manager() -> None:
    manager = SimpleNamespace(model="old")
    agent = SimpleNamespace(model="old", memory_manager=manager)
    swap_model(agent, "new")
    assert (agent.model, manager.model) == ("new", "new")

    unpinned = SimpleNamespace(model=None)
    agent = SimpleNamespace(model="old", memory_manager=unpinned)
    swap_model(agent, "new")
    assert unpinned.model is None


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------

AT = datetime(2026, 9, 24, tzinfo=UTC)


class _Engine:
    """Answers the catalog query with ``rows``."""

    def __init__(self, rows: list[tuple[str, str | None, datetime]]) -> None:
        self.rows = rows

    @contextmanager
    def connect(self):  # type: ignore[no-untyped-def]
        yield SimpleNamespace(
            execute=lambda query: SimpleNamespace(all=lambda: list(self.rows))
        )


def test_catalog_entries_order_dedupe_and_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        models_mod,
        "_default_model_ids",
        lambda: ["anthropic:a", "anthropic:a", "anthropic:lead"],
    )
    monkeypatch.setattr(settings.models, "configured_models", "openai:x,anthropic:a")
    engine = _Engine(
        [("openai:x", "admin", AT), ("vllm-lab:y", "alice", AT), ("google:z", None, AT)]
    )

    entries = catalog_entries(engine)  # type: ignore[arg-type]

    assert entries == [
        CatalogEntry("anthropic:a", "environment"),
        CatalogEntry("anthropic:lead", "environment"),
        CatalogEntry("openai:x", "environment"),
        CatalogEntry("vllm-lab:y", "api", "alice", AT),
        CatalogEntry("google:z", "api", None, AT),
    ]
    assert (entries[3].provider, entries[3].id) == ("vllm-lab", "y")


@pytest.mark.parametrize(
    ("prefix", "source"),
    [
        ("anthropic", "environment"),  # ANTHROPIC_API_KEY is set
        ("mygw", "environment"),  # an IXORA_ENDPOINTS name
        ("openai", "api"),  # a stored row
        ("vllm-lab", "api"),
        ("ollama", "agno"),
        ("google", None),
        ("deepseek", "environment"),  # DEEPSEEK_API_KEY is set
        ("xai", "api"),
        ("together", None),  # a custom provider no admin added yet
        ("nowhere", None),
    ],
)
def test_provider_source(
    monkeypatch: pytest.MonkeyPatch,
    no_provider_env: None,
    prefix: str,
    source: str | None,
) -> None:
    import providers.service as service_mod

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    monkeypatch.setattr(
        settings.models, "endpoints", {"mygw": EndpointConfig(base_url="http://x")}
    )
    stored = SimpleNamespace(snapshot=lambda: {"openai": 1, "vllm-lab": 2, "xai": 3})
    monkeypatch.setattr(service_mod, "get_providers_service", lambda: stored)

    assert provider_source(prefix) == source
