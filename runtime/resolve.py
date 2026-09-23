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
   otherwise run its own tools on the code component's binding;
2. else the **caller's default connection**, when the agent is covered for
   the caller (:func:`runtime.agents.covered`): code-defined, or the version
   that runs was applied by them;
3. else nothing: the call is refused, naming the fixes that apply.

The caller is the principal the run's ``user_id`` names (agno sets it from
the auth middleware's ``request.state.user_id``); under ``IXORA_AUTH=none``,
where the client controls ``user_id``, it is always ``local``. A scheduled run
never uses a default: the scheduler loopback's principal is visible here
through :data:`auth.context.current_principal`, and the run guard refuses a
scheduled agent run with unbound slots before it starts.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, update

from auth.context import current_principal
from auth.middleware import SCHEDULER_PRINCIPAL
from auth.principals import LOCAL_PRINCIPAL, Principal, get_principal_service
from config import settings
from connections.service import ConnectionTarget, get_connections_service
from db.engine import get_engine
from db.tables import connections
from runtime.agents import (
    code_components,
    covered,
    loaded_author,
    loaded_surface,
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
    return current_principal.get() == SCHEDULER_PRINCIPAL


def run_caller(user_id: str | None) -> Principal | None:
    """The principal whose default connection a call may run on: the one the
    run's ``user_id`` names (``local`` under ``IXORA_AUTH=none``); ``None``
    for a scheduled run, or when no active principal has that name."""
    if is_scheduled():
        return None
    if settings.auth.mode == "none":
        return LOCAL_PRINCIPAL
    if not user_id:
        return None
    principal = current_principal.get()
    if principal is not None and principal.name == user_id:
        return principal
    return get_principal_service().get(user_id)


def resolve_target(
    agent: Any,
    tool_name: str | None,
    *,
    run_id: str | None = None,
    user_id: str | None = None,
) -> Resolved:
    """The connection the slot ``tool_name`` runs under on ``agent`` resolves
    to for the run's caller (``user_id``): its binding, else their default.

    Raises :class:`NoProfile` when the tool has no slot on the agent,
    :class:`ShadowedAgent` when a stored component shares a code component's
    id, and :class:`UnboundProfile` when no binding covers ``agent`` and the
    caller's default connection does not fill the slot.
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
    target = get_connections_service().target(
        connection_id, agent_id=agent_id, run_id=run_id
    )
    _touch_last_used(connection_id)
    return Resolved(target, via)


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
