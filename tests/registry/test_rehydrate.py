"""Tests for :meth:`IxoraRegistry.rehydrate_function`.

Covers the per-component IBMiCLITools scoping path added by the
builder feature:

1. Scoped tool dicts (``_ibmi_toolsets`` / ``_ibmi_extra_tools``)
   rehydrate into a fresh per-component :class:`IBMiCLITools`
   instance.
2. The returned Function carries the ``_require_schema_disclosed``
   pre_hook — reconstructing via ``Function.from_dict`` would drop it.
3. ``_ibmi_extra_tools``-only (no toolsets) also triggers the scoped
   path.
4. Dicts with neither stash key fall through to the legacy shared
   singleton path.
"""

from __future__ import annotations

from typing import Any

import pytest

from agents.tools.ibmi_cli import IBMiCLITools
from agents.tools.ibmi_cli.toolkit import _require_schema_disclosed
from registry import create_registry


@pytest.fixture
def registry() -> Any:
    """A real registry — ``IXORA_ENABLE_BUILDER`` is toggled on so the
    shared ``IBMiCLITools`` singleton is present in ``_entrypoint_lookup``.
    """
    import os

    prev = os.environ.get("IXORA_ENABLE_BUILDER")
    os.environ["IXORA_ENABLE_BUILDER"] = "1"
    try:
        yield create_registry()
    finally:
        if prev is None:
            os.environ.pop("IXORA_ENABLE_BUILDER", None)
        else:
            os.environ["IXORA_ENABLE_BUILDER"] = prev


def test_rehydrate_ibmi_run_tool_scoped(registry: Any) -> None:
    """run_tool with ``_ibmi_toolsets`` returns a per-component instance."""
    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
            "_ibmi_toolsets": ["daily_health"],
            "_ibmi_extra_tools": [],
        }
    )

    # Entry bound to a fresh instance, not the shared singleton.
    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)
    assert bound_self.toolsets == ("daily_health",)


def test_rehydrate_ibmi_preserves_pre_hook(registry: Any) -> None:
    """The rehydrated run_tool Function keeps the list→describe→run gate."""
    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
            "_ibmi_toolsets": ["daily_health"],
            "_ibmi_extra_tools": [],
        }
    )

    assert func.pre_hook is _require_schema_disclosed


def test_rehydrate_ibmi_extra_tools_only(registry: Any) -> None:
    """No toolsets + non-empty ``_ibmi_extra_tools`` still rehydrates scoped."""
    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
            "_ibmi_toolsets": [],
            "_ibmi_extra_tools": ["custom_x"],
        }
    )

    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)
    assert bound_self.toolsets == ()
    assert "custom_x" in bound_self.allowed_tools


def test_rehydrate_ibmi_no_scope_fallback(registry: Any) -> None:
    """Tool dicts without ``_ibmi_*`` fall through to the legacy singleton path."""
    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
        }
    )

    # Legacy path: entrypoint resolved via Registry._entrypoint_lookup,
    # which points at the shared IBMiCLITools singleton — so the bound
    # self is *some* IBMiCLITools, but without per-component scope.
    bound_self = getattr(func.entrypoint, "__self__", None)
    # Either shared singleton or None (if lookup miss).
    if bound_self is not None:
        assert isinstance(bound_self, IBMiCLITools)
        assert bound_self.toolsets == ()
        assert bound_self.extra_tools == ()


def test_rehydrate_describe_tool_scoped(registry: Any) -> None:
    """describe_tool follows the same scoping path as run_tool."""
    func = registry.rehydrate_function(
        {
            "name": "describe_tool",
            "description": "Show a YAML tool's parameter schema",
            "_ibmi_toolsets": ["daily_health"],
            "_ibmi_extra_tools": ["custom_x"],
        }
    )

    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)
    assert bound_self.toolsets == ("daily_health",)
    assert "custom_x" in bound_self.allowed_tools


def test_rehydrate_list_tools_scoped(registry: Any) -> None:
    """list_tools is also a scoped IBMiCLITools entrypoint."""
    func = registry.rehydrate_function(
        {
            "name": "list_tools",
            "description": "List available YAML-defined IBM i tools",
            "_ibmi_toolsets": ["daily_health"],
            "_ibmi_extra_tools": [],
        }
    )

    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)
    assert bound_self.toolsets == ("daily_health",)
