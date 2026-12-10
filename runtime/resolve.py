"""Resolve the connection one IBM i tool call runs on.

A code-defined component (the built-in IBM i team, its members, and every
other code component of the ibmi-core pack) runs on source ``system`` of the
manifest agent ``ibmi-agent``, which an admin applies from the catalog
(:func:`sources.service.builtin_connection`), capped by that source's stored
access; without it the call is refused (:class:`ConnectionRequired`). A
stored agent, team or workflow that no manifest defines has no connection
(:class:`AgentNeedsConversion`). The rest of this text is about a manifest
agent.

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
authority marks the run as scheduled. A run Ixora Assistant started in the
background (``start_background_run``) uses bindings only too, in a request
and in the worker, in both modes: agno marks the run's metadata
(:func:`started_in_background`). Under ``IXORA_AUTH=none`` agno saves no
authority for a schedule's run, so in the worker it runs as ``local``, whose
default connection fills a slot that has none, or replaces a binding that
allows override. A Company Task or Routine run, and the runs nested in it,
use bindings only in both modes, whoever owns the bound connection. So does a
run a chat interface started (:func:`auth.context.interface_origin`, a Slack
message), in the process that took the message and in the queue worker: its sender is not an ixora principal, so it has no caller and no
default connection is used.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID
from sqlalchemy import func, update

from auth.context import current_principal, interface_origin
from auth.principals import LOCAL_PRINCIPAL, Principal
from config import settings
from connections.service import (
    ConnectionTarget,
    OwnerDisabled,
    get_connections_service,
    read_only_target,
)
from db.engine import get_engine
from db.tables import connections
from runtime.agents import (
    code_components,
    covered,
    loaded_author,
    loaded_from_manifest,
    loaded_surface,
    personal_toolkits,
    stored_component_exists,
    unslotted_tools,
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
    return None if unslotted_tools(deps) else DEFAULT_SLOT


def is_scheduled() -> bool:
    """Whether this call runs inside a request from agno's loopback: one
    AgentOS sends itself with its internal token, for a person who is not
    there. A schedule or a Company Routine firing, a Company Task's run, and
    since agno 3.3 a background run Ixora Assistant started
    (``start_background_run``) all enter this way, and all run on the
    agent's bindings only. The durable queue worker runs such a run outside
    the request: there agno's authority marks a schedule's, a Task's and a
    Routine's (:func:`unattended`), and the run's metadata marks Ixora
    Assistant's background run (:func:`started_in_background`)."""
    principal = current_principal.get()
    return principal is not None and principal.via == INTERNAL_SCHEDULER_USER_ID


def started_in_background(metadata: Any) -> bool:
    """Whether Ixora Assistant started the run with ``metadata`` in the
    background (``start_background_run``), or the run is nested in one (a
    team's member, a workflow step). agno writes the conversation that asked
    for the run under a metadata key only the runtime sets: a request's own
    value is dropped, a continue restores it from the stored run, and a
    team's members and a workflow's steps get the run's metadata. The
    authority agno saves for such a run is the person's own, as for a run
    they submit themselves with ``background=true``, so this key is the one
    mark that tells the two apart in the queue worker. The key counts
    whatever its value: agno merges a component's own metadata over the
    run's."""
    from agno.db.schemas.scheduler import REQUESTED_FROM_METADATA_KEY

    return isinstance(metadata, dict) and REQUESTED_FROM_METADATA_KEY in metadata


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


def run_caller(
    user_id: str | None, metadata: dict[str, Any] | None = None
) -> Principal | None:
    """The principal whose default connection a call may run on: the
    request's caller when the run's ``user_id`` names them or what acts for
    them (``sa:<name>``); ``local`` under ``IXORA_AUTH=none``. ``None`` for a
    scheduled run (:func:`is_scheduled`), for a background run Ixora
    Assistant started (:func:`started_in_background`, from the run's
    ``metadata``), in both modes, and for a run with no request principal or
    one whose ``user_id`` names someone else: a default is never lent to a
    run its owner did not start.

    A run outside any request (agno's durable queue worker, or a run nested
    in a queued run) has the caller who submitted the queued run, when the
    run's ``user_id`` names them (:func:`_out_of_request`), and ``None`` when
    a schedule fired it or it runs a Company Task or Routine."""
    if is_scheduled() or started_in_background(metadata):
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
    metadata: dict[str, Any] | None = None,
) -> Resolved:
    """The connection the slot ``tool_name`` runs under on ``agent`` resolves
    to for the run's caller (``user_id``, and ``metadata``: the run's, see
    :func:`run_caller`): its binding (their default when it allows override),
    else their default.

    Raises :class:`NoProfile` when the tool has no slot on the agent,
    :class:`ShadowedAgent` when a stored component shares a code component's
    id, :class:`UnboundProfile` when no binding covers ``agent`` and the
    caller's default connection does not fill the slot, and
    :class:`ConnectionOwnerDisabled` when the binding's connection belongs to
    a disabled principal. A code component runs on the built-in connection
    (:func:`_builtin`); a stored component no manifest defines raises
    :class:`AgentNeedsConversion`.
    """
    agent_id = str(agent.id)
    code = bool(code_components(agent_id))
    if code and stored_component_exists(agent_id):
        raise ShadowedAgent(agent_id)
    if code:
        return _builtin(agent_id, run_id)
    if not loaded_from_manifest(agent):
        raise AgentNeedsConversion(agent_id)
    slot = tool_slot(agent, tool_name)
    if slot is None:
        raise NoProfile(agent_id, tool_name)
    surface = loaded_surface(agent)
    bindings = get_bindings_service()
    binding = bindings.binding(agent_id, slot)
    # A stored agent object without a surface was not loaded from the store,
    # so it cannot show which definition it runs: no binding covers it.
    stale = binding is not None and (binding.surface != surface or surface is None)
    via: Via
    if binding is not None and not stale:
        connection_id, via = binding.connection_id, "binding"
        if binding.allow_override and not personal_toolkits(
            getattr(agent, "dependencies", None)
        ):
            caller = run_caller(user_id, metadata)
            default = (
                get_connections_service().default(caller)
                if caller is not None and caller.via is None
                else None
            )
            if default is not None:
                connection_id, via = default.id, "default"
    else:
        caller = run_caller(user_id, metadata)
        default = None if caller is None else get_connections_service().default(caller)
        is_covered = covered(
            False, loaded_author(agent), None if caller is None else caller.name
        )
        if default is None or not is_covered:
            slots = bindings.slots(agent_id)
            names = [s.name for s in slots] if slots else [slot]
            raise UnboundProfile(
                agent_id,
                slot,
                bind_command(agent_id, names, [slot]),
                stale=stale,
                scheduled=is_scheduled() or started_in_background(metadata),
                covered=is_covered,
                has_default=default is not None,
            )
        connection_id, via = default.id, "default"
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
    if _source_access(agent, slot) == "read_only":
        target = read_only_target(target)
    _touch_last_used(connection_id)
    return Resolved(target, via)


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


def _source_access(agent: Any, slot: str) -> str | None:
    """The access an ixora/v3 agent's ibmi source ``slot`` was applied with
    (``dependencies.sources``); None for another agent."""
    dependencies = getattr(agent, "dependencies", None)
    sources = dependencies.get("sources") if isinstance(dependencies, dict) else None
    source = sources.get(slot) if isinstance(sources, dict) else None
    return source.get("access") if isinstance(source, dict) else None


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
