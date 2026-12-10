"""Resolve the connection one IBM i tool call runs on.

A code-defined component (the built-in IBM i team, its members, and every
other code component of the ibmi-core pack) runs on source ``system`` of the
manifest agent ``ibmi-agent``, which an admin applies from the catalog
(:func:`sources.service.builtin_connection`), capped by that source's stored
access; without it the call is refused (:class:`ConnectionRequired`). A
stored agent, team or workflow that no manifest defines has no connection
(:class:`AgentNeedsConversion`).

A manifest agent's call runs on a source, read from the calling agent object
(its stored definition), never from ``run_context.dependencies``, which a
caller can override through the run form (DECISIONS #13):
``dependencies["ibmi_tool_sources"][tool]`` for a YAML tool, else
``dependencies["ibmi_default_source"]`` (the built-in tools and the YAML
toolsets). The source's connection is the one a person named for the run
(its ``run_overrides`` row, :mod:`runtime.override`), else
``dependencies["sources"][source]["connection"]``, which apply wrote; a
connection removed since refuses the
call (:class:`SourceConnectionGone`), and so does one whose owner is
disabled (:class:`ConnectionOwnerDisabled`). The call runs at the narrower
of the source's stored access and the connection's: ``read_only`` runs at
JDBC access ``read call`` on its own pool (:func:`connections.service.
read_only_target`). Who calls does not change the connection; only a
person's override, checked before the run started, does.

A tool call's password reveal is audited to the request's principal, else
the person or service account that submitted the queued run the call runs
in, while still active (:func:`acting_principal`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, update

from auth.context import current_principal, interface_origin
from auth.principals import LOCAL_PRINCIPAL, Principal
from config import settings
from connections.service import (
    ConnectionNotFound,
    ConnectionTarget,
    OwnerDisabled,
    get_connections_service,
    read_only_target,
)
from db.engine import get_engine
from db.tables import connections
from runtime.agents import (
    code_components,
    loaded_from_manifest,
    stored_component_exists,
)

# How a call's connection was chosen: the agent's source, the connection a
# person named for the run (runtime.override), or an exploration
# (connections.explore).
Via = Literal["agent", "override", "explore"]

# ``connections.last_used_at`` is written at most this often per connection.
TOUCH_INTERVAL_SECONDS = 300.0
_last_touched: dict[UUID, float] = {}


@dataclass(frozen=True)
class Resolved:
    """The connection a call runs on, and how it was chosen."""

    target: ConnectionTarget
    via: Via
    # The source the call runs on, and its connection's id (None for a
    # code component's call, which runs on the built-in connection).
    source: str | None = None
    connection_id: UUID | None = None


class SourceConnectionGone(Exception):
    """The source a tool runs on names no connection: the one it named was
    removed, or the agent has no such source."""

    def __init__(self, agent_id: str, source: str) -> None:
        self.agent_id = agent_id
        self.source = source
        super().__init__(
            f"Source {source} of agent {agent_id} has no connection: the one it "
            "named was removed. Apply the manifest again, with --connection "
            f"{source}=<name> to name another."
        )


class ConnectionOwnerDisabled(Exception):
    """The source's connection belongs to a disabled principal."""

    def __init__(self, agent_id: str, source: str, owner: str, connection: str) -> None:
        self.agent_id = agent_id
        self.source = source
        self.owner = owner
        super().__init__(
            f"{agent_id}: source '{source}' runs on {owner}'s connection "
            f"{connection}, and {owner} is disabled (connection_owner_disabled). "
            f"Apply the manifest again with --connection {source}=<name> to name "
            "another."
        )


class AgentNeedsConversion(Exception):
    """A stored agent, team or workflow with IBM i tools that no manifest
    defines (one built in Studio): it has no connection to run on."""

    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        super().__init__(
            f"Agent {agent_id} uses IBM i tools without a sources: block. "
            "Write it as an ixora/v3 manifest and apply it."
        )


class SubmitterInactive(Exception):
    """A queued run's submitter was disabled, or their service account revoked
    or expired, after it was submitted: the run no longer acts for anyone, so
    it reveals no password or header, as a request with that credential would
    be refused."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(
            f"This run was submitted by {name}, who is no longer active "
            "(disabled, or a revoked or expired service account), so it "
            "reveals no connection password or toolkit header "
            "(submitter_inactive)."
        )


class ShadowedAgent(Exception):
    """A stored component uses the id of a code-defined agent or team."""

    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        super().__init__(
            f"A stored component also uses the id '{agent_id}' of a code-defined "
            "agent, so IBM i tools do not run under it until the stored "
            f"component is archived (DELETE /components/{agent_id})."
        )


def tool_source(dependencies: Any, tool_name: str | None) -> str | None:
    """The source ``tool_name`` (a YAML tool's name, or ``None`` for a
    built-in tool) runs on, from a manifest agent's ``dependencies``:
    ``ibmi_tool_sources[tool]``, else ``ibmi_default_source``."""
    deps = dependencies if isinstance(dependencies, dict) else {}
    sources = deps.get("ibmi_tool_sources")
    if tool_name and isinstance(sources, dict):
        source = sources.get(tool_name)
        if isinstance(source, str) and source:
            return source
    default = deps.get("ibmi_default_source")
    return default if isinstance(default, str) and default else None


def source_entry(dependencies: Any, source: str) -> dict[str, Any] | None:
    """``dependencies.sources[source]``, the connection and access apply
    stored for it, or None."""
    deps = dependencies if isinstance(dependencies, dict) else {}
    sources = deps.get("sources")
    entry = sources.get(source) if isinstance(sources, dict) else None
    return entry if isinstance(entry, dict) else None


def unattended(authority: Any) -> bool:
    """Whether agno's authority for a queued run says nobody started it: a
    schedule fired it, or it runs a Company Task or Routine."""
    from agno.company.execution import _ExecutorAuthorization

    return isinstance(authority, _ExecutorAuthorization) or bool(
        getattr(authority, "scheduled", False)
    )


def submitter(name: str) -> Principal | None:
    """The principal agno's saved authority names (``principal_id``, the
    submitter's agno ``user_id``), while still active, as the caller
    middleware requires of a request: a person, or a service account's
    owner acting through it."""
    from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX

    from auth.principals import get_principal_service

    principals = get_principal_service()
    if not name.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
        return principals.get(name)
    account = name.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
    row = principals.service_account_owner(account)
    if (
        row is None
        or row.expired()
        or row.owner_id is None
        or row.owner_name is None
        or row.role is None
        or row.disabled_at is not None
    ):
        return None
    return Principal(row.owner_id, row.owner_name, row.role, False, via=name)


def _out_of_request() -> tuple[bool, Principal | None]:
    """Outside any request (agno's durable queue worker, and every run
    nested in a queued run, which inherit agno's authority): whether agno's
    authority says nobody started the run (a schedule fired it, or it runs a
    Company Task or Routine), and the principal it was submitted by, if any.
    ``local`` under ``IXORA_AUTH=none``.

    Raises :class:`SubmitterInactive` when the submitter is no longer active."""
    from agno.run.authorization import current_authorization

    authority = current_authorization()
    if authority is not None and unattended(authority):
        return True, None
    if interface_origin() is not None:
        # A chat interface's run: the sender is not an ixora principal, so
        # there is no caller, whatever identity agno gave the sender.
        return False, None
    if settings.auth.mode == "none":
        return False, LOCAL_PRINCIPAL
    name = None if authority is None else authority.context.principal_id
    if not name:
        return False, None
    found = submitter(name)
    if found is None:
        raise SubmitterInactive(name)
    return False, found


def acting_principal() -> Principal | None:
    """Who a password or header reveal for a tool call is audited to: the
    request's principal, else the one who submitted the queued run the call
    runs in (``None`` for a schedule's, a Company Task's or Routine's).

    Raises :class:`SubmitterInactive` for a queued run whose submitter is no
    longer active: the reveal is refused, not audited to no one."""
    principal = current_principal.get()
    if principal is not None:
        return principal
    return _out_of_request()[1]


def resolve_target(
    agent: Any,
    tool_name: str | None,
    *,
    run_id: str | None = None,
    marked: bool = False,
) -> Resolved:
    """The connection ``tool_name`` runs on for ``agent`` (module docs).

    A run that overrides the tool's source (its ``run_overrides`` row,
    :func:`runtime.override.run_overrides`) runs on the connection the row
    names, with ``via`` ``override``, at the narrower of the source's stored
    access and that connection's. ``marked`` says the run carries the
    override marker in its metadata.

    Raises :class:`ShadowedAgent` when a stored component shares a code
    component's id, :class:`AgentNeedsConversion` for a stored component no
    manifest defines, :class:`SourceConnectionGone` when the tool's source
    has no connection, :class:`ConnectionOwnerDisabled` when that
    connection's owner is disabled, and :class:`runtime.override.
    OverrideConnectionGone` when an overridden run has no record of its
    connections or one of them was removed. A code component runs on the
    built-in connection (:func:`_builtin`) and never takes an override.
    """
    from runtime.override import OverrideConnectionGone, run_overrides

    agent_id = str(agent.id)
    code = bool(code_components(agent_id))
    if code and stored_component_exists(agent_id):
        raise ShadowedAgent(agent_id)
    if code:
        return _builtin(agent_id, run_id)
    if not loaded_from_manifest(agent):
        raise AgentNeedsConversion(agent_id)
    dependencies = getattr(agent, "dependencies", None)
    source = tool_source(dependencies, tool_name)
    entry = None if source is None else source_entry(dependencies, source)
    connection = None if entry is None else entry.get("connection")
    if source is None or not connection:
        raise SourceConnectionGone(agent_id, source or "(none)")
    overrides = run_overrides(agent_id, run_id, marked=marked) or {}
    via: Via = "override" if source in overrides else "agent"
    connection_id = overrides.get(source) or UUID(str(connection))
    try:
        target = get_connections_service().target(
            connection_id, agent_id=agent_id, run_id=run_id, actor=acting_principal()
        )
    except OwnerDisabled as exc:
        raise ConnectionOwnerDisabled(agent_id, source, exc.owner, exc.name) from None
    except ConnectionNotFound:
        if via == "override":
            raise OverrideConnectionGone(agent_id, run_id) from None
        raise SourceConnectionGone(agent_id, source) from None
    # The source's stored access caps the call, on an override too; the
    # connection's own JDBC access is the other bound.
    if entry is not None and entry.get("access") == "read_only":
        target = read_only_target(target)
    _touch_last_used(connection_id)
    return Resolved(target, via, source, connection_id)


def _builtin(agent_id: str, run_id: str | None) -> Resolved:
    """The built-in connection a code component's call runs on, capped by
    the access ``ibmi-agent``'s ``system`` source was applied with.

    Raises :class:`ConnectionRequired` when ``ibmi-agent`` is not applied,
    and :class:`~connections.service.OwnerDisabled` when its connection's
    owner is disabled."""
    from sources.service import builtin_connection

    row = builtin_connection()
    target = get_connections_service().target(
        row.connection_id, agent_id=agent_id, run_id=run_id, actor=acting_principal()
    )
    if row.access == "read_only":
        target = read_only_target(target)
    _touch_last_used(row.connection_id)
    return Resolved(target, "agent")


def _touch_last_used(connection_id: UUID) -> None:
    """Record that the connection ran a call, at most once per interval."""
    now = time.monotonic()
    last = _last_touched.get(connection_id)
    if last is not None and now - last < TOUCH_INTERVAL_SECONDS:
        return
    _last_touched[connection_id] = now
    with get_engine().begin() as db:
        db.execute(
            update(connections)
            .where(connections.c.id == connection_id)
            # Use is not a change to the connection: keep updated_at.
            .values(last_used_at=func.now(), updated_at=connections.c.updated_at)
        )
