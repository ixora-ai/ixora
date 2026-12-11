"""Slack bots (``interfaces``): the routes that store them, the boot mount, and
a signed Slack event through the app ``app.factory.create_agent_os`` builds in
token mode.

The Slack Web API is faked (``AsyncWebClient.api_call``), and the agent's
``arun`` is a stub that records who the run's caller is. What the event tests
prove:

- a signed event reaches the agent with no ixora token, and an unsigned or
  wrongly signed one is refused with 403 and runs nothing;
- the run has no caller (``runtime.resolve.run_caller`` is ``None``), also for
  a Slack member whose id is an ixora user's name, so only bindings apply;
- the run is marked (``auth.context.interface_run``);
- no other route became public.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from slack_sdk.web.async_client import AsyncWebClient

import auth.scopes
import interfaces.router as router_mod
from auth.context import current_principal, interface_run
from auth.principals import Principal
from interfaces import interfaces_router, slack
from runtime.resolve import run_caller
from tests.http.conftest import Callers
from vault import SecretRef

ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
SIGNING_SECRET = "s" * 32
BOT = {"token": "xoxb-test-token", "signing_secret": SIGNING_SECRET}
NOW = datetime(2026, 12, 3, tzinfo=UTC)


class FakeVault:
    """The part of :class:`vault.Vault` the bots use, in memory."""

    def __init__(self) -> None:
        self.rows: dict[UUID, tuple[SecretRef, SecretStr]] = {}
        self.actors: list[str | None] = []

    def list(
        self, *, owner_id: UUID | None, kind: str | None = None
    ) -> list[SecretRef]:
        assert owner_id is None
        return [ref for ref, _ in self.rows.values() if ref.kind == kind]

    def put(
        self,
        *,
        owner_id: UUID | None,
        kind: str,
        name: str,
        value: SecretStr,
        bound: dict[str, Any] | None = None,
        actor: str | None = None,
    ) -> SecretRef:
        assert owner_id is None
        self.actors.append(actor)
        for ref, _ in list(self.rows.values()):
            if (ref.kind, ref.name) == (kind, name):
                del self.rows[ref.id]
        ref = SecretRef(uuid4(), None, kind, name, dict(bound or {}), NOW, NOW)
        self.rows[ref.id] = (ref, value)
        return ref

    def reveal(self, secret_id: UUID, **_: Any) -> SecretStr:
        return self.rows[secret_id][1]

    def delete(self, secret_id: UUID, *, actor: str | None = None) -> None:
        self.actors.append(actor)
        del self.rows[secret_id]


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeVault]:
    fake = FakeVault()
    monkeypatch.setattr(slack, "get_vault", lambda: fake)
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    monkeypatch.setattr(slack, "_AGENT_OS", None)
    monkeypatch.setattr(slack, "_MOUNTED", {})
    monkeypatch.setattr(auth.scopes, "INTERFACE_PATHS", set())
    monkeypatch.setattr(slack, "INTERFACE_PATHS", auth.scopes.INTERFACE_PATHS)
    yield fake


def _add(vault: FakeVault, kind: str = "agent", target_id: str = "ibmi-agent") -> None:
    slack.add(
        vault,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        target_id=target_id,
        token=SecretStr(BOT["token"]),
        signing_secret=SecretStr(SIGNING_SECRET),
        default_role=None,
        actor="admin",
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@pytest.fixture
def routes(
    vault: FakeVault, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    agent = Agent(id="ibmi-agent", name="IBM i Agent")
    manager = Agent(id="superagent", name="Ixora Assistant")
    fake_os = type("FakeOS", (), {"agents": [agent], "teams": [], "manager": manager})()
    monkeypatch.setattr(slack, "_AGENT_OS", fake_os)
    app = FastAPI()
    app.include_router(interfaces_router)
    return TestClient(callers.app(app))


def test_admin_adds_lists_and_removes_a_bot(
    routes: TestClient, vault: FakeVault, callers: Callers
) -> None:
    admin = callers.headers(ADMIN)
    put = routes.put("/interfaces/slack/agent/ibmi-agent", json=BOT, headers=admin)
    assert put.status_code == 200, put.text
    assert put.json() == {
        "type": "slack",
        "kind": "agent",
        "target_id": "ibmi-agent",
        "default_role": None,
        "reply_to_thread_after_mention": False,
        "events_path": "/slack/ibmi-agent/events",
        "interactions_path": "/slack/ibmi-agent/interactions",
        "status": "restart",
        "created_at": NOW.isoformat().replace("+00:00", "Z"),
        "updated_at": NOW.isoformat().replace("+00:00", "Z"),
    }
    assert BOT["token"] not in put.text and SIGNING_SECRET not in put.text
    assert set(vault.actors) == {"admin"}

    listed = routes.get("/interfaces", headers=admin)
    assert [b["target_id"] for b in listed.json()] == ["ibmi-agent"]
    assert BOT["token"] not in listed.text and SIGNING_SECRET not in listed.text

    # Adding again replaces: still one bot, two secrets.
    routes.put("/interfaces/slack/agent/ibmi-agent", json=BOT, headers=admin)
    assert len(vault.rows) == 2

    gone = routes.delete("/interfaces/slack/agent/ibmi-agent", headers=admin)
    assert gone.status_code == 204
    assert vault.rows == {}
    again = routes.delete("/interfaces/slack/agent/ibmi-agent", headers=admin)
    assert again.status_code == 404
    assert again.json()["error_id"] == "interface_not_found"


def test_a_member_cannot_read_or_change_bots(
    routes: TestClient, vault: FakeVault, callers: Callers
) -> None:
    member = callers.headers(ALICE)
    assert routes.get("/interfaces", headers=member).status_code == 403
    put = routes.put("/interfaces/slack/agent/ibmi-agent", json=BOT, headers=member)
    assert put.status_code == 403
    gone = routes.delete("/interfaces/slack/agent/ibmi-agent", headers=member)
    assert gone.status_code == 403
    assert vault.rows == {}


def test_refusals(routes: TestClient, vault: FakeVault, callers: Callers) -> None:
    admin = callers.headers(ADMIN)
    missing = routes.put("/interfaces/slack/agent/nope", json=BOT, headers=admin)
    assert (missing.status_code, missing.json()["error_id"]) == (
        404,
        "target_not_found",
    )
    # A team id that is an agent's is not a team.
    wrong = routes.put("/interfaces/slack/team/ibmi-agent", json=BOT, headers=admin)
    assert wrong.status_code == 404
    no_role = routes.put(
        "/interfaces/slack/agent/ibmi-agent",
        json={**BOT, "default_role": "nobody"},
        headers=admin,
    )
    assert (no_role.status_code, no_role.json()["error_id"]) == (404, "role_not_found")
    reserved = routes.put(
        "/interfaces/slack/agent/ibmi-agent",
        json={**BOT, "default_role": "scheduler"},
        headers=admin,
    )
    assert (reserved.status_code, reserved.json()["error_id"]) == (
        409,
        "role_reserved",
    )
    assert vault.rows == {}


def test_ixora_assistant_needs_a_default_role(
    routes: TestClient,
    vault: FakeVault,
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = callers.headers(ADMIN)
    monkeypatch.setattr(slack._AGENT_OS, "teams", [slack._AGENT_OS.manager])
    bare = routes.put("/interfaces/slack/team/superagent", json=BOT, headers=admin)
    assert (bare.status_code, bare.json()["error_id"]) == (422, "default_role_required")
    assert vault.rows == {}
    named = routes.put(
        "/interfaces/slack/team/superagent",
        json={**BOT, "default_role": "member"},
        headers=admin,
    )
    assert named.status_code == 200, named.text
    assert named.json()["default_role"] == "member"


def test_a_bot_can_answer_thread_follow_ups(
    routes: TestClient, vault: FakeVault, callers: Callers
) -> None:
    admin = callers.headers(ADMIN)
    put = routes.put(
        "/interfaces/slack/agent/ibmi-agent",
        json={**BOT, "reply_to_thread_after_mention": True},
        headers=admin,
    )
    assert put.status_code == 200, put.text
    assert put.json()["reply_to_thread_after_mention"] is True
    listed = routes.get("/interfaces", headers=admin).json()
    assert [b["reply_to_thread_after_mention"] for b in listed] == [True]
    # Adding again without the option turns it off.
    routes.put("/interfaces/slack/agent/ibmi-agent", json=BOT, headers=admin)
    listed = routes.get("/interfaces", headers=admin).json()
    assert [b["reply_to_thread_after_mention"] for b in listed] == [False]


# ---------------------------------------------------------------------------
# Boot mount
# ---------------------------------------------------------------------------


def test_mount_skips_a_bot_whose_target_is_gone(
    vault: FakeVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(slack, "load_stored_agent", lambda agent_os, id: None)
    _add(vault)
    _add(vault, target_id="removed-agent")
    agent_os = AgentOS(agents=[Agent(id="ibmi-agent", name="IBM i Agent")])
    slack.mount(agent_os)
    assert [i.prefix for i in agent_os.interfaces] == ["/slack/ibmi-agent"]
    assert {b.target_id: b.status for b in slack.bots(vault)} == {  # type: ignore[arg-type]
        "ibmi-agent": "mounted",
        "removed-agent": "skipped: no agent removed-agent",
    }
    assert auth.scopes.INTERFACE_PATHS == {
        "/slack/ibmi-agent/events",
        "/slack/ibmi-agent/interactions",
    }


def test_a_manifest_agent_bot_runs_the_current_version(
    vault: FakeVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    versions = [Agent(id="orders", name="Orders", description="v1")]
    monkeypatch.setattr(slack, "load_stored_agent", lambda agent_os, id: versions[-1])
    _add(vault, target_id="orders")
    agent_os = AgentOS(agents=[Agent(id="ibmi-agent", name="IBM i Agent")])
    slack.mount(agent_os)
    (interface,) = agent_os.interfaces
    entity = interface.ctx.entity
    assert (interface.ctx.entity_id, interface.ctx.entity_name) == ("orders", "Orders")
    assert entity.description == "v1"
    # `ixora agents apply` makes a new version current.
    versions.append(Agent(id="orders", name="Orders", description="v2"))
    monkeypatch.setattr(slack.StoredAgent, "FRESH_SECONDS", 0.0)
    assert entity.description == "v2"
    assert entity.arun.__self__ is versions[-1]
    # Archived or no longer published: the run fails, it does not use an old version.
    monkeypatch.setattr(slack, "load_stored_agent", lambda agent_os, id: None)
    with pytest.raises(RuntimeError, match="no longer published"):
        entity.arun


def test_mount_passes_the_stored_credentials_not_the_environment(
    vault: FakeVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SLACK_TOKEN", "xoxb-toolkit-token")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "environment-secret")
    _add(vault)
    agent_os = AgentOS(agents=[Agent(id="ibmi-agent", name="IBM i Agent")])
    slack.mount(agent_os)
    (interface,) = agent_os.interfaces
    assert interface.ctx.token == BOT["token"]
    assert interface.ctx.signing_secret == SIGNING_SECRET


def test_mount_passes_thread_follow_ups_only_when_stored(
    vault: FakeVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(slack, "load_stored_agent", lambda agent_os, id: None)
    _add(vault)
    slack.add(
        vault,  # type: ignore[arg-type]
        kind="agent",
        target_id="orders",
        token=SecretStr(BOT["token"]),
        signing_secret=SecretStr(SIGNING_SECRET),
        default_role=None,
        reply_to_thread_after_mention=True,
        actor="admin",
    )
    agent_os = AgentOS(
        agents=[
            Agent(id="ibmi-agent", name="IBM i Agent"),
            Agent(id="orders", name="Orders"),
        ]
    )
    slack.mount(agent_os)
    by_prefix = {i.prefix: i.ctx for i in agent_os.interfaces}
    assert by_prefix["/slack/ibmi-agent"].reply_to_thread_after_mention is False
    assert by_prefix["/slack/orders"].reply_to_thread_after_mention is True
    # Thread follow-ups apply only in mention-only mode, which stays on.
    assert all(ctx.reply_to_mentions_only for ctx in by_prefix.values())


def test_ixora_assistant_has_no_proactive_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno gives a Slack reply under a proactive post the post as a run
    dependency only when OSManager has a Proactive setting. Ixora Assistant has
    none, so no Slack reply carries that dependency."""
    from types import SimpleNamespace

    import agents.base
    from agno.models.openai import OpenAIChat
    from agno.os.manager.proactive import _setting

    from app.company import company_options

    monkeypatch.setattr(agents.base, "get_model", lambda: OpenAIChat(id="test"))
    config = company_options()["manager"]
    assert config.proactive is None
    # AgentOS keeps the setting on its manager as ``_manager.config``.
    agent_os = SimpleNamespace(_manager=SimpleNamespace(config=config))
    assert _setting(agent_os) is None


def test_only_the_sender_decides_a_paused_call(vault: FakeVault) -> None:
    """A mounted bot names no approvers and maps no users, so agno lets only
    the member who started a run approve, deny or stop it."""
    from types import SimpleNamespace

    from agno.os.interfaces.slack.security import can_act

    _add(vault)
    agent_os = AgentOS(agents=[Agent(id="ibmi-agent", name="IBM i Agent")])
    slack.mount(agent_os)
    (interface,) = agent_os.interfaces
    run = SimpleNamespace(owner="U0SENDER", user_id="U0SENDER")

    assert asyncio.run(can_act(interface.ctx, "U0SENDER", run)) is True
    assert asyncio.run(can_act(interface.ctx, "U0OTHER", run)) is False
    assert asyncio.run(can_act(interface.ctx, "", run)) is False


def test_nothing_is_mounted_in_none_mode(
    vault: FakeVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    from config import settings

    monkeypatch.setattr(settings.auth, "mode", "none")
    _add(vault)
    agent_os = AgentOS(agents=[Agent(id="ibmi-agent", name="IBM i Agent")])
    slack.mount(agent_os)
    assert agent_os.interfaces == []
    assert auth.scopes.INTERFACE_PATHS == set()
    assert slack.bots(vault)[0].status == "skipped: IXORA_AUTH=none"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# A signed event through the built app
# ---------------------------------------------------------------------------


def _signed(
    body: dict[str, Any], secret: str = SIGNING_SECRET, age: int = 0
) -> dict[str, Any]:
    raw = json.dumps(body)
    stamp = str(int(time.time()) - age)
    digest = hmac.new(
        secret.encode(), f"v0:{stamp}:{raw}".encode(), hashlib.sha256
    ).hexdigest()
    return {
        "content": raw,
        "headers": {
            "Content-Type": "application/json",
            "X-Slack-Request-Timestamp": stamp,
            "X-Slack-Signature": f"v0={digest}",
        },
    }


def _message(user: str) -> dict[str, Any]:
    return {
        "type": "event_callback",
        "team_id": "T1",
        "event_id": f"Ev{uuid4().hex}",
        "authorizations": [{"user_id": "UBOT"}],
        "event": {
            "type": "message",
            "channel_type": "im",
            "channel": "D1",
            "user": user,
            "text": "what is the system status",
            "ts": f"{time.time():.6f}",
        },
    }


@pytest.fixture
def seen() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def served(
    vault: FakeVault,
    build: Callable[..., FastAPI],
    callers: Callers,
    seen: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """The built app with one Slack bot for ``ibmi-agent``; ``alice`` is an
    ixora member."""
    callers.headers(ALICE)

    async def api_call(self: Any, api_method: str, **_: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "ts": "1.000001",
            "channel": "D1",
            "user_id": "UBOT",
            "bot_id": "BBOT",
            "user": {"id": "U1", "real_name": "A Member", "profile": {}},
        }

    monkeypatch.setattr(AsyncWebClient, "api_call", api_call)

    agent = Agent(id="ibmi-agent", name="IBM i Agent")

    def arun(input: Any, **kwargs: Any) -> Any:
        caller = run_caller(kwargs.get("user_id"))
        seen.append(
            {
                "input": input,
                "user_id": kwargs.get("user_id"),
                "caller": None if caller is None else caller.name,
                "interface": interface_run.get(),
                "principal": current_principal.get(),
            }
        )

        async def events() -> Any:
            return
            yield

        return events()

    monkeypatch.setattr(agent, "arun", arun)

    _add(vault)
    get_app = AgentOS.get_app

    def mounted(self: AgentOS, *args: Any, **kwargs: Any) -> FastAPI:
        slack.mount(self)
        return get_app(self, *args, **kwargs)

    monkeypatch.setattr(AgentOS, "get_app", mounted)
    with TestClient(build(agents=[agent])) as client:
        yield client


def _wait(seen: list[Any], count: int = 1) -> None:
    deadline = time.monotonic() + 10
    while len(seen) < count and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(seen) == count, seen


def test_a_signed_event_runs_the_agent_with_no_caller(
    served: TestClient, seen: list[dict[str, Any]]
) -> None:
    sent = served.post("/slack/ibmi-agent/events", **_signed(_message("U1")))
    assert sent.status_code == 200, sent.text
    _wait(seen)
    assert seen == [
        {
            "input": "what is the system status",
            "user_id": "U1",
            "caller": None,
            "interface": "slack",
            "principal": None,
        }
    ]


def test_a_slack_id_that_is_a_users_name_is_still_no_caller(
    served: TestClient, seen: list[dict[str, Any]]
) -> None:
    # No Slack member id is lowercase, but the rule must not depend on that.
    sent = served.post("/slack/ibmi-agent/events", **_signed(_message("alice")))
    assert sent.status_code == 200, sent.text
    _wait(seen)
    assert (seen[0]["user_id"], seen[0]["caller"]) == ("alice", None)


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"json": _message("U1")},
        _signed(_message("U1"), secret="another-apps-secret"),
    ],
    ids=["unsigned", "wrong secret"],
)
def test_an_event_without_the_bots_signature_is_refused(
    served: TestClient, seen: list[dict[str, Any]], request_kwargs: dict[str, Any]
) -> None:
    sent = served.post("/slack/ibmi-agent/events", **request_kwargs)
    assert sent.status_code == 403, sent.text
    time.sleep(0.2)
    assert seen == []


def test_a_replayed_event_is_refused(
    served: TestClient, seen: list[dict[str, Any]]
) -> None:
    # Correctly signed ten minutes ago: Slack's verifier allows five.
    sent = served.post("/slack/ibmi-agent/events", **_signed(_message("U1"), age=600))
    assert sent.status_code == 403, sent.text
    time.sleep(0.2)
    assert seen == []


def test_a_manifest_agent_bot_reads_the_thread_and_may_skip_a_reply(
    vault: FakeVault,
    build: Callable[..., FastAPI],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bot for a manifest agent gets agno's thread follow-up behavior, as a
    code-defined agent's bot does: an untagged reply in a thread the bot was
    mentioned in runs with the quoted thread and the ``skip_reply`` tool."""
    thread = "1700000000.000100"

    async def api_call(self: Any, api_method: str, **_: Any) -> dict[str, Any]:
        if api_method == "conversations.replies":
            return {
                "ok": True,
                "messages": [
                    {"ts": thread, "user": "U2", "text": "<@UBOT> list open orders"},
                    {"ts": "1700000000.000200", "user": "UBOT", "text": "Three."},
                ],
            }
        return {
            "ok": True,
            "ts": "1.000001",
            "channel": "C1",
            "user_id": "UBOT",
            "bot_id": "BBOT",
            "user": {"id": "U1", "real_name": "A Member", "profile": {}},
        }

    monkeypatch.setattr(AsyncWebClient, "api_call", api_call)
    runs: list[dict[str, Any]] = []
    loaded = Agent(id="orders", name="Orders")

    def arun(input: Any, **kwargs: Any) -> Any:
        runs.append(kwargs)

        async def events() -> Any:
            return
            yield

        return events()

    monkeypatch.setattr(loaded, "arun", arun)
    monkeypatch.setattr(slack, "load_stored_agent", lambda agent_os, id: loaded)
    slack.add(
        vault,  # type: ignore[arg-type]
        kind="agent",
        target_id="orders",
        token=SecretStr(BOT["token"]),
        signing_secret=SecretStr(SIGNING_SECRET),
        default_role=None,
        reply_to_thread_after_mention=True,
        actor="admin",
    )
    get_app = AgentOS.get_app

    def mounted(self: AgentOS, *args: Any, **kwargs: Any) -> FastAPI:
        slack.mount(self)
        return get_app(self, *args, **kwargs)

    monkeypatch.setattr(AgentOS, "get_app", mounted)
    reply = _message("U1")
    reply["event"].update(
        channel_type="channel", channel="C1", thread_ts=thread, text="and yesterday?"
    )
    with TestClient(build(agents=[Agent(id="ibmi-agent", name="IBM i")])) as client:
        sent = client.post("/slack/orders/events", **_signed(reply))
        assert sent.status_code == 200, sent.text
        _wait(runs)

    (run,) = runs
    assert [tool.name for tool in run["run_context"].client_tools] == ["skip_reply"]
    quoted = run["dependencies"]["Slack thread context (quoted messages)"]
    assert [m["text"] for m in quoted] == ["<@UBOT> list open orders", "Three."]


def test_only_the_bots_two_routes_are_public(served: TestClient) -> None:
    # agno lets the whole prefix through; ixora's caller middleware only the
    # two exact paths.
    assert served.post("/slack/ibmi-agent/other").status_code == 401
    assert served.post("/slack/other-agent/events").status_code == 401
    assert served.get("/interfaces").status_code == 401
    assert (
        served.post("/agents/ibmi-agent/runs", data={"message": "hi"}).status_code
        == 401
    )


# ---------------------------------------------------------------------------
# One continue at a time
# ---------------------------------------------------------------------------


def _elsewhere(coro: Any) -> Any:
    """``coro`` as another request runs it: a task that inherits no claim."""
    return asyncio.create_task(coro, context=contextvars.Context())


@pytest.mark.asyncio
async def test_an_approval_click_holds_the_runs_claim(
    roles: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A click continues the run under ``app.run_claims.RunClaim``: a second
    continue of that run (another click, or ``ixora agents continue``) is
    refused while the first executes, and the claim ends with the continue."""
    from types import SimpleNamespace

    from agno.os.interfaces.slack import executor, hitl

    from app.run_claims import RunClaim, RunClaimed

    slack.install()
    assert hitl.continue_run is executor.continue_run
    event = SimpleNamespace(run_id="run-1", user_id="U1", owner="U1")
    ctx = SimpleNamespace(entity_type="agent", entity_id="ibmi-agent")
    inside: list[str] = []

    async def agno_continue(*args: Any, **kwargs: Any) -> bool:
        inside.append(interface_run.get() or "")
        # The REST continue of the same run, arriving now.
        with pytest.raises(RunClaimed):
            await _elsewhere(RunClaim("run-1", "admin").acquire())
        return True

    monkeypatch.setitem(slack._AGNO, "continue_run", agno_continue)
    assert await executor.continue_run(event, None, ctx, []) is True
    assert inside == ["slack"]

    # The claim ended with the continue; held elsewhere, the click is refused.
    async with RunClaim("run-1", "admin"):
        with pytest.raises(executor.DecisionRefused, match="already being continued"):
            await _elsewhere(executor.continue_run(event, None, ctx, []))
    assert inside == ["slack"]
