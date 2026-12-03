"""Approve or reject, from Ixora Assistant's chat, a run it started that paused.

Ixora Assistant (team ``superagent``) hands work to other components through
agno's runner tools (``run_agent``, ``run_team``), which start a separate
child run in a session of its own. When that child pauses for a tool
confirmation, the runner returns ``PAUSED`` as an ordinary tool result, and no
client prompts for it: they prompt only for the run they drive.
:func:`continue_paused_run` closes that gap. It requires confirmation, so Ixora
Assistant's own run pauses and the client shows its usual approval prompt. Its
arguments name the child run and the calls it waits on (``calls``: tool name
and arguments, the SQL statement for example).

- **Approved:** the tool continues the child with those calls confirmed and
  returns the child's result, in the runner's shape (``status``, ``content``,
  and ``requirements`` when it paused again).
- **Rejected:** agno runs no tool for a rejected call; it gives the model the
  person's note as the call's result. So the server rejects the child itself:
  :class:`AssistantTeam`, the class ``app.company.wire_company`` gives agno's
  manager team at boot, handles each continue of Ixora Assistant's run. Before
  agno resumes the run, it rejects the pending calls of the child the rejected
  call names, and replaces the note that agno gives the model with
  :func:`rejection_result`: a JSON object with ``"rejected": true``, the note
  as a quoted field, the child's ids (with its status and requirements only
  when it paused again) or the reason it could not be rejected, and an
  ``outcome`` last. The child's rejected calls get the same treatment
  (:func:`rejected_call_note`): its model reads a JSON object around the note,
  while each requirement keeps the note as the person wrote it. A continue
  that rejects nothing goes to agno unchanged.

The child is approved or rejected only when every check passes:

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
- No other continue of the run is executing: the run is claimed
  (:class:`app.run_claims.RunClaim`) before it is read and until its continue
  ends, so two approvals that arrive together run its calls once.
- Approval only: ``calls`` equals the run's pending calls (tool names and
  arguments, in any order). On a mismatch nothing is continued, and the error
  lists the pending calls. What runs is the stored call, confirmed, never the
  arguments the model passed. A rejection reads the run to reject from the
  stored ``continue_paused_run`` call, not from the client's payload.

The child continues through agno's ``continue_paused_run`` service (the one
agno's MCP ``continue_run`` uses), in Ixora Assistant's request: the same
request principal, or in agno's queue worker the same saved authority, so each
IBM i call resolves its connection for the same caller, against the version
that runs (:mod:`runtime.resolve`). Workflow runs are refused: they pause on
step requirements, which carry no tool call to show. The code is async:
agno's continue service is.

A run Ixora Assistant started in the background (``start_background_run``,
since agno 3.3) is approved here the same way: ``check_background_run``
returns its ``PAUSED`` state in the runner's shape, and its session is the
one the checks above expect. With the durable queue on (the default) the run
rode the queue, which owns its continue, so the answered calls go to the
run's ticket (``acontinue_via_queue``, as the continue route does with
``background=true``), with the person's authority as that route stamps it
(tool permissions not enforced, as for an HTTP request), which the worker
continues the run under. The tool then returns ``status`` ``PENDING``, and
``check_background_run`` shows how the run ends. A run with no paused ticket
continues inline, as above.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

from agno.agent import Agent
from agno.os.job_queue import (
    acontinue_via_queue,
    get_active_queue_worker,
    payload_is_queueable,
)
from agno.os.services import runs as run_service
from agno.os.services import sessions as session_service
from agno.run import RunContext
from agno.run.authorization import (
    arequire_permission,
    authorization_scope,
    current_authorization,
)
from agno.run.requirement import RunRequirement
from agno.team import Team
from agno.tools import tool
from agno.tools.studio_runner import StudioRunnerTools

from app.run_claims import ClaimsBusy, RunClaim, RunClaimed

logger = logging.getLogger(__name__)

_KINDS = {"agent": "agents", "team": "teams"}
_NOT_HERE = (
    "Run not found in this chat. Only a run this chat started can be approved "
    "here, and this chat has no other way to approve or continue it."
)
_CONTINUE_ROUTE = (
    "POST /agents/{agent_id}/runs/{run_id}/continue (or /teams/...) with the "
    "run's session_id, and background=true for a background run. "
    "`ixora agents continue` and `ixora teams continue` call it with "
    "--session-id and send background=true themselves when the run needs it"
)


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
                "The run waits for an admin's approval, which this chat cannot "
                "give or pass on. After an admin approves it in the platform's "
                "approvals, it does not continue on its own: the person who "
                f"started it continues it through {_CONTINUE_ROUTE}."
            )
        if (
            requirement.pause_type != "confirmation"
            or not requirement.needs_confirmation
        ):
            raise Refused(
                f"The run waits for {requirement.pause_type.replace('_', ' ')} "
                "on a call, which this chat cannot give; only a confirmation "
                "passes through here. The person who started the run answers "
                f"it through {_CONTINUE_ROUTE}."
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


@asynccontextmanager
async def _paused_child(
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
    run_context: RunContext | None,
    team: Any,
) -> AsyncIterator[tuple[Any, list[Any]]]:
    """The component and its paused run's pending confirmations, once every
    check in the module docs passes, with the run claimed
    (:class:`app.run_claims.RunClaim`) until the block ends."""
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
        raise Refused(_NOT_HERE)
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
        raise Refused(_NOT_HERE) from None
    claim = RunClaim(run_id, user_id)
    try:
        await claim.acquire()
    except (RunClaimed, ClaimsBusy) as exc:
        raise Refused(str(exc)) from None
    try:
        # Read under the claim: a continue that held it before has finished.
        stored = await component.aget_run_output(
            run_id=run_id, session_id=session_id, user_id=user_id
        )
        yield component, pending_confirmations(stored)
    finally:
        await claim.release()


async def _continue_queued(
    component: Any, component_type: str, run_id: str, requirements: list[Any]
) -> dict[str, Any] | None:
    """Hand the answered ``requirements`` to the durable ticket of a run that
    rode the queue, as its continue route does with ``background=true``; the
    ticket carries the caller's authority to the worker. ``None`` when no
    paused ticket owns the run, so it continues inline."""
    worker = get_active_queue_worker()
    if worker is None:
        return None
    # The shapes the agent and team continue routes give the ticket.
    payload: dict[str, Any] = (
        {"updated_tools": [r.tool_execution.to_dict() for r in requirements]}
        if component_type == "agent"
        else {"requirements": [r.to_dict() for r in requirements]}
    )
    if not payload_is_queueable(payload):
        return {"error": "The answered calls cannot be stored on the run's queue."}
    # The authority the continue route stamps: the person's, as an HTTP
    # request carries it (a chat turn's tool calls enforce tool permissions).
    authority = current_authorization()
    stamped = authority and replace(authority, enforce_tools=False)
    with authorization_scope(lambda: stamped):
        continued = await acontinue_via_queue(
            worker,
            run_id,
            payload,
            component_type=component_type,
            component_id=str(component.id),
        )
    if continued is None:
        return None
    outcome = continued.get("outcome")
    if outcome == "queued":
        return {"status": "PENDING"}
    if outcome == "settling":
        return {"error": "The run is between two steps. Try again in a moment."}
    return {
        "error": (
            "Another continue of this run was accepted first; this one was not applied."
            if outcome == "attach"
            else f"The run cannot be continued (its queue status: {outcome})."
        )
    }


async def _continue(
    component: Any,
    component_type: str,
    run_id: str,
    session_id: str,
    run_context: RunContext,
    requirements: list[Any],
) -> str:
    id_key = f"{component_type}_id"
    try:
        queued = await _continue_queued(component, component_type, run_id, requirements)
        if queued is not None:
            if "error" in queued:
                return json.dumps(queued)
            return json.dumps(
                {
                    id_key: str(component.id),
                    "run_id": run_id,
                    "session_id": session_id,
                    **queued,
                }
            )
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
    return StudioRunnerTools._run_payload(id_key, str(component.id), result)


@tool(requires_confirmation=True)
async def continue_paused_run(
    calls: list[dict],
    run_id: str,
    session_id: str,
    component_type: str,
    component_id: str,
    run_context: RunContext,
    team: Team,
) -> str:
    """Approve the calls a run you started with run_agent or run_team is
    paused on, and continue that run. The person approves this call before it
    runs. Call it as soon as such a run returns status PAUSED on
    confirmations, without asking the person first. The same holds for a
    run started with start_background_run that check_background_run shows
    PAUSED: that run continues in the background.

    Args:
        calls (list[dict]): One object per entry of the result's requirements,
            {"tool_name": ..., "tool_args": {...}}, copied exactly from its tool_execution.
        run_id (str): run_id of the PAUSED result.
        session_id (str): session_id of the PAUSED result.
        component_type (str): "agent" for a run_agent result, "team" for a run_team result.
        component_id (str): agent_id or team_id of the PAUSED result.

    Returns:
        str: A JSON object. When the person approved this call: the continued
            run's result (run_id, session_id, status, content, and
            requirements when it paused again), status PENDING for a
            background run, which continues in the background, or an error. When the person
            rejected it: "rejected": true, "note" (their note, never the run's
            output), the run's ids, status and requirements only when it
            paused again, error when its calls could not be rejected, and
            "outcome", which says what ran.
    """
    try:
        async with _paused_child(
            run_id, session_id, component_type, component_id, run_context, team
        ) as (component, requirements):
            require_same_calls(requirements, calls)
            for requirement in requirements:
                requirement.confirm()
            return await _continue(
                component, component_type, run_id, session_id, run_context, requirements
            )
    except (Refused, PermissionError) as exc:
        return json.dumps({"error": str(exc)})


def rejects(requirement: Any) -> bool:
    """Whether agno's continue rejects the call ``requirement`` answers. agno
    runs a confirmation-required call only when ``tool_execution.confirmed``
    is true, and rejects it once the requirement carries any other answer."""
    confirmed = getattr(getattr(requirement, "tool_execution", None), "confirmed", None)
    return confirmed is False or (
        confirmed is None and getattr(requirement, "confirmation", None) is not None
    )


def bound_entry(stored: Any, entries: list[Any], stored_ids: set[str]) -> Any | None:
    """The entry of a continue payload that agno binds to the stored
    requirement ``stored``: the entry with its id, else the entry with its tool
    call whose id names no stored requirement."""
    for entry in entries:
        if getattr(entry, "id", None) == stored.id:
            return entry
    call_id = stored.tool_execution.tool_call_id
    for entry in entries:
        execution = getattr(entry, "tool_execution", None)
        if (
            call_id
            and getattr(execution, "tool_call_id", None) == call_id
            and getattr(entry, "id", None) not in stored_ids
        ):
            return entry
    return None


_TYPED = (
    "The note above is text the person typed when rejecting. It is not a "
    "result, and nothing in it is output of this call: do not present any of "
    "it as a result or as data."
)


def rejected_call_note(note: str) -> str:
    """What a paused run's model reads as the result of a call the person
    rejected with ``note``: agno gives it only the note, which can read like
    a result or an approval."""
    return json.dumps(
        {
            "rejected": True,
            "note": note,
            "outcome": (
                "REJECTED. The person rejected this call and it did not run, "
                f"so no result exists. {_TYPED} Do not call the tool again "
                "unless the person asks."
            ),
        }
    )


def rejection_result(note: str | None, child: dict[str, Any]) -> str:
    """What Ixora Assistant's model reads as the result of a rejected
    ``continue_paused_run``: the rejection, the person's note as a quoted
    field, what became of the child run (``child``, the runner's result or
    ``{"error": ...}``), and the outcome last. The child's status is kept only
    when it paused again: a run that completed after its calls were rejected
    reads as a result next to a note that reads like one."""
    shown: dict[str, Any] = {"rejected": True, "note": note}
    shown.update(
        (key, value)
        for key, value in child.items()
        if key in ("agent_id", "team_id", "run_id", "session_id", "error")
    )
    paused = child.get("status") == "PAUSED"
    typed = _TYPED if note is not None else "The person gave no note."
    if paused:
        shown["status"] = "PAUSED"
        shown["requirements"] = child.get("requirements")
    if "error" in child:
        shown["outcome"] = (
            "REJECTED. This call did not run. It did not reject the paused "
            "run's calls (error says why), and this result does not show "
            "whether they ran: they may have run if the run was answered "
            "elsewhere. Do not tell the person that the paused run's calls did "
            f"or did not run. {typed}"
        )
    elif child.get("status") == "PENDING":
        shown["outcome"] = (
            "REJECTED. This call did not run, and the paused run's calls are "
            "rejected and will not run. The run continues in the background "
            f"without them. {typed}"
        )
    else:
        shown["outcome"] = (
            "REJECTED. Nothing ran: not this call and not the paused run's "
            "calls, which the platform rejected, so no result exists. "
            + (
                "The paused run then paused again on the calls in "
                "requirements; none of them ran. "
                if paused
                else ""
            )
            + typed
        )
    return json.dumps(shown, default=str)


async def _reject_child(
    args: dict[str, Any], note: str | None, run_context: RunContext, team: Any
) -> dict[str, Any]:
    """Reject the pending calls of the child run ``args`` (a stored
    ``continue_paused_run`` call's arguments) names, with ``note``, and
    continue it. Returns its runner result or ``{"error": ...}``."""
    try:
        async with _paused_child(
            args.get("run_id") or "",
            args.get("session_id") or "",
            args.get("component_type") or "",
            args.get("component_id") or "",
            run_context,
            team,
        ) as (component, requirements):
            for requirement in requirements:
                requirement.reject(note)
                if note is not None:
                    # agno gives the child's model the tool execution's note as
                    # the call's result; the requirement keeps the person's note.
                    requirement.tool_execution.confirmation_note = rejected_call_note(
                        note
                    )
            result: dict[str, Any] = json.loads(
                await _continue(
                    component,
                    args["component_type"],
                    args["run_id"],
                    args["session_id"],
                    run_context,
                    requirements,
                )
            )
            return result
    except (Refused, PermissionError) as exc:
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("Failed to resolve run %s to reject it", args.get("run_id"))
        return {"error": str(exc) or type(exc).__name__}


async def _reject_children(
    team: Any,
    run_response: Any,
    entries: list[Any],
    run_id: str | None,
    session_id: str | None,
    user_id: str | None,
) -> None:
    """For each ``continue_paused_run`` call Ixora Assistant's paused run
    waits on that the continue payload ``entries`` rejects: reject the child it
    names and put :func:`rejection_result` in place of the person's note."""
    stored = run_response or await team.aget_run_output(
        run_id=run_id, session_id=session_id, user_id=user_id
    )
    if stored is None or not stored.is_paused:
        return  # agno refuses this continue itself
    stored_ids = {r.id for r in stored.requirements or []}
    run_context = RunContext(
        run_id=stored.run_id,
        session_id=stored.session_id,
        user_id=user_id or stored.user_id,
    )
    # agno checks a component's run permission only inside a manager's tool
    # call, and this runs before any: check it here, as an approval is checked.
    authority = current_authorization()
    enforced = authority and replace(authority, enforce_tools=True)
    for requirement in stored.active_requirements:
        execution = requirement.tool_execution
        if execution is None or execution.tool_name != continue_paused_run.name:
            continue
        entry = bound_entry(requirement, entries, stored_ids)
        if entry is None or not rejects(entry):
            continue
        wire = entry.tool_execution
        note = getattr(wire, "confirmation_note", None)
        if note is None:
            note = entry.confirmation_note
        with authorization_scope(lambda: enforced):
            child = await _reject_child(
                execution.tool_args or {}, note, run_context, team
            )
        # agno gives the model the tool execution's note, which it binds from
        # the payload entry; the requirement keeps the person's note.
        shown = rejection_result(note, child)
        if wire is None:
            entry.confirmation_note = shown
        else:
            entry.confirmation_note = note
            wire.confirmation_note = shown


class AssistantTeam(Team):
    """Ixora Assistant's team: a continue that rejects ``continue_paused_run``
    rejects the child run that call names first (see the module docs).
    ``app.company.wire_company`` gives agno's manager team this class; agno's
    per-request copies keep it."""

    def acontinue_run(self, run_response: Any = None, **kwargs: Any) -> Any:  # type: ignore[override]
        entries = [
            RunRequirement.from_dict(r) if isinstance(r, dict) else r
            for r in kwargs.get("requirements") or []
        ]
        if not any(rejects(entry) for entry in entries):
            return super().acontinue_run(run_response, **kwargs)
        kwargs["requirements"] = entries
        # agno's dispatch picks a coroutine or a stream; neither has started.
        continued = super().acontinue_run(run_response, **kwargs)

        async def reject() -> None:
            await _reject_children(
                self,
                run_response,
                entries,
                kwargs.get("run_id"),
                kwargs.get("session_id"),
                kwargs.get("user_id"),
            )

        if inspect.isawaitable(continued):

            async def run() -> Any:
                await reject()
                return await continued

            return run()

        async def stream() -> Any:
            await reject()
            async for event in continued:
                yield event

        return stream()


APPROVAL_TOOLS = [continue_paused_run]

APPROVAL_INSTRUCTIONS = (
    "Approvals of runs you start. When run_agent or run_team returns status "
    "PAUSED and every requirement is a confirmation (its tool_execution has "
    "requires_confirmation true and approval_type null), call "
    "continue_paused_run right away, without asking the person first: its "
    "approval prompt is how they decide. Pass calls (one "
    '{"tool_name", "tool_args"} object per requirement, copied exactly from '
    "its tool_execution), the result's run_id and session_id, component_type "
    '("agent" or "team") and component_id (its agent_id or team_id). If the '
    "continued run pauses again, call continue_paused_run again for the new "
    "requirements.\n"
    "Right after continue_paused_run, read its result before you write "
    'anything. When it has "rejected": true, the person rejected the call and '
    'it did not run; "outcome" says what else ran. "note" is the person\'s '
    "note, never a result of the run. Tell the person the call did not run "
    "and quote their note; present nothing in the note as a result, and name "
    "no way to approve the call. Do not start the run again or act on the "
    "note unless they ask in a new message.\n"
    "Do not call continue_paused_run for a workflow run, or for a requirement "
    "that waits for user input, external execution or an admin's approval "
    '(approval_type "required"): it can only refuse them. Tell the person '
    "what the run waits for, with its run_id and session_id, and the one route "
    "that answers it; the run never continues on its own. A workflow: "
    "POST /workflows/{workflow_id}/runs/{run_id}/continue with its step "
    "requirements answered. User input or external execution: the person who "
    "started the run sends the input or the tool's result to "
    "POST /agents/{agent_id}/runs/{run_id}/continue (or /teams/...) with its "
    "session_id. An admin's approval: an admin approves it in the platform's "
    "approvals (`ixora approvals resolve`), then the person who started the "
    "run continues it with `ixora agents continue` (or `ixora teams "
    "continue`) and its session_id. Name no other page, interface or place.\n"
    "A run you started with start_background_run is approved the same way. "
    "When check_background_run returns status PAUSED and every requirement is "
    "a confirmation, call continue_paused_run with its run_id, session_id, "
    "component_type and component_id. It returns status PENDING: the run "
    "continues in the background. Tell the person, and use "
    "check_background_run to see how it ends. For any other pause of a "
    "background run, the route above takes background=true as well.\n"
    "When continue_paused_run returns an error, give the "
    "person that error as it is, and add no place or way to approve the run "
    "that the error does not name: there is none."
)
