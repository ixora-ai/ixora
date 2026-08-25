"""Unit tests for IBMiToolkit's registry identity (name / id).

Tier 1 — no infrastructure. agno 3.0's ``Toolkit.__init__`` freezes ``id``
from the name it was constructed with, and ``MCPTools`` substitutes a
URL-derived name when none is passed. IBMiToolkit passes ``name="ibmi"`` so
both the name and the id stay stable no matter which MCP endpoint the
deployment points at.
"""

from __future__ import annotations

from agents.tools.ibmi.toolkit import IBMiToolkit


def test_name_and_id_are_ibmi() -> None:
    tk = IBMiToolkit(backend="cli")

    assert tk.name == "ibmi"
    assert tk.id == "ibmi"
    assert repr(tk).startswith("<IBMiToolkit id=ibmi name=ibmi ")


def test_id_is_independent_of_mcp_url() -> None:
    """A different MCP endpoint must not change the toolkit's identity."""
    tk = IBMiToolkit(backend="cli", url="http://other:9999/mcp")

    assert tk.name == "ibmi"
    assert tk.id == "ibmi"


def test_explicit_name_wins() -> None:
    """Callers needing a distinct registry identity pass their own name."""
    tk = IBMiToolkit(backend="cli", name="ibmi-cli")

    assert tk.name == "ibmi-cli"
    assert tk.id == "ibmi-cli"
