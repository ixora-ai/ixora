"""Which slot a tool call runs under, and the connection that resolves to."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

import runtime.resolve as resolve_mod
from runtime.agents import SURFACE_KEY
from runtime.bindings import Binding, Slot
from runtime.resolve import (
    NoProfile,
    ShadowedAgent,
    UnboundProfile,
    resolve_target,
    tool_slot,
)

AGENT = SimpleNamespace(
    id="order-holds",
    dependencies={
        "ibmi_tool_profiles": {"release_hold": "release", "list_holds": "inspect"},
        "ibmi_default_profile": "inspect",
        SURFACE_KEY: "s1",  # stamped by agno's load (app._agent_load)
    },
)


TWO_SLOTS = SimpleNamespace(
    id="order-holds",
    dependencies={
        "ibmi_profiles": [{"name": "inspect"}, {"name": "release"}],
        "ibmi_tool_profiles": {"release_hold": "release"},
    },
)


@pytest.mark.parametrize(
    ("agent", "tool", "slot"),
    [
        (AGENT, "release_hold", "release"),
        (AGENT, "list_holds", "inspect"),
        (AGENT, None, "inspect"),  # built-in tools use the default profile
        (AGENT, "not_declared", "inspect"),
        (SimpleNamespace(id="a", dependencies=None), "x", "default"),
        (
            SimpleNamespace(id="a", dependencies={"ibmi_default_profile": ""}),
            None,
            "default",
        ),
        (SimpleNamespace(id="a"), None, "default"),
        # Declared profiles and no default: the built-in tools have no slot.
        (TWO_SLOTS, None, None),
        (TWO_SLOTS, "release_hold", "release"),
        (TWO_SLOTS, "unmapped", None),
    ],
)
def test_tool_slot(agent: Any, tool: str | None, slot: str | None) -> None:
    assert tool_slot(agent, tool) == slot


class _Bindings:
    def __init__(self, bound: dict[tuple[str, str], Binding]) -> None:
        self.bound = bound

    def binding(self, agent_id: str, slot: str) -> Binding | None:
        return self.bound.get((agent_id, slot))

    def slots(self, agent_id: str) -> list[Slot]:
        return [Slot("inspect", None, {}), Slot("release", None, {})]


class _Connections:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID, str | None, str | None]] = []

    def target(
        self,
        connection_id: UUID,
        *,
        agent_id: str | None = None,
        run_id: str | None = None,
    ) -> Any:
        self.calls.append((connection_id, agent_id, run_id))
        return SimpleNamespace(connection_id=connection_id)


class _Engine:
    """Records the statements run in ``begin()`` blocks."""

    def __init__(self) -> None:
        self.statements: list[Any] = []

    @contextmanager
    def begin(self) -> Any:
        yield SimpleNamespace(execute=self.statements.append)


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> tuple[UUID, _Connections, _Engine]:
    release = uuid4()
    connections = _Connections()
    engine = _Engine()
    bindings = _Bindings({("order-holds", "release"): Binding(release, "s1")})
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: bindings)
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [])
    monkeypatch.setattr(resolve_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(resolve_mod, "get_engine", lambda: engine)
    monkeypatch.setattr(resolve_mod, "_last_touched", {})
    return release, connections, engine


def test_resolves_the_connection_bound_to_the_tools_slot(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    release, connections, _ = wired
    target = resolve_target(AGENT, "release_hold", run_id="run-1")
    assert target.connection_id == release
    assert connections.calls == [(release, "order-holds", "run-1")]


def test_an_unbound_slot_names_the_bind_command(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    with pytest.raises(UnboundProfile) as info:
        resolve_target(AGENT, "list_holds")
    assert (info.value.agent_id, info.value.slot) == ("order-holds", "inspect")
    assert str(info.value) == (
        "order-holds: profile 'inspect' is not bound. "
        "Run: ixora agents bind order-holds inspect=<connection>"
    )
    assert wired[1].calls == []


def test_a_binding_covers_only_the_surface_it_was_bound_to(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """Another version, or an object agno did not load, runs on no binding."""
    other = SimpleNamespace(
        id="order-holds", dependencies={**AGENT.dependencies, SURFACE_KEY: "s2"}
    )
    unstamped = SimpleNamespace(
        id="order-holds", dependencies={"ibmi_default_profile": "release"}
    )
    for agent in (other, unstamped):
        with pytest.raises(UnboundProfile, match="bound to another definition"):
            resolve_target(agent, "release_hold")
    assert wired[1].calls == []


def test_a_stored_component_shadowing_a_code_id_is_refused(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: True)
    with pytest.raises(ShadowedAgent, match="code-defined agent"):
        resolve_target(AGENT, "release_hold")
    assert wired[1].calls == []


def test_last_used_is_touched_at_most_once_per_interval(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, engine = wired
    clock = iter([1000.0, 1100.0, 1000.0 + resolve_mod.TOUCH_INTERVAL_SECONDS])
    monkeypatch.setattr(resolve_mod.time, "monotonic", lambda: next(clock))

    for _ in range(3):
        resolve_target(AGENT, "release_hold")

    assert len(engine.statements) == 2
    # Use is not an edit: the statement keeps updated_at as it is.
    compiled = str(engine.statements[0].compile())
    assert "last_used_at=now()" in compiled
    assert "updated_at=ixora.connections.updated_at" in compiled


def test_a_tool_without_a_slot_is_refused_before_any_lookup(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    with pytest.raises(NoProfile) as info:
        resolve_target(TWO_SLOTS, None)
    assert "built-in IBM i tools are not available" in str(info.value)
    assert "Set tools.profile in its manifest" in str(info.value)
    assert wired[1].calls == []
