"""External tool constructors with credential validation.

Each builder checks for required credentials and logs a warning if they are
missing, so operators can spot misconfiguration early in the startup logs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from os import getenv
from typing import Any, TypeAlias

from agno.tools import Toolkit
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.config import EXA_API_KEY, EXA_MCP_URL, MCP_URL
from agents.utils.lazy_mcp import LazyMCPTools
from agents.utils.tools import get_toolset, get_toolsets
from auth.context import MCP_AUTH_MODE

logger = logging.getLogger(__name__)

# Union matching agno's Agent/Team ``tools`` parameter.
ToolType: TypeAlias = Toolkit | Callable[..., Any] | Function | dict[str, Any]


def exa_tools() -> MCPTools:
    """Exa search MCP tools for web research.

    Always returns an ``MCPTools`` instance so call sites can wire it into an
    agent unconditionally; the connection itself is lazy. When ``EXA_API_KEY``
    is missing this logs a warning and the failure surfaces later at MCP
    runtime rather than during agent construction.

    Contrast with :func:`slack_tools`, which returns ``None`` on missing
    credentials. The asymmetry is intentional: Slack is a local library import
    (no remote handshake), so we can cleanly skip wiring it. Exa is a remote
    MCP service and we defer its credential check to first use.
    """
    if not EXA_API_KEY:
        logger.warning(
            "EXA_API_KEY is not set — Exa search tools will not be available."
        )
    return MCPTools(url=EXA_MCP_URL, refresh_connection=True)


def slack_tools() -> Toolkit | None:
    """Agno SlackTools for Slack workspace integration.

    Returns ``None`` when ``SLACK_TOKEN`` is not set so the service can start
    without Slack credentials. Pair with :func:`collect_tools` to drop the
    ``None`` from an agent's tool list in one step.

    Contrast with :func:`exa_tools`, which always returns an instance: Slack
    is a library-only integration with no remote handshake to defer, so the
    cleanest "missing credential" outcome is to omit it entirely.
    """
    token = getenv("SLACK_TOKEN", "")
    if not token:
        logger.warning("SLACK_TOKEN is not set — Slack tools will not be available.")
        return None

    from agno.tools.slack import SlackTools

    return SlackTools(
        enable_send_message=True,
        enable_send_message_thread=True,
        enable_list_channels=True,
        enable_get_channel_history=True,
    )


def collect_tools(*tools: ToolType | None) -> list[ToolType]:
    """Build a tools list, filtering out ``None`` entries from optional tools."""
    return [t for t in tools if t is not None]


def ibmi_cli_tools(tools_dir: str | None = None, **kwargs: Any) -> Toolkit:
    """IBM i CLI toolkit for direct system interaction via the ``ibmi`` binary."""
    from agents.tools.ibmi_cli import IBMiCLITools

    return IBMiCLITools(tools_dir=tools_dir, **kwargs)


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
        tool_names.extend(
            get_toolset(toolset) if isinstance(toolset, str) else get_toolsets(*toolset)
        )
    if include_tools is not None:
        tool_names.extend(include_tools)

    auth_is_ibmi = MCP_AUTH_MODE == "ibmi"

    mcp_kwargs: dict[str, Any] = {
        "url": url or MCP_URL,
        "transport": transport,
        "timeout_seconds": timeout_seconds,
        "refresh_connection": auth_is_ibmi,
    }
    if tool_names:
        mcp_kwargs["include_tools"] = tool_names

    # Inject per-user auth headers when multi-user MCP auth is enabled
    if auth_is_ibmi and "header_provider" not in kwargs:
        from auth.mcp_tokens import mcp_header_provider

        mcp_kwargs["header_provider"] = mcp_header_provider

    mcp_kwargs |= kwargs
    if auth_is_ibmi:
        return LazyMCPTools(**mcp_kwargs)
    return MCPTools(**mcp_kwargs)
