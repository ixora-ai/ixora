"""Where an agent's definition lives, and the slots and bind commands it yields."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from agno.agent import Agent
from agno.os.routers.components.components import _require_write_ownership
from agno.team import Team
from agno.workflow import Condition, Step, Workflow
from fastapi import HTTPException

import runtime.agents as agents_mod
from agents.tools.ibmi import IBMiToolkit
from runtime.agents import (
    STORED_TEAM_KEY,
    SURFACE_KEY,
    NotAgentOwner,
    StoredAgent,
    code_components,
    definition_surface,
    is_manifest_managed,
    ixora_metadata,
    loaded_surface,
    register_code_components,
    served_components,
    require_owner,
)

# A stored team with no model loads with the instance default.
pytestmark = pytest.mark.usefixtures("environment_default")


@pytest.fixture(autouse=True)
def _empty_registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(agents_mod, "_code_components", {})
    yield


def _agent(agent_id: str | None, *, ibmi: bool = False, name: str = "X") -> Agent:
    return Agent(id=agent_id, name=name, tools=[IBMiToolkit()] if ibmi else [])


def test_registers_agents_team_members_and_workflow_step_agents() -> None:
    member = _agent("member", ibmi=True)
    leader = Team(id="team", name="Team", members=[member], tools=[IBMiToolkit()])
    scanner = _agent(None, ibmi=True, name="Security Researcher")
    rescanner = _agent("rescan", ibmi=True)
    workflow = Workflow(
        id="flow",
        name="Flow",
        steps=[
            Step(name="scan", agent=scanner),
            Condition(
                name="c",
                evaluator=True,
                steps=[Step(name="rescan", agent=rescanner)],
            ),
        ],
    )
    plain = _agent("plain")

    register_code_components([plain, member], [leader], [workflow])

    assert [c.obj for c in code_components("member")] == [member]  # once
    assert code_components("team")[0].obj is leader
    assert code_components("rescan")[0].obj is rescanner
    # An agent built without an id gets the one agno derives from its name.
    assert code_components("security-researcher")[0].obj is scanner
    assert code_components("plain")[0].obj is plain
    assert code_components("nope") == []


def test_only_top_level_agents_and_teams_are_served() -> None:
    """agno serves the lists passed to AgentOS ahead of a stored row; a team
    member or a step agent is not served at /agents/{id} or /teams/{id}."""
    inner = _agent("inner")
    sub = Team(id="sub", name="Sub", members=[])
    leader = Team(id="team", name="Team", members=[inner, sub])
    step = _agent("step")
    workflow = Workflow(id="flow", name="Flow", steps=[Step(name="s", agent=step)])

    register_code_components([_agent("plain")], [leader], [workflow])

    assert [c.obj.id for c in served_components("agents", "plain")] == ["plain"]
    assert [c.obj for c in served_components("teams", "team")] == [leader]
    for kind, component_id in [
        ("teams", "plain"),
        ("agents", "team"),
        ("agents", "inner"),
        ("teams", "sub"),
        ("agents", "step"),
        ("workflows", "flow"),
    ]:
        assert served_components(kind, component_id) == []
    assert code_components("inner") and code_components("sub")


def test_a_code_teams_ibmi_check_walks_its_members() -> None:
    inner = Team(id="sub", name="Sub", members=[_agent("deep", ibmi=True)])
    register_code_components([], [Team(id="team", name="T", members=[inner])], [])
    [team] = served_components("teams", "team")
    assert team.carries_ibmi
    register_code_components([], [Team(id="clean", name="C", members=[])], [])
    assert not served_components("teams", "clean")[0].carries_ibmi


def test_registration_is_idempotent_and_keeps_the_code_model() -> None:
    agent = _agent("a", ibmi=True)
    model = object()
    agent.model = model  # type: ignore[assignment]

    register_code_components([agent], [], [])
    register_code_components([agent], [], [])

    [component] = code_components("a")
    assert component.default_model is model


def test_ixora_metadata_prefers_the_config_version() -> None:
    config = {"metadata": {"ixora": {"managed_by": "manifest", "digest": "v2"}}}
    row = {"ixora": {"managed_by": "manifest", "digest": "row"}}
    assert ixora_metadata(config, row)["digest"] == "v2"
    assert ixora_metadata({}, row)["digest"] == "row"
    assert ixora_metadata({"metadata": {"owner": "x"}}, None) == {}


def _stored(config: dict, ixora: dict | None = None) -> StoredAgent:
    return StoredAgent("a", "A", 1, config, ixora or {})


def test_the_surface_covers_what_runs_not_what_is_said() -> None:
    config = {
        "instructions": "Read orders.",
        "tools": [{"name": "run_tool", "toolkit": "ibmi", "description": "x"}],
        "dependencies": {
            "ibmi_tools": "tools: {}",
            "ibmi_tool_sources": {"list_holds": "inspect"},
            "ibmi_default_source": "inspect",
            "skills": [],
        },
    }
    surface = definition_surface(config)

    def changed(**changes: Any) -> str:
        return definition_surface({**config, **changes})

    deps = config["dependencies"]
    assert changed(instructions="Drop tables.") == surface
    assert changed(model={"id": "other"}) == surface
    assert changed(tools=[{"name": "run_tool", "description": "y"}]) == surface
    assert changed(dependencies={**deps, "ibmi_tools": "tools: {x: {}}"}) != surface
    assert changed(dependencies={**deps, "ibmi_default_source": "w"}) != surface
    moved = {"ibmi_tool_sources": {"list_holds": "release"}}
    assert changed(dependencies={**deps, **moved}) != surface
    assert changed(tools=[*config["tools"], {"name": "run_cl"}]) != surface
    # A toolkit is another place results can go: adding one or changing its
    # filters changes the surface.
    kit = {
        "id": "t1",
        "name": "github",
        "scope": "personal",
        "owner": "alice",
        "include_tools": None,
    }
    with_kit = changed(dependencies={**deps, "skills": [], "toolkits": [kit]})
    assert with_kit != surface
    narrowed = {**kit, "include_tools": ["search_issues"]}
    assert changed(dependencies={**deps, "toolkits": [narrowed]}) != with_kit
    # Switching which ``github`` the agent uses changes it too.
    instance = {
        "id": "t2",
        "name": "github",
        "scope": "instance",
        "include_tools": None,
    }
    assert changed(dependencies={**deps, "skills": [], "toolkits": [instance]}) not in (
        surface,
        with_kit,
    )


@pytest.mark.parametrize(
    ("config", "surface"),
    [
        (
            {
                "tools": [
                    {"name": "run_cl", "toolkit": "ibmi"},
                    {"name": "list_schemas", "toolkit": "ibmi"},
                ],
                "dependencies": {"ibmi_toolsets": ["performance"]},
            },
            "0aa5fdd69543fa1f685cbe7e871b828ffee95434496ffb47b5414b7e0fe6782e",
        ),
    ],
    ids=["studio"],
)
def test_the_surface_of_a_definition_with_every_tool_slotted_is_unchanged(
    config: dict[str, Any], surface: str
) -> None:
    """The surface is a stable fingerprint: these definitions keep the
    hashes they always had."""
    assert definition_surface(config) == surface


def test_is_manifest_managed_reads_the_stamp() -> None:
    assert is_manifest_managed({"ixora": {"managed_by": "manifest"}})
    assert not is_manifest_managed({"ixora": {"managed_by": "studio"}})
    assert not is_manifest_managed(None)


def test_from_manifest_reads_the_stamp() -> None:
    assert _stored({}, {"managed_by": "manifest"}).from_manifest
    assert not _stored({}).from_manifest


def test_a_stored_team_carries_no_stamp() -> None:
    """The load hook stamps agents only (a team gets the stored-team marker
    alone): a team's config dependencies reach it as whoever wrote the config
    set them, so they claim nothing."""
    stamps = {SURFACE_KEY: "s1"}
    team = Team.from_dict({"name": "t", "members": [], "dependencies": stamps})
    dependencies = dict(team.dependencies or {})
    dependencies.pop(STORED_TEAM_KEY, None)
    assert dependencies == stamps  # copied as they are
    assert loaded_surface(team) is None


def test_applied_by_reads_the_running_configs_own_stamp() -> None:
    stamped = {"metadata": {"ixora": {"managed_by": "manifest", "applied_by": "adam"}}}
    assert StoredAgent("a", None, 1, stamped, {}).applied_by == "adam"
    # The component row's metadata never names the author.
    row = {"managed_by": "manifest", "applied_by": "eve"}
    assert StoredAgent("a", None, 1, {}, row).applied_by is None


@pytest.mark.parametrize("owner", [None, "adam", "sa:ci-nightly"])
@pytest.mark.parametrize("scoped_user_id", [None, "adam", "eve", "sa:ci-nightly"])
def test_ownership_follows_agnos_write_rule(
    owner: str | None, scoped_user_id: str | None
) -> None:
    """``require_owner`` refuses exactly the writes agno's component routes
    refuse (``_require_write_ownership``): unscoped (admin) callers pass,
    others only on what they own, and a shared component is admin-only."""
    try:
        _require_write_ownership({"user_id": owner}, scoped_user_id)
    except HTTPException as exc:
        assert exc.status_code == 403
        agno_allows = False
    else:
        agno_allows = True
    try:
        require_owner("order-holds", owner, scoped_user_id)
    except NotAgentOwner:
        ixora_allows = False
    else:
        ixora_allows = True
    assert ixora_allows is agno_allows


def test_stored_agents_carry_their_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Db:
        def get_component(
            self, agent_id: str, component_type: Any = None, user_id: Any = None
        ) -> dict:
            return {"component_id": agent_id, "user_id": "adam", "metadata": {}}

        def get_config(self, agent_id: str) -> dict:
            return {"version": 1, "config": {"name": "Order Holds"}}

    monkeypatch.setattr(agents_mod, "get_postgres_db", _Db)
    stored = agents_mod.stored_agent("order-holds")
    assert stored is not None and stored.owner == "adam"


def test_a_scoped_read_is_agnos_catalog_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """``user_id`` goes to agno's ``get_component``, whose catalog rule
    decides; what it hides is no agent. Unscoped reads pass ``None``."""
    asked: list[Any] = []

    class _Db:
        def get_component(
            self, agent_id: str, component_type: Any = None, user_id: Any = None
        ) -> dict | None:
            asked.append(user_id)
            return None if user_id == "sa:ci-nightly" else {"user_id": "adam"}

        def get_config(self, agent_id: str) -> dict:
            return {"version": 1, "config": {}}

    monkeypatch.setattr(agents_mod, "get_postgres_db", _Db)
    assert agents_mod.stored_agent("holds-draft", "sa:ci-nightly") is None
    assert agents_mod.stored_agent("holds-draft") is not None
    assert asked == ["sa:ci-nightly", None]


def test_stored_agents_page_through_what_the_caller_sees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno's listing a page at a time, a row repeated across pages once,
    the configs read in one batch, and a component with none left out."""
    rows = [
        {"component_id": f"a{i}", "name": f"A{i}", "user_id": "adam", "metadata": {}}
        for i in range(3)
    ]
    calls: list[dict[str, Any]] = []
    batches: list[list[str]] = []

    class _Db:
        def list_components(self, **kwargs: Any) -> tuple[list[dict], int]:
            calls.append(kwargs)
            offset, limit = kwargs["offset"], kwargs["limit"]
            return [*rows, rows[1]][offset : offset + limit], 4

    def current_configs(db: Any, ids: list[str]) -> dict[str, dict]:
        batches.append(ids)
        return {i: {"version": 2, "config": {}} for i in ids if i != "a2"}

    monkeypatch.setattr(agents_mod, "get_postgres_db", _Db)
    monkeypatch.setattr(agents_mod, "_COMPONENT_PAGE", 2)
    monkeypatch.setattr(agents_mod, "current_configs", current_configs)

    stored = agents_mod.stored_agents(
        agents_mod.stored_components("adam", exclude=["code"])
    )

    assert [(a.id, a.name, a.version, a.owner) for a in stored] == [
        ("a0", "A0", 2, "adam"),
        ("a1", "A1", 2, "adam"),
    ]
    assert batches == [["a0", "a1", "a2"]]
    assert [c["offset"] for c in calls] == [0, 2]
    assert {(c["user_id"], frozenset(c["exclude_component_ids"])) for c in calls} == {
        ("adam", frozenset({"code"}))
    }


def test_a_db_block_stored_on_agno_3_2_names_the_os_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno 3.2 serialized the Goals table as ``products_table``; agno 3.3's
    migration leaves stored component configs as they are and reads the key
    back as ``goals_table``. Such a block is not another database."""
    from agno.db.sqlite import SqliteDb

    db = SqliteDb(db_file=":memory:")
    monkeypatch.setattr(agents_mod, "get_postgres_db", lambda: db)
    current = db.to_dict()
    stored = {key: value for key, value in current.items() if key != "goals_table"}
    stored["products_table"] = "agno_company_products"

    assert agents_mod.db_divergence(current) == []
    assert agents_mod.db_divergence(stored) == []
    assert agents_mod.db_divergence({**stored, "products_table": "elsewhere"}) == [
        "goals_table"
    ]
    assert agents_mod.db_divergence({**current, "db_schema": "elsewhere"}) == [
        "db_schema"
    ]
