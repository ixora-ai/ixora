"""Tagged models get their stored provider's key on every client getter
(``providers.refresh``), with a fake providers service."""

from __future__ import annotations

import copy
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from agno.exceptions import ModelAuthenticationError
from agno.knowledge.embedder.openai import OpenAIEmbedder
from agno.models.anthropic import Claude
from agno.models.google import Gemini
from agno.models.openai import OpenAIChat, OpenAIResponses
from agno.os.manager.linked_work import _delivers

import agents.base  # noqa: F401 — installs the getter wrappers
import providers.service as service_mod
from providers.refresh import tag
from providers.service import Credential
from vault import VaultError

VLLM_URL = "http://gpu.acmedev:8000/v1"


class _Service:
    """What the getters ask the providers service."""

    def __init__(self) -> None:
        self.credentials: dict[str, Credential] = {}
        self.error: Exception | None = None
        self.calls: list[str] = []

    def put(
        self, name: str, kind: str, url: str, key: str | None, version: int = 1
    ) -> Credential:
        previous = self.credentials.get(name)
        cred = Credential(
            provider_id=previous.provider_id if previous else uuid4(),
            name=name,
            kind=kind,
            version=version,
            base_url=url,
            api_key=None if key is None else SecretStr(key),
        )
        self.credentials[name] = cred
        return cred

    def credential(self, name: str) -> Credential | None:
        self.calls.append(name)
        if self.error is not None:
            raise self.error
        return self.credentials.get(name)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch, no_provider_env: None) -> _Service:
    fake = _Service()
    monkeypatch.setattr(service_mod, "get_providers_service", lambda: fake)
    return fake


def test_an_untagged_model_never_asks_the_service(service: _Service) -> None:
    model = Claude(id="claude-x", api_key="sk-env-held")

    model.get_client()
    OpenAIEmbedder(api_key="sk-env").client  # noqa: B018

    assert service.calls == []


def test_a_tagged_claude_gets_the_key_and_url(service: _Service) -> None:
    service.put("anthropic", "anthropic", "https://api.anthropic.com", "sk-ant-1")
    model = tag(Claude(id="claude-x"), "anthropic")

    client = model.get_client()

    assert model.api_key == "sk-ant-1"
    assert model.auth_token is None
    assert model.client_params == {"base_url": "https://api.anthropic.com"}
    assert client.api_key == "sk-ant-1"
    assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"


def test_a_new_version_drops_the_cached_client_without_closing_it(
    service: _Service,
) -> None:
    service.put("anthropic", "anthropic", "https://api.anthropic.com", "k1")
    model = tag(Claude(id="claude-x"), "anthropic")
    first = model.get_client()
    first_async = model.get_async_client()

    service.put("anthropic", "anthropic", "https://api.anthropic.com", "k2", 2)
    second = model.get_client()

    assert second is not first and second.api_key == "k2"
    assert not first.is_closed()
    assert model.get_async_client() is not first_async


def test_the_same_credential_applies_once(service: _Service) -> None:
    service.put("anthropic", "anthropic", "https://api.anthropic.com", "k1")
    model = tag(Claude(id="claude-x"), "anthropic")
    first = model.get_client()
    model.api_key = "changed-by-hand"  # a second apply would overwrite it

    assert model.get_client() is first
    assert model.api_key == "changed-by-hand"


def test_a_missing_provider_names_the_add_command(service: _Service) -> None:
    model = tag(Claude(id="claude-x"), "anthropic")

    with pytest.raises(ModelAuthenticationError) as refused:
        model.get_client()

    assert str(refused.value) == (
        "Model provider 'anthropic' is not configured on this instance. An admin "
        "adds it with: ixora models providers add anthropic"
    )


def test_an_unreadable_key_raises(service: _Service) -> None:
    service.error = VaultError("failed to decrypt")
    model = tag(OpenAIChat(id="m", api_key="sk-not-required"), "vllm-lab")

    with pytest.raises(ModelAuthenticationError, match="stored key cannot be read"):
        model.get_client()


@pytest.mark.parametrize("key", ["sk-vllm", None])
def test_an_openai_compatible_model_never_gets_the_environment_key(
    service: _Service, monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    service.put("vllm-lab", "openai-compatible", VLLM_URL, key)
    model = tag(OpenAIChat(id="m", api_key="sk-not-required"), "vllm-lab")

    client = model.get_client()
    async_client = model.get_async_client()

    expected = key or "sk-not-required"
    assert model.api_key == expected
    assert (client.api_key, async_client.api_key) == (expected, expected)
    assert str(client.base_url).rstrip("/") == VLLM_URL


def test_openai_compatible_clients_do_not_follow_redirects(service: _Service) -> None:
    service.put("vllm-lab", "openai-compatible", VLLM_URL, None)
    model = tag(OpenAIChat(id="m", api_key="sk-not-required"), "vllm-lab")

    assert model.get_client()._client.follow_redirects is False
    assert model.get_async_client()._client.follow_redirects is False


def test_openai_responses_gets_the_openai_url(service: _Service) -> None:
    service.put("openai", "openai", "https://api.openai.com/v1", "sk-oa")
    model = tag(OpenAIResponses(id="gpt-x"), "openai")

    client = model.get_client()

    assert client.api_key == "sk-oa"
    assert str(client.base_url) == "https://api.openai.com/v1/"
    # Left unset: agno reads a set base_url as another endpoint, and then
    # sends Ixora Assistant no linked-work block and no finished-work report.
    assert (model.api_key, model.base_url) == ("sk-oa", None)
    assert _delivers(model)


@pytest.mark.parametrize("value", ["http://elsewhere.acmedev/v1", ""])
def test_openai_keeps_its_url_when_the_environment_would_move_it(
    service: _Service, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """With OPENAI_BASE_URL present, even empty, the OpenAI client would read
    it for an unset base_url: the built-in URL stays explicit."""
    service.put("openai", "openai", "https://api.openai.com/v1", "sk-oa")
    model = tag(OpenAIResponses(id="gpt-x"), "openai")
    monkeypatch.setenv("OPENAI_BASE_URL", value)

    client = model.get_client()

    assert model.base_url == "https://api.openai.com/v1"
    assert str(client.base_url) == "https://api.openai.com/v1/"


@pytest.mark.parametrize(
    ("model_id", "url", "variable"),
    [
        ("deepseek:deepseek-chat", "https://api.deepseek.com", "DEEPSEEK_API_KEY"),
        ("xai:grok-4", "https://api.x.ai/v1", "XAI_API_KEY"),
        # A class on OpenAIResponses: the openai getters serve it too.
        ("ramp:auto", "https://api.router.com/v1", "RAMP_ROUTER_API_KEY"),
    ],
)
def test_a_custom_model_gets_its_stored_key_never_agnos_variable(
    service: _Service,
    monkeypatch: pytest.MonkeyPatch,
    model_id: str,
    url: str,
    variable: str,
) -> None:
    from agno.models.utils import get_model

    name = model_id.split(":", 1)[0]
    monkeypatch.setenv(variable, "sk-env")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    service.put(name, "custom", url, "sk-stored-1")
    model = tag(get_model(model_id), name)

    client, async_client = model.get_client(), model.get_async_client()
    assert (client.api_key, async_client.api_key) == ("sk-stored-1", "sk-stored-1")
    assert str(client.base_url).rstrip("/") == url

    service.put(name, "custom", url, "sk-stored-2", 2)
    assert model.get_client().api_key == "sk-stored-2"
    assert model.get_async_client().api_key == "sk-stored-2"
    assert not client.is_closed()


def test_gemini_gets_the_key_and_not_vertex(service: _Service) -> None:
    service.put(
        "google", "google", "https://generativelanguage.googleapis.com", "g-key"
    )
    model = tag(Gemini(id="gemini-x", vertexai=True), "google")

    model.get_client()

    assert (model.api_key, model.vertexai) == ("g-key", False)


def test_the_embedder_clients_are_refreshed(service: _Service) -> None:
    service.put("openai", "openai", "https://api.openai.com/v1", "sk-1")
    embedder = tag(OpenAIEmbedder(), "openai")

    sync_client, async_client = embedder.client, embedder.aclient
    assert (sync_client.api_key, async_client.api_key) == ("sk-1", "sk-1")
    assert embedder.base_url == "https://api.openai.com/v1"

    service.put("openai", "openai", "https://api.openai.com/v1", "sk-2", 2)
    assert embedder.client is not sync_client
    assert (embedder.client.api_key, embedder.aclient.api_key) == ("sk-2", "sk-2")


def test_an_openai_compatible_embedder_gets_its_key_url_and_no_redirects(
    service: _Service,
) -> None:
    from agno.knowledge.embedder.openai_like import OpenAILikeEmbedder

    service.put("gpu-box", "openai-compatible", VLLM_URL, None)
    embedder = tag(OpenAILikeEmbedder(id="bge-m3", base_url=""), "gpu-box")

    client, aclient = embedder.client, embedder.aclient

    assert str(client.base_url).rstrip("/") == VLLM_URL
    assert client.api_key == "sk-not-required"
    assert client._client.follow_redirects is False
    assert aclient._client.follow_redirects is False


def test_a_custom_provider_embedder_gets_the_stored_key(service: _Service) -> None:
    from agno.knowledge.embedder.openai_like import OpenAILikeEmbedder

    service.put("openrouter", "custom", "https://openrouter.ai/api/v1", "or-1")
    embedder = tag(OpenAILikeEmbedder(id="m", base_url="x"), "openrouter")

    assert embedder.client.api_key == "or-1"
    assert str(embedder.client.base_url).rstrip("/") == "https://openrouter.ai/api/v1"


def test_the_gemini_embedder_gets_the_key_and_not_vertex(service: _Service) -> None:
    from agno.knowledge.embedder.google import GeminiEmbedder

    service.put("google", "google", "https://generativelanguage.googleapis.com", "g-1")
    embedder = tag(GeminiEmbedder(vertexai=True), "google")

    first = embedder.client
    assert (embedder.api_key, embedder.vertexai) == ("g-1", False)
    assert embedder.aclient is first

    service.put(
        "google", "google", "https://generativelanguage.googleapis.com", "g-2", 2
    )
    assert embedder.client is not first
    assert embedder.api_key == "g-2"


def test_a_deep_copy_keeps_the_tag_and_rebuilds_with_the_current_key(
    service: _Service,
) -> None:
    service.put("anthropic", "anthropic", "https://api.anthropic.com", "k1")
    model = tag(Claude(id="claude-x"), "anthropic")
    model.get_client()
    service.put("anthropic", "anthropic", "https://api.anthropic.com", "k2", 2)

    copied: Any = copy.deepcopy(model)

    assert copied._ixora_provider == "anthropic"
    assert copied.client is None
    assert copied.get_client().api_key == "k2"
