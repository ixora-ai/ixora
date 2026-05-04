"""IxoraToolsetProvider — wrap one or more toolkits behind a sub-agent.

Generic ``ContextProvider`` subclass that takes already-built toolkits
(``MCPTools``/``LazyMCPTools``/``Toolkit``/callables) and exposes them
as a single ``query_<id>(question)`` tool routed through an internal
sub-agent. The calling agent sees one tool instead of N flat schemas.

Why this exists separately from ``agno.context.MCPContextProvider``:
that class connects to **one MCP server itself**. Ixora has one MCP
server with N filtered toolsets, and ``agents.utils.toolsets.mcp_tools``
already builds the right ``MCPTools``/``LazyMCPTools`` instance with
``include_tools=[...]``. So we subclass ``ContextProvider`` directly
and reuse the toolkit instance produced by ``mcp_tools``.

Lifecycle:
- ``asetup()`` proxies to ``connect()`` on each wrapped toolkit. For
  ``MCPTools`` (local mode) this opens the MCP session at app boot;
  for ``LazyMCPTools`` (Railway mode) it's a no-op until per-request
  auth headers arrive.
- ``aclose()`` proxies to ``close()``.
- The FastAPI lifespan owns these calls (see ``app/factory.py``) so
  the MCP SDK's anyio cancel scopes exit on the task that entered them.

Module-level ``_ACTIVE_PROVIDERS`` registry is populated by
``as_context_provider`` so the lifespan layer can iterate without
walking every agent's tools list.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from agno.agent import Agent
from agno.context import Answer, ContextMode, ContextProvider, Status
from agno.run import RunContext

if TYPE_CHECKING:
    from agno.models.base import Model

logger = logging.getLogger(__name__)


# Toolkits the provider can wrap. Matches what agno's Agent accepts in
# ``tools=[...]`` plus our ``LazyMCPTools`` subclass.
ToolType = Any


# Process-global registry of providers built via ``as_context_provider``.
# The FastAPI lifespan walks this list at startup/shutdown to call
# ``asetup``/``aclose`` on each one. Process-global is fine for the
# pilot — a single AgentOS process owns all agents.
_ACTIVE_PROVIDERS: list[IxoraToolsetProvider] = []


class IxoraToolsetProvider(ContextProvider):
    """Wrap a list of already-built toolkits behind a sub-agent.

    The sub-agent owns the toolkits and the domain workflow prompt;
    the calling agent only sees ``query_<id>(question)``.
    """

    def __init__(
        self,
        *,
        id: str,
        instructions: str,
        tools: list[ToolType],
        model: Model | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(
            id=id,
            name=name or id,
            mode=ContextMode.default,
            model=model,
        )
        self.instructions_text = instructions
        self.toolkits: list[ToolType] = list(tools)
        self._agent: Agent | None = None

    # ------------------------------------------------------------------
    # ContextProvider abstract methods
    # ------------------------------------------------------------------

    def query(
        self, question: str, *, run_context: RunContext | None = None
    ) -> Answer:
        raise NotImplementedError(
            f"{type(self).__name__} does not support sync query(); use aquery() "
            "(sub-agent runs and MCP sessions are async-only)."
        )

    async def aquery(
        self, question: str, *, run_context: RunContext | None = None
    ) -> Answer:
        agent = self._aensure_agent()
        kwargs = self._run_kwargs_for_sub_agent(run_context)
        run = await agent.arun(question, **kwargs)
        text = (
            run.get_content_as_string()
            if hasattr(run, "get_content_as_string")
            else str(getattr(run, "content", None))
        )
        return Answer(text=text or None)

    def status(self) -> Status:
        return Status(
            ok=True, detail=f"{len(self.toolkits)} toolkit(s) wrapped"
        )

    async def astatus(self) -> Status:
        return self.status()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def asetup(self) -> None:
        """Connect each wrapped toolkit that has an async ``connect``.

        Idempotent. Errors on individual toolkits are logged but do
        not raise — one stuck toolkit must not prevent others from
        starting.
        """
        for tk in self.toolkits:
            connect = getattr(tk, "connect", None)
            if connect is None:
                continue
            try:
                await connect()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "IxoraToolsetProvider[%s]: toolkit %s connect() raised "
                    "%s: %s — provider will retry on first call",
                    self.id,
                    type(tk).__name__,
                    type(exc).__name__,
                    exc,
                )

    async def aclose(self) -> None:
        """Close each wrapped toolkit that has an async ``close``.

        Always safe to call. Errors are logged and swallowed so one
        stuck close does not block the rest.
        """
        for tk in self.toolkits:
            close = getattr(tk, "close", None)
            if close is None:
                continue
            try:
                await close()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "IxoraToolsetProvider[%s]: toolkit %s close() raised "
                    "%s: %s",
                    self.id,
                    type(tk).__name__,
                    type(exc).__name__,
                    exc,
                )

    # ------------------------------------------------------------------
    # Sub-agent
    # ------------------------------------------------------------------

    def _aensure_agent(self) -> Agent:
        """Lazily build the sub-agent on first ``aquery`` call.

        Built lazily (not in ``__init__``) so that:
        - The model is only resolved when actually needed (some tests
          construct providers without hitting model providers).
        - ``LazyMCPTools.connect()`` runs first when the lifespan
          calls ``asetup``, so the sub-agent's tools list reflects
          the registered tool stubs.
        """
        if self._agent is None:
            self._agent = Agent(
                id=f"{self.id}-sub",
                name=self.name,
                model=self.model,
                instructions=self.instructions_text,
                tools=self.toolkits,
                markdown=True,
            )
        return self._agent


def as_context_provider(
    tools: ToolType | list[ToolType],
    *,
    id: str,
    instructions: str,
    model: Model | None = None,
    name: str | None = None,
) -> IxoraToolsetProvider:
    """Wrap one or more toolkits behind a single ``query_<id>(question)`` tool.

    Args:
        tools: A toolkit instance (``MCPTools``, ``LazyMCPTools``,
            ``Toolkit``, callable) or a list of such instances. They
            become the sub-agent's ``tools=``; the calling agent only
            sees the wrapper.
        id: Provider identifier. Used to derive the wrapper tool name
            (``query_<id>``, sanitized) and the sub-agent's id.
        instructions: System prompt for the sub-agent. This is where
            the wrapped agent's domain rules / SQL policy / workflow
            content lives.
        model: Optional model for the sub-agent. When ``None`` the
            sub-agent inherits agno's default — typically Haiku for
            cost — but callers should pass an explicit model so the
            choice is visible at the agent definition site.
        name: Optional display name. Defaults to ``id``.

    Side effect: appends the new provider to the module-level
    ``_ACTIVE_PROVIDERS`` registry so ``app/factory.py`` can wire
    ``asetup``/``aclose`` into the FastAPI lifespan.
    """
    toolkits = list(tools) if isinstance(tools, list) else [tools]
    provider = IxoraToolsetProvider(
        id=id,
        instructions=instructions,
        tools=toolkits,
        model=model,
        name=name,
    )
    _ACTIVE_PROVIDERS.append(provider)
    return provider


def active_providers() -> list[IxoraToolsetProvider]:
    """Snapshot of providers that should be brought up by the lifespan."""
    return list(_ACTIVE_PROVIDERS)
