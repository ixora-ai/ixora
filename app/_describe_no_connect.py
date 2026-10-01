"""Describing an agent or team for a listing opens no toolkit connection.

agno's ``AgentResponse.from_agent`` and ``TeamResponse.from_team`` (the list
and detail routes for agents and teams) describe tools by building the run-time
tool list. That connects every MCP toolkit, and nothing closes it: only a run
calls ``disconnect_mcp_tools``. For a stored agent with a toolkit, every listing
revealed the toolkit's header values, sent them to its server, and leaked the
session. This patch sets :data:`toolkits.runtime.describing` around both, so
:class:`toolkits.runtime.IxoraMCPTools` does not connect while a listing
describes it.

Remove once agno's describe path stops connecting tools.
"""

from __future__ import annotations

from typing import Any


def _guarded(original: Any) -> classmethod:  # type: ignore[type-arg]
    from toolkits.runtime import describing

    async def describe(cls: Any, *args: Any, **kwargs: Any) -> Any:
        token = describing.set(True)
        try:
            return await original(*args, **kwargs)
        finally:
            describing.reset(token)

    return classmethod(describe)


def _install() -> None:
    from agno.os.routers.agents.schema import AgentResponse
    from agno.os.routers.teams.schema import TeamResponse

    sentinel = "_ixora_describe_no_connect"
    for response, name in ((AgentResponse, "from_agent"), (TeamResponse, "from_team")):
        if getattr(response, sentinel, False):
            continue
        setattr(response, name, _guarded(getattr(response, name)))
        setattr(response, sentinel, True)


_install()
