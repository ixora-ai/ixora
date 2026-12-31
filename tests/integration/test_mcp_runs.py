"""The MCP run tools (``app.mcp_runs``) on the real app: token sign-in, agno's
durable queue and Postgres, with a scripted model.

``run_agent`` and ``run_team`` take ``background``; a run that outlasts the
wait returns its ids, and ``get_run`` returns its result. A paused run is
answered through ``continue_run``, the client's own prompt or a task, and its
approved call runs once.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.approval import approval
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.registry import Registry
from agno.team import Team
from agno.tools import tool
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app import queued_runs

PROTOCOL = "2026-07-28"
# Longer than 300 characters, where agno cuts what an approval shows.
SQL = (
    "UPDATE ORDERS SET STATUS = 'X' WHERE ID IN ("
    + ", ".join(str(i) for i in range(1000, 1100))
    + ") AND REGION = 'LAST'"
)
SLOW_SECONDS = 2.5  # longer than the wait that ``serve`` sets
RELEASE = threading.Event()  # ends the model's wait for "held"
KINDS = [("run_agent", {"agent_id": "writer"}), ("run_team", {"team_id": "crew"})]
# Who calls ``run_sql``: an agent, a team's leader, or a team's member.
WRITERS = pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("run_agent", {"agent_id": "writer", "message": "write"}),
        ("run_team", {"team_id": "crew", "message": "write"}),
        ("run_team", {"team_id": "crew", "message": "delegate"}),
    ],
    ids=["agent", "leader", "member"],
)
RAN: list[str] = []
CALLS = {
    "write": ("run_sql", {"statement": SQL}),
    "drop": ("drop_table", {"name": "ORDERS"}),
    "delegate": (
        "delegate_task_to_member",
        {"member_id": "member", "task": "write"},
    ),
}


@tool(requires_confirmation=True)
async def run_sql(statement: str) -> str:
    """Run an SQL statement."""
    RAN.append(statement)
    return "1 row"


@approval
@tool(requires_confirmation=True)
async def drop_table(name: str) -> str:
    """Drop a table, once an admin approves it."""
    RAN.append(name)
    return "dropped"


class ScriptedModel(Model):
    """Answers at once, after ``SLOW_SECONDS`` ("slow"), after the test sets
    ``RELEASE`` ("held"), or with a call of ``run_sql`` ("write"), of
    ``drop_table`` ("drop") or of the team's member, who writes ("delegate")."""

    def __init__(self) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        messages = kwargs.get("messages") or args[0]
        asked = [str(m.content) for m in messages if m.role == "user"][-1]
        if "slow" in asked:
            await asyncio.sleep(SLOW_SECONDS)
        while "held" in asked and not RELEASE.is_set():
            await asyncio.sleep(0.05)
        for word, (name, arguments) in CALLS.items():
            if word not in asked or any(m.role == "tool" for m in messages):
                continue
            call = {"name": name, "arguments": json.dumps(arguments)}
            return ModelResponse(
                role="assistant",
                tool_calls=[{"id": "c1", "type": "function", "function": call}],
            )
        return ModelResponse(role="assistant", content="ANSWER")

    async def ainvoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        yield await self.ainvoke(*args, **kwargs)

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        raise NotImplementedError

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
        return response

    def _parse_provider_response_delta(self, response: Any) -> Any:
        return response


class McpClient:
    """A client of ``/mcp`` on protocol 2026-07-28, as one signed-in person."""

    def __init__(
        self, http: TestClient, key: str, *, tasks: bool = False, asks: bool = False
    ) -> None:
        signed_in = http.post("/auth/token", headers={"Authorization": f"Bearer {key}"})
        assert signed_in.status_code == 200, signed_in.text
        self._http = http
        self._token = signed_in.json()["access_token"]
        self._capabilities: dict[str, Any] = {}
        if asks:
            self._capabilities["elicitation"] = {"form": {}}
        if tasks:
            self._capabilities["extensions"] = {"io.modelcontextprotocol/tasks": {}}

    def rpc(self, method: str, **params: Any) -> dict[str, Any]:
        meta = "io.modelcontextprotocol"
        params["_meta"] = {
            f"{meta}/protocolVersion": PROTOCOL,
            f"{meta}/clientCapabilities": self._capabilities,
            f"{meta}/clientInfo": {"name": "test", "version": "1"},
        }
        reply = self._http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": PROTOCOL,
                "Mcp-Method": method,
                "Mcp-Name": params.get("name") or params.get("taskId") or "",
            },
        )
        data = [
            line.removeprefix("data:")
            for line in reply.text.splitlines()
            if line.startswith("data:")
        ]
        body = json.loads(data[-1] if data else reply.text)
        return body.get("result", body)

    def call(self, tool_name: str, **arguments: Any) -> dict[str, Any]:
        """The structured result of a tool call that must succeed."""
        result = self.rpc("tools/call", name=tool_name, arguments=arguments)
        assert not result.get("isError"), result
        return result["structuredContent"]

    def error(self, tool_name: str, **arguments: Any) -> str:
        """The text of a tool call that must fail."""
        result = self.rpc("tools/call", name=tool_name, arguments=arguments)
        assert result.get("isError"), result
        return result["content"][0]["text"]


def _ref(run: dict[str, Any], ids: dict[str, str]) -> dict[str, str]:
    return {"run_id": run["run_id"], "session_id": run["session_id"], **ids}


def _exists(conn: Connection, table: str) -> bool:
    return conn.execute(
        text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}
    ).scalar_one()


def _ticket(engine: Engine, run_id: str) -> str | None:
    with engine.connect() as conn:
        if not _exists(conn, "ai.agno_jobs"):  # no queue has run on this database
            return None
        return conn.execute(
            text("SELECT status FROM ai.agno_jobs WHERE id = :id"), {"id": run_id}
        ).scalar()


def _settle(
    client: McpClient, run: dict[str, Any], ids: dict[str, str]
) -> dict[str, Any]:
    """Read ``run`` with ``get_run`` until it is no longer ``RUNNING``."""
    for _ in range(10):
        if run["status"] != "RUNNING":
            break
        run = client.call("get_run", **_ref(run, ids))
    return run


def _yes(run: dict[str, Any]) -> list[dict[str, Any]]:
    return [{**r, "confirmation": True} for r in run["requirements"]]


def _forget(engine: Engine) -> None:
    """Delete the rows these runs leave in agno's tables, which ``db_conn``
    does not empty: they belong to ``admin``, a name other tests use."""
    with engine.begin() as conn:
        for name in (
            "agno_sessions",
            "agno_runs",
            "agno_jobs",
            "agno_component_metrics",
            "agno_aggregate_metrics",
        ):
            if _exists(conn, f"ai.{name}"):
                conn.execute(text(f"DELETE FROM ai.{name}"))


Serve = Callable[..., Any]


@pytest.fixture
def serve(
    bound_engine: Engine, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Serve]:
    """``with serve(queue=...) as (http, admin_key, member_key)``."""
    import app.factory as factory
    import auth.caller as caller
    import auth.router as router_module
    import config
    import runtime.agents as agents_module
    import runtime.models as models_module
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.packs import Deployment
    from app.run_claims import ContinueClaimMiddleware, install_continue_claim
    from auth import issuer
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from runtime.guard import RunGuardMiddleware
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
    monkeypatch.setenv("IXORA_AUTH", "token")
    config.reload()
    issuer.signing_keys.cache_clear()
    monkeypatch.setattr(router_module, "_client_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(
        router_module,
        "get_connections_service",
        lambda: SimpleNamespace(default=lambda principal: None),
    )
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    monkeypatch.setattr(agents_module, "_code_components", {})
    monkeypatch.setattr(models_module, "stored_model", lambda component: None)
    model = ScriptedModel()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[model]))
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    monkeypatch.setattr(queued_runs, "WAIT_SECONDS", 2.0)
    RAN.clear()
    RELEASE.clear()

    @contextmanager
    def _serve(queue: bool = True) -> Iterator[tuple[TestClient, str, str]]:
        tools: list[Any] = [run_sql, drop_table]
        agent = Agent(id="writer", name="writer", model=model, tools=tools)
        member = Agent(id="member", name="member", model=model, tools=tools)
        team = Team(id="crew", name="crew", model=model, tools=tools, members=[member])
        monkeypatch.setattr(
            factory,
            "load_deployment",
            lambda path: Deployment([agent], [team], [], [], {}, []),
        )
        base_app = factory.ixora_base_app()
        base_app.add_middleware(ContinueClaimMiddleware)
        install_continue_claim()
        base_app.add_middleware(RunGuardMiddleware)
        base_app.add_middleware(DefinitionGuardMiddleware)
        base_app.add_middleware(caller.CallerMiddleware)
        agent_os, _ = factory.create_agent_os(
            name="AgentOS",
            deployment_config_path=None,
            tracing=False,
            durable_queue=queue,
            base_app=base_app,
        )
        app = agent_os.get_app()
        admin_key = generate_token()
        service.ensure_bootstrap_admin(hash_token(admin_key))
        code = service.invite("bob", "member", hours=1, created_by=None).code
        member_key = service.redeem(
            code, "a long enough passphrase", client="cli", label="laptop"
        ).key
        with TestClient(app, base_url="http://localhost:8000") as http:
            yield http, admin_key, member_key

    yield _serve
    RELEASE.set()
    issuer.signing_keys.cache_clear()
    _forget(bound_engine)


@pytest.mark.parametrize("queue", [True, False], ids=["queue", "in-process"])
def test_run_tools(serve: Serve, bound_engine: Engine, queue: bool) -> None:
    with serve(queue) as (http, key, _):
        client = McpClient(http, key)
        for name, ids in KINDS:
            RAN.clear()
            quick = client.call(name, message="hello", **ids)
            assert (quick["status"], quick["content"]) == ("COMPLETED", "ANSWER")
            assert _ticket(bound_engine, quick["run_id"]) == (
                "completed" if queue else None
            )

            RELEASE.clear()
            started = client.call(name, message="held", **ids)
            assert started["status"] == "RUNNING"
            assert "get_run" in started["content"]
            read = client.call("get_run", **_ref(started, ids))
            assert read["status"] == "RUNNING"
            RELEASE.set()
            ended = _settle(client, read, ids)
            assert (ended["status"], ended["content"]) == ("COMPLETED", "ANSWER")

            began = time.monotonic()
            whole = client.call(name, message="slow", background=False, **ids)
            assert whole["status"] == "COMPLETED"
            assert time.monotonic() - began >= SLOW_SECONDS
            assert _ticket(bound_engine, whole["run_id"]) is None

            paused = client.call(name, message="write", **ids)
            assert paused["status"] == "PAUSED"
            assert SQL in paused["content"]
            again = client.call("get_run", **_ref(paused, ids))
            assert again["requirements"] == paused["requirements"]
            done = client.call(
                "continue_run", requirements=_yes(paused), **_ref(paused, ids)
            )
            assert (done["status"], done["content"]) == ("COMPLETED", "ANSWER")
            client.rpc(  # a repeat: refused or answered, never run again
                "tools/call",
                name="continue_run",
                arguments={"requirements": _yes(paused), **_ref(paused, ids)},
            )
            assert RAN == [SQL]


@pytest.mark.parametrize("queue", [True, False], ids=["queue", "in-process"])
def test_a_continue_that_outlasts_the_wait_returns_the_run_id(
    serve: Serve, queue: bool
) -> None:
    ids = {"agent_id": "writer"}
    with serve(queue) as (http, key, _):
        client = McpClient(http, key)
        RELEASE.set()
        paused = client.call("run_agent", message="write held", **ids)
        assert paused["status"] == "PAUSED"
        RELEASE.clear()
        ref = _ref(paused, ids)
        going = client.call("continue_run", requirements=_yes(paused), **ref)
        assert going["status"] == "RUNNING"
        assert client.call("get_run", **ref)["status"] == "RUNNING"
        RELEASE.set()
        assert _settle(client, going, ids)["status"] == "COMPLETED"
        assert RAN == [SQL]


def test_a_queued_run_says_what_a_continue_without_answers_needs(serve: Serve) -> None:
    ids = {"agent_id": "writer"}
    with serve() as (http, key, _):
        client = McpClient(http, key)
        paused = client.call("run_agent", message="write", **ids)
        assert "run_needs_answers" in client.error("continue_run", **_ref(paused, ids))
        assert client.call("get_run", **_ref(paused, ids))["status"] == "PAUSED"
        assert RAN == []


def test_another_persons_run_is_out_of_reach(serve: Serve) -> None:
    ids = {"agent_id": "writer"}
    with serve() as (http, key, member_key):
        admin, member = McpClient(http, key), McpClient(http, member_key)
        own = member.call("run_agent", message="hello", **ids)
        assert member.call("get_run", **_ref(own, ids))["content"] == "ANSWER"

        paused = admin.call("run_agent", message="write", **ids)
        ref = _ref(paused, ids)
        for refused in (
            member.error("get_run", **ref),
            member.error("continue_run", requirements=_yes(paused), **ref),
            member.error(
                "run_agent", message="hello", session_id=paused["session_id"], **ids
            ),
        ):
            assert "ANSWER" not in refused and "UPDATE ORDERS" not in refused
        assert RAN == []


def test_get_run_refuses_what_it_cannot_read(serve: Serve) -> None:
    with serve() as (http, key, _):
        client = McpClient(http, key)
        run = client.call("run_agent", agent_id="writer", message="hello")
        ref = _ref(run, {})
        assert "exactly one" in client.error("get_run", **ref)
        client.error("get_run", team_id="crew", **ref)
        missing = {**ref, "run_id": "no-such-run", "agent_id": "writer"}
        assert "not found" in client.error("get_run", **missing)


@pytest.mark.parametrize("queue", [True, False], ids=["queue", "in-process"])
@WRITERS
def test_a_client_that_can_ask_shows_the_whole_statement(
    serve: Serve, queue: bool, name: str, arguments: dict[str, str]
) -> None:
    with serve(queue) as (http, key, _):
        client = McpClient(http, key, asks=True)
        asked = client.rpc("tools/call", name=name, arguments=arguments)
        assert asked["resultType"] == "input_required", asked
        ((question, request),) = asked["inputRequests"].items()
        assert SQL in json.dumps(request)
        assert RAN == []
        yes = {question: {"action": "accept", "content": {"confirm": True}}}
        for _ in range(2):  # a client may send its answer twice
            answered = client.rpc(
                "tools/call", name=name, arguments=arguments, inputResponses=yes
            )
            assert answered["structuredContent"]["status"] == "COMPLETED", answered
        assert RAN == [SQL]


@WRITERS
def test_a_declined_statement_does_not_run(
    serve: Serve, name: str, arguments: dict[str, str]
) -> None:
    with serve() as (http, key, _):
        client = McpClient(http, key, asks=True)
        asked = client.rpc("tools/call", name=name, arguments=arguments)
        ((question, _),) = asked["inputRequests"].items()
        answered = client.rpc(
            "tools/call",
            name=name,
            arguments=arguments,
            inputResponses={question: {"action": "decline"}},
        )
        assert answered["structuredContent"]["status"] == "COMPLETED", answered
        assert RAN == []


@pytest.mark.parametrize("tasks", [True, False], ids=["task", "call"])
@pytest.mark.parametrize(("name", "ids"), KINDS)
def test_an_admins_approval_is_never_asked_of_the_client(
    serve: Serve, name: str, ids: dict[str, str], tasks: bool
) -> None:
    arguments = {"message": "drop", **ids}
    with serve() as (http, key, _):
        client = McpClient(http, key, tasks=tasks, asks=True)
        run = client.rpc("tools/call", name=name, arguments=arguments)
        if tasks:
            for _ in range(60):
                task = client.rpc("tasks/get", taskId=run["taskId"])
                if task.get("statusMessage"):
                    break
                time.sleep(0.1)
            assert (task["status"], "inputRequests" in task) == ("working", False)
            assert "admin approval" in task["statusMessage"]
        else:
            assert run["structuredContent"]["status"] == "PAUSED", run
        assert RAN == []


@pytest.mark.parametrize("queue", [True, False], ids=["queue", "in-process"])
@WRITERS
def test_a_client_with_tasks_gets_a_run_as_a_task(
    serve: Serve, queue: bool, name: str, arguments: dict[str, str]
) -> None:
    with serve(queue) as (http, key, _):
        client = McpClient(http, key, tasks=True, asks=True)

        def until(task_id: str, status: str) -> dict[str, Any]:
            for _ in range(60):
                task = client.rpc("tasks/get", taskId=task_id)
                if task["status"] == status:
                    return task
                time.sleep(0.1)
            raise AssertionError(f"never {status}: {task}")

        task = client.rpc("tools/call", name=name, arguments=arguments)
        waiting = until(task["taskId"], "input_required")
        ((question, request),) = waiting["inputRequests"].items()
        assert SQL in json.dumps(request)
        yes = {question: {"action": "accept", "content": {"confirm": True}}}
        client.rpc("tasks/update", taskId=task["taskId"], inputResponses=yes)
        done = until(task["taskId"], "completed")
        assert done["result"]["structuredContent"]["content"] == "ANSWER"
        assert RAN == [SQL]

        # A caller that wants the answer in the call gets no task.
        whole = client.call(name, **{**arguments, "message": "hello"}, background=False)
        assert whole["content"] == "ANSWER"
