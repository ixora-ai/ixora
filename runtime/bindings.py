"""Profile-slot bindings: which connection fills each slot of an agent.

The slots of an agent:

- a stored agent (manifest or Studio): its current config's
  ``dependencies.ibmi_profiles`` (``{slot: {description, requires}}``); one
  that declares none but carries the IBM i toolkit has the single implicit
  slot ``default``;
- a code-defined agent or team carrying the IBM i toolkit: one slot
  ``default``;
- anything else: no slots. It is not an IBM i agent, and bind refuses it.

A binding names its connection by id, so renaming the connection keeps it, and
it persists across every apply. Only a connection's owner may bind it — admins
included, for their own connections only (DECISIONS #12).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine, Row

from auth.principals import Principal
from connections.service import (
    Connection,
    ConnectionsError,
    get_connections_service,
)
from db.engine import get_engine
from db.tables import agent_bindings, agent_wiring, connections, principals
from runtime.agents import StoredAgent, code_components, stored_agent
from runtime.authority import Finding, check_requires
from vault.errors import VaultError

logger = logging.getLogger(__name__)

DEFAULT_SLOT = "default"


class AgentNotFound(LookupError):
    """No code-defined or stored agent has this id (HTTP 404)."""


class NotAnIbmiAgent(ValueError):
    """The agent carries no IBM i tools, so it has no slots to bind (HTTP 409)."""


class InvalidBinding(ValueError):
    """An assignment names no slot the agent declares, or is ambiguous (HTTP 422)."""


class NotConnectionOwner(PermissionError):
    """Only a connection's owner may bind it (HTTP 403)."""


@dataclass(frozen=True)
class Slot:
    name: str
    description: str | None
    requires: dict[str, Any]


@dataclass(frozen=True)
class BindResult:
    """Every slot's connection after a bind, and authority findings for it."""

    bindings: dict[str, Connection | None]
    findings: list[Finding] = field(default_factory=list)


def bind_command(agent_id: str, slots: Sequence[str], unbound: Sequence[str]) -> str:
    """The ``ixora agents bind`` line that fills the ``unbound`` of ``slots``.

    A single-slot agent takes the connection without a slot name (D5).
    """
    if len(slots) == 1:
        return f"ixora agents bind {agent_id} <connection>"
    assignments = " ".join(f"{slot}=<connection>" for slot in unbound)
    return f"ixora agents bind {agent_id} {assignments}"


def stored_slots(agent: StoredAgent) -> list[Slot]:
    """The slots a stored agent's current config declares."""
    dependencies = agent.config.get("dependencies") or {}
    profiles = dependencies.get("ibmi_profiles")
    if isinstance(profiles, dict) and profiles:
        return [
            Slot(
                name=str(name),
                description=(spec or {}).get("description"),
                requires=dict((spec or {}).get("requires") or {}),
            )
            for name, spec in profiles.items()
        ]
    return [Slot(DEFAULT_SLOT, None, {})] if agent.carries_ibmi else []


def _connection(row: Row[Any]) -> Connection:
    return Connection(
        id=row.id,
        owner=row.owner,
        name=row.name,
        host=row.host,
        port=row.port,
        user=row.user_profile,
        system_name=row.system_name,
        release=row.release,
        special_authorities=list(row.special_authorities),
        group_profile=row.group_profile,
        options=dict(row.options),
        tls_fingerprint=row.tls_fingerprint,
        credential_version=row.credential_version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_checked_at=row.last_checked_at,
        last_used_at=row.last_used_at,
    )


class BindingsService:
    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def slots(self, agent_id: str) -> list[Slot] | None:
        """The agent's profile slots; ``None`` when no agent has this id.

        A code-defined agent wins over a stored one with the same id, as
        AgentOS resolves them.
        """
        code = code_components(agent_id)
        if code:
            carries = any(component.carries_ibmi for component in code)
            return [Slot(DEFAULT_SLOT, None, {})] if carries else []
        stored = stored_agent(agent_id)
        return None if stored is None else stored_slots(stored)

    def bindings(self, agent_id: str) -> dict[str, Connection | None]:
        """Each declared slot and the connection bound to it (``None`` if unbound)."""
        query = (
            select(
                agent_bindings.c.slot,
                connections,
                principals.c.name.label("owner"),
            )
            .join(connections, connections.c.id == agent_bindings.c.connection_id)
            .join(principals, principals.c.id == connections.c.owner_id)
            .where(agent_bindings.c.agent_id == agent_id)
        )
        with self._db().connect() as db:
            bound = {row.slot: _connection(row) for row in db.execute(query)}
        return {slot.name: bound.get(slot.name) for slot in self.slots(agent_id) or []}

    def bind(
        self,
        principal: Principal,
        agent_id: str,
        assignments: Mapping[str | None, str],
    ) -> BindResult:
        """Bind each assigned slot to a connection ``principal`` owns.

        A key of ``None`` (or ``""``) names the only slot of a single-slot
        agent. Bindings of slots the agent no longer declares are dropped.
        Authority findings are :meth:`check_authority`'s job (it is async).
        """
        slots = self.slots(agent_id)
        if slots is None:
            raise AgentNotFound(f"Agent '{agent_id}' not found")
        names = [slot.name for slot in slots]
        if not names:
            raise NotAnIbmiAgent(
                f"{agent_id} carries no IBM i tools, so it has no profiles to bind"
            )
        if not assignments:
            raise InvalidBinding(
                f"Name a connection: {bind_command(agent_id, names, names)}"
            )

        chosen: dict[str, Connection] = {}
        service = get_connections_service()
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
            if connection.owner != principal.name:
                raise NotConnectionOwner(
                    f"Connection '{ref}' belongs to {connection.owner}; only its "
                    "owner may bind it"
                )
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
                            "bound_by": upsert.excluded.bound_by,
                            "bound_at": func.now(),
                        },
                    )
                )
        return BindResult(bindings=self.bindings(agent_id))

    async def check_authority(
        self, agent_id: str, slots: Iterable[str]
    ) -> list[Finding]:
        """Check each bound slot's ``requires`` as its connection's user.

        Warn-only: a connection that cannot be opened (vault key missing, row
        edited) is logged and yields no findings; the run reports it.
        """
        from starlette.concurrency import run_in_threadpool

        declared = {slot.name: slot for slot in self.slots(agent_id) or []}
        findings: list[Finding] = []
        for name in slots:
            slot = declared.get(name)
            connection_id = self.connection_id(agent_id, name)
            if slot is None or connection_id is None or not slot.requires:
                continue
            try:
                target = await run_in_threadpool(
                    get_connections_service().target, connection_id, agent_id=agent_id
                )
            except (ConnectionsError, VaultError) as exc:
                logger.warning(
                    "authority check skipped for %s/%s: %s", agent_id, name, exc
                )
                continue
            findings += await check_requires(target, name, slot.requires)
        return findings

    def unbound(self, agent_id: str) -> list[str]:
        """Declared slots with no connection bound (``[]`` for unknown agents)."""
        return [slot for slot, conn in self.bindings(agent_id).items() if conn is None]

    def connection_id(self, agent_id: str, slot: str) -> UUID | None:
        with self._db().connect() as db:
            return db.execute(
                select(agent_bindings.c.connection_id).where(
                    agent_bindings.c.agent_id == agent_id,
                    agent_bindings.c.slot == slot,
                )
            ).scalar_one_or_none()

    def agents_bound_to(self, connection_id: UUID) -> list[str]:
        with self._db().connect() as db:
            rows = db.execute(
                select(agent_bindings.c.agent_id)
                .where(agent_bindings.c.connection_id == connection_id)
                .distinct()
                .order_by(agent_bindings.c.agent_id)
            )
            return list(rows.scalars())

    def forget_agent(self, agent_id: str) -> None:
        """Drop a deleted agent's wiring: its bindings and its model override."""
        with self._db().begin() as db:
            db.execute(
                delete(agent_bindings).where(agent_bindings.c.agent_id == agent_id)
            )
            db.execute(delete(agent_wiring).where(agent_wiring.c.agent_id == agent_id))


@cache
def get_bindings_service() -> BindingsService:
    """The process service."""
    return BindingsService()
