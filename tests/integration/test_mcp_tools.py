"""Agents and teams published as MCP tools, on the real app with sign-in on
(the cast of :mod:`tests.integration.test_service_account_reach`): who
publishes one, who sees and runs it, and what the built-in switch leaves.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.mcp_tools.server import PUBLISHED_INSTRUCTIONS
from app.mcp_tools.service import RUN_TOOLS
from tests.integration.test_service_account_reach import (  # noqa: F401
    _component,
    _Mcp,
    _rows,
    _text,
    cast,
    served,
)

Headers = dict[str, str]


@pytest.fixture
def add(cast: SimpleNamespace) -> Callable[..., Any]:  # noqa: F811
    def _add(headers: Headers, component_id: str, **body: Any) -> Any:
        return cast.client.post(
            "/mcp-tools",
            json={
                "kind": "agent",
                "component_id": component_id,
                "description": "Answers questions.",
                **body,
            },
            headers=headers,
        )

    return _add


def _names(cast: SimpleNamespace, headers: Headers) -> set[str]:  # noqa: F811
    return {t["name"] for t in _tools(cast, headers)}


def _tools(cast: SimpleNamespace, headers: Headers) -> list[dict[str, Any]]:  # noqa: F811
    response = _Mcp(cast.client, headers)._post("tools/list", {})
    body = response.text
    if response.headers["content-type"].startswith("text/event-stream"):
        body = [ln[6:] for ln in body.splitlines() if ln.startswith("data: ")][-1]
    tools: list[dict[str, Any]] = json.loads(body)["result"]["tools"]
    return tools


def _switch(cast: SimpleNamespace, enabled: bool) -> None:  # noqa: F811
    response = cast.client.put(
        "/mcp-tools:builtin", json={"enabled": enabled}, headers=cast.admin
    )
    assert response.status_code == 204, response.text


def _error(response: Any, status: int, error_id: str) -> None:
    assert (response.status_code, response.json().get("error_id")) == (status, error_id)


def test_a_published_agent_is_a_live_tool_for_who_may_run_it(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
) -> None:
    before = _names(cast, cast.portal)
    assert add(cast.devuser, "order-status", name="orders").status_code == 201
    team = add(cast.devuser, "order-team", kind="team")
    assert team.json()["name"] == "order-team"
    assert add(cast.devuser2, "other-agent").status_code == 201

    # The portal's role runs one agent and one team; a member's runs all.
    assert _names(cast, cast.portal) - before == {"orders", "order-team"}
    assert _names(cast, cast.devuser) - before == {
        "orders",
        "order-team",
        "other-agent",
    }
    portal = _Mcp(cast.client, cast.portal)
    assert "ECHO" in _text(portal.call("orders", message="hi"))
    assert "ECHO" in _text(portal.call("order-team", message="hi"))
    refused = portal.call("other-agent", message="hi")
    assert refused["isError"] and "Unknown tool" in _text(refused)
    listed = cast.client.get("/mcp-tools", headers=cast.portal).json()["tools"]
    assert {t["name"] for t in listed} == {"orders", "order-team"}

    # The schema clients see never asks for an id.
    tool = next(t for t in _tools(cast, cast.portal) if t["name"] == "orders")
    assert set(tool["inputSchema"]["properties"]) == {
        "message",
        "background",
        "session_id",
    }
    assert tool["description"] == "Answers questions."

    gone = cast.client.delete("/mcp-tools/orders", headers=cast.devuser)
    assert gone.status_code == 204
    assert "orders" not in _names(cast, cast.portal)
    assert portal.call("orders", message="hi")["isError"]


def test_only_the_owner_or_an_admin_changes_a_tool(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
) -> None:
    _error(add(cast.devuser2, "order-status"), 403, "not_agent_owner")
    _error(add(cast.portal, "order-status"), 403, "insufficient_scope")
    _error(add(cast.devuser, "catalog"), 403, "not_agent_owner")
    assert add(cast.admin, "catalog").status_code == 201
    assert add(cast.devuser, "order-status", name="orders").status_code == 201
    for headers in (cast.devuser2, cast.member):
        _error(
            cast.client.patch(
                "/mcp-tools/orders", json={"description": "x"}, headers=headers
            ),
            403,
            "not_agent_owner",
        )
        _error(
            cast.client.delete("/mcp-tools/orders", headers=headers),
            403,
            "not_agent_owner",
        )
    switch = cast.client.put(
        "/mcp-tools:builtin", json={"enabled": False}, headers=cast.devuser
    )
    _error(switch, 403, "insufficient_scope")


def test_refusals(cast: SimpleNamespace, add: Callable[..., Any]) -> None:  # noqa: F811
    _error(add(cast.devuser, "order-draft"), 404, "agent_not_found")
    _error(add(cast.devuser, "nope", kind="team"), 404, "team_not_found")
    _error(add(cast.devuser, "order-team"), 404, "agent_not_found")
    _error(
        add(cast.devuser, "order-status", description=" "), 422, "description_required"
    )
    _error(
        add(cast.devuser, "order-status", name="2 bad"), 422, "mcp_tool_name_invalid"
    )
    _error(
        add(cast.devuser, "order-status", name="run_agent"), 409, "mcp_tool_name_taken"
    )
    assert add(cast.devuser, "order-status", name="orders").status_code == 201
    again = add(cast.devuser, "order-status", name="orders2")
    _error(again, 409, "mcp_tool_exists")
    assert again.json()["tool"] == "orders"
    _error(add(cast.devuser2, "other-agent", name="orders"), 409, "mcp_tool_name_taken")
    assert add(cast.devuser2, "other-agent").status_code == 201
    rename = cast.client.patch(
        "/mcp-tools/orders", json={"name": "other-agent"}, headers=cast.devuser
    )
    _error(rename, 409, "mcp_tool_name_taken")
    _error(
        cast.client.delete("/mcp-tools/nope", headers=cast.admin),
        404,
        "mcp_tool_not_found",
    )


def test_update_and_the_components_own_description(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
) -> None:
    created = cast.client.post(
        "/components",
        json={
            "component_id": "described",
            "component_type": "agent",
            "name": "described",
            "description": "Its own.",
            "config": {"name": "described"},
            "stage": "published",
        },
        headers=cast.devuser,
    )
    assert created.status_code == 201, created.text
    tool = add(cast.devuser, "described", description=None).json()
    assert (tool["description"], tool["description_set"]) == ("Its own.", False)

    def change(**body: Any) -> dict[str, Any]:
        response = cast.client.patch(
            f"/mcp-tools/{tool['name']}", json=body, headers=cast.devuser
        )
        assert response.status_code == 200, response.text
        tool.update(response.json())
        return tool

    assert change(name="renamed", description="Mine.")["description"] == "Mine."
    assert {"renamed"} <= _names(cast, cast.devuser)
    assert change(description=None)["description"] == "Its own."


def test_builtin_off_serves_only_published_tools_and_their_runs(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
) -> None:
    assert add(cast.devuser, "order-status", name="orders").status_code == 201
    member = _Mcp(cast.client, cast.devuser)
    other = member.call("run_agent", agent_id="other-agent", message="hi")
    unpublished = {
        "run_id": other["structuredContent"]["run_id"],
        "session_id": other["structuredContent"]["session_id"],
        "agent_id": "other-agent",
    }
    assert not member.call("get_run", **unpublished).get("isError")

    _switch(cast, False)
    assert _names(cast, cast.devuser) == {"orders", *RUN_TOOLS}
    refused = member.call("run_agent", agent_id="order-status", message="hi")
    assert refused["isError"] and "Unknown tool" in _text(refused)
    runner = cast.client.post(
        "/mcp/server/tools/run_agent/run",
        json={"arguments": {"agent_id": "order-status", "message": "hi"}},
        headers=cast.devuser,
    )
    assert runner.status_code == 404
    for tool in sorted(RUN_TOOLS):
        assert member.call(tool, **unpublished)["isError"], tool

    run = member.call("orders", message="hi")["structuredContent"]
    mine = {
        "run_id": run["run_id"],
        "session_id": run["session_id"],
        "agent_id": "order-status",
    }
    assert "ECHO" in _text(member.call("get_run", **mine))
    # Two targets do not slip past the check.
    assert member.call("get_run", **{**unpublished, "team_id": "order-team"})["isError"]

    view = cast.client.get("/mcp-tools", headers=cast.devuser).json()
    assert view["builtin_enabled"] is False
    assert {t["name"] for t in view["builtin"] if t["served"]} == RUN_TOOLS
    _switch(cast, True)
    assert "run_agent" in _names(cast, cast.devuser)


def test_the_instructions_follow_the_switch(cast: SimpleNamespace) -> None:  # noqa: F811
    def instructions() -> str:
        response = cast.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            headers={
                **cast.portal,
                "Accept": "application/json, text/event-stream",
            },
        )
        body = response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            body = [ln[6:] for ln in body.splitlines() if ln.startswith("data: ")][-1]
        return str(json.loads(body)["result"]["instructions"])

    assert "get_agentos_config" in instructions()
    _switch(cast, False)
    assert instructions() == PUBLISHED_INSTRUCTIONS


def test_the_public_card_never_names_a_published_tool(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
) -> None:
    assert add(cast.devuser, "order-status", name="orders").status_code == 201
    card = cast.client.get("/mcp/server-card")
    assert card.status_code == 200
    names = {t["name"] for t in card.json()["tools"]}
    assert "orders" not in names and "run_agent" in names


def test_deleting_the_agent_or_its_owner_removes_the_tool(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
    bound_engine: Engine,
) -> None:
    def rows() -> set[str]:
        with bound_engine.connect() as conn:
            return set(conn.execute(text("SELECT name FROM ixora.mcp_tools")).scalars())

    _component(cast.client, cast.devuser, "solo")
    for headers, component_id in (
        (cast.devuser, "solo"),
        (cast.devuser2, "other-agent"),
        (cast.admin, "catalog"),
    ):
        assert add(headers, component_id).status_code == 201
    deleted = cast.client.delete("/components/solo", headers=cast.devuser)
    assert deleted.status_code == 204, deleted.text
    assert rows() == {"other-agent", "catalog"}
    removed = cast.client.delete("/auth/users/devuser2", headers=cast.admin)
    assert removed.status_code == 200, removed.text
    assert rows() == {"catalog"}


def test_each_change_is_audited(
    cast: SimpleNamespace,  # noqa: F811
    add: Callable[..., Any],
    bound_engine: Engine,
) -> None:
    add(cast.devuser, "order-status", name="orders")
    cast.client.patch(
        "/mcp-tools/orders", json={"name": "orders2"}, headers=cast.devuser
    )
    cast.client.delete("/mcp-tools/orders2", headers=cast.admin)
    _switch(cast, False)
    with bound_engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT actor, action, target FROM ixora.auth_audit "
                "WHERE action LIKE 'mcp%' ORDER BY id"
            )
        ).all()
    assert [tuple(row) for row in found] == [
        ("devuser", "mcp_tool.add", "orders"),
        ("devuser", "mcp_tool.update", "orders"),
        ("admin", "mcp_tool.remove", "orders2"),
        ("admin", "mcp_builtin.set", None),
    ]
