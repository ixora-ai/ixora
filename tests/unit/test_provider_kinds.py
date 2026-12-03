"""Provider names, reserved names, custom providers, environment providers
and URLs."""

from __future__ import annotations

import importlib
import inspect

import pytest
from agno.models.utils import MODEL_PROVIDER_CLASSES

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
    names = ("anthropic", "openai", "google", "deepseek", "vllm-lab")
    assert [kinds.kind(n) for n in names] == [
        "anthropic",
        "openai",
        "google",
        "custom",
        "openai-compatible",
    ]


# The custom providers of this image and agno's key variable for each. A new
# agno provider, or a new SDK in the image, changes this list: check that the
# class takes one key before accepting it.
CUSTOM = {
    "aimlapi": "AIMLAPI_API_KEY",
    "cometapi": "COMETAPI_KEY",
    "dashscope": "DASHSCOPE_API_KEY",
    "deepinfra": "DEEPINFRA_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
    "flexai": "FLEXAI_API_KEY",
    "heabsy": "HEABSY_API_KEY",
    "inception": "INCEPTION_API_KEY",
    "internlm": "INTERNLM_API_KEY",
    "minimax": "MINIMAX_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
    "n1n": "N1N_API_KEY",
    "nebius": "NEBIUS_API_KEY",
    "neosantara": "NEOSANTARA_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "perplexity": "PERPLEXITY_API_KEY",
    "ramp": "RAMP_ROUTER_API_KEY",
    "requesty": "REQUESTY_API_KEY",
    "sambanova": "SAMBANOVA_API_KEY",
    "sarvam": "SARVAM_API_KEY",
    "siliconflow": "SILICONFLOW_API_KEY",
    "synthorai": "SYNTHORAI_API_KEY",
    "together": "TOGETHER_API_KEY",
    "tokenlab": "TOKENLAB_API_KEY",
    "trustedrouter": "TRUSTEDROUTER_API_KEY",
    "vercel": "V0_API_KEY",
    "xai": "XAI_API_KEY",
    "xiaomi": "MIMO_API_KEY",
    "yapi": "YAPI_API_KEY",
}


def test_the_custom_providers_of_this_image() -> None:
    found = kinds.custom_providers()

    assert {name: p.key_variable for name, p in found.items()} == CUSTOM
    assert list(found) == sorted(found)
    assert found["deepseek"].base_url == "https://api.deepseek.com"
    assert found["perplexity"].base_url == "https://api.perplexity.ai"  # no '/'


@pytest.mark.parametrize("name", sorted(CUSTOM))
def test_each_custom_class_reads_its_key_variable(name: str) -> None:
    module, class_name = MODEL_PROVIDER_CLASSES[name]
    source = inspect.getsource(getattr(importlib.import_module(module), class_name))

    assert f'getenv("{CUSTOM[name]}"' in source


@pytest.mark.parametrize(
    "name",
    [
        "ollama",  # local servers: an OpenAI-compatible provider reaches them
        "vllm",
        "lmstudio",
        "llama-cpp",
        "azure-openai",  # more than a key
        "cloudflare",
        "langdb",
        "tuning-engines",  # its URL comes from the environment
        "xai-responses",  # its own client getters
        "openrouter-responses",  # reads openrouter's key
        "openai-chat",  # the built-in openai
        "groq",  # its SDK is not in the image
    ],
)
def test_other_agno_providers_are_not_custom(name: str) -> None:
    assert not kinds.is_custom(name)
    assert kinds.is_reserved(name)


def test_a_custom_name_is_allowed_and_its_agno_alias_reserved() -> None:
    assert not kinds.is_reserved("deepseek")
    assert not kinds.is_agno_provider("deepseek")
    assert kinds.is_reserved("inceptionlabs")  # agno's alias of inception


def test_a_custom_key_variable_makes_an_environment_provider(
    no_provider_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    assert not kinds.is_environment_provider("deepseek")

    monkeypatch.setenv("DEEPSEEK_API_KEY", "set")
    assert kinds.environment_variables("deepseek") == ["DEEPSEEK_API_KEY"]
    assert kinds.environment_detail("deepseek") == (
        "Provider 'deepseek' is set in the instance environment "
        "(DEEPSEEK_API_KEY); change it there and restart the instance."
    )
    assert not kinds.is_environment_provider("xai")


def test_the_settings_secrets_set_refuses() -> None:
    settings_ = kinds.provider_settings()

    assert settings_["ANTHROPIC_API_KEY"] == "anthropic"
    assert settings_["DEEPSEEK_API_KEY"] == "deepseek"
    assert settings_["MIMO_API_KEY"] == "xiaomi"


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
    assert kinds.effective_base_url("xai", None) == "https://api.x.ai/v1"
    assert kinds.effective_base_url("vllm-lab", "http://gpu:8000/v1") == (
        "http://gpu:8000/v1"
    )
    with pytest.raises(ValueError):
        kinds.effective_base_url("vllm-lab", None)
