"""Unit tests for per-system learning namespace resolution and the factory.

Tier 1 — no infrastructure. Verifies that:
  * ``resolve_namespace()`` reads the ``mcp_memory_namespace`` contextvar and
    falls back to "ibmi" when it is unset (static / none-mode / import time).
  * ``IxoraLearningMachine`` injects the resolved namespace into the entry
    methods agno calls, on both the sync read path and the async write path.
  * ``get_learning()`` hands out one memoized machine named ``ixora`` (the
    registry-declared shared resource), while a custom config builds a
    fresh unnamed (inline) machine.

The base ``LearningMachine`` methods are patched so no DB/store is touched,
and the factory's db / model / knowledge lookups are stubbed.
"""

from __future__ import annotations

import asyncio
from functools import cache

from agno.learn import LearningMachine

from auth.context import mcp_memory_namespace
from learning import factory
from learning.factory import (
    DEFAULT_CONFIG,
    LEARNING_MACHINE_NAME,
    IxoraLearningMachine,
    LearningConfig,
    get_learning,
    resolve_namespace,
)


def test_resolve_namespace_default_is_ibmi() -> None:
    assert resolve_namespace() == "ibmi"


def test_resolve_namespace_reads_contextvar() -> None:
    token = mcp_memory_namespace.set("system:abc-123")
    try:
        assert resolve_namespace() == "system:abc-123"
    finally:
        mcp_memory_namespace.reset(token)


def test_ixora_learning_machine_is_subclass() -> None:
    assert issubclass(IxoraLearningMachine, LearningMachine)


def test_build_context_injects_fallback_namespace(monkeypatch) -> None:
    captured: dict[str, str | None] = {}

    def fake_build_context(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        captured["namespace"] = kwargs.get("namespace")
        return ""

    monkeypatch.setattr(LearningMachine, "build_context", fake_build_context)
    machine = IxoraLearningMachine.__new__(IxoraLearningMachine)

    machine.build_context(user_id="u1", session_id="s1")
    assert captured["namespace"] == "ibmi"


def test_build_context_injects_scoped_namespace(monkeypatch) -> None:
    captured: dict[str, str | None] = {}

    def fake_build_context(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        captured["namespace"] = kwargs.get("namespace")
        return ""

    monkeypatch.setattr(LearningMachine, "build_context", fake_build_context)
    machine = IxoraLearningMachine.__new__(IxoraLearningMachine)

    token = mcp_memory_namespace.set("system:prod-1")
    try:
        machine.build_context(user_id="u1")
    finally:
        mcp_memory_namespace.reset(token)
    assert captured["namespace"] == "system:prod-1"


def test_aprocess_write_path_injects_namespace(monkeypatch) -> None:
    """The learnings WRITE path (async) must carry the scoped namespace."""
    captured: dict[str, str | None] = {}

    async def fake_aprocess(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        captured["namespace"] = kwargs.get("namespace")

    monkeypatch.setattr(LearningMachine, "aprocess", fake_aprocess)
    machine = IxoraLearningMachine.__new__(IxoraLearningMachine)

    token = mcp_memory_namespace.set("system:dev-2")
    try:
        asyncio.run(machine.aprocess([], user_id="u1"))
    finally:
        mcp_memory_namespace.reset(token)
    assert captured["namespace"] == "system:dev-2"


def test_explicit_namespace_is_not_overridden(monkeypatch) -> None:
    """A caller-supplied truthy namespace wins over the contextvar."""
    captured: dict[str, str | None] = {}

    def fake_get_tools(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        captured["namespace"] = kwargs.get("namespace")
        return []

    monkeypatch.setattr(LearningMachine, "get_tools", fake_get_tools)
    machine = IxoraLearningMachine.__new__(IxoraLearningMachine)

    token = mcp_memory_namespace.set("system:ctx")
    try:
        machine.get_tools(user_id="u1", namespace="explicit")
    finally:
        mcp_memory_namespace.reset(token)
    assert captured["namespace"] == "explicit"


def _stub_factory_infra(monkeypatch) -> None:  # noqa: ANN001
    """Keep ``_build_learning`` infra-free: no engine, no model, no PgVector.

    The memo is swapped for a fresh cache so the test never populates (or
    clears) the process-wide shared machine other tiers rely on.
    """
    import learning.knowledge as knowledge_mod

    monkeypatch.setattr(factory, "get_postgres_db", lambda: None)
    monkeypatch.setattr(factory, "_default_learning_model", lambda: None)
    # setitem, not setattr: setattr's save-the-old-value getattr would trip
    # the module's lazy __getattr__ and build the real PgVector.
    monkeypatch.setitem(knowledge_mod.__dict__, "ibmi_knowledge", None)
    monkeypatch.setattr(
        factory,
        "_shared_learning",
        cache(
            lambda: factory._build_learning(DEFAULT_CONFIG, name=LEARNING_MACHINE_NAME)
        ),
    )


def test_default_learning_is_one_named_machine(monkeypatch) -> None:
    _stub_factory_infra(monkeypatch)

    shared = get_learning()
    assert isinstance(shared, IxoraLearningMachine)
    assert shared.name == LEARNING_MACHINE_NAME == "ixora"
    # Memoized: every agent, team, and the registry hold the same instance —
    # a distinct same-named machine would make strict rehydration refuse
    # the name as ambiguous.
    assert get_learning() is shared
    assert get_learning(DEFAULT_CONFIG) is shared


def test_custom_config_builds_an_unnamed_machine(monkeypatch) -> None:
    _stub_factory_infra(monkeypatch)

    custom = get_learning(LearningConfig(enable_learned_knowledge=False))
    assert custom.name is None  # inlined in its agent's config, not referenced
    assert custom is not get_learning()
    assert custom.learned_knowledge is False


def test_shared_machine_carries_the_resolved_model(monkeypatch) -> None:
    """agno binds the first component's model into a model-less machine, so
    the shared machine must declare one up front."""
    _stub_factory_infra(monkeypatch)
    sentinel = object()
    monkeypatch.setattr(factory, "_default_learning_model", lambda: sentinel)

    assert get_learning().model is sentinel
