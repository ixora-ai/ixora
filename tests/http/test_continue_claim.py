"""Two continues of one paused run that arrive together run its confirmed
calls once (``app.run_claims``), on the app ``app.factory.create_agent_os``
builds in token mode with Company on, and scripted models.

The child agent ``ibmi-agent`` has a confirmation-required tool that holds
each call until the test lets it go, so a second continue arrives while the
first is executing the call.

- REST: a second continue of the same agent or team run, streamed or not, is
  refused with 409 ``run_continue_in_progress`` and runs nothing.
- Ixora Assistant: two approvals of one ``continue_paused_run`` prompt run
  the child's call once; two prompts that name the same child, approved or
  rejected together, continue it once, and the other reads the refusal.
- MCP: a second ``continue_run`` of the same run is a tool error.
- The claim ends with its continue (a failed one included), it is never
  taken for another caller's run, and a continue that answers requirements of
  a RUNNING run is refused.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.tools import tool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import text

import app.run_claims as run_claims
import runtime.guard
import runtime.models as models_mod
from auth.principals import Principal
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_assistant_approvals import (
    DELETE,
    MEMBER,
    RUN_CHILD,
    _approve_last,
    _Driven,
    _os,
    _run,
    _script,
    _unresolved,
)
from tests.http.test_company import COMPANY

OTHER = Principal(uuid4(), "otheruser", "member", False, credential_id=str(uuid4()))
_IN_PROGRESS = "is already being continued by another request"


class _Gate:
    """Holds each call of the gated tool until :meth:`open`; counts the calls
    that got in."""

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.released = threading.Event()

    def wait_inside(self) -> None:
        assert self.entered.acquire(timeout=10), "no call entered the tool"

    def open(self) -> None:
        self.released.set()


@pytest.fixture
def gate() -> _Gate:
    return _Gate()


@pytest.fixture
def ran() -> list[str]:
    return []


@pytest.fixture
def child(gate: _Gate, ran: list[str]) -> Agent:
    @tool(requires_confirmation=True)
    async def run_sql(statement: str) -> str:
        """Run one SQL statement."""
        ran.append(statement)
        gate.entered.release()
        await asyncio.to_thread(gate.released.wait, 10)
        return f"ran: {statement}"

    return Agent(id="ibmi-agent", name="ibmi-agent", tools=[run_sql])


@pytest.fixture
def app(
    build: Callable[..., FastAPI], child: Agent, monkeypatch: pytest.MonkeyPatch
) -> FastAPI:
    monkeypatch.setattr(models_mod, "_followers", [])
    # The child has no profile slots; the run guard's bindings are not under test.
    monkeypatch.setattr(runtime.guard, "_run_refusal", lambda *_: None)
    built = build(agents=[child], **COMPANY)
    built.state.internal_service_token = INTERNAL_TOKEN
    return built


def _together(
    gate: _Gate, first: Callable[[], Any], second: Callable[[], Any]
) -> tuple[Any, Any]:
    """Send ``first``; once its call is inside the tool, send ``second``, and
    let the tool go once ``second`` has answered or got into the tool too."""
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(first)
        gate.wait_inside()
        b = pool.submit(second)
        deadline = time.monotonic() + 10
        while not b.done() and time.monotonic() < deadline:
            if gate.entered.acquire(timeout=0.05):
                break
        gate.open()
        return a.result(timeout=20), b.result(timeout=20)


def _paused_agent_run(app: FastAPI, headers: dict[str, str]) -> dict[str, Any]:
    [served] = [a for a in _os(app).agents or [] if a.id == "ibmi-agent"]
    served.model = _Driven([[("run_sql", {"statement": DELETE})]])  # type: ignore[union-attr]
    response = TestClient(app).post(
        "/agents/ibmi-agent/runs",
        data={"message": "clean up the orders", "stream": "false"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    paused: dict[str, Any] = response.json()
    assert paused["status"] == "PAUSED", paused
    return paused


def _confirm_agent(
    app: FastAPI,
    headers: dict[str, str],
    paused: dict[str, Any],
    stream: bool = False,
    tools: str | None = None,
) -> Callable[[], Response]:
    if tools is None:
        tools = json.dumps(
            [
                {**t, "confirmed": True}
                for t in paused["tools"]
                if t.get("requires_confirmation")
            ]
        )

    def send() -> Response:
        return TestClient(app).post(
            f"/agents/ibmi-agent/runs/{paused['run_id']}/continue",
            data={
                "tools": tools,
                "session_id": paused["session_id"],
                "stream": str(stream).lower(),
            },
            headers=headers,
        )

    return send


def _decide_team(
    app: FastAPI,
    headers: dict[str, str],
    paused: dict[str, Any],
    confirmed: bool = True,
) -> Callable[[], Response]:
    requirements = [{**r, "confirmation": confirmed} for r in _unresolved(paused)]

    def send() -> Response:
        return TestClient(app).post(
            f"/teams/superagent/runs/{paused['run_id']}/continue",
            data={
                "requirements": json.dumps(requirements),
                "session_id": paused["session_id"],
                "stream": "false",
            },
            headers=headers,
        )

    return send


def _refused(response: Response, error_id: str) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["error_id"] == error_id


# --------------------------------------------------------------------------
# REST continue routes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("stream", [False, True])
def test_two_continues_of_one_paused_agent_run_run_its_call_once(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str], stream: bool
) -> None:
    member = callers.headers(MEMBER)
    paused = _paused_agent_run(app, member)
    send = _confirm_agent(app, member, paused, stream)

    first, second = _together(gate, send, send)

    assert first.status_code == 200, first.text
    assert ran == [DELETE]
    _refused(second, "run_continue_in_progress")
    assert _IN_PROGRESS in second.json()["detail"]


def test_two_approvals_of_one_continue_paused_run_prompt_run_the_child_call_once(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)
    _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    send = _decide_team(app, member, paused)

    first, second = _together(gate, send, send)

    assert first.status_code == 200, first.text
    assert ran == [DELETE]
    _refused(second, "run_continue_in_progress")


def test_a_claim_ends_with_its_continue_even_a_failed_one(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str]
) -> None:
    """A continue agno refuses releases the claim, so the next one runs; a
    repeat after the run finished is agno's to answer, and runs nothing."""
    gate.open()
    member = callers.headers(MEMBER)
    paused = _paused_agent_run(app, member)

    malformed = _confirm_agent(app, member, paused, tools="[not json")()
    assert malformed.status_code == 400, malformed.text
    assert _confirm_agent(app, member, paused)().status_code == 200
    assert _confirm_agent(app, member, paused)().status_code == 200
    assert ran == [DELETE]


def test_another_callers_continue_is_left_to_agno(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str]
) -> None:
    """While the owner's continue holds the claim, another caller's continue
    of the run is not refused by the claim (which would tell them the run
    exists): agno refuses it."""
    member, other = callers.headers(MEMBER), callers.headers(OTHER)
    paused = _paused_agent_run(app, member)

    first, second = _together(
        gate,
        _confirm_agent(app, member, paused),
        _confirm_agent(app, other, paused),
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 404, second.text
    assert ran == [DELETE]


def test_answering_a_running_run_is_refused(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str]
) -> None:
    """A background continue keeps running after its client leaves, and its
    claim ends with the request; the run row reads RUNNING meanwhile."""
    gate.open()
    member = callers.headers(MEMBER)
    paused = _paused_agent_run(app, member)
    db = run_claims.get_postgres_db()
    with db.db_engine.begin() as connection:
        connection.execute(
            text(
                f"UPDATE {db.runs_table_name} SET status = 'RUNNING' WHERE run_id = :id"
            ),
            {"id": paused["run_id"]},
        )

    _refused(_confirm_agent(app, member, paused)(), "run_running")
    assert ran == []


# --------------------------------------------------------------------------
# Ixora Assistant (continue_paused_run)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("confirmed", [True, False])
def test_two_prompts_for_the_same_child_continue_it_once(
    app: FastAPI, callers: Callers, gate: _Gate, ran: list[str], confirmed: bool
) -> None:
    """Two runs of one chat each wait on continue_paused_run for the same
    child. Approving the first and, together, approving or rejecting the
    second: the second finds the child claimed and does nothing to it."""
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[
            RUN_CHILD,
            _approve_last("run_agent"),
            _approve_last("run_agent"),
        ],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    first_prompt = _run(app, member)
    second_prompt = _run(app, member, session_id=first_prompt["session_id"])

    first, second = _together(
        gate,
        _decide_team(app, member, first_prompt),
        _decide_team(app, member, second_prompt, confirmed=confirmed),
    )

    assert first.status_code == 200 and second.status_code == 200
    assert ran == [DELETE]
    shown = [
        json.loads(content)
        for name, content in model.results
        if name == "continue_paused_run"
    ]
    refused = [s for s in shown if _IN_PROGRESS in s.get("error", "")]
    assert len(refused) == 1, shown
    assert refused[0].get("rejected") is (None if confirmed else True)


# --------------------------------------------------------------------------
# MCP continue_run
# --------------------------------------------------------------------------

_MCP_JSON = {"Accept": "application/json, text/event-stream"}


class _Mcp:
    """A JSON-RPC session on ``/mcp`` for one caller."""

    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client, self.headers = client, headers
        initialized = self._post(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
            1,
        )
        assert initialized.status_code == 200, initialized.text
        self.headers = {
            **headers,
            "mcp-session-id": initialized.headers["mcp-session-id"],
        }
        self._post("notifications/initialized", {}, None)

    def _post(self, method: str, params: dict[str, Any], id: int | None) -> Response:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if id is not None:
            body["id"] = id
        return self.client.post(
            "/mcp", json=body, headers={**_MCP_JSON, **self.headers}
        )

    def call(self, tool_name: str, id: int, **arguments: Any) -> dict[str, Any]:
        """The ``tools/call`` result."""
        response = self._post(
            "tools/call", {"name": tool_name, "arguments": arguments}, id
        )
        assert response.status_code == 200, response.text
        payload = response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            payload = next(
                line.removeprefix("data: ")
                for line in payload.splitlines()
                if line.startswith("data: ")
            )
        result: dict[str, Any] = json.loads(payload)["result"]
        return result


def test_two_mcp_continues_of_one_paused_run_run_its_call_once(
    build: Callable[..., FastAPI],
    child: Agent,
    callers: Callers,
    gate: _Gate,
    ran: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(models_mod, "_followers", [])
    monkeypatch.setattr(runtime.guard, "_run_refusal", lambda *_: None)
    app = build(agents=[child])
    member = callers.headers(MEMBER)
    paused = _paused_agent_run(app, member)
    requirements = [{**r, "confirmation": True} for r in paused["requirements"]]

    with TestClient(app) as client:
        mcp = _Mcp(client, member)

        def send(id: int) -> Callable[[], dict[str, Any]]:
            return lambda: mcp.call(
                "continue_run",
                id,
                run_id=paused["run_id"],
                session_id=paused["session_id"],
                agent_id="ibmi-agent",
                requirements=requirements,
            )

        first, second = _together(gate, send(2), send(3))

    assert not first.get("isError"), first
    assert ran == [DELETE]
    assert second["isError"] is True
    [part] = second["content"]
    assert part["text"].startswith("run_continue_in_progress: ")
    assert _IN_PROGRESS in part["text"]
