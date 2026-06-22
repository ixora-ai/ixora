"""Tier-1 unit tests for ``agents.utils.toolsets.ixora_tools``.

``ixora_tools`` returns a scoped :class:`IBMiToolkit` — the fixed
progressive-disclosure surface (its own methods), never the server's raw
tools. No real MCP server, no DB — construction only.
"""

from __future__ import annotations

import agents.utils.toolsets as toolsets
from agents.tools.ibmi import IBMiToolkit


def test_returns_scoped_ibmi_toolkit() -> None:
    result = toolsets.ixora_tools(["performance"])
    assert isinstance(result, IBMiToolkit)
    assert result.toolsets == ("performance",)
    # Fixed method surface, not the server's raw tools.
    assert "validate_and_run_sql" in result.functions
    assert "run_tool" in result.functions
    assert "execute_sql" not in result.functions


def test_string_toolset_is_scoped() -> None:
    result = toolsets.ixora_tools("performance")
    assert result.toolsets == ("performance",)


def test_no_toolset_is_unscoped() -> None:
    result = toolsets.ixora_tools()
    assert isinstance(result, IBMiToolkit)
    assert result.toolsets == ()


def test_inert_kwargs_are_ignored() -> None:
    # include_tools / requires_confirmation_tools are dropped — the toolkit
    # owns its surface and HITL set, so they must not reach (or grow) it.
    result = toolsets.ixora_tools(
        include_tools=["execute_sql"],
        requires_confirmation_tools=["execute_sql"],
    )
    assert isinstance(result, IBMiToolkit)
    assert result.toolsets == ()
    assert "execute_sql" not in result.functions
    assert "validate_and_run_sql" in result.functions
