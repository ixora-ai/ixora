"""Provider names, kinds, URLs, and environment providers.

A provider's name is its model-ID prefix, and its kind comes from the name:
``anthropic``, ``openai`` and ``google`` are the built-in providers, with a
fixed URL and a required key; any other allowed name is an OpenAI-compatible
server, with a ``base_url`` and an optional key. The kind is never stored.

An *environment provider* is a built-in provider whose variables
(:data:`ENV_VARIABLES`) the operator set, or an ``IXORA_ENDPOINTS`` entry. It is
computed on every call, with no cache: the environment does not change after
boot. The environment wins over a stored provider of the same name.

This module imports nothing from ixora at import time, so :mod:`vault.env`
can import it for the names ``secrets set`` refuses (:data:`PROVIDER_SETTINGS`
and :data:`NETWORK_VARIABLES`). The ``IXORA_ENDPOINTS`` map is read from the
settings inside :func:`endpoints`.
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from config.models import EndpointConfig

BUILTIN: tuple[str, ...] = ("anthropic", "openai", "google")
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

# Names ``secrets set`` refuses (vault.env): each provider setting, mapped to
# its provider, and the variables that change where the API sends requests.
PROVIDER_SETTINGS: dict[str, str] = {
    **{name: provider for provider, names in ENV_VARIABLES.items() for name in names},
    "OPENAI_ORG_ID": "openai",
    "OPENAI_PROJECT_ID": "openai",
}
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
_RESERVED = frozenset({"custom", OPENAI_COMPATIBLE})


def kind(name: str) -> str:
    """``anthropic``, ``openai``, ``google``, or ``openai-compatible``."""
    return name if name in BUILTIN else OPENAI_COMPATIBLE


def is_agno_provider(name: str) -> bool:
    """Whether agno resolves ``name`` to a model class other than the three
    built-ins (``ollama``, ``vllm``, ``azure``, ``llama``, ``ibm``, ...)."""
    from agno.models.utils import MODEL_PROVIDER_CLASSES, _resolve_provider_key

    key = _resolve_provider_key(name)
    return name not in BUILTIN and key in MODEL_PROVIDER_CLASSES and key not in BUILTIN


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
    """The URL a provider's key is sent to: the built-in URL, or its own."""
    if name in BUILTIN:
        return BUILTIN_URLS[name]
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
    return ["IXORA_ENDPOINTS"] if name in endpoints() else []


def is_environment_provider(name: str) -> bool:
    return bool(environment_variables(name))


def environment_detail(name: str) -> str:
    """The refusal of an API write to an environment provider."""
    return (
        f"Provider '{name}' is set in the instance environment "
        f"({', '.join(environment_variables(name))}); change it there and "
        "restart the instance."
    )
