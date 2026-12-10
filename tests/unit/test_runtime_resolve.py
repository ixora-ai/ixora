"""Which source a tool call runs on, and the connection that resolves to
(rule 5.1): a YAML tool's own source, else the agent's default source, on
the connection apply stored for it, whoever calls. A code component runs on
source ``system`` of the applied ``ibmi-agent``, and a stored component no
manifest defines is refused."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.team import Team

import runtime.override as override_mod
import runtime.resolve as resolve_mod
from auth.context import current_principal
from auth.principals import LOCAL_PRINCIPAL, Principal, PrincipalService
from connections.service import ConnectionNotFound, OwnerDisabled
from runtime.agents import MANIFEST_KEY, SURFACE_KEY, ConnectionRequired
from runtime.resolve import (
    AgentNeedsConversion,
    ConnectionOwnerDisabled,
    ShadowedAgent,
    SourceConnectionGone,
    SubmitterInactive,
    acting_principal,
    resolve_target,
    tool_source,
)

# A stored team with no model loads with the instance default.
pytestmark = pytest.mark.usefixtures("environment_default")

ADAM = Principal(id=uuid4(), name="adam", role="member", is_admin=False)
EVE = Principal(id=uuid4(), name="eve", role="member", is_admin=False)
# adam's service account: it acts for adam.
ADAM_SA = replace(ADAM, via="sa:ci-nightly")

INSPECT = uuid4()
RELEASE = uuid4()

AGENT = Agent(
    id="order-holds",
    dependencies={
        "ibmi_tool_sources": {"release_hold": "release", "list_holds": "inspect"},
        "ibmi_default_source": "inspect",
        "sources": {
            "inspect": {"type": "ibmi", "connection": str(INSPECT)},
            "release": {"type": "ibmi", "connection": str(RELEASE)},
        },
        # Stamped by agno's load (app._agent_load).
        SURFACE_KEY: "s1",
        MANIFEST_KEY: True,
    },
)


@pytest.mark.parametrize(
    ("dependencies", "tool", "source"),
    [
        (AGENT.dependencies, "release_hold", "release"),
        (AGENT.dependencies, "list_holds", "inspect"),
        (AGENT.dependencies, None, "inspect"),  # built-in tools: the default
        (AGENT.dependencies, "not_declared", "inspect"),  # a toolset's tool
        ({"ibmi_tool_sources": {"t": "a"}}, None, None),
        ({"ibmi_default_source": ""}, None, None),
        (None, "x", None),
    ],
)
def test_tool_source(dependencies: Any, tool: str | None, source: str | None) -> None:
    assert tool_source(dependencies, tool) == source


class _Connections:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID, str | None, str | None]] = []
        # connection id → its disabled owner
        self.disabled: dict[UUID, str] = {}
        self.gone: set[UUID] = set()
        self.actors: list[Principal | None] = []

    def target(
        self,
        connection_id: UUID,
        *,
        agent_id: str | None = None,
        run_id: str | None = None,
        actor: Principal | None = None,
    ) -> Any:
        if connection_id in self.disabled:
            raise OwnerDisabled(self.disabled[connection_id], "prod-ro")
        if connection_id in self.gone:
            raise ConnectionNotFound("gone")
        self.calls.append((connection_id, agent_id, run_id))
        self.actors.append(actor)
        return SimpleNamespace(connection_id=connection_id)


class _Engine:
    """Records the statements run in ``begin()`` blocks."""

    def __init__(self) -> None:
        self.statements: list[Any] = []

    @contextmanager
    def begin(self) -> Any:
        yield SimpleNamespace(execute=self.statements.append)


@contextmanager
def _as(principal: Principal | None) -> Iterator[None]:
    """Run inside a request the auth middleware resolved to ``principal``."""
    token = current_principal.set(principal)
    try:
        yield
    finally:
        current_principal.reset(token)


# run id -> its run_overrides row (agent id, source -> connection id).
_ROWS: dict[str, Any] = {}


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_Connections, _Engine]]:
    """The runtime's services as fakes, inside a request adam makes (a test
    names another caller with ``_as``). No run has an override row unless a
    test puts one in :data:`_ROWS`."""
    connections = _Connections()
    engine = _Engine()
    _ROWS.clear()
    monkeypatch.setattr(override_mod, "_read", _ROWS.get)
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [])
    monkeypatch.setattr(resolve_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(resolve_mod, "get_engine", lambda: engine)
    monkeypatch.setattr(resolve_mod, "_last_touched", {})
    with _as(ADAM):
        yield connections, engine


def test_a_yaml_tool_runs_on_its_own_source(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    resolved = resolve_target(AGENT, "release_hold", run_id="run-1")
    assert (resolved.target.connection_id, resolved.via) == (RELEASE, "agent")
    assert connections.calls == [(RELEASE, "order-holds", "run-1")]
    assert connections.actors == [ADAM]


def test_built_in_tools_run_on_the_default_source(
    wired: tuple[_Connections, _Engine],
) -> None:
    resolved = resolve_target(AGENT, None)
    assert (resolved.target.connection_id, resolved.via) == (INSPECT, "agent")


@pytest.mark.parametrize("caller", [EVE, ADAM_SA, LOCAL_PRINCIPAL])
def test_whoever_calls_runs_on_the_agents_connection(
    wired: tuple[_Connections, _Engine], caller: Principal
) -> None:
    """A person who did not apply the agent, and a service account (whose
    owner has connections of their own), run on the agent's connection."""
    connections, _ = wired
    with _as(caller):
        resolved = resolve_target(AGENT, "list_holds")
    assert resolved.target.connection_id == INSPECT
    assert connections.actors == [caller]


def test_a_source_without_a_connection_is_gone(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    deps = dict(AGENT.dependencies or {})
    deps["sources"] = {"inspect": {"type": "ibmi"}}
    with pytest.raises(SourceConnectionGone) as info:
        resolve_target(Agent(id="order-holds", dependencies=deps), "list_holds")
    assert str(info.value) == (
        "Source inspect of agent order-holds has no connection: the one it "
        "named was removed. Apply the manifest again, with --connection "
        "inspect=<name> to name another."
    )
    assert connections.calls == []


def test_a_connection_removed_since_the_apply_is_gone(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    connections.gone.add(RELEASE)
    with pytest.raises(SourceConnectionGone, match="Source release of agent"):
        resolve_target(AGENT, "release_hold")


def test_a_disabled_owners_connection_refuses(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    connections.disabled[RELEASE] = "bob"
    with pytest.raises(ConnectionOwnerDisabled) as info:
        resolve_target(AGENT, "release_hold")
    assert "bob is disabled (connection_owner_disabled)" in str(info.value)
    assert "--connection release=<name>" in str(info.value)


@pytest.mark.parametrize(
    ("applied", "access", "suffix"),
    [("read_only", "read call", ":ro"), ("read_write", "all", "")],
)
def test_a_code_component_runs_on_ibmi_agents_system_source(
    wired: tuple[_Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    applied: str,
    access: str,
    suffix: str,
) -> None:
    """The built-in team's leader and members run on the connection of
    source system of the applied ibmi-agent, whoever calls, capped by the
    access that source was applied with."""
    import sources.service as sources_mod

    connections, _ = wired
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: False)
    system = uuid4()
    monkeypatch.setattr(
        sources_mod,
        "builtin_connection",
        lambda: SimpleNamespace(connection_id=system, access=applied),
    )
    monkeypatch.setattr(connections, "target", _all_target)
    for component in ("ibmi-team", "ibm-i-agent"):
        with _as(EVE):
            resolved = resolve_target(
                SimpleNamespace(id=component, dependencies=None), None
            )
        assert (resolved.target.connection_id, resolved.via) == (system, "agent")
        assert resolved.target.access == access
        assert resolved.target.pool_key == f"conn:{system}:v1{suffix}"


def test_a_code_component_without_an_applied_ibmi_agent_is_refused(
    wired: tuple[_Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sources.service as sources_mod

    connections, _ = wired
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: False)

    def missing() -> Any:
        raise ConnectionRequired()

    monkeypatch.setattr(sources_mod, "builtin_connection", missing)
    with pytest.raises(ConnectionRequired, match="examples/ibmi-agents/ibmi-agent"):
        resolve_target(SimpleNamespace(id="ibmi-team"), None)
    assert connections.calls == []


def _all_target(connection_id: UUID, **_: Any) -> Any:
    """A connection whose JDBC access is ``all``."""
    from pydantic import SecretStr

    from connections.service import ConnectionTarget
    from mapepire.connection import DaemonServer

    return ConnectionTarget(
        connection_id=connection_id,
        name="prod",
        user="AGENTSVC",
        system_name=None,
        server=DaemonServer(host="h", user="AGENTSVC", password=SecretStr("x")),
        jdbc_options={"access": "all", "naming": "system"},
        access="all",
        pool_key=f"conn:{connection_id}:v1",
        owner="admin",
    )


@pytest.mark.parametrize(
    "studio",
    [
        SimpleNamespace(id="studio", dependencies={SURFACE_KEY: "s1"}),
        Agent(
            id="studio", dependencies=dict(AGENT.dependencies or {}) | {MANIFEST_KEY: 1}
        ),
    ],
)
def test_a_component_no_manifest_defines_has_no_connection(
    wired: tuple[_Connections, _Engine], studio: Any
) -> None:
    """A Studio agent (or an object agno did not load) is refused, whatever
    its dependencies claim: only the load stamps a manifest agent."""
    connections, _ = wired
    with pytest.raises(AgentNeedsConversion, match="ixora/v3"):
        resolve_target(studio, None)
    assert connections.calls == []


def test_a_stored_team_cannot_claim_a_manifest(
    wired: tuple[_Connections, _Engine],
) -> None:
    """A team leader's tools run with the team as the caller. Its config
    dependencies are whatever its writer set: claiming the manifest stamp
    and an agent's sources runs on no connection."""
    connections, _ = wired
    team = Team.from_dict(
        {"name": "t", "members": [], "dependencies": dict(AGENT.dependencies or {})}
    )
    team.id = "order-holds"
    for tool in ("list_holds", "release_hold"):
        with pytest.raises(AgentNeedsConversion):
            resolve_target(team, tool)
    assert connections.calls == []


def test_a_stored_component_shadowing_a_code_id_is_refused(
    wired: tuple[_Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: True)
    with pytest.raises(ShadowedAgent, match="code-defined agent"):
        resolve_target(AGENT, "release_hold")
    assert wired[0].calls == []


def test_last_used_is_touched_at_most_once_per_interval(
    wired: tuple[_Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, engine = wired
    clock = iter([1000.0, 1100.0, 1000.0 + resolve_mod.TOUCH_INTERVAL_SECONDS])
    monkeypatch.setattr(resolve_mod.time, "monotonic", lambda: next(clock))

    for _ in range(3):
        resolve_target(AGENT, "release_hold")

    assert len(engine.statements) == 2
    # Use is not an edit: the statement keeps updated_at as it is.
    compiled = str(engine.statements[0].compile())
    assert "last_used_at=now()" in compiled
    assert "updated_at=ixora.connections.updated_at" in compiled


@pytest.mark.parametrize(
    ("applied", "jdbc", "access", "suffix"),
    [
        ("read_only", "all", "read call", ":ro"),
        ("read_only", "read call", "read call", ""),
        ("read_write", "all", "all", ""),
    ],
)
def test_a_read_only_ibmi_source_caps_an_all_connection(
    wired: tuple[_Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    applied: str,
    jdbc: str,
    access: str,
    suffix: str,
) -> None:
    """A named ibmi source applied with ``access: read_only`` runs a
    connection whose JDBC access is ``all`` at ``read call``, on its own
    pool; a call's access is the narrower of the two."""
    connections, _ = wired

    def target(connection_id: UUID, **_: Any) -> Any:
        return replace(
            _all_target(connection_id),
            jdbc_options={"access": jdbc, "naming": "system"},
            access=jdbc,
        )

    monkeypatch.setattr(connections, "target", target)
    deps = dict(AGENT.dependencies or {})
    deps["sources"] = {
        "release": {"type": "ibmi", "connection": str(RELEASE), "access": applied}
    }
    resolved = resolve_target(
        Agent(id="order-holds", dependencies=deps), "release_hold"
    )
    assert resolved.target.access == access
    assert resolved.target.jdbc_options == {"access": access, "naming": "system"}
    assert resolved.target.pool_key == f"conn:{RELEASE}:v1{suffix}"


# ---------------------------------------------------------------------------
# Override (runtime.override)
# ---------------------------------------------------------------------------

MINE = uuid4()


def _row(**overrides: UUID) -> Any:
    return override_mod._Row("order-holds", dict(overrides))


def test_an_overridden_run_resolves_to_the_override_connection(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    _ROWS["run-1"] = _row(release=MINE)
    resolved = resolve_target(AGENT, "release_hold", run_id="run-1", marked=True)
    assert (resolved.target.connection_id, resolved.via) == (MINE, "override")
    assert (resolved.source, resolved.connection_id) == ("release", MINE)
    # A source the run does not override stays on the agent's connection.
    other = resolve_target(AGENT, "list_holds", run_id="run-1", marked=True)
    assert (other.target.connection_id, other.via) == (INSPECT, "agent")
    assert connections.calls == [
        (MINE, "order-holds", "run-1"),
        (INSPECT, "order-holds", "run-1"),
    ]


def test_a_run_without_a_row_resolves_to_the_agents_connection(
    wired: tuple[_Connections, _Engine],
) -> None:
    _ROWS["run-other"] = _row(release=MINE)
    resolved = resolve_target(AGENT, "release_hold", run_id="run-2")
    assert (resolved.target.connection_id, resolved.via) == (RELEASE, "agent")


def test_another_agents_row_is_not_this_runs(
    wired: tuple[_Connections, _Engine],
) -> None:
    _ROWS["run-1"] = override_mod._Row("someone-else", {"release": MINE})
    resolved = resolve_target(AGENT, "release_hold", run_id="run-1")
    assert resolved.target.connection_id == RELEASE


@pytest.mark.parametrize(
    ("applied", "jdbc", "access", "suffix"),
    [
        ("read_only", "all", "read call", ":ro"),
        ("read_only", "read only", "read only", ""),
        ("read_write", "all", "all", ""),
        ("read_write", "read call", "read call", ""),
    ],
)
def test_an_override_never_widens_the_sources_access(
    wired: tuple[_Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    applied: str,
    jdbc: str,
    access: str,
    suffix: str,
) -> None:
    """The call runs at the narrower of the source's stored access and the
    override connection's."""
    connections, _ = wired

    def target(connection_id: UUID, **_: Any) -> Any:
        return replace(
            _all_target(connection_id),
            jdbc_options={"access": jdbc, "naming": "system"},
            access=jdbc,
        )

    monkeypatch.setattr(connections, "target", target)
    deps = dict(AGENT.dependencies or {})
    deps["sources"] = {
        "release": {"type": "ibmi", "connection": str(RELEASE), "access": applied}
    }
    _ROWS["run-1"] = _row(release=MINE)
    resolved = resolve_target(
        Agent(id="order-holds", dependencies=deps), "release_hold", run_id="run-1"
    )
    assert resolved.via == "override"
    assert resolved.target.access == access
    assert resolved.target.pool_key == f"conn:{MINE}:v1{suffix}"


def test_a_continue_resolves_from_the_row_after_the_route_is_gone(
    wired: tuple[_Connections, _Engine],
) -> None:
    """A continue runs in another request: the context variable is empty,
    and the row alone decides."""
    _ROWS["run-1"] = _row(release=MINE)
    assert override_mod.run_route.get() is None
    resolved = resolve_target(AGENT, "release_hold", run_id="run-1", marked=True)
    assert (resolved.target.connection_id, resolved.via) == (MINE, "override")


def test_a_marked_run_without_a_row_is_refused(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    with pytest.raises(override_mod.OverrideConnectionGone, match="Start the run"):
        resolve_target(AGENT, "list_holds", run_id="run-1", marked=True)
    assert connections.calls == []


def test_a_route_with_overrides_and_no_row_is_refused(
    wired: tuple[_Connections, _Engine],
) -> None:
    """The context variable holds overrides for this agent, but the pre-hook
    wrote no row: the call never falls back to the agent's connections."""
    connections, _ = wired
    token = override_mod.run_route.set(
        override_mod.RunRoute("order-holds", {"release": MINE}, ADAM)
    )
    try:
        with pytest.raises(override_mod.OverrideConnectionGone):
            resolve_target(AGENT, "list_holds", run_id="run-1")
    finally:
        override_mod.run_route.reset(token)
    assert connections.calls == []


def test_a_removed_override_connection_is_gone(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    connections.gone.add(MINE)
    _ROWS["run-1"] = _row(release=MINE)
    with pytest.raises(override_mod.OverrideConnectionGone):
        resolve_target(AGENT, "release_hold", run_id="run-1", marked=True)


def test_a_disabled_override_owner_refuses(
    wired: tuple[_Connections, _Engine],
) -> None:
    connections, _ = wired
    connections.disabled[MINE] = "bob"
    _ROWS["run-1"] = _row(release=MINE)
    with pytest.raises(ConnectionOwnerDisabled, match="bob is disabled"):
        resolve_target(AGENT, "release_hold", run_id="run-1", marked=True)


def test_a_code_component_never_takes_an_override(
    wired: tuple[_Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sources.service as sources_mod

    system = uuid4()
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: False)
    monkeypatch.setattr(
        sources_mod,
        "builtin_connection",
        lambda: SimpleNamespace(connection_id=system, access="read_write"),
    )
    _ROWS["run-1"] = override_mod._Row("ibmi-team", {"system": MINE})
    resolved = resolve_target(
        SimpleNamespace(id="ibmi-team", dependencies=None), None, run_id="run-1"
    )
    assert (resolved.target.connection_id, resolved.via) == (system, "agent")


def test_the_run_cache_holds_at_most_its_size() -> None:
    cache = override_mod._Cache(3)
    for n in range(5):
        cache.put(f"run-{n}", None)
    assert len(cache) == 3
    assert cache.get("run-0") == (False, None)
    assert cache.get("run-4") == (True, None)
    assert override_mod.CACHE_SIZE == 4096
    assert override_mod._cache._size == override_mod.CACHE_SIZE


# ---------------------------------------------------------------------------
# Who a password reveal is audited to
# ---------------------------------------------------------------------------


@contextmanager
def _queued(authority: Any) -> Iterator[None]:
    """Run outside any request, with ``authority`` in agno's scope: what
    agno's durable queue worker restored from the job, and what every run
    nested in the queued run (a team member, a workflow step) inherits."""
    from agno.run.authorization import authorization_scope

    with _as(None), authorization_scope(lambda: authority):
        yield


def _saved(principal_id: str | None, **flags: Any) -> Any:
    """agno's saved authority of the submitter ``principal_id``."""
    from agno.os.authz.provider import AuthorizationContext
    from agno.run.authorization import RunAuthorization

    return RunAuthorization(
        SimpleNamespace(),  # type: ignore[arg-type]
        AuthorizationContext(principal_id=principal_id),
        enforce_tools=False,
        **flags,
    )


def test_a_queued_run_is_audited_to_its_submitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {"adam": ADAM}
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: active.get(name))
    with _queued(_saved("adam")):
        assert acting_principal() == ADAM
    active.clear()  # adam was disabled since
    with _queued(_saved("adam")), pytest.raises(SubmitterInactive):
        # Nothing is audited to no one: the reveal is refused.
        acting_principal()


def test_a_call_in_a_queued_run_runs_on_the_agents_connection(
    wired: tuple[_Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    connections, _ = wired
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: ADAM)
    with _queued(_saved("adam")):
        resolved = resolve_target(AGENT, "list_holds", run_id="member-run")
    assert (resolved.target.connection_id, resolved.via) == (INSPECT, "agent")
    assert connections.actors == [ADAM]


def test_a_queued_slack_run_is_audited_to_no_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Slack member who sent the message is no ixora principal: the mark
    on the authority survives the ticket (``auth.context.mark_interface``)."""
    from agno.os.authz.run_context import restore_authorization

    from auth.context import interface_run, mark_interface

    monkeypatch.setattr(PrincipalService, "get", lambda self, name: None)
    sender = _saved("U0MEMBER")
    token = interface_run.set(None)
    try:
        mark_interface(sender, "slack")
    finally:
        interface_run.reset(token)  # the worker is another task
    restored = restore_authorization(SimpleNamespace(), sender.snapshot())
    with _queued(restored):
        assert acting_principal() is None


def test_a_queued_service_account_run_is_audited_to_its_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = SimpleNamespace(
        owner_id=ADAM.id,
        owner_name="adam",
        role="member",
        disabled_at=None,
        expired=lambda: False,
    )
    monkeypatch.setattr(
        PrincipalService,
        "service_account_owner",
        lambda self, name: owner if name == "ci-nightly" else None,
    )
    with _queued(_saved("sa:ci-nightly", service_account=True)):
        assert acting_principal() == ADAM_SA


@pytest.mark.parametrize("mode", ["token", "none"])
def test_a_queued_scheduled_or_company_run_is_audited_to_no_one(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from agno.company.execution import _ExecutorAuthorization
    from agno.company.routines import _RoutineAuthorization

    monkeypatch.setenv("IXORA_AUTH", mode)
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: ADAM)
    for authority in (
        _saved("adam", scheduled=True),
        _ExecutorAuthorization(_saved("adam"), task_id="t1"),
        _RoutineAuthorization(None, routine_id="r1"),
    ):
        with _queued(authority):
            assert acting_principal() is None
    if mode == "none":
        # agno saves no authority for a run submitted under IXORA_AUTH=none.
        with _queued(None):
            assert acting_principal() == LOCAL_PRINCIPAL
