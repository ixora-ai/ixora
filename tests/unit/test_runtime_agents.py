"""Where an agent's definition lives, and the slots and bind commands it yields."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os.routers.components.components import _require_write_ownership
from agno.team import Team
from agno.workflow import Condition, Step, Workflow
from fastapi import HTTPException

import runtime.agents as agents_mod
from agents.tools.ibmi import IBMiToolkit
from auth.principals import Principal
from runtime.agents import (
    AUTHOR_KEY,
    STORED_TEAM_KEY,
    SURFACE_KEY,
    NotAgentOwner,
    StoredAgent,
    code_components,
    code_ibmi_runners,
    covered,
    definition_surface,
    is_manifest_managed,
    ixora_metadata,
    loaded_author,
    loaded_surface,
    register_code_components,
    require_owner,
)
from runtime.bindings import (
    DEFAULT_SLOT,
    Binding,
    Slot,
    _caller_wiring,
    _Definition,
    bind_command,
    stored_slots,
)


@pytest.fixture(autouse=True)
def _empty_registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(agents_mod, "_code_components", {})
    monkeypatch.setattr(agents_mod, "_code_workflows", {})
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
    assert code_components("team")[0].carries_ibmi
    assert code_components("rescan")[0].obj is rescanner
    # An agent built without an id gets the one agno derives from its name.
    assert code_components("security-researcher")[0].obj is scanner
    assert not code_components("plain")[0].carries_ibmi
    assert code_components("nope") == []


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


def test_stored_slots_come_from_the_declared_profiles_in_order() -> None:
    profiles = [
        {"name": "release", "description": None, "requires": {}},
        {"name": "inspect", "description": "Read orders", "requires": {"objects": [1]}},
    ]
    agent = _stored({"dependencies": {"ibmi_profiles": profiles}})
    assert stored_slots(agent) == [
        Slot("release", None, {}),
        Slot("inspect", "Read orders", {"objects": [1]}),
    ]


def test_the_surface_covers_what_runs_not_what_is_said() -> None:
    config = {
        "instructions": "Read orders.",
        "tools": [{"name": "run_tool", "toolkit": "ibmi", "description": "x"}],
        "dependencies": {
            "ibmi_tools": "tools: {}",
            "ibmi_tool_profiles": {"list_holds": "inspect"},
            "ibmi_default_profile": "inspect",
            "ibmi_profiles": [{"name": "inspect", "requires": {}}],
            "skills": [],
        },
    }
    surface = definition_surface(config)

    def changed(**changes: Any) -> str:
        return definition_surface({**config, **changes})

    deps = config["dependencies"]
    assert changed(instructions="Drop tables.") == surface
    assert changed(model={"id": "other"}) == surface
    assert changed(dependencies={**deps, "ibmi_profiles": []}) == surface
    assert changed(tools=[{"name": "run_tool", "description": "y"}]) == surface
    assert changed(dependencies={**deps, "ibmi_tools": "tools: {x: {}}"}) != surface
    assert changed(dependencies={**deps, "ibmi_default_profile": "w"}) != surface
    assert changed(tools=[*config["tools"], {"name": "run_cl"}]) != surface
    # A toolkit is another place results can go: adding one or changing its
    # filters needs the binding's owner to bind again.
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


# A definition whose declared profiles leave its built-in tools, and each
# YAML tool it maps to no profile, without a slot (no default profile).
_UNSLOTTED = {
    "tools": [{"name": "run_tool", "toolkit": "ibmi"}, {"name": "run_cl"}],
    "dependencies": {
        "ibmi_profiles": [{"name": "default"}, {"name": "other"}],
        "ibmi_tool_profiles": {"order_status": "default"},
    },
}


def _without_profiles(config: dict[str, Any]) -> dict[str, Any]:
    deps = {k: v for k, v in config["dependencies"].items() if k != "ibmi_profiles"}
    return {**config, "dependencies": deps}


def test_dropping_declarations_that_leave_tools_unslotted_changes_the_surface() -> None:
    """Without the declarations, the built-in tools run on the ``default``
    slot's binding (F17): its owner consented to ``order_status`` only."""
    assert definition_surface(_without_profiles(_UNSLOTTED)) != definition_surface(
        _UNSLOTTED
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
        (
            {
                "tools": [{"name": "run_tool", "toolkit": "ibmi"}],
                "dependencies": {
                    "ibmi_profiles": [{"name": "default"}],
                    "ibmi_tool_profiles": {"order_status": "default"},
                    "ibmi_default_profile": "default",
                    "ibmi_tools": "tools: {}",
                },
            },
            "a119af983bcfdb3c66e3bb4ead736d659522bbad799ffb2b3c2e1570c2586610",
        ),
        (
            {
                "tools": [{"name": "run_tool", "toolkit": "ibmi"}],
                "dependencies": {
                    "ibmi_profiles": [{"name": "inspect"}, {"name": "jobs"}],
                    "ibmi_tool_profiles": {"order_status": "inspect"},
                    "ibmi_default_profile": "inspect",
                },
            },
            "48611c67fec499cb1d8e6423283f2f528cff97152e6a46f3bff7f8638586cc54",
        ),
    ],
    ids=["studio", "one-profile-manifest", "profiles-with-a-default"],
)
def test_the_surface_of_a_definition_with_every_tool_slotted_is_unchanged(
    config: dict[str, Any], surface: str
) -> None:
    """Bindings record the surface: these are the hashes the definitions
    had before the unslotted marker, so their bindings stay in force."""
    assert definition_surface(config) == surface


def test_renaming_declared_profiles_reroutes_no_tool() -> None:
    """Inside the unslotted case only the declarations' presence decides a
    slot, so renaming them moves no tool and keeps the surface."""
    from runtime.resolve import tool_slot

    deps = _UNSLOTTED["dependencies"]
    renamed = {
        **_UNSLOTTED,
        "dependencies": {**deps, "ibmi_profiles": [{"name": "a"}, {"name": "b"}]},
    }
    for tool in (None, "order_status", "unmapped"):
        assert tool_slot(SimpleNamespace(dependencies=deps), tool) == tool_slot(
            SimpleNamespace(dependencies=renamed["dependencies"]), tool
        )
    assert definition_surface(renamed) == definition_surface(_UNSLOTTED)


def test_every_change_to_where_a_tool_runs_changes_the_surface() -> None:
    """Every key ``tool_slot`` reads is in the surface: two definitions that
    send any tool to different slots never share one."""
    import itertools

    from runtime.resolve import tool_slot

    absent = object()
    grid = {
        "ibmi_profiles": [absent, [], [{"name": "a"}], [{"name": "a"}, {"name": "b"}]],
        "ibmi_default_profile": [absent, "", "a", "b"],
        "ibmi_tool_profiles": [absent, {"t": "a"}, {"t": "b"}, {"t": ""}],
    }
    configs = [
        {k: v for k, v in zip(grid, values, strict=True) if v is not absent}
        for values in itertools.product(*grid.values())
    ]

    def slots(deps: dict[str, Any]) -> tuple[str | None, ...]:
        agent = SimpleNamespace(dependencies=deps)
        return tuple(tool_slot(agent, tool) for tool in (None, "t", "u"))

    for one, two in itertools.combinations(configs, 2):
        if slots(one) != slots(two):
            assert definition_surface({"dependencies": one}) != definition_surface(
                {"dependencies": two}
            ), (one, two)


def test_is_manifest_managed_reads_the_stamp() -> None:
    assert is_manifest_managed({"ixora": {"managed_by": "manifest"}})
    assert not is_manifest_managed({"ixora": {"managed_by": "studio"}})
    assert not is_manifest_managed(None)


def test_a_stored_ibmi_agent_without_profiles_has_the_default_slot() -> None:
    studio = _stored({"tools": [{"name": "run_tool", "toolkit": "ibmi"}]})
    assert studio.carries_ibmi
    assert stored_slots(studio) == [Slot(DEFAULT_SLOT, None, {})]
    assert stored_slots(_stored({"tools": [{"name": "web", "toolkit": "exa"}]})) == []


def test_from_manifest_reads_the_stamp() -> None:
    assert _stored({}, {"managed_by": "manifest"}).from_manifest
    assert not _stored({}).from_manifest


def test_bind_command_names_slots_only_when_there_are_several() -> None:
    assert bind_command("a", ["default"], ["default"]) == (
        "ixora agents bind a <connection>"
    )
    assert bind_command("order-holds", ["inspect", "release"], ["release"]) == (
        "ixora agents bind order-holds release=<connection>"
    )


def test_the_ibmi_agents_a_code_team_or_workflow_runs() -> None:
    """A scheduled team or workflow needs each of these bound."""
    member = _agent("member", ibmi=True)
    web = _agent("web")
    leader = Team(id="team", name="Team", members=[member, web], tools=[IBMiToolkit()])
    plain_team = Team(id="plain-team", name="Plain", members=[web])
    scanner = _agent(None, ibmi=True, name="Security Researcher")
    workflow = Workflow(
        id="flow",
        name="Flow",
        steps=[Step(name="scan", agent=scanner), Step(name="team", team=leader)],
    )
    register_code_components([member, web], [leader, plain_team], [workflow])

    # A team leader's own IBM i tools run on the team's slot.
    assert code_ibmi_runners("teams", "team") == ["team", "member"]
    assert code_ibmi_runners("workflows", "flow") == [
        "security-researcher",
        "team",
        "member",
    ]
    assert code_ibmi_runners("teams", "plain-team") == []
    # Stored teams and workflows are resolved only when they run.
    assert code_ibmi_runners("teams", "stored") is None
    assert code_ibmi_runners("workflows", "team") is None
    assert code_ibmi_runners("teams", "member") is None  # an agent, not a team
    assert code_ibmi_runners("agents", "member") is None


def test_coverage_is_code_or_the_principal_who_applied_it() -> None:
    assert covered(True, None, "eve")
    assert covered(False, "adam", "adam")
    assert not covered(False, "adam", "eve")
    assert not covered(False, None, "adam")  # Studio, or applied before stamps
    assert not covered(True, None, None)  # no caller: a scheduled run


def test_the_author_comes_from_the_stamp_the_load_set() -> None:
    assert loaded_author(Agent(id="a", dependencies={AUTHOR_KEY: "adam"})) == "adam"
    assert loaded_author(Agent(id="a", dependencies={AUTHOR_KEY: 1})) is None
    assert loaded_author(Agent(id="a")) is None
    # agno merges session metadata into agent.metadata: never read there.
    assert loaded_author(Agent(id="a", metadata={"ixora": {"applied_by": "x"}})) is None


def test_a_stored_team_carries_no_stamp() -> None:
    """The load hook stamps agents only (a team gets the stored-team marker
    alone): a team's config dependencies reach it as whoever wrote the config
    set them, so they claim nothing."""
    stamps = {AUTHOR_KEY: "bob", SURFACE_KEY: "s1"}
    team = Team.from_dict({"name": "t", "members": [], "dependencies": stamps})
    dependencies = dict(team.dependencies or {})
    dependencies.pop(STORED_TEAM_KEY, None)
    assert dependencies == stamps  # copied as they are
    assert loaded_author(team) is None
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
    monkeypatch.setattr(agents_mod, "_current_configs", current_configs)

    stored = agents_mod.stored_agents("adam", exclude=["code"])

    assert [(a.id, a.name, a.version, a.owner) for a in stored] == [
        ("a0", "A0", 2, "adam"),
        ("a1", "A1", 2, "adam"),
    ]
    assert batches == [["a0", "a1", "a2"]]
    assert [c["offset"] for c in calls] == [0, 2]
    assert {(c["user_id"], frozenset(c["exclude_component_ids"])) for c in calls} == {
        ("adam", frozenset({"code"}))
    }


def _connection(name: str) -> Any:
    return SimpleNamespace(id=uuid4(), name=name)


@pytest.mark.parametrize(
    ("caller", "personal", "effective", "ignored"),
    [
        # A person with a default: the override moves them onto it; the stale
        # binding reads unbound and falls back to their default (they applied it).
        ("person", [], ["default", "default", "default"], False),
        # A service account keeps the binding; its default fills unbound slots.
        ("sa", [], ["binding", "default", "default"], False),
        # A personal toolkit keeps everyone on the binding.
        ("person", ["gh"], ["binding", "default", "default"], True),
        # A schedule uses bindings only.
        (None, [], ["binding", None, None], False),
    ],
)
def test_caller_wiring(
    caller: str | None, personal: list[str], effective: list, ignored: bool
) -> None:
    bound, mine = _connection("bound"), _connection("mine")
    definition = _Definition(
        [Slot("inspect", None, {}), Slot("stale", None, {}), Slot("free", None, {})],
        "s2",
        code=False,
        applied_by="adam",
        personal_toolkits=personal,
    )
    rows = {
        "inspect": Binding(bound.id, "s2", allow_override=True),
        "stale": Binding(bound.id, "s1"),
    }
    principal = {
        "person": Principal(uuid4(), "adam", "member", False),
        "sa": Principal(uuid4(), "adam", "member", False, via="sa:ci"),
        None: None,
    }[caller]

    wiring = _caller_wiring(
        definition,
        rows,
        {bound.id: bound},
        None if principal is None else mine,
        principal,
    )

    assert wiring.bound == {"inspect": bound, "stale": None, "free": None}
    assert wiring.unbound == ["stale", "free"]
    assert [e and e.via for e in wiring.effective.values()] == effective
    assert wiring.override == frozenset({"inspect"})
    assert wiring.override_ignored is ignored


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
