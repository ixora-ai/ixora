"""Runs on agno's durable queue: wait for one, and hand one its answers.

A background run is a row of ``ai.agno_jobs`` (its ticket) that a queue worker
runs. The ticket owns the run until it ends: agno refuses to continue a paused
queued run anywhere else, so the answers go to the ticket and a worker carries
on. Used by the MCP run tools (:mod:`app.mcp_runs`), by agno's continue
service as Ixora wraps it (:mod:`app.run_claims`) and by Ixora Assistant's
approvals (:mod:`app.assistant_approvals`).
"""

from __future__ import annotations

import asyncio
from typing import Any

from agno.agent import Agent
from agno.os.job_queue import (
    acontinue_via_queue,
    get_active_queue_worker,
    payload_is_queueable,
)
from agno.run.base import RunStatus
from agno.team import Team

#: How long an MCP call waits for a run before it answers "still running".
#: Below the shortest tool timeout met in a client (Langflow's 30 seconds).
WAIT_SECONDS = 20.0
_FIRST_POLL_SECONDS = 0.1
_SLOWEST_POLL_SECONDS = 1.0

_BUSY_TICKET = ("queued", "running")
_LIVE_RUN = (RunStatus.pending.value, RunStatus.running.value)

#: Runs that agno's continue service is continuing in this process. agno leaves
#: such a run stored as PAUSED until it stops again.
CONTINUING: set[str] = set()


class RunNotFound(Exception):
    """No stored run and no ticket has the id."""


class ContinueRefused(Exception):
    """A continue that was not applied. The message starts with the error id,
    as an MCP tool error shows it."""

    def __init__(self, error_id: str, detail: str) -> None:
        super().__init__(f"{error_id}: {detail}")
        self.error_id = error_id
        self.detail = detail


def is_live(status: Any) -> bool:
    """Whether a run status says the run has not stopped yet."""
    return str(getattr(status, "value", status) or "").upper() in _LIVE_RUN


async def ticket_status(run_id: str) -> str | None:
    """The status of the run's ticket, or None when the run has none."""
    worker = get_active_queue_worker()
    job = await worker.store.get_job(run_id) if worker is not None else None
    return job.get("status") if job else None


async def settled(
    component: Agent | Team,
    run_id: str,
    session_id: str | None,
    user_id: str | None,
    wait: float | None = None,
) -> Any | None:
    """The stored run once it has stopped (ended or paused), or None when it is
    still going after ``wait`` seconds (:data:`WAIT_SECONDS`).

    A run has stopped when its ticket has too: a worker stores the pause just
    before it parks the ticket, and only a parked ticket takes answers. A run
    in :data:`CONTINUING` has not stopped, whatever its stored status.
    """
    loop = asyncio.get_running_loop()
    end = loop.time() + (WAIT_SECONDS if wait is None else wait)
    pause = _FIRST_POLL_SECONDS
    while True:
        busy = run_id in CONTINUING or await ticket_status(run_id) in _BUSY_TICKET
        run = await component.aget_run_output(
            run_id=run_id,
            session_id=session_id,
            user_id=user_id,
        )
        if run is None and not busy:
            raise RunNotFound(f"Run {run_id!r} not found in session {session_id!r}")
        if run is not None and not busy and not is_live(run.status):
            return run
        left = end - loop.time()
        if left <= 0:
            return None
        await asyncio.sleep(min(pause, left))
        pause = min(pause * 2, _SLOWEST_POLL_SECONDS)


async def hand_over_answers(
    component: Agent | Team, run_id: str, requirements: list[Any]
) -> bool:
    """Give the answered ``requirements`` of a paused run to its ticket, and
    return True; False when no ticket owns the run, so it continues here. The
    ticket carries the current caller's authority to the worker. Raises
    :class:`ContinueRefused` when the ticket did not take the answers."""
    worker = get_active_queue_worker()
    if worker is None:
        return False
    # The shapes agno's agent and team continue routes give the ticket.
    team = isinstance(component, Team)
    payload: dict[str, Any] = (
        {"requirements": [r.to_dict() for r in requirements]}
        if team
        else {"updated_tools": [r.tool_execution.to_dict() for r in requirements]}
    )
    if not payload_is_queueable(payload):
        raise ContinueRefused(
            "run_answers_invalid",
            "The answered calls cannot be stored on the run's queue.",
        )
    continued = await acontinue_via_queue(
        worker,
        run_id,
        payload,
        component_type="team" if team else "agent",
        component_id=str(component.id),
    )
    if continued is None:
        return False
    outcome = continued.get("outcome")
    if outcome == "queued":
        return True
    if outcome == "settling":
        raise ContinueRefused(
            "run_running", "The run is between two steps. Try again in a moment."
        )
    if outcome == "attach":
        raise ContinueRefused(
            "run_continue_in_progress",
            "Another continue of this run was accepted first; this one was not "
            "applied. Read the run when it finishes.",
        )
    raise ContinueRefused(
        "run_not_continuable",
        f"The run cannot be continued (its queue status: {outcome}).",
    )
