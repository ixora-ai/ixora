"""The run check every manifest agent runs as a pre-hook
(:func:`runtime.override.pre_hook`), on agno's own run loop: a run that does
not pass the run guard (a Slack message, a run started in the process) is
refused by it before any tool call, and an overridden run keeps its marker
through an approval pause. Also the boot check on hooks and the audit
fields' caller (:mod:`runtime.audit`)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.db.in_memory import InMemoryDb
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.base import RunStatus
from agno.tools import Toolkit

import runtime.guard as guard_mod
import runtime.override as override_mod
from app.errors import ApiError
from auth.context import current_principal
from auth.principals import Principal

DEVUSER = Principal(uuid4(), "devuser", "member", False)
CONFIG = {"metadata": {"ixora": {"managed_by": "manifest"}}, "dependencies": {}}


class _Scripted(Model):
    """Calls ``lookup`` once, then answers ``DONE``."""

    def __init__(self) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")
        self.turns = 0

    def _next(self) -> ModelResponse:
        self.turns += 1
        if self.turns > 1:
            return ModelResponse(role="assistant", content="DONE")
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": json.dumps({})},
                }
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


class _Lookup(Toolkit):
    """One tool that pauses for approval, and records the run's metadata."""

    def __init__(self, seen: list[Any]) -> None:
        self.seen = seen
        super().__init__(
            name="lookup", tools=[self.lookup], requires_confirmation_tools=["lookup"]
        )

    def lookup(self, run_context: Any) -> str:
        """Look something up."""
        self.seen.append(dict(run_context.metadata or {}))
        return "found"


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    stored: dict[str, Any] = {}

    def record(run_id: str, route: override_mod.RunRoute) -> None:
        stored[run_id] = route

    monkeypatch.setattr(override_mod, "record", record)
    monkeypatch.setattr(guard_mod, "connection_refusal", lambda *a: None)
    return stored


def _agent(seen: list[Any], db: Any = None) -> Agent:
    return Agent(
        id="probe",
        model=_Scripted(),
        tools=[_Lookup(seen)],
        db=db,
        metadata={"ixora": {"managed_by": "manifest"}},
        pre_hooks=[override_mod.pre_hook("probe", CONFIG)],
        telemetry=False,
    )


def test_the_marker_is_kept_through_an_approval_pause(rows: dict[str, Any]) -> None:
    """agno stores the run context's metadata with the run: after a pause
    the stored run, and the continued call, still carry the marker."""
    seen: list[Any] = []
    db = InMemoryDb()
    agent = _agent(seen, db)
    route = override_mod.RunRoute("probe", {"system": uuid4()}, DEVUSER)

    async def run() -> Any:
        token = override_mod.run_route.set(route)
        try:
            return await agent.arun("hi", session_id="s1")
        finally:
            override_mod.run_route.reset(token)

    paused = asyncio.run(run())
    assert paused.status == RunStatus.paused
    assert rows[paused.run_id] is route
    stored = agent.get_session("s1").get_run(paused.run_id)  # type: ignore[union-attr]
    assert stored.metadata[override_mod.OVERRIDE_MARKER] is True

    for requirement in paused.active_requirements:
        requirement.confirm()

    async def resume() -> Any:
        # Another request: the route is gone; the row and the marker stay.
        return await agent.acontinue_run(
            run_id=paused.run_id,
            session_id="s1",
            requirements=paused.requirements,
        )

    done = asyncio.run(resume())
    assert done.status == RunStatus.completed
    assert seen == [{**seen[0], override_mod.OVERRIDE_MARKER: True}]


def test_a_run_that_skips_the_guard_is_refused_by_the_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Slack run never passes the run guard: the pre-hook refuses an agent
    whose connection's owner is disabled, and the run ends with the message
    before any tool call."""
    refusal = ApiError(
        409,
        "connection_owner_disabled",
        "probe: source 'system' runs on bob's connection prod, and bob is "
        "disabled (connection_owner_disabled).",
    )
    monkeypatch.setattr(guard_mod, "connection_refusal", lambda *a: refusal)
    seen: list[Any] = []
    output = asyncio.run(_agent(seen).arun("hi"))
    assert output.status == RunStatus.error
    assert "bob is disabled" in str(output.content)
    assert seen == []


def test_a_route_for_another_agent_records_nothing(rows: dict[str, Any]) -> None:
    hook = override_mod.pre_hook("probe", CONFIG)
    token = override_mod.run_route.set(
        override_mod.RunRoute("other", {"system": uuid4()}, DEVUSER)
    )
    try:
        context = SimpleNamespace(run_id="r1", metadata={})
        hook(run_context=context)
    finally:
        override_mod.run_route.reset(token)
    assert rows == {}
    assert context.metadata == {}


def test_the_boot_stops_when_hooks_run_in_the_background() -> None:
    with pytest.raises(RuntimeError, match="run_hooks_in_background"):
        override_mod.check_hooks_blocking(SimpleNamespace(run_hooks_in_background=True))
    override_mod.check_hooks_blocking(SimpleNamespace(run_hooks_in_background=False))


@pytest.mark.parametrize(
    ("principal", "caller"),
    [
        (DEVUSER, "devuser"),
        (Principal(DEVUSER.id, "devuser", "member", False, via="sa:ci"), "sa:ci"),
        (
            Principal(DEVUSER.id, "devuser", "member", False, via="__scheduler__"),
            "__scheduler__",
        ),
    ],
)
def test_the_caller_names_who_the_call_acts_for(
    principal: Principal, caller: str
) -> None:
    from runtime.audit import caller_name

    token = current_principal.set(principal)
    try:
        assert caller_name() == caller
    finally:
        current_principal.reset(token)


def test_trace_nodes_show_the_ixora_fields() -> None:
    from datetime import datetime

    from agno.os.routers.traces.schemas import TraceNode

    from runtime.audit import install

    install()
    install()  # once only
    span = SimpleNamespace(
        span_id="s",
        name="run_sql",
        attributes={
            "openinference.span.kind": "TOOL",
            "tool.name": "run_sql",
            "ixora.via": "override",
            "ixora.caller": "devuser",
        },
        status_code="OK",
        status_message=None,
        duration_ms=3,
        start_time=datetime.now(),
        end_time=datetime.now(),
    )
    node = TraceNode.from_span(span)
    assert node.extra_data == {"ixora.via": "override", "ixora.caller": "devuser"}
    assert node.metadata == {"tool_name": "run_sql"}
