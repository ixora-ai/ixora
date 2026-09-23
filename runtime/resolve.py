"""Resolve the connection one IBM i tool call runs on.

A call's profile slot comes from the calling agent object — its stored
definition — never from ``run_context.dependencies``, which a caller can
override through the run form (DECISIONS #13):
``dependencies["ibmi_tool_profiles"][tool]`` for a YAML tool, else
``dependencies["ibmi_default_profile"]``, else ``default`` — unless the agent
declares its own profiles (``ibmi_profiles``) and none of them is the tool's:
then the tool has no slot and does not run.

The slot's binding must cover the object that calls (:mod:`runtime.bindings`):
a stored agent must run the surface its connection's owner bound — not another
version (a pinned run, a team pinning an older member, a run that started
before an apply) — and a code component's id must not also name a stored
component, which could otherwise run its own tools on the code component's
binding.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from sqlalchemy import func, update

from connections.service import ConnectionTarget, get_connections_service
from db.engine import get_engine
from db.tables import connections
from runtime.agents import code_components, loaded_surface, stored_component_exists
from runtime.bindings import DEFAULT_SLOT, bind_command, get_bindings_service

# ``connections.last_used_at`` is written at most this often per connection.
TOUCH_INTERVAL_SECONDS = 300.0
_last_touched: dict[UUID, float] = {}


class UnboundProfile(Exception):
    """The agent's profile slot for this call has no connection bound, or its
    binding does not cover the definition that calls."""

    def __init__(
        self, agent_id: str, slot: str, command: str, *, stale: bool = False
    ) -> None:
        self.agent_id = agent_id
        self.slot = slot
        why = (
            "was bound to another definition of the agent (its tools changed "
            "since, or this run uses a version other than the current one)"
            if stale
            else "is not bound"
        )
        super().__init__(f"{agent_id}: profile '{slot}' {why}. Run: {command}")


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


def resolve_target(
    agent: Any, tool_name: str | None, *, run_id: str | None = None
) -> ConnectionTarget:
    """The connection bound to the slot ``tool_name`` runs under on ``agent``.

    Raises :class:`NoProfile` when the tool has no slot on the agent,
    :class:`ShadowedAgent` when a stored component shares a code component's
    id, and :class:`UnboundProfile` when its slot has no binding that covers
    ``agent``.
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
    if binding is None or stale:
        slots = bindings.slots(agent_id)
        names = [s.name for s in slots] if slots else [slot]
        command = bind_command(agent_id, names, [slot])
        raise UnboundProfile(agent_id, slot, command, stale=stale)
    target = get_connections_service().target(
        binding.connection_id, agent_id=agent_id, run_id=run_id
    )
    _touch_last_used(binding.connection_id)
    return target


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
