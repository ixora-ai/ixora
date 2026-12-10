"""Which slot a tool call runs under, and the connection that resolves to:
the slot's binding (the caller's default when it allows override), else the
caller's default connection when the agent is covered for them, else a
refusal naming the fixes. A code component runs on source ``system`` of the
applied ``ibmi-agent``, and a stored component no manifest defines is
refused."""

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

import runtime.resolve as resolve_mod
from auth.context import current_principal
from auth.principals import (
    LOCAL_PRINCIPAL,
    SCHEDULER_PRINCIPAL,
    Principal,
    PrincipalService,
)
from connections.service import OwnerDisabled
from runtime.agents import AUTHOR_KEY, MANIFEST_KEY, SURFACE_KEY, ConnectionRequired
from runtime.bindings import Binding, Slot
from runtime.resolve import (
    AgentNeedsConversion,
    ConnectionOwnerDisabled,
    NoProfile,
    ShadowedAgent,
    UnboundProfile,
    SubmitterInactive,
    acting_principal,
    resolve_target,
    run_caller,
    tool_slot,
)

ADAM = Principal(id=uuid4(), name="adam", role="member", is_admin=False)
EVE = Principal(id=uuid4(), name="eve", role="member", is_admin=False)
# adam's service account, and a schedule adam owns: each acts for adam.
ADAM_SA = replace(ADAM, via="sa:ci-nightly")
ADAM_SCHEDULED = replace(ADAM, via="__scheduler__")
# bob did not apply order-holds.
BOB = Principal(id=uuid4(), name="bob", role="member", is_admin=False)

AGENT = Agent(
    id="order-holds",
    dependencies={
        "ibmi_tool_profiles": {"release_hold": "release", "list_holds": "inspect"},
        "ibmi_default_profile": "inspect",
        # Stamped by agno's load (app._agent_load).
        SURFACE_KEY: "s1",
        AUTHOR_KEY: "adam",
        MANIFEST_KEY: True,
    },
)


TWO_SLOTS = Agent(
    id="order-holds",
    dependencies={
        "ibmi_profiles": [{"name": "inspect"}, {"name": "release"}],
        "ibmi_tool_profiles": {"release_hold": "release"},
        MANIFEST_KEY: True,
    },
)


@pytest.mark.parametrize(
    ("agent", "tool", "slot"),
    [
        (AGENT, "release_hold", "release"),
        (AGENT, "list_holds", "inspect"),
        (AGENT, None, "inspect"),  # built-in tools use the default profile
        (AGENT, "not_declared", "inspect"),
        (SimpleNamespace(id="a", dependencies=None), "x", "default"),
        (
            SimpleNamespace(id="a", dependencies={"ibmi_default_profile": ""}),
            None,
            "default",
        ),
        (SimpleNamespace(id="a"), None, "default"),
        # Declared profiles and no default: the built-in tools have no slot.
        (TWO_SLOTS, None, None),
        (TWO_SLOTS, "release_hold", "release"),
        (TWO_SLOTS, "unmapped", None),
    ],
)
def test_tool_slot(agent: Any, tool: str | None, slot: str | None) -> None:
    assert tool_slot(agent, tool) == slot


class _Bindings:
    def __init__(self, bound: dict[tuple[str, str], Binding]) -> None:
        self.bound = bound

    def binding(self, agent_id: str, slot: str) -> Binding | None:
        return self.bound.get((agent_id, slot))

    def slots(self, agent_id: str) -> list[Slot]:
        return [Slot("inspect", None, {}), Slot("release", None, {})]


class _Connections:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID, str | None, str | None]] = []
        self.defaults: dict[str, UUID] = {}
        self.asked: list[str] = []
        # connection id → its disabled owner
        self.disabled: dict[UUID, str] = {}
        self.actors: list[Principal | None] = []

    def default(self, owner: Principal) -> Any:
        self.asked.append(owner.name)
        connection_id = self.defaults.get(owner.name)
        return None if connection_id is None else SimpleNamespace(id=connection_id)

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
def _as(principal: Principal) -> Iterator[None]:
    """Run inside a request the auth middleware resolved to ``principal``."""
    token = current_principal.set(principal)
    try:
        yield
    finally:
        current_principal.reset(token)


@pytest.fixture
def wired(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[UUID, _Connections, _Engine]]:
    """The runtime's services as fakes, inside a request adam makes (a test
    names another caller with ``_as``)."""
    release = uuid4()
    connections = _Connections()
    engine = _Engine()
    bindings = _Bindings({("order-holds", "release"): Binding(release, "s1")})
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: bindings)
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [])
    monkeypatch.setattr(resolve_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(resolve_mod, "get_engine", lambda: engine)
    monkeypatch.setattr(resolve_mod, "_last_touched", {})
    with _as(ADAM):
        yield release, connections, engine


def test_resolves_the_connection_bound_to_the_tools_slot(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    release, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    resolved = resolve_target(AGENT, "release_hold", run_id="run-1", user_id="adam")
    assert resolved.target.connection_id == release
    assert resolved.via == "binding"
    assert connections.calls == [(release, "order-holds", "run-1")]
    assert connections.asked == []  # a binding wins; no default is looked up


def test_an_unbound_slot_runs_on_the_authors_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    _, connections, _ = wired
    mine = connections.defaults["adam"] = uuid4()
    resolved = resolve_target(AGENT, "list_holds", run_id="run-1", user_id="adam")
    assert (resolved.target.connection_id, resolved.via) == (mine, "default")
    assert connections.calls == [(mine, "order-holds", "run-1")]


@pytest.mark.parametrize(
    ("applied", "access", "suffix"),
    [("read_only", "read call", ":ro"), ("read_write", "all", "")],
)
def test_a_code_component_runs_on_ibmi_agents_system_source(
    wired: tuple[UUID, _Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    applied: str,
    access: str,
    suffix: str,
) -> None:
    """The built-in team's leader and members run on the connection of
    source system of the applied ibmi-agent, whoever calls, capped by the
    access that source was applied with."""
    import sources.service as sources_mod

    _, connections, _ = wired
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: False)
    system = uuid4()
    monkeypatch.setattr(
        sources_mod,
        "builtin_connection",
        lambda: SimpleNamespace(connection_id=system, access=applied),
    )
    monkeypatch.setattr(connections, "target", _all_target)
    connections.defaults["eve"] = uuid4()
    for component in ("ibmi-team", "ibm-i-agent"):
        with _as(EVE):
            resolved = resolve_target(
                SimpleNamespace(id=component, dependencies=None), None, user_id="eve"
            )
        assert (resolved.target.connection_id, resolved.via) == (system, "agent")
        assert resolved.target.access == access
        assert resolved.target.pool_key == f"conn:{system}:v1{suffix}"
    assert connections.asked == []  # nobody's default connection


def test_a_code_component_without_an_applied_ibmi_agent_is_refused(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sources.service as sources_mod

    _, connections, _ = wired
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: False)

    def missing() -> Any:
        raise ConnectionRequired()

    monkeypatch.setattr(sources_mod, "builtin_connection", missing)
    with pytest.raises(ConnectionRequired, match="--catalog ibmi-agent"):
        resolve_target(SimpleNamespace(id="ibmi-team"), None, user_id="adam")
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


def test_a_stale_binding_falls_back_to_the_authors_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """The binding covers another surface: not in force, so the default runs."""
    _, connections, _ = wired
    mine = connections.defaults["adam"] = uuid4()
    newer = Agent(
        id="order-holds", dependencies={**AGENT.dependencies, SURFACE_KEY: "s2"}
    )
    resolved = resolve_target(newer, "release_hold", user_id="adam")
    assert (resolved.target.connection_id, resolved.via) == (mine, "default")


def test_dropping_the_profiles_never_moves_tools_onto_the_default_binding(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F17: an admin bound the ``default`` slot while it ran ``order_status``
    alone; with the declarations dropped, the built-in tools would fall to
    that slot. The binding is stale for the new definition."""
    from runtime.agents import definition_surface

    _, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    declared = {
        "ibmi_profiles": [{"name": "default"}, {"name": "other"}],
        "ibmi_tool_profiles": {"order_status": "default"},
    }
    tools = [{"name": "validate_and_run_sql", "toolkit": "ibmi"}]
    admins = uuid4()
    bound = definition_surface({"tools": tools, "dependencies": declared})
    bindings = _Bindings({("order-holds", "default"): Binding(admins, bound)})
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: bindings)
    dropped = {"ibmi_tool_profiles": declared["ibmi_tool_profiles"]}
    loaded = Agent(
        id="order-holds",
        dependencies={
            **dropped,
            SURFACE_KEY: definition_surface({"tools": tools, "dependencies": dropped}),
            MANIFEST_KEY: True,
        },
    )

    with pytest.raises(UnboundProfile, match="bound to another definition"):
        resolve_target(loaded, None, user_id="adam")
    assert connections.calls == []


def test_someone_elses_agent_never_runs_on_your_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    _, connections, _ = wired
    connections.defaults["eve"] = uuid4()
    with _as(EVE), pytest.raises(UnboundProfile) as info:
        resolve_target(AGENT, "list_holds", user_id="eve")
    assert str(info.value) == (
        "order-holds: profile 'inspect' is not bound. Your default connection "
        "runs only the agents you applied and those shipped with the instance. "
        "Run: ixora agents bind order-holds inspect=<connection> (a binding "
        "applies to every user of this instance)"
    )
    assert connections.calls == []


@pytest.mark.parametrize(
    "studio",
    [
        SimpleNamespace(id="studio", dependencies={SURFACE_KEY: "s1"}),
        Agent(id="studio", dependencies={SURFACE_KEY: "s1", AUTHOR_KEY: "adam"}),
    ],
)
def test_a_component_no_manifest_defines_has_no_connection(
    wired: tuple[UUID, _Connections, _Engine], studio: Any
) -> None:
    """A Studio agent (or an object agno did not load) is refused, whatever
    its dependencies claim: only the load stamps a manifest agent."""
    _, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    with pytest.raises(AgentNeedsConversion, match="without a sources: block"):
        resolve_target(studio, None, user_id="adam")
    assert connections.asked == [] and connections.calls == []


def test_a_stored_team_cannot_claim_a_manifest(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """A team leader's tools run with the team as the caller. Its config
    dependencies are whatever its writer set: claiming adam as author, a
    bound surface and the manifest stamp runs on no connection."""
    _, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    team = Team.from_dict(
        {"name": "t", "members": [], "dependencies": dict(AGENT.dependencies)}
    )
    team.id = "order-holds"
    for tool in ("list_holds", "release_hold"):
        with pytest.raises(AgentNeedsConversion):
            resolve_target(team, tool, user_id="adam")
    assert connections.calls == []


def test_an_unbound_slot_names_both_fixes_when_you_have_no_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    with pytest.raises(UnboundProfile) as info:
        resolve_target(AGENT, "list_holds", user_id="adam")
    assert (info.value.agent_id, info.value.slot) == ("order-holds", "inspect")
    assert str(info.value) == (
        "order-holds: profile 'inspect' is not bound. "
        "Run: ixora agents bind order-holds inspect=<connection> (a binding "
        "applies to every user of this instance) or set your default: "
        "ixora connections default <name>"
    )
    assert wired[1].calls == []


def test_scheduled_runs_never_use_a_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """The schedule's owner is the run's user_id; the loopback is the caller."""
    _, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    with _as(SCHEDULER_PRINCIPAL), pytest.raises(UnboundProfile) as info:
        resolve_target(AGENT, "list_holds", user_id="adam")
    assert str(info.value) == (
        "order-holds: profile 'inspect' is not bound. Scheduled runs use "
        "bindings only. Run: ixora agents bind order-holds inspect=<connection>"
    )
    assert connections.asked == [] and connections.calls == []


def test_a_scheduled_run_of_an_owned_schedule_never_uses_a_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """The caller is the schedule's owner, acting through the scheduler."""
    _, connections, _ = wired
    connections.defaults["adam"] = uuid4()
    with _as(ADAM_SCHEDULED), pytest.raises(UnboundProfile, match="Scheduled runs"):
        resolve_target(AGENT, "list_holds", user_id="adam")
    assert connections.asked == [] and connections.calls == []


def test_a_service_account_runs_on_its_owners_default(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """agno stamps the run with ``sa:<name>``; the account acts for adam, so
    adam's default runs the agent adam applied."""
    _, connections, _ = wired
    mine = connections.defaults["adam"] = uuid4()
    with _as(ADAM_SA):
        resolved = resolve_target(AGENT, "list_holds", user_id="sa:ci-nightly")
    assert (resolved.target.connection_id, resolved.via) == (mine, "default")
    assert connections.asked == ["adam"]


def test_a_binding_on_a_disabled_owners_connection_refuses(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    release, connections, _ = wired
    connections.disabled[release] = "bob"
    connections.defaults["adam"] = uuid4()
    with pytest.raises(ConnectionOwnerDisabled) as info:
        resolve_target(AGENT, "release_hold", user_id="adam")
    # Surfaced like an unbound slot; the default does not step in.
    assert isinstance(info.value, UnboundProfile)
    assert (info.value.agent_id, info.value.slot, info.value.owner) == (
        "order-holds",
        "release",
        "bob",
    )
    assert str(info.value) == (
        "order-holds: profile 'release' is bound to bob's connection prod-ro, "
        "and bob is disabled (connection_owner_disabled). Rebind it: "
        "ixora agents bind order-holds release=<connection>"
    )
    assert connections.calls == []


def test_the_caller_is_the_requests_principal_when_the_run_names_it() -> None:
    with _as(ADAM):
        assert run_caller("adam") is ADAM
        assert run_caller("eve") is None  # names someone else: no default is lent
        assert run_caller(None) is None
    assert run_caller("eve") is None  # no request principal: a WebSocket run
    with _as(SCHEDULER_PRINCIPAL):
        assert run_caller("adam") is None
    with _as(ADAM_SCHEDULED):
        assert run_caller("adam") is None


def test_a_service_accounts_run_is_its_owners() -> None:
    """``sa:<name>`` names the request's caller through ``via``; outside that
    request it names no one."""
    with _as(ADAM_SA):
        assert run_caller("sa:ci-nightly") is ADAM_SA
        assert run_caller("adam") is ADAM_SA
        assert run_caller("sa:other") is None
    assert run_caller("sa:ci-nightly") is None


@pytest.mark.parametrize("caller", [None, replace(ADAM, is_admin=True)])
def test_a_run_naming_another_user_never_runs_on_their_default(
    wired: tuple[UUID, _Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    caller: Principal | None,
) -> None:
    """An admin's workflow WebSocket may name any ``user_id``; the caller
    middleware sets no principal there. Neither that nor an admin request
    naming eve lends eve's default to an agent eve applied, though eve
    exists."""
    _, connections, _ = wired
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: EVE)
    connections.defaults["eve"] = uuid4()
    eves = Agent(
        id="eve-agent",
        dependencies={SURFACE_KEY: "s9", AUTHOR_KEY: "eve", MANIFEST_KEY: True},
    )
    token = current_principal.set(caller)
    try:
        with pytest.raises(UnboundProfile):
            resolve_target(eves, None, user_id="eve")
    finally:
        current_principal.reset(token)
    assert connections.asked == [] and connections.calls == []


def test_the_caller_is_always_local_without_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IXORA_AUTH=none: the client controls user_id, so it never picks a caller."""
    monkeypatch.setenv("IXORA_AUTH", "none")
    with _as(LOCAL_PRINCIPAL):
        assert run_caller("eve") == LOCAL_PRINCIPAL
        assert run_caller(None) == LOCAL_PRINCIPAL
    with _as(SCHEDULER_PRINCIPAL):
        assert run_caller("local") is None


@contextmanager
def _queued(authority: Any) -> Iterator[None]:
    """Run outside any request, with ``authority`` in agno's scope: what
    agno's durable queue worker restored from the job, and what every run
    nested in the queued run (a team member, a workflow step) inherits."""
    from agno.run.authorization import authorization_scope

    with authorization_scope(lambda: authority):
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


def test_a_queued_run_is_its_submitters(monkeypatch: pytest.MonkeyPatch) -> None:
    """The durable queue worker runs a background run outside any request:
    its caller is rebuilt from the authority agno saved when it was
    submitted, and only for the run's own user_id."""
    active = {"adam": ADAM}
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: active.get(name))

    with _queued(_saved("adam")):
        # The queued run, and a team member or workflow step it starts with
        # its own run id: both inherit agno's authority.
        assert run_caller("adam") == ADAM
        assert run_caller("eve") is None  # names someone else
        assert acting_principal() == ADAM
    active.clear()  # adam was disabled since
    with _queued(_saved("adam")):
        # Nothing is revealed for a run that acts for no one any more, and
        # nothing is audited to no one.
        with pytest.raises(SubmitterInactive, match="adam, who is no longer active"):
            run_caller("adam")
        with pytest.raises(SubmitterInactive):
            acting_principal()
    with _queued(None):
        assert run_caller("adam") is None


def test_a_queued_slack_run_has_no_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    """agno 3.3 runs an Ixora Assistant Slack turn, and the background runs it
    starts, in the durable queue worker. The authority agno saved names the
    Slack member, who is no ixora principal: the mark on the authority
    (``auth.context.mark_interface``) survives the ticket, so the run has no
    caller and nobody to audit, as in the process that took the message."""
    from agno.os.authz.run_context import restore_authorization

    from auth.context import interface_run, mark_interface

    monkeypatch.setattr(PrincipalService, "get", lambda self, name: None)
    sender = _saved("U0MEMBER")
    token = interface_run.set(None)
    try:
        mark_interface(sender, "slack")
    finally:
        interface_run.reset(token)  # the worker is another task
    # What the worker rebuilds from the ticket.
    restored = restore_authorization(SimpleNamespace(), sender.snapshot())

    with _queued(restored):
        assert run_caller("U0MEMBER") is None
        assert acting_principal() is None
    with _queued(_saved("U0MEMBER")), pytest.raises(SubmitterInactive):
        run_caller("U0MEMBER")  # unmarked: an unknown submitter, as before


def test_a_call_in_a_queued_run_uses_and_audits_its_submitter(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Out of any request (a queued run, or a member a queued team runs), the
    call resolves on the submitter's default, and the password reveal is
    audited to them."""
    _, connections, _ = wired
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: ADAM)
    mine = connections.defaults["adam"] = uuid4()
    token = current_principal.set(None)
    try:
        with _queued(_saved("adam")):
            resolved = resolve_target(
                AGENT, "list_holds", run_id="member-run", user_id="adam"
            )
    finally:
        current_principal.reset(token)
    assert (resolved.target.connection_id, resolved.via) == (mine, "default")
    assert connections.actors == [ADAM]


def test_a_queued_service_account_run_is_its_owners(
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
        assert run_caller("sa:ci-nightly") == ADAM_SA
        assert run_caller("adam") is None
        assert acting_principal() == ADAM_SA


@pytest.mark.parametrize("mode", ["token", "none"])
def test_a_queued_scheduled_or_company_run_has_no_caller(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """A schedule's run, and a Company Task or Routine run, use bindings only
    in the worker too."""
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
            assert run_caller("adam") is None
            assert acting_principal() is None
    if mode == "none":
        # agno saves no authority for a run submitted under IXORA_AUTH=none,
        # a schedule's included: it runs as local.
        with _queued(None):
            assert run_caller("adam") == LOCAL_PRINCIPAL
            assert acting_principal() == LOCAL_PRINCIPAL


@pytest.mark.parametrize("mode", ["token", "none"])
def test_a_background_run_ixora_assistant_started_has_no_caller(
    wired: tuple[UUID, _Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """agno saves the person's own authority for a run Ixora Assistant started
    in the background, and marks the run's metadata: the run, the runs nested
    in it and its continue use bindings only, in the worker and in a request,
    while the password reveal is still audited to the person."""
    from agno.db.schemas.scheduler import REQUESTED_FROM_METADATA_KEY

    bound, connections, _ = wired
    monkeypatch.setenv("IXORA_AUTH", mode)
    monkeypatch.setattr(PrincipalService, "get", lambda self, name: ADAM)
    connections.defaults["adam"] = connections.defaults["local"] = uuid4()
    asked = {REQUESTED_FROM_METADATA_KEY: {"session_id": "chat", "run_id": "turn"}}
    person = LOCAL_PRINCIPAL if mode == "none" else ADAM

    token = current_principal.set(None)
    try:
        with _queued(_saved("adam")):
            assert run_caller("adam", {}) == person  # their own background run
            assert run_caller("adam", asked) is None
            # A component's metadata that overwrites the value keeps the mark.
            assert run_caller("adam", {REQUESTED_FROM_METADATA_KEY: None}) is None
            assert acting_principal() == person
            # list_holds has no binding: the default is not lent.
            with pytest.raises(UnboundProfile, match="use bindings only"):
                resolve_target(AGENT, "list_holds", user_id="adam", metadata=asked)
            resolved = resolve_target(
                AGENT, "release_hold", user_id="adam", metadata=asked
            )
    finally:
        current_principal.reset(token)
    assert (resolved.target.connection_id, resolved.via) == (bound, "binding")
    # The person continues the paused run themselves: still bindings only.
    with _as(person):
        assert run_caller(person.name, {}) == person
        assert run_caller(person.name, asked) is None


def test_a_binding_covers_only_the_surface_it_was_bound_to(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """Another version, or an agent without a surface stamp, runs on no
    binding."""
    other = Agent(
        id="order-holds", dependencies={**AGENT.dependencies, SURFACE_KEY: "s2"}
    )
    unstamped = Agent(
        id="order-holds",
        dependencies={"ibmi_default_profile": "release", MANIFEST_KEY: True},
    )
    for agent in (other, unstamped):
        with pytest.raises(UnboundProfile, match="bound to another definition"):
            resolve_target(agent, "release_hold")
    assert wired[1].calls == []
    assert wired[1].asked == []  # no user_id: no caller, so no default


def test_a_stored_component_shadowing_a_code_id_is_refused(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolve_mod, "code_components", lambda agent_id: [object()])
    monkeypatch.setattr(resolve_mod, "stored_component_exists", lambda agent_id: True)
    with pytest.raises(ShadowedAgent, match="code-defined agent"):
        resolve_target(AGENT, "release_hold")
    assert wired[1].calls == []


def test_last_used_is_touched_at_most_once_per_interval(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, engine = wired
    clock = iter([1000.0, 1100.0, 1000.0 + resolve_mod.TOUCH_INTERVAL_SECONDS])
    monkeypatch.setattr(resolve_mod.time, "monotonic", lambda: next(clock))

    for _ in range(3):
        resolve_target(AGENT, "release_hold")

    assert len(engine.statements) == 2
    # Use is not an edit: the statement keeps updated_at as it is.
    compiled = str(engine.statements[0].compile())
    assert "last_used_at=now()" in compiled
    assert "updated_at=ixora.connections.updated_at" in compiled


def test_a_tool_without_a_slot_is_refused_before_any_lookup(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    with pytest.raises(NoProfile) as info:
        resolve_target(TWO_SLOTS, None)
    assert "built-in IBM i tools are not available" in str(info.value)
    assert "Set tools.profile in its manifest" in str(info.value)
    assert wired[1].calls == []


# ---------------------------------------------------------------------------
# Override: a binding that lets each person run on their own default
# ---------------------------------------------------------------------------


@pytest.fixture
def overridable(
    wired: tuple[UUID, _Connections, _Engine], monkeypatch: pytest.MonkeyPatch
) -> tuple[UUID, _Connections]:
    """order-holds' ``release`` slot is bound, allowing override."""
    release, connections, _ = wired
    bindings = _Bindings(
        {("order-holds", "release"): Binding(release, "s1", allow_override=True)}
    )
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: bindings)
    return release, connections


def test_override_runs_a_person_on_their_own_default(
    overridable: tuple[UUID, _Connections],
) -> None:
    _, connections = overridable
    bobs = connections.defaults["bob"] = uuid4()
    with _as(BOB):
        resolved = resolve_target(AGENT, "release_hold", run_id="run-1", user_id="bob")
    assert (resolved.target.connection_id, resolved.via) == (bobs, "default")
    assert connections.calls == [(bobs, "order-holds", "run-1")]


def test_override_without_a_default_runs_on_the_binding(
    overridable: tuple[UUID, _Connections],
) -> None:
    release, connections = overridable
    with _as(BOB):
        resolved = resolve_target(AGENT, "release_hold", user_id="bob")
    assert (resolved.target.connection_id, resolved.via) == (release, "binding")
    assert connections.asked == ["bob"]


@pytest.mark.parametrize(
    ("caller", "user_id"),
    [
        (replace(BOB, via="__scheduler__"), "bob"),  # bob's schedule
        (SCHEDULER_PRINCIPAL, "bob"),  # an unowned schedule
        (replace(BOB, via="sa:bob-ci"), "sa:bob-ci"),  # bob's service account
    ],
)
def test_schedules_and_service_accounts_always_use_the_binding(
    overridable: tuple[UUID, _Connections], caller: Principal, user_id: str
) -> None:
    release, connections = overridable
    connections.defaults["bob"] = uuid4()
    with _as(caller):
        resolved = resolve_target(AGENT, "release_hold", user_id=user_id)
    assert (resolved.target.connection_id, resolved.via) == (release, "binding")
    assert connections.asked == []


def test_a_personal_toolkit_keeps_every_caller_on_the_binding(
    overridable: tuple[UUID, _Connections],
) -> None:
    """The running config's toolkits decide: a personal one would carry
    bob's IBM i data to a host only its owner approved; an instance one does
    not stop the override."""
    release, connections = overridable
    bobs = connections.defaults["bob"] = uuid4()

    def using(scope: str) -> Agent:
        toolkit = {"id": "t1", "name": "github", "scope": scope, "owner": "adam"}
        return Agent(
            id="order-holds",
            dependencies={**AGENT.dependencies, "toolkits": [toolkit]},
        )

    with _as(BOB):
        personal = resolve_target(using("personal"), "release_hold", user_id="bob")
        instance = resolve_target(using("instance"), "release_hold", user_id="bob")
    assert (personal.target.connection_id, personal.via) == (release, "binding")
    assert (instance.target.connection_id, instance.via) == (bobs, "default")


def test_a_lapsed_binding_takes_its_override_with_it(
    overridable: tuple[UUID, _Connections],
) -> None:
    """Another surface runs: the slot is unbound, and bob's default never
    fills it (bob did not apply the agent)."""
    _, connections = overridable
    connections.defaults["bob"] = uuid4()
    newer = Agent(
        id="order-holds", dependencies={**AGENT.dependencies, SURFACE_KEY: "s2"}
    )
    with _as(BOB), pytest.raises(UnboundProfile, match="bound to another definition"):
        resolve_target(newer, "release_hold", user_id="bob")
    assert connections.calls == []


def test_a_members_company_run_uses_the_agents_bindings(
    wired: tuple[UUID, _Connections, _Engine],
) -> None:
    """A member's Company Routine or Task run runs on the agent's binding,
    whoever owns the bound connection (here not adam); an unbound slot is
    still refused as unbound."""
    from agno.company.execution import _ExecutorAuthorization
    from agno.company.routines import _RoutineAuthorization

    release, _, _ = wired
    token = current_principal.set(None)
    try:
        for authority in (
            _RoutineAuthorization(_saved("adam"), routine_id="r1", goal_id="p1"),
            _ExecutorAuthorization(_saved("adam"), task_id="t1"),
        ):
            with _queued(authority):
                resolved = resolve_target(AGENT, "release_hold", user_id="adam")
                assert (resolved.target.connection_id, resolved.via) == (
                    release,
                    "binding",
                )
                with pytest.raises(UnboundProfile):
                    resolve_target(AGENT, "list_holds", user_id="adam")
    finally:
        current_principal.reset(token)


@pytest.mark.parametrize(
    ("applied", "jdbc", "access", "suffix"),
    [
        ("read_only", "all", "read call", ":ro"),
        ("read_only", "read call", "read call", ""),
        ("read_write", "all", "all", ""),
    ],
)
def test_a_read_only_ibmi_source_caps_an_all_connection(
    wired: tuple[UUID, _Connections, _Engine],
    monkeypatch: pytest.MonkeyPatch,
    applied: str,
    jdbc: str,
    access: str,
    suffix: str,
) -> None:
    """A named ibmi source applied with ``access: read_only`` runs a
    connection whose JDBC access is ``all`` at ``read call``, on its own
    pool; a call's access is the narrower of the two."""
    from pydantic import SecretStr

    from connections.service import ConnectionTarget
    from mapepire.connection import DaemonServer

    release, connections, _ = wired

    def target(connection_id: UUID, **_: Any) -> ConnectionTarget:
        return ConnectionTarget(
            connection_id=connection_id,
            name="prod",
            user="AGENTSVC",
            system_name=None,
            server=DaemonServer(host="h", user="AGENTSVC", password=SecretStr("x")),
            jdbc_options={"access": jdbc, "naming": "system"},
            access=jdbc,  # type: ignore[arg-type]
            pool_key=f"conn:{connection_id}:v1",
            owner="adam",
        )

    monkeypatch.setattr(connections, "target", target)
    agent = Agent(
        id="order-holds",
        dependencies={
            **(AGENT.dependencies or {}),
            "sources": {"release": {"type": "ibmi", "access": applied}},
        },
    )
    resolved = resolve_target(agent, "release_hold", user_id="adam")
    assert resolved.target.access == access
    assert resolved.target.jdbc_options == {"access": access, "naming": "system"}
    assert resolved.target.pool_key == f"conn:{release}:v1{suffix}"
