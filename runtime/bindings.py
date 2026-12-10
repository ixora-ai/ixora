"""Profile-slot bindings: which connection fills each slot of an agent.

The slots of an agent, in the order its definition declares them:

- a stored agent (manifest or Studio): its current config's
  ``dependencies.ibmi_profiles`` (``[{name, description, requires}]``); one
  that declares none but carries the IBM i toolkit has the single implicit
  slot ``default``;
- a code-defined agent or team carrying the IBM i toolkit: one slot
  ``default``;
- anything else: no slots. It is not an IBM i agent, and bind refuses it.

A binding names its connection by id, so renaming the connection keeps it.
Only a connection's owner may bind it — admins included, for their own
connections only (DECISIONS #12) — and a slot another principal's connection
fills is theirs to rebind (or an admin's).

A binding is its owner's consent to run the stored agent's current *surface*
(:func:`runtime.agents.definition_surface`: its tools, statements, toolsets,
and which slot each runs under). It covers later versions with the same
surface, and those its owner applies or rolls back to (:meth:`reconfirm`).
When anyone else changes the surface — an apply, a rollback, a Studio edit —
or a run loads another version, the binding no longer covers the definition
that runs: the slot reads as unbound until its owner binds it again. Code
components have no stored surface; their bindings record none.

A slot no binding fills runs on the *caller's* default connection when the
agent is covered for them (:func:`runtime.agents.covered`): code-defined, or
applied by them. :meth:`BindingsService.for_caller` shows an agent's slots as
one caller would run them. Scheduled runs use bindings only.

A binding may allow *override*: a person who runs the agent uses their own
default connection instead of the binding's, when they have one. Service
accounts and schedules always use the binding, and so does everyone while the
agent's current config uses a personal toolkit (a caller's IBM i data would
reach a host only the toolkit's owner approved), which is why bind refuses
override then. Override is part of the binding: when the binding lapses, so
does the override.

An ixora/v3 agent's slots are its ibmi sources, each filled by the managed
connection its manifest declares: apply binds them (:meth:`BindingsService.
bind_managed`) with the surface it wrote, and :meth:`~BindingsService.bind`
refuses them.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection as DbConnection
from sqlalchemy.engine import Engine

from auth.principals import Principal
from connections.service import (
    ConnectionManaged,
    Connection,
    ConnectionsError,
    ConnectionTarget,
    InvalidConnection,
    get_connections_service,
)
from db.engine import get_engine
from db.tables import agent_bindings, agent_wiring, connections
from runtime.agents import (
    CodeComponent,
    StoredAgent,
    code_components,
    covered,
    personal_toolkits,
    stored_agent,
)
from vault.errors import VaultError

logger = logging.getLogger(__name__)

DEFAULT_SLOT = "default"

# What a slot's connection came from: its binding, or the caller's default.
Via = Literal["binding", "default", "agent"]


class AgentNotFound(LookupError):
    """No code-defined or stored agent has this id (HTTP 404)."""


class NotAnIbmiAgent(ValueError):
    """The agent carries no IBM i tools, so it has no slots to bind (HTTP 400)."""


class InvalidBinding(ValueError):
    """An assignment names no slot the agent declares, or is ambiguous (HTTP 400)."""


class OverrideRefused(ValueError):
    """The agent's current config uses a personal toolkit, so its bindings
    cannot allow override (HTTP 400)."""


class NotConnectionOwner(PermissionError):
    """Only a connection's owner may bind it (HTTP 403)."""


class SlotHeld(PermissionError):
    """Another principal's connection fills the slot (HTTP 409)."""

    def __init__(self, agent_id: str, slot: str, connection: Connection) -> None:
        self.owner = connection.owner
        super().__init__(
            f"{agent_id}: profile '{slot}' is bound to {connection.owner}'s "
            f"connection {connection.name}; only its owner or an admin may bind "
            "it to another connection"
        )


@dataclass(frozen=True)
class Slot:
    name: str
    description: str | None
    requires: dict[str, Any]


@dataclass(frozen=True)
class Binding:
    """A binding row: its connection, the surface its owner consented to
    (``None`` for a code component), and whether it allows override."""

    connection_id: UUID
    surface: str | None
    allow_override: bool = False


@dataclass(frozen=True)
class BindResult:
    """The agent's slots, and the slots this bind assigned."""

    slots: list[Slot]
    assigned: list[str]


@dataclass(frozen=True)
class Effective:
    """The connection a slot runs on for one caller, and why."""

    connection: Connection
    via: Via


@dataclass(frozen=True)
class CallerWiring:
    """An agent's slots as one caller would run them."""

    slots: list[Slot]
    # The connection bound to each slot, ``None`` when no binding is in force.
    bound: dict[str, Connection | None]
    # What each slot runs on for the caller, ``None`` when nothing.
    effective: dict[str, Effective | None]
    # The caller's default may fill unbound slots: code agent, or theirs.
    covered: bool
    default: Connection | None
    # The bound slots whose binding allows override.
    override: frozenset[str] = frozenset()
    # A binding allows override, but the current config uses a personal
    # toolkit: every caller runs on the binding.
    override_ignored: bool = False

    @property
    def unbound(self) -> list[str]:
        return unbound_slots(self.bound)

    @property
    def runnable(self) -> bool:
        """Every slot runs on something for this caller."""
        return all(self.effective.values())

    @property
    def schedulable(self) -> bool:
        """Every slot has a binding: scheduled runs use bindings only."""
        return not self.unbound


@dataclass(frozen=True)
class _Definition:
    """What bindings are checked against: the slots, the stored surface
    (``None`` for a code component), who applied the current version, and
    the personal toolkits it uses."""

    slots: list[Slot]
    surface: str | None
    code: bool
    applied_by: str | None
    personal_toolkits: list[str]
    # An ixora/v3 agent: its manifest's ibmi sources fill its slots.
    sources_managed: bool = False


def bind_command(agent_id: str, slots: Sequence[str], unbound: Sequence[str]) -> str:
    """The ``ixora agents bind`` line that fills the ``unbound`` of ``slots``.

    A single-slot agent takes the connection without a slot name (D5).
    """
    if len(slots) == 1:
        return f"ixora agents bind {agent_id} <connection>"
    assignments = " ".join(f"{slot}=<connection>" for slot in unbound)
    return f"ixora agents bind {agent_id} {assignments}"


def unbound_slots(bindings: Mapping[str, Connection | None]) -> list[str]:
    """The slots of :meth:`BindingsService.bindings` with no connection."""
    return [slot for slot, connection in bindings.items() if connection is None]


def profiles_phrase(slots: Sequence[str]) -> str:
    """``1 profile unbound (inspect)`` / ``2 profiles unbound (inspect, jobs)``."""
    noun = "profile" if len(slots) == 1 else "profiles"
    return f"{len(slots)} {noun} unbound ({', '.join(slots)})"


def bind_fix(command: str, *, covered: bool, has_default: bool) -> str:
    """How a refusal tells the caller to fill unbound slots: the bind command,
    which binds them for every user of the instance, and — when their default
    connection would run the agent but they have none — setting one. When
    they have one that does not cover the agent, the refusal says why."""
    fix = f"Run: {command} (a binding applies to every user of this instance)"
    if covered and not has_default:
        fix += " or set your default: ixora connections default <name>"
    elif has_default and not covered:
        fix = (
            "Your default connection runs only the agents you applied and those "
            f"shipped with the instance. {fix}"
        )
    return fix


def stored_slots(agent: StoredAgent) -> list[Slot]:
    """The slots a stored agent's current config declares, in its order."""
    dependencies = agent.config.get("dependencies") or {}
    profiles = dependencies.get("ibmi_profiles")
    if isinstance(profiles, list) and profiles:
        return [
            Slot(
                name=str(profile["name"]),
                description=profile.get("description"),
                requires=dict(profile.get("requires") or {}),
            )
            for profile in profiles
            if isinstance(profile, dict) and profile.get("name")
        ]
    return [Slot(DEFAULT_SLOT, None, {})] if agent.carries_ibmi else []


def _definition_of(definition: list[CodeComponent] | StoredAgent) -> _Definition:
    """What bindings are checked against, from an agent's code components or
    its stored component."""
    if not isinstance(definition, StoredAgent):
        carries = any(component.carries_ibmi for component in definition)
        slots = [Slot(DEFAULT_SLOT, None, {})] if carries else []
        return _Definition(
            slots, None, code=True, applied_by=None, personal_toolkits=[]
        )
    return _Definition(
        stored_slots(definition),
        definition.surface,
        code=False,
        applied_by=definition.applied_by,
        personal_toolkits=personal_toolkits(definition.config.get("dependencies")),
        sources_managed=definition.ixora.get("manifest") == "ixora/v3",
    )


def _bound(
    rows: Mapping[str, Binding],
    definition: _Definition,
    connections: Mapping[UUID, Connection],
) -> dict[str, Connection | None]:
    """Each declared slot and the connection of its binding, when the binding
    covers the agent's surface."""
    return {
        slot.name: (
            connections.get(row.connection_id)
            if (row := rows.get(slot.name)) is not None
            and row.surface == definition.surface
            else None
        )
        for slot in definition.slots
    }


def _caller_wiring(
    definition: _Definition,
    rows: Mapping[str, Binding],
    connections: Mapping[UUID, Connection],
    default: Connection | None,
    caller: Principal | None,
) -> CallerWiring:
    """The agent's slots as ``caller`` would run them (see
    :meth:`BindingsService.for_caller`), from its binding rows, their
    connections by id, and the caller's default connection."""
    bound = _bound(rows, definition, connections)
    is_covered = covered(
        definition.code,
        definition.applied_by,
        None if caller is None else caller.name,
    )
    fallback = (
        Effective(default, "default") if default is not None and is_covered else None
    )
    override = frozenset(
        slot
        for slot, connection in bound.items()
        if connection is not None and rows[slot].allow_override
    )
    overriding = (
        Effective(default, "default")
        if default is not None
        and caller is not None
        and caller.via is None
        and not definition.personal_toolkits
        else None
    )
    effective: dict[str, Effective | None] = {}
    for slot, connection in bound.items():
        if connection is None:
            effective[slot] = fallback
        elif slot in override and overriding is not None:
            effective[slot] = overriding
        else:
            effective[slot] = Effective(connection, "binding")
    return CallerWiring(
        slots=definition.slots,
        bound=bound,
        effective=effective,
        covered=is_covered,
        default=default,
        override=override,
        override_ignored=bool(override) and bool(definition.personal_toolkits),
    )


class BindingsService:
    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def _definition(
        self, agent_id: str, user_id: str | None = None
    ) -> _Definition | None:
        """The agent's slots and surface; ``None`` when no agent has this id,
        or, with ``user_id`` (agno's scoped user id), none that caller may see.

        A code-defined agent wins over a stored one with the same id, as
        AgentOS resolves them.
        """
        definition = code_components(agent_id) or stored_agent(agent_id, user_id)
        return None if definition is None else _definition_of(definition)

    def slots(self, agent_id: str) -> list[Slot] | None:
        """The agent's profile slots; ``None`` when no agent has this id."""
        definition = self._definition(agent_id)
        return None if definition is None else definition.slots

    def rows(self, agent_id: str) -> dict[str, Binding]:
        """Every binding row of the agent, current or not, by slot."""
        return self._rows_of([agent_id]).get(agent_id, {})

    def _rows_of(self, agent_ids: Iterable[str]) -> dict[str, dict[str, Binding]]:
        """:meth:`rows` of each agent that has any, in one query."""
        wanted = list(agent_ids)
        if not wanted:
            return {}
        query = select(
            agent_bindings.c.agent_id,
            agent_bindings.c.slot,
            agent_bindings.c.connection_id,
            agent_bindings.c.surface,
            agent_bindings.c.allow_override,
        ).where(agent_bindings.c.agent_id.in_(wanted))
        found: dict[str, dict[str, Binding]] = {}
        with self._db().connect() as db:
            for agent_id, slot, connection_id, surface, allow_override in db.execute(
                query
            ):
                found.setdefault(agent_id, {})[slot] = Binding(
                    connection_id, surface, allow_override
                )
        return found

    @staticmethod
    def _connections(
        rows: Iterable[Mapping[str, Binding]],
    ) -> dict[UUID, Connection]:
        """The connections the binding rows name, in one query."""
        return get_connections_service().by_ids(
            row.connection_id for slots in rows for row in slots.values()
        )

    def binding(self, agent_id: str, slot: str) -> Binding | None:
        return self.rows(agent_id).get(slot)

    def bindings(
        self, agent_id: str, user_id: str | None = None
    ) -> dict[str, Connection | None]:
        """Each declared slot and the connection bound to it, in declaration
        order; ``None`` when unbound or its binding no longer covers the
        agent's surface. Empty when no agent has this id, or, with
        ``user_id`` (agno's scoped user id), none that caller may see."""
        definition = self._definition(agent_id, user_id)
        if definition is None:
            return {}
        rows = self.rows(agent_id)
        return _bound(rows, definition, self._connections([rows]))

    def for_caller(
        self, agent_id: str, caller: Principal | None, user_id: str | None = None
    ) -> CallerWiring | None:
        """The agent's slots as ``caller`` would run its current version:
        each bound slot on its binding (on the caller's default connection
        instead when the binding allows override, the caller is a person with
        a default, and the version uses no personal toolkit), each unbound one
        on the caller's default when the agent is covered for them. ``caller``
        is ``None`` for a scheduled run, which uses bindings only. ``None``
        when no agent has this id, or, with ``user_id`` (agno's scoped user
        id for the caller), when the caller may not see it (another caller's
        draft)."""
        definition = self._definition(agent_id, user_id)
        if definition is None:
            return None
        return self._for_caller({agent_id: definition}, caller)[agent_id]

    def for_callers(
        self,
        definitions: Mapping[str, list[CodeComponent] | StoredAgent],
        caller: Principal | None,
    ) -> dict[str, CallerWiring]:
        """:meth:`for_caller` for agents whose definitions the caller already
        read (code components, else the stored agent): their binding rows,
        the connections those name, and the caller's default, in three
        queries whatever the number of agents."""
        return self._for_caller(
            {agent_id: _definition_of(d) for agent_id, d in definitions.items()},
            caller,
        )

    def _for_caller(
        self, definitions: Mapping[str, _Definition], caller: Principal | None
    ) -> dict[str, CallerWiring]:
        rows = self._rows_of(definitions)
        connections = self._connections(rows.values())
        default = None if caller is None else get_connections_service().default(caller)
        return {
            agent_id: _caller_wiring(
                definition, rows.get(agent_id, {}), connections, default, caller
            )
            for agent_id, definition in definitions.items()
        }

    def bind(
        self,
        principal: Principal,
        agent_id: str,
        assignments: Mapping[str | None, str],
        *,
        allow_override: bool = False,
    ) -> BindResult:
        """Bind each assigned slot to a connection ``principal`` owns, allowing
        override on each or on none (binding again without it turns it off).

        A key of ``None`` (or ``""``) names the only slot of a single-slot
        agent. A slot another principal's connection fills is refused unless
        ``principal`` is an admin. Override is refused while the agent's
        current config uses a personal toolkit. Bindings of slots the agent no
        longer declares are dropped. Authority findings are
        :func:`runtime.authority.check_slots`' job (it is async).
        """
        definition = self._definition(agent_id)
        if definition is None:
            raise AgentNotFound(f"Agent '{agent_id}' not found")
        names = [slot.name for slot in definition.slots]
        if not names:
            raise NotAnIbmiAgent(
                f"{agent_id} carries no IBM i tools, so it has no profiles to bind"
            )
        if not assignments:
            raise InvalidBinding(
                f"Name a connection: {bind_command(agent_id, names, names)}"
            )
        if definition.sources_managed:
            raise InvalidBinding(
                f"{agent_id}'s profiles are its manifest's ibmi sources, bound "
                "by `ixora agents apply`; change a source there"
            )
        if allow_override and definition.personal_toolkits:
            noun = "toolkit" if len(definition.personal_toolkits) == 1 else "toolkits"
            raise OverrideRefused(
                f"{agent_id} uses the personal {noun} "
                f"{', '.join(definition.personal_toolkits)}, so its bindings cannot "
                "allow override: a caller's IBM i data would reach a host only the "
                "toolkit's owner approved. Bind without override."
            )

        chosen: dict[str, Connection] = {}
        service = get_connections_service()
        rows = self.rows(agent_id)
        for key, ref in assignments.items():
            slot = key or (names[0] if len(names) == 1 else None)
            if slot is None:
                raise InvalidBinding(
                    f"{agent_id} has {len(names)} profiles; name each one: "
                    f"{bind_command(agent_id, names, names)}"
                )
            if slot not in names:
                raise InvalidBinding(
                    f"{agent_id} has no profile '{slot}'. Its profiles: "
                    f"{', '.join(names)}"
                )
            if slot in chosen:
                raise InvalidBinding(f"Profile '{slot}' is assigned more than once")
            connection = service.get(principal, ref)
            if connection.agent_id is not None:
                # It fills only its own agent's slot: that agent's next apply
                # changes or removes it.
                raise ConnectionManaged(connection.name, connection.agent_id)
            if connection.type != "ibmi" or connection.scope != "personal":
                raise InvalidConnection(
                    f"Connection '{ref}' is a {connection.scope} "
                    f"{connection.type} connection; a binding takes a personal "
                    "IBM i one"
                )
            if connection.owner != principal.name:
                raise NotConnectionOwner(
                    f"Connection '{ref}' belongs to {connection.owner}; only its "
                    "owner may bind it"
                )
            held = rows.get(slot)
            if held is not None and not principal.is_admin:
                current = service.by_id(held.connection_id)
                if current.owner != principal.name:
                    raise SlotHeld(agent_id, slot, current)
            chosen[slot] = connection

        with self._db().begin() as db:
            db.execute(
                delete(agent_bindings).where(
                    agent_bindings.c.agent_id == agent_id,
                    agent_bindings.c.slot.not_in(names),
                )
            )
            for slot, connection in chosen.items():
                upsert = insert(agent_bindings).values(
                    agent_id=agent_id,
                    slot=slot,
                    connection_id=connection.id,
                    surface=definition.surface,
                    allow_override=allow_override,
                    bound_by=principal.id,
                )
                db.execute(
                    upsert.on_conflict_do_update(
                        index_elements=[
                            agent_bindings.c.agent_id,
                            agent_bindings.c.slot,
                        ],
                        set_={
                            "connection_id": upsert.excluded.connection_id,
                            "surface": upsert.excluded.surface,
                            "allow_override": upsert.excluded.allow_override,
                            "bound_by": upsert.excluded.bound_by,
                            "bound_at": func.now(),
                        },
                    )
                )
        return BindResult(slots=definition.slots, assigned=list(chosen))

    def bind_managed(
        self,
        principal: Principal,
        agent_id: str,
        slot: str,
        connection_id: UUID,
        surface: str,
    ) -> None:
        """Bind an ixora/v3 agent's ``slot`` (an ibmi source) to the managed
        connection its manifest declares, covering ``surface``: apply and
        rollback call it on every write, so the binding always covers the
        version that runs. No override; no owner check (the manifest decides)."""
        upsert = insert(agent_bindings).values(
            agent_id=agent_id,
            slot=slot,
            connection_id=connection_id,
            surface=surface,
            allow_override=False,
            bound_by=principal.id,
        )
        with self._db().begin() as db:
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=[agent_bindings.c.agent_id, agent_bindings.c.slot],
                    set_={
                        "connection_id": upsert.excluded.connection_id,
                        "surface": upsert.excluded.surface,
                        "allow_override": False,
                        "bound_by": upsert.excluded.bound_by,
                        "bound_at": func.now(),
                    },
                )
            )

    def reconfirm(self, principal: Principal, agent_id: str, surface: str) -> None:
        """Extend the bindings of connections ``principal`` owns to ``surface``:
        the owner applied (or rolled back to) that definition themselves."""
        owned = select(connections.c.id).where(connections.c.owner_id == principal.id)
        with self._db().begin() as db:
            db.execute(
                update(agent_bindings)
                .where(
                    agent_bindings.c.agent_id == agent_id,
                    agent_bindings.c.connection_id.in_(owned),
                )
                .values(surface=surface)
            )

    def targets(
        self, agent_id: str, slots: Iterable[str]
    ) -> tuple[dict[str, ConnectionTarget], dict[str, str]]:
        """Connection targets of the bound ``slots``, and why each one that
        cannot be opened (vault key missing, row edited) could not.

        Unbound slots are in neither map. Opening a target reveals the stored
        password (audited): callers pass only slots whose connection the
        caller owns, or any when the caller is an admin.
        """
        rows = self.rows(agent_id)
        opened: dict[str, ConnectionTarget] = {}
        unusable: dict[str, str] = {}
        for slot in slots:
            row = rows.get(slot)
            if row is None:
                continue
            try:
                opened[slot] = get_connections_service().target(
                    row.connection_id, agent_id=agent_id
                )
            except (ConnectionsError, VaultError) as exc:
                logger.warning(
                    "connection of %s/%s is unusable: %s", agent_id, slot, exc
                )
                unusable[slot] = str(exc)
        return opened, unusable

    def _connection_rows(
        self, connection_id: UUID
    ) -> list[tuple[str, str, str | None]]:
        query = (
            select(
                agent_bindings.c.agent_id,
                agent_bindings.c.slot,
                agent_bindings.c.surface,
            )
            .where(agent_bindings.c.connection_id == connection_id)
            .order_by(agent_bindings.c.agent_id, agent_bindings.c.slot)
        )
        with self._db().connect() as db:
            return [(row.agent_id, row.slot, row.surface) for row in db.execute(query)]

    def _in_force(self, connection_id: UUID) -> tuple[list[str], list[tuple[str, str]]]:
        """``(agents the connection runs, (agent, slot) rows that run nothing)``.

        A row runs nothing when its agent no longer exists (archived, or its
        pack left the deployment), no longer declares the slot, or has
        changed surface since its owner bound it.
        """
        definitions: dict[str, _Definition | None] = {}
        agents: list[str] = []
        idle: list[tuple[str, str]] = []
        for agent_id, slot, surface in self._connection_rows(connection_id):
            if agent_id not in definitions:
                definitions[agent_id] = self._definition(agent_id)
            definition = definitions[agent_id]
            if (
                definition is not None
                and surface == definition.surface
                and any(s.name == slot for s in definition.slots)
            ):
                if agent_id not in agents:
                    agents.append(agent_id)
            else:
                idle.append((agent_id, slot))
        return agents, idle

    def agents_bound_to(self, connection_id: UUID) -> list[str]:
        """The agents whose slots the connection fills and that run on it."""
        return self._in_force(connection_id)[0]

    def release_idle(self, connection_id: UUID, db: DbConnection) -> None:
        """Delete the connection's bindings that run nothing, in ``db``'s
        transaction, so a connection they alone hold can be removed."""
        _, idle = self._in_force(connection_id)
        if idle:
            db.execute(
                delete(agent_bindings).where(
                    agent_bindings.c.connection_id == connection_id,
                    tuple_(agent_bindings.c.agent_id, agent_bindings.c.slot).in_(idle),
                )
            )

    def forget_agent(self, agent_id: str) -> None:
        """Drop a deleted agent's wiring: its bindings, its model override and
        its approval mode; then, its bindings gone, an ixora/v3 agent's
        sources (:func:`sources.service.forget_sources`: its managed
        connections, secrets and Toolbox child)."""
        with self._db().begin() as db:
            db.execute(
                delete(agent_bindings).where(agent_bindings.c.agent_id == agent_id)
            )
            db.execute(delete(agent_wiring).where(agent_wiring.c.agent_id == agent_id))
        from sources.service import forget_sources

        forget_sources(agent_id)


@cache
def get_bindings_service() -> BindingsService:
    """The process service."""
    return BindingsService()
