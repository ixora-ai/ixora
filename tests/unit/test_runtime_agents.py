"""Where an agent's definition lives, and the slots and bind commands it yields."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from agno.agent import Agent
from agno.team import Team
from agno.workflow import Condition, Step, Workflow

import runtime.agents as agents_mod
from agents.tools.ibmi import IBMiToolkit
from runtime.agents import (
    StoredAgent,
    code_components,
    definition_surface,
    is_manifest_managed,
    ixora_metadata,
    register_code_components,
)
from runtime.bindings import DEFAULT_SLOT, Slot, bind_command, stored_slots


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
    return StoredAgent("a", "A", 1, None, config, ixora or {})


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
