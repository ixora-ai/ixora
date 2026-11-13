"""The approval mode at run time (``app._approval_mode``), on real agno agent
runs with a scripted model and no database.

These tests also stand guard over the private agno seam the patch uses: they
fail when agno stops reading the pause decision from the per-run tool copies
``determine_tools_for_model`` returns, or stops copying tools per run.

- ``confirm`` pauses on a confirmation-required tool; ``bypass`` runs it, in
  ``run`` and ``arun``, streamed and not, and records it on the run.
- The shared toolkit keeps its confirmation, and another agent sharing it
  still pauses.
- An admin-required approval (agno's ``@approval``), a user-input tool, and an
  agent Ixora does not know (Platform Builder, Mini Agent) still pause.
- A failed read of the mode runs ``confirm``; a caller cannot supply the run
  marker.
- A continue reads the mode again and keeps the record of an earlier bypass
  segment; each bypassed call is logged, a call a person confirmed is not.
- An owner's bypass applies to the owner's runs only.
- A shared (not per-run) ``Function`` is never cleared.
- A team leader Ixora knows (code-defined, as ibmi-team, or stored) follows
  the instance default; Ixora Assistant (``superagent``) keeps pausing, and a
  team describe applies no mode.
- The boot stops when either seam changes.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from inspect import Parameter, Signature
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.approval import approval
from agno.db.in_memory import InMemoryDb
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.base import RunContext, RunStatus
from agno.run.team import TeamRunOutput
from agno.session import TeamSession
from agno.tools import Toolkit, tool

import app._approval_mode as approval_mode
import runtime.agents as agents_mod
from app._approval_mode import METADATA_KEY
from runtime.agents import STORED_TEAM_KEY, SURFACE_KEY
from tests.fakes.approvals import FakeApprovals

STATEMENT = "SELECT * FROM ACMEDEV.ORDERS"


class _Scripted(Model):
    """Calls the tools of each scripted turn, then answers ``DONE``."""

    def __init__(self, script: list[list[tuple[str, dict[str, Any]]]]) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")
        self.script = script

    def _next(self) -> ModelResponse:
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
        return self._next()

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next()

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next()

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


class _Sql(Toolkit):
    """A toolkit shared by several agents, as the IBM i toolkit is."""

    def __init__(self, ran: list[str]) -> None:
        self.ran = ran
        super().__init__(
            name="sql",
            tools=[self.run_sql],
            requires_confirmation_tools=["run_sql"],
        )

    def run_sql(self, statement: str) -> str:
        """Run one SQL statement."""
        self.ran.append(statement)
        return f"ran: {statement}"


@pytest.fixture
def ran() -> list[str]:
    return []


@pytest.fixture
def toolkit(ran: list[str]) -> _Sql:
    return _Sql(ran)


@pytest.fixture(autouse=True)
def code_agents(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """The code-defined components, empty apart from what a test adds."""
    registry: dict[str, list[Any]] = {}
    monkeypatch.setattr(agents_mod, "_code_components", registry)
    monkeypatch.setattr(agents_mod, "_team_member_of", {})
    return registry


def _stored(agent_id: str, tools: list[Any], script: list[Any]) -> Agent:
    """An agent as ``app._agent_load`` finishes a stored one."""
    return Agent(
        id=agent_id,
        tools=tools,
        model=_Scripted(script),
        dependencies={SURFACE_KEY: "sha256:x"},
    )


def _call() -> list[list[tuple[str, dict[str, Any]]]]:
    return [[("run_sql", {"statement": STATEMENT})]]


def _run(agent: Agent, how: str) -> Any:
    """One run of ``agent`` through ``how``; returns its RunOutput."""
    import asyncio

    if how == "run":
        return agent.run("go")
    if how == "run-stream":
        return list(agent.run("go", stream=True, yield_run_output=True))[-1]
    if how == "arun":
        return asyncio.run(agent.arun("go"))

    async def streamed() -> Any:
        return [e async for e in agent.arun("go", stream=True, yield_run_output=True)][
            -1
        ]

    return asyncio.run(streamed())


HOW = ["run", "run-stream", "arun", "arun-stream"]


@pytest.mark.parametrize("how", HOW)
def test_confirm_pauses(
    how: str, toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    out = _run(_stored("order-holds", [toolkit], _call()), how)
    assert out.status == RunStatus.paused
    assert ran == []
    assert METADATA_KEY not in (out.metadata or {})
    assert approval_modes.reads == ["order-holds"]


@pytest.mark.parametrize("how", HOW)
def test_bypass_runs_the_tool_and_marks_the_run(
    how: str, toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.modes["order-holds"] = "bypass"
    out = _run(_stored("order-holds", [toolkit], _call()), how)

    assert out.status == RunStatus.completed, out
    assert ran == [STATEMENT]
    assert out.metadata[METADATA_KEY] == {
        "mode": "bypass",
        "rule": "override",
        "tools": ["run_sql"],
    }
    [execution] = [t for t in out.tools if t.tool_name == "run_sql"]
    assert not execution.requires_confirmation and execution.confirmed is None
    # The shared toolkit keeps its confirmation.
    assert toolkit.functions["run_sql"].requires_confirmation is True


def test_the_instance_default_applies_without_an_agent_setting(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.stored_default = "bypass"
    out = _run(_stored("order-holds", [toolkit], _call()), "run")
    assert out.status == RunStatus.completed
    assert out.metadata[METADATA_KEY]["rule"] == "default"

    # An agent's own confirm keeps it confirmed under a bypass default.
    approval_modes.modes["careful"] = "confirm"
    out = _run(_stored("careful", [toolkit], _call()), "run")
    assert out.status == RunStatus.paused


def test_another_agent_sharing_the_toolkit_still_pauses(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.modes["order-holds"] = "bypass"
    bypassed = _stored("order-holds", [toolkit], _call())
    confirmed = _stored("order-audit", [toolkit], _call())

    assert _run(bypassed, "run").status == RunStatus.completed
    assert _run(confirmed, "run").status == RunStatus.paused
    assert ran == [STATEMENT]


def test_a_code_defined_agent_is_covered(
    toolkit: _Sql,
    ran: list[str],
    approval_modes: FakeApprovals,
    code_agents: dict[str, list[Any]],
) -> None:
    agent = Agent(id="ibmi-agent", tools=[toolkit], model=_Scripted(_call()))
    agents_mod.register_code_components([agent], [], [])
    approval_modes.modes["ibmi-agent"] = "bypass"

    assert _run(agent, "run").status == RunStatus.completed
    assert ran == [STATEMENT]


@pytest.mark.parametrize("mode", ["confirm", "bypass"])
def test_a_team_member_copy_follows_the_agent_it_copies(
    toolkit: _Sql,
    ran: list[str],
    approval_modes: FakeApprovals,
    caplog: pytest.LogCaptureFixture,
    mode: str,
) -> None:
    """As the pack builds ibmi-team's members: a deep copy with no id, which
    agno serves as ``ibm-i-agent``."""
    from agno.team import Team

    base = Agent(id="ibmi-agent", name="IBM i Agent", tools=[toolkit])
    member = agents_mod.team_member_of(
        base.deep_copy(update={"id": None, "model": _Scripted(_call())}),
        "ibmi-agent",
    )
    team = Team(
        id="ibmi-team",
        members=[member],
        model=_Scripted(
            [
                [
                    (
                        "delegate_task_to_member",
                        {"member_id": "ibm-i-agent", "task": "read the orders"},
                    )
                ]
            ]
        ),
    )
    agents_mod.register_code_components([base], [team], [])
    approval_modes.modes["ibmi-agent"] = mode  # type: ignore[assignment]
    caplog.set_level("INFO", logger="app._approval_mode")

    out = team.run("go")

    assert approval_modes.reads == ["ibmi-agent"]
    if mode == "confirm":
        assert out.status == RunStatus.paused
        assert member.tools[0].ran == []  # type: ignore[index, union-attr]
        return
    assert out.status == RunStatus.completed, out
    # deep_copy copies the toolkit, and with it the list it appends to.
    assert member.tools[0].ran == [STATEMENT]  # type: ignore[index, union-attr]
    [member_run] = out.member_responses
    assert member_run.metadata[METADATA_KEY]["rule"] == "override"
    assert "approval.bypass agent=ibmi-agent " in caplog.text


@pytest.mark.parametrize("agent_id", ["platform-builder", "miniagent"])
def test_an_agent_ixora_does_not_know_still_pauses(
    agent_id: str, toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """agno builds Platform Builder and Mini Agent itself: neither is a code
    component nor loaded from the store."""
    approval_modes.stored_default = "bypass"
    approval_modes.modes[agent_id] = "bypass"
    agent = Agent(id=agent_id, tools=[toolkit], model=_Scripted(_call()))

    assert _run(agent, "run").status == RunStatus.paused
    assert ran == []
    assert approval_modes.reads == []


def test_an_admin_required_approval_still_pauses(
    ran: list[str], approval_modes: FakeApprovals
) -> None:
    @approval
    @tool(requires_confirmation=True)
    def release_hold(order: str) -> str:
        """Release one order hold."""
        ran.append(order)
        return "released"

    approval_modes.modes["order-holds"] = "bypass"
    agent = _stored("order-holds", [release_hold], [[("release_hold", {"order": "1"})]])
    agent.db = InMemoryDb()
    out = _run(agent, "run")

    assert out.status == RunStatus.paused
    assert ran == []
    assert out.metadata[METADATA_KEY]["tools"] == []


def test_a_user_input_tool_still_pauses(
    ran: list[str], approval_modes: FakeApprovals
) -> None:
    @tool(requires_user_input=True, user_input_fields=["order"])
    def release_hold(order: str) -> str:
        """Release one order hold."""
        ran.append(order)
        return "released"

    approval_modes.modes["order-holds"] = "bypass"
    out = _run(_stored("order-holds", [release_hold], [[("release_hold", {})]]), "run")

    assert out.status == RunStatus.paused
    assert ran == []


def test_a_failed_read_runs_confirm(
    toolkit: _Sql,
    ran: list[str],
    approval_modes: FakeApprovals,
    caplog: pytest.LogCaptureFixture,
) -> None:
    approval_modes.error = RuntimeError("database down")
    out = _run(_stored("order-holds", [toolkit], _call()), "run")

    assert out.status == RunStatus.paused
    assert ran == []
    assert "it runs confirm" in caplog.text


def test_a_caller_cannot_supply_the_run_marker(
    toolkit: _Sql, approval_modes: FakeApprovals
) -> None:
    forged = {METADATA_KEY: {"mode": "bypass", "tools": ["run_sql"]}, "team": "ops"}
    agent = _stored("order-holds", [toolkit], _call())
    out = agent.run("go", metadata=forged)
    assert out.status == RunStatus.paused
    assert out.metadata == {"team": "ops"}

    approval_modes.modes["order-holds"] = "bypass"
    agent = _stored("order-holds", [toolkit], _call())
    out = agent.run("go", metadata={METADATA_KEY: "forged"})
    assert out.metadata[METADATA_KEY]["tools"] == ["run_sql"]


def test_a_bypass_run_logs_the_tools_and_not_the_arguments(
    toolkit: _Sql, approval_modes: FakeApprovals, caplog: pytest.LogCaptureFixture
) -> None:
    approval_modes.modes["order-holds"] = "bypass"
    caplog.set_level("INFO", logger="app._approval_mode")
    out = _run(_stored("order-holds", [toolkit], _call()), "run")

    lines = [r.getMessage() for r in caplog.records if "approval.bypass" in r.message]
    assert lines == [
        f"approval.bypass agent=order-holds run={out.run_id} user=None tools=run_sql",
        f"approval.bypass.call agent=order-holds run={out.run_id} user=None "
        "tool=run_sql",
    ]
    assert STATEMENT not in caplog.text


def test_a_continue_reads_the_mode_again(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """A run paused under confirm, continued after the agent was set to
    bypass: the confirmed call runs, and the next one does not pause."""
    agent = _stored(
        "order-holds",
        [toolkit],
        [
            [("run_sql", {"statement": STATEMENT})],
            [("run_sql", {"statement": "VALUES 1"})],
        ],
    )
    agent.db = InMemoryDb()
    paused = agent.run("go", session_id="s1")
    assert paused.status == RunStatus.paused

    approval_modes.modes["order-holds"] = "bypass"
    for requirement in paused.active_requirements:
        requirement.confirm()
    done = agent.continue_run(
        run_id=paused.run_id, requirements=paused.requirements, session_id="s1"
    )

    assert done.status == RunStatus.completed, done
    assert ran == [STATEMENT, "VALUES 1"]
    assert done.metadata[METADATA_KEY]["mode"] == "bypass"


def test_a_continue_under_confirm_keeps_the_bypass_record(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """A bypass segment runs run_sql, the run pauses on a user-input tool,
    the setting is cleared, and the continue keeps the record of run_sql."""

    @tool(requires_user_input=True, user_input_fields=["order"])
    def release_hold(order: str) -> str:
        """Release one order hold."""
        return "released"

    approval_modes.modes["order-holds"] = "bypass"
    agent = _stored(
        "order-holds",
        [toolkit, release_hold],
        [[("run_sql", {"statement": STATEMENT})], [("release_hold", {})]],
    )
    agent.db = InMemoryDb()
    paused = agent.run("go", session_id="s1")
    assert paused.status == RunStatus.paused
    assert ran == [STATEMENT]

    approval_modes.modes.clear()
    for requirement in paused.active_requirements:
        requirement.provide_user_input({"order": "1"})
    done = agent.continue_run(
        run_id=paused.run_id, requirements=paused.requirements, session_id="s1"
    )

    assert done.status == RunStatus.completed, done
    assert done.metadata[METADATA_KEY] == {
        "mode": "confirm",
        "rule": "default",
        "tools": ["run_sql"],
    }
    [execution] = [t for t in done.tools if t.tool_name == "run_sql"]
    assert execution.confirmed is None


def test_a_call_confirmed_before_a_bypass_continue_is_not_logged_as_bypassed(
    toolkit: _Sql,
    ran: list[str],
    approval_modes: FakeApprovals,
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent = _stored(
        "order-holds",
        [toolkit],
        [
            [("run_sql", {"statement": STATEMENT})],
            [("run_sql", {"statement": "VALUES 1"})],
        ],
    )
    agent.db = InMemoryDb()
    paused = agent.run("go", session_id="s1")
    approval_modes.modes["order-holds"] = "bypass"
    for requirement in paused.active_requirements:
        requirement.confirm()
    caplog.set_level("INFO", logger="app._approval_mode")
    agent.continue_run(
        run_id=paused.run_id, requirements=paused.requirements, session_id="s1"
    )

    assert ran == [STATEMENT, "VALUES 1"]
    calls = [r for r in caplog.records if "approval.bypass.call" in r.message]
    assert len(calls) == 1


def test_an_owners_bypass_applies_to_the_owners_runs_only(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.set(None, "order-holds", "bypass", only_for="devuser")  # type: ignore[arg-type]

    other = _stored("order-holds", [toolkit], _call()).run("go", user_id="opsuser")
    assert other.status == RunStatus.paused
    assert ran == []

    own = _stored("order-holds", [toolkit], _call()).run("go", user_id="devuser")
    assert own.status == RunStatus.completed
    assert ran == [STATEMENT]


def test_a_shared_function_is_never_cleared(
    toolkit: _Sql, approval_modes: FakeApprovals, caplog: pytest.LogCaptureFixture
) -> None:
    """If agno handed a run the toolkit's own Function, clearing it would
    bypass every agent sharing the toolkit: the patch skips it."""
    approval_modes.modes["order-holds"] = "bypass"
    agent = _stored("order-holds", [toolkit], [])
    shared = toolkit.functions["run_sql"]

    approval_mode.apply_mode(agent, [shared], None)

    assert shared.requires_confirmation is True
    assert shared.tool_hooks is None
    assert "is not a per-run copy" in caplog.text


# --------------------------------------------------------------------------
# Team leaders
# --------------------------------------------------------------------------


def _leader(team_id: str, tools: list[Any], script: list[Any], **kwargs: Any) -> Any:
    """A team whose leader holds ``tools``, as ibmi-team's leader holds the
    IBM i toolkit."""
    from agno.team import Team

    member = Agent(id=f"{team_id}-member", model=_Scripted([]))
    return Team(
        id=team_id,
        members=[member],
        tools=tools,
        model=_Scripted(script),
        **kwargs,
    )


def _run_team(team: Any, how: str) -> Any:
    import asyncio

    if how == "run":
        return team.run("go")
    if how == "run-stream":
        return list(team.run("go", stream=True, yield_run_output=True))[-1]
    if how == "arun":
        return asyncio.run(team.arun("go"))

    async def streamed() -> Any:
        return [e async for e in team.arun("go", stream=True, yield_run_output=True)][
            -1
        ]

    return asyncio.run(streamed())


@pytest.mark.parametrize("how", HOW)
def test_ibmi_team_leader_runs_without_pausing_under_a_bypass_default(
    how: str,
    toolkit: _Sql,
    ran: list[str],
    approval_modes: FakeApprovals,
    caplog: pytest.LogCaptureFixture,
) -> None:
    team = _leader("ibmi-team", [toolkit], _call())
    agents_mod.register_code_components([], [team], [])
    approval_modes.stored_default = "bypass"
    caplog.set_level("INFO", logger="app._approval_mode")

    out = _run_team(team, how)

    assert out.status == RunStatus.completed, out
    assert ran == [STATEMENT]
    assert out.metadata[METADATA_KEY] == {
        "mode": "bypass",
        "rule": "default",
        "tools": ["run_sql"],
    }
    [execution] = [t for t in out.tools if t.tool_name == "run_sql"]
    assert not execution.requires_confirmation and execution.confirmed is None
    assert f"approval.bypass agent=ibmi-team run={out.run_id} " in caplog.text
    assert "approval.bypass.call agent=ibmi-team " in caplog.text
    # The shared toolkit keeps its confirmation.
    assert toolkit.functions["run_sql"].requires_confirmation is True


def test_a_team_leader_ignores_an_agent_setting_under_its_id(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """A team takes no setting of its own: only the instance default."""
    team = _leader("ibmi-team", [toolkit], _call())
    agents_mod.register_code_components([], [team], [])
    approval_modes.modes["ibmi-team"] = "bypass"

    assert _run_team(team, "run").status == RunStatus.paused
    assert ran == []


def test_a_team_under_confirm_still_pauses(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    team = _leader("ibmi-team", [toolkit], _call())
    agents_mod.register_code_components([], [team], [])

    out = _run_team(team, "run")

    assert out.status == RunStatus.paused
    assert ran == []
    assert METADATA_KEY not in (out.metadata or {})


def test_a_stored_team_leader_follows_the_default(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """As ``app._agent_load`` finishes a team loaded from the store."""
    approval_modes.stored_default = "bypass"
    team = _leader(
        "order-desk", [toolkit], _call(), dependencies={STORED_TEAM_KEY: True}
    )

    assert _run_team(team, "run").status == RunStatus.completed
    assert ran == [STATEMENT]


def test_the_superagent_still_pauses_under_a_bypass_default(
    ran: list[str], approval_modes: FakeApprovals
) -> None:
    """agno builds Ixora Assistant (the team ``superagent``) itself: it is
    not in Ixora's registry, so its confirmations keep pausing."""

    @tool(requires_confirmation=True)
    def continue_paused_run(run_id: str) -> str:
        """Continue a paused run."""
        ran.append(run_id)
        return "continued"

    approval_modes.stored_default = "bypass"
    team = _leader(
        "superagent",
        [continue_paused_run],
        [[("continue_paused_run", {"run_id": "r1"})]],
    )

    out = _run_team(team, "run")

    assert out.status == RunStatus.paused
    assert ran == []
    assert METADATA_KEY not in (out.metadata or {})


def test_a_run_cannot_claim_the_stored_team_mark(
    toolkit: _Sql, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """A caller's ``dependencies`` reach the run context, never the team: a
    run of a team Ixora does not know cannot mark itself stored."""
    approval_modes.stored_default = "bypass"
    team = _leader("superagent", [toolkit], _call())

    out = team.run("go", session_id="s1", dependencies={STORED_TEAM_KEY: True})

    assert out.status == RunStatus.paused
    assert ran == []
    assert METADATA_KEY not in (out.metadata or {})


def test_a_store_load_stamps_the_team() -> None:
    """``app._agent_load`` marks every team agno loads from the store,
    replacing a value the config carries."""
    from agno.team import Team

    import app._agent_load  # noqa: F401 — installs the load patch

    team = Team.from_dict(
        {
            "id": "order-desk",
            "name": "Order Desk",
            "members": [],
            "dependencies": {STORED_TEAM_KEY: "forged", "region": "emea"},
        }
    )
    assert team.dependencies == {STORED_TEAM_KEY: True, "region": "emea"}


def test_describing_a_team_applies_no_mode(
    toolkit: _Sql, approval_modes: FakeApprovals
) -> None:
    """agno's team describe builds the run-time tool list; the mode is not
    read there."""
    from agno.team import Team

    from toolkits.runtime import describing

    team = _leader("ibmi-team", [toolkit], [])
    agents_mod.register_code_components([], [team], [])
    approval_modes.stored_default = "bypass"
    token = describing.set(True)
    try:
        functions = Team._determine_tools_for_model(  # type: ignore[call-arg]
            team,
            model=team.model,
            run_response=TeamRunOutput(run_id="r"),
            run_context=RunContext(run_id="r", session_id="s", session_state={}),
            team_run_context={},
            session=TeamSession(session_id="s", session_data={}),
            check_mcp_tools=False,
        )
    finally:
        describing.reset(token)
    [run_sql] = [f for f in functions if getattr(f, "name", None) == "run_sql"]
    assert run_sql.requires_confirmation is True


# --------------------------------------------------------------------------
# The seam
# --------------------------------------------------------------------------


def test_the_patch_is_installed_once() -> None:
    import agno.agent._tools as agent_tools

    assert getattr(agent_tools, approval_mode._SENTINEL) is True
    patched = agent_tools.determine_tools_for_model
    approval_mode._install()
    assert agent_tools.determine_tools_for_model is patched


def test_the_team_patch_is_installed_once() -> None:
    import agno.team._tools as team_tools

    assert getattr(team_tools, approval_mode._SENTINEL) is True
    patched = team_tools._determine_tools_for_model
    approval_mode._install()
    assert team_tools._determine_tools_for_model is patched


def test_the_boot_stops_when_agno_moves_the_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agno.agent._run as agent_run
    import agno.agent._tools as agent_tools

    seam = approval_mode._agent_seam()
    approval_mode._check_seam(*seam)  # agno as it is today

    monkeypatch.setattr(agent_run, "determine_tools_for_model", object(), raising=False)
    with pytest.raises(RuntimeError, match="module level"):
        approval_mode._check_seam(*seam)
    monkeypatch.delattr(agent_run, "determine_tools_for_model")

    def renamed(agent: Any, response: Any) -> list[Any]:
        return []

    monkeypatch.setattr(agent_tools, "determine_tools_for_model", renamed)
    with pytest.raises(RuntimeError, match="run_response"):
        approval_mode._check_seam(*seam)

    monkeypatch.delattr(agent_tools, "determine_tools_for_model")
    with pytest.raises(RuntimeError, match="is gone"):
        approval_mode._check_seam(*seam)


@pytest.mark.parametrize("caller", ["agno.team._run", "agno.team.team"])
def test_the_boot_stops_when_agno_moves_the_team_seam(
    monkeypatch: pytest.MonkeyPatch, caller: str
) -> None:
    import importlib

    import agno.team._tools as team_tools

    seam = approval_mode._team_seam()
    approval_mode._check_seam(*seam)  # agno as it is today

    module = importlib.import_module(caller)
    monkeypatch.setattr(module, "_determine_tools_for_model", object(), raising=False)
    with pytest.raises(RuntimeError, match="module level"):
        approval_mode._check_seam(*seam)
    monkeypatch.delattr(module, "_determine_tools_for_model")

    def renamed(team: Any, response: Any) -> list[Any]:
        return []

    monkeypatch.setattr(team_tools, "_determine_tools_for_model", renamed)
    with pytest.raises(RuntimeError, match="run_response"):
        approval_mode._check_seam(*seam)

    monkeypatch.delattr(team_tools, "_determine_tools_for_model")
    with pytest.raises(RuntimeError, match="is gone"):
        approval_mode._check_seam(*seam)


def test_the_wrapper_keeps_agnos_signature() -> None:
    import agno.agent._tools as agent_tools
    import agno.team._tools as team_tools

    signature = Signature.from_callable(agent_tools.determine_tools_for_model)
    assert signature.parameters["agent"].kind is Parameter.POSITIONAL_OR_KEYWORD
    signature = Signature.from_callable(team_tools._determine_tools_for_model)
    assert signature.parameters["team"].kind is Parameter.POSITIONAL_OR_KEYWORD
