"""Generic ``ContextProvider`` over a ``ContextBackend``.

The provider holds the agent-facing contract: one wrapper tool
(``query_<id>``) routed through a sub-agent that owns the backend's
tools and the domain prompt. The provider knows nothing about MCP,
HTTP, or per-request auth — that's all the backend's job.

Sub-agent is built lazily on the first ``aquery`` so that:
- The model is only resolved when actually needed (some tests
  construct providers without hitting model providers).
- The backend's ``asetup`` runs first when the lifespan brings it up,
  so the tools list the sub-agent sees reflects whatever the backend
  registered (e.g. ``LazyMCPTools`` stubs).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agno.agent import Agent
from agno.context import Answer, ContextBackend, ContextMode, ContextProvider, Status
from agno.run import RunContext

if TYPE_CHECKING:
    from agno.models.base import Model


class ToolsetSubAgentProvider(ContextProvider):
    """Wrap a ``ContextBackend`` behind a sub-agent.

    The calling agent sees a single ``query_<id>(question)`` tool. The
    sub-agent owns the backend's tools and the domain instructions.
    """

    def __init__(
        self,
        *,
        id: str,
        backend: ContextBackend,
        instructions: str,
        model: Model | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(
            id=id,
            name=name or id,
            mode=ContextMode.default,
            model=model,
        )
        self.backend = backend
        self.instructions_text = instructions
        self._agent: Agent | None = None

    # ------------------------------------------------------------------
    # ContextProvider abstract methods
    # ------------------------------------------------------------------

    def query(self, question: str, *, run_context: RunContext | None = None) -> Answer:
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
        text = _extract_text(run)
        return Answer(text=text or None)

    def status(self) -> Status:
        return self.backend.status()

    async def astatus(self) -> Status:
        return await self.backend.astatus()

    # ------------------------------------------------------------------
    # Lifecycle — pure delegation to the backend
    # ------------------------------------------------------------------

    async def asetup(self) -> None:
        await self.backend.asetup()

    async def aclose(self) -> None:
        await self.backend.aclose()

    # ------------------------------------------------------------------
    # Sub-agent
    # ------------------------------------------------------------------

    def _aensure_agent(self) -> Agent:
        if self._agent is None:
            self._agent = Agent(
                id=f"{self.id}-sub",
                name=self.name,
                model=self.model,
                instructions=self.instructions_text,
                tools=self.backend.get_tools(),
                markdown=True,
            )
        return self._agent


def _extract_text(run: Any) -> str | None:
    """Pull a string out of an agno run result.

    ``arun`` normally returns an object with ``get_content_as_string``;
    fall back to ``content`` for stubs and odd shapes that tests inject.
    """
    if hasattr(run, "get_content_as_string"):
        return run.get_content_as_string()
    content = getattr(run, "content", None)
    return None if content is None else str(content)
