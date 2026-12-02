"""``agents.base.get_embedder``: the provider-to-class lookup, the
``provider:model`` split, credentials tagging, missing packages and
dimensions. Nothing here reaches the network: test embeddings are faked."""

from __future__ import annotations

import importlib
import logging
from typing import Any

import pytest

from agents import base
from config import settings
from config.models import EndpointConfig


def _tag(embedder: object) -> str | None:
    return getattr(embedder, "_ixora_provider", None)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, no_provider_env: None) -> list[Any]:
    """No database, no endpoints, and a fake test embedding of 512 dimensions
    (the embedders it was called with are returned)."""
    import db.engine

    def _refuse() -> None:
        raise AssertionError("building an embedder opened the database")

    probed: list[Any] = []

    def _probe(embedder: Any) -> int:
        probed.append(embedder)
        return 512

    monkeypatch.setattr(db.engine, "get_engine", _refuse)
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(base, "probe_dimensions", _probe)
    monkeypatch.setattr(base, "_probed", {})
    for name in ("VLLM_BASE_URL", "VLLM_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return probed


@pytest.mark.parametrize(
    ("model", "cls", "dimensions"),
    [
        ("openai:text-embedding-3-small", "OpenAIEmbedder", 1536),
        ("openai:text-embedding-3-large", "OpenAIEmbedder", 3072),
        ("azure-openai:text-embedding-3-small", "AzureOpenAIEmbedder", 1536),
        ("google:gemini-embedding-001", "GeminiEmbedder", 1536),
        ("cohere:embed-english-v3.0", "CohereEmbedder", 1024),
        ("aws-bedrock:cohere.embed-multilingual-v3", "AwsBedrockEmbedder", 1024),
        ("ollama:nomic-embed-text", "OllamaEmbedder", 768),
        ("ollama:mxbai-embed-large", "OllamaEmbedder", 1024),
        ("vllm:intfloat/e5-small", "OpenAILikeEmbedder", 512),
        ("openrouter:openai/text-embedding-3-small", "OpenAILikeEmbedder", 512),
        ("gpu-box:bge-m3", "OpenAILikeEmbedder", 512),
    ],
)
def test_each_provider_gets_its_class_and_dimensions(
    model: str, cls: str, dimensions: int
) -> None:
    embedder = base.get_embedder(model)

    assert type(embedder).__name__ == cls
    assert embedder.dimensions == dimensions
    assert getattr(embedder, base.EMBEDDER_MODEL) == model


def test_the_default_is_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "EMBEDDING_MODEL", "ollama:all-minilm")

    embedder = base.get_embedder()

    assert (embedder.id, embedder.dimensions) == ("all-minilm", 384)


def test_the_provider_is_split_off_at_the_first_colon() -> None:
    embedder = base.get_embedder("ollama:nomic-embed-text:latest")

    assert embedder.id == "nomic-embed-text:latest"
    assert embedder.dimensions == 768


@pytest.mark.parametrize("model", ["text-embedding-3-small", "openai:", ":x"])
def test_a_model_without_a_provider_is_refused(model: str) -> None:
    with pytest.raises(ValueError, match="must be provider:model"):
        base.get_embedder(model)


@pytest.mark.parametrize("provider", ["together", "fireworks", "azure", "Bad Name"])
def test_an_unsupported_provider_is_refused(provider: str) -> None:
    with pytest.raises(ValueError, match="Unsupported embedding provider"):
        base.get_embedder(f"{provider}:m")


@pytest.mark.parametrize(
    ("provider", "variable"),
    [("openai", "OPENAI_API_KEY"), ("google", "GOOGLE_API_KEY")],
)
def test_a_builtin_embedder_is_tagged_unless_the_environment_holds_it(
    monkeypatch: pytest.MonkeyPatch, provider: str, variable: str
) -> None:
    assert _tag(base.get_embedder(f"{provider}:m")) == provider

    monkeypatch.setenv(variable, "env-key")
    assert _tag(base.get_embedder(f"{provider}:m")) is None


def test_openrouter_is_tagged_unless_the_environment_holds_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder = base.get_embedder("openrouter:openai/text-embedding-3-small")
    assert _tag(embedder) == "openrouter"
    assert embedder.base_url == "https://openrouter.ai/api/v1"

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    embedder = base.get_embedder("openrouter:openai/text-embedding-3-small")
    assert (_tag(embedder), embedder.api_key) == (None, "or-key")


def test_a_stored_openai_compatible_provider_is_tagged() -> None:
    assert _tag(base.get_embedder("gpu-box:bge-m3")) == "gpu-box"


@pytest.mark.parametrize(
    "model", ["ollama:nomic-embed-text", "cohere:embed-english-v3.0", "vllm:m"]
)
def test_environment_only_providers_are_untagged(model: str) -> None:
    assert _tag(base.get_embedder(model)) is None


def test_vllm_reads_its_server_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VLLM_BASE_URL", "http://gpu.acmedev:8000/v1")
    monkeypatch.setenv("VLLM_API_KEY", "v-key")

    embedder = base.get_embedder("vllm:m")

    assert (embedder.base_url, embedder.api_key) == (
        "http://gpu.acmedev:8000/v1",
        "v-key",
    )


def test_openai_compatible_embedders_never_ask_for_dimensions() -> None:
    from openai import omit

    embedder = base.get_embedder("gpu-box:bge-m3")

    assert embedder.request_params == {"dimensions": omit}


def test_a_missing_package_names_the_provider_and_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = importlib.import_module

    def _import(name: str, *args: Any) -> Any:
        if name == "agno.knowledge.embedder.cohere":
            raise ImportError("`cohere` not installed")
        return real(name, *args)

    monkeypatch.setattr(importlib, "import_module", _import)

    with pytest.raises(
        ValueError,
        match="Embedding provider 'cohere' needs the Python package 'cohere'",
    ):
        base.get_embedder("cohere:embed-english-v3.0")


def test_a_test_embedding_runs_once_per_model(offline: list[Any]) -> None:
    base.get_embedder("gpu-box:bge-m3")
    base.get_embedder("gpu-box:bge-m3")
    base.get_embedder("gpu-box:bge-large")

    assert [e.id for e in offline] == ["bge-m3", "bge-large"]


def test_a_known_model_needs_no_test_embedding(offline: list[Any]) -> None:
    base.get_embedder("ollama:nomic-embed-text")
    base.get_embedder("openai:text-embedding-3-small")

    assert offline == []


def test_a_failed_test_embedding_warns_and_keeps_the_class_default(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _down(embedder: Any) -> int:
        raise ConnectionError("connection refused")

    monkeypatch.setattr(base, "probe_dimensions", _down)

    with caplog.at_level(logging.WARNING):
        embedder = base.get_embedder("ollama:some-new-model")

    assert embedder.dimensions == 4096
    assert getattr(embedder, base.DIMENSIONS_UNKNOWN) is True
    assert "did not answer a test embedding" in caplog.text
    assert "connection refused" in caplog.text
    assert base._probed == {}


def test_an_endpoint_name_wins_over_a_named_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings.models, "endpoints", {"ollama": EndpointConfig(base_url="http://x/v1")}
    )

    embedder = base.get_embedder("ollama:nomic-embed-text")

    assert type(embedder).__name__ == "OpenAILikeEmbedder"
    assert embedder.base_url == "http://x/v1"


def test_an_endpoint_on_a_known_class_name_is_still_probed(
    monkeypatch: pytest.MonkeyPatch, offline: list[Any]
) -> None:
    # An endpoint named like a provider whose class knows its dimensions is
    # an OpenAI-compatible server: its model is probed.
    monkeypatch.setattr(
        settings.models, "endpoints", {"openai": EndpointConfig(base_url="http://x/v1")}
    )

    embedder = base.get_embedder("openai:bge-m3")

    assert (type(embedder).__name__, embedder.dimensions) == ("OpenAILikeEmbedder", 512)
    assert len(offline) == 1
