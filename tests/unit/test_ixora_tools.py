"""Tier-1 unit tests for ``agents.utils.toolsets.ixora_tools``.

Covers the MCP-vs-CLI dispatch added with ``IXORA_CLI_MODE``:

- default mode → an ``MCPTools`` (or ``LazyMCPTools``) connection
- ``IXORA_CLI_MODE`` on, with a toolset → an ``IBMiCLITools`` scoped to it
- ``IXORA_CLI_MODE`` on, with ``include_tools`` only → ``IBMiCLITools``
  with its native tools (the MCP tool names are ignored)

``CLI_MODE`` is captured at import time, so the tests patch
``agents.utils.toolsets.CLI_MODE`` directly rather than touch the env.
No real MCP server, no ``ibmi`` binary, no DB — construction only.
"""

from __future__ import annotations

import pytest
from agno.tools.mcp import MCPTools

import agents.utils.toolsets as toolsets
from agents.config import SQL_TOOLS
from agents.tools.ibmi_cli import IBMiCLITools


def test_default_mode_returns_mcp_connection() -> None:
    result = toolsets.ixora_tools(include_tools=SQL_TOOLS)
    assert isinstance(result, MCPTools)


def test_cli_mode_with_toolset_scopes_the_toolkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(toolsets, "CLI_MODE", True)
    result = toolsets.ixora_tools(["performance"])
    assert isinstance(result, IBMiCLITools)
    assert result.toolsets == ("performance",)
    assert "validate_and_run_sql" in result.functions


def test_cli_mode_with_include_tools_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(toolsets, "CLI_MODE", True)
    result = toolsets.ixora_tools(
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=["execute_sql"],
    )
    assert isinstance(result, IBMiCLITools)
    # include_tools / requires_confirmation_tools use MCP tool names that
    # don't exist on IBMiCLITools — they're ignored; native tools are exposed.
    assert result.toolsets == ()
    assert "validate_and_run_sql" in result.functions
    assert "list_schemas" in result.functions
