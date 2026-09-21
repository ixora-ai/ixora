"""Unit tests for IBMiToolkit's registry identity (name / id).

Tier 1 — no infrastructure. agno 3.0's ``Toolkit.__init__`` freezes ``id``
from the name it was constructed with. IBMiToolkit defaults to ``name="ibmi"``
so both the name and the id stay stable for every instance, which is what
lets a stored agent's ``(toolkit, name)`` tool references bind.
"""

from __future__ import annotations

from agents.tools.ibmi.backends import MapepireBackend
from agents.tools.ibmi.toolkit import IBMiToolkit


def test_name_and_id_are_ibmi() -> None:
    tk = IBMiToolkit()

    assert tk.name == "ibmi"
    assert tk.id == "ibmi"
    assert repr(tk).startswith("<IBMiToolkit id=ibmi name=ibmi ")
    assert isinstance(tk._backend, MapepireBackend)


def test_explicit_name_wins() -> None:
    """Callers needing a distinct registry identity pass their own name."""
    tk = IBMiToolkit(name="ibmi-other")

    assert tk.name == "ibmi-other"
    assert tk.id == "ibmi-other"


def test_legacy_kwargs_are_inert() -> None:
    """Older call sites passed MCP-era kwargs; they must not break construction."""
    tk = IBMiToolkit(timeout_seconds=99, include_tools=["x"])

    assert tk.name == "ibmi"
