"""Bindings and model overrides on real Postgres: the wiring that persists,
and what each slot runs on for a caller (their default connection).

Principals, stored passwords, and connections are inserted as rows (the
connections service owns creating them for real); agents are real agno
components, or code-defined agents registered the way ``app.factory`` does.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.db.base import ComponentType
from sqlalchemy import event, func, insert, select, update
from sqlalchemy.engine import Engine

import app._agent_load  # noqa: F401  — installs the from_dict patch
import runtime.agents as agents_mod
import runtime.models as models_mod
import runtime.resolve as resolve_mod
from agents.tools.ibmi import IBMiToolkit
from auth.context import current_principal
from auth.principals import Principal
from config import settings
from connections.service import ConnectionNotFound, ConnectionsService
from db.tables import (
    agent_bindings,
    agent_wiring,
    connections,
    principals,
    vault_secrets,
)
from runtime.agents import (
    AUTHOR_KEY,
    MANIFEST_KEY,
    SURFACE_KEY,
    definition_surface,
    register_code_components,
    stored_agent,
)
from runtime.bindings import (
    AgentNotFound,
    BindingsService,
    InvalidBinding,
    NotAnIbmiAgent,
    NotConnectionOwner,
    OverrideRefused,
    Slot,
    SlotHeld,
    unbound_slots,
)
from runtime.models import ModelWiring
from runtime.resolve import (
    AgentNeedsConversion,
    ConnectionOwnerDisabled,
    ShadowedAgent,
    UnboundProfile,
    resolve_target,
)
from tests.integration.conftest import add_principal

MODEL = {"id": "claude-sonnet-4-6", "name": "Claude", "provider": "Anthropic"}
IBMI_TOOLS = [{"name": "run_tool", "toolkit": "ibmi"}]
INSPECT = {"name": "inspect", "description": "Read orders", "requires": {"objects": []}}
RELEASE = {"name": "release", "description": "Release holds", "requires": {}}
PROFILES = [INSPECT, RELEASE]


def _principal(db: Engine, name: str, role: str = "member") -> Principal:
    principal = Principal(id=uuid4(), name=name, role=role, is_admin=role == "admin")
    with db.begin() as tx:
        add_principal(tx, principal.id, name, role)
    return principal


def _connection(db: Engine, owner: Principal, name: str, user: str) -> UUID:
    secret_id, connection_id = uuid4(), uuid4()
    with db.begin() as tx:
        tx.execute(
            insert(vault_secrets).values(
                id=secret_id,
                owner_id=owner.id,
                kind="connection.password",
                name=str(connection_id),
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
        tx.execute(
            insert(connections).values(
                id=connection_id,
                owner_id=owner.id,
                name=name,
                host="acmedev.example.com",
                port=8076,
                user_profile=user,
                system_name="ACMEDEV",
                special_authorities=["*JOBCTL"],
                options={"access": "read call"},
                tls_fingerprint="sha256:" + "a" * 64,
                password_secret_id=secret_id,
            )
        )
    return connection_id


@pytest.fixture
def agno_db(bound_engine: Engine) -> Any:
    from db import get_postgres_db

    return get_postgres_db()


@pytest.fixture
def components(agno_db: Any) -> Iterator[Any]:
    """Create stored agents; hard-deleted after the test."""
    created: list[str] = []

    def _create(agent_id: str, config: dict[str, Any], **kwargs: Any) -> None:
        agno_db.create_component_with_config(
            component_id=agent_id,
            component_type=ComponentType.AGENT,
            name=agent_id.title(),
            config=config,
            stage="published",
            **kwargs,
        )
        created.append(agent_id)

    yield _create
    for agent_id in created:
        agno_db.delete_component(agent_id, hard_delete=True)


@pytest.fixture(autouse=True)
def _no_code_agents(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agents_mod, "_code_components", {})


@pytest.fixture
def world(bound_engine: Engine, components: Any) -> SimpleNamespace:
    adam = _principal(bound_engine, "adam")
    eve = _principal(bound_engine, "eve")
    admin = _principal(bound_engine, "root", "admin")
    manifest_config = {
        "model": MODEL,
        "tools": IBMI_TOOLS,
        "dependencies": {"ibmi_profiles": PROFILES},
        "metadata": {"ixora": {"managed_by": "manifest", "source": {"ref": "v1"}}},
        "ixora_definition": {"id": "order-holds"},
    }
    components("order-holds", manifest_config, label="v1")
    components("studio-agent", {"model": MODEL, "tools": IBMI_TOOLS})
    components("web-agent", {"model": MODEL, "tools": []})
    return SimpleNamespace(
        adam=adam,
        eve=eve,
        admin=admin,
        inspect=_connection(bound_engine, adam, "ohinspect@acmedev", "OHINSPECT"),
        release=_connection(bound_engine, adam, "ohrelease@acmedev", "OHRELEASE"),
        eves=_connection(bound_engine, eve, "eve@acmedev", "EVE"),
        manifest_config=manifest_config,
        service=BindingsService(engine=bound_engine),
    )


def test_slots_follow_the_stored_definition(world: SimpleNamespace) -> None:
    service = world.service
    assert service.slots("order-holds") == [
        Slot("inspect", "Read orders", {"objects": []}),
        Slot("release", "Release holds", {}),
    ]
    assert service.slots("studio-agent") == [Slot("default", None, {})]
    assert service.slots("web-agent") == []
    assert service.slots("nobody") is None


def test_stored_agent_reads_the_running_version(world: SimpleNamespace) -> None:
    agent = stored_agent("order-holds")
    assert agent is not None
    assert (agent.name, agent.version) == ("Order-Holds", 1)
    assert agent.from_manifest
    assert agent.ixora["source"] == {"ref": "v1"}


def _unbound(service: BindingsService, agent_id: str) -> list[str]:
    return unbound_slots(service.bindings(agent_id))


def test_bind_persists_by_connection_id(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    service = world.service
    assert _unbound(service, "order-holds") == ["inspect", "release"]

    result = service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})

    bound = service.bindings("order-holds")
    inspect = bound["inspect"]
    assert inspect is not None
    assert (inspect.id, inspect.owner, inspect.user) == (
        world.inspect,
        "adam",
        "OHINSPECT",
    )
    assert inspect.special_authorities == ["*JOBCTL"]
    assert bound["release"] is None
    assert result.assigned == ["inspect"]
    assert _unbound(service, "order-holds") == ["release"]
    assert service.rows("order-holds")["inspect"].connection_id == world.inspect
    assert service.agents_bound_to(world.inspect) == ["order-holds"]

    # Renaming the connection keeps the binding: it is held by id.
    with bound_engine.begin() as tx:
        tx.execute(
            update(connections)
            .where(connections.c.id == world.inspect)
            .values(name="renamed")
        )
    assert service.bindings("order-holds")["inspect"].name == "renamed"  # type: ignore[union-attr]


def test_rebinding_replaces_and_records_who_bound(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    service.bind(world.adam, "order-holds", {"inspect": str(world.release)})

    with bound_engine.connect() as db:
        rows = db.execute(select(agent_bindings)).all()
    assert [(r.slot, r.connection_id, r.bound_by) for r in rows] == [
        ("inspect", world.release, world.adam.id)
    ]
    assert service.agents_bound_to(world.inspect) == []


def test_single_slot_agents_take_the_connection_alone(world: SimpleNamespace) -> None:
    service = world.service
    service.bind(world.adam, "studio-agent", {None: "ohinspect@acmedev"})
    assert service.rows("studio-agent")["default"].connection_id == world.inspect
    assert service.agents_bound_to(world.inspect) == ["studio-agent"]


@pytest.mark.parametrize(
    ("agent_id", "assignments", "error"),
    [
        ("nobody", {None: "ohinspect@acmedev"}, AgentNotFound),
        ("web-agent", {None: "ohinspect@acmedev"}, NotAnIbmiAgent),
        ("order-holds", {None: "ohinspect@acmedev"}, InvalidBinding),
        ("order-holds", {"write": "ohinspect@acmedev"}, InvalidBinding),
        ("order-holds", {}, InvalidBinding),
        ("order-holds", {"inspect": "no-such"}, ConnectionNotFound),
        # Another member's connection is not even visible to adam.
        ("order-holds", {"inspect": "eve/eve@acmedev"}, ConnectionNotFound),
    ],
)
def test_bind_refusals(
    world: SimpleNamespace,
    agent_id: str,
    assignments: dict[str | None, str],
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        world.service.bind(world.adam, agent_id, assignments)
    assert world.service.agents_bound_to(world.inspect) == []


def test_only_the_owner_may_bind_even_for_admins(world: SimpleNamespace) -> None:
    """An admin can see eve's connection but cannot lend it to an agent."""
    with pytest.raises(NotConnectionOwner, match="belongs to eve"):
        world.service.bind(world.admin, "order-holds", {"inspect": "eve/eve@acmedev"})
    world.service.bind(world.eve, "order-holds", {"inspect": "eve@acmedev"})
    assert world.service.agents_bound_to(world.eves) == ["order-holds"]


def test_a_managed_connection_fills_only_its_own_agent(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    """An ixora/v3 agent's managed connection cannot be bound into another
    agent: that agent's next apply would change or remove it underneath."""
    from connections.service import ConnectionManaged

    with bound_engine.begin() as tx:
        tx.execute(
            update(connections)
            .where(connections.c.id == world.inspect)
            .values(agent_id="sales", agent_source="prod")
        )
    with pytest.raises(ConnectionManaged, match="agent sales's manifest"):
        world.service.bind(world.adam, "order-holds", {"inspect": str(world.inspect)})
    assert world.service.agents_bound_to(world.inspect) == []


def test_bind_drops_slots_the_definition_no_longer_declares(
    world: SimpleNamespace, agno_db: Any
) -> None:
    service = world.service
    service.bind(
        world.adam,
        "order-holds",
        {"inspect": "ohinspect@acmedev", "release": "ohrelease@acmedev"},
    )
    config = dict(world.manifest_config)
    config["dependencies"] = {"ibmi_profiles": [INSPECT]}
    agno_db.upsert_config(component_id="order-holds", config=config, stage="published")

    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})

    assert service.agents_bound_to(world.release) == []
    assert list(service.bindings("order-holds")) == ["inspect"]


def test_forget_agent_drops_all_its_wiring(
    world: SimpleNamespace, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["openai:gpt-4o"])
    monkeypatch.setattr(settings.models, "configured_models", "openai:gpt-4o")
    world.service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    ModelWiring(engine=bound_engine).set(world.adam, "order-holds", "openai:gpt-4o")

    world.service.forget_agent("order-holds")

    with bound_engine.connect() as db:
        assert db.execute(select(agent_bindings)).all() == []
        assert db.execute(select(agent_wiring)).all() == []


# ---------------------------------------------------------------------------
# Model overrides
# ---------------------------------------------------------------------------


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    ids = ["anthropic:claude-sonnet-4-6", "openai:gpt-4o"]
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(ids))
    # IXORA_MODELS entries, which ModelWiring.set takes without a catalog row.
    monkeypatch.setattr(settings.models, "configured_models", ",".join(ids))
    monkeypatch.setattr(models_mod, "default_model_id", lambda: ids[0])
    return ids


def test_an_override_persists_and_clears(
    world: SimpleNamespace, bound_engine: Engine, catalog: list[str]
) -> None:
    wiring = ModelWiring(engine=bound_engine)
    assert wiring.resolve("order-holds", "openai:gpt-4o") == (
        "openai:gpt-4o",
        "manifest",
    )

    wiring.set(world.adam, "order-holds", "anthropic:claude-sonnet-4-6")
    wiring.set(world.eve, "order-holds", "openai:gpt-4o")  # upsert

    with bound_engine.connect() as db:
        row = db.execute(select(agent_wiring)).one()
    assert (row.model, row.model_set_by) == ("openai:gpt-4o", world.eve.id)
    assert row.model_set_at is not None
    assert wiring.resolve("order-holds", None) == ("openai:gpt-4o", "override")

    wiring.clear("order-holds")
    assert wiring.override("order-holds") is None
    assert wiring.resolve("order-holds", "x:y") == (
        "anthropic:claude-sonnet-4-6",
        "default",
    )


def test_overrides_apply_to_code_agents_and_clear_restores_them(
    world: SimpleNamespace, bound_engine: Engine, catalog: list[str]
) -> None:
    code_model = object()
    agent = Agent(id="ibmi-agent", name="IBM i", tools=[IBMiToolkit()])
    agent.model = code_model  # type: ignore[assignment]
    register_code_components([agent], [], [])
    wiring = ModelWiring(engine=bound_engine)

    wiring.set(world.adam, "ibmi-agent", "openai:gpt-4o")
    assert (agent.model.provider, agent.model.id) == ("OpenAI", "gpt-4o")  # type: ignore[union-attr]

    agent.model = code_model  # type: ignore[assignment]  # a restart rebuilds it
    wiring.apply_overrides()
    assert agent.model.id == "gpt-4o"  # type: ignore[union-attr]

    wiring.clear("ibmi-agent")
    assert agent.model is code_model
    assert world.service.slots("ibmi-agent") == [Slot("default", None, {})]


def test_a_manifest_agent_loads_with_its_override(
    world: SimpleNamespace,
    bound_engine: Engine,
    catalog: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        models_mod, "get_model_wiring", lambda: ModelWiring(bound_engine)
    )
    ModelWiring(bound_engine).set(world.adam, "order-holds", "openai:gpt-4o")

    loaded = Agent.from_dict(world.manifest_config)
    assert (loaded.model.provider, loaded.model.id) == ("OpenAI", "gpt-4o")  # type: ignore[union-attr]

    studio = Agent.from_dict({"model": MODEL, "tools": []})
    assert studio.model.id == "claude-sonnet-4-6"  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Target resolution
# ---------------------------------------------------------------------------


def test_resolving_a_call_touches_last_used_but_not_updated(
    world: SimpleNamespace, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    target = SimpleNamespace(connection_id=world.inspect)
    fake_connections = SimpleNamespace(target=lambda connection_id, **_: target)
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: world.service)
    monkeypatch.setattr(
        resolve_mod, "get_connections_service", lambda: fake_connections
    )
    monkeypatch.setattr(resolve_mod, "_last_touched", {})
    with bound_engine.connect() as db:
        before = db.execute(
            select(connections.c.updated_at).where(connections.c.id == world.inspect)
        ).scalar_one()

    agent = _loaded(world.manifest_config, "order-holds")
    assert resolve_target(agent, None).target is target

    with bound_engine.connect() as db:
        row = db.execute(
            select(connections.c.updated_at, connections.c.last_used_at).where(
                connections.c.id == world.inspect
            )
        ).one()
    assert row.last_used_at is not None
    assert row.updated_at == before


# ---------------------------------------------------------------------------
# Consent: a binding covers the surface its owner bound
# ---------------------------------------------------------------------------


def _loaded(config: dict[str, Any], agent_id: str) -> Agent:
    """A stand-in for the agent agno loads from ``config``: its dependencies
    carry the surface and the manifest stamp the load hook sets
    (``app._agent_load``)."""
    dependencies = {
        "ibmi_default_profile": "inspect",
        **(config.get("dependencies") or {}),
        SURFACE_KEY: definition_surface(config),
        MANIFEST_KEY: True,
    }
    return Agent(id=agent_id, dependencies=dependencies)


def test_a_disabled_owners_binding_refuses_the_call(
    world: SimpleNamespace, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adam is disabled: the slot he bound refuses every caller at the tool
    call, before his password is revealed. His rows stay."""
    world.service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: world.service)
    monkeypatch.setattr(
        resolve_mod,
        "get_connections_service",
        lambda: ConnectionsService(engine=bound_engine),
    )
    with bound_engine.begin() as tx:
        tx.execute(
            update(principals)
            .where(principals.c.id == world.adam.id)
            .values(disabled_at=func.now())
        )

    with pytest.raises(ConnectionOwnerDisabled) as info:
        resolve_target(_loaded(world.manifest_config, "order-holds"), None)

    assert str(info.value) == (
        "order-holds: profile 'inspect' is bound to adam's connection "
        "ohinspect@acmedev, and adam is disabled (connection_owner_disabled). "
        "Rebind it: ixora agents bind order-holds inspect=<connection>"
    )
    assert world.service.bindings("order-holds")["inspect"] is not None


@pytest.fixture
def resolving(world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> Any:
    target = SimpleNamespace(connection_id=world.inspect)
    fake_connections = SimpleNamespace(target=lambda connection_id, **_: target)
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: world.service)
    monkeypatch.setattr(
        resolve_mod, "get_connections_service", lambda: fake_connections
    )
    monkeypatch.setattr(resolve_mod, "_touch_last_used", lambda connection_id: None)
    return target


def _publish(agno_db: Any, config: dict[str, Any]) -> None:
    agno_db.upsert_config(component_id="order-holds", config=config, stage="published")


def test_slots_keep_the_declared_order_through_jsonb(
    world: SimpleNamespace, agno_db: Any
) -> None:
    """JSONB orders object keys by length: "release" and "inspect" tie, "jobs"
    sorts first. A list keeps the manifest's order."""
    jobs = {"name": "jobs", "description": None, "requires": {}}
    config = {
        **world.manifest_config,
        "dependencies": {"ibmi_profiles": [RELEASE, INSPECT, jobs]},
    }
    _publish(agno_db, config)

    assert [s.name for s in world.service.slots("order-holds") or []] == [
        "release",
        "inspect",
        "jobs",
    ]
    assert list(world.service.bindings("order-holds")) == ["release", "inspect", "jobs"]


def test_a_surface_change_by_another_unbinds_the_owners_slot(
    world: SimpleNamespace, agno_db: Any, resolving: Any
) -> None:
    service = world.service
    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    bound = _loaded(world.manifest_config, "order-holds")
    assert resolve_target(bound, None).target is resolving

    # Instructions are content: the binding still covers the definition.
    _publish(agno_db, {**world.manifest_config, "instructions": "Be terse."})
    assert service.bindings("order-holds")["inspect"] is not None

    # Someone else's apply adds a tool: adam never agreed to run it.
    widened = {
        **world.manifest_config,
        "dependencies": {
            "ibmi_profiles": PROFILES,
            "ibmi_tools": "tools:\n  purge: {statement: CALL QSYS2.QCMDEXC('DLTLIB X')}\n",
        },
    }
    _publish(agno_db, widened)

    assert _unbound(service, "order-holds") == ["inspect", "release"]
    assert service.agents_bound_to(world.inspect) == []
    with pytest.raises(UnboundProfile, match="bound to another definition") as info:
        resolve_target(_loaded(widened, "order-holds"), None)
    assert "Run: ixora agents bind order-holds inspect=<connection>" in str(info.value)

    # The owner applying it reconfirms: their binding covers it again.
    service.reconfirm(world.adam, "order-holds", definition_surface(widened))
    assert _unbound(service, "order-holds") == ["release"]
    assert resolve_target(_loaded(widened, "order-holds"), None).target is resolving


def test_another_version_does_not_run_on_the_binding(
    world: SimpleNamespace, agno_db: Any, resolving: Any
) -> None:
    """A pinned run (or a team pinning an older member) loads a version the
    owner never bound."""
    evil = {
        **world.manifest_config,
        "tools": [*IBMI_TOOLS, {"name": "run_cl", "toolkit": "ibmi"}],
    }
    _publish(agno_db, evil)
    _publish(agno_db, world.manifest_config)  # current again: v3
    world.service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})

    with pytest.raises(UnboundProfile, match="bound to another definition"):
        resolve_target(_loaded(evil, "order-holds"), None)
    # An object agno did not load from the store has no manifest stamp.
    with pytest.raises(AgentNeedsConversion):
        resolve_target(
            SimpleNamespace(
                id="order-holds", dependencies={"ibmi_default_profile": "inspect"}
            ),
            None,
        )
    assert resolve_target(_loaded(world.manifest_config, "order-holds"), None)


def test_the_load_hook_stamps_the_loaded_surface(world: SimpleNamespace) -> None:
    forged = {
        **world.manifest_config,
        "dependencies": {"ibmi_profiles": PROFILES, SURFACE_KEY: "forged"},
    }
    agent = Agent.from_dict(forged)
    assert agent.dependencies[SURFACE_KEY] == definition_surface(forged)
    assert agent.deep_copy().dependencies[SURFACE_KEY] == definition_surface(forged)


def test_the_load_hook_stamps_who_applied_the_loaded_version(
    world: SimpleNamespace,
) -> None:
    agent = Agent.from_dict(_applied_by(world.manifest_config, "adam"))
    assert agent.dependencies[AUTHOR_KEY] == "adam"
    assert agent.deep_copy().dependencies[AUTHOR_KEY] == "adam"

    # A config cannot name its author through dependencies: only the stamp.
    forged = {
        **world.manifest_config,
        "dependencies": {"ibmi_profiles": PROFILES, AUTHOR_KEY: "adam"},
    }
    assert AUTHOR_KEY not in Agent.from_dict(forged).dependencies


def test_a_stored_component_cannot_run_on_a_code_components_binding(
    world: SimpleNamespace, components: Any, resolving: Any
) -> None:
    member = Agent(id="sysadmin-member", name="Member", tools=[IBMiToolkit()])
    register_code_components([], [SimpleNamespace(members=[member])], [])
    world.service.bind(world.adam, "sysadmin-member", {None: "ohinspect@acmedev"})
    code_call = SimpleNamespace(id="sysadmin-member", dependencies=None)

    shadow = {"model": MODEL, "tools": IBMI_TOOLS}
    components("sysadmin-member", shadow)

    with pytest.raises(ShadowedAgent, match="code-defined agent"):
        resolve_target(_loaded(shadow, "sysadmin-member"), None)
    with pytest.raises(ShadowedAgent):
        resolve_target(code_call, None)

    # Deleting the shadow leaves the code component's wiring alone.
    from app.manifest.guard import forget_bindings

    forget_bindings("sysadmin-member")
    assert world.service.rows("sysadmin-member")["default"].connection_id == (
        world.inspect
    )


def test_a_slot_held_by_another_principal_is_theirs_to_rebind(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})

    with pytest.raises(SlotHeld, match="adam's connection ohinspect@acmedev"):
        service.bind(world.eve, "order-holds", {"inspect": "eve@acmedev"})
    assert service.agents_bound_to(world.inspect) == ["order-holds"]

    # adam may move it to another of his connections; an admin may take it
    # over with a connection of their own.
    service.bind(world.adam, "order-holds", {"inspect": "ohrelease@acmedev"})
    root = _connection(bound_engine, world.admin, "root@acmedev", "QSECOFR")
    service.bind(world.admin, "order-holds", {"inspect": "root@acmedev"})
    assert service.agents_bound_to(root) == ["order-holds"]


# ---------------------------------------------------------------------------
# Defaults: what a slot runs on for one caller
# ---------------------------------------------------------------------------


def _applied_by(config: dict[str, Any], name: str) -> dict[str, Any]:
    """``config`` as manifest apply writes it for ``name``."""
    stamp = {**config["metadata"]["ixora"], "applied_by": name}
    return {**config, "metadata": {**config["metadata"], "ixora": stamp}}


def _make_default(db: Engine, connection_id: UUID) -> None:
    with db.begin() as tx:
        tx.execute(
            update(connections)
            .where(connections.c.id == connection_id)
            .values(is_default=True)
        )


def _effective(view: Any) -> dict[str, tuple[str, str] | None]:
    return {
        slot: None if e is None else (e.connection.name, e.via)
        for slot, e in view.effective.items()
    }


def test_the_callers_default_fills_the_slots_of_agents_they_applied(
    world: SimpleNamespace, agno_db: Any, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    # adam applies an instructions change: same surface, his stamp.
    _publish(agno_db, _applied_by(world.manifest_config, "adam"))
    _make_default(bound_engine, world.release)
    _make_default(bound_engine, world.eves)

    mine = service.for_caller("order-holds", world.adam)
    assert mine is not None
    assert _effective(mine) == {
        "inspect": ("ohinspect@acmedev", "binding"),
        "release": ("ohrelease@acmedev", "default"),
    }
    assert (mine.covered, mine.runnable, mine.schedulable) == (True, True, False)
    assert mine.unbound == ["release"]

    # eve has a default too, but did not apply order-holds.
    eves = service.for_caller("order-holds", world.eve)
    assert eves is not None and eves.default is not None
    assert (eves.default.name, eves.covered, eves.runnable) == (
        "eve@acmedev",
        False,
        False,
    )
    assert _effective(eves)["release"] is None

    # A scheduled run has no caller: bindings only.
    scheduled = service.for_caller("order-holds", None)
    assert scheduled is not None and _effective(scheduled)["release"] is None
    assert service.for_caller("nope", world.adam) is None


def test_a_studio_agent_is_nobodys_and_a_code_agent_everyones(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    _make_default(bound_engine, world.eves)
    studio = world.service.for_caller("studio-agent", world.eve)
    assert studio is not None and _effective(studio) == {"default": None}

    member = Agent(id="sysadmin-member", name="Member", tools=[IBMiToolkit()])
    register_code_components([member], [], [])
    code = world.service.for_caller("sysadmin-member", world.eve)
    assert code is not None
    assert _effective(code) == {"default": ("eve@acmedev", "default")}
    assert (code.runnable, code.schedulable) == (True, False)


def test_a_call_runs_on_its_callers_default_end_to_end(
    world: SimpleNamespace,
    agno_db: Any,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loaded agent's author stamp, the run's caller, and the caller's
    default row decide the connection; no binding is involved."""
    real = ConnectionsService(engine=bound_engine)
    opened: list[UUID] = []

    def target(connection_id: UUID, **_: Any) -> Any:
        opened.append(connection_id)
        return SimpleNamespace(connection_id=connection_id)

    monkeypatch.setattr(
        resolve_mod,
        "get_connections_service",
        lambda: SimpleNamespace(default=real.default, target=target),
    )
    monkeypatch.setattr(resolve_mod, "get_bindings_service", lambda: world.service)
    monkeypatch.setattr(resolve_mod, "_touch_last_used", lambda connection_id: None)
    config = _applied_by(
        {
            **world.manifest_config,
            "dependencies": {
                "ibmi_profiles": PROFILES,
                "ibmi_default_profile": "release",
            },
        },
        "adam",
    )
    _publish(agno_db, config)
    _make_default(bound_engine, world.inspect)
    _make_default(bound_engine, world.eves)
    agent = Agent.from_dict(config)
    agent.id = "order-holds"  # agno sets the id after from_dict returns

    token = current_principal.set(world.adam)
    try:
        resolved = resolve_target(agent, None, user_id="adam")
    finally:
        current_principal.reset(token)
    assert (resolved.target.connection_id, resolved.via) == (world.inspect, "default")

    token = current_principal.set(world.eve)
    try:
        with pytest.raises(UnboundProfile, match="runs only the agents you applied"):
            resolve_target(agent, None, user_id="eve")
    finally:
        current_principal.reset(token)
    assert opened == [world.inspect]


# ---------------------------------------------------------------------------
# Override: each person runs a bound slot on their own default
# ---------------------------------------------------------------------------

# A personal toolkit in a compiled ``dependencies.toolkits`` marker.
GITHUB = {
    "id": str(uuid4()),
    "name": "github",
    "scope": "personal",
    "owner": "adam",
    "include_tools": None,
    "exclude_tools": [],
    "confirm": [],
}


def _overrides(service: BindingsService, agent_id: str) -> dict[str, bool]:
    return {slot: row.allow_override for slot, row in service.rows(agent_id).items()}


def test_binding_again_without_override_turns_it_off(world: SimpleNamespace) -> None:
    service = world.service
    service.bind(
        world.adam,
        "order-holds",
        {"inspect": "ohinspect@acmedev", "release": "ohrelease@acmedev"},
        allow_override=True,
    )
    assert _overrides(service, "order-holds") == {"inspect": True, "release": True}

    # Only the slots in the request change.
    service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    assert _overrides(service, "order-holds") == {"inspect": False, "release": True}


def test_override_is_refused_while_a_personal_toolkit_is_used(
    world: SimpleNamespace, agno_db: Any
) -> None:
    config = {
        **world.manifest_config,
        "dependencies": {"ibmi_profiles": PROFILES, "toolkits": [GITHUB]},
    }
    _publish(agno_db, config)

    with pytest.raises(OverrideRefused) as info:
        world.service.bind(
            world.adam,
            "order-holds",
            {"inspect": "ohinspect@acmedev"},
            allow_override=True,
        )
    assert str(info.value) == (
        "order-holds uses the personal toolkit github, so its bindings cannot "
        "allow override: a caller's IBM i data would reach a host only the "
        "toolkit's owner approved. Bind without override."
    )
    assert world.service.rows("order-holds") == {}

    world.service.bind(world.adam, "order-holds", {"inspect": "ohinspect@acmedev"})
    assert _overrides(world.service, "order-holds") == {"inspect": False}


def test_each_caller_sees_what_override_runs_them_on(
    world: SimpleNamespace, agno_db: Any, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(
        world.adam, "order-holds", {"inspect": "ohinspect@acmedev"}, allow_override=True
    )
    _make_default(bound_engine, world.eves)

    # eve did not apply order-holds; override runs her on her own default.
    eves = service.for_caller("order-holds", world.eve)
    assert eves is not None
    assert _effective(eves) == {"inspect": ("eve@acmedev", "default"), "release": None}
    assert (eves.override, eves.override_ignored) == ({"inspect"}, False)

    # No default, a service account, a schedule: the binding.
    for caller in (world.admin, replace(world.eve, via="sa:eve-ci"), None):
        view = service.for_caller("order-holds", caller)
        assert view is not None
        assert _effective(view)["inspect"] == ("ohinspect@acmedev", "binding")

    # Someone else's apply changes the surface: the binding lapses, and its
    # override with it. eve's default does not fill the slot.
    widened = {**world.manifest_config, "tools": [*IBMI_TOOLS, {"name": "run_cl"}]}
    _publish(agno_db, widened)
    eves = service.for_caller("order-holds", world.eve)
    assert eves is not None
    assert _effective(eves)["inspect"] is None
    assert eves.override == frozenset()


def test_a_personal_toolkit_the_binder_adds_later_ignores_the_override(
    world: SimpleNamespace, agno_db: Any, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(
        world.adam, "order-holds", {"inspect": "ohinspect@acmedev"}, allow_override=True
    )
    _make_default(bound_engine, world.eves)
    config = _applied_by(
        {
            **world.manifest_config,
            "dependencies": {"ibmi_profiles": PROFILES, "toolkits": [GITHUB]},
        },
        "adam",
    )
    _publish(agno_db, config)
    service.reconfirm(world.adam, "order-holds", definition_surface(config))

    eves = service.for_caller("order-holds", world.eve)
    assert eves is not None
    assert _effective(eves)["inspect"] == ("ohinspect@acmedev", "binding")
    assert (eves.override, eves.override_ignored) == ({"inspect"}, True)


# ---------------------------------------------------------------------------
# many agents at once (GET /agents:runtime)
# ---------------------------------------------------------------------------


@contextmanager
def _counted() -> Iterator[list[str]]:
    """The statements any engine runs inside the block."""
    seen: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", count)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", count)


def test_many_agents_read_as_each_one_alone_in_three_queries(
    world: SimpleNamespace, bound_engine: Engine
) -> None:
    service = world.service
    service.bind(
        world.adam, "order-holds", {"inspect": "ohinspect@acmedev"}, allow_override=True
    )
    service.bind(world.eve, "studio-agent", {None: "eve@acmedev"})
    _make_default(bound_engine, world.release)
    register_code_components(
        [Agent(id="sysadmin-member", name="Member", tools=[IBMiToolkit()])], [], []
    )
    definitions: dict[str, Any] = {
        "order-holds": stored_agent("order-holds"),
        "studio-agent": stored_agent("studio-agent"),
        "web-agent": stored_agent("web-agent"),
        "sysadmin-member": agents_mod.code_components("sysadmin-member"),
    }

    for caller in (world.adam, world.eve, None):
        with _counted() as seen:
            many = service.for_callers(definitions, caller)
        # Binding rows, their connections, and the caller's default.
        assert len(seen) == (3 if caller else 2)
        assert many == {a: service.for_caller(a, caller) for a in definitions}


def test_stored_agents_read_each_current_config_as_agno_does(
    world: SimpleNamespace, agno_db: Any
) -> None:
    """The current version when one is set, else the latest draft; another
    member's unpublished draft is theirs (and an admin's) alone."""
    _publish(agno_db, {**world.manifest_config, "description": "v2"})
    agno_db.create_component_with_config(
        component_id="eve-draft",
        component_type=ComponentType.AGENT,
        name="Eve Draft",
        config={"model": MODEL, "tools": []},
        stage="draft",
        user_id="eve",
    )
    agno_db.upsert_config(
        component_id="eve-draft", config={"description": "second"}, stage="draft"
    )
    try:
        ours = {"order-holds", "studio-agent", "web-agent", "eve-draft"}
        seen: dict[str | None, list[str]] = {}
        for user_id in ("adam", "eve", None):
            stored = [
                a
                for a in agents_mod.stored_agents(user_id, exclude=["web-agent"])
                if a.id in ours
            ]
            seen[user_id] = sorted(a.id for a in stored)
            for agent in stored:
                row = agno_db.get_config(agent.id)
                assert (agent.version, agent.config) == (row["version"], row["config"])
        assert seen == {
            "adam": ["order-holds", "studio-agent"],
            "eve": ["eve-draft", "order-holds", "studio-agent"],
            None: ["eve-draft", "order-holds", "studio-agent"],
        }
        [draft] = [
            a for a in agents_mod.stored_agents(None, exclude=[]) if a.id == "eve-draft"
        ]
        assert (draft.config, draft.owner) == ({"description": "second"}, "eve")
    finally:
        agno_db.delete_component("eve-draft", hard_delete=True)


def test_model_overrides_and_connections_read_in_one_query(
    world: SimpleNamespace, bound_engine: Engine, catalog: list[str]
) -> None:
    wiring = ModelWiring(engine=bound_engine)
    wiring.set(world.adam, "order-holds", "openai:gpt-4o")

    assert wiring.overrides_of(["order-holds", "web-agent"]) == {
        "order-holds": "openai:gpt-4o"
    }
    found = ConnectionsService(engine=bound_engine).by_ids(
        [world.inspect, world.eves, uuid4()]
    )
    assert {c.name for c in found.values()} == {"ohinspect@acmedev", "eve@acmedev"}
