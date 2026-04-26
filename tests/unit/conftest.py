"""Unit-tier fixtures.

Pure-function tests live here. No DB, no MCP, no Agno runtime. Helpers in
this conftest should never touch the filesystem outside ``tmp_path`` or the
network at all.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[float], None]]:
    """Replace ``time.time`` and ``time.monotonic`` with a controllable stub.

    Yields a setter ``advance(seconds)`` that increments the frozen clock.
    Useful for rate-limiter window-expiry tests without real ``time.sleep``.
    """
    import time

    current = [1_700_000_000.0]  # arbitrary fixed start

    def fake_time() -> float:
        return current[0]

    def advance(seconds: float) -> None:
        current[0] += seconds

    monkeypatch.setattr(time, "time", fake_time)
    monkeypatch.setattr(time, "monotonic", fake_time)
    yield advance
