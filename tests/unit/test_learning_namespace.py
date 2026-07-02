"""Unit tests for per-system learning namespace resolution.

Tier 1 — no infrastructure. Verifies that:
  * ``resolve_namespace()`` reads the ``mcp_memory_namespace`` contextvar and
    falls back to "ibmi" when it is unset (static / none-mode / import time).
  * ``IxoraLearningMachine`` injects the resolved namespace into the entry
    methods agno calls, on both the sync read path and the async write path.

The base ``LearningMachine`` methods are patched so no DB/store is touched.
"""

from __future__ import annotations

import asyncio

from agno.learn import LearningMachine

from auth.context import mcp_memory_namespace
from learning.factory import IxoraLearningMachine, resolve_namespace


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
