"""Web context provider — Parallel.ai MCP wrapped in a sub-agent.

Replaces the old ``exa_tools()`` helper. Where Exa exposed flat
``web_search_exa`` / ``crawling_exa`` tools that the calling agent had
to orchestrate itself (and whose verbose responses landed in the main
agent's context window), this module wraps Agno's
``ParallelMCPBackend`` in a ``WebContextProvider`` whose sub-agent
synthesizes a cited answer.

The provider is built once per process (singleton) and the underlying
backend is registered on ``agents.utils.context.context_registry`` —
the existing FastAPI lifespan in ``app/factory.py`` drives ``asetup``
and ``aclose`` for us.

Sub-agent model resolution: ``IXORA_CONTEXT_PROVIDER_MODEL`` if set,
otherwise the calling agent's model (passed via ``agent_model_id``).
Falls back to the platform default model when no caller-supplied id is given;
the provider then follows a change of the default
(:func:`follow_default_model`).

Public surface:

* ``web_context_provider()`` — the lazy singleton ``WebContextProvider``
* ``web_tools()`` — drop-in for the old ``exa_tools()`` call site shape;
  returns the provider's agent-facing tool list (one ``query_web`` tool
  in default mode)
* ``web_instructions()`` — provider-supplied instruction snippet for
  composition into ``build_instructions(...)``

Auth: keyless by default; ``PARALLEL_API_KEY`` (if set) is picked up by
``ParallelMCPBackend`` itself and used for Bearer auth at the
``search.parallel.ai/mcp`` endpoint.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agno.context.web import ParallelMCPBackend, WebContextProvider

from agents.base import get_model, on_default
from agents.config import resolve_context_provider_model_id
from agents.utils.context import context_registry

_PROVIDER: WebContextProvider | None = None


def web_context_provider(*, agent_model_id: str | None = None) -> WebContextProvider:
    """Return the process-wide ``WebContextProvider``.

    Lazy-built on first call. The backend is registered on the default
    ``context_registry`` so the FastAPI lifespan picks it up — no
    per-call wiring required.

    The sub-agent's model is resolved via
    ``resolve_context_provider_model_id`` — env var if set, otherwise
    ``agent_model_id`` (the calling agent's model), else the platform default.

    Note: this is a process-wide singleton — the first caller's
    ``agent_model_id`` pins the sub-agent's model for the whole process.
    Set ``IXORA_CONTEXT_PROVIDER_MODEL`` to make the choice deterministic.
    """
    global _PROVIDER
    if _PROVIDER is None:
        backend = ParallelMCPBackend()
        context_registry.register(backend)
        model_id = resolve_context_provider_model_id(agent_model_id)
        _PROVIDER = WebContextProvider(
            backend=backend,
            id="web",
            name="Web",
            model=get_model(model_id=model_id),
        )
    return _PROVIDER


def web_tools(*, agent_model_id: str | None = None) -> list[Any]:
    """Return the provider's agent-facing tool list.

    Drop-in shape for the old ``exa_tools()`` helper: callers pass
    ``*web_tools()`` into ``collect_tools(...)``. In default mode this
    is a single ``query_web(question)`` tool routed through a
    synthesizing sub-agent.
    """
    return web_context_provider(agent_model_id=agent_model_id).get_tools()


def web_instructions() -> str:
    """Return the provider's instruction snippet for ``build_instructions``."""
    return web_context_provider().instructions()


def follow_default_model(build: Callable[[], Any]) -> None:
    """Give the provider ``build()`` when its model is the platform default.

    The sub-agent is dropped, so the next query builds it on the new model; a
    query in flight keeps the sub-agent it started with.
    """
    provider = _PROVIDER
    if provider is None or not on_default(provider.model):
        return
    provider.model = build()
    provider._agent = None


def _reset_for_tests() -> None:
    """Test-only helper — drop the singleton so each test starts clean."""
    global _PROVIDER
    _PROVIDER = None
