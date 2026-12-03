"""Core agent helpers: model resolution, embedder factory, storage, and defaults.

Configuration constants live in ``agents.config``.
Tool constructors live in ``agents.utils.toolsets``.
"""

from __future__ import annotations

import importlib
import logging
import os
from typing import Any

from agno.models.utils import get_model as _agno_get_model

from agents.config import (
    AGENT_OVERRIDES,
    DEFAULT_MODEL_ID,
    EMBEDDING_MODEL,
    PINNED_LEADER_MODEL_ID,
    PINNED_TEAM_MODEL_ID,
)
from config import settings
from config.models import EndpointConfig
from db.session import get_postgres_db
from providers import kinds, refresh

# Every process that builds a tagged model reads its key through the getters.
refresh.install()

logger = logging.getLogger(__name__)

# Hardcoded last-resort default, mirroring the fallback in agents/config.py.
# Used when the *configured* default model fails to resolve — a hand-edited
# .env must not brick API startup. Members and leaders inherit this same
# fallback, so a single constant covers every variant.
_FALLBACK_MODEL_ID = "anthropic:claude-sonnet-4-6"

# Set on a model ``get_model`` built from the platform default (no explicit id,
# no per-agent YAML model, no pinned team or leader model): its holder follows
# a change of the default (``runtime.models.sync_default_model``).
ON_DEFAULT = "_ixora_on_default"

# The roles an OpenAI-compatible server gets. agno's ``OpenAIChat`` sends the
# system message as ``developer``, which only OpenAI's own API is sure to
# accept; other servers validate against the original role list.
_COMPATIBLE_ROLE_MAP = {
    "system": "system",
    "user": "user",
    "assistant": "assistant",
    "tool": "tool",
    "model": "assistant",
}

# The default model an admin stored (``PUT /models/default``), as
# ``runtime.models`` last applied it to this process; ``None`` = the
# environment default.
_stored_default: str | None = None

__all__ = [
    "_AGENT_DEFAULTS",
    "_TEAM_DEFAULTS",
    "agent_db",
    "get_embedder",
    "get_model",
    "on_default",
    "use_stored_default",
]


def use_stored_default(model_id: str | None) -> None:
    """Build every later platform-default model from ``model_id`` (``None``:
    the environment default). Called only by ``runtime.models``."""
    global _stored_default
    _stored_default = model_id


def on_default(model: Any) -> bool:
    """Whether ``model`` was built from the platform default."""
    return bool(getattr(model, ON_DEFAULT, False))


# ---------------------------------------------------------------------------
# Building blocks (composable helpers, individually importable)
# ---------------------------------------------------------------------------


def _endpoint_model(prefix: str, model_id: str, endpoint: EndpointConfig) -> Any:
    """Build an OpenAIChat against a named endpoint from IXORA_ENDPOINTS.

    Identity (``name``/``provider``) is stamped with the stable endpoint name —
    never anything URL-derived — because agno's Registry matches stored model
    dicts exactly on (id, provider, name); a URL-embedded identity would orphan
    every stored dict the moment the base URL changes.
    """
    from agno.models.openai import OpenAIChat

    api_key = "sk-not-required"
    if endpoint.api_key_var:
        value = (os.environ.get(endpoint.api_key_var) or "").strip()
        if value:
            api_key = value
        else:
            logger.warning(
                "Endpoint %r references %s but it is not set; "
                "sending an unauthenticated placeholder key",
                prefix,
                endpoint.api_key_var,
            )
    model = OpenAIChat(
        id=model_id,
        base_url=endpoint.base_url,
        api_key=api_key,
        role_map=_COMPATIBLE_ROLE_MAP,
    )
    model.name = prefix
    model.provider = prefix
    return model


def _resolve_model_id(mid: str) -> Any:
    """Build one ``prefix:id`` string; never touches the database or the vault.

    1. An ``IXORA_ENDPOINTS`` name: ``_endpoint_model``, untagged.
    2. ``anthropic``, ``openai``, ``google`` or a custom provider (``deepseek``,
       ``xai``, ...): agno's factory, tagged unless the environment holds the
       provider (then agno reads its variables).
    3. Another agno provider (``ollama``, ``vllm``, ...): agno's factory,
       untagged.
    4. Any other prefix that is a valid provider name: an ``OpenAIChat`` for
       the stored OpenAI-compatible provider of that name, tagged.

    A tagged model gets its key and URL from the stored provider on each client
    getter (:mod:`providers.refresh`); a missing provider fails the call, not
    the build.
    """
    prefix, sep, rest = mid.partition(":")
    if sep and rest:
        endpoint = settings.models.endpoints.get(prefix)
        # Endpoint branch takes precedence over agno's factory so a future agno
        # provider with the same name shadows deterministically instead of
        # silently stealing a user's configured endpoint.
        if endpoint is not None:
            return _endpoint_model(prefix, rest, endpoint)
        if prefix in kinds.BUILTIN or kinds.is_custom(prefix):
            model = _agno_get_model(model=mid)
            if kinds.is_environment_provider(prefix):
                return model
            return refresh.tag(model, prefix)
        if kinds.NAME_RE.match(prefix) and not kinds.is_agno_provider(prefix):
            from agno.models.openai import OpenAIChat

            model = OpenAIChat(
                id=rest,
                api_key=refresh.PLACEHOLDER_KEY,
                role_map=_COMPATIBLE_ROLE_MAP,
            )
            model.name = prefix
            model.provider = prefix
            return refresh.tag(model, prefix)

    return _agno_get_model(model=mid)


def get_model(
    model_id: str | None = None,
    *,
    agent_id: str | None = None,
    team: bool = False,
    leader: bool = False,
) -> Any:
    """Resolve a model: named endpoints, then stored providers, then agno.

    Priority: explicit model_id -> per-agent override in agent_models.yaml ->
    pinned team or leader model -> platform default. The platform default is
    the model an admin stored (``PUT /models/default``) once ``runtime.models``
    applied it to this process, else the environment default. Set team=True to
    resolve the team-member variant, or leader=True for the team-leader
    variant. Both inherit the platform default unless pinned
    (IXORA_TEAM_MODEL / IXORA_LEADER_MODEL, or the team_model / leader_model
    YAML keys). A model built from the platform default is marked
    (:func:`on_default`), so its holder follows a change of the default.

    model_id format: "prefix:model-name" where prefix is a configured endpoint
    name (IXORA_ENDPOINTS), a model provider (``anthropic``, ``openai``,
    ``google``, a custom provider such as ``deepseek``, or a stored
    OpenAI-compatible provider), or another agno provider (e.g.
    "ollama:llama3"). See :func:`_resolve_model_id`.

    An explicit or per-agent model_id that fails to resolve raises; a failing
    *configured default* logs an error and falls back to the built-in default
    so a hand-edited .env cannot brick API startup.
    """
    mid = model_id
    if mid is None and agent_id and agent_id in AGENT_OVERRIDES:
        key = "leader_model" if leader else "team_model" if team else "model"
        mid = AGENT_OVERRIDES[agent_id].get(key)
    from_default = mid is None
    if mid is None and leader:
        mid = PINNED_LEADER_MODEL_ID
    elif mid is None and team:
        mid = PINNED_TEAM_MODEL_ID
    follows_default = mid is None
    if mid is None:
        mid = _stored_default or DEFAULT_MODEL_ID

    try:
        model = _resolve_model_id(mid)
    except Exception:
        if not from_default or mid == _FALLBACK_MODEL_ID:
            raise
        logger.exception(
            "Configured default model %r failed to resolve; falling back to %r",
            mid,
            _FALLBACK_MODEL_ID,
        )
        model = _resolve_model_id(_FALLBACK_MODEL_ID)
    if follows_default:
        setattr(model, ON_DEFAULT, True)
    return model


# The named embedding providers: agno's embedder class for each, and the pip
# package it needs. Everything else is an ``IXORA_ENDPOINTS`` name or a stored
# OpenAI-compatible provider (``OpenAILikeEmbedder``).
EMBEDDER_CLASSES: dict[str, tuple[str, str, str]] = {
    "openai": ("agno.knowledge.embedder.openai", "OpenAIEmbedder", "openai"),
    "azure-openai": (
        "agno.knowledge.embedder.azure_openai",
        "AzureOpenAIEmbedder",
        "openai",
    ),
    "google": ("agno.knowledge.embedder.google", "GeminiEmbedder", "google-genai"),
    "cohere": ("agno.knowledge.embedder.cohere", "CohereEmbedder", "cohere"),
    "aws-bedrock": (
        "agno.knowledge.embedder.aws_bedrock",
        "AwsBedrockEmbedder",
        "boto3",
    ),
    "ollama": ("agno.knowledge.embedder.ollama", "OllamaEmbedder", "ollama"),
    # agno's VLLMEmbedder imports the whole vllm package even to reach a
    # server, so a vLLM server is reached as an OpenAI-compatible one.
    "vllm": (
        "agno.knowledge.embedder.openai_like",
        "OpenAILikeEmbedder",
        "openai",
    ),
    "openrouter": (
        "agno.knowledge.embedder.openai_like",
        "OpenAILikeEmbedder",
        "openai",
    ),
}

# The agno classes that know their models' dimensions.
_CLASS_KNOWS_DIMENSIONS = frozenset(
    {"OpenAIEmbedder", "AzureOpenAIEmbedder", "GeminiEmbedder", "AwsBedrockEmbedder"}
)

# Dimensions of common models whose class does not know them, so the built-in
# knowledge bases need no test embedding at boot. Any other model is probed.
_KNOWN_DIMENSIONS: dict[str, int] = {
    "nomic-embed-text": 768,
    "mxbai-embed-large": 1024,
    "all-minilm": 384,
    "embed-english-v3.0": 1024,
    "embed-multilingual-v3.0": 1024,
    "embed-english-light-v3.0": 384,
    "embed-multilingual-light-v3.0": 384,
    "embed-v4.0": 1536,
}

# The model string an embedder was built from (``provider:model``).
EMBEDDER_MODEL = "_ixora_embedder"

# Set on an embedder whose model did not answer its test embedding: its
# dimensions are the class default, not the model's.
DIMENSIONS_UNKNOWN = "_ixora_dimensions_unknown"

# A test embedding runs at boot, under the boot lock: one try, briefly.
_PROBE_TIMEOUT = 15.0

# Dimensions learned by a test embedding, by model string, for this process.
_probed: dict[str, int] = {}

_PROBE_TEXT = "dimension probe"


def _embedder_class(provider: str) -> Any:
    module, class_name, package = EMBEDDER_CLASSES[provider]
    try:
        return getattr(importlib.import_module(module), class_name)
    except ImportError as exc:
        raise ValueError(
            f"Embedding provider '{provider}' needs the Python package "
            f"'{package}', which is not installed ({exc})"
        ) from None


def _openai_like(model_id: str, base_url: str, api_key: str | None) -> Any:
    from agno.knowledge.embedder.openai_like import OpenAILikeEmbedder
    from openai import omit

    # The probed or known dimensions are the model's own: never ask a server
    # for others (many OpenAI-compatible servers refuse ``dimensions``).
    return OpenAILikeEmbedder(
        id=model_id,
        base_url=base_url,
        api_key=api_key or refresh.PLACEHOLDER_KEY,
        request_params={"dimensions": omit},
    )


def _build_embedder(provider: str, model_id: str) -> Any:
    """The embedder for ``provider:model_id``, without its dimensions settled."""
    endpoint = settings.models.endpoints.get(provider)
    if endpoint is not None:
        api_key = None
        if endpoint.api_key_var:
            api_key = (os.environ.get(endpoint.api_key_var) or "").strip() or None
        return _openai_like(model_id, endpoint.base_url, api_key)
    if provider == "vllm":
        # The variables (and default URL) agno's vLLM chat model reads.
        return _openai_like(
            model_id,
            os.environ.get("VLLM_BASE_URL", "http://localhost:8000/v1/"),
            os.environ.get("VLLM_API_KEY"),
        )
    if provider == "openrouter":
        custom = kinds.custom_providers()[provider]
        embedder = _openai_like(
            model_id, custom.base_url, os.environ.get(custom.key_variable)
        )
        if kinds.is_environment_provider(provider):
            return embedder
        return refresh.tag(embedder, provider)
    if provider in EMBEDDER_CLASSES:
        cls = _embedder_class(provider)
        embedder = cls(id=model_id)
        if provider in ("openai", "google") and not kinds.is_environment_provider(
            provider
        ):
            return refresh.tag(embedder, provider)
        return embedder
    # Another custom provider (together, fireworks, ...) is not one: it has
    # no embedder here, and its stored key is for chat.
    if (
        kinds.NAME_RE.match(provider)
        and not kinds.is_reserved(provider)
        and not kinds.is_custom(provider)
    ):
        return refresh.tag(_openai_like(model_id, "", None), provider)
    supported = sorted(EMBEDDER_CLASSES)
    raise ValueError(
        f"Unsupported embedding provider '{provider}'. Use one of "
        f"{', '.join(supported)}, an IXORA_ENDPOINTS name, or a stored "
        "OpenAI-compatible provider."
    )


def probe_dimensions(embedder: Any) -> int:
    """Embed one test string with ``embedder`` and return the vector's length.

    Raises whatever the embedding call raises; an empty vector is a
    ``ValueError``.
    """
    from agno.knowledge.embedder.openai import OpenAIEmbedder

    if isinstance(embedder, OpenAIEmbedder):
        client = embedder.client.with_options(timeout=_PROBE_TIMEOUT, max_retries=0)
        request: dict[str, Any] = {"model": embedder.id, "input": _PROBE_TEXT}
        vector = client.embeddings.create(**request).data[0].embedding
    elif type(embedder).__name__ == "OllamaEmbedder":
        from ollama import Client

        ollama = Client(host=embedder.host, timeout=_PROBE_TIMEOUT)
        vector = ollama.embed(model=embedder.id, input=_PROBE_TEXT)["embeddings"][0]
    else:
        vector = embedder.get_embedding(_PROBE_TEXT)
    if not vector:
        raise ValueError("the test embedding came back empty")
    return len(vector)


def _settle_dimensions(embedder: Any, model: str, model_id: str) -> None:
    """Give ``embedder`` its model's real dimensions: the class's own, a known
    model's, or one test embedding (once per process and model).

    A failed test embedding logs a warning, leaves the class default and marks
    the embedder (:data:`DIMENSIONS_UNKNOWN`); the boot guard
    (``knowledge.embedding_guard``) then leaves its tables alone.
    """
    if type(embedder).__name__ in _CLASS_KNOWS_DIMENSIONS and embedder.dimensions:
        return
    known = _KNOWN_DIMENSIONS.get(model_id.removesuffix(":latest"))
    if known is None and model not in _probed:
        try:
            _probed[model] = probe_dimensions(embedder)
        except Exception as exc:
            logger.warning(
                "Embedding model %r did not answer a test embedding, so its "
                "dimensions are unknown (%s). Knowledge ingest and search fail "
                "until it answers; then restart the instance.",
                model,
                exc,
            )
            setattr(embedder, DIMENSIONS_UNKNOWN, True)
            return
    embedder.dimensions = known or _probed[model]


def get_embedder(model: str | None = None, *, dimensions: int | None = None) -> Any:
    """Build the embedder for ``model`` (``provider:model``; default
    ``IXORA_EMBEDDING_MODEL``).

    The provider is the text before the first colon, so an Ollama ID such as
    ``ollama:nomic-embed-text:latest`` keeps its tag. Resolution follows
    :func:`_resolve_model_id`:

    1. An ``IXORA_ENDPOINTS`` name: ``OpenAILikeEmbedder`` at its URL, with
       the key from its ``api_key_var``.
    2. A named provider (:data:`EMBEDDER_CLASSES`). ``openai``, ``google`` and
       ``openrouter`` are tagged, so they read the stored provider's key on
       each client getter (:mod:`providers.refresh`), unless the environment
       holds the provider. The others read their own environment variables.
    3. Any other valid provider name: ``OpenAILikeEmbedder`` for the stored
       OpenAI-compatible provider of that name, tagged.

    The embedder carries its model string (:data:`EMBEDDER_MODEL`) and its
    model's real dimensions (:func:`_settle_dimensions`). A missing package
    or an unknown provider raises ``ValueError``. ``dimensions``, when known
    (a stored knowledge base's), are used as they are, with no test embedding.
    """
    model = model or EMBEDDING_MODEL
    provider, sep, model_id = model.partition(":")
    if not (sep and provider and model_id):
        raise ValueError(
            f"Embedding model '{model}' must be provider:model, for example "
            "openai:text-embedding-3-small"
        )
    embedder = _build_embedder(provider, model_id)
    if dimensions is None:
        _settle_dimensions(embedder, model, model_id)
    else:
        embedder.dimensions = dimensions
    setattr(embedder, EMBEDDER_MODEL, model)
    return embedder


# Module-level PostgresDb wrapper shared by every agent, team, and workflow.
# One wrapper, one engine, one pool — pass this as `db=agent_db` rather than
# constructing a fresh PostgresDb per component.
agent_db = get_postgres_db()


_AGENT_DEFAULTS: dict[str, Any] = dict(
    # Response formatting
    markdown=True,
    add_datetime_to_context=True,
    # Session history
    search_past_sessions=True,
    num_past_sessions_to_search=2,
    # Agent history
    add_history_to_context=True,
    num_history_runs=3,
    # Chat tools
    read_chat_history=True,
    read_tool_call_history=True,
    # Reliability
    retries=3,
    # Memory: user preferences flow through the LearningMachine's
    # namespace-scoped user_memory store (agno's legacy enable_agentic_memory
    # would add a second, non-namespaced update_user_memory tool that shadows
    # it — see agno/agent/_tools.py:160 vs agno/learn/stores/user_memory.py).
)

_TEAM_DEFAULTS: dict[str, Any] = dict(markdown=True)
