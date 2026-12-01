"""``/toolkits`` routes: status codes, refusal bodies, what reaches the service,
and that header values never come back.

Refusals the service raises before it touches the database (the member switch,
instance scope, ``owner`` and ``all``, names, URLs, headers) run on the real
service with no engine; the rest run on a fake. Each request authenticates as
in token mode (the ``callers`` fixture).
"""

from __future__ import annotations

import builtins
import socket
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

import toolkits.router as router_mod
from auth.principals import Principal
from config import settings
from tests.fixtures.dns import DEADLINE, run_within, silent_dns
from tests.http.conftest import Callers
from toolkits import ssrf
from toolkits.service import (
    SLACK_TOOLKIT,
    WEB_TOOLKIT,
    AdminRequired,
    HeadersRequired,
    NotToolkitOwner,
    TestedTool,
    TestResult,
    Toolkit,
    ToolkitBuiltin,
    ToolkitInUse,
    ToolkitNameTaken,
    ToolkitNotFound,
    ToolkitOwnerDisabled,
    ToolkitsService,
    ToolkitUnreachable,
)
from toolkits.ssrf import UrlRefused
from vault import VaultError, VaultUnavailable

NOW = datetime(2026, 9, 24, tzinfo=UTC)
ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
TOKEN = "ghp_" + "x" * 36


def _github(**fields: Any) -> Toolkit:
    values: dict[str, Any] = {
        "id": uuid4(),
        "name": "github",
        "scope": "personal",
        "owner": "alice",
        "builtin": False,
        "url": "https://api.githubcopilot.com/mcp/",
        "host": "api.githubcopilot.com",
        "tool_name_prefix": "github",
        "timeout_seconds": 30,
        "header_names": ["Authorization"],
        "created_at": NOW,
        "updated_at": NOW,
    }
    return replace(WEB_TOOLKIT, **(values | fields))


@dataclass
class FakeService:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(
        default_factory=list
    )
    error: Exception | None = None
    toolkit: Toolkit = field(default_factory=_github)

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((method, args, kwargs))
        if self.error is not None:
            raise self.error

    def list(self, principal: Principal, **kwargs: Any) -> list[Toolkit]:
        self._record("list", principal, **kwargs)
        return [WEB_TOOLKIT, self.toolkit]

    def get(self, principal: Principal, name: str, **kwargs: Any) -> Toolkit:
        self._record("get", principal, name, **kwargs)
        builtin = {"web": WEB_TOOLKIT, "slack": SLACK_TOOLKIT}
        return builtin.get(name, self.toolkit)

    def used_by(self, toolkit_id: Any) -> builtins.list[str]:
        return {
            self.toolkit.id: ["triage"],
            "builtin:web": ["researcher"],
            "builtin:slack": ["notifier"],
        }.get(toolkit_id, [])

    def add(self, principal: Principal, **kwargs: Any) -> Toolkit:
        self._record("add", principal, **kwargs)
        return self.toolkit

    def update(self, principal: Principal, name: str, **kwargs: Any) -> Toolkit:
        self._record("update", principal, name, **kwargs)
        return self.toolkit

    def remove(self, principal: Principal, name: str, **kwargs: Any) -> None:
        self._record("remove", principal, name, **kwargs)

    async def test(self, principal: Principal, name: str, **kwargs: Any) -> TestResult:
        self._record("test", principal, name, **kwargs)
        return TestResult(
            name=name,
            host="api.githubcopilot.com",
            tools=[
                TestedTool("create_issue", "github_create_issue", "Open one.", True)
            ],
            missing=["delete_repo"],
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    monkeypatch.setattr(router_mod, "get_toolkits_service", lambda: service)
    return service


@pytest.fixture
def real(monkeypatch: pytest.MonkeyPatch) -> ToolkitsService:
    """The service with no database: only refusals that come first work."""
    service = ToolkitsService()
    monkeypatch.setattr(router_mod, "get_toolkits_service", lambda: service)
    monkeypatch.setattr(
        ssrf.socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))
        ],
    )
    return service


@pytest.fixture
def client_as(callers: Callers) -> Callable[[Principal | None], TestClient]:
    def _client(principal: Principal | None) -> TestClient:
        app = FastAPI()
        app.include_router(router_mod.toolkits_router)
        if principal is None:
            return TestClient(callers.app(app))
        return callers.client(app, principal)

    return _client


def _add(**fields: Any) -> dict[str, Any]:
    return {"name": "github", "url": "https://api.githubcopilot.com/mcp/", **fields}


# --------------------------------------------------------------------------
# success paths
# --------------------------------------------------------------------------


def test_list_puts_web_first_and_shows_header_names_only(client_as, fake) -> None:
    response = client_as(ALICE).get("/toolkits")
    assert response.status_code == 200
    web, github = response.json()
    assert web == {
        "id": None,
        "name": "web",
        "scope": "builtin",
        "owner": None,
        "added_by": None,
        "builtin": True,
        "url": "https://search.parallel.ai/mcp",
        "host": "search.parallel.ai",
        "transport": "streamable-http",
        "include_tools": None,
        "exclude_tools": [],
        "confirm": [],
        "tool_name_prefix": None,
        "timeout_seconds": None,
        "header_names": [],
        "created_at": None,
        "updated_at": None,
    }
    assert (github["scope"], github["owner"], github["added_by"]) == (
        "personal",
        "alice",
        None,
    )
    assert "shared" not in github
    assert github["header_names"] == ["Authorization"]
    assert "agents" not in github
    assert fake.calls == [
        ("list", (ALICE,), {"scope": None, "owner": None, "everyone": False})
    ]


def test_an_instance_toolkit_names_who_added_it(client_as, fake) -> None:
    fake.toolkit = _github(scope="instance", owner=None, added_by="admin")
    body = client_as(ALICE).get("/toolkits/github").json()
    assert (body["scope"], body["owner"], body["added_by"]) == (
        "instance",
        None,
        "admin",
    )


def test_scope_owner_and_all_reach_the_service(client_as, fake) -> None:
    admin = client_as(ADMIN)
    admin.get("/toolkits", params={"all": "true", "scope": "personal"})
    admin.get("/toolkits/github", params={"owner": "bob"})
    admin.patch(
        "/toolkits/github", params={"scope": "instance"}, json={"timeout_seconds": 5}
    )
    admin.delete("/toolkits/github", params={"owner": "bob"})
    admin.post("/toolkits/github/test", params={"scope": "personal"})
    assert [(method, kwargs) for method, _, kwargs in fake.calls] == [
        ("list", {"scope": "personal", "owner": None, "everyone": True}),
        ("get", {"scope": None, "owner": "bob"}),
        (
            "update",
            {
                "scope": "instance",
                "owner": None,
                "changes": {"timeout_seconds": 5},
                "headers": {},
                "remove_headers": [],
            },
        ),
        ("remove", {"scope": None, "owner": "bob"}),
        ("test", {"scope": "personal", "owner": None}),
    ]


def test_an_unknown_scope_is_refused(client_as, fake) -> None:
    response = client_as(ALICE).get("/toolkits", params={"scope": "team"})
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert fake.calls == []


def test_get_names_the_agents_using_it(client_as, fake) -> None:
    response = client_as(ALICE).get("/toolkits/github")
    assert response.status_code == 200
    assert response.json()["agents"] == ["triage"]
    assert client_as(ALICE).get("/toolkits/web").json()["agents"] == ["researcher"]


def test_slack_is_builtin_with_no_transport(client_as, fake) -> None:
    body = client_as(ALICE).get("/toolkits/slack").json()
    assert body == {
        "id": None,
        "name": "slack",
        "scope": "builtin",
        "owner": None,
        "added_by": None,
        "builtin": True,
        "url": "https://slack.com/api",
        "host": "slack.com",
        "transport": None,
        "include_tools": None,
        "exclude_tools": [],
        "confirm": [],
        "tool_name_prefix": None,
        "timeout_seconds": None,
        "header_names": [],
        "created_at": None,
        "updated_at": None,
        "agents": ["notifier"],
    }


def test_add_passes_header_values_as_secrets_and_never_returns_them(
    client_as, fake
) -> None:
    response = client_as(ALICE).post(
        "/toolkits",
        json=_add(
            headers={"Authorization": f"Bearer {TOKEN}"},
            include_tools=["search_issues", "create_issue"],
            confirm=["create_issue"],
        ),
    )
    assert response.status_code == 201, response.text
    assert TOKEN not in response.text
    [(method, (principal,), kwargs)] = fake.calls
    assert (method, principal) == ("add", ALICE)
    value = kwargs.pop("headers")["Authorization"]
    assert isinstance(value, SecretStr)
    assert value.get_secret_value() == f"Bearer {TOKEN}"
    assert kwargs == {
        "name": "github",
        "url": "https://api.githubcopilot.com/mcp/",
        "transport": "streamable-http",
        "scope": "personal",
        "include_tools": ["search_issues", "create_issue"],
        "exclude_tools": [],
        "confirm": ["create_issue"],
        "tool_name_prefix": None,
        "timeout_seconds": 30,
    }


def test_update_sends_only_the_fields_given(client_as, fake) -> None:
    response = client_as(ALICE).patch(
        "/toolkits/github",
        json={
            "include_tools": None,
            "timeout_seconds": 60,
            "headers": {"Authorization": "Bearer new-token-value"},
            "remove_headers": ["X-Org"],
        },
    )
    assert response.status_code == 200, response.text
    assert "new-token-value" not in response.text
    [(method, (principal, name), kwargs)] = fake.calls
    assert (method, principal, name) == ("update", ALICE, "github")
    assert (kwargs["scope"], kwargs["owner"]) == (None, None)
    assert kwargs["changes"] == {"include_tools": None, "timeout_seconds": 60}
    assert kwargs["remove_headers"] == ["X-Org"]
    assert kwargs["headers"]["Authorization"].get_secret_value() == (
        "Bearer new-token-value"
    )


def test_remove_answers_204(client_as, fake) -> None:
    response = client_as(ALICE).delete("/toolkits/github")
    assert response.status_code == 204
    assert fake.calls == [("remove", (ALICE, "github"), {"scope": None, "owner": None})]


def test_test_lists_tools_and_missing_names(client_as, fake) -> None:
    response = client_as(ALICE).post("/toolkits/github/test")
    assert response.status_code == 200
    assert response.json() == {
        "name": "github",
        "host": "api.githubcopilot.com",
        "tools": [
            {
                "name": "create_issue",
                "agent_name": "github_create_issue",
                "description": "Open one.",
                "confirm": True,
            }
        ],
        "missing": ["delete_repo"],
    }


def test_routes_need_a_caller(client_as, fake) -> None:
    response = client_as(None).get("/toolkits")
    assert response.status_code == 401


# --------------------------------------------------------------------------
# refusals raised before the database (real service)
# --------------------------------------------------------------------------


def test_members_cannot_add_when_member_toolkits_is_off(
    client_as, real, monkeypatch
) -> None:
    monkeypatch.setattr(settings.features, "member_toolkits", False)
    response = client_as(ALICE).post("/toolkits", json=_add())
    assert response.status_code == 403
    assert response.json()["error_id"] == "member_toolkits_disabled"
    assert "IXORA_MEMBER_TOOLKITS" in response.json()["detail"]


def test_instance_toolkits_need_an_admin(client_as, real) -> None:
    response = client_as(ALICE).post("/toolkits", json=_add(scope="instance"))
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Only an admin may add an instance toolkit.",
        "error_id": "admin_required",
    }


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.get("/toolkits", params={"all": "true"}),
        lambda c: c.get("/toolkits", params={"owner": "bob"}),
        lambda c: c.get("/toolkits/github", params={"owner": "bob"}),
        lambda c: c.patch(
            "/toolkits/github", params={"owner": "bob"}, json={"timeout_seconds": 5}
        ),
        lambda c: c.delete("/toolkits/github", params={"owner": "bob"}),
        lambda c: c.post("/toolkits/github/test", params={"owner": "bob"}),
    ],
    ids=["list-all", "list-owner", "get", "update", "remove", "test"],
)
def test_owner_and_all_need_an_admin(client_as, real, call) -> None:
    response = call(client_as(ALICE))
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Only an admin may address another person's toolkits (owner, all).",
        "error_id": "admin_required",
    }


def test_owner_goes_with_the_personal_scope_only(client_as, real) -> None:
    response = client_as(ADMIN).get(
        "/toolkits/github", params={"owner": "bob", "scope": "instance"}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": "owner applies to scope=personal only",
        "error_id": "invalid_request",
    }


def test_shared_is_gone(client_as, real) -> None:
    response = client_as(ADMIN).post("/toolkits", json=_add(shared=True))
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"


def test_a_scope_of_builtin_cannot_be_added(client_as, real) -> None:
    response = client_as(ADMIN).post("/toolkits", json=_add(scope="builtin"))
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (_add(name="GitHub"), "name: 'GitHub' is not a toolkit name"),
        (_add(transport="stdio"), "transport must be one of"),
        (_add(timeout_seconds=0), "timeout_seconds must be between 1 and 300"),
        (_add(tool_name_prefix="gh hub"), "tool_name_prefix"),
        (_add(exclude_tools=[""]), "exclude_tools: a tool name is empty"),
        (_add(headers={"Host": "evil"}), "headers: Host is set by the MCP client"),
        (_add(headers={"Bad Name": "v"}), "is not a header name"),
        (_add(headers={"X-A": "1", "x-a": "2"}), "x-a is given twice"),
        (_add(headers={"X-A": ""}), "X-A has no value"),
    ],
)
def test_invalid_toolkits(client_as, real, body, fragment) -> None:
    response = client_as(ALICE).post("/toolkits", json=body)
    assert response.status_code == 422, response.text
    assert response.json()["error_id"] == "invalid_toolkit"
    assert fragment in response.json()["detail"]


@pytest.mark.parametrize("name", ["web", "slack"])
@pytest.mark.parametrize("scope", ["personal", "instance"])
def test_builtin_names_are_reserved(client_as, real, name, scope) -> None:
    # Reserved whether or not the instance has SLACK_TOKEN.
    response = client_as(ADMIN).post("/toolkits", json=_add(name=name, scope=scope))
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"'{name}' is a built-in toolkit's name",
        "error_id": "toolkit_name_reserved",
    }


@pytest.mark.parametrize("name", ["web", "slack"])
@pytest.mark.parametrize("verb", ["patch", "delete"])
def test_builtins_cannot_be_changed(client_as, real, verb, name) -> None:
    client = client_as(ADMIN)
    response = (
        client.patch(f"/toolkits/{name}", json={"timeout_seconds": 5})
        if verb == "patch"
        else client.delete(f"/toolkits/{name}")
    )
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"'{name}' is built in; it cannot be changed or removed",
        "error_id": "toolkit_builtin",
    }


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.get("/toolkits/slack"),
        lambda c: c.get("/toolkits/slack", params={"scope": "builtin"}),
        lambda c: c.post("/toolkits/slack/test"),
    ],
    ids=["get", "get-builtin", "test"],
)
def test_slack_without_a_token_is_not_configured(client_as, real, call) -> None:
    response = call(client_as(ALICE))
    assert response.status_code == 409
    assert response.json() == {
        "detail": (
            "Toolkit 'slack' is not configured on this instance: an admin "
            "stores SLACK_TOKEN with `ixora secrets set SLACK_TOKEN`, then "
            "restarts the instance."
        ),
        "error_id": "toolkit_not_configured",
    }


def test_slack_test_lists_its_tools_without_calling_slack(
    client_as, real, monkeypatch
) -> None:
    from slack_sdk import WebClient

    def no_calls(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("test must not call Slack")

    monkeypatch.setattr(WebClient, "api_call", no_calls)
    monkeypatch.setattr(settings.tools, "slack_token", SecretStr("xoxb-test-dummy"))
    response = client_as(ALICE).post("/toolkits/slack/test")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["host"], body["missing"]) == ("slack", "slack.com", [])
    tools = {tool["name"]: tool for tool in body["tools"]}
    assert list(tools) == [
        "send_message",
        "send_message_thread",
        "list_channels",
        "get_channel_history",
        "upload_file",
        "download_file",
    ]
    assert tools["send_message"] == {
        "name": "send_message",
        "agent_name": "send_message",
        "description": "Send a message to a Slack channel.",
        "confirm": False,
    }
    assert "xoxb-test-dummy" not in response.text


@pytest.mark.parametrize(
    ("url", "detail"),
    [
        ("http://api.example/mcp", "https is required"),
        ("https://agentos-db/mcp", "agentos-db is a service of this stack"),
        ("https://api.example/mcp", "api.example resolves to a private address"),
        (
            "https://api.example/mcp?api_key=sk-1",
            "the URL must not carry a query string: a key goes in a header",
        ),
    ],
)
def test_members_cannot_reach_private_urls(client_as, real, url, detail) -> None:
    response = client_as(ALICE).post("/toolkits", json=_add(url=url))
    assert response.status_code == 400
    assert response.json() == {"detail": detail, "error_id": "toolkit_url_refused"}


def test_a_member_add_with_silent_dns_is_answered_at_the_deadline(
    client_as, real, monkeypatch
) -> None:
    # The sync handler holds a thread of the pool that also resolves every
    # caller; a lookup that never answers must not keep it.
    with silent_dns(monkeypatch, "slow.attacker.example"):
        response = run_within(
            2,
            lambda: client_as(ALICE).post(
                "/toolkits", json=_add(url="https://slow.attacker.example/mcp")
            ),
        )

    assert response.status_code == 400
    assert response.json() == {
        "detail": f"slow.attacker.example did not resolve within {DEADLINE:g} seconds",
        "error_id": "toolkit_url_refused",
    }


# --------------------------------------------------------------------------
# refusals from the service (fake)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status", "error_id", "extra"),
    [
        (ToolkitNotFound("Toolkit 'x' not found"), 404, "toolkit_not_found", {}),
        (
            ToolkitNameTaken("github", "personal", "alice"),
            409,
            "toolkit_name_taken",
            {"owner": "alice"},
        ),
        (AdminRequired("only an admin"), 403, "admin_required", {}),
        (ToolkitBuiltin("built in"), 409, "toolkit_builtin", {}),
        (NotToolkitOwner("belongs to bob"), 403, "not_toolkit_owner", {}),
        (HeadersRequired("Authorization"), 400, "toolkit_headers_required", {}),
        (
            ToolkitInUse(["a", "b"]),
            409,
            "toolkit_in_use",
            {"agents": ["a", "b"]},
        ),
        # 4xx, not 5xx: clients retry a 5xx, and each retry reveals the
        # owner's header values again.
        (ToolkitUnreachable("could not list"), 400, "toolkit_unreachable", {}),
        (
            ToolkitOwnerDisabled("github", "carol"),
            409,
            "toolkit_owner_disabled",
            {},
        ),
        (UrlRefused("https is required"), 400, "toolkit_url_refused", {}),
        (VaultUnavailable("no key"), 503, "vault_unavailable", {}),
        (VaultError("failed to decrypt"), 409, "credential_unreadable", {}),
    ],
)
@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.post("/toolkits", json=_add()),
        lambda c: c.patch("/toolkits/github", json={"url": "https://x.example"}),
        lambda c: c.delete("/toolkits/github"),
        lambda c: c.post("/toolkits/github/test"),
    ],
    ids=["add", "update", "remove", "test"],
)
def test_refusal_bodies(client_as, fake, call, error, status, error_id, extra) -> None:
    fake.error = error
    response = call(client_as(ALICE))
    assert response.status_code == status
    assert response.json() == {"detail": str(error), "error_id": error_id, **extra}


def test_in_use_detail_names_the_agents(client_as, fake) -> None:
    fake.error = ToolkitInUse(["order-holds", "triage"])
    response = client_as(ALICE).delete("/toolkits/github")
    assert response.json()["detail"] == (
        "used by the current config of: order-holds, triage"
    )


def test_name_taken_detail_names_the_scope(client_as, fake) -> None:
    fake.error = ToolkitNameTaken("github", "personal", "alice")
    response = client_as(ALICE).post("/toolkits", json=_add())
    assert response.json()["detail"] == (
        "Toolkit 'github' (personal: alice) already exists; choose another name."
    )
    fake.error = ToolkitNameTaken("github", "instance", None)
    response = client_as(ADMIN).post("/toolkits", json=_add(scope="instance"))
    assert response.json() == {
        "detail": "Toolkit 'github' (instance) already exists; choose another name.",
        "error_id": "toolkit_name_taken",
        "owner": None,
    }


def test_unknown_body_keys_are_refused(client_as, fake) -> None:
    response = client_as(ALICE).post("/toolkits", json=_add(command="npx evil"))
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert fake.calls == []
