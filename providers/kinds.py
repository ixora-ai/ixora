"""Provider names, kinds, URLs, and environment providers.

A provider's name is its model-ID prefix, and its kind comes from the name:

- ``anthropic``, ``openai`` and ``google`` are the built-in providers, with a
  fixed URL and a required key;
- a *custom* provider (:func:`custom_providers`) is one of agno's other
  providers that takes one API key: agno's class builds its models, from its
  own URL, and the key is required;
- any other allowed name is an OpenAI-compatible server, with a ``base_url``
  and an optional key.

The kind is never stored.

An *environment provider* is a built-in or custom provider whose variables
(:data:`ENV_VARIABLES`, a custom provider's key variable) the operator set, or
an ``IXORA_ENDPOINTS`` entry. It is computed on every call, with no cache: the
environment does not change after boot. The environment wins over a stored
provider of the same name.

This module imports nothing from ixora at import time, and agno only inside
functions, so :mod:`vault.env` can import it for the names ``secrets set``
refuses (:func:`provider_settings` and :data:`NETWORK_VARIABLES`). The
``IXORA_ENDPOINTS`` map is read from the settings inside :func:`endpoints`.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import re
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from config.models import EndpointConfig

BUILTIN: tuple[str, ...] = ("anthropic", "openai", "google")
CUSTOM = "custom"
OPENAI_COMPATIBLE = "openai-compatible"

NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# The URL each built-in provider's clients and probe use.
BUILTIN_URLS: dict[str, str] = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "google": "https://generativelanguage.googleapis.com",
}

# Setting any of these to a non-empty value makes the provider an environment
# provider: the SDKs read them even when a key is passed explicitly.
ENV_VARIABLES: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"),
    "openai": ("OPENAI_API_KEY", "OPENAI_BASE_URL"),
    "google": (
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_GEMINI_BASE_URL",
    ),
}
# The variables among them that carry a key, and the one that carries a URL.
KEY_VARIABLES: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
    "openai": ("OPENAI_API_KEY",),
    "google": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
}
BASE_URL_VARIABLES: dict[str, str] = {
    "anthropic": "ANTHROPIC_BASE_URL",
    "openai": "OPENAI_BASE_URL",
    "google": "GOOGLE_GEMINI_BASE_URL",
}

# The built-in providers' settings, mapped to their provider (with the custom
# providers' key variables, the names ``secrets set`` refuses: provider_settings).
BUILTIN_SETTINGS: dict[str, str] = {
    **{name: provider for provider, names in ENV_VARIABLES.items() for name in names},
    "OPENAI_ORG_ID": "openai",
    "OPENAI_PROJECT_ID": "openai",
}
# The variables that change where the API sends requests; refused too.
NETWORK_VARIABLES: frozenset[str] = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
    }
)

# Names that are neither a built-in nor an agno provider but still refused.
_RESERVED = frozenset({CUSTOM, OPENAI_COMPATIBLE})

# agno providers that pass the checks of custom_providers but are not custom
# providers: servers on the caller's own host (an OpenAI-compatible provider
# reaches them), and a variant that reads another provider's key.
_NOT_CUSTOM = frozenset(
    {"llama-cpp", "llmman", "lmstudio", "nexus", "openrouter-responses"}
)
# The variable agno's class reads its key from, where it is not
# ``<NAME>_API_KEY``.
_KEY_VARIABLES: dict[str, str] = {
    "cometapi": "COMETAPI_KEY",
    "ramp": "RAMP_ROUTER_API_KEY",
    "vercel": "V0_API_KEY",
    "xiaomi": "MIMO_API_KEY",
}


@dataclasses.dataclass(frozen=True)
class CustomProvider:
    """An agno provider ixora stores as kind ``custom``."""

    name: str
    # The variable agno's class reads the key from.
    key_variable: str
    # agno's URL for the provider, without a trailing '/'.
    base_url: str


@cache
def custom_providers() -> dict[str, CustomProvider]:
    """The agno providers an admin can add with just an API key, by name.

    Read from agno once per process: the providers of ``agno.models.utils``
    other than the built-ins whose class

    - imports in this image (its SDK is installed);
    - is built on the OpenAI client (``OpenAIChat`` or ``OpenAIResponses``)
      and keeps its client getters, the ones :mod:`providers.refresh` wraps;
    - has a fixed default URL (not one read from the environment).

    That leaves out the providers that need more than a key (AWS, Azure,
    Vertex AI, Cloudflare, LangDB), local servers (Ollama, vLLM) and SDK
    gateways (LiteLLM, Portkey). The key variable follows agno's
    ``<NAME>_API_KEY`` convention, except in :data:`_KEY_VARIABLES`.
    """
    from agno.models.openai import OpenAIChat, OpenAIResponses
    from agno.models.utils import MODEL_PROVIDER_CLASSES

    found: dict[str, CustomProvider] = {}
    for name, (module, class_name) in sorted(MODEL_PROVIDER_CLASSES.items()):
        if name in BUILTIN or name in _NOT_CUSTOM or not NAME_RE.match(name):
            continue
        try:
            cls = getattr(importlib.import_module(module), class_name)
        except ImportError:
            continue
        base = next(
            (b for b in (OpenAIChat, OpenAIResponses) if issubclass(cls, b)), None
        )
        if (
            base is None
            or cls.get_client is not base.get_client
            or cls.get_async_client is not base.get_async_client
        ):
            continue
        url = next(
            (f.default for f in dataclasses.fields(cls) if f.name == "base_url"), None
        )
        if not isinstance(url, str) or not url:
            continue
        variable = _KEY_VARIABLES.get(name, f"{name.upper().replace('-', '_')}_API_KEY")
        found[name] = CustomProvider(name, variable, url.removesuffix("/"))
    return found


def is_custom(name: str) -> bool:
    return name in custom_providers()


def kind(name: str) -> str:
    """``anthropic``, ``openai``, ``google``, ``custom``, or ``openai-compatible``."""
    if name in BUILTIN:
        return name
    return CUSTOM if is_custom(name) else OPENAI_COMPATIBLE


def is_agno_provider(name: str) -> bool:
    """Whether ixora leaves ``name`` to agno: agno resolves it to a model class
    other than the three built-ins, and it is not a custom provider (``ollama``,
    ``vllm``, ``azure``, ``llama``, ``ibm``, ...)."""
    from agno.models.utils import MODEL_PROVIDER_CLASSES, _resolve_provider_key

    key = _resolve_provider_key(name)
    return (
        name not in BUILTIN
        and key in MODEL_PROVIDER_CLASSES
        and key not in BUILTIN
        and not is_custom(name)
    )


def provider_settings() -> dict[str, str]:
    """The model provider settings ``secrets set`` refuses, mapped to their
    provider: the built-ins' (:data:`BUILTIN_SETTINGS`) and each custom
    provider's key variable."""
    return {
        **BUILTIN_SETTINGS,
        **{p.key_variable: p.name for p in custom_providers().values()},
    }


def is_reserved(name: str) -> bool:
    """Whether a provider may not take ``name`` (B5 rule 2)."""
    return name in _RESERVED or is_agno_provider(name)


def reserved_detail(name: str) -> str:
    if is_agno_provider(name):
        return (
            f"'{name}' is an agno provider: models '{name}:<id>' use agno's own "
            "class and environment variables. To reach such a server through "
            "the API, add an OpenAI-compatible provider under another name at "
            "its /v1 URL."
        )
    return f"'{name}' is a reserved provider name"


def effective_base_url(name: str, base_url: str | None) -> str:
    """The URL a provider's key is sent to: the built-in URL, agno's URL for a
    custom provider, or its own."""
    if name in BUILTIN:
        return BUILTIN_URLS[name]
    if is_custom(name):
        return custom_providers()[name].base_url
    if not base_url:
        raise ValueError(f"Provider '{name}' has no base URL")
    return base_url


def _set(variable: str) -> bool:
    return bool(os.environ.get(variable))


def endpoints() -> dict[str, EndpointConfig]:
    """The ``IXORA_ENDPOINTS`` entries, by name."""
    from config import settings

    return settings.models.endpoints


def environment_variables(name: str) -> list[str]:
    """The variables that make ``name`` an environment provider (``[]`` for
    none; ``["IXORA_ENDPOINTS"]`` for an endpoint)."""
    if name in BUILTIN:
        return [v for v in ENV_VARIABLES[name] if _set(v)]
    found = []
    custom = custom_providers().get(name)
    if custom is not None and _set(custom.key_variable):
        found.append(custom.key_variable)
    if name in endpoints():
        found.append("IXORA_ENDPOINTS")
    return found


def is_environment_provider(name: str) -> bool:
    return bool(environment_variables(name))


def environment_detail(name: str) -> str:
    """The refusal of an API write to an environment provider."""
    return (
        f"Provider '{name}' is set in the instance environment "
        f"({', '.join(environment_variables(name))}); change it there and "
        "restart the instance."
    )
