"""Context-provider package — backends, registry, generic provider, factory.

Replaces ``agents.utils.context_provider`` (which is being removed). Splits
the old single-module design along Agno's published seam:

- ``backend`` — typed I/O wrappers (``IBMiMCPBackend``, ``IBMiMCPLazyBackend``)
- ``registry`` — explicit lifespan registry, no module globals
- ``provider`` — generic ``ContextProvider`` over a ``ContextBackend``
- ``factory`` — convenience constructors mirroring the v1 call-site shape
"""

from __future__ import annotations

from agents.utils.context.backend import IBMiMCPBackend, IBMiMCPLazyBackend
from agents.utils.context.factory import as_context_provider, ibmi_mcp_backend
from agents.utils.context.provider import ToolsetSubAgentProvider
from agents.utils.context.registry import ContextRegistry, context_registry

__all__ = [
    "ContextRegistry",
    "IBMiMCPBackend",
    "IBMiMCPLazyBackend",
    "ToolsetSubAgentProvider",
    "as_context_provider",
    "context_registry",
    "ibmi_mcp_backend",
]
