"""Typed ``ContextBackend`` wrappers for the IBM i MCP server.

The backend owns the I/O — it knows what kind of toolkit it holds, how
to bring it up, and how to tear it down. The provider above only knows
``ContextBackend``.

Two flavors that map 1:1 onto how ``ixora_tools()`` builds its toolkit:

- ``IBMiMCPBackend`` wraps an eager ``MCPTools`` opened once at lifespan
  boot. Used when ``MCP_AUTH_MODE != "ibmi"`` (Docker / single-tenant).
- ``IBMiMCPLazyBackend`` wraps a ``LazyMCPTools`` whose real session
  opens per-request from the ``mcp_auth_token`` contextvar. Used in
  Railway multi-tenant mode.

Both delegate ``asetup``/``aclose`` to the toolkit's public ``connect``
/ ``close`` methods. The split exists so the type system documents
which variant a backend was built for, and so a future divergence
(eager pre-warm, lazy retry) has a place to land.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agno.context import ContextBackend, Status
from agno.tools.mcp import MCPTools

from agents.utils.lazy_mcp import LazyMCPTools

if TYPE_CHECKING:
    pass


class _IBMiMCPBackendBase(ContextBackend):
    """Shared implementation: wrap an MCPTools-derived toolkit and
    delegate connect/close to it.

    Subclasses set the precise type they accept and shape the status
    string. Lifecycle is identical because the toolkit itself decides
    what its ``connect()`` does (real session vs. stub registration).
    """

    toolkit: MCPTools

    async def asetup(self) -> None:
        await self.toolkit.connect()

    async def aclose(self) -> None:
        await self.toolkit.close()

    def get_tools(self) -> list:
        return [self.toolkit]


class IBMiMCPBackend(_IBMiMCPBackendBase):
    """Eager backend — wraps an ``MCPTools`` that opens once at boot.

    Rejects ``LazyMCPTools`` at construction so per-request auth never
    silently bypasses the eager lifespan path.
    """

    def __init__(self, toolkit: MCPTools) -> None:
        if not isinstance(toolkit, MCPTools):
            raise TypeError(
                f"IBMiMCPBackend requires an MCPTools instance, got {type(toolkit).__name__}"
            )
        if isinstance(toolkit, LazyMCPTools):
            raise TypeError(
                "IBMiMCPBackend received LazyMCPTools — use IBMiMCPLazyBackend "
                "for per-request auth (multi-tenant Railway mode)"
            )
        self.toolkit = toolkit

    def status(self) -> Status:
        n = len(self.toolkit.include_tools or [])
        connected = self.toolkit.initialized
        return Status(
            ok=True,
            detail=f"ibmi-mcp eager ({n} tools, "
            f"{'connected' if connected else 'pending'})",
        )

    async def astatus(self) -> Status:
        return self.status()


class IBMiMCPLazyBackend(_IBMiMCPBackendBase):
    """Per-request backend — wraps a ``LazyMCPTools`` that registers
    name-only stubs at boot and opens its real session on each request
    from the ``mcp_auth_token`` contextvar.
    """

    def __init__(self, toolkit: LazyMCPTools) -> None:
        if not isinstance(toolkit, LazyMCPTools):
            raise TypeError(
                f"IBMiMCPLazyBackend requires a LazyMCPTools instance, "
                f"got {type(toolkit).__name__}"
            )
        self.toolkit = toolkit

    def status(self) -> Status:
        n = len(self.toolkit.include_tools or [])
        return Status(
            ok=True,
            detail=f"ibmi-mcp lazy ({n} tools, awaits per-request auth)",
        )

    async def astatus(self) -> Status:
        return self.status()
