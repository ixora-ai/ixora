"""Tier-1 unit tests for ``agents.utils.context.factory``.

Covers:
- ``ibmi_mcp_backend`` picks the right variant from runtime type
- ``ibmi_mcp_backend`` rejects foreign types
- ``as_context_provider`` accepts a toolkit and builds the backend
- ``as_context_provider`` accepts an already-built backend and reuses it
- ``as_context_provider`` registers on the default registry by default
- ``as_context_provider`` registers on a passed-in registry when given
- ``as_context_provider`` rejects foreign first-positional types
"""

from __future__ import annotations

import pytest
from agno.context import ContextBackend, Status
from agno.tools.mcp import MCPTools

from agents.utils.context import (
    ContextRegistry,
    IBMiMCPBackend,
    IBMiMCPLazyBackend,
    ToolsetSubAgentProvider,
    context_registry,
)
from agents.utils.context.factory import as_context_provider, ibmi_mcp_backend
from agents.utils.lazy_mcp import LazyMCPTools


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _eager_toolkit() -> MCPTools:
    return MCPTools(
        transport="streamable-http",
        url="http://test:3010/mcp",
        include_tools=["t1"],
    )


def _lazy_toolkit() -> LazyMCPTools:
    return LazyMCPTools(
        transport="streamable-http",
        url="http://test:3010/mcp",
        include_tools=["t1"],
    )


class _OtherBackend(ContextBackend):
    async def asetup(self) -> None: ...
    async def aclose(self) -> None: ...

    def get_tools(self) -> list:
        return []

    def status(self) -> Status:
        return Status(ok=True, detail="other")

    async def astatus(self) -> Status:
        return self.status()


@pytest.fixture(autouse=True)
def _reset_default_registry() -> None:
    """Each test starts with the default registry empty."""
    context_registry._backends.clear()


# ---------------------------------------------------------------------------
# ibmi_mcp_backend — variant selection
# ---------------------------------------------------------------------------


def test_ibmi_mcp_backend_picks_eager_for_plain_mcptools() -> None:
    backend = ibmi_mcp_backend(_eager_toolkit())
    assert isinstance(backend, IBMiMCPBackend)


def test_ibmi_mcp_backend_picks_lazy_for_lazy_mcptools() -> None:
    backend = ibmi_mcp_backend(_lazy_toolkit())
    assert isinstance(backend, IBMiMCPLazyBackend)


def test_ibmi_mcp_backend_rejects_foreign_type() -> None:
    with pytest.raises(TypeError, match="requires an MCPTools instance"):
        ibmi_mcp_backend(toolkit=object())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# as_context_provider — accepts toolkit or backend
# ---------------------------------------------------------------------------


def test_as_context_provider_with_toolkit_builds_backend() -> None:
    tk = _eager_toolkit()
    provider = as_context_provider(tk, id="health", instructions="stub")
    assert isinstance(provider, ToolsetSubAgentProvider)
    assert isinstance(provider.backend, IBMiMCPBackend)
    assert provider.backend.toolkit is tk


def test_as_context_provider_with_lazy_toolkit_builds_lazy_backend() -> None:
    tk = _lazy_toolkit()
    provider = as_context_provider(tk, id="health", instructions="stub")
    assert isinstance(provider.backend, IBMiMCPLazyBackend)


def test_as_context_provider_with_backend_reuses_it() -> None:
    backend = _OtherBackend()
    provider = as_context_provider(backend, id="x", instructions="stub")
    assert provider.backend is backend


def test_as_context_provider_rejects_foreign_first_positional() -> None:
    with pytest.raises(TypeError, match="requires an MCPTools or ContextBackend"):
        as_context_provider("not a toolkit", id="x", instructions="stub")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Registry plumbing
# ---------------------------------------------------------------------------


def test_as_context_provider_registers_on_default_registry() -> None:
    assert context_registry.backends() == []
    provider = as_context_provider(
        _eager_toolkit(), id="x", instructions="stub"
    )
    assert context_registry.backends() == [provider.backend]


def test_as_context_provider_registers_on_passed_registry_only() -> None:
    fresh = ContextRegistry()
    provider = as_context_provider(
        _eager_toolkit(), id="x", instructions="stub", registry=fresh
    )
    assert fresh.backends() == [provider.backend]
    # Default is untouched when a registry is provided explicitly.
    assert context_registry.backends() == []


def test_as_context_provider_passes_through_id_instructions_model_name() -> None:
    provider = as_context_provider(
        _eager_toolkit(),
        id="ibmi-health",
        instructions="domain prompt",
        model=None,
        name="Health Specialist",
    )
    assert provider.id == "ibmi-health"
    assert provider.name == "Health Specialist"
    assert provider.instructions_text == "domain prompt"
    # The wrapper tool name is derived from id.
    assert getattr(provider.get_tools()[0], "name", None) == "query_ibmi_health"
