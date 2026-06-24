"""Core agent helpers: model resolution, embedder factory, storage, and defaults.

Configuration constants live in ``agents.config``.
Tool constructors live in ``agents.utils.toolsets``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agno.models.utils import get_model as _agno_get_model

if TYPE_CHECKING:
    from agno.knowledge.embedder.base import Embedder
    from agno.models.base import Model

from agents.config import (
    AGENT_OVERRIDES,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
)
from config import settings
from db.session import get_postgres_db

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


def get_model(
    model_id: str | None = None, *, agent_id: str | None = None, team: bool = False
) -> Model | None:
    """Resolve a model via Agno's native factory.

    Priority: explicit model_id -> per-agent override in agent_models.yaml -> project default.
    Set team=True to resolve the team_model variant for an agent.

    model_id format: "provider:model-name" (e.g. "anthropic:claude-sonnet-4-6")

    When IXORA_OPENAI_BASE_URL is set and the resolved model is an openai:*
    variant, OpenAIChat is constructed directly with an explicit base_url so
    the endpoint is scoped to chat only — OpenAIEmbedder (used by get_embedder)
    does not read this variable and continues to hit api.openai.com.
    """
    mid = model_id
    if mid is None and agent_id and agent_id in AGENT_OVERRIDES:
        key = "team_model" if team else "model"
        mid = AGENT_OVERRIDES[agent_id].get(key)
    if mid is None:
        mid = DEFAULT_TEAM_MODEL_ID if team else DEFAULT_MODEL_ID

    openai_base_url = (settings.models.openai_base_url or "").strip()
    if openai_base_url and mid.startswith("openai:"):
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


def get_embedder(model_id: str | None = None, provider: str | None = None) -> Embedder:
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
    search_session_history=True,
    num_history_sessions=2,
    # Agent history
    add_history_to_context=True,
    num_history_runs=3,
    # Chat tools
    read_chat_history=True,
    read_tool_call_history=True,
    # Reliability
    retries=3,
    # Memory
    enable_agentic_memory=True,
)

_TEAM_DEFAULTS: dict[str, Any] = dict(markdown=True)
