"""Resolve the connection one IBM i tool call runs on.

A call's profile slot comes from the calling agent object — its stored
definition — never from ``run_context.dependencies``, which a caller can
override through the run form (DECISIONS #13):
``dependencies["ibmi_tool_profiles"][tool]`` for a YAML tool, else
``dependencies["ibmi_default_profile"]``, else ``default`` — unless the agent
declares its own profiles (``ibmi_profiles``) and none of them is the tool's:
then the tool has no slot and does not run.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from sqlalchemy import func, update

from connections.service import ConnectionTarget, get_connections_service
from db.engine import get_engine
from db.tables import connections
from runtime.bindings import DEFAULT_SLOT, get_bindings_service

# ``connections.last_used_at`` is written at most this often per connection.
TOUCH_INTERVAL_SECONDS = 300.0
_last_touched: dict[UUID, float] = {}


class UnboundProfile(Exception):
    """The agent's profile slot for this call has no connection bound."""

    def __init__(self, agent_id: str, slot: str) -> None:
        self.agent_id = agent_id
        self.slot = slot
        super().__init__(
            f"{agent_id}: profile '{slot}' is not bound. "
            f"Run: ixora agents bind {agent_id} {slot}=<connection>"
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
    return None if isinstance(declared, dict) and declared else DEFAULT_SLOT


def resolve_target(
    agent: Any, tool_name: str | None, *, run_id: str | None = None
) -> ConnectionTarget:
    """The connection bound to the slot ``tool_name`` runs under on ``agent``.

    Raises :class:`NoProfile` when the tool has no slot on the agent and
    :class:`UnboundProfile` when its slot has no binding.
    """
    agent_id = str(agent.id)
    slot = tool_slot(agent, tool_name)
    if slot is None:
        raise NoProfile(agent_id, tool_name)
    connection_id = get_bindings_service().connection_id(agent_id, slot)
    if connection_id is None:
        raise UnboundProfile(agent_id, slot)
    target = get_connections_service().target(
        connection_id, agent_id=agent_id, run_id=run_id
    )
    _touch_last_used(connection_id)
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
