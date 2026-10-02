"""Async kickoff / poll MCP tools.

Four custom tools registered on Agno's AgentOS MCP server through
``MCPConfig(tools=...)`` (see ``app/factory.py``):

- ``run_agent_async``   kickoff; returns ``run_id`` immediately
- ``run_team_async``    kickoff; returns ``run_id`` immediately
- ``get_run_status``    lightweight poll (status only, no content)
- ``get_run_result``    full ``RunOutput`` once a run is terminal, or the
                        unresolved requirements when the run is PAUSED
                        (human-in-the-loop confirmation)

Each tool is thin — the heavy lifting (DB persistence, status transitions)
is already implemented in Agno; we just surface it over MCP. Each is an agno
``Function`` built directly (:func:`_function`), with MCP behaviour hints:
the kickoffs are not read-only, the polls are. Cancellation
and HITL continuation are NOT re-implemented here: agno's built-in
``cancel_run`` and ``continue_run`` tools cover both, and the kickoff
payloads return the ``session_id`` + component id they require.

agno gates only its built-in tools; a custom tool gets no scope or ownership
check. These tools therefore apply the built-ins' gates themselves, through
agno's own helpers, against the REST route each call stands for:

- the kickoffs require the scopes of ``POST /{agents|teams}/{id}/runs``
  (``agents:run`` / ``teams:run``, per-resource forms included), run a
  per-request copy of the component, mint a ``session_id`` when none is
  given, and refuse a session another user owns;
- the polls require the scopes of ``GET /{agents|teams}/{id}/runs/{run_id}``
  (the read scope, and the run scope agno's route also demands), and load
  the run as the caller: a caller scoped by user isolation reads only their
  own sessions.

``MCPConfig`` must be built before ``AgentOS`` is constructed, but the
tools need the constructed instance to resolve agents and teams — so
:func:`build_async_tools` returns closures over a holder plus a binder the
factory calls immediately after ``AgentOS(...)`` returns. One holder per
AgentOS instance keeps multi-instance deployments (``app.multi_main``)
routing to the right OS.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Literal, Optional, Tuple

from agno.agent import Agent
from agno.db.base import SessionType
from agno.os.mcp import (
    _assert_session_writable_mcp,
    _require_tool_scopes,
    _resolve_run_component,
    _scoped_caller_user_id,
    _session_id_or_new,
)
from agno.os.mcp_results import trimmed_structured_content
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from agno.team import Team
from agno.tools.function import Function, get_entrypoint_docstring
from agno.utils.serialize import json_serializer

if TYPE_CHECKING:
    from agno.os import AgentOS


# Poll intervals surfaced in kickoff responses. Agents generally run shorter
# than teams, so teams get a longer default. Tunable per deployment later if
# needed — they're advisory, not enforced server-side.
_AGENT_POLL_SECONDS = 3
_TEAM_POLL_SECONDS = 5

_TERMINAL_STATUSES = {RunStatus.completed, RunStatus.error, RunStatus.cancelled}

# MCP behaviour hints, published in tools/list. A kickoff starts a run that can
# act on IBM i and persists a session; a poll only reads a stored run. A client
# that is not told a tool is read-only treats it as destructive.
_KICKOFF = {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}
_POLL = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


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


def _function(entrypoint: Callable[..., Any], annotations: Dict[str, Any]) -> Function:
    """The agno ``Function`` of an MCP tool: its name, docstring and MCP
    behaviour hints. Built directly rather than with ``@tool``, whose wrapper
    logs every exception the tool raises at ERROR, a second time after
    fastmcp logs it."""
    return Function(
        name=entrypoint.__name__,
        description=get_entrypoint_docstring(entrypoint),
        entrypoint=entrypoint,
        annotations=annotations,
    )


def build_async_tools() -> Tuple[List[Function], Callable[["AgentOS"], None]]:
    """Build the four async-run tools plus a binder for the AgentOS instance.

    Returns ``(tools, bind)``. Pass ``tools`` to ``MCPConfig(tools=...)``
    and call ``bind(agent_os)`` right after ``AgentOS(...)`` returns; the
    tools raise if used before binding.

    The ``user_id`` parameter on the kickoff tools is filled by AgentOS with
    the authenticated caller's id and hidden from the client-facing schema
    (agno's custom-tool identity injection) — clients cannot pass or spoof it.
    """
    holder: Dict[str, "AgentOS"] = {}

    def _os() -> "AgentOS":
        agent_os = holder.get("os")
        if agent_os is None:
            raise RuntimeError(
                "async MCP tools invoked before bind(agent_os) — factory bug"
            )
        return agent_os

    async def run_agent_async(
        agent_id: str,
        message: str,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Start an agent run in the background and return a run_id immediately.
        Use get_run_status to poll and get_run_result to fetch the final output —
        or, if the run pauses for tool confirmation, the pending requirements to
        resolve via the continue_run tool. Designed for MCP clients whose
        per-call timeout is shorter than a typical agent run."""
        run = await _kickoff(_os(), "agent", agent_id, message, user_id, session_id)
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "status": _status_value(run.status),
            "component_type": "agent",
            "component_id": agent_id,
            "suggested_poll_interval_seconds": _AGENT_POLL_SECONDS,
        }

    async def run_team_async(
        team_id: str,
        message: str,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Start a team run in the background and return a run_id immediately.
        Use get_run_status to poll and get_run_result to fetch the final output
        (or the pending confirmation requirements when PAUSED). Teams coordinate
        multiple agents and typically run longer than single agents."""
        run = await _kickoff(_os(), "team", team_id, message, user_id, session_id)
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "status": _status_value(run.status),
            "component_type": "team",
            "component_id": team_id,
            "suggested_poll_interval_seconds": _TEAM_POLL_SECONDS,
        }

    async def get_run_status(
        run_id: str,
        session_id: str,
        component_type: str,
        component_id: str,
    ) -> Dict[str, Any]:
        """Return just the status of a previously-started background run.
        Cheap by design: never returns the RunOutput content. Call
        get_run_result once status is COMPLETED, ERROR, CANCELLED — or PAUSED,
        which returns the requirements to resolve via continue_run."""
        run = await _load_run(_os(), run_id, session_id, component_type, component_id)
        return {
            "run_id": run_id,
            "status": _status_value(run.status),
            "has_content": _has_content(run),
            "created_at": run.created_at,
        }

    async def get_run_result(
        run_id: str,
        session_id: str,
        component_type: str,
        component_id: str,
    ) -> Dict[str, Any]:
        """Return the full RunOutput of a background run once it is terminal
        (COMPLETED, ERROR, or CANCELLED). A PAUSED run returns its unresolved
        requirements instead — resolve each one (e.g. set "confirmation": true)
        and pass them to the built-in continue_run tool with this run_id,
        session_id, and component id. Raises while the run is still executing
        so the client doesn't fetch a partial payload mid-flight."""
        run = await _load_run(_os(), run_id, session_id, component_type, component_id)
        if getattr(run, "is_paused", False):
            # Same serialization the built-in run tools use for PAUSED results,
            # so the requirements round-trip into continue_run unchanged.
            payload = trimmed_structured_content(run)
            payload.update(
                {
                    "component_type": component_type,
                    "component_id": component_id,
                    "hint": (
                        "Run paused for human-in-the-loop resolution. Resolve "
                        "each requirement (e.g. set 'confirmation': true or "
                        "false) and call continue_run with run_id, session_id, "
                        f"{component_type}_id, and the resolved requirements."
                    ),
                }
            )
            return payload
        status = (
            run.status if isinstance(run.status, RunStatus) else RunStatus(run.status)
        )
        if status not in _TERMINAL_STATUSES:
            raise ValueError(
                f"Run {run_id} is {_status_value(run.status)}; call get_run_result "
                "only after status is COMPLETED, ERROR, CANCELLED, or PAUSED."
            )
        # Canonical agno serialization; json round-trip clears datetimes/enums.
        import json

        return json.loads(json.dumps(run.to_dict(), default=json_serializer))

    def bind(agent_os: "AgentOS") -> None:
        holder["os"] = agent_os

    return [
        _function(run_agent_async, _KICKOFF),
        _function(run_team_async, _KICKOFF),
        _function(get_run_status, _POLL),
        _function(get_run_result, _POLL),
    ], bind


_Kind = Tuple[Literal["agents", "teams"], type[Agent] | type[Team], SessionType]
_KINDS: Dict[str, _Kind] = {
    "agent": ("agents", Agent, SessionType.AGENT),
    "team": ("teams", Team, SessionType.TEAM),
}


def _kind(component_type: str) -> _Kind:
    kind = _KINDS.get(component_type)
    if kind is None:
        raise ValueError(
            f"component_type must be 'agent' or 'team', got {component_type!r}"
        )
    return kind


async def _kickoff(
    os: "AgentOS",
    component_type: str,
    component_id: str,
    message: str,
    user_id: Optional[str],
    session_id: Optional[str],
) -> RunOutput:
    """Start a background run on a per-request copy, gated as agno's
    ``run_agent`` / ``run_team`` tools gate theirs."""
    route, cls, session_type = _kind(component_type)
    await _require_tool_scopes("POST", f"/{route}/{component_id}/runs")
    component = await _resolve_run_component(
        os, route, component_id, user_id=user_id, session_id=session_id
    )
    if not isinstance(component, cls):
        raise ValueError(
            f"{component_type.capitalize()} {component_id!r} cannot run in the background"
        )
    session_id = _session_id_or_new(session_id)
    await _assert_session_writable_mcp(os, component, session_id, user_id, session_type)
    run = await component.arun(
        message, user_id=user_id, session_id=session_id, background=True
    )
    return run  # type: ignore[return-value]


async def _load_run(
    os: "AgentOS",
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
) -> RunOutput:
    """Load a run's RunOutput by (run_id, session_id), as the caller may see it."""
    route, cls, _ = _kind(component_type)
    # agno's REST poll needs both: the route map's read scope and the route's
    # own run-scope dependency.
    await _require_tool_scopes("GET", f"/{route}/{component_id}/runs/{run_id}")
    await _require_tool_scopes("POST", f"/{route}/{component_id}/runs")
    component = await _resolve_run_component(
        os,
        route,
        component_id,
        user_id=None,
        session_id=session_id,
        strict=False,
        published_only=False,
    )
    if not isinstance(component, cls):
        raise ValueError(f"{component_type.capitalize()} {component_id!r} not found")
    run = await component.aget_run_output(
        run_id=run_id, session_id=session_id, user_id=_scoped_caller_user_id()
    )
    if run is None:
        raise ValueError(
            f"Run {run_id!r} not found in session {session_id!r} for {component_type} {component_id!r}"
        )
    return run  # type: ignore[return-value]
