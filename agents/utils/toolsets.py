"""External tool constructors with credential validation.

Each builder checks for required credentials and logs a warning if they are
missing, so operators can spot misconfiguration early in the startup logs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeAlias

from agno.tools import Toolkit
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.config import CLI_MODE, MCP_URL
from agents.utils.lazy_mcp import LazyMCPTools
from agents.utils.tools import get_toolset, get_toolsets
from auth.context import MCP_AUTH_MODE
from config.tools import ToolSettings

logger = logging.getLogger(__name__)

# Union matching agno's Agent/Team ``tools`` parameter.
ToolType: TypeAlias = Toolkit | Callable[..., Any] | Function | dict[str, Any]


def slack_tools() -> Toolkit | None:
    """Agno SlackTools for Slack workspace integration.

    Returns ``None`` when ``SLACK_TOKEN`` is not set so the service can start
    without Slack credentials. Pair with :func:`collect_tools` to drop the
    ``None`` from an agent's tool list in one step.

    Slack is a library-only integration with no remote handshake to defer,
    so the cleanest "missing credential" outcome is to omit it entirely
    rather than surface a runtime error later.
    """
    secret = ToolSettings().slack_token
    if not secret:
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


def ixora_tools(
    toolset: str | list[str] | None = None,
    *,
    url: str | None = None,
    include_tools: list[str] | None = None,
    transport: str = "streamable-http",
    timeout_seconds: int = 30,
    **kwargs: Any,
) -> Toolkit | MCPTools:
    """Build an agent's IBM i toolset. Resolves toolset names automatically.

    Default: returns an :class:`MCPTools` (or :class:`LazyMCPTools` when
    ``MCP_AUTH_MODE=ibmi``) connection to ibmi-mcp-server.

        Simple:  ixora_tools("performance")
        Mixed:   ixora_tools(include_tools=["execute_sql"], requires_confirmation_tools=["execute_sql"])
        Custom:  ixora_tools("text2sql", url="http://other-mcp:3010/mcp")

    When ``IXORA_CLI_MODE`` is enabled, returns an
    :class:`~agents.tools.ibmi_cli.IBMiCLITools` instance instead — the
    agent talks to the local ``ibmi`` binary with no MCP server in the
    path. ``toolset`` names pass through as the toolkit's curated scope
    (both paths resolve names via :mod:`agents.utils.tools`).
    ``include_tools`` (flat MCP tool names), ``requires_confirmation_tools``,
    and the MCP transport kwargs (``url``/``transport``/``timeout_seconds``/
    ``header_provider``) are ignored in CLI mode — ``IBMiCLITools`` exposes
    its own native tools and manages its own confirmation gating. PASE
    (``execute_pase_command``) has no CLI-mode equivalent.
    """
    if CLI_MODE:
        names: list[str] = (
            [toolset] if isinstance(toolset, str) else list(toolset) if toolset else []
        )
        return ibmi_cli_tools(toolsets=names or None)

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
