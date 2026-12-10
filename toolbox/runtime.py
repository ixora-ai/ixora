"""Toolbox tools on a loaded agent: one agno ``MCPTools`` per agent.

:func:`attach` (called by the load hook in ``app._agent_load``) appends a
:class:`ToolboxMCPTools` to a manifest agent whose ``dependencies.toolbox``
names a Toolbox source. The toolkit talks to the agent's own child
(:mod:`toolbox.supervisor`), so the tool names need no prefix.

Only the manifest decides what pauses for approval: a tool with
``confirm: true`` and every name in a prebuilt entry's ``confirm`` list go to
agno's ``requires_confirmation_tools``. Ixora adds no SQL check and no
implicit confirmation; what a call can do is decided by the attached tools
and the database login (``.project/ixora-tb/PLAN.md`` section 0).

``connect`` is a no-op while an agent is described for a listing
(:data:`toolkits.runtime.describing`, set by ``app._describe_no_connect``), so
listing an agent neither starts its child nor leaves a session open.
Otherwise it starts the child when needed, points the toolkit at its port and
connects.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agno.tools.mcp import MCPTools

from toolbox.render import IBMI, resolve_prebuilt
from toolbox.service import get_supervisor

logger = logging.getLogger(__name__)

# MCPTools wants a URL up front; connect() sets the child's real one.
_UNSET_URL = "http://127.0.0.1:0/mcp"


class ToolboxMCPTools(MCPTools):
    """The Toolbox tools of one agent, served by its child process."""

    def __init__(self, agent_id: str, *, confirm: list[str]) -> None:
        super().__init__(
            name="toolbox",
            url=_UNSET_URL,
            transport="streamable-http",
            requires_confirmation_tools=confirm,
            timeout_seconds=60,
        )
        self.agent_id = agent_id

    async def connect(self, force: bool = False) -> bool:  # type: ignore[override]
        from toolkits.runtime import describing

        if describing.get():
            return False
        port = await asyncio.to_thread(get_supervisor().ensure, self.agent_id)
        url = f"http://127.0.0.1:{port}/mcp"
        if url != self.url:
            self.url = url
            force = force or self.initialized
        return await super().connect(force)


def toolbox_marker(data: dict[str, Any]) -> dict[str, Any] | None:
    """The config's ``dependencies.toolbox`` when it names a Toolbox source."""
    marker = ((data or {}).get("dependencies") or {}).get("toolbox")
    if not isinstance(marker, dict):
        return None
    sources = marker.get("sources") or {}
    if not any(
        isinstance(doc, dict) and doc.get("type") != IBMI for doc in sources.values()
    ):
        return None
    return marker


def confirm_tools(marker: dict[str, Any]) -> list[str]:
    """The Toolbox tools that pause for approval, from the manifest alone."""
    sources = marker.get("sources") or {}
    names = [
        name
        for name, doc in (marker.get("tools") or {}).items()
        if isinstance(doc, dict)
        and doc.get("confirm") is True
        and (sources.get(doc.get("source")) or {}).get("type") not in (None, IBMI)
    ]
    for attached in resolve_prebuilt(sources, marker.get("prebuilt") or []).values():
        names += attached.confirm
    return list(dict.fromkeys(names))


def attach(agent: Any, data: dict[str, Any]) -> None:
    """Append the agent's :class:`ToolboxMCPTools` when its manifest has a
    Toolbox source. Only manifest-managed configs are read."""
    from runtime.agents import is_manifest_managed

    marker = toolbox_marker(data)
    if marker is None or not is_manifest_managed((data or {}).get("metadata")):
        return
    agent_id = (data or {}).get("id") or getattr(agent, "id", None)
    if not agent_id:
        raise ValueError("a Toolbox agent needs an id")
    if agent.tools is not None and not isinstance(agent.tools, list):
        raise TypeError("the agent's tools are not a list")
    agent.tools = [
        *(agent.tools or []),
        ToolboxMCPTools(str(agent_id), confirm=confirm_tools(marker)),
    ]


def toolbox_tools(agent: Any) -> ToolboxMCPTools | None:
    """The agent's :class:`ToolboxMCPTools`, if it has one."""
    for tool in getattr(agent, "tools", None) or []:
        if isinstance(tool, ToolboxMCPTools):
            return tool
    return None


async def ensure_ready(agent: Any) -> None:
    """Start the agent's child before a run; raises
    :class:`toolbox.service.ToolboxError` when it cannot start."""
    tools = toolbox_tools(agent)
    if tools is not None:
        await asyncio.to_thread(get_supervisor().ensure, tools.agent_id)
