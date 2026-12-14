"""The Company tools a manifest agent gets (``app.company_tools``), on agno's
Company tables in SQLite.

- The toolkit has exactly six tools: four reads and two proposals; none
  accepts, transitions, edits or deletes.
- A proposal is a ``proposed`` Project or a ``backlog`` Task owned by the
  run's principal, under the run's scopes (a member without ``projects:write``
  is refused).
- In a Task or Routine run the tools are pinned to the run's Goal; agno
  refuses a Task proposal under Routine authority. A plain schedule reaches
  every Goal.
- Loading: a manifest agent gets the toolkit unless its manifest says
  ``company: false`` or Company is off; a Studio agent never does.
- Boot: each pack agent gets one toolkit while Company is on, and none while
  it is off; team leaders, team members that are copies of pack agents,
  and the agents agno builds get none.
- End to end: a member's chat with an agent that carries the toolkit proposes
  a Backlog Task owned by the member.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.company.execution import _ExecutorAuthorization
from agno.company.manager import CompanyManager
from agno.company.routines import _RoutineAuthorization
from agno.db.sqlite import SqliteDb
from agno.models.message import Message
from agno.os.authz import Authorization
from agno.os.authz.provider import AuthorizationContext
from agno.os.authz.scope_provider import ScopeAuthorizationProvider
from agno.run.authorization import RunAuthorization
from agno.team import Team
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app._agent_load as agent_load
import app.company_evidence  # noqa: F401  (patches the Finding insert)
import app.company_tools as company_tools
from app.company_tools import TOOL_NAMES, IxoraCompanyTools, add_company_tools
from app.manifest import Bundle, compile_bundle
from auth.roles import TEMPLATES, role_slug
from config import settings
from tests.fixtures.manifests import stub_platform
from tests.http.conftest import Callers
from tests.http.test_company import ADMIN, COMPANY, MEMBER, _os, _Scripted

WRITE = [
    "goals:read",
    "projects:read",
    "tasks:read",
    "projects:write",
    "tasks:write",
]
READ = ["goals:read", "projects:read", "tasks:read"]


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SqliteDb:
    """agno's Company tables on SQLite, as the toolkit's database."""
    store = SqliteDb(db_file=str(tmp_path / "company.db"))
    # Read by a listing that names Routines waiting for a person.
    store._get_table("schedules", create_table_if_not_found=True)
    monkeypatch.setattr(company_tools, "get_postgres_db", lambda: store)
    return store


@pytest.fixture
def goals(db: SqliteDb) -> dict[str, dict[str, Any]]:
    """Two Goals with a Project each, owned by the admin."""
    manager = CompanyManager(db)
    out: dict[str, dict[str, Any]] = {}
    for name in ("ACMEDEV orders", "ACMEDEV billing"):
        goal = manager.create(name=name, user_id="admin")
        project = manager.create_project(
            goal_id=goal["id"], name=f"{name} upkeep", user_id="admin"
        )
        out[name] = {"id": goal["id"], "project": project["id"]}
    return out


def _authority(scopes: list[str], name: str = "devuser") -> RunAuthorization:
    return RunAuthorization(
        provider=ScopeAuthorizationProvider(),
        context=AuthorizationContext(principal_id=name, scopes=scopes),
    )


def _run(authority: RunAuthorization) -> SimpleNamespace:
    """The run context agno injects as ``_agno_run_context``."""
    return SimpleNamespace(
        authorization=authority, user_id=authority.context.principal_id
    )


def _task_run(goal_id: str, scopes: list[str] = WRITE) -> SimpleNamespace:
    authority = _ExecutorAuthorization(_authority(scopes), task_id="t1")
    authority.goal_id = goal_id
    return _run(authority)


def _routine_run(goal_id: str) -> SimpleNamespace:
    return _run(_RoutineAuthorization(_authority(WRITE), "r1", goal_id))


def _ids(result: str) -> list[str]:
    return [row["id"] for row in json.loads(result)["data"]]


# --------------------------------------------------------------------------
# The toolkit
# --------------------------------------------------------------------------


def test_the_toolkit_has_eight_tools_and_none_that_decides(db: SqliteDb) -> None:
    toolkit = IxoraCompanyTools()

    assert list(toolkit.functions) == list(TOOL_NAMES)
    assert not any(
        word in name
        for name in toolkit.functions
        for word in ("accept", "approve", "transition", "edit", "delete", "start")
    )
    assert toolkit.instructions is not None and toolkit.add_instructions
    # The model never sees the injected run context.
    for function in toolkit.functions.values():
        function.process_entrypoint()
        assert "_agno_run_context" not in function.parameters["properties"]
        assert "_agno_agent" not in function.parameters["properties"]


def test_a_proposal_is_owned_by_the_runs_principal(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    chat = _run(_authority(WRITE))

    project = json.loads(
        toolkit.propose_company_project(
            orders["id"], "Hold release", _agno_run_context=chat
        )
    )
    task = json.loads(
        toolkit.propose_company_task(
            orders["id"], project["id"], "Release held orders", _agno_run_context=chat
        )
    )

    assert (project["status"], project["user_id"]) == ("proposed", "devuser")
    assert (task["status"], task["user_id"]) == ("backlog", "devuser")
    assert task["origin"] == "product_manager"


def test_a_member_without_write_scopes_is_refused(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    chat = _run(_authority(READ))

    with pytest.raises(PermissionError, match="projects:write"):
        toolkit.propose_company_project(orders["id"], "x", _agno_run_context=chat)
    with pytest.raises(PermissionError, match="tasks:write"):
        toolkit.propose_company_task(
            orders["id"], orders["project"], "x", _agno_run_context=chat
        )
    assert len(_ids(toolkit.list_company_goals(_agno_run_context=chat))) == 2


def test_a_chat_and_a_plain_schedule_reach_every_goal(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    billing = goals["ACMEDEV billing"]
    scheduled = _authority(WRITE)
    scheduled.scheduled = True

    for run in (_run(_authority(WRITE)), _run(scheduled)):
        assert len(_ids(toolkit.list_company_goals(_agno_run_context=run))) == 2
        assert len(_ids(toolkit.list_company_projects(_agno_run_context=run))) == 2
        assert (
            json.loads(toolkit.get_company_goal(billing["id"], _agno_run_context=run))[
                "id"
            ]
            == (billing["id"])
        )
    task = json.loads(
        toolkit.propose_company_task(
            billing["id"], billing["project"], "Reconcile", _agno_run_context=run
        )
    )
    assert task["status"] == "backlog"


def test_a_task_run_is_pinned_to_its_goal(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders, billing = goals["ACMEDEV orders"], goals["ACMEDEV billing"]
    run = _task_run(orders["id"])

    assert _ids(toolkit.list_company_goals(_agno_run_context=run)) == [orders["id"]]
    assert _ids(
        toolkit.list_company_projects(billing["id"], _agno_run_context=run)
    ) == [orders["project"]]
    toolkit.propose_company_task(
        orders["id"], orders["project"], "Recheck holds", _agno_run_context=run
    )
    listed = json.loads(
        toolkit.list_company_tasks(billing["id"], _agno_run_context=run)
    )
    assert [t["title"] for t in listed["data"]] == ["Recheck holds"]

    for call in (
        lambda: toolkit.get_company_goal(billing["id"], _agno_run_context=run),
        lambda: toolkit.propose_company_project(
            billing["id"], "x", _agno_run_context=run
        ),
        lambda: toolkit.propose_company_task(
            billing["id"], billing["project"], "x", _agno_run_context=run
        ),
    ):
        with pytest.raises(PermissionError, match="restricted to its Task's Goal"):
            call()


def test_a_task_run_with_no_goal_reaches_only_records_with_no_goal(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    """agno 3.3 lets a Task have no Goal; its run is bound to the records
    with no Goal (agno's own rule for writes), not left unbound."""
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    manager = CompanyManager(db)
    manager.create_task(
        goal_id=orders["id"],
        project_id=orders["project"],
        title="In a Goal",
        user_id="admin",
    )
    loose = manager.create_task(title="No Goal", user_id="admin")
    run = _run(_ExecutorAuthorization(_authority(WRITE), task_id=loose["id"]))

    assert _ids(toolkit.list_company_goals(_agno_run_context=run)) == []
    assert _ids(toolkit.list_company_tasks(orders["id"], _agno_run_context=run)) == [
        loose["id"]
    ]
    assert _ids(toolkit.list_company_projects(orders["id"], _agno_run_context=run)) == [
        loose["project_id"]  # the Default Project
    ]
    for call in (
        lambda: toolkit.get_company_goal(orders["id"], _agno_run_context=run),
        lambda: toolkit.propose_company_project(
            orders["id"], "x", _agno_run_context=run
        ),
        lambda: toolkit.propose_company_task(
            orders["id"], orders["project"], "x", _agno_run_context=run
        ),
    ):
        with pytest.raises(PermissionError, match="restricted to its Task's Goal"):
            call()


def test_a_routine_run_proposes_projects_in_its_goal(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders, billing = goals["ACMEDEV orders"], goals["ACMEDEV billing"]
    run = _routine_run(orders["id"])

    first = json.loads(
        toolkit.propose_company_project(
            orders["id"], "Hold aging", _agno_run_context=run
        )
    )
    again = json.loads(
        toolkit.propose_company_project(
            orders["id"], "Hold aging", _agno_run_context=run
        )
    )
    assert (first["status"], first["user_id"]) == ("proposed", "devuser")
    assert again["id"] == first["id"]  # agno does not propose a name twice

    with pytest.raises(PermissionError, match="Routine authority is restricted"):
        toolkit.propose_company_project(billing["id"], "x", _agno_run_context=run)
    assert _ids(toolkit.list_company_goals(_agno_run_context=run)) == [orders["id"]]


# --------------------------------------------------------------------------
# Evidence from the agent's own tool results (app.company_evidence)
# --------------------------------------------------------------------------

AGENT = SimpleNamespace(id="order-desk")
FINDINGS = [*WRITE, "findings:read", "findings:write"]


def _tool(name: str, content: str, **flags: Any) -> Message:
    return Message(
        role="tool",
        tool_name=name,
        tool_call_id=f"call-{name}",
        content=content,
        **flags,
    )


def _evidence_run(
    goal_id: str, *messages: Message, reporting: bool = True
) -> SimpleNamespace:
    authority = _RoutineAuthorization(_authority(FINDINGS), "r1", goal_id)
    if reporting:
        authority.finding_run_id = "sched-run-1"
    run = _run(authority)
    run.run_id = "run-1"
    run.messages = list(messages)
    return run


def test_a_routine_task_cites_tool_results_and_is_proposed_once_per_key(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    run = _evidence_run(orders["id"], _tool("stale_orders", '[{"id": 7}]'))

    def propose(**fields: Any) -> dict[str, Any]:
        return json.loads(
            toolkit.propose_company_task(
                orders["id"],
                orders["project"],
                "Ship order 7",
                _agno_run_context=run,
                _agno_agent=AGENT,
                **fields,
            )
        )

    with pytest.raises(ValueError, match="proposal_key"):
        propose(evidence_tools=["stale_orders"])
    with pytest.raises(ValueError, match="None of evidence_tools"):
        propose(proposal_key="stale-7", evidence_tools=["top"])

    task = propose(
        proposal_key="stale-7",
        evidence_tools=["stale_orders"],
        executor_id="order-desk",
    )
    assert (task["status"], task["origin"], task["routine_id"]) == (
        "backlog",
        "routine",
        "r1",
    )
    assert (task["executor_type"], task["executor_id"]) == ("agent", "order-desk")
    assert task["evidence"][0]["source_id"] == "agent:order-desk/stale_orders"
    assert (
        propose(proposal_key="stale-7", evidence_tools=["stale_orders"])["id"]
        == task["id"]
    )


def test_only_this_runs_successful_results_count(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    run = _evidence_run(
        orders["id"],
        _tool("old", "[]", from_history=True),
        _tool("broken", "boom", tool_call_error=True),
        _tool("list_company_tasks", "[]"),
        _tool("stuck_orders", ""),
    )
    # An empty result counts: it shows there was nothing to find.
    assert json.loads(
        toolkit.report_finding(
            "k",
            "t",
            "f",
            "w",
            ["stuck_orders"],
            _agno_run_context=run,
            _agno_agent=AGENT,
        )
    )["created"]
    for name in ("old", "broken", "list_company_tasks"):
        with pytest.raises(ValueError, match="None of evidence_tools"):
            toolkit.report_finding(
                "k", "t", "f", "w", [name], _agno_run_context=run, _agno_agent=AGENT
            )
    # A name without a usable result is left out when another one has a result.
    mixed = json.loads(
        toolkit.report_finding(
            "k2",
            "t",
            "f",
            "w",
            ["stuck_orders", "list_company_tasks", "broken"],
            _agno_run_context=run,
            _agno_agent=AGENT,
        )
    )
    stored = toolkit._company.db.get_finding(mixed["id"])
    sources = [e["source_id"] for e in (stored or {}).get("evidence") or []]
    assert sources == [f"agent:{AGENT.id}/stuck_orders"]


def test_a_routine_finding_cites_tool_results(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    toolkit = IxoraCompanyTools()
    orders = goals["ACMEDEV orders"]
    run = _evidence_run(orders["id"], _tool("cancel_rate", '{"rate": 0.31}'))

    report = json.loads(
        toolkit.report_finding(
            "cancel-spike",
            "Cancellations rose to 31 percent",
            "31 percent of today's orders were cancelled.",
            "The Goal keeps cancellations under 10 percent.",
            ["cancel_rate"],
            _agno_run_context=run,
            _agno_agent=AGENT,
        )
    )
    assert report["created"] is True
    again = json.loads(
        toolkit.report_finding(
            "cancel-spike",
            "t",
            "f",
            "w",
            ["cancel_rate"],
            _agno_run_context=run,
            _agno_agent=AGENT,
        )
    )
    assert (again["id"], again["created"]) == (report["id"], False)

    page = json.loads(toolkit.list_goal_findings(_agno_run_context=run))
    [finding] = page["data"]
    assert (finding["goal_id"], finding["agent_id"], finding["routine_id"]) == (
        orders["id"],
        "order-desk",
        "r1",
    )
    assert finding["evidence"][0]["source_id"] == "agent:order-desk/cancel_rate"

    silent = _evidence_run(orders["id"], _tool("cancel_rate", "{}"), reporting=False)
    with pytest.raises(PermissionError, match="report-finding skill"):
        toolkit.report_finding(
            "k",
            "t",
            "f",
            "w",
            ["cancel_rate"],
            _agno_run_context=silent,
            _agno_agent=AGENT,
        )


def test_the_insert_refuses_another_agents_results_and_mixed_evidence(
    db: SqliteDb, goals: dict[str, dict[str, Any]]
) -> None:
    orders = goals["ACMEDEV orders"]
    base = {
        "goal_id": orders["id"],
        "agent_id": "order-desk",
        "run_id": "run-1",
        "created_at": 1,
        "title": "t",
        "finding": "f",
        "why_it_matters": "w",
    }
    theirs = {"source_id": "agent:other/x", "link": "ixora://x", "content_hash": "h"}
    mine = {"source_id": "agent:order-desk/x", "link": "ixora://y", "content_hash": "h"}
    document = {
        "source_id": "src-1",
        "link": "https://example.com",
        "content_hash": "h",
    }

    with pytest.raises(ValueError, match="only its own tool results"):
        db.create_finding({**base, "id": "f1", "key": "a", "evidence": [theirs]})
    with pytest.raises(ValueError, match="not both"):
        db.create_finding(
            {**base, "id": "f2", "key": "b", "evidence": [mine, document]}
        )
    # Without agent evidence, agno's own check runs unchanged.
    with pytest.raises(ValueError, match="active Sources"):
        db.create_finding({**base, "id": "f3", "key": "c", "evidence": [document]})


# --------------------------------------------------------------------------
# Loading a manifest agent
# --------------------------------------------------------------------------


@pytest.fixture
def load(monkeypatch: pytest.MonkeyPatch, db: SqliteDb) -> Callable[..., Agent]:
    """Compile a manifest and load its config as AgentOS does
    (``Agent.from_dict``), on the stored model."""
    stub_platform(monkeypatch)
    monkeypatch.setattr(agent_load, "_with_live_model", lambda data: data)

    def _load(**fields: Any) -> Agent:
        manifest = {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": "order-desk",
            "name": "Order desk",
        }
        config = compile_bundle(
            Bundle.model_validate({"manifest": {**manifest, **fields}})
        ).config
        return Agent.from_dict(config)

    return _load


def _company(agent: Agent) -> list[Any]:
    return [t for t in agent.tools or [] if isinstance(t, IxoraCompanyTools)]


def test_a_manifest_agent_gets_the_company_tools_by_default(
    load: Callable[..., Agent], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.features, "company", True)
    assert len(_company(load())) == 1
    assert _company(load(company=False)) == []


def test_no_company_tools_while_company_is_off(
    load: Callable[..., Agent], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.features, "company", False)
    assert _company(load()) == []


def test_a_studio_agent_gets_no_company_tools(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.features, "company", True)
    monkeypatch.setattr(agent_load, "_with_live_model", lambda data: data)
    assert _company(Agent.from_dict({"id": "studio", "name": "studio"})) == []


def test_a_failing_toolkit_never_breaks_the_load(
    load: Callable[..., Agent], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.features, "company", True)

    def _broken() -> Any:
        raise RuntimeError("no database")

    monkeypatch.setattr(company_tools, "get_postgres_db", _broken)
    assert _company(load()) == []


# --------------------------------------------------------------------------
# Pack agents at boot
# --------------------------------------------------------------------------


def _pack(agent_id: str) -> Agent:
    return Agent(id=agent_id, name=agent_id, tools=[])


def test_each_pack_agent_gets_one_toolkit_while_company_is_on(
    build: Callable[..., FastAPI], db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pack agents get one toolkit each, also after a second boot; the
    team leader, its members and the agents agno builds get none."""
    import runtime.models as models_mod

    monkeypatch.setattr(models_mod, "_followers", [])
    agents = [_pack("ops-agent"), _pack("audit-agent")]
    member = _pack("ops-team-member")
    team = Team(id="ops-team", name="ops-team", members=[member], tools=[])
    build(agents=agents, teams=[team], **COMPANY)
    agent_os = _os(build(agents=agents, teams=[team], **COMPANY))

    assert [len(_company(agent)) for agent in agents] == [1, 1]
    assert _company(member) == []
    assert not any(isinstance(t, IxoraCompanyTools) for t in team.tools or [])
    mini_agent = agent_os._mini_agent
    manager = agent_os._manager
    assert mini_agent is not None and _company(mini_agent) == []
    assert manager is not None and _company(manager.builder) == []
    assert not any(isinstance(t, IxoraCompanyTools) for t in manager.team.tools or [])


def test_no_pack_agent_gets_the_toolkit_while_company_is_off(
    build: Callable[..., FastAPI], db: SqliteDb
) -> None:
    agent = _pack("ibmi-agent")
    build(agents=[agent])
    assert _company(agent) == []


def test_an_agent_without_a_tool_list(db: SqliteDb) -> None:
    """No tools: the toolkit becomes its list. A callable tool factory is
    left as it is."""
    bare = Agent(id="bare", name="bare")

    def factory() -> list[Any]:
        return []

    built = Agent(id="built", name="built", tools=factory)  # type: ignore[arg-type]
    add_company_tools([bare, built])

    assert len(_company(bare)) == 1
    assert built.tools is factory


# --------------------------------------------------------------------------
# End to end: a member's chat
# --------------------------------------------------------------------------


@pytest.fixture
def member_writes(roles: Authorization) -> None:
    """The member role with Company write scopes, whatever the template holds."""
    member = TEMPLATES["member"]
    roles.set_role_scopes(
        role_slug(member.name),
        sorted({*member.scopes, "projects:write", "tasks:write"}),
        name=member.name,
    )


def test_a_members_chat_proposes_a_backlog_task_they_own(
    build: Callable[..., FastAPI],
    callers: Callers,
    member_writes: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import runtime.models as models_mod

    monkeypatch.setattr(models_mod, "_followers", [])
    probe = Agent(id="order-desk", name="Order desk", telemetry=False)
    app = build(agents=[probe], **COMPANY)
    monkeypatch.setattr(
        company_tools, "get_postgres_db", lambda: app.state.test_agent_os.db
    )
    probe.tools = [IxoraCompanyTools()]
    client = TestClient(app)
    admin, member = callers.headers(ADMIN), callers.headers(MEMBER)

    goal = client.post(
        "/company/goals", json={"name": "ACMEDEV orders"}, headers=admin
    ).json()
    project = client.post(
        "/company/projects",
        json={"goal_id": goal["id"], "name": "Hold release"},
        headers=admin,
    )
    assert project.status_code in (200, 201), project.text

    probe.model = model = _Scripted(
        [
            [
                (
                    "propose_company_task",
                    {
                        "goal_id": goal["id"],
                        "project_id": project.json()["id"],
                        "title": "Release held orders",
                    },
                )
            ]
        ]
    )
    ran = client.post(
        "/agents/order-desk/runs",
        data={"message": "propose it", "stream": "false"},
        headers=member,
    )
    assert ran.status_code == 200, ran.text
    assert ran.json()["status"] == "COMPLETED", ran.text
    [(tool, result)] = model.results
    assert tool == "propose_company_task", result

    tasks = client.get("/company/tasks", headers=admin).json()["data"]
    assert [(t["title"], t["status"], t["user_id"]) for t in tasks] == [
        ("Release held orders", "backlog", MEMBER.name)
    ]
