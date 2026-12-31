"""A team member continued after an approval keeps the team's session state."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from agno.agent import Agent
from agno.db.in_memory import InMemoryDb
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.base import RunContext
from agno.team import Team
from agno.tools import tool

import app._member_state  # noqa: F401


class Script(Model):
    """Plays its turns in order; each is a tool call or the final text."""

    def __init__(self, *turns: tuple[str, dict[str, Any]] | str) -> None:
        super().__init__(id="script", name="script", provider="test")
        self.turns = list(turns)

    def _next(self) -> ModelResponse:
        turn = self.turns.pop(0) if self.turns else "done"
        if isinstance(turn, str):
            return ModelResponse(role="assistant", content=turn)
        name, args = turn
        call = {
            "id": f"call-{name}-{len(self.turns)}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        return ModelResponse(role="assistant", tool_calls=[call])

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        yield self._next()

    async def ainvoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        yield self._next()

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
        return response

    def _parse_provider_response_delta(self, response: Any) -> Any:
        return response


def _team(seen: list[tuple[str, list[str]]], nested: bool) -> Team:
    @tool
    def describe(name: str, run_context: RunContext) -> str:
        """Describe a tool."""
        state = run_context.session_state
        assert state is not None
        state["described"] = [*state.get("described", []), name]
        return "ok"

    @tool(requires_confirmation=True)
    def write(name: str, run_context: RunContext) -> str:
        """Change data."""
        seen.append(
            (name, list((run_context.session_state or {}).get("described", [])))
        )
        return "written"

    db = InMemoryDb()
    member: Agent | Team = Agent(
        id="worker",
        name="Worker",
        model=Script(
            ("describe", {"name": "a"}),
            ("write", {"name": "a"}),
            ("describe", {"name": "b"}),
            ("write", {"name": "b"}),
            "finished",
        ),
        tools=[describe, write],
        db=db,
        telemetry=False,
    )
    leaders = ("inner", "outer") if nested else ("outer",)
    for leader in leaders:
        member = Team(
            id=leader,
            name=leader,
            model=Script(
                (
                    "delegate_task_to_member",
                    {"member_id": member.id, "task": "write a, then b"},
                ),
            ),
            members=[member],
            db=db,
            telemetry=False,
        )
    assert isinstance(member, Team)
    return member


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_a_continued_member_keeps_the_state(stream: bool, nested: bool) -> None:
    """Both approved writes see what was described, across two pauses."""
    seen: list[tuple[str, list[str]]] = []
    team = _team(seen, nested)

    async def drive() -> Any:
        run: Any = await team.arun("go", session_id="s1")
        for _ in range(2):
            assert run.is_paused
            for requirement in run.active_requirements:
                requirement.confirm()
            args: dict[str, Any] = {
                "run_id": run.run_id,
                "session_id": "s1",
                "requirements": run.requirements,
            }
            if stream:
                async for event in team.acontinue_run(
                    **args, stream=True, yield_run_output=True
                ):
                    run = event
            else:
                run = await team.acontinue_run(**args)
        return run

    run = asyncio.run(drive())
    assert not run.is_paused
    assert seen == [("a", ["a"]), ("b", ["a", "b"])]


def test_a_failed_continue_leaves_nothing_to_another_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The state of a continue that failed does not reach the context's next run."""
    from agno.team import _run as team_run

    seen: list[tuple[str, list[str]]] = []
    failing = _team(seen, nested=False)
    other = _team(seen, nested=False)

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("stopped midway")

    async def stream(team: Team, run: Any, session_id: str) -> None:
        for requirement in run.active_requirements:
            requirement.confirm()
        async for _ in team.acontinue_run(
            run_id=run.run_id,
            session_id=session_id,
            requirements=run.requirements,
            stream=True,
        ):
            pass

    async def drive() -> None:
        paused = await failing.arun("go", session_id="s1")
        with monkeypatch.context() as patch:
            patch.setattr(team_run, "_replace_member_response", fail)
            try:
                await stream(failing, paused, "s1")
            except RuntimeError:
                pass
        assert app._member_state._continuing.get()  # the entry is left behind
        member = other.members[0]
        assert isinstance(member, Agent)
        member.team_id = "outer"
        from agno.agent._storage import load_session_state
        from agno.session import AgentSession

        fresh = AgentSession(session_id="s2", session_data={})
        assert load_session_state(member, session=fresh, session_state={}) == {}

    asyncio.run(drive())
