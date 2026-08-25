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
    DEFAULT_LEADER_MODEL_ID,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
)
from config import settings
from config.models import EndpointConfig
from db.session import get_postgres_db

logger = logging.getLogger(__name__)

# Hardcoded last-resort default, mirroring the fallback in agents/config.py.
# Used when the *configured* default model fails to resolve — a hand-edited
# .env must not brick API startup. Members and leaders inherit this same
# fallback, so a single constant covers every variant.
_FALLBACK_MODEL_ID = "anthropic:claude-sonnet-4-6"

_legacy_base_url_warned = False

__all__ = [
    "_AGENT_DEFAULTS",
    "_TEAM_DEFAULTS",
    "agent_db",
    "get_embedder",
    "get_model",
]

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
    """Resolve one ``prefix:id`` string: endpoint -> legacy shim -> agno factory."""
    prefix, sep, rest = mid.partition(":")
    if sep and rest:
        endpoint = settings.models.endpoints.get(prefix)
        # Endpoint branch takes precedence over agno's factory so a future agno
        # provider with the same name shadows deterministically instead of
        # silently stealing a user's configured endpoint.
        if endpoint is not None:
            return _endpoint_model(prefix, rest, endpoint)

    # Legacy single-endpoint shim (pre-IXORA_ENDPOINTS), kept while released
    # configs migrate: route every openai:* model at the global base URL.
    openai_base_url = (settings.models.openai_base_url or "").strip()
    if openai_base_url and mid.startswith("openai:"):
        global _legacy_base_url_warned
        if not _legacy_base_url_warned:
            _legacy_base_url_warned = True
            logger.warning(
                "IXORA_OPENAI_BASE_URL is deprecated; migrate to a named "
                "endpoint with 'ixora stack models migrate'"
            )
        from agno.models.openai import OpenAIChat

        openai_secret = settings.api_keys.openai
        api_key = (
            openai_secret.get_secret_value().strip() if openai_secret else ""
        ) or "sk-not-required"
        return OpenAIChat(
            id=mid.split(":", 1)[1],
            base_url=openai_base_url,
            api_key=api_key,
        )

    return _agno_get_model(model=mid)


def get_model(
    model_id: str | None = None,
    *,
    agent_id: str | None = None,
    team: bool = False,
    leader: bool = False,
) -> Any:
    """Resolve a model, preferring named endpoints over Agno's native factory.

    Priority: explicit model_id -> per-agent override in agent_models.yaml -> project default.
    Set team=True to resolve the team-member variant, or leader=True for the
    team-leader variant. Both inherit the base default unless separately
    overridden (IXORA_TEAM_MODEL / IXORA_LEADER_MODEL, or the per-agent
    team_model / leader_model YAML keys).

    model_id format: "prefix:model-name" where prefix is a configured endpoint
    name (IXORA_ENDPOINTS) or an agno provider (e.g. "anthropic:claude-sonnet-4-6").

    Endpoint and legacy-base-URL routing is scoped to chat only — OpenAIEmbedder
    (used by get_embedder) does not read either and continues to hit
    api.openai.com.

    An explicit or per-agent model_id that fails to resolve raises; a failing
    *configured default* logs an error and falls back to the built-in default
    so a hand-edited .env cannot brick API startup.
    """
    mid = model_id
    if mid is None and agent_id and agent_id in AGENT_OVERRIDES:
        key = "leader_model" if leader else "team_model" if team else "model"
        mid = AGENT_OVERRIDES[agent_id].get(key)
    from_default = mid is None
    if mid is None:
        if leader:
            mid = DEFAULT_LEADER_MODEL_ID
        elif team:
            mid = DEFAULT_TEAM_MODEL_ID
        else:
            mid = DEFAULT_MODEL_ID

    try:
        return _resolve_model_id(mid)
    except Exception:
        if not from_default or mid == _FALLBACK_MODEL_ID:
            raise
        logger.exception(
            "Configured default model %r failed to resolve; falling back to %r",
            mid,
            _FALLBACK_MODEL_ID,
        )
        return _resolve_model_id(_FALLBACK_MODEL_ID)


def get_embedder(model_id: str | None = None, provider: str | None = None) -> Any:
    """Create an embedder using project defaults."""
    mid = model_id or EMBEDDING_MODEL
    prov = provider or EMBEDDING_PROVIDER
    if prov == "openai":
        from agno.knowledge.embedder.openai import OpenAIEmbedder

        return OpenAIEmbedder(id=mid)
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
