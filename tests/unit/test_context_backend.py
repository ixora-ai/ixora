"""Tier-1 unit tests for ``agents.utils.context.backend``.

Covers:
- Type validation at construction (eager rejects Lazy; both reject foreign types)
- ``asetup``/``aclose`` delegate to the toolkit's connect/close exactly once
- ``get_tools`` returns the wrapped toolkit
- Status strings reflect mode (eager vs lazy) and tool count

No real MCP server. Toolkits are constructed with valid kwargs (no
network) and ``connect``/``close`` are monkeypatched to count calls.
"""

from __future__ import annotations

import pytest
from agno.context import ContextBackend
from agno.tools.mcp import MCPTools

from agents.utils.context.backend import IBMiMCPBackend, IBMiMCPLazyBackend
from agents.utils.lazy_mcp import LazyMCPTools


# ---------------------------------------------------------------------------
# Helpers — build real MCPTools / LazyMCPTools that don't actually connect
# ---------------------------------------------------------------------------


def _eager_toolkit(
    monkeypatch: pytest.MonkeyPatch, *, include: list[str] | None = None
) -> MCPTools:
    tk = MCPTools(
        transport="streamable-http",
        url="http://test-mcp:3010/mcp",
        include_tools=include or ["t1", "t2"],
    )
    return _patch_lifecycle(tk, monkeypatch)


def _lazy_toolkit(
    monkeypatch: pytest.MonkeyPatch, *, include: list[str] | None = None
) -> LazyMCPTools:
    tk = LazyMCPTools(
        transport="streamable-http",
        url="http://test-mcp:3010/mcp",
        include_tools=include or ["t1", "t2"],
    )
    return _patch_lifecycle(tk, monkeypatch)


def _patch_lifecycle(tk, monkeypatch: pytest.MonkeyPatch):
    """Replace connect/close with counters so tests don't open sockets."""
    counters = {"connect": 0, "close": 0}

    async def _fake_connect(self, *args, **kwargs) -> None:  # noqa: ANN001
        counters["connect"] += 1

    async def _fake_close(self) -> None:  # noqa: ANN001
        counters["close"] += 1

    monkeypatch.setattr(type(tk), "connect", _fake_connect)
    monkeypatch.setattr(type(tk), "close", _fake_close)
    tk._counters = counters  # type: ignore[attr-defined]
    return tk


# ---------------------------------------------------------------------------
# Type validation at construction
# ---------------------------------------------------------------------------


def test_eager_backend_rejects_non_mcptools() -> None:
    with pytest.raises(TypeError, match="requires an MCPTools instance"):
        IBMiMCPBackend(toolkit=object())  # type: ignore[arg-type]


def test_eager_backend_rejects_lazy_toolkit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Per-request auth must not silently bypass the eager lifespan."""
    lazy = _lazy_toolkit(monkeypatch)
    with pytest.raises(TypeError, match="received LazyMCPTools"):
        IBMiMCPBackend(toolkit=lazy)


def test_lazy_backend_rejects_eager_toolkit(monkeypatch: pytest.MonkeyPatch) -> None:
    eager = _eager_toolkit(monkeypatch)
    with pytest.raises(TypeError, match="requires a LazyMCPTools instance"):
        IBMiMCPLazyBackend(toolkit=eager)


def test_lazy_backend_rejects_non_lazy() -> None:
    with pytest.raises(TypeError, match="requires a LazyMCPTools instance"):
        IBMiMCPLazyBackend(toolkit=object())  # type: ignore[arg-type]


def test_eager_backend_is_a_context_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    b = IBMiMCPBackend(toolkit=_eager_toolkit(monkeypatch))
    assert isinstance(b, ContextBackend)


def test_lazy_backend_is_a_context_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    b = IBMiMCPLazyBackend(toolkit=_lazy_toolkit(monkeypatch))
    assert isinstance(b, ContextBackend)


# ---------------------------------------------------------------------------
# Lifecycle delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_eager_asetup_aclose_call_toolkit_connect_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk = _eager_toolkit(monkeypatch)
    backend = IBMiMCPBackend(toolkit=tk)
    await backend.asetup()
    await backend.aclose()
    assert tk._counters == {"connect": 1, "close": 1}  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_lazy_asetup_aclose_call_toolkit_connect_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lazy backend MUST also call connect() at boot — that's how
    LazyMCPTools registers its name-only stubs before the agent runs.
    """
    tk = _lazy_toolkit(monkeypatch)
    backend = IBMiMCPLazyBackend(toolkit=tk)
    await backend.asetup()
    await backend.aclose()
    assert tk._counters == {"connect": 1, "close": 1}  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# get_tools — wrapped toolkit is the only entry
# ---------------------------------------------------------------------------


def test_eager_get_tools_returns_wrapped_toolkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk = _eager_toolkit(monkeypatch)
    backend = IBMiMCPBackend(toolkit=tk)
    assert backend.get_tools() == [tk]


def test_lazy_get_tools_returns_wrapped_toolkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk = _lazy_toolkit(monkeypatch)
    backend = IBMiMCPLazyBackend(toolkit=tk)
    assert backend.get_tools() == [tk]


# ---------------------------------------------------------------------------
# Status — mode-aware detail strings
# ---------------------------------------------------------------------------


def test_eager_status_reports_pending_then_connected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk = _eager_toolkit(monkeypatch, include=["a", "b", "c"])
    backend = IBMiMCPBackend(toolkit=tk)

    s = backend.status()
    assert s.ok is True
    assert "eager" in s.detail
    assert "3 tools" in s.detail
    assert "pending" in s.detail

    tk._initialized = True  # simulate a successful connect
    s2 = backend.status()
    assert "connected" in s2.detail


@pytest.mark.asyncio
async def test_eager_astatus_matches_status(monkeypatch: pytest.MonkeyPatch) -> None:
    tk = _eager_toolkit(monkeypatch)
    backend = IBMiMCPBackend(toolkit=tk)
    assert (await backend.astatus()).detail == backend.status().detail


def test_lazy_status_reports_lazy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    tk = _lazy_toolkit(monkeypatch, include=["x"])
    backend = IBMiMCPLazyBackend(toolkit=tk)
    s = backend.status()
    assert s.ok is True
    assert "lazy" in s.detail
    assert "1 tools" in s.detail
    assert "per-request auth" in s.detail


@pytest.mark.asyncio
async def test_lazy_astatus_matches_status(monkeypatch: pytest.MonkeyPatch) -> None:
    tk = _lazy_toolkit(monkeypatch)
    backend = IBMiMCPLazyBackend(toolkit=tk)
    assert (await backend.astatus()).detail == backend.status().detail
