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

from os import getenv
from typing import Any

from agno.tools.mcp import MCPTools

from agents.utils.tools import get_toolset, get_toolsets
from db.session import get_postgres_db

# ---------------------------------------------------------------------------
# Project defaults (env-var overridable for deployment flexibility)
# ---------------------------------------------------------------------------

DEFAULT_MODEL = getenv("IXORA_AGENT_MODEL", "claude-sonnet-4-5")
DEFAULT_PROVIDER = getenv("IXORA_AGENT_PROVIDER", "anthropic")
TEAM_MODEL = getenv("IXORA_TEAM_MODEL", "claude-haiku-4-5")
TEAM_PROVIDER = getenv("IXORA_TEAM_PROVIDER", "anthropic")
EMBEDDING_MODEL = getenv("IXORA_EMBEDDING_MODEL", "text-embedding-3-small")
EMBEDDING_PROVIDER = getenv("IXORA_EMBEDDING_PROVIDER", "openai")
MCP_URL = getenv("MCP_URL", "http://ibmi-mcp-server:3010/mcp")

# Exa search MCP (research capabilities for all agents)
EXA_API_KEY = getenv("EXA_API_KEY", "")
EXA_MCP_URL = (
    f"https://mcp.exa.ai/mcp?exaApiKey={EXA_API_KEY}&tools="
    "web_search_exa,"
    "get_code_context_exa,"
    "company_research_exa,"
    "crawling_exa,"
    "people_search_exa"
)

# SQL tools available to all agents (text2sql capabilities)
SQL_TOOLS = ["execute_sql", "validate_query", "describe_sql_object"]
SQL_CONFIRMATION_TOOLS = ["execute_sql"]

DEFAULT_MODEL_ID = f"{DEFAULT_PROVIDER}:{DEFAULT_MODEL}"
DEFAULT_TEAM_MODEL_ID = f"{TEAM_PROVIDER}:{TEAM_MODEL}"

# ---------------------------------------------------------------------------
# Building blocks (composable helpers, individually importable)
# ---------------------------------------------------------------------------


def get_model(model_id: str | None = None) -> Any:
    """Resolve a model via Agno's native factory. Falls back to project defaults."""
    from agno.models.utils import get_model as _agno_get_model

    mid = model_id or DEFAULT_MODEL_ID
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


def exa_tools() -> MCPTools:
    """Exa search MCP tools for web research."""
    return MCPTools(url=EXA_MCP_URL)


def mcp_tools(
    toolset: str | list[str] | None = None,
    *,
    url: str | None = None,
    include_tools: list[str] | None = None,
    transport: str = "streamable-http",
    timeout_seconds: int = 30,
    **kwargs: Any,
) -> MCPTools:
    """Build MCPTools with project defaults. Resolves toolset names automatically.

    Simple:  mcp_tools("performance")
    Mixed:   mcp_tools(include_tools=["execute_sql"], requires_confirmation_tools=["execute_sql"])
    Custom:  mcp_tools("text2sql", url="http://other-mcp:3010/mcp")
    """
    tool_names: list[str] = []
    if toolset is not None:
        tool_names.extend(get_toolset(toolset) if isinstance(toolset, str) else get_toolsets(*toolset))
    if include_tools is not None:
        tool_names.extend(include_tools)

    mcp_kwargs: dict[str, Any] = {
        "url": url or MCP_URL,
        "transport": transport,
        "timeout_seconds": timeout_seconds,
    }
    if tool_names:
        mcp_kwargs["include_tools"] = tool_names
    return MCPTools(**{**mcp_kwargs, **kwargs})
