"""IBM i Knowledge context provider — wraps the knowledge_agent as a sub-agent.

Mirrors ``agents/utils/web_context.py``: the calling agent gets exactly
one ``query_ibmi_docs(question)`` tool, behind which the existing
``knowledge_agent_team_member`` (RAG retrieval, 10 tools, IBM i docs
skills) runs as a sub-agent and returns a synthesized answer.

The standalone ``knowledge_agent`` remains registered in
``app/registry.py`` and is reachable as a team member — same source
module, two surfaces.

Sub-agent model resolution: ``IXORA_CONTEXT_PROVIDER_MODEL`` if set,
otherwise the calling agent's model (passed via ``agent_model_id``).
Falls back to ``DEFAULT_MODEL_ID`` when no caller-supplied id is given.

No backend lifecycle plumbing — the underlying ``RAGAPIClient`` opens
and closes a fresh ``httpx.AsyncClient`` per request, so the provider
has nothing to register on ``context_registry``.

Public surface:

* ``ibmi_docs_context_provider()`` — the lazy singleton
* ``ibmi_docs_tools()`` — agent-facing tool list (one ``query_ibmi_docs``)
* ``ibmi_docs_instructions()`` — provider-supplied instruction snippet
"""

from __future__ import annotations

from typing import Any

from agno.agent import Agent
from agno.context._utils import answer_from_run  # type: ignore[reportPrivateImportUsage]
from agno.context.mode import ContextMode
from agno.context.provider import Answer, ContextProvider, Status
from agno.run import RunContext

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, resolve_context_provider_model_id
from agents.ibmi_knowledge_agent import knowledge_agent_team_member, rag_client

_PROVIDER: "IBMiKnowledgeContextProvider | None" = None


class IBMiKnowledgeContextProvider(ContextProvider):
    """Wraps the IBM i Knowledge Agent (RAG sub-agent) behind one tool."""

    def __init__(
        self,
        *,
        agent: Agent,
        id: str = "ibmi_docs",
        name: str = "IBM i Docs",
        mode: ContextMode = ContextMode.default,
        model: Any = None,
    ) -> None:
        super().__init__(id=id, name=name, mode=mode, model=model)
        self._agent = agent

    def _build_agent(self) -> Agent:
        # Return the pre-built knowledge_agent_team_member; the base class's
        # _ensure_agent() / _build_agent() extension point lets us swap in
        # an existing agent rather than constructing a fresh one.
        return self._agent

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def query(self, question: str, *, run_context: RunContext | None = None) -> Answer:
        kwargs = self._run_kwargs_for_sub_agent(run_context)
        return answer_from_run(self._agent.run(question, **kwargs))

    async def aquery(
        self, question: str, *, run_context: RunContext | None = None
    ) -> Answer:
        kwargs = self._run_kwargs_for_sub_agent(run_context)
        return answer_from_run(await self._agent.arun(question, **kwargs))

    # ------------------------------------------------------------------
    # Status — probe the RAG API
    # ------------------------------------------------------------------

    def status(self) -> Status:
        # Sync status isn't useful here (httpx async client); report ok=True
        # and defer the real probe to astatus(). Matches the WebContext
        # backends' pattern.
        return Status(ok=True, detail="RAG API health probe is async; see astatus().")

    async def astatus(self) -> Status:
        try:
            payload = await rag_client.health_check()
        except Exception as exc:
            return Status(ok=False, detail=f"RAG API unreachable: {exc}")
        return Status(ok=True, detail=f"RAG API: {payload}")

    # ------------------------------------------------------------------
    # Instructions
    # ------------------------------------------------------------------

    def instructions(self) -> str:
        if self.mode == ContextMode.tools:
            return (
                f"`{self.name}`: use the RAG retrieval tools directly to "
                "search IBM i documentation. Cite chunk IDs and titles."
            )
        return (
            f"`{self.name}`: call `{self.query_tool_name}(question)` for "
            "IBM i documentation lookups (concepts, commands, subsystems, "
            "SQL services, configuration). Returns a synthesized answer "
            "with citations from the RAG corpus."
        )


def ibmi_docs_context_provider(
    *,
    agent_model_id: str = DEFAULT_MODEL_ID,
) -> IBMiKnowledgeContextProvider:
    """Return the process-wide ``IBMiKnowledgeContextProvider``.

    Lazy-built on first call. The sub-agent's model is resolved via
    ``resolve_context_provider_model_id`` — env var if set, otherwise
    ``agent_model_id`` (the calling agent's model).

    Note: this is a process-wide singleton — the first caller's
    ``agent_model_id`` pins the sub-agent's model for the whole process.
    Set ``IXORA_CONTEXT_PROVIDER_MODEL`` to make the choice deterministic.
    """
    global _PROVIDER
    if _PROVIDER is None:
        model_id = resolve_context_provider_model_id(agent_model_id)
        _PROVIDER = IBMiKnowledgeContextProvider(
            agent=knowledge_agent_team_member,
            id="ibmi_docs",
            name="IBM i Docs",
            model=get_model(model_id=model_id),
        )
    return _PROVIDER


def ibmi_docs_tools(*, agent_model_id: str = DEFAULT_MODEL_ID) -> list[Any]:
    """Return the provider's agent-facing tool list.

    Drop-in shape: callers pass ``*ibmi_docs_tools()`` into
    ``collect_tools(...)``. In default mode this is a single
    ``query_ibmi_docs(question)`` tool routed through the RAG sub-agent.
    """
    return ibmi_docs_context_provider(agent_model_id=agent_model_id).get_tools()


def ibmi_docs_instructions() -> str:
    """Return the provider's instruction snippet for ``build_instructions``."""
    return ibmi_docs_context_provider().instructions()


def _reset_for_tests() -> None:
    """Test-only helper — drop the singleton so each test starts clean."""
    global _PROVIDER
    _PROVIDER = None
