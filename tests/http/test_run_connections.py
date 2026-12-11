"""A run's own connections, through agno's real run routes.

``POST /agents/{id}/runs`` takes the form field ``connections`` (a JSON
object from source name to connection name). The run guard checks it, takes
it out of the body, and publishes the route; the agent's pre-hook
(:func:`runtime.override.pre_hook`) records the row and marks the run. Each
refusal of section 4.4 is answered before the run starts, and a run that
overrides a Toolbox source asks the guard's lease step for the process of the
route's connections. The stored agent, the connections, the row store and the
lease step are fakes; nothing opens a connection.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.exceptions import InputCheckError
from agno.models.openai import OpenAIChat
from agno.os import AgentOS
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

import app._agent_load  # noqa: F401  — installs the run-model patch
import runtime.guard as guard_mod
import runtime.override as override_mod
from app.errors import ApiError
from auth.context import current_principal
from auth.principals import Principal
from runtime.agents import MANAGED_BY, StoredAgent

DEVUSER = Principal(uuid4(), "devuser", "member", False)
ADMIN = Principal(uuid4(), "admin", "admin", True)
CI = Principal(DEVUSER.id, "devuser", "member", False, via="sa:ci-runner")
SCHEDULER = Principal(DEVUSER.id, "devuser", "member", False, via="__scheduler__")

AGENT_CONN = uuid4()
# The guard's own reader; tests/http/conftest.py stubs it for every test.
_real_paused_run_metadata = guard_mod._paused_run_metadata


@dataclass
class _Conn:
    id: UUID
    name: str
    type: str
    scope: str = "personal"
    owner: str = "devuser"
    owner_disabled: bool = False


@dataclass
class _Connections:
    """The connections each name resolves to for the caller."""

    named: dict[str, _Conn] = field(default_factory=dict)

    def resolve(self, principal: Principal, name: str) -> _Conn:
        found = self.named.get(name)
        if found is None:
            raise ApiError(400, "source_connection_not_found", f"no {name}")
        if found.type == "sqlite" and not principal.is_admin:
            raise ApiError(403, "sqlite_admin_only", "admins only")
        return found

    def by_ids(self, ids: Any) -> dict[UUID, _Conn]:
        wanted = set(ids)
        return {c.id: c for c in self.named.values() if c.id in wanted}


def _config(**dependencies: Any) -> dict[str, Any]:
    return {
        "id": "probe",
        "metadata": {"ixora": {"managed_by": MANAGED_BY, "manifest": "ixora/v3"}},
        "dependencies": {
            "sources": {
                "system": {
                    "type": "ibmi",
                    "connection": str(AGENT_CONN),
                    "access": "read_only",
                },
                "shop": {"type": "postgres", "connection": str(uuid4())},
            },
            "allow_override": True,
            **dependencies,
        },
    }


class _As:
    """Sets the request's principal, as ixora's caller middleware does."""

    def __init__(self, app: ASGIApp, caller: list[Principal | None]) -> None:
        self.app = app
        self.caller = caller

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = current_principal.set(self.caller[0])
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(token)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The stored agent's config, the caller, the connections and the rows."""
    mine = _Conn(uuid4(), "my_system", "ibmi")
    state: dict[str, Any] = {
        "config": _config(),
        "caller": [DEVUSER],
        "connections": _Connections(
            {
                "my_system": mine,
                "my_shop": _Conn(uuid4(), "my_shop", "postgres"),
                "inventory": _Conn(uuid4(), "inventory", "sqlite", "instance"),
                "gone_owner": _Conn(uuid4(), "gone_owner", "ibmi", owner_disabled=True),
            }
        ),
        "rows": {},
        "mine": mine,
        "seen": [],
    }

    def stored_agent(agent_id: str, user_id: str | None = None) -> StoredAgent:
        return StoredAgent(
            agent_id, "probe", 1, state["config"], state["config"]["metadata"]["ixora"]
        )

    monkeypatch.setattr(guard_mod, "stored_agent", stored_agent)
    monkeypatch.setattr(guard_mod, "_conversion_refusal", lambda *a: None)
    # The Toolbox lease step: records what the guard asks it for, and
    # answers ``state["toolbox"]`` (no refusal and no lease by default).
    state["toolbox"] = (None, {})
    state["leased"] = []

    def toolbox(*args: Any) -> Any:
        state["leased"].append(args)
        return state["toolbox"]

    monkeypatch.setattr(guard_mod, "_toolbox_refusal", toolbox)
    monkeypatch.setattr(guard_mod, "_continue_refusal", toolbox)
    monkeypatch.setattr(guard_mod, "connection_refusal", lambda *a: None)
    monkeypatch.setattr(
        "connections.service.get_connections_service", lambda: state["connections"]
    )

    def record(run_id: str, route: override_mod.RunRoute) -> None:
        state["rows"][run_id] = override_mod._Row(route.agent_id, dict(route.overrides))

    monkeypatch.setattr(override_mod, "record", record)
    monkeypatch.setattr(override_mod, "_read", lambda run_id: state["rows"].get(run_id))
    return state


@pytest.fixture
def client(world: dict[str, Any]) -> TestClient:
    def stop(run_context: Any) -> None:
        world["seen"].append(
            (
                run_context.run_id,
                override_mod.run_route.get(),
                dict(run_context.metadata or {}),
            )
        )
        raise InputCheckError("stopped before the model call")

    agent = Agent(
        id="probe",
        name="probe",
        model=OpenAIChat(id="agents-own"),
        # The real run check first, as app._agent_load attaches it; then a
        # recorder that ends the run before any model call.
        pre_hooks=[override_mod.pre_hook("probe", world["config"]), stop],
        metadata={"ixora": {"managed_by": MANAGED_BY}},
        telemetry=False,
    )
    app = AgentOS(agents=[agent], telemetry=False).get_app()
    app.add_middleware(guard_mod.RunGuardMiddleware)
    app.add_middleware(_As, caller=world["caller"])
    return TestClient(app)


def _run(client: TestClient, connections: Any, **form: str) -> Any:
    raw = connections if isinstance(connections, str) else json.dumps(connections)
    return client.post(
        "/agents/probe/runs",
        data={"message": "hi", "stream": "false", "connections": raw, **form},
    )


def test_an_override_is_recorded_and_the_run_is_marked(
    client: TestClient, world: dict[str, Any]
) -> None:
    resp = _run(client, {"system": "my_system"})
    assert resp.status_code == 200, resp.text
    [(run_id, route, metadata)] = world["seen"]
    assert route.overrides == {"system": world["mine"].id}
    assert route.caller == DEVUSER
    assert metadata[override_mod.OVERRIDE_MARKER] is True
    assert world["rows"][run_id].overrides == {"system": world["mine"].id}


def test_a_run_without_connections_records_nothing(
    client: TestClient, world: dict[str, Any]
) -> None:
    resp = client.post("/agents/probe/runs", data={"message": "hi", "stream": "false"})
    assert resp.status_code == 200
    [(_, route, metadata)] = world["seen"]
    assert route is None
    assert override_mod.OVERRIDE_MARKER not in metadata
    assert world["rows"] == {}


def _refused(resp: Any, status: int, error_id: str, world: dict[str, Any]) -> None:
    assert (resp.status_code, resp.json()["error_id"]) == (status, error_id), resp.text
    assert world["seen"] == []  # the run never started
    assert world["rows"] == {}


@pytest.mark.parametrize("caller", [CI, SCHEDULER, None])
def test_only_a_person_may_override(
    client: TestClient, world: dict[str, Any], caller: Principal | None
) -> None:
    world["caller"][0] = caller
    _refused(_run(client, {"system": "my_system"}), 403, "override_people_only", world)


def test_an_agent_that_does_not_allow_it_is_refused(
    client: TestClient, world: dict[str, Any]
) -> None:
    world["config"]["dependencies"]["allow_override"] = False
    _refused(_run(client, {"system": "my_system"}), 403, "override_not_allowed", world)


def test_a_version_without_the_key_does_not_allow_it(
    client: TestClient, world: dict[str, Any]
) -> None:
    del world["config"]["dependencies"]["allow_override"]
    _refused(_run(client, {"system": "my_system"}), 403, "override_not_allowed", world)


def test_a_personal_toolkit_turns_override_off(
    client: TestClient, world: dict[str, Any]
) -> None:
    world["config"]["dependencies"]["toolkits"] = [
        {"name": "crm", "scope": "personal", "owner": "devuser"}
    ]
    _refused(
        _run(client, {"system": "my_system"}), 409, "override_personal_toolkit", world
    )


@pytest.mark.parametrize(
    ("connections", "status", "error_id"),
    [
        ({"nope": "my_system"}, 400, "override_unknown_source"),
        ({"system": "nobody"}, 404, "connection_not_found"),
        ({"system": "my_shop"}, 400, "override_type_mismatch"),
        ({"system": "gone_owner"}, 409, "connection_owner_disabled"),
        ({"shop": "inventory"}, 403, "sqlite_admin_only"),
        ("not json", 400, "invalid_request"),
        ({"system": 3}, 400, "invalid_request"),
    ],
)
def test_each_refusal_is_answered_before_the_run(
    client: TestClient,
    world: dict[str, Any],
    connections: Any,
    status: int,
    error_id: str,
) -> None:
    _refused(_run(client, connections), status, error_id, world)
    assert world["leased"] == []  # no Toolbox process for a refused run


def test_a_toolbox_source_is_overridden_on_its_override_process(
    client: TestClient, world: dict[str, Any]
) -> None:
    """The guard leases the Toolbox process of the route's connections, and
    the pre-hook records the row for the run."""
    my_shop = world["connections"].named["my_shop"]
    resp = _run(client, {"shop": "my_shop", "system": "my_system"})
    assert resp.status_code == 200, resp.text
    [(kind, agent_id, _, _, overrides)] = world["leased"]
    assert (kind, agent_id) == ("agents", "probe")
    assert overrides == {"shop": my_shop.id, "system": world["mine"].id}
    [(run_id, route, metadata)] = world["seen"]
    assert route.overrides == overrides
    assert metadata[override_mod.OVERRIDE_MARKER] is True
    assert world["rows"][run_id].overrides == overrides


def test_an_admin_may_name_a_sqlite_connection(
    client: TestClient, world: dict[str, Any]
) -> None:
    world["caller"][0] = ADMIN
    sqlite = _Conn(uuid4(), "inv_file", "sqlite", "instance")
    world["connections"].named["inv_file"] = sqlite
    world["config"]["dependencies"]["sources"]["inv"] = {
        "type": "sqlite",
        "connection": str(uuid4()),
    }
    resp = _run(client, {"inv": "inv_file"})
    assert resp.status_code == 200, resp.text
    assert world["leased"][0][-1] == {"inv": sqlite.id}


def test_an_override_at_the_ceiling_is_refused_before_the_run(
    client: TestClient, world: dict[str, Any]
) -> None:
    world["toolbox"] = (
        ApiError(503, "toolbox_at_capacity", "busy", headers={"Retry-After": "5"}),
        {},
    )
    resp = _run(client, {"shop": "my_shop"})
    _refused(resp, 503, "toolbox_at_capacity", world)
    assert resp.headers["retry-after"] == "5"


@pytest.mark.parametrize("background", ["true", "t", "y", "ON", "1"])
def test_a_background_run_takes_no_override(
    client: TestClient, world: dict[str, Any], background: str
) -> None:
    """Every spelling agno's ``background: bool`` form field reads as true
    is a background run (pydantic reads ``t`` and ``y`` too)."""
    _refused(
        _run(client, {"system": "my_system"}, background=background),
        400,
        "override_not_supported",
        world,
    )


def test_a_team_run_takes_no_override(world: dict[str, Any]) -> None:
    from agno.team import Team

    team = Team(id="crew", name="crew", members=[], telemetry=False)
    app = AgentOS(teams=[team], telemetry=False).get_app()
    app.add_middleware(guard_mod.RunGuardMiddleware)
    resp = TestClient(app).post(
        "/teams/crew/runs",
        data={"message": "hi", "connections": json.dumps({"system": "my_system"})},
    )
    assert (resp.status_code, resp.json()["error_id"]) == (
        400,
        "override_not_supported",
    )


def test_a_continue_takes_no_connections(
    client: TestClient, world: dict[str, Any]
) -> None:
    resp = client.post(
        "/agents/probe/runs/run-1/continue",
        data={"connections": json.dumps({"system": "my_system"})},
    )
    assert (resp.status_code, resp.json()["error_id"]) == (
        400,
        "override_not_supported",
    )


def test_a_continue_of_a_marked_run_without_a_row_is_gone(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    refusal, route = override_mod.continue_refusal(
        "probe", "run-1", {override_mod.OVERRIDE_MARKER: True}, DEVUSER
    )
    assert refusal is not None and refusal.error_id == "override_connection_gone"
    assert refusal.status_code == 409 and route is None


def test_a_continue_runs_on_the_connections_it_paused_on(
    world: dict[str, Any],
) -> None:
    mine = world["mine"]
    world["rows"]["run-1"] = override_mod._Row("probe", {"system": mine.id})
    refusal, route = override_mod.continue_refusal("probe", "run-1", None, ADMIN)
    assert refusal is None and route is not None
    assert route.overrides == {"system": mine.id}
    # The connection was removed since: the approval cannot run.
    del world["connections"].named["my_system"]
    refusal, _ = override_mod.continue_refusal("probe", "run-1", None, ADMIN)
    assert refusal is not None and refusal.error_id == "override_connection_gone"


def test_a_continue_on_a_disabled_owners_connection_is_refused(
    world: dict[str, Any],
) -> None:
    gone = world["connections"].named["gone_owner"]
    world["rows"]["run-1"] = override_mod._Row("probe", {"system": gone.id})
    refusal, _ = override_mod.continue_refusal("probe", "run-1", None, ADMIN)
    assert refusal is not None and refusal.error_id == "connection_owner_disabled"


def test_a_continue_of_an_unmarked_run_passes(world: dict[str, Any]) -> None:
    assert override_mod.continue_refusal("probe", "run-1", {}, DEVUSER) == (None, None)


@pytest.mark.parametrize(
    ("stored", "row", "status", "error_id"),
    [
        ({override_mod.OVERRIDE_MARKER: True}, False, 409, "override_connection_gone"),
        ({override_mod.OVERRIDE_MARKER: True}, True, 200, None),
        ({}, False, 200, None),
    ],
)
def test_the_guard_checks_a_continue_against_the_paused_run(
    client: TestClient,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    stored: dict[str, Any],
    row: bool,
    status: int,
    error_id: str | None,
) -> None:
    """A REST continue reads the paused run's stored metadata from its
    session: a marked run without a row is refused before agno continues
    it."""
    from types import SimpleNamespace

    reads: list[tuple[str, str | None]] = []

    class _Db:
        def get_session(self, session_id: str, **kwargs: Any) -> Any:
            reads.append((session_id, kwargs.get("user_id")))
            run = SimpleNamespace(metadata=stored)
            return SimpleNamespace(get_run=lambda run_id: run)

    monkeypatch.setattr(guard_mod, "get_postgres_db", _Db)
    monkeypatch.setattr(guard_mod, "_paused_run_metadata", _real_paused_run_metadata)
    if row:
        world["rows"]["run-1"] = override_mod._Row(
            "probe", {"system": world["mine"].id}
        )
    resp = client.post("/agents/probe/runs/run-1/continue", data={"session_id": "s"})
    assert reads == [("s", None)]
    if error_id is not None:
        assert (resp.status_code, resp.json()["error_id"]) == (status, error_id)
    else:
        # Past the guard: agno takes the continue (and finds no run in its
        # own store, which these tests do not fill).
        assert resp.status_code != 409
        assert "override_connection_gone" not in resp.text


def test_a_continue_leases_the_process_its_run_paused_on(
    client: TestClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A continue of a run that overrode a Toolbox source asks for the
    process of the row's connections, whoever approves it."""
    from types import SimpleNamespace

    class _Db:
        def get_session(self, session_id: str, **kwargs: Any) -> Any:
            run = SimpleNamespace(metadata={override_mod.OVERRIDE_MARKER: True})
            return SimpleNamespace(get_run=lambda run_id: run)

    monkeypatch.setattr(guard_mod, "get_postgres_db", _Db)
    monkeypatch.setattr(guard_mod, "_paused_run_metadata", _real_paused_run_metadata)
    my_shop = world["connections"].named["my_shop"]
    world["rows"]["run-1"] = override_mod._Row("probe", {"shop": my_shop.id})
    world["caller"][0] = ADMIN
    client.post("/agents/probe/runs/run-1/continue", data={"session_id": "s"})
    [(kind, agent_id, run_id, session_id, _, overrides)] = world["leased"]
    assert (kind, agent_id, run_id, session_id) == ("agents", "probe", "run-1", "s")
    assert overrides == {"shop": my_shop.id}


def _schedule_request() -> Request:
    return Request(
        {"type": "http", "method": "POST", "path": "/schedules", "headers": []}
    )


def test_a_schedule_cannot_carry_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard_mod, "get_scoped_user_id", lambda request: None)
    body = json.dumps(
        {
            "endpoint": "/agents/probe/runs",
            "method": "POST",
            "payload": {"message": "hi", "connections": {"system": "my_system"}},
        }
    ).encode()
    refusal = guard_mod._schedule_refusal(body, None, _schedule_request())
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (403, "override_people_only")


def test_a_pre_hook_that_cannot_write_the_row_ends_the_run(
    world: dict[str, Any],
) -> None:
    """The run ends with the error and makes no tool call."""
    import asyncio

    called: list[str] = []

    def lookup() -> str:
        """A tool that must not run."""
        called.append("lookup")
        return "x"

    def broken(run_id: str, route: override_mod.RunRoute) -> None:
        raise RuntimeError("database down")

    agent = Agent(
        id="probe",
        model=OpenAIChat(id="never-called", api_key="x"),
        tools=[lookup],
        pre_hooks=[override_mod.pre_hook("probe", world["config"])],
        telemetry=False,
    )
    token = override_mod.run_route.set(
        override_mod.RunRoute("probe", {"system": world["mine"].id}, DEVUSER)
    )
    original = override_mod.record
    override_mod.record = broken  # type: ignore[assignment]
    try:
        output = asyncio.run(agent.arun("hi"))
    finally:
        override_mod.record = original  # type: ignore[assignment]
        override_mod.run_route.reset(token)
    assert str(output.status) == "RunStatus.error" or output.status.value == "ERROR"
    assert "could not be recorded" in str(output.content)
    assert called == []
