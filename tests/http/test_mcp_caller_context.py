"""HTTP-tier test: each ``/mcp`` call acts as the caller of its own request.

The caller middleware puts the principal and the scopes the per-member run
check reads on context variables (``auth.context``). ``/mcp`` keeps MCP
transport sessions, and the MCP SDK runs a session's server on a task started
from its opening request. The SDK (mcp 2.x) hands each message to its handler
in the context of the request that delivered it, so a later call in the
session acts with that later request's values, not the opening request's.
This test guards that: it runs a FastMCP server with sessions behind agno's
``AuthMiddleware`` and the caller middleware, narrows the caller's role
between two calls in one session, and expects the second call to see the
narrowed scopes.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastmcp import FastMCP

from auth.principals import Principal
from tests.http.conftest import Callers

_HEADERS = {"Accept": "application/json, text/event-stream"}


def _call(client: TestClient, headers: dict[str, str], id_: int) -> Any:
    response = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": id_,
            "method": "tools/call",
            "params": {"name": "caller", "arguments": {}},
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    payload = response.text
    if response.headers["content-type"].startswith("text/event-stream"):
        payload = next(
            line.removeprefix("data: ")
            for line in payload.splitlines()
            if line.startswith("data: ")
        )
    result = json.loads(payload)["result"]
    return result["structuredContent"]["result"]


def test_each_mcp_call_acts_with_its_own_requests_scopes(
    callers: Callers, roles: Any
) -> None:
    server = FastMCP("test")

    @server.tool
    def caller() -> list[str]:
        from auth.caller import run_scopes

        return run_scopes() or []

    mcp_app = server.http_app(path="/mcp")
    app = FastAPI(lifespan=mcp_app.lifespan)
    app.mount("/", mcp_app)

    wide = ["teams:run", "agents:shop-sales:run", "agents:shop-support:run"]
    narrow = ["teams:run", "agents:shop-sales:run"]
    roles.set_role_scopes("role:runner", wide, name="runner")
    person = Principal(uuid4(), "devuser", "runner", False, credential_id=str(uuid4()))

    with TestClient(callers.app(app)) as client:
        headers = {**_HEADERS, **callers.headers(person, None)}
        opened = client.post(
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
            headers=headers,
        )
        assert opened.status_code == 200, opened.text
        headers["mcp-session-id"] = opened.headers["mcp-session-id"]
        assert sorted(_call(client, headers, 2)) == sorted(wide)

        # An admin takes a scope off the role; the access token still names
        # the same role, so it stays valid.
        roles.set_role_scopes("role:runner", narrow, name="runner")
        assert sorted(_call(client, headers, 3)) == sorted(narrow)
