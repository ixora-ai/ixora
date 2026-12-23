"""The runs of a published tool, with a client on protocol 2026-07-28: what
:mod:`tests.integration.test_mcp_runs` checks for ``run_agent`` holds for a
tool that runs one agent or team, the built-in tools on or off.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.mcp_tools.server import PUBLISHED_INSTRUCTIONS
from app.mcp_tools.service import RUN_TOOLS
from tests.integration.test_mcp_runs import (  # noqa: F401
    RAN,
    RELEASE,
    SLOW_SECONDS,
    SQL,
    McpClient,
    Serve,
    _ref,
    _settle,
    _yes,
    serve,
)

TOOLS = [("write-report", {"agent_id": "writer"}), ("ask-crew", {"team_id": "crew"})]


def _publish(http: TestClient, key: str, *, builtin: bool) -> None:
    token = http.post("/auth/token", headers={"Authorization": f"Bearer {key}"})
    headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
    for name, ids in TOOLS:
        ((owner, component_id),) = ids.items()
        added = http.post(
            "/mcp-tools",
            json={
                "kind": owner.removesuffix("_id"),
                "component_id": component_id,
                "name": name,
                "description": "Writes.",
            },
            headers=headers,
        )
        assert added.status_code == 201, added.text
    switched = http.put(
        "/mcp-tools:builtin", json={"enabled": builtin}, headers=headers
    )
    assert switched.status_code == 204, switched.text


@pytest.mark.parametrize("queue", [True, False], ids=["queue", "in-process"])
def test_a_published_tool_runs_as_run_agent_does(serve: Serve, queue: bool) -> None:  # noqa: F811
    with serve(queue) as (http, key, _):
        _publish(http, key, builtin=False)
        client = McpClient(http, key)
        for name, ids in TOOLS:
            RAN.clear()
            assert client.call(name, message="hello")["content"] == "ANSWER"

            RELEASE.clear()
            run = client.call(name, message="held")
            assert run["status"] == "RUNNING"
            RELEASE.set()
            assert _settle(client, run, ids)["content"] == "ANSWER"

            began = time.monotonic()
            whole = client.call(name, message="slow", background=False)
            assert whole["status"] == "COMPLETED"
            assert time.monotonic() - began >= SLOW_SECONDS

            paused = _settle(client, client.call(name, message="write"), ids)
            assert paused["status"] == "PAUSED"
            assert SQL in paused["content"]
            done = client.call(
                "continue_run", requirements=_yes(paused), **_ref(paused, ids)
            )
            done = _settle(client, done, ids)
            assert (done["status"], done["content"]) == ("COMPLETED", "ANSWER")
            assert RAN == [SQL]


def test_the_switch_changes_what_a_client_discovers(serve: Serve) -> None:  # noqa: F811
    with serve() as (http, key, _):
        client = McpClient(http, key)
        names = {t["name"] for t in client.rpc("tools/list")["tools"]}
        before = client.rpc("server/discover")["instructions"]
        assert "run_agent" in names and before != PUBLISHED_INSTRUCTIONS

        _publish(http, key, builtin=False)
        published = {name for name, _ in TOOLS}
        listed = {t["name"] for t in client.rpc("tools/list")["tools"]}
        assert listed == published | RUN_TOOLS
        assert client.rpc("server/discover")["instructions"] == PUBLISHED_INSTRUCTIONS


def test_a_client_that_can_ask_answers_a_published_tool(serve: Serve) -> None:  # noqa: F811
    arguments = {"message": "write"}
    with serve() as (http, key, _):
        _publish(http, key, builtin=False)
        client = McpClient(http, key, asks=True)
        asked = client.rpc("tools/call", name="write-report", arguments=arguments)
        assert asked["resultType"] == "input_required", asked
        ((question, request),) = asked["inputRequests"].items()
        assert SQL in json.dumps(request)
        yes = {question: {"action": "accept", "content": {"confirm": True}}}
        for _ in range(2):  # a client may send its answer twice
            answered = client.rpc(
                "tools/call",
                name="write-report",
                arguments=arguments,
                inputResponses=yes,
            )
            assert answered["structuredContent"]["status"] == "COMPLETED", answered
        assert RAN == [SQL]


def test_a_client_with_tasks_gets_a_published_agent_as_a_task(serve: Serve) -> None:  # noqa: F811
    with serve() as (http, key, _):
        _publish(http, key, builtin=True)
        client = McpClient(http, key, tasks=True)
        task = client.rpc(
            "tools/call", name="write-report", arguments={"message": "slow"}
        )
        for _ in range(100):
            state = client.rpc("tasks/get", taskId=task["taskId"])
            if state["status"] == "completed":
                break
            time.sleep(0.1)
        assert state["result"]["structuredContent"]["content"] == "ANSWER"
        # agno runs no team as a task: the call itself answers.
        assert client.call("ask-crew", message="hello")["content"] == "ANSWER"
