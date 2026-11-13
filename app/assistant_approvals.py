"""Approve or reject, from Ixora Assistant's chat, a run it started that paused.

Ixora Assistant (team ``superagent``) hands work to other components through
agno's runner tools (``run_agent``, ``run_team``), which start a separate
child run in a session of its own. When that child pauses for a tool
confirmation, the runner returns ``PAUSED`` as an ordinary tool result, and no
client prompts for it: they prompt only for the run they drive. These two tools
close that gap:

- :func:`continue_paused_run` requires confirmation, so Ixora Assistant's own
  run pauses and the client shows its usual approval prompt. Its arguments name
  the child run and the calls it waits on (``calls``: tool name and arguments,
  the SQL statement for example). Once approved, it continues the child with
  those calls confirmed and returns the child's result, in the runner's shape
  (``status``, ``content``, and ``requirements`` when it paused again).
- :func:`reject_paused_run` does not require confirmation. agno runs nothing
  for a rejected call (it only hands the model the rejection), so after the
  person rejects ``continue_paused_run`` Ixora Assistant calls this one, which
  continues the child with its pending calls rejected, with the person's note.

Both continue nothing unless every check passes:

- The component resolves as the runner resolves it to start a run, for the
  caller (``run_context.user_id``), and the caller holds its run permission
  (``agents:<id>:run`` or ``teams:<id>:run``), as the HTTP continue route
  requires.
- The session is the one the runner gave that component in this chat for this
  caller (``StudioRunnerTools._sub_session_id``), and agno's ownership check
  (``verify_run_ownership``) finds the run there, owned by the caller and
  belonging to the component. A caller reaches only a child run their own chat
  started.
- The run is paused on confirmations only: input, feedback and external
  execution pauses, and a call waiting for an admin approval, are refused.
- ``continue_paused_run`` only: ``calls`` equals the run's pending calls
  (tool names and arguments, in any order). On a mismatch nothing is
  continued, and the error lists the pending calls. What runs is the stored
  call, confirmed, never the arguments the model passed.

The child continues through agno's ``continue_paused_run`` service (the one
agno's MCP ``continue_run`` uses), inside Ixora Assistant's tool call: the same
request principal, or in agno's queue worker the same saved authority, so each
IBM i call resolves its connection for the same caller, against the version
that runs (:mod:`runtime.resolve`). Workflow runs are refused: they pause on
step requirements, which carry no tool call to show. Both tools are async:
agno's continue service is.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from agno.agent import Agent
from agno.os.services import runs as run_service
from agno.os.services import sessions as session_service
from agno.run import RunContext
from agno.run.authorization import arequire_permission
from agno.team import Team
from agno.tools import tool
from agno.tools.studio_runner import StudioRunnerTools

logger = logging.getLogger(__name__)

_KINDS = {"agent": "agents", "team": "teams"}


class Refused(Exception):
    """A continue or reject that may not go ahead; the message is the tool's
    error."""


def _call_key(tool_name: Any, tool_args: Any) -> str:
    return json.dumps([tool_name, tool_args or {}], sort_keys=True, default=str)


def pending_confirmations(stored: Any) -> list[Any]:
    """The paused run's unresolved requirements, when each is a confirmation
    the caller may give. Raises :class:`Refused` otherwise."""
    requirements = list(getattr(stored, "active_requirements", None) or [])
    if not getattr(stored, "is_paused", False) or not requirements:
        raise Refused("The run is not paused on an approval.")
    for requirement in requirements:
        execution = requirement.tool_execution
        if getattr(execution, "approval_type", None) == "required":
            raise Refused(
                "The run waits for an admin's approval; an admin resolves it "
                "in the platform's approvals."
            )
        if (
            requirement.pause_type != "confirmation"
            or not requirement.needs_confirmation
        ):
            raise Refused(
                f"The run waits for {requirement.pause_type.replace('_', ' ')} "
                "on a call, which only a confirmation can pass through here."
            )
    return requirements


def pending_calls(requirements: list[Any]) -> list[dict[str, Any]]:
    """The calls ``requirements`` wait on, as ``continue_paused_run`` takes
    them."""
    return [
        {
            "tool_name": r.tool_execution.tool_name,
            "tool_args": r.tool_execution.tool_args or {},
        }
        for r in requirements
    ]


def require_same_calls(requirements: list[Any], calls: Any) -> None:
    """Raise :class:`Refused` unless ``calls`` are exactly the calls
    ``requirements`` wait on, in any order."""
    pending = pending_calls(requirements)
    given = calls if isinstance(calls, list) else []
    keys = sorted(
        _call_key(c.get("tool_name"), c.get("tool_args"))
        for c in given
        if isinstance(c, dict) and c.keys() == {"tool_name", "tool_args"}
    )
    if len(keys) != len(given) or keys != sorted(
        _call_key(c["tool_name"], c["tool_args"]) for c in pending
    ):
        raise Refused(
            "calls does not match the calls the run waits on; nothing was "
            "continued. Call continue_paused_run again with calls set to "
            f"exactly: {json.dumps(pending, default=str)}"
        )


def _runner(team: Any) -> StudioRunnerTools:
    for toolkit in getattr(team, "tools", None) or []:
        if isinstance(toolkit, StudioRunnerTools):
            return toolkit
    raise Refused("Ixora Assistant has no runner tools to resolve the run with.")


async def _paused_child(
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
    run_context: RunContext | None,
    team: Any,
) -> tuple[Any, Any, list[Any]]:
    """The component, its stored paused run and the run's pending
    confirmations, once every check in the module docs passes."""
    kind = _KINDS.get(component_type)
    if kind is None:
        raise Refused(
            "Only an agent or team run can be approved here. A paused workflow "
            "run waits on step requirements, which are answered through "
            "POST /workflows/{workflow_id}/runs/{run_id}/continue."
        )
    if run_context is None or not run_context.session_id:
        raise Refused("This chat has no session, so it started no run.")
    user_id = run_context.user_id
    runner = _runner(team)
    resolve = runner._agent_for_run if kind == "agents" else runner._team_for_run
    try:
        component = await asyncio.to_thread(resolve, component_id, actor=user_id)
    except Exception as exc:
        raise Refused(str(exc) or type(exc).__name__) from None
    if not isinstance(component, (Agent, Team)):
        raise Refused(f"{component_type.capitalize()} not found: {component_id}")
    resolved_id = str(component.id)
    await arequire_permission(kind, "run", resolved_id, run_context)
    expected = StudioRunnerTools._sub_session_id(
        run_context, component_type, resolved_id
    )
    if session_id != expected:
        raise Refused("Run not found in this chat.")
    try:
        await session_service.verify_run_ownership(
            component,
            session_id=session_id,
            run_id=run_id,
            user_id=user_id,  # type: ignore[arg-type]
            component_type=kind,  # type: ignore[arg-type]
            component_id=resolved_id,
        )
    except session_service.RunOwnershipError:
        raise Refused("Run not found in this chat.") from None
    stored = await component.aget_run_output(
        run_id=run_id, session_id=session_id, user_id=user_id
    )
    return component, stored, pending_confirmations(stored)


async def _continue(
    component: Any,
    component_type: str,
    run_id: str,
    session_id: str,
    run_context: RunContext,
    requirements: list[Any],
) -> str:
    try:
        result = await run_service.continue_paused_run(
            component,
            run_id=run_id,
            session_id=session_id,
            user_id=run_context.user_id,
            requirements=requirements,
        )
    except Exception as exc:
        # The run tools' rule: a failed run is a tool result, never a crash.
        logger.exception("Failed to continue run %s", run_id)
        return json.dumps({"error": str(exc) or type(exc).__name__})
    return StudioRunnerTools._run_payload(
        f"{component_type}_id", str(component.id), result
    )


@tool(requires_confirmation=True)
async def continue_paused_run(
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
    calls: list[dict],
    run_context: RunContext,
    team: Team,
) -> str:
    """Approve the calls a run you started with run_agent or run_team is
    paused on, and continue that run. The person approves this call before it
    runs. Call it as soon as such a run returns status PAUSED.

    Args:
        run_id (str): run_id of the PAUSED result.
        session_id (str): session_id of the PAUSED result.
        component_type (str): "agent" for a run_agent result, "team" for a run_team result.
        component_id (str): agent_id or team_id of the PAUSED result.
        calls (list[dict]): One object per entry of the result's requirements,
            {"tool_name": ..., "tool_args": {...}}, copied exactly from its tool_execution.

    Returns:
        str: The continued run's result: run_id, session_id, status, content,
            and requirements when it paused again.
    """
    try:
        component, _, requirements = await _paused_child(
            run_id, session_id, component_type, component_id, run_context, team
        )
        require_same_calls(requirements, calls)
    except (Refused, PermissionError) as exc:
        return json.dumps({"error": str(exc)})
    for requirement in requirements:
        requirement.confirm()
    return await _continue(
        component, component_type, run_id, session_id, run_context, requirements
    )


@tool
async def reject_paused_run(
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
    run_context: RunContext,
    team: Team,
    note: str | None = None,
) -> str:
    """Reject the calls a run you started with run_agent or run_team is paused
    on, and continue that run without them. Call it right after the person
    rejects continue_paused_run, with the same run_id, session_id,
    component_type and component_id.

    Args:
        run_id (str): run_id of the PAUSED result.
        session_id (str): session_id of the PAUSED result.
        component_type (str): "agent" or "team", as given to continue_paused_run.
        component_id (str): agent_id or team_id of the PAUSED result.
        note (str): The person's reason for the rejection, when they gave one.

    Returns:
        str: The continued run's result: run_id, session_id, status and content.
    """
    try:
        component, _, requirements = await _paused_child(
            run_id, session_id, component_type, component_id, run_context, team
        )
    except (Refused, PermissionError) as exc:
        return json.dumps({"error": str(exc)})
    for requirement in requirements:
        requirement.reject(note)
    return await _continue(
        component, component_type, run_id, session_id, run_context, requirements
    )


APPROVAL_TOOLS = [continue_paused_run, reject_paused_run]

APPROVAL_INSTRUCTIONS = (
    "When run_agent or run_team returns status PAUSED, the run waits for the "
    "person to approve the calls in its requirements. Call continue_paused_run "
    "right away with that result's run_id and session_id, component_type "
    '("agent" or "team"), component_id (its agent_id or team_id) and calls: one '
    '{"tool_name", "tool_args"} object per requirement, copied exactly from its '
    "tool_execution. The person sees and approves that call; do not tell them "
    "to approve the run anywhere else. If the result pauses again, call "
    "continue_paused_run again for the new requirements. If the person rejects "
    "continue_paused_run, call reject_paused_run right away with the same "
    "run_id, session_id, component_type and component_id and the person's note, "
    "if any, then tell them the call did not run."
)
