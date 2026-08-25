"""Unit coverage for the eval harness's HITL confirmation loop.

Drives ``_run_agent`` against a fake agent that pauses the way Agno does —
real ``RunOutput`` / ``RunRequirement`` / ``ToolExecution`` objects, no model
call — to pin the confirm/reject decisions, the kwargs handed to the continue
call, and the ``MAX_CONFIRM_ROUNDS`` cap.

The fake mirrors ``agno.agent._tools.ahandle_tool_call_updates``: a handled
tool gets a result when confirmed and loses ``requires_confirmation`` either
way (``_tools.py:1149-1164``). That flag is what ``RunOutput`` filters on, so
in practice a settled tool drops out of the next round by itself.
"""

from __future__ import annotations

from typing import Any

from agno.models.response import ToolExecution
from agno.run.agent import RunOutput, RunStatus
from agno.run.requirement import RunRequirement

from evals.harness import MAX_CONFIRM_ROUNDS, _run_agent


def _sql_tool(call_id: str, statement: str) -> ToolExecution:
    return ToolExecution(
        tool_call_id=call_id,
        tool_name="validate_and_run_sql",
        tool_args={"statement": statement},
        requires_confirmation=True,
    )


def _other_tool(call_id: str, name: str = "run_cl") -> ToolExecution:
    return ToolExecution(
        tool_call_id=call_id,
        tool_name=name,
        tool_args={"command": "ENDSBS"},
        requires_confirmation=True,
    )


class _PausingAgent:
    """Fake agent that pauses once per batch of tools in ``pauses``.

    Mirrors Agno's shape: requirements are appended in place to one
    ``RunOutput`` (resolved ones stay in ``run.requirements``), and
    ``acontinue_run`` mutates and returns that same run.

    ``settle=False`` suppresses the ``requires_confirmation = False`` writeback,
    modelling an Agno build that leaves the flag set on a handled tool.
    """

    def __init__(
        self, pauses: list[list[ToolExecution]], *, settle: bool = True
    ) -> None:
        self._pauses = list(pauses)
        self._settle = settle
        self.continue_kwargs: list[dict[str, Any]] = []
        self.run = RunOutput(status=RunStatus.paused)

    def _pause_with(self, tools: list[ToolExecution]) -> None:
        if self.run.tools is None:
            self.run.tools = []
        self.run.tools.extend(tools)
        if self.run.requirements is None:
            self.run.requirements = []
        self.run.requirements.extend(RunRequirement(tool_execution=t) for t in tools)
        self.run.status = RunStatus.paused

    def _handle_tool_call_updates(self) -> None:
        """Mirror ``agno.agent._tools.ahandle_tool_call_updates`` case 1."""
        for tool in self.run.tools or []:
            if tool.requires_confirmation is not True:
                continue
            if tool.confirmed is True and tool.result is None:
                tool.result = "executed"
            if self._settle:
                tool.requires_confirmation = False

    async def arun(self, prompt: str, session_id: str | None = None) -> RunOutput:
        self._pause_with(self._pauses.pop(0))
        return self.run

    async def acontinue_run(self, **kwargs: Any) -> RunOutput:
        self.continue_kwargs.append(kwargs)
        self._handle_tool_call_updates()
        if self._pauses:
            self._pause_with(self._pauses.pop(0))
        else:
            self.run.status = RunStatus.completed
        return self.run


async def test_confirms_read_only_sql_and_declines_everything_else() -> None:
    select = _sql_tool("c1", "SELECT * FROM QSYS2.SYSTABLES")
    delete = _sql_tool("c2", "DELETE FROM MYLIB.ORDERS")
    cl = _other_tool("c3")
    agent = _PausingAgent([[select, delete, cl]])

    run, declined = await _run_agent(agent, "list the tables")

    assert select.confirmed is True
    assert delete.confirmed is False
    assert cl.confirmed is False
    assert declined == ["validate_and_run_sql", "run_cl"]
    assert not run.is_paused
    assert run.active_requirements == []


async def test_declined_tool_keeps_agnos_default_rejection_text() -> None:
    """A note passed to ``reject()`` reaches the model verbatim as the
    tool-call error (``_tools.py:869``), so it would alter the prompt of the
    agent being graded. The harness must not set one."""
    delete = _sql_tool("c1", "DELETE FROM MYLIB.ORDERS")
    agent = _PausingAgent([[delete]])

    await _run_agent(agent, "delete the orders")

    assert delete.confirmation_note is None


async def test_continue_run_gets_requirements_and_no_updated_tools() -> None:
    agent = _PausingAgent([[_sql_tool("c1", "SELECT 1 FROM SYSIBM.SYSDUMMY1")]])

    run, _ = await _run_agent(agent, "select one")

    assert len(agent.continue_kwargs) == 1
    kwargs = agent.continue_kwargs[0]
    assert set(kwargs) == {"run_response", "requirements"}
    assert kwargs["run_response"] is run
    # The full requirement list (resolved included) is what Agno expects.
    assert kwargs["requirements"] is run.requirements


async def test_each_tool_is_declined_once_across_rounds() -> None:
    first = _other_tool("c1", "delete_object")
    second = _other_tool("c2", "clear_library")
    agent = _PausingAgent([[first], [second]])

    _, declined = await _run_agent(agent, "clean up the library")

    assert declined == ["delete_object", "clear_library"]
    assert len(agent.continue_kwargs) == 2


async def test_settled_requirement_is_not_re_decided_if_the_flag_survives() -> None:
    """Defence in depth, not a regression guard: Agno clears
    ``requires_confirmation`` on every handled tool, so a settled tool normally
    drops out of the next round on its own. Keying off ``active_requirements``
    (requirement resolution) rather than the tool flag means the accounting
    holds even when it does not.
    """
    first = _other_tool("c1", "delete_object")
    second = _other_tool("c2", "clear_library")
    agent = _PausingAgent([[first], [second]], settle=False)

    _, declined = await _run_agent(agent, "clean up the library")

    assert first.requires_confirmation is True  # the fake left the flag set
    assert declined == ["delete_object", "clear_library"]


async def test_loop_stops_after_max_confirm_rounds() -> None:
    batches = [
        [_other_tool(f"c{i}", f"tool_{i}")] for i in range(MAX_CONFIRM_ROUNDS + 3)
    ]
    agent = _PausingAgent(batches)

    run, declined = await _run_agent(agent, "keep pausing")

    assert len(agent.continue_kwargs) == MAX_CONFIRM_ROUNDS
    assert len(declined) == MAX_CONFIRM_ROUNDS
    assert run.is_paused
