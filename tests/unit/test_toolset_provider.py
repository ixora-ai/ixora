"""Tier-1 unit tests for ``agents.utils.context.provider``.

Covers:
- Provider exposes a single ``query_<id>`` tool from agno's wrapper
- ``aquery`` routes through the sub-agent and returns its text
- ``mcp_auth_token`` contextvar propagates from ``aquery`` into the
  sub-agent's tool call (Q1 invariant — Railway multi-user auth depends
  on this)
- Sync ``query()`` raises NotImplementedError
- ID sanitization for awkward provider IDs
- ``asetup``/``aclose``/``status``/``astatus`` delegate to the backend
- Sub-agent is built lazily on first ``aquery``

No real Agno model, no real MCP, no DB. ``Agent.arun`` is monkeypatched
per test.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from agno.agent import Agent
from agno.context import Answer, ContextBackend, ContextProvider, Status

from agents.utils.context.provider import ToolsetSubAgentProvider
from auth.context import mcp_auth_token


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


class _StubToolkit:
    """Minimal toolkit-like object accepted by Agent(tools=[...])."""

    def __init__(self) -> None:
        self.connect_calls: int = 0
        self.close_calls: int = 0
        self.connect_saw_token: str | None = None
        self.functions: dict[str, Any] = {}

    async def connect(self) -> None:
        self.connect_calls += 1
        self.connect_saw_token = mcp_auth_token.get(None)

    async def close(self) -> None:
        self.close_calls += 1


class _StubBackend(ContextBackend):
    """Backend that holds one ``_StubToolkit`` and counts lifecycle calls."""

    def __init__(self, toolkit: _StubToolkit | None = None) -> None:
        self.toolkit = toolkit or _StubToolkit()
        self.asetup_calls = 0
        self.aclose_calls = 0
        self.status_detail = "stub-backend (1 toolkit)"

    async def asetup(self) -> None:
        self.asetup_calls += 1
        await self.toolkit.connect()

    async def aclose(self) -> None:
        self.aclose_calls += 1
        await self.toolkit.close()

    def get_tools(self) -> list:
        return [self.toolkit]

    def status(self) -> Status:
        return Status(ok=True, detail=self.status_detail)

    async def astatus(self) -> Status:
        return self.status()


# ---------------------------------------------------------------------------
# Provider shape
# ---------------------------------------------------------------------------


def test_provider_exposes_single_query_tool() -> None:
    provider = ToolsetSubAgentProvider(
        id="ibmi-health",
        backend=_StubBackend(),
        instructions="stub",
    )
    assert isinstance(provider, ContextProvider)

    tools = provider.get_tools()
    assert len(tools) == 1
    assert getattr(tools[0], "name", None) == "query_ibmi_health"


def test_invalid_id_sanitization() -> None:
    provider = ToolsetSubAgentProvider(
        id="ibmi health!",
        backend=_StubBackend(),
        instructions="stub",
    )
    name = getattr(provider.get_tools()[0], "name", None)
    assert name is not None
    assert re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name) is not None
    assert name == "query_ibmi_health"


def test_query_raises_not_implemented() -> None:
    provider = ToolsetSubAgentProvider(
        id="x",
        backend=_StubBackend(),
        instructions="stub",
    )
    with pytest.raises(NotImplementedError):
        provider.query("anything")


# ---------------------------------------------------------------------------
# aquery routing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_aquery_routes_through_subagent_and_returns_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _StubRun:
        def get_content_as_string(self) -> str:
            return f"stub-answered: {captured['question']}"

    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> _StubRun:
        captured["question"] = question
        captured["kwargs"] = kwargs
        return _StubRun()

    monkeypatch.setattr(Agent, "arun", _fake_arun)

    provider = ToolsetSubAgentProvider(
        id="health", backend=_StubBackend(), instructions="stub"
    )
    answer = await provider.aquery("ping")
    assert isinstance(answer, Answer)
    assert answer.text is not None
    assert "ping" in answer.text
    assert captured["question"] == "ping"


@pytest.mark.asyncio
async def test_aquery_returns_none_text_when_run_has_no_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EmptyRun:
        content = None

    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> _EmptyRun:
        return _EmptyRun()

    monkeypatch.setattr(Agent, "arun", _fake_arun)
    provider = ToolsetSubAgentProvider(
        id="health", backend=_StubBackend(), instructions="stub"
    )
    answer = await provider.aquery("ping")
    assert answer.text is None


# ---------------------------------------------------------------------------
# Q1 spike — contextvar propagation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_auth_token_contextvar_propagates_into_subagent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Set ``mcp_auth_token`` before ``aquery`` and assert it is visible
    inside the sub-agent's tool call. Multi-user Railway auth depends on
    this — same task, default ``await`` propagation, no explicit
    ``copy_context()`` needed.
    """
    stub = _StubToolkit()

    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> Any:
        # Production-equivalent: the sub-agent decides to call an MCP
        # tool, which triggers LazyMCPTools.connect → header_provider →
        # mcp_auth_token.get(). Here we drive the stub's connect directly
        # to keep the test at the unit tier.
        await stub.connect()

        class _R:
            content = "ok"

            def get_content_as_string(self) -> str:
                return "ok"

        return _R()

    monkeypatch.setattr(Agent, "arun", _fake_arun)

    provider = ToolsetSubAgentProvider(
        id="health", backend=_StubBackend(toolkit=stub), instructions="stub"
    )

    token = "test-token-xyz"
    reset = mcp_auth_token.set(token)
    try:
        await provider.aquery("ping")
    finally:
        mcp_auth_token.reset(reset)

    assert stub.connect_saw_token == token, (
        "mcp_auth_token did not propagate from aquery into the sub-agent's "
        "tool call. Multi-user Railway auth depends on this."
    )


# ---------------------------------------------------------------------------
# Lifecycle delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_asetup_aclose_delegate_to_backend() -> None:
    backend = _StubBackend()
    provider = ToolsetSubAgentProvider(
        id="x", backend=backend, instructions="stub"
    )
    await provider.asetup()
    await provider.aclose()
    assert backend.asetup_calls == 1
    assert backend.aclose_calls == 1
    # And the call landed on the toolkit through the backend.
    assert backend.toolkit.connect_calls == 1
    assert backend.toolkit.close_calls == 1


def test_status_delegates_to_backend() -> None:
    backend = _StubBackend()
    backend.status_detail = "custom-status-string"
    provider = ToolsetSubAgentProvider(
        id="x", backend=backend, instructions="stub"
    )
    s = provider.status()
    assert s.ok is True
    assert s.detail == "custom-status-string"


@pytest.mark.asyncio
async def test_astatus_delegates_to_backend() -> None:
    backend = _StubBackend()
    backend.status_detail = "async-status-string"
    provider = ToolsetSubAgentProvider(
        id="x", backend=backend, instructions="stub"
    )
    s = await provider.astatus()
    assert s.ok is True
    assert s.detail == "async-status-string"


# ---------------------------------------------------------------------------
# Lazy sub-agent build
# ---------------------------------------------------------------------------


def test_subagent_is_not_built_at_construction() -> None:
    provider = ToolsetSubAgentProvider(
        id="x", backend=_StubBackend(), instructions="stub"
    )
    assert provider._agent is None


@pytest.mark.asyncio
async def test_subagent_is_built_on_first_aquery_and_reused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> Any:
        class _R:
            def get_content_as_string(self) -> str:
                return "ok"

        return _R()

    monkeypatch.setattr(Agent, "arun", _fake_arun)
    provider = ToolsetSubAgentProvider(
        id="x", backend=_StubBackend(), instructions="stub"
    )
    await provider.aquery("a")
    first = provider._agent
    assert first is not None
    await provider.aquery("b")
    assert provider._agent is first
