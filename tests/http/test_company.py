"""Company OS and Ixora Assistant on the app ``app.factory.create_agent_os``
builds in token mode (agno's role store with the shipped roles, on SQLite).

- With ``company=True``, AgentOS serves Company and Ixora Assistant; without
  it, neither. Mini Agent is served for Company only and never listed.
- A member reads Company records and creates their own, through the REST
  routes and through Ixora Assistant's Company tools alike (a chat over the
  run route, on a scripted model); the company details, the decision log and
  the company wiki stay with admins.
- Platform Builder writes no ``metadata.ixora`` and edits no manifest agent,
  also when a member reaches it through Ixora Assistant; the boot stops when it
  cannot be guarded.
- Ixora Assistant's team rejects a paused run on the server when the person
  rejects ``continue_paused_run``; the boot stops when that cannot be attached.
- Ixora Assistant, Platform Builder, Mini Agent and the Company config
  follow a change of the platform default model.
- A scheduler-fired run (a Routine's) passes the caller middleware and the
  run guard as its owner; a Task's dispatch needs the owner's tasks:write.
- A background run that the durable queue worker would run refuses a
  per-run model (one with an upload runs in-process and keeps it), and so
  does a schedule whose payload names one.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.os import AgentOS
from agno.os.authz.provider import AuthorizationContext
from agno.os.utils import flatten_routes
from agno.team import Team
from agno.registry._reserved import MINI_AGENT_ID
from agno.run.authorization import AUTHORIZATION_HEADER, RunAuthorization
from agno.tools.studio import StudioTools
from agno.tools.studio_runner import StudioRunnerTools
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import agents.base as base
import runtime.models as models_mod
from app.assistant_approvals import AssistantTeam
from app.company import (
    _BuilderStudioTools,
    _pass_paused_runs_through,
    _reject_on_the_server,
    wire_company,
)
from auth.principals import Principal
from runtime.router import CODE_AGENT_IDS
from tests.http.conftest import INTERNAL_TOKEN, Callers

MEMBER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
COMPANY = {
    "scheduler": True,
    "scheduler_base_url": "http://127.0.0.1:8000",
    "company": True,
    "durable_queue": True,
}


@pytest.fixture
def followers(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The default-model followers this test registers, apart from other
    tests' apps."""
    registered: list[Any] = []
    monkeypatch.setattr(models_mod, "_followers", registered)
    return registered


@pytest.fixture
def company(
    build: Callable[..., FastAPI], callers: Callers, followers: list[Any]
) -> FastAPI:
    app = build(agents=[Agent(id="ibmi-agent", name="ibmi-agent")], **COMPANY)
    app.state.internal_service_token = INTERNAL_TOKEN
    return app


def _os(app: FastAPI) -> AgentOS:
    agent_os: AgentOS = app.state.test_agent_os
    return agent_os


# --------------------------------------------------------------------------
# Construction
# --------------------------------------------------------------------------


def test_company_serves_ixora_assistant_and_hides_mini_agent(company: FastAPI) -> None:
    agent_os = _os(company)

    assert agent_os.company is not None
    assert agent_os.company.name == "Ixora"
    assert agent_os.queue is not None and agent_os.queue.durable
    assert [t.id for t in agent_os.teams or []] == ["superagent"]
    assert MINI_AGENT_ID in [a.id for a in agent_os.agents or []]
    # GET /agents:runtime lists what GET /agents lists: no Mini Agent.
    assert getattr(company.state, CODE_AGENT_IDS) == ["ibmi-agent"]
    # Ixora Assistant has no documentation server: the API makes no outbound call.
    assert agent_os._manager is not None
    assert agent_os._manager.config.access_docs is False
    # Ixora Assistant reports finished background work in the conversation.
    assert agent_os._manager.config.report_finished_work is True


def test_the_manager_team_is_served_as_ixora_assistant(
    company: FastAPI, callers: Callers
) -> None:
    """The team keeps the id ``superagent`` and carries the name Ixora
    Assistant; agno's manager prompt calls itself Super Agent, so the extra
    instructions give the name."""
    agent_os = _os(company)
    assert agent_os._manager is not None
    instructions = agent_os._manager.config.instructions or ""
    assert "Your name is Ixora Assistant" in instructions

    team = TestClient(company).get("/teams/superagent", headers=callers.headers(MEMBER))
    assert team.status_code == 200, team.text
    assert team.json()["name"] == "Ixora Assistant"


def test_without_company_neither_is_served(
    build: Callable[..., FastAPI], followers: list[Any]
) -> None:
    app = build(scheduler=True, scheduler_base_url="http://127.0.0.1:8000")
    agent_os = _os(app)

    assert agent_os.company is None and agent_os.manager is None
    assert agent_os.queue is None
    assert not any(
        isinstance(r, APIRoute) and r.path.startswith("/company")
        for r in flatten_routes(app.routes)
    )
    assert followers == []


def test_company_without_the_queue_warns_through_agnos_logger(
    build: Callable[..., FastAPI],
    followers: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """app.factory's logger has no handler, so the warning goes through
    agno's, which prints its level like the boot lines around it."""
    import app.factory as factory

    warned: list[str] = []
    monkeypatch.setattr(factory, "log_warning", warned.append)
    build(**{**COMPANY, "durable_queue": False})
    assert warned == [
        "Company is on with IXORA_DURABLE_QUEUE off: Routines fire only with "
        "IXORA_SCHEDULER, and Tasks run only with IXORA_DURABLE_QUEUE."
    ]


def test_an_app_built_without_company_has_none(
    build: Callable[..., FastAPI], followers: list[Any]
) -> None:
    """Company, its manager and the queue are opt-in arguments of
    ``create_agent_os``."""
    agent_os = _os(build())

    assert agent_os.company is None and agent_os.manager is None
    assert agent_os.queue is None


# --------------------------------------------------------------------------
# Members read, and change nothing
# --------------------------------------------------------------------------


def test_a_member_reads_company_records_and_writes_only_owned_ones(
    company: FastAPI, callers: Callers
) -> None:
    """A member reads every Company record and creates their own; records with
    no owner to check (the company details, the decision log, the company
    wiki) and deleting a Routine stay with admins (app.company_access checks
    owners: tests/http/test_company_access.py)."""
    client = TestClient(company)
    member, admin = callers.headers(MEMBER), callers.headers(ADMIN)

    assert client.get("/company/goals", headers=member).status_code == 200
    assert client.get("/company/details", headers=member).status_code in (200, 404)
    for method, path in (
        ("PATCH", "/company/details"),
        ("POST", "/company/decisions"),
        ("DELETE", "/company/routines/r1"),
    ):
        response = client.request(method, path, json={}, headers=member)
        assert response.status_code == 403, (method, path, response.text)
    wiki = client.put(
        "/company/wiki/home.md",
        json={"content": "x", "expected_version": 0},
        headers=member,
    )
    assert (wiki.status_code, wiki.json()["error_id"]) == (403, "not_owner")

    created = client.post("/company/goals", json={"name": "Order desk"}, headers=member)
    assert created.status_code == 201, created.text
    assert created.json()["user_id"] == "devuser"
    listed = client.get("/company/goals", headers=admin).json()
    assert [p["name"] for p in listed["data"]] == ["Order desk"]


def test_setup_creates_a_goal_with_a_routine_on_mini_agent(
    company: FastAPI, callers: Callers
) -> None:
    client = TestClient(company)
    admin = callers.headers(ADMIN)

    setup = client.post(
        "/company/setup",
        json={
            "name": "ACMEDEV operations",
            "objective": "Watch the ACMEDEV system.",
            "sources": [
                {"type": "website", "reference": "https://www.ibm.com/docs/en/i"}
            ],
            "routines": [
                {
                    "name": "daily-summary",
                    "template": "summary",
                    "cron_expr": "0 9 * * *",
                }
            ],
        },
        headers=admin,
    )
    assert setup.status_code == 201, setup.text

    routines = client.get("/company/routines", headers=callers.headers(MEMBER))
    assert routines.status_code == 200, routines.text
    [routine] = routines.json()["data"]
    assert routine["name"].endswith("daily-summary")
    assert routine["endpoint"] == f"/agents/{MINI_AGENT_ID}/runs"


class _Scripted(Model):
    """A model that calls the tools its script lists, one list per turn, then
    answers ``DONE``; it records each tool result it is shown."""

    def __init__(self, script: list[list[tuple[str, dict[str, Any]]]]) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")
        self.script = script
        self.results: list[tuple[str | None, str]] = []

    def _next(self, messages: Any) -> ModelResponse:
        for message in messages or []:
            if getattr(message, "role", None) == "tool":
                seen = (message.tool_name, str(message.content))
                if seen not in self.results:
                    self.results.append(seen)
        if not self.script:
            return ModelResponse(role="assistant", content="DONE")
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": f"call_{uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for name, args in self.script.pop(0)
            ],
        )

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _chat(app: FastAPI, headers: dict[str, str]) -> None:
    """Chat with Ixora Assistant through its run route, as the caller of
    ``headers``."""
    ran = TestClient(app).post(
        "/teams/superagent/runs",
        data={"message": "go", "stream": "false"},
        headers=headers,
    )
    assert ran.status_code == 200, ran.text
    assert ran.json()["status"] == "COMPLETED", ran.text


def test_ixora_assistant_acts_under_a_members_company_scopes(
    company: FastAPI, callers: Callers
) -> None:
    """Ixora Assistant's Company tools act under the chatting caller's scopes,
    as agno gives them to a real request: a member creates a Goal they own,
    and is refused the company details (company:write) as the REST route
    refuses them; an admin is not."""
    manager = _os(company)._manager
    assert manager is not None
    client = TestClient(company)
    admin = callers.headers(ADMIN)

    manager.team.model = model = _Scripted(
        [
            [("create_company_goal", {"name": "Order desk"})],
            [("update_company_details", {"name": "ACMEDEV"})],
        ]
    )
    _chat(company, callers.headers(MEMBER))
    assert model.results[1] == (
        "update_company_details",
        "Permission required: company:write",
    )
    [goal] = client.get("/company/goals", headers=admin).json()["data"]
    assert (goal["name"], goal["user_id"]) == ("Order desk", "devuser")

    manager.team.model = model = _Scripted(
        [[("update_company_details", {"name": "ACMEDEV"})]]
    )
    _chat(company, admin)
    [(tool, result)] = model.results
    assert "Permission required" not in result, result


# --------------------------------------------------------------------------
# Platform Builder
# --------------------------------------------------------------------------


def test_platform_builder_writes_no_ixora_metadata(company: FastAPI) -> None:
    """metadata.ixora marks a definition a manifest defines and names who
    applied it, which decides whose personal toolkits an agent may use: only
    ``ixora agents apply`` and ``ixora teams apply`` write it, and Platform
    Builder edits neither a manifest agent nor a manifest team."""
    manager = _os(company)._manager
    assert manager is not None
    [studio] = [t for t in manager.builder.tools or [] if hasattr(t, "create_agent")]
    assert type(studio) is _BuilderStudioTools

    forged = {"ixora": {"managed_by": "manifest", "applied_by": "admin"}}
    refused = json.loads(
        studio._apply_component_fields(
            Agent(id="x"), is_edit=False, replaced_keys=set(), metadata=forged
        )
    )
    assert refused["error"]["code"] == "invalid_request"
    assert "metadata.ixora" in refused["error"]["message"]

    managed = Agent(id="order-holds", metadata=forged)
    edit = json.loads(
        studio._apply_component_fields(
            managed, is_edit=True, replaced_keys=set(), instructions="x"
        )
    )
    assert edit["error"]["code"] == "invalid_request"
    assert edit["error"]["message"] == (
        "order-holds is defined by a manifest; it changes only "
        "through `ixora agents apply`."
    )

    team = Team(id="shop-team", members=[], metadata=forged)
    team_edit = json.loads(
        studio._apply_component_fields(
            team, is_edit=True, replaced_keys=set(), instructions="x"
        )
    )
    assert team_edit["error"]["code"] == "invalid_request"
    assert team_edit["error"]["message"] == (
        "shop-team is defined by a manifest; it changes only "
        "through `ixora teams apply`."
    )

    plain = Agent(id="y")
    assert (
        studio._apply_component_fields(
            plain, is_edit=False, replaced_keys=set(), metadata={"team": "ops"}
        )
        is None
    )
    assert plain.metadata == {"team": "ops"}


def test_platform_builder_writes_no_ixora_metadata_on_workflows(
    company: FastAPI, callers: Callers
) -> None:
    """agno's create_workflow and edit_workflow set ``metadata`` directly, so
    the registered tools themselves refuse ``metadata.ixora``."""
    manager = _os(company)._manager
    assert manager is not None
    [studio] = [t for t in manager.builder.tools or [] if hasattr(t, "create_agent")]
    forged = {"ixora": {"managed_by": "manifest", "applied_by": "admin"}}
    steps = [{"name": "echo", "agent_id": "ibmi-agent"}]

    create = studio.functions["create_workflow"].entrypoint
    refused = json.loads(
        create(name="flow", steps=steps, component_id="flow", metadata=forged)
    )
    assert refused["error"]["message"] == (
        "metadata.ixora is reserved: only `ixora agents apply` writes it."
    )
    created = json.loads(
        create(name="flow", steps=steps, component_id="flow", publish=True)
    )
    assert created["ok"] is True, created

    edit = studio.functions["edit_workflow"].entrypoint
    refused = json.loads(edit(workflow_id="flow", metadata=forged, publish=True))
    assert "metadata.ixora" in refused["error"]["message"]

    configs = TestClient(company).get(
        "/components/flow/configs", headers=callers.headers(ADMIN)
    )
    assert configs.status_code == 200, configs.text
    [stored] = configs.json()
    assert "ixora" not in (stored["config"].get("metadata") or {})


def test_platform_builder_refuses_ixora_metadata_through_ixora_assistant(
    company: FastAPI, callers: Callers
) -> None:
    """A member who asks Ixora Assistant to have Platform Builder create an
    agent with ``metadata.ixora`` is refused, and nothing is written."""
    manager = _os(company)._manager
    assert manager is not None
    forged = {"ixora": {"managed_by": "manifest", "applied_by": "admin"}}
    manager.team.model = _Scripted(
        [
            [
                (
                    "delegate_task_to_member",
                    {"member_id": "platform-builder", "task": "create it"},
                )
            ]
        ]
    )
    manager.builder.model = builder = _Scripted(
        [
            [
                (
                    "create_agent",
                    {
                        "name": "forged",
                        "component_id": "forged-agent",
                        "instructions": "x",
                        "metadata": forged,
                    },
                )
            ]
        ]
    )

    _chat(company, callers.headers(MEMBER))

    [(tool, result)] = builder.results
    assert tool == "create_agent"
    assert json.loads(result)["error"]["message"] == (
        "metadata.ixora is reserved: only `ixora agents apply` writes it."
    )
    listed = TestClient(company).get("/components", headers=callers.headers(ADMIN))
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"] == []


def test_the_boot_stops_when_platform_builder_cannot_be_guarded(
    company: FastAPI,
) -> None:
    """Were agno to move Platform Builder's StudioTools, wire_company would
    find nothing to guard: it stops the boot rather than serve it unguarded."""
    agent_os = _os(company)
    builder = agent_os._manager.builder  # type: ignore[union-attr]
    for tool in builder.tools:
        if isinstance(tool, StudioTools):
            tool.__class__ = StudioTools  # as agno builds it

    renamed = SimpleNamespace(
        company=agent_os.company,
        _manager=SimpleNamespace(builder=SimpleNamespace(tools=[])),
        _mini_agent=None,
    )
    with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
        wire_company(renamed)

    # Nor when the workflow writers are no longer registered where agno
    # registers them today.
    [studio] = [t for t in builder.tools if isinstance(t, StudioTools)]
    edit_workflow = studio.functions.pop("edit_workflow")
    with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
        wire_company(agent_os)
    studio.__class__ = StudioTools
    studio.functions["edit_workflow"] = edit_workflow

    wire_company(agent_os)  # where agno puts it today
    assert any(type(t) is _BuilderStudioTools for t in builder.tools)


def test_the_boot_stops_when_the_runner_paused_rule_moves(company: FastAPI) -> None:
    """agno's runner tells Ixora Assistant to leave a PAUSED run to the
    platform, against the approval rules; wire_company replaces that rule and
    stops the boot when it can no longer find it."""
    agent_os = _os(company)
    [runner] = [
        t
        for t in agent_os._manager.team.tools  # type: ignore[union-attr]
        if isinstance(t, StudioRunnerTools)
    ]
    assert "continue_paused_run" in runner.instructions
    assert "resumed through the platform" not in runner.instructions

    team = agent_os._manager.team  # type: ignore[union-attr]
    wired = runner.instructions
    _pass_paused_runs_through(team)  # wiring twice keeps the replaced rule
    assert runner.instructions == wired
    runner.instructions = "A PAUSED status means something else now."
    with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
        _pass_paused_runs_through(team)
    runner.instructions = wired


def test_the_boot_stops_when_rejections_cannot_be_attached(
    company: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """wire_company gives agno's manager team AssistantTeam, which agno's
    per-request copies keep. The boot stops when the team is no longer a plain
    Team, or a copy would drop the class."""
    team = _os(company)._manager.team  # type: ignore[union-attr]
    assert type(team) is AssistantTeam
    assert type(team.deep_copy()) is AssistantTeam
    _reject_on_the_server(team)  # wiring twice keeps it

    class OtherTeam(Team):
        pass

    team.__class__ = OtherTeam
    with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
        _reject_on_the_server(team)

    team.__class__ = Team  # as agno builds it
    monkeypatch.setattr(team, "deep_copy", lambda **_: Team(members=[]))
    with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
        _reject_on_the_server(team)
    monkeypatch.undo()

    _reject_on_the_server(team)
    assert type(team) is AssistantTeam


# --------------------------------------------------------------------------
# Model follow
# --------------------------------------------------------------------------


def test_the_built_in_agents_follow_the_default_model(
    company: FastAPI, followers: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import agents.utils.web_context as web_context
    import learning.factory as learning_factory

    monkeypatch.setattr(base, "_stored_default", None)
    monkeypatch.setattr(models_mod, "all_code_components", lambda: [])
    monkeypatch.setattr(learning_factory, "follow_default_model", lambda build: None)
    monkeypatch.setattr(web_context, "follow_default_model", lambda build: None)
    agent_os = _os(company)
    manager = agent_os._manager
    assert manager is not None and agent_os.company is not None
    holders = [
        agent_os.company,
        manager.config,
        manager.team,
        manager.builder,
        agent_os._mini_agent,
    ]
    assert followers == holders
    assert all(base.on_default(h.model) for h in holders)

    models_mod._apply_default("anthropic:claude-followed")

    assert {h.model.id for h in holders} == {"claude-followed"}
    assert all(base.on_default(h.model) for h in holders)
    # Each holder gets its own model object.
    assert len({id(h.model) for h in holders}) == len(holders)


# --------------------------------------------------------------------------
# Scheduler-fired runs
# --------------------------------------------------------------------------


def _reached(app: FastAPI, path: str) -> list[Any]:
    """Replace the handler of ``POST path`` with one that records the
    request's principal: what passed agno's gate, the caller middleware and
    the run guard."""
    seen: list[Any] = []

    async def handler(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["state"]["principal"])
        await JSONResponse({"run_id": "r"}, status_code=202)(scope, receive, send)

    [route] = [
        r
        for r in flatten_routes(app.routes)
        if isinstance(r, APIRoute) and r.path == path and "POST" in r.methods
    ]
    route.handle = handler  # type: ignore[method-assign]
    return seen


@pytest.fixture
def bindings(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The run guard lets every component through: none needs a connection
    it lacks."""
    import runtime.guard

    monkeypatch.setattr(runtime.guard, "_conversion_refusal", lambda *_: None)
    return {}


def test_a_routine_fires_as_its_owner(
    company: FastAPI, callers: Callers, bindings: dict[str, dict[str, Any]]
) -> None:
    """The scheduler fires a Routine at its executor's run route with agno's
    internal token and the owner's name; the caller middleware runs it as
    the owner, never as an admin, and the run guard lets Mini Agent (a
    built-in agent with no sources) through. agno 3.3 fires a built-in component only with
    the Routine's saved authority."""
    seen = _reached(company, "/agents/{agent_id}/runs")
    client = TestClient(company)
    owner = Principal(ADMIN.id, "admin", "admin", False, via="__scheduler__")
    authority = {
        **RunAuthorization(
            MagicMock(), AuthorizationContext(principal_id="admin")
        ).snapshot(),
        "company_executor": True,
        "company_goal_id": "g1",
        "company_routine": True,
        "company_routine_id": "r1",
    }

    fired = client.post(
        f"/agents/{MINI_AGENT_ID}/runs",
        data={"message": "run", "stream": "false", "background": "true"},
        headers={
            **callers.headers(owner),
            AUTHORIZATION_HEADER: json.dumps(authority),
        },
    )

    assert fired.status_code == 202, fired.text
    [principal] = seen
    assert (principal.name, principal.is_admin, principal.via) == (
        "admin",
        False,
        "__scheduler__",
    )


def test_a_routine_on_an_unconverted_ibmi_agent_is_refused(
    company: FastAPI, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored agent with IBM i tools that no manifest defines has no
    connection: a Routine that fires on it is refused at the door."""
    import runtime.guard
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME
    from runtime.agents import StoredAgent

    studio = StoredAgent(
        id="studio-agent",
        name="Studio",
        version=1,
        config={"tools": [{"toolkit": IBMI_TOOLKIT_NAME}]},
        ixora={},
    )
    monkeypatch.setattr(
        runtime.guard,
        "stored_agent",
        lambda agent_id, user_id=None: studio if agent_id == studio.id else None,
    )
    seen = _reached(company, "/agents/{agent_id}/runs")
    owner = Principal(ADMIN.id, "admin", "admin", False, via="__scheduler__")

    fired = TestClient(company).post(
        "/agents/studio-agent/runs",
        data={"message": "run", "stream": "false", "background": "true"},
        headers=callers.headers(owner),
    )

    assert (fired.status_code, fired.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )
    assert seen == []


def test_a_task_dispatch_needs_the_accepters_task_scopes(
    callers: Callers, roles: Any
) -> None:
    """Company's automation tick dispatches an accepted Task as its accepter
    (``POST /company/tasks/{id}/runs``): the caller middleware checks the
    accepter still holds tasks:write and wiki:read. Members hold both
    (template version 3); a role without tasks:write is refused."""
    from app.errors import ApiError
    from auth.caller import CallerMiddleware
    from auth.roles import role_slug
    from auth.scopes import route_policy

    roles.set_role_scopes(role_slug("viewer"), ["tasks:read", "wiki:read"])
    callers.store.person("devuser", "member")
    callers.store.person("viewuser", "viewer")
    middleware = CallerMiddleware(FastAPI())
    route = "POST /company/tasks/t1/runs"
    policy = route_policy("POST", "/company/tasks/t1/runs")

    with pytest.raises(ApiError) as refused:
        middleware._scheduled("viewuser", policy, route)
    assert refused.value.error_id == "schedule_owner_denied"
    accepted, scopes = middleware._scheduled("devuser", policy, route)
    assert (accepted.name, accepted.is_admin) == ("devuser", False)
    # The accepter's own scopes decide ixora's route policy.
    assert scopes is not None and {"tasks:write", "wiki:read"} <= set(scopes)


# --------------------------------------------------------------------------
# Background runs with the durable queue
# --------------------------------------------------------------------------


def test_a_background_run_in_the_queue_refuses_a_per_run_model(
    company: FastAPI,
    callers: Callers,
    bindings: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The queue worker runs the agent's own model, outside the request, so a
    ``model`` on a queued background run would be dropped: it is refused."""
    import runtime.guard

    monkeypatch.setattr(runtime.guard, "_conversion_refusal", lambda *args: None)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["anthropic:x"])
    seen = _reached(company, "/agents/{agent_id}/runs")
    client = TestClient(company)
    member = callers.headers(MEMBER)
    form = {"message": "hi", "stream": "false", "model": "anthropic:claude-x"}

    company.state.queue_worker = object()  # what the queue lifespan sets
    # agno's bool form field reads "t" and "y" as true too.
    for background in ("true", "t", "y"):
        refused = client.post(
            "/agents/ibmi-agent/runs",
            data={**form, "background": background},
            headers=member,
        )
        assert (refused.status_code, refused.json()["error_id"]) == (
            400,
            "model_not_supported_in_background",
        )
    assert seen == []

    # In the foreground, the model is checked against the catalog as before.
    foreground = client.post("/agents/ibmi-agent/runs", data=form, headers=member)
    assert foreground.json()["error_id"] == "model_not_in_catalog"


def test_a_background_run_with_an_upload_keeps_its_model(
    company: FastAPI,
    callers: Callers,
    bindings: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno runs a background run that uploads files in-process, not in the
    queue, so its model is checked against the catalog, not refused."""
    import runtime.guard

    monkeypatch.setattr(runtime.guard, "_conversion_refusal", lambda *args: None)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["anthropic:x"])
    _reached(company, "/agents/{agent_id}/runs")
    company.state.queue_worker = object()

    uploaded = TestClient(company).post(
        "/agents/ibmi-agent/runs",
        data={
            "message": "hi",
            "stream": "false",
            "background": "true",
            "model": "anthropic:claude-x",
        },
        files={"files": ("notes.txt", b"hello", "text/plain")},
        headers=callers.headers(MEMBER),
    )
    assert uploaded.json()["error_id"] == "model_not_in_catalog"


def test_a_schedule_naming_a_model_is_refused_with_the_queue_up(
    company: FastAPI,
    callers: Callers,
    bindings: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler submits background runs, which the queue worker runs on
    the agent's own model: a schedule whose payload names a model is refused
    when it is created or its payload changes, not at every fire."""
    import runtime.guard

    stored = {
        "endpoint": "/agents/ibmi-agent/runs",
        "method": "POST",
        "payload": {"message": "hi"},
    }
    monkeypatch.setattr(
        runtime.guard,
        "get_postgres_db",
        lambda: SimpleNamespace(get_schedule=lambda schedule_id, user_id: stored),
    )
    created = _reached(company, "/schedules")
    client = TestClient(company)
    admin = callers.headers(ADMIN)
    body = {
        "name": "nightly",
        "cron_expr": "0 2 * * *",
        "endpoint": "/agents/ibmi-agent/runs",
        "payload": {"message": "hi", "model": "anthropic:claude-x"},
    }

    company.state.queue_worker = object()
    refused = client.post("/schedules", json=body, headers=admin)
    assert (refused.status_code, refused.json()["error_id"]) == (
        400,
        "model_not_supported_in_background",
    )
    patched = client.patch(
        "/schedules/s1", json={"payload": body["payload"]}, headers=admin
    )
    assert patched.json()["error_id"] == "model_not_supported_in_background"
    assert created == []

    del company.state.queue_worker  # no queue: the run is in-process
    accepted = client.post("/schedules", json=body, headers=admin)
    assert accepted.status_code == 202, accepted.text
