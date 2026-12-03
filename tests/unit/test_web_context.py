"""Tier-1 unit tests for ``agents.utils.web_context``.

Covers:
- ``web_context_provider`` returns a process-wide singleton
- The underlying backend is registered on ``context_registry`` exactly once
- ``web_tools`` returns a non-empty tool list (default ``query_web`` mode)
- ``web_instructions`` returns a non-empty string
- The sub-agent model is the platform default when no caller model is given,
  and follows a change of the default; an explicit ``agent_model_id`` is
  honored when no env override is set, and does not follow
- ``_reset_for_tests`` clears the singleton so the next call rebuilds
"""

from __future__ import annotations

import pytest
from agno.context.web import ParallelMCPBackend, WebContextProvider

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.utils import web_context
from agents.utils.context import context_registry


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    """Each test starts with no singleton and an empty default registry."""
    web_context._reset_for_tests()
    context_registry._backends.clear()


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------


def test_web_context_provider_returns_singleton() -> None:
    first = web_context.web_context_provider()
    second = web_context.web_context_provider()
    assert first is second


def test_web_context_provider_is_a_web_context_provider() -> None:
    provider = web_context.web_context_provider()
    assert isinstance(provider, WebContextProvider)


def test_web_context_provider_uses_parallel_mcp_backend() -> None:
    provider = web_context.web_context_provider()
    assert isinstance(provider.backend, ParallelMCPBackend)


# ---------------------------------------------------------------------------
# Registry plumbing
# ---------------------------------------------------------------------------


def test_backend_registered_on_default_registry_once() -> None:
    assert context_registry.backends() == []
    provider = web_context.web_context_provider()
    # Second call must NOT re-register.
    web_context.web_context_provider()
    assert context_registry.backends() == [provider.backend]


# ---------------------------------------------------------------------------
# Public surface — web_tools / web_instructions
# ---------------------------------------------------------------------------


def test_web_tools_returns_non_empty_list() -> None:
    tools = web_context.web_tools()
    assert isinstance(tools, list)
    assert len(tools) >= 1


def test_web_instructions_returns_non_empty_string() -> None:
    text = web_context.web_instructions()
    assert isinstance(text, str)
    assert text.strip()
    # The default-mode instructions reference the wrapper tool name.
    assert "query_web" in text


# ---------------------------------------------------------------------------
# Model wiring — sub-agent inherits the caller's model
# ---------------------------------------------------------------------------


def test_sub_agent_model_inherits_caller_default() -> None:
    """With no env override and no caller-supplied model_id, the sub-agent
    runs on the platform default (``DEFAULT_MODEL_ID`` when none is stored)."""
    provider = web_context.web_context_provider()
    assert provider.model is not None
    expected_id = DEFAULT_MODEL_ID.split(":", 1)[-1]
    assert getattr(provider.model, "id", None) == expected_id


def test_sub_agent_model_honors_explicit_agent_model_id() -> None:
    """When the caller passes ``agent_model_id``, the sub-agent uses it
    (assuming ``IXORA_CONTEXT_PROVIDER_MODEL`` isn't set)."""
    provider = web_context.web_context_provider(
        agent_model_id="anthropic:claude-haiku-4-5"
    )
    assert provider.model is not None
    assert getattr(provider.model, "id", None) == "claude-haiku-4-5"


def test_a_provider_on_the_default_follows_a_change() -> None:
    provider = web_context.web_context_provider()
    sub_agent = provider._ensure_agent()

    web_context.follow_default_model(lambda: get_model("anthropic:claude-haiku-4-5"))

    assert provider.model.id == "claude-haiku-4-5"
    assert provider._ensure_agent() is not sub_agent  # rebuilt on the new model


def test_a_provider_on_an_explicit_model_keeps_it() -> None:
    provider = web_context.web_context_provider(
        agent_model_id="anthropic:claude-haiku-4-5"
    )

    web_context.follow_default_model(lambda: get_model("anthropic:claude-x"))

    assert provider.model.id == "claude-haiku-4-5"


# ---------------------------------------------------------------------------
# Reset hook
# ---------------------------------------------------------------------------


def test_reset_for_tests_clears_singleton() -> None:
    first = web_context.web_context_provider()
    web_context._reset_for_tests()
    second = web_context.web_context_provider()
    assert first is not second
