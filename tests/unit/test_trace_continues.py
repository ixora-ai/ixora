"""A continued run opens a root span with the run's id and user, as a run
does (``runtime.audit.trace_continues``)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.agent import _run as agent_run
from agno.team import _run as team_run
from openinference.instrumentation.agno import AgnoInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from runtime import audit


def _continue(agent: Any, run_response: Any, session: Any, user_id: str) -> Any:
    return run_response


async def _acontinue(
    agent: Any, run_response: Any, session_id: str, user_id: str
) -> Any:
    return run_response


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    for module in (agent_run, team_run):
        for name in audit.CONTINUES:  # each is put back after the test
            monkeypatch.setattr(module, name, getattr(module, name))
        monkeypatch.setattr(module, "_continue_run", _continue)
        monkeypatch.setattr(module, "_acontinue_run", _acontinue)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    instrumentor = AgnoInstrumentor()
    instrumentor.instrument(tracer_provider=provider)
    try:
        audit.trace_continues()
        yield exporter
    finally:
        instrumentor.uninstrument()


def test_a_continue_opens_a_root_span_with_the_run_id_and_user(
    spans: InMemorySpanExporter,
) -> None:
    agent = Agent(name="Shop Agent")
    output = SimpleNamespace(run_id="run-1", content="done")
    session = SimpleNamespace(session_id="s-1")

    agent_run._continue_run(agent, output, session=session, user_id="devuser")
    asyncio.run(
        agent_run._acontinue_run(agent, output, session_id="s-1", user_id="devuser")
    )

    roots = spans.get_finished_spans()
    assert len(roots) == 2
    for span in roots:
        assert span.parent is None
        attributes = dict(span.attributes or {})
        assert attributes["agno.run.id"] == "run-1"
        assert attributes["user.id"] == "devuser"
        assert attributes["session.id"] == "s-1"


def test_the_boot_stops_when_a_continue_function_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(team_run, "_acontinue_run_stream")
    with pytest.raises(RuntimeError, match="_acontinue_run_stream"):
        audit.trace_continues()
