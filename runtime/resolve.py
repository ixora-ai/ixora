"""Resolve the connection one IBM i tool call runs on.

A call's profile slot comes from the calling agent object — its stored
definition — never from ``run_context.dependencies``, which a caller can
override through the run form (DECISIONS #13):
``dependencies["ibmi_tool_profiles"][tool]`` for a YAML tool, else
``dependencies["ibmi_default_profile"]``, else ``default`` — unless the agent
declares its own profiles (``ibmi_profiles``) and none of them is the tool's:
then the tool has no slot and does not run.

The slot then runs on, in order:

1. its **binding**, when one is in force for the object that calls
   (:mod:`runtime.bindings`): a stored agent must run the surface its
   connection's owner bound — not another version (a pinned run, a team
   pinning an older member, a run that started before an apply) — and a code
   component's id must not also name a stored component, which could
   otherwise run its own tools on the code component's binding. When that
   binding allows override, the caller is a person (not a schedule, not a
   service account) with a default connection, and the running config uses
   no personal toolkit, the **caller's default** runs it instead;
2. else the **caller's default connection**, when the agent is covered for
   the caller (:func:`runtime.agents.covered`): code-defined, or the version
   that runs was applied by them;
3. else nothing: the call is refused, naming the fixes that apply.

A binding that no longer covers the object that calls takes its override
with it: the slot is unbound (rule 2 or 3), never the caller's default by
override. A binding on a connection whose owner is disabled refuses the call
(:class:`ConnectionOwnerDisabled`) until the slot is bound again.

The caller is the request's principal (:data:`auth.context.current_principal`,
set by the caller middleware), and only when the run's ``user_id`` names it
(agno sets ``user_id`` from ``request.state.user_id``). A service account's
run carries ``sa:<name>`` and acts for its owner, so its caller is the owner:
the owner's default connection runs the agents the owner applied. A run with
no such principal has no caller and uses bindings only: a WebSocket run
(agno authenticates it in-band, and an admin may name any ``user_id`` there),
or a ``user_id`` that names someone other than the request's principal. Under
``IXORA_AUTH=none``, where the client controls ``user_id``, the caller is
always ``local``. A background run that agno's durable queue worker executes
has no request, and neither has a run nested in it (a team's member, a
workflow step, an agent Ixora Assistant starts): its caller is the person or
service account that submitted the queued run, rebuilt from the authority
agno saved on the job, which nested runs inherit, and still active
(:func:`run_caller`). A scheduled run never uses a default: the scheduler
loopback's principal is visible here through
:data:`auth.context.current_principal`, and the run guard refuses a scheduled
agent run with unbound slots before it starts; in the worker, agno's saved
authority marks the run as scheduled. Under ``IXORA_AUTH=none`` agno saves no
authority for a schedule's run, so in the worker it runs as ``local``, whose
default connection fills a slot that has none, or replaces a binding that
allows override. A Company Task or Routine run, and the runs nested in it,
use bindings only in both modes. When the person that run acts for (agno's
authority, its ``principal_id``) is not an admin by their stored role, a
binding runs the call only when that person owns its connection; else the
call is refused (:class:`ConnectionNotOwned`). An admin's Company run, and an
unowned Routine's, use any binding.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID
from sqlalchemy import func, update

from auth.context import current_principal
from auth.principals import LOCAL_PRINCIPAL, Principal
from config import settings
from connections.service import (
    ConnectionTarget,
    OwnerDisabled,
    get_connections_service,
)
from db.engine import get_engine
from db.tables import connections
from runtime.agents import (
    code_components,
    covered,
    loaded_author,
    loaded_surface,
    personal_toolkits,
    stored_component_exists,
)
from runtime.bindings import (
    DEFAULT_SLOT,
    Via,
    bind_command,
    bind_fix,
    get_bindings_service,
)

# ``connections.last_used_at`` is written at most this often per connection.
TOUCH_INTERVAL_SECONDS = 300.0
_last_touched: dict[UUID, float] = {}


@dataclass(frozen=True)
class Resolved:
    """The connection a call runs on, and whether its binding or the caller's
    default connection chose it."""

    target: ConnectionTarget
    via: Via


class UnboundProfile(Exception):
    """The agent's profile slot for this call has no binding that covers the
    definition that calls, and the caller's default connection does not
    fill it."""

    def __init__(
        self,
        agent_id: str,
        slot: str,
        command: str,
        *,
        stale: bool = False,
        scheduled: bool = False,
        covered: bool = False,
        has_default: bool = False,
    ) -> None:
        self.agent_id = agent_id
        self.slot = slot
        why = (
            "was bound to another definition of the agent (its tools changed "
            "since, or this run uses a version other than the current one)"
            if stale
            else "is not bound"
        )
        if scheduled:
            fix = f"Scheduled runs use bindings only. Run: {command}"
        else:
            fix = bind_fix(command, covered=covered, has_default=has_default)
        super().__init__(f"{agent_id}: profile '{slot}' {why}. {fix}")


class ConnectionOwnerDisabled(UnboundProfile):
    """The slot's binding runs on a connection whose owner is disabled: the
    call is refused, as for an unbound slot, until someone binds it again."""

    def __init__(
        self, agent_id: str, slot: str, owner: str, connection: str, command: str
    ) -> None:
        self.agent_id = agent_id
        self.slot = slot
        self.owner = owner
        Exception.__init__(
            self,
            f"{agent_id}: profile '{slot}' is bound to {owner}'s connection "
            f"{connection}, and {owner} is disabled (connection_owner_disabled). "
            f"Rebind it: {command}",
        )


COMPANY_OWN_CONNECTIONS = (
    "A Company run a member starts uses only bindings on their own "
    "connections. An admin can create the Routine or accept the Task instead."
)


class ConnectionNotOwned(UnboundProfile):
    """A member's Company run reached a slot bound to a connection the member
    does not own: the call is refused, as for an unbound slot."""

    def __init__(self, agent_id: str, slot: str, person: str) -> None:
        self.agent_id = agent_id
        self.slot = slot
        self.person = person
        Exception.__init__(
            self,
            f"{agent_id}: profile '{slot}' is bound to a connection {person} "
            f"does not own (connection_not_owned). {COMPANY_OWN_CONNECTIONS}",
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
            "agent, so IBM i tools do not run under its profile until the stored "
            f"component is archived (DELETE /components/{agent_id})."
        )


class NoProfile(Exception):
    """The agent's definition gives this tool no profile slot, so it cannot run.

    A manifest with several profiles and no ``tools.profile`` gives the
    built-in tools none (least authority); there is no ``default`` to fall
    back to.
    """

    def __init__(self, agent_id: str, tool_name: str | None) -> None:
        self.agent_id = agent_id
        self.tool_name = tool_name
        if tool_name:
            message = (
                f"Tool '{tool_name}' is not available on {agent_id}: it runs "
                "under none of the agent's profiles. Set its profile: (or "
                "tools.profile) in the agent's manifest."
            )
        else:
            message = (
                f"The built-in IBM i tools are not available on {agent_id}: it "
                "has several profiles and none is theirs. Set tools.profile in "
                "its manifest to the profile they run under."
            )
        super().__init__(message)


def tool_slot(agent: Any, tool_name: str | None) -> str | None:
    """The profile slot ``tool_name`` runs under on ``agent``, or ``None``.

    ``tool_name`` is a YAML tool's name, or ``None`` for the built-in toolkit
    tools (SQL, CL, catalog introspection). ``None`` means the agent declares
    its profiles and assigns this tool to none of them (a manifest with several
    profiles and no ``tools.profile`` gives the built-in tools no slot).
    """
    dependencies = getattr(agent, "dependencies", None)
    deps = dependencies if isinstance(dependencies, dict) else {}
    profiles = deps.get("ibmi_tool_profiles")
    if tool_name and isinstance(profiles, dict):
        slot = profiles.get(tool_name)
        if isinstance(slot, str) and slot:
            return slot
    default = deps.get("ibmi_default_profile")
    if isinstance(default, str) and default:
        return default
    declared = deps.get("ibmi_profiles")
    return None if isinstance(declared, list) and declared else DEFAULT_SLOT


def is_scheduled() -> bool:
    """Whether this call runs inside a request from the scheduler loopback."""
    principal = current_principal.get()
    return principal is not None and principal.via == INTERNAL_SCHEDULER_USER_ID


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


def company_member(authority: Any) -> str | None:
    """The person a Company Task or Routine run acts for (agno's
    ``_ExecutorAuthorization``, its ``principal_id``), when they are not an
    admin by their stored role: their name, or a service account's owner's.
    ``None`` for any other run, an admin's, an unowned Routine's (an admin's
    record), and under ``IXORA_AUTH=none``. A person no longer active counts
    as no admin."""
    from agno.company.execution import _ExecutorAuthorization

    if settings.auth.mode == "none" or not isinstance(
        authority, _ExecutorAuthorization
    ):
        return None
    name = authority.context.principal_id
    if not name:
        return None
    person = submitter(name)
    if person is None:
        return str(name)
    return None if person.is_admin else person.name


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


def run_caller(user_id: str | None) -> Principal | None:
    """The principal whose default connection a call may run on: the
    request's caller when the run's ``user_id`` names them or what acts for
    them (``sa:<name>``); ``local`` under ``IXORA_AUTH=none``. ``None`` for a
    scheduled run, and for a run with no request principal or one whose
    ``user_id`` names someone else: a default is never lent to a run its
    owner did not start.

    A run outside any request (agno's durable queue worker, or a run nested
    in a queued run) has the caller who submitted the queued run, when the
    run's ``user_id`` names them (:func:`_out_of_request`), and ``None`` when
    a schedule fired it or it runs a Company Task or Routine."""
    if is_scheduled():
        return None
    principal = current_principal.get()
    if principal is None:
        nobody, by = _out_of_request()
        if nobody:
            return None
        if settings.auth.mode == "none":
            return LOCAL_PRINCIPAL
        if by is not None and user_id and user_id == (by.via or by.name):
            return by
        return None
    if settings.auth.mode == "none":
        return LOCAL_PRINCIPAL
    if user_id and user_id in (principal.name, principal.via):
        return principal
    return None


def resolve_target(
    agent: Any,
    tool_name: str | None,
    *,
    run_id: str | None = None,
    user_id: str | None = None,
) -> Resolved:
    """The connection the slot ``tool_name`` runs under on ``agent`` resolves
    to for the run's caller (``user_id``): its binding (their default when it
    allows override), else their default.

    Raises :class:`NoProfile` when the tool has no slot on the agent,
    :class:`ShadowedAgent` when a stored component shares a code component's
    id, :class:`UnboundProfile` when no binding covers ``agent`` and the
    caller's default connection does not fill the slot, and
    :class:`ConnectionOwnerDisabled` when the binding's connection belongs to
    a disabled principal, and :class:`ConnectionNotOwned` when a member's
    Company run would run on someone else's connection.
    """
    agent_id = str(agent.id)
    slot = tool_slot(agent, tool_name)
    if slot is None:
        raise NoProfile(agent_id, tool_name)
    code = bool(code_components(agent_id))
    if code and stored_component_exists(agent_id):
        raise ShadowedAgent(agent_id)
    surface = None if code else loaded_surface(agent)
    bindings = get_bindings_service()
    binding = bindings.binding(agent_id, slot)
    # A stored agent object without a surface was not loaded from the store,
    # so it cannot show which definition it runs: no binding covers it.
    stale = binding is not None and (
        binding.surface != surface or (not code and surface is None)
    )
    via: Via
    if binding is not None and not stale:
        connection_id, via = binding.connection_id, "binding"
        if binding.allow_override and not personal_toolkits(
            getattr(agent, "dependencies", None)
        ):
            caller = run_caller(user_id)
            default = (
                get_connections_service().default(caller)
                if caller is not None and caller.via is None
                else None
            )
            if default is not None:
                connection_id, via = default.id, "default"
    else:
        caller = run_caller(user_id)
        default = None if caller is None else get_connections_service().default(caller)
        is_covered = covered(
            code,
            None if code else loaded_author(agent),
            None if caller is None else caller.name,
        )
        if default is None or not is_covered:
            slots = bindings.slots(agent_id)
            names = [s.name for s in slots] if slots else [slot]
            raise UnboundProfile(
                agent_id,
                slot,
                bind_command(agent_id, names, [slot]),
                stale=stale,
                scheduled=is_scheduled(),
                covered=is_covered,
                has_default=default is not None,
            )
        connection_id, via = default.id, "default"
    _require_own_connection(agent_id, slot, connection_id)
    try:
        target = get_connections_service().target(
            connection_id, agent_id=agent_id, run_id=run_id, actor=acting_principal()
        )
    except OwnerDisabled as exc:
        slots = bindings.slots(agent_id)
        names = [s.name for s in slots] if slots else [slot]
        raise ConnectionOwnerDisabled(
            agent_id, slot, exc.owner, exc.name, bind_command(agent_id, names, [slot])
        ) from None
    _touch_last_used(connection_id)
    return Resolved(target, via)


def _require_own_connection(agent_id: str, slot: str, connection_id: UUID) -> None:
    """Raise :class:`ConnectionNotOwned` when a member's Company run would
    run on a connection someone else owns."""
    from agno.run.authorization import current_authorization

    person = company_member(current_authorization())
    if person is None:
        return
    connection = get_connections_service().by_ids([connection_id]).get(connection_id)
    if connection is None or connection.owner != person:
        raise ConnectionNotOwned(agent_id, slot, person)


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
