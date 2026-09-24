"""Provider names, reserved names, environment providers and URLs."""

from __future__ import annotations

import pytest

from config import settings
from config.models import EndpointConfig
from providers import kinds


@pytest.mark.parametrize("name", ["a", "vllm-lab", "my_gw2", "x" * 32])
def test_valid_names(name: str) -> None:
    assert kinds.NAME_RE.match(name)


@pytest.mark.parametrize("name", ["", "1abc", "Upper", "has space", "a:b", "x" * 33])
def test_invalid_names(name: str) -> None:
    assert not kinds.NAME_RE.match(name)


@pytest.mark.parametrize(
    "name",
    ["azure", "llama", "vertexai", "ollama", "vllm", "custom", "openai-compatible"],
)
def test_reserved_names(name: str) -> None:
    assert kinds.is_reserved(name)


@pytest.mark.parametrize("name", ["anthropic", "openai", "google", "vllm-lab"])
def test_allowed_names(name: str) -> None:
    assert not kinds.is_reserved(name)


def test_an_agno_name_explains_the_openai_compatible_route() -> None:
    assert kinds.reserved_detail("ollama") == (
        "'ollama' is an agno provider: models 'ollama:<id>' use agno's own class "
        "and environment variables. To reach such a server through the API, add "
        "an OpenAI-compatible provider under another name at its /v1 URL."
    )


def test_the_kind_comes_from_the_name() -> None:
    assert [kinds.kind(n) for n in ("anthropic", "openai", "google", "vllm-lab")] == [
        "anthropic",
        "openai",
        "google",
        "openai-compatible",
    ]


@pytest.mark.parametrize(
    ("provider", "variable"),
    [(p, v) for p, variables in kinds.ENV_VARIABLES.items() for v in variables],
)
def test_each_variable_makes_an_environment_provider(
    provider: str,
    variable: str,
    no_provider_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not kinds.is_environment_provider(provider)

    monkeypatch.setenv(variable, "")
    assert not kinds.is_environment_provider(provider)  # empty is unset

    monkeypatch.setenv(variable, "set")
    assert kinds.is_environment_provider(provider)
    assert kinds.environment_variables(provider) == [variable]
    assert variable in kinds.environment_detail(provider)


def test_endpoint_names_are_environment_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings.models, "endpoints", {"mygw": EndpointConfig(base_url="http://x/v1")}
    )

    assert kinds.is_environment_provider("mygw")
    assert not kinds.is_environment_provider("vllm-lab")
    assert kinds.environment_detail("mygw") == (
        "Provider 'mygw' is set in the instance environment (IXORA_ENDPOINTS); "
        "change it there and restart the instance."
    )


def test_effective_urls() -> None:
    assert kinds.effective_base_url("anthropic", None) == "https://api.anthropic.com"
    assert kinds.effective_base_url("openai", None) == "https://api.openai.com/v1"
    assert kinds.effective_base_url("google", None) == (
        "https://generativelanguage.googleapis.com"
    )
    assert kinds.effective_base_url("vllm-lab", "http://gpu:8000/v1") == (
        "http://gpu:8000/v1"
    )
    with pytest.raises(ValueError):
        kinds.effective_base_url("vllm-lab", None)
