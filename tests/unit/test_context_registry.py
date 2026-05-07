"""Tier-1 unit tests for ``agents.utils.context.registry``.

Covers:
- ``register`` idempotency
- ``backends()`` returns a defensive snapshot
- ``asetup_all`` / ``aclose_all`` invoke every backend exactly once
- Errors in one backend do not block the others (gather swallows)
- Empty registry is safe to set up / close
- The module-default ``context_registry`` and a fresh instance are
  independent (proves tests can isolate themselves)

No I/O — backends are stubs implementing ``ContextBackend``'s minimal
abstract surface.
"""

from __future__ import annotations

import pytest
from agno.context import ContextBackend, Status

from agents.utils.context import ContextRegistry, context_registry
from agents.utils.context import registry as registry_mod


# ---------------------------------------------------------------------------
# Stub backend — counts setup/close calls, optionally raises
# ---------------------------------------------------------------------------


class _StubBackend(ContextBackend):
    def __init__(
        self, *, raise_on_setup: bool = False, raise_on_close: bool = False
    ) -> None:
        self.setup_calls = 0
        self.close_calls = 0
        self._raise_on_setup = raise_on_setup
        self._raise_on_close = raise_on_close

    async def asetup(self) -> None:
        self.setup_calls += 1
        if self._raise_on_setup:
            raise RuntimeError("boom-setup")

    async def aclose(self) -> None:
        self.close_calls += 1
        if self._raise_on_close:
            raise RuntimeError("boom-close")

    def get_tools(self) -> list:
        return []

    def status(self) -> Status:
        return Status(ok=True, detail="stub")

    async def astatus(self) -> Status:
        return self.status()


# ---------------------------------------------------------------------------
# register() / backends()
# ---------------------------------------------------------------------------


def test_register_returns_the_backend() -> None:
    reg = ContextRegistry()
    b = _StubBackend()
    assert reg.register(b) is b


def test_register_is_idempotent() -> None:
    reg = ContextRegistry()
    b = _StubBackend()
    reg.register(b)
    reg.register(b)
    assert reg.backends() == [b]


def test_register_preserves_insertion_order() -> None:
    reg = ContextRegistry()
    a, b, c = _StubBackend(), _StubBackend(), _StubBackend()
    reg.register(a)
    reg.register(b)
    reg.register(c)
    assert reg.backends() == [a, b, c]


def test_backends_returns_snapshot() -> None:
    reg = ContextRegistry()
    b = _StubBackend()
    reg.register(b)
    snap = reg.backends()
    snap.clear()
    assert reg.backends() == [b], "mutating snapshot must not affect registry"


# ---------------------------------------------------------------------------
# asetup_all / aclose_all
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_asetup_all_invokes_every_backend_once() -> None:
    reg = ContextRegistry()
    a, b = _StubBackend(), _StubBackend()
    reg.register(a)
    reg.register(b)
    await reg.asetup_all()
    assert a.setup_calls == 1
    assert b.setup_calls == 1


@pytest.mark.asyncio
async def test_aclose_all_invokes_every_backend_once() -> None:
    reg = ContextRegistry()
    a, b = _StubBackend(), _StubBackend()
    reg.register(a)
    reg.register(b)
    await reg.aclose_all()
    assert a.close_calls == 1
    assert b.close_calls == 1


@pytest.mark.asyncio
async def test_asetup_all_swallows_errors_and_continues() -> None:
    reg = ContextRegistry()
    boom = _StubBackend(raise_on_setup=True)
    good = _StubBackend()
    reg.register(boom)
    reg.register(good)
    await reg.asetup_all()  # must not raise
    assert boom.setup_calls == 1
    assert good.setup_calls == 1


@pytest.mark.asyncio
async def test_aclose_all_swallows_errors_and_continues() -> None:
    reg = ContextRegistry()
    boom = _StubBackend(raise_on_close=True)
    good = _StubBackend()
    reg.register(boom)
    reg.register(good)
    await reg.aclose_all()  # must not raise
    assert boom.close_calls == 1
    assert good.close_calls == 1


@pytest.mark.asyncio
async def test_empty_registry_is_safe() -> None:
    reg = ContextRegistry()
    await reg.asetup_all()
    await reg.aclose_all()
    assert reg.backends() == []


# ---------------------------------------------------------------------------
# Default instance isolation
# ---------------------------------------------------------------------------


def test_default_context_registry_is_a_context_registry() -> None:
    assert isinstance(context_registry, ContextRegistry)
    # Same identity as the module attribute — production code imports
    # either form and gets the same instance.
    assert context_registry is registry_mod.context_registry


def test_fresh_instance_does_not_see_default_registry_state() -> None:
    """A fresh ContextRegistry starts empty even if the default has
    backends registered. Proves tests can isolate themselves."""
    context_registry.register(_StubBackend())
    fresh = ContextRegistry()
    assert fresh.backends() == []
