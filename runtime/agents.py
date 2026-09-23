"""Where an agent's definition lives: in code, or in a stored agno component.

Code-defined agents and teams come from the deployment AgentOS serves. They are
registered once at startup (:func:`register_code_components`) together with the
model the code built them with and whether they carry the IBM i toolkit. Team
members and the agents behind workflow steps are registered too: each runs its
own tools, so each has its own profile slot. Stored agents (manifest or Studio)
are agno components; :func:`stored_agent` reads the version that runs.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from agno.agent import Agent
from agno.db.base import ComponentType
from agno.team import Team
from agno.utils.string import generate_id_from_name

from db.session import get_postgres_db


@dataclass(frozen=True)
class CodeComponent:
    """A code-defined agent or team (the live object AgentOS serves)."""

    obj: Agent | Team
    # The model the code built it with, restored when an override is cleared.
    default_model: Any
    carries_ibmi: bool


_code_components: dict[str, list[CodeComponent]] = {}


def register_code_components(
    agents: Iterable[Any], teams: Iterable[Any], workflows: Iterable[Any]
) -> None:
    """Record every agent and team a deployment runs, keyed by id.

    Idempotent per object: ``multi_main`` builds one AgentOS per instance from
    the same module-level components.
    """
    from agents.tools.ibmi import IBMiToolkit

    for obj in _walk([*agents, *teams, *workflows], set()):
        component_id = obj.id or (generate_id_from_name(obj.name) if obj.name else None)
        if not component_id:
            continue
        registered = _code_components.setdefault(component_id, [])
        if any(entry.obj is obj for entry in registered):
            continue
        tools = obj.tools if isinstance(obj.tools, list) else []
        registered.append(
            CodeComponent(
                obj=obj,
                default_model=obj.model,
                carries_ibmi=any(isinstance(t, IBMiToolkit) for t in tools),
            )
        )


def code_components(agent_id: str) -> list[CodeComponent]:
    """The live code-defined components with this id (empty when none)."""
    return list(_code_components.get(agent_id, ()))


def _walk(nodes: Iterable[Any], seen: set[int]) -> Iterator[Agent | Team]:
    """Every agent and team reachable from ``nodes``: team members and the
    agents and teams behind workflow steps, conditions, loops, and routers."""
    for node in nodes:
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, Agent | Team):
            yield node
        for attr in ("members", "steps", "else_steps", "choices"):
            children = getattr(node, attr, None)
            if isinstance(children, list | tuple):
                yield from _walk(children, seen)
        for attr in ("agent", "team"):
            child = getattr(node, attr, None)
            if isinstance(child, Agent | Team):
                yield from _walk([child], seen)


@dataclass(frozen=True)
class StoredAgent:
    """A stored agent component and the config version that runs."""

    id: str
    name: str | None
    version: int | None
    label: str | None
    config: dict[str, Any]
    # ``metadata.ixora`` written by manifest apply ({} for Studio agents).
    ixora: dict[str, Any]

    @property
    def from_manifest(self) -> bool:
        return self.ixora.get("managed_by") == "manifest"

    @property
    def carries_ibmi(self) -> bool:
        from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME

        return any(
            isinstance(tool, dict) and tool.get("toolkit") == IBMI_TOOLKIT_NAME
            for tool in self.config.get("tools") or []
        )


def stored_agent(agent_id: str) -> StoredAgent | None:
    """The stored agent ``agent_id`` with its current version (current
    published, else latest draft), or ``None`` when there is no such agent."""
    db = get_postgres_db()
    component = db.get_component(agent_id, component_type=ComponentType.AGENT)
    if component is None:
        return None
    row = db.get_config(agent_id) or {}
    config = row.get("config") or {}
    return StoredAgent(
        id=agent_id,
        name=component.get("name") or config.get("name"),
        version=row.get("version"),
        label=row.get("label"),
        config=config,
        ixora=ixora_metadata(config, component.get("metadata")),
    )


def ixora_metadata(
    config: dict[str, Any], component_metadata: Any = None
) -> dict[str, Any]:
    """A stored agent's ``metadata.ixora``: its config version's, else the
    component row's; ``{}`` when neither carries one."""
    for metadata in (config.get("metadata"), component_metadata):
        ixora = metadata.get("ixora") if isinstance(metadata, dict) else None
        if isinstance(ixora, dict):
            return ixora
    return {}
