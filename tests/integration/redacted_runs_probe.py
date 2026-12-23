"""Run one agno scenario with tracing on, in a fresh process, and print (as
JSON) every stored row that still holds its ``sensitive: true`` value.

``python tests/integration/redacted_runs_probe.py <scenario> <variant>``, run
by ``test_redacted_runs.py`` with the test database's ``DATABASE_URL``. A real
agno 3.2.1 Agent, Team or Workflow with a scripted model writes through the
redacting main database, and agno's own tracing, set up as the app sets it up
(``app.factory.store_spans_in_batches``: a background thread), stores its
spans. The
tool registers its value exactly as ``IBMiToolkit._run_yaml_tool`` does. A
fresh process per scenario: agno's tracing is process-wide, and a
non-streaming team run moves the current span of the thread that ran it.

Adapted from the F7 coverage review's probes.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import agno.models.base as models_base  # noqa: E402
from agno.agent import Agent  # noqa: E402
from agno.models.base import Model  # noqa: E402
from agno.models.response import ModelResponse  # noqa: E402
from agno.run.base import RunContext, RunStatus  # noqa: E402
from agno.team import Team  # noqa: E402
from agno.tools import Toolkit  # noqa: E402
from opentelemetry import trace  # noqa: E402
from agno.workflow import Step, Workflow  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agents.tools.ibmi.toolkit import _register_sensitive  # noqa: E402
from app.factory import store_spans_in_batches  # noqa: E402
from db import get_postgres_db  # noqa: E402
from vault import redact  # noqa: E402

SPEC = {"parameters": [{"name": "key", "sensitive": True}]}
USER = "mallory"
# agno_spans.span_kind is OpenTelemetry's kind, INTERNAL for each of these.
KIND = "attributes->>'openinference.span.kind'"


class Scripted(Model):
    """Calls the tools of each script step in turn, then answers ``final``."""

    def __init__(
        self, script: list[list[tuple[str, dict[str, Any]]]], final: str = "DONE"
    ) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")
        self.script = script
        self.final = final

    def _next(self) -> ModelResponse:
        if not self.script:
            return ModelResponse(role="assistant", content=self.final)
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": f"call_{uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for name, args in self.script.pop(0)
            ],
        )

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next()

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next()

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


class Hangs(Scripted):
    """Calls the tool, then hangs on the next model call (the client leaves)."""

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        if not self.script:
            await asyncio.sleep(30)
        return self._next()

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        if not self.script:
            await asyncio.sleep(30)
        yield self._next()


class Fails(Scripted):
    """Calls the tool, then the provider fails."""

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        if not self.script:
            raise RuntimeError("provider failed")
        return self._next()


class Keys(Toolkit):
    def __init__(self) -> None:
        super().__init__(
            name="keys",
            tools=[self.lookup, self.change],
            requires_confirmation_tools=["change"],
        )

    def lookup(self, key: str, run_context: RunContext) -> str:
        """Look something up with a key."""
        _register_sensitive(SPEC, {"key": key}, run_context)
        return f"looked up with {key}"

    def change(self, key: str, run_context: RunContext) -> str:
        """Change something with a key."""
        _register_sensitive(SPEC, {"key": key}, run_context)
        return f"changed with {key}"


def _run(component: Any, how: str, session_id: str, **kw: Any) -> Any:
    if how == "run":
        return component.run("go", session_id=session_id, user_id=USER, **kw)
    if how == "run-stream":
        events = component.run(
            "go",
            session_id=session_id,
            user_id=USER,
            stream=True,
            yield_run_output=True,
            **kw,
        )
        return list(events)[-1]
    if how == "arun":
        return asyncio.run(
            component.arun("go", session_id=session_id, user_id=USER, **kw)
        )

    async def streamed() -> Any:
        events = component.arun(
            "go",
            session_id=session_id,
            user_id=USER,
            stream=True,
            yield_run_output=True,
            **kw,
        )
        return [event async for event in events][-1]

    return asyncio.run(streamed())


def _continue(agent: Agent, how: str, paused: Any, session_id: str) -> Any:
    for requirement in paused.active_requirements:
        requirement.confirm()
    args = {
        "run_id": paused.run_id,
        "requirements": paused.requirements,
        "session_id": session_id,
        "user_id": USER,
    }
    if how == "run":
        return agent.continue_run(**args)
    return asyncio.run(agent.acontinue_run(**args))


def scenario(db: Any, name: str, variant: str, secret: str, session_id: str) -> str:
    """Run the scenario; returns the final run status."""
    lookup = [("lookup", {"key": secret})]
    if name == "plain":
        agent = Agent(id="probe", db=db, tools=[Keys()], model=Scripted([lookup]))
        return str(_run(agent, variant, session_id).status)
    if name == "confirmed":  # the sensitive tool itself waits for a confirmation
        agent = Agent(
            id="probe",
            db=db,
            tools=[Keys()],
            model=Scripted([[("change", {"key": secret})]]),
        )
        paused = _run(agent, variant, session_id)
        assert paused.status == RunStatus.paused, paused.status
        return str(_continue(agent, variant, paused, session_id).status)
    if name == "before-pause":  # a read tool takes the value, a write tool pauses
        agent = Agent(
            id="probe",
            db=db,
            tools=[Keys()],
            model=Scripted([lookup, [("change", {"key": "not-secret-1234"})]]),
        )
        paused = _run(agent, variant, session_id)
        assert paused.status == RunStatus.paused, paused.status
        return str(_continue(agent, variant, paused, session_id).status)
    if name == "paused-end":  # a paused run ends without a continue
        agent = Agent(
            id="probe",
            db=db,
            tools=[Keys()],
            model=Scripted([lookup, [("change", {"key": "not-secret-1234"})]]),
        )
        paused = asyncio.run(agent.arun("go", session_id=session_id, user_id=USER))
        assert paused.status == RunStatus.paused, paused.status
        if variant == "patch":  # a status-only terminal write, as the queue's
            db.update_run_in_session(
                session_id, paused.run_id, {"status": "CANCELLED"}, user_id=USER
            )
        else:  # agno's status-only transition (full_run=False)
            from agno.run.status_persist import apersist_run_transition

            paused.status = RunStatus.cancelled
            asyncio.run(
                apersist_run_transition(
                    agent, "agent", session_id, paused, user_id=USER
                )
            )
        return "cancelled"
    if name == "disconnect":
        agent = Agent(id="probe", db=db, tools=[Keys()], model=Hangs([lookup]))
        stream = variant == "stream"

        async def leave() -> None:
            async def consume() -> None:
                if stream:
                    async for _ in agent.arun(
                        "go", session_id=session_id, user_id=USER, stream=True
                    ):
                        pass
                else:
                    await agent.arun("go", session_id=session_id, user_id=USER)

            task = asyncio.create_task(consume())
            for _ in range(250):  # until the tool has run; the model hangs
                await asyncio.sleep(0.02)
                if any(secret in str(entry) for entry in redact._runs.values()):
                    break
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            for _ in range(250):  # agno saves the cancelled run detached
                await asyncio.sleep(0.02)
                if any(status == "CANCELLED" for status, _ in rows(db, session_id)):
                    break

        asyncio.run(leave())
        return "cancelled"
    if name == "background-error":
        agent = Agent(id="probe", db=db, tools=[Keys()], model=Fails([lookup]))

        async def background() -> str:
            first = await agent.arun(
                "go", session_id=session_id, user_id=USER, background=True
            )
            for _ in range(100):
                await asyncio.sleep(0.05)
                run = await agent.aget_run_output(
                    run_id=first.run_id, session_id=session_id
                )
                if run is not None and run.status in (
                    RunStatus.completed,
                    RunStatus.error,
                ):
                    await asyncio.sleep(0.5)
                    return str(run.status)
            return "timeout"

        return asyncio.run(background())
    if name == "team":
        how, store_members, member_db = variant.split(":")
        member = Agent(
            id="member",
            name="member",
            db=db if member_db == "db" else None,
            tools=[Keys()],
            model=Scripted([lookup], final=f"I used {secret}"),
        )
        team = Team(
            id="probe-team",
            members=[member],
            db=db,
            store_member_responses=store_members == "store",
            model=Scripted(
                [
                    [
                        (
                            "delegate_task_to_member",
                            {"member_id": "member", "task": "look it up"},
                        )
                    ]
                ]
            ),
        )
        return str(_run(team, how, session_id).status)
    if name == "workflow":
        how, agent_db = variant.split(":")
        step_agent = Agent(
            id="step-agent",
            name="step-agent",
            db=db if agent_db == "db" else None,
            tools=[Keys()],
            model=Scripted([lookup], final=f"I used {secret}"),
        )
        workflow = Workflow(
            id="probe-wf",
            name="probe-wf",
            db=db,
            steps=[Step(name="s1", agent=step_agent)],
        )
        if how == "run":
            return str(workflow.run("go", session_id=session_id, user_id=USER).status)
        return str(
            asyncio.run(workflow.arun("go", session_id=session_id, user_id=USER)).status
        )
    raise SystemExit(f"unknown scenario {name}")


def rows(db: Any, session_id: str) -> list[tuple[str, bool]]:
    """Each stored run of the session: its status, and whether it holds a mask."""
    with db.db_engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT status, strpos(run_data::text, :mask) > 0 FROM ai.agno_runs "
                "WHERE session_id = :s"
            ),
            {"s": session_id, "mask": redact.MASK},
        ).all()
    return [(status, masked) for status, masked in found]


def leaks(db: Any, secret: str) -> dict[str, list[list[Any]]]:
    """The stored rows that still hold ``secret``, in any form JSON gives it."""
    forms = {
        secret,
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
    }
    params = {f"f{i}": form for i, form in enumerate(sorted(forms))}

    def holding(column: str) -> str:
        return " OR ".join(f"strpos({column}, :{name}) > 0" for name in params)

    span = "attributes::text || coalesce(status_message, '')"
    queries = {
        "runs": "SELECT run_id, status FROM ai.agno_runs "
        f"WHERE {holding('run_data::text')}",
        "tool_spans": "SELECT name FROM ai.agno_spans "
        f"WHERE {KIND} = 'TOOL' AND ({holding(span)})",
        "other_spans": "SELECT name FROM ai.agno_spans "
        f"WHERE {KIND} <> 'TOOL' AND ({holding(span)})",
    }
    with db.db_engine.connect() as conn:
        return {
            key: [list(row) for row in conn.execute(text(query), params).all()]
            for key, query in queries.items()
        }


def main() -> None:
    name, variant = sys.argv[1], sys.argv[2]
    db = get_postgres_db()
    # The instrumentor wraps the model classes it finds in agno.models
    # modules: make the scripted ones such, so they produce model spans.
    for cls in (Scripted, Hangs, Fails):
        setattr(models_base, f"_Probe{cls.__name__}", cls)
    store_spans_in_batches()
    secret, session_id = f"key-{uuid4().hex[:12]}", str(uuid4())
    if variant.endswith(":special"):
        variant, secret = variant.removesuffix(":special"), f'k"\\é-{uuid4().hex[:8]}'
    status = scenario(db, name, variant, secret, session_id)
    assert trace.get_tracer_provider().force_flush()  # type: ignore[attr-defined]
    stored = rows(db, session_id)
    with db.db_engine.connect() as conn:
        tool_spans = conn.execute(
            text(
                f"SELECT count(*) FROM ai.agno_spans WHERE {KIND} = 'TOOL' "
                "AND strpos(attributes::text, :mask) > 0"
            ),
            {"mask": redact.MASK},
        ).scalar_one()
    found = {"status": status, "stored": stored, "masked_tool_spans": tool_spans}
    print(json.dumps({**found, **leaks(db, secret)}))


if __name__ == "__main__":
    main()
