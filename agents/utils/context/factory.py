"""Factory entry points — mirror the v1 call-site shape.

``as_context_provider`` keeps the same first-positional shape the old
``agents.utils.context_provider.as_context_provider`` had — a toolkit
in, a provider out — so consumers only need to swap their import line.
Internally it now builds the right ``ContextBackend``, registers it on
a ``ContextRegistry`` (the process default unless one is passed in),
and wraps everything in a ``ToolsetSubAgentProvider``.

``ibmi_mcp_backend`` picks the eager or lazy backend based on the
toolkit's runtime type — ``LazyMCPTools`` → ``IBMiMCPLazyBackend``,
plain ``MCPTools`` → ``IBMiMCPBackend``. This mirrors the
``MCP_AUTH_MODE`` decision made in ``ixora_tools()``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agno.context import ContextBackend
from agno.tools.mcp import MCPTools

from agents.utils.context.backend import IBMiMCPBackend, IBMiMCPLazyBackend
from agents.utils.context.provider import ToolsetSubAgentProvider
from agents.utils.context.registry import ContextRegistry, context_registry
from agents.utils.lazy_mcp import LazyMCPTools

if TYPE_CHECKING:
    from agno.models.base import Model


def ibmi_mcp_backend(toolkit: MCPTools) -> ContextBackend:
    """Wrap an already-built MCP toolkit in the right backend variant.

    The variant is chosen from the toolkit's runtime type so callers
    don't repeat the env-var logic that ``ixora_tools()`` already
    encapsulates.
    """
    if isinstance(toolkit, LazyMCPTools):
        return IBMiMCPLazyBackend(toolkit=toolkit)
    if isinstance(toolkit, MCPTools):
        return IBMiMCPBackend(toolkit=toolkit)
    raise TypeError(
        f"ibmi_mcp_backend requires an MCPTools instance, got {type(toolkit).__name__}"
    )


def as_context_provider(
    toolkit_or_backend: MCPTools | ContextBackend,
    *,
    id: str,
    instructions: str,
    model: Model | None = None,
    name: str | None = None,
    registry: ContextRegistry | None = None,
) -> ToolsetSubAgentProvider:
    """Build a sub-agent-wrapped context provider over an MCP toolkit.

    Args:
        toolkit_or_backend: Either an ``MCPTools``/``LazyMCPTools``
            instance (as returned by ``ixora_tools()``) or an
            already-built ``ContextBackend``. The toolkit form is the
            one the v1 API exposed and is what ``system_health.py``
            uses; the backend form is for tests and future callers
            that build their own.
        id: Provider identifier — drives the wrapper tool name
            (``query_<id>``, sanitized) and the sub-agent's id.
        instructions: System prompt for the sub-agent. Domain
            workflow / SQL policy lives here.
        model: Optional model for the sub-agent. When ``None`` the
            sub-agent inherits agno's default; callers should pass an
            explicit model so the choice is visible at the agent
            definition site.
        name: Optional display name. Defaults to ``id``.
        registry: ``ContextRegistry`` to register the backend on.
            Defaults to the process-wide ``context_registry``. Tests
            can pass a fresh instance to isolate themselves.

    Returns:
        A ``ToolsetSubAgentProvider`` with the backend already
        registered for lifespan management.
    """
    if isinstance(toolkit_or_backend, ContextBackend):
        backend = toolkit_or_backend
    elif isinstance(toolkit_or_backend, MCPTools):
        backend = ibmi_mcp_backend(toolkit_or_backend)
    else:
        raise TypeError(
            f"as_context_provider requires an MCPTools or ContextBackend, "
            f"got {type(toolkit_or_backend).__name__}"
        )

    target = registry if registry is not None else context_registry
    target.register(backend)

    return ToolsetSubAgentProvider(
        id=id,
        backend=backend,
        instructions=instructions,
        model=model,
        name=name,
    )
