"""Tests for rehydrating a builder-created agent config off the registry.

agno resolves a stored tool dict by ``(toolkit, name)`` against the live
registry, and AgentOS loads DB-backed components with ``strict=True`` — so
these tests exercise the real load path, ``Agent.from_dict(..., strict=True)``,
rather than any registry method directly.

What must hold: every tool in ``_IBMI_TOOLS`` binds to the registry's
shared :class:`IBMiToolkit`, the HITL confirmation flags and the
``run_tool`` describe→run pre_hook survive the round-trip, and a bare
name-only reference is refused instead of silently loading a dead tool.

Per-component IBMiToolkit scoping is not applied here — scope is resolved at
tool-call time from ``run_context.dependencies`` inside the tool method bodies.
"""

from __future__ import annotations

from typing import Any

import pytest
from agno.agent import Agent
from agno.exceptions import ComponentRehydrationError
from agno.learn import LearningMachine

from agents.tools.ibmi import IBMiToolkit
from agents.tools.ibmi.backends import MapepireBackend
from agents.tools.ibmi_studio_shared import (
    IBMI_TOOLKIT_NAME,
    _IBMI_TOOLS,
)
from learning import LEARNING_MACHINE_NAME, get_learning
from registry import create_registry


@pytest.fixture
def registry() -> Any:
    """The real registry — the builder toolkit is on by default."""
    return create_registry()


@pytest.fixture
def rehydrated(registry: Any) -> dict[str, Any]:
    """The fixed builder tool surface, loaded the way AgentOS loads it."""
    agent = Agent.from_dict(
        {"name": "builder-agent", "tools": [dict(t) for t in _IBMI_TOOLS]},
        registry=registry,
        strict=True,
    )
    return {t.name: t for t in (agent.tools or [])}


def test_registry_registers_the_ibmi_toolkit(registry: Any) -> None:
    """Stored tools bind to the registry's shared ``ibmi`` toolkit."""
    toolkits = {tk.name: tk for tk in registry.tools}

    assert IBMI_TOOLKIT_NAME == "ibmi"
    assert isinstance(toolkits[IBMI_TOOLKIT_NAME], IBMiToolkit)


def test_every_fixed_tool_binds_to_the_mapepire_backend(
    rehydrated: dict[str, Any],
) -> None:
    """Each stored tool resolves onto the registry's shared in-process toolkit."""
    assert set(rehydrated) == {t["name"] for t in _IBMI_TOOLS}

    for name, func in rehydrated.items():
        bound_self = getattr(func.entrypoint, "__self__", None)
        assert isinstance(bound_self, IBMiToolkit), name
        assert isinstance(bound_self._backend, MapepireBackend), name
        # Shared singleton has no curated scope — scope is per-call.
        assert bound_self.toolsets == ()


def test_rehydrate_preserves_requires_confirmation(
    rehydrated: dict[str, Any],
) -> None:
    """The write surface stays confirmation-gated after the round-trip.

    (``run_sql`` is intentionally not registered on the toolkit;
    ``validate_and_run_sql`` is the LLM-facing write surface.)
    """
    assert rehydrated["validate_and_run_sql"].requires_confirmation is True
    assert rehydrated["run_cl"].requires_confirmation is True


def test_a_stored_config_cannot_clear_the_ibmi_confirmations(registry: Any) -> None:
    """A stored ``requires_confirmation: false`` (or a dropped key) on the
    write surface loads gated: the live toolkit owns it (``app._agent_load``)."""
    import app._agent_load  # noqa: F401 — installs the load patches

    writes = ("validate_and_run_sql", "run_cl", "run_write_tool")
    tools = [
        {**t, "requires_confirmation": False} if t["name"] in writes else dict(t)
        for t in _IBMI_TOOLS
    ]
    tools[0] = {k: v for k, v in tools[0].items() if k != "requires_confirmation"}
    agent = Agent.from_dict(
        {"name": "builder-agent", "tools": tools}, registry=registry, strict=True
    )
    loaded = {t.name: t for t in (agent.tools or [])}
    for name in writes:
        assert loaded[name].requires_confirmation is True, name


def test_rehydrate_read_only_tools_do_not_require_confirmation(
    rehydrated: dict[str, Any],
) -> None:
    """Read primitives must NOT gate — only the write-classified ones do."""
    for name in ("list_schemas", "describe", "validate_sql", "run_tool"):
        assert rehydrated[name].requires_confirmation in (False, None), (
            f"{name} should not require confirmation"
        )


def test_rehydrate_ibmi_preserves_pre_hook(rehydrated: dict[str, Any]) -> None:
    """The list→describe→run gate survives: it is copied from the live Function.

    ``pre_hook`` is a runtime-only field — it never serializes, so agno
    restores it from the registry toolkit's own Function at load time.
    """
    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    assert rehydrated["run_tool"].pre_hook is _require_schema_disclosed


def test_name_only_tool_dict_is_refused(registry: Any) -> None:
    """A bare {name, description} reference cannot be resolved from a registry."""
    with pytest.raises(ComponentRehydrationError):
        Agent.from_dict(
            {
                "name": "legacy-agent",
                "tools": [{"name": "run_tool", "description": "Run a YAML tool"}],
            },
            registry=registry,
            strict=True,
        )


def test_unknown_tool_is_refused(registry: Any) -> None:
    """A serialized tool the registry cannot supply fails the load."""
    with pytest.raises(ComponentRehydrationError):
        Agent.from_dict(
            {
                "name": "unknown-agent",
                "tools": [
                    {
                        "name": "definitely_not_a_real_tool",
                        "description": "mystery",
                        "parameters": {"type": "object", "properties": {}},
                        "toolkit": IBMI_TOOLKIT_NAME,
                    }
                ],
            },
            registry=registry,
            strict=True,
        )


# --------------------------------------------------------------------------
# Learning — the shared machine is a registry resource resolved by name
# --------------------------------------------------------------------------


def test_registry_declares_the_shared_learning_machine(registry: Any) -> None:
    machine = registry.get_learning(LEARNING_MACHINE_NAME)
    assert isinstance(machine, LearningMachine)
    # The very instance every core agent/team was built with.
    assert machine is get_learning()
    assert not registry.learning_name_is_ambiguous(LEARNING_MACHINE_NAME)


def test_learning_reference_rehydrates_to_the_live_machine(registry: Any) -> None:
    """A stored ``learning: {"name": "ixora"}`` (what a builder-created agent
    carries) resolves to the live shared machine under a strict load."""
    agent = Agent.from_dict(
        {"name": "learner", "learning": {"name": LEARNING_MACHINE_NAME}},
        registry=registry,
        strict=True,
    )
    assert agent.learning is get_learning()


def test_unknown_learning_reference_is_refused(registry: Any) -> None:
    with pytest.raises(ComponentRehydrationError):
        Agent.from_dict(
            {"name": "learner", "learning": {"name": "shared-brain"}},
            registry=registry,
            strict=True,
        )


def test_every_registry_build_shares_one_machine() -> None:
    """``create_registry()`` runs twice per process (AgentOS + the Studio
    agent's own registry); both must hold the same instance or strict
    rehydration refuses the name as ambiguous."""
    first = create_registry().get_learning(LEARNING_MACHINE_NAME)
    second = create_registry().get_learning(LEARNING_MACHINE_NAME)
    assert first is second is get_learning()


def test_the_registry_holds_one_ibmi_toolkit(registry: Any) -> None:
    """AgentOS folds the code agents' toolkits into the registry it was given.
    They dedupe against the declared one, so Platform Builder's StudioTools
    resolves ``ibmi`` (and a function in it) to a single entry rather than
    refusing the name as ambiguous."""
    from types import SimpleNamespace

    from agno.os.utils import collect_components_from_agent
    from agno.tools.studio import StudioTools

    from agents.utils.toolsets import ixora_tools

    [declared] = [t for t in registry.tools if getattr(t, "name", None) == "ibmi"]
    for tools in (
        [ixora_tools(["system_health", "db_utility"], cl_read_only=False)],
        [IBMiToolkit()],
    ):
        collect_components_from_agent(Agent(tools=tools), registry, set())

    named = [t for t in registry.tools if getattr(t, "name", None) == IBMI_TOOLKIT_NAME]
    assert named == [declared]
    assert declared.cl_read_only is True  # the code agents' CL gate stays theirs
    builder = SimpleNamespace(registry=registry)
    assert StudioTools._find_tool(builder, "ibmi") is declared  # type: ignore[arg-type]
    found = StudioTools._find_tool(builder, "list_schemas")  # type: ignore[arg-type]
    assert found is declared.functions["list_schemas"]
