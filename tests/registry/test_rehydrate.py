"""Tests for :meth:`IxoraRegistry.rehydrate_function`.

Per-component IBMiCLITools scoping is no longer applied here — scope
is resolved at tool-call time from ``run_context.dependencies``
inside the tool method bodies. This suite verifies that the registry:

1. Still returns live MCPTools connections for MCP-backed tool names.
2. Rehydrates non-MCP tools via ``_entrypoint_lookup`` so the tool
   binds to whatever shared toolkit instance was registered at
   :func:`create_registry` time.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from agents.tools.ibmi_cli import IBMiCLITools
from registry import create_registry


@pytest.fixture
def registry() -> Any:
    """A real registry with the builder flag enabled so the shared
    ``IBMiCLITools()`` singleton is present in ``_entrypoint_lookup``.
    """
    prev = os.environ.get("IXORA_ENABLE_BUILDER")
    os.environ["IXORA_ENABLE_BUILDER"] = "1"
    try:
        yield create_registry()
    finally:
        if prev is None:
            os.environ.pop("IXORA_ENABLE_BUILDER", None)
        else:
            os.environ["IXORA_ENABLE_BUILDER"] = prev


def test_rehydrate_ibmi_run_tool_binds_shared_singleton(registry: Any) -> None:
    """Non-MCP tool dicts bind to the shared IBMiCLITools instance."""
    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
        }
    )

    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)
    # Shared singleton has no curated scope (unless statically
    # constructed with toolsets, which the builder-flag path doesn't).
    assert bound_self.toolsets == ()


def test_rehydrate_ibmi_preserves_pre_hook(registry: Any) -> None:
    """The rehydrated run_tool Function keeps the list→describe→run gate.

    The pre_hook is attached to the singleton's
    ``functions['run_tool']`` in ``IBMiCLITools.__init__``, so as long
    as the entrypoint lookup binds to that function (not a
    Function.from_dict copy), the gate survives.
    """
    from agents.tools.ibmi_cli.toolkit import _require_schema_disclosed

    func = registry.rehydrate_function(
        {
            "name": "run_tool",
            "description": "Execute a named YAML tool",
        }
    )
    # Entrypoint is the bound method of the singleton, and its
    # pre_hook attribute matches the canonical one.
    singleton = func.entrypoint.__self__
    assert singleton.functions["run_tool"].pre_hook is _require_schema_disclosed


def test_rehydrate_list_tools_binds_shared_singleton(registry: Any) -> None:
    """list_tools rehydrates to the shared singleton as well."""
    func = registry.rehydrate_function(
        {
            "name": "list_tools",
            "description": "List available YAML-defined IBM i tools",
        }
    )
    bound_self = getattr(func.entrypoint, "__self__", None)
    assert isinstance(bound_self, IBMiCLITools)


def test_rehydrate_preserves_requires_confirmation(registry: Any) -> None:
    """validate_and_run_sql and run_cl Functions must carry
    requires_confirmation=True after rehydration — the Toolkit sets this at
    construction, and the live-Function lookup in rehydrate_function must
    not drop it. (``run_sql`` is intentionally not registered on the
    toolkit; ``validate_and_run_sql`` is the LLM-facing write surface.)"""
    validate_and_run_sql_fn = registry.rehydrate_function(
        {"name": "validate_and_run_sql"}
    )
    run_cl_fn = registry.rehydrate_function({"name": "run_cl"})

    assert validate_and_run_sql_fn.requires_confirmation is True
    assert run_cl_fn.requires_confirmation is True


def test_rehydrate_read_only_tools_do_not_require_confirmation(
    registry: Any,
) -> None:
    """Read primitives (list_schemas, describe, validate_sql) must
    NOT require confirmation — only the write-classified primitives
    (run_sql, run_cl) gate."""
    for name in ("list_schemas", "describe", "validate_sql", "run_tool"):
        fn = registry.rehydrate_function({"name": name})
        assert fn.requires_confirmation in (False, None), (
            f"{name} should not require confirmation"
        )


def test_rehydrate_unknown_non_mcp_tool_falls_through(registry: Any) -> None:
    """An unknown non-MCP tool name still returns a Function
    (entrypoint may be None)."""
    func = registry.rehydrate_function(
        {
            "name": "definitely_not_a_real_tool",
            "description": "mystery",
        }
    )
    # Function.from_dict succeeds; the entrypoint is None because
    # the lookup missed.
    assert func.name == "definitely_not_a_real_tool"
    assert func.entrypoint is None
