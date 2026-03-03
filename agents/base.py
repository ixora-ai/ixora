"""
Agent definition, construction, and registry — one import, one concept.

Simple agent:
    from agents.base import AgentPair
    perf = AgentPair(id="ibmi-perf", name="Perf", instructions="...", toolsets="performance")

Complex agent:
    from agents.base import AgentPair, mcp_tools
    pal = AgentPair(
        id="pal", name="Pal", instructions="...",
        tools=[MCPTools(url=EXA_URL), DuckDbTools(...)],
        agent_kwargs=dict(db=custom_db, learning=LearningMachine(...), num_history_runs=5),
        has_team_member=False,
    )

Consumers:
    from agents.base import registry, get_agents, get_team_members
"""

from __future__ import annotations

from typing import Any

from agents.config import (
    _AGENT_OVERRIDES,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
    EXA_API_KEY,
    EXA_MCP_URL,
    MCP_URL,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
)
from agents.utils.toolsets import exa_tools, mcp_tools, slack_tools
from db.session import get_postgres_db

# Re-export everything so existing `from agents.base import X` keeps working.
__all__ = [
    # Config values
    "DEFAULT_MODEL_ID",
    "DEFAULT_TEAM_MODEL_ID",
    "EMBEDDING_MODEL",
    "EMBEDDING_PROVIDER",
    "MCP_URL",
    "EXA_API_KEY",
    "EXA_MCP_URL",
    "SQL_TOOLS",
    "SQL_CONFIRMATION_TOOLS",
    # Tool constructors
    "exa_tools",
    "slack_tools",
    "mcp_tools",
    # Core helpers
    "get_model",
    "get_embedder",
    "default_storage",
    "_AGENT_DEFAULTS",
    "_TEAM_DEFAULTS",
]

# ---------------------------------------------------------------------------
# Building blocks (composable helpers, individually importable)
# ---------------------------------------------------------------------------


def get_model(model_id: str | None = None, *, agent_id: str | None = None, team: bool = False) -> Any:
    """Resolve a model via Agno's native factory.

    Priority: explicit model_id -> per-agent override in agent_models.yaml -> project default.
    Set team=True to resolve the team_model variant for an agent.

    model_id format: "provider:model-name" (e.g. "anthropic:claude-sonnet-4-6")
    """
    from agno.models.utils import get_model as _agno_get_model

    mid = model_id
    if mid is None and agent_id and agent_id in _AGENT_OVERRIDES:
        key = "team_model" if team else "model"
        mid = _AGENT_OVERRIDES[agent_id].get(key)
    if mid is None:
        mid = DEFAULT_TEAM_MODEL_ID if team else DEFAULT_MODEL_ID
    return _agno_get_model(model=mid)


def get_embedder(model_id: str | None = None, provider: str | None = None) -> Any:
    """Create an embedder using project defaults."""
    mid = model_id or EMBEDDING_MODEL
    prov = provider or EMBEDDING_PROVIDER
    if prov == "openai":
        from agno.knowledge.embedder.openai import OpenAIEmbedder

        return OpenAIEmbedder(id=mid)
    raise ValueError(f"Unsupported embedding provider: {prov}")


def default_storage():  # type: ignore[no-untyped-def]
    """Shared PostgresDb for standard agents."""
    return get_postgres_db()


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
