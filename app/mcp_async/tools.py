"""Async kickoff / poll / cancel MCP tools.

Registers five tools on the live FastMCP instance owned by Agno's `AgentOS`:

- ``run_agent_async``   kickoff; returns ``run_id`` immediately
- ``run_team_async``    kickoff; returns ``run_id`` immediately
- ``get_run_status``    lightweight poll (status only, no content)
- ``get_run_result``    fetch the full ``RunOutput`` once a run is terminal
- ``cancel_run``        cooperative cancellation via Agno's cancellation manager

Each tool is thin — the heavy lifting (DB persistence, status transitions,
cancellation) is already implemented in Agno; we just surface it over MCP.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional

from agno.agent import Agent
from agno.os.utils import get_agent_by_id, get_team_by_id
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from agno.run.cancel import acancel_run
from agno.team import Team

if TYPE_CHECKING:
    from agno.os import AgentOS
    from fastmcp import FastMCP


# Poll intervals surfaced in kickoff responses. Agents generally run shorter
# than teams, so teams get a longer default. Tunable per deployment later if
# needed — they're advisory, not enforced server-side.
_AGENT_POLL_SECONDS = 3
_TEAM_POLL_SECONDS = 5

_TERMINAL_STATUSES = {RunStatus.completed, RunStatus.error, RunStatus.cancelled}


def _status_value(status: Any) -> str:
    """Normalise ``RunStatus`` / str / None to a plain uppercase string."""
    if isinstance(status, RunStatus):
        return status.value
    if isinstance(status, str):
        return status
    return RunStatus.pending.value


def _has_content(run: RunOutput) -> bool:
    """Cheap-ish check used by poll responses so the client knows whether a
    `get_run_result` call will return anything substantive yet."""
    if run.content is not None:
        return True
    if run.messages:
        return True
    if run.tools:
        return True
    return False


def register_async_tools(server: "FastMCP", os: "AgentOS") -> None:
    """Register the five async-run tools on ``server``.

    Must run before the first HTTP request reaches ``/mcp``. Called from
    ``app/main.py`` immediately after ``create_agent_os`` returns, which
    guarantees registration happens on the same FastMCP instance that Agno
    mounted and before the Starlette lifespan has opened the app.
    """

    @server.tool(
        name="run_agent_async",
        description=(
            "Start an agent run in the background and return a run_id immediately. "
            "Use get_run_status to poll and get_run_result to fetch the final output. "
            "Designed for MCP clients whose per-call timeout is shorter than a typical agent run."
        ),
        tags={"async-run"},
    )
    async def run_agent_async(
        agent_id: str,
        message: str,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        agent = get_agent_by_id(agent_id, os.agents)
        if agent is None or not isinstance(agent, Agent):
            raise ValueError(f"Agent {agent_id!r} not found")

        run: RunOutput = await agent.arun(  # type: ignore[misc]
            message,
            user_id=user_id,
            session_id=session_id,
            background=True,
        )
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "status": _status_value(run.status),
            "component_type": "agent",
            "component_id": agent_id,
            "suggested_poll_interval_seconds": _AGENT_POLL_SECONDS,
        }

    @server.tool(
        name="run_team_async",
        description=(
            "Start a team run in the background and return a run_id immediately. "
            "Use get_run_status to poll and get_run_result to fetch the final output. "
            "Teams coordinate multiple agents and typically run longer than single agents."
        ),
        tags={"async-run"},
    )
    async def run_team_async(
        team_id: str,
        message: str,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        team = get_team_by_id(team_id, os.teams)
        if team is None or not isinstance(team, Team):
            raise ValueError(f"Team {team_id!r} not found")

        run = await team.arun(  # type: ignore[misc]
            message,
            user_id=user_id,
            session_id=session_id,
            background=True,
        )
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "status": _status_value(run.status),
            "component_type": "team",
            "component_id": team_id,
            "suggested_poll_interval_seconds": _TEAM_POLL_SECONDS,
        }

    @server.tool(
        name="get_run_status",
        description=(
            "Return just the status of a previously-started background run. "
            "Cheap by design: never returns the RunOutput content. "
            "Call get_run_result once status is COMPLETED, ERROR, or CANCELLED."
        ),
        tags={"async-run"},
    )
    async def get_run_status(
        run_id: str,
        session_id: str,
        component_type: str,
        component_id: str,
    ) -> Dict[str, Any]:
        run = await _load_run(os, run_id, session_id, component_type, component_id)
        return {
            "run_id": run_id,
            "status": _status_value(run.status),
            "has_content": _has_content(run),
            "created_at": run.created_at,
        }

    @server.tool(
        name="get_run_result",
        description=(
            "Return the full RunOutput of a background run once it is terminal "
            "(COMPLETED, ERROR, or CANCELLED). Raises if the run is still running "
            "so the client doesn't fetch a partial payload mid-flight."
        ),
        tags={"async-run"},
    )
    async def get_run_result(
        run_id: str,
        session_id: str,
        component_type: str,
        component_id: str,
    ) -> RunOutput:
        run = await _load_run(os, run_id, session_id, component_type, component_id)
        status = (
            run.status if isinstance(run.status, RunStatus) else RunStatus(run.status)
        )
        if status not in _TERMINAL_STATUSES:
            raise ValueError(
                f"Run {run_id} is {_status_value(run.status)}; call get_run_result "
                "only after status is COMPLETED, ERROR, or CANCELLED."
            )
        return run

    @server.tool(
        name="cancel_run",
        description=(
            "Signal cooperative cancellation for a background run. Agno's "
            "cancellation manager is keyed by run_id alone, so no component lookup "
            "is required. The next get_run_status call will reflect the cancelled state."
        ),
        tags={"async-run"},
    )
    async def cancel_run(run_id: str) -> Dict[str, Any]:
        cancelled = await acancel_run(run_id)
        return {"run_id": run_id, "cancelled": bool(cancelled)}


async def _load_run(
    os: "AgentOS",
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
) -> RunOutput:
    """Resolve the component, load its RunOutput by (run_id, session_id)."""
    if component_type == "agent":
        agent = get_agent_by_id(component_id, os.agents)
        if agent is None or not isinstance(agent, Agent):
            raise ValueError(f"Agent {component_id!r} not found")
        run = await agent.aget_run_output(run_id=run_id, session_id=session_id)
    elif component_type == "team":
        team = get_team_by_id(component_id, os.teams)
        if team is None or not isinstance(team, Team):
            raise ValueError(f"Team {component_id!r} not found")
        run = await team.aget_run_output(run_id=run_id, session_id=session_id)  # type: ignore[assignment]
    else:
        raise ValueError(
            f"component_type must be 'agent' or 'team', got {component_type!r}"
        )

    if run is None:
        raise ValueError(
            f"Run {run_id!r} not found in session {session_id!r} for {component_type} {component_id!r}"
        )
    return run  # type: ignore[return-value]
