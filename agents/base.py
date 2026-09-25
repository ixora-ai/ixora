"""Core agent helpers: model resolution, embedder factory, storage, and defaults.

Configuration constants live in ``agents.config``.
Tool constructors live in ``agents.utils.toolsets``.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from agno.models.utils import get_model as _agno_get_model

from agents.config import (
    AGENT_OVERRIDES,
    DEFAULT_MODEL_ID,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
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
    model = OpenAIChat(id=model_id, base_url=endpoint.base_url, api_key=api_key)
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

            model = OpenAIChat(id=rest, api_key=refresh.PLACEHOLDER_KEY)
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


def get_embedder(model_id: str | None = None, provider: str | None = None) -> Any:
    """Create an embedder using project defaults.

    The embedder always calls api.openai.com with the ``openai`` provider's
    key: from the environment when it holds ``openai``, else from the stored
    provider (tagged, as a model is); named endpoints never apply to it.
    """
    mid = model_id or EMBEDDING_MODEL
    prov = provider or EMBEDDING_PROVIDER
    if prov == "openai":
        from agno.knowledge.embedder.openai import OpenAIEmbedder

        embedder = OpenAIEmbedder(id=mid)
        if kinds.is_environment_provider("openai"):
            return embedder
        return refresh.tag(embedder, "openai")
    raise ValueError(f"Unsupported embedding provider: {prov}")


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
