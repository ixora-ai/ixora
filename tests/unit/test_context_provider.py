"""Tier-1 unit tests for ``agents.utils.context_provider``.

Covers:
- Provider shape (single ``query_<id>`` tool from the wrapper)
- ``aquery`` routing through the sub-agent and returning text
- ``mcp_auth_token`` contextvar propagation (Q1 spike from
  ``.planning/research/questions.md``) — the most important test in
  this file. If it fails, multi-user Railway auth breaks silently.
- Sync ``query()`` raising NotImplementedError
- Tool-name sanitization for awkward provider IDs

No real Agno model, no real MCP, no DB. The sub-agent's ``arun`` is
monkey-patched per test so we exercise our provider plumbing without
booking Anthropic round trips.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from agno.context import Answer, ContextProvider

from agents.utils import context_provider as cp
from auth.context import mcp_auth_token


# ---------------------------------------------------------------------------
# Stub toolkit — minimal surface our provider's lifecycle proxies look at
# ---------------------------------------------------------------------------


class _StubToolkit:
    """Records what the provider calls on it.

    Only ``connect`` and ``close`` matter for ``asetup``/``aclose``.
    ``functions`` mimics the attribute name agno expects on a toolkit-like
    object so ``Agent(tools=[stub])`` accepts it without a real toolkit.
    """

    def __init__(self) -> None:
        self.connect_calls: int = 0
        self.close_calls: int = 0
        self.connect_saw_token: str | None = None
        self.functions: dict[str, Any] = {}

    async def connect(self) -> None:
        self.connect_calls += 1
        # Record the contextvar value visible at connect time. This is
        # exactly what LazyMCPTools._get_auth_headers does in production.
        self.connect_saw_token = mcp_auth_token.get(None)

    async def close(self) -> None:
        self.close_calls += 1


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_active_providers() -> None:
    """Each test starts with an empty ``_ACTIVE_PROVIDERS`` registry.

    ``as_context_provider`` appends to a process-global list; without
    this fixture tests would interfere with each other when the lifespan
    helpers are exercised.
    """
    cp._ACTIVE_PROVIDERS.clear()


# ---------------------------------------------------------------------------
# 1. Provider shape — wrapper exposes a single query_<id> tool
# ---------------------------------------------------------------------------


def test_as_context_provider_returns_provider_with_single_tool() -> None:
    provider = cp.as_context_provider(
        _StubToolkit(),
        id="ibmi-health",
        instructions="stub instructions",
    )
    assert isinstance(provider, ContextProvider)

    tools = provider.get_tools()
    assert len(tools) == 1, "provider should expose a single wrapped tool"

    tool = tools[0]
    name = getattr(tool, "name", None)
    assert name == "query_ibmi_health"


# ---------------------------------------------------------------------------
# 2. aquery routes through the sub-agent and returns its text
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_aquery_routes_through_subagent_and_returns_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``aquery`` should call ``sub_agent.arun(question)`` and unwrap
    the run output into ``Answer.text``.
    """
    captured: dict[str, Any] = {}

    class _StubRun:
        def get_content_as_string(self) -> str:
            return f"stub-answered: {captured['question']}"

    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> _StubRun:
        captured["question"] = question
        captured["kwargs"] = kwargs
        return _StubRun()

    from agno.agent import Agent

    monkeypatch.setattr(Agent, "arun", _fake_arun)

    provider = cp.as_context_provider(
        _StubToolkit(),
        id="health",
        instructions="stub",
    )

    answer = await provider.aquery("ping")
    assert isinstance(answer, Answer)
    assert answer.text is not None
    assert "ping" in answer.text
    assert captured["question"] == "ping"


# ---------------------------------------------------------------------------
# 3. Q1 SPIKE — mcp_auth_token contextvar propagates into the sub-agent's
#    tool call.
#
# This is the most important test in the file. Set the contextvar in the
# test, drive the provider's aquery, and assert the value is visible at
# the deepest reach (the toolkit's connect()). If it fails, Railway
# multi-user auth breaks silently — fix the implementation, do not skip.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_auth_token_contextvar_propagates_into_subagent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubToolkit()

    async def _fake_arun(self: Any, question: str, **kwargs: Any) -> Any:
        # Stand in for the sub-agent's run loop deciding to call an MCP
        # tool. Production-equivalent: LazyMCPTools.connect reads
        # mcp_auth_token via header_provider. Here we drive the stub's
        # connect directly so the test stays at the unit tier.
        await stub.connect()

        class _R:
            content = "ok"

            def get_content_as_string(self) -> str:
                return "ok"

        return _R()

    from agno.agent import Agent

    monkeypatch.setattr(Agent, "arun", _fake_arun)

    provider = cp.as_context_provider(
        stub,
        id="health",
        instructions="stub",
    )

    token = "test-token-xyz"
    reset = mcp_auth_token.set(token)
    try:
        await provider.aquery("ping")
    finally:
        mcp_auth_token.reset(reset)

    assert stub.connect_saw_token == token, (
        "mcp_auth_token contextvar did not propagate from aquery into the "
        "sub-agent's tool call. Multi-user Railway auth depends on this. "
        "Fix the provider implementation (likely an explicit copy_context() "
        "wrap or pass-through via _run_kwargs_for_sub_agent.metadata)."
    )


# ---------------------------------------------------------------------------
# 4. Sync query() is not supported
# ---------------------------------------------------------------------------


def test_query_raises_not_implemented() -> None:
    provider = cp.as_context_provider(
        _StubToolkit(),
        id="health",
        instructions="stub",
    )
    with pytest.raises(NotImplementedError):
        provider.query("anything")


# ---------------------------------------------------------------------------
# 5. ID sanitization for the wrapper tool name
# ---------------------------------------------------------------------------


def test_invalid_id_sanitization() -> None:
    """Provider IDs with spaces/punctuation must yield a valid tool
    identifier. Agno's ``_sanitize_id`` collapses non-alphanumerics into
    underscores and lowercases the result.
    """
    provider = cp.as_context_provider(
        _StubToolkit(),
        id="ibmi health!",
        instructions="stub",
    )
    tool = provider.get_tools()[0]
    name = getattr(tool, "name", None)
    assert name is not None
    # Must be a legal Python identifier (no leading digits, no punctuation).
    assert re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name) is not None
    assert name == "query_ibmi_health"


# ---------------------------------------------------------------------------
# Bonus — asetup/aclose proxy through to wrapped toolkits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_asetup_aclose_proxy_to_toolkits() -> None:
    stub = _StubToolkit()
    provider = cp.as_context_provider(
        stub,
        id="health",
        instructions="stub",
    )
    await provider.asetup()
    await provider.aclose()
    assert stub.connect_calls == 1
    assert stub.close_calls == 1


# ---------------------------------------------------------------------------
# Bonus — status / astatus report the wrapped toolkit count
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_status_and_astatus_report_toolkit_count() -> None:
    provider = cp.as_context_provider(
        [_StubToolkit(), _StubToolkit()],
        id="multi",
        instructions="stub",
    )
    sync = provider.status()
    assert sync.ok is True
    assert "2" in sync.detail

    asyncs = await provider.astatus()
    assert asyncs.ok is True
    assert "2" in asyncs.detail


# ---------------------------------------------------------------------------
# Bonus — toolkits without connect/close are skipped silently
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifecycle_skips_toolkits_without_connect_or_close() -> None:
    """Plain callables / Function-style tools have no connect/close.
    The provider must skip them quietly (no ``getattr`` AttributeError).
    """

    def _plain_callable() -> None:  # pragma: no cover - never invoked
        return None

    provider = cp.as_context_provider(
        _plain_callable,
        id="plain",
        instructions="stub",
    )
    await provider.asetup()
    await provider.aclose()


# ---------------------------------------------------------------------------
# Bonus — toolkit connect/close errors are swallowed and logged
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifecycle_swallows_toolkit_errors() -> None:
    """One bad toolkit must not block the rest. Provider logs and
    moves on — verified by ``asetup``/``aclose`` returning normally.
    """

    class _BoomToolkit:
        async def connect(self) -> None:
            raise RuntimeError("boom-connect")

        async def close(self) -> None:
            raise RuntimeError("boom-close")

    boom = _BoomToolkit()
    good = _StubToolkit()
    provider = cp.as_context_provider(
        [boom, good],
        id="boom",
        instructions="stub",
    )
    await provider.asetup()
    await provider.aclose()
    # The good toolkit was still touched even though the boom one raised.
    assert good.connect_calls == 1
    assert good.close_calls == 1


# ---------------------------------------------------------------------------
# Bonus — active_providers() returns a snapshot of the registry
# ---------------------------------------------------------------------------


def test_active_providers_returns_snapshot() -> None:
    assert cp.active_providers() == []
    p = cp.as_context_provider(
        _StubToolkit(), id="one", instructions="stub"
    )
    snap = cp.active_providers()
    assert snap == [p]
    # Snapshot — mutating it must not affect the registry.
    snap.clear()
    assert cp.active_providers() == [p]
