"""Where an agent's definition lives: in code, or in a stored agno component.

Code-defined agents and teams come from the deployment AgentOS serves. They are
registered once at startup (:func:`register_code_components`) together with the
model the code built them with and whether they carry the IBM i toolkit. Team
members and the agents behind workflow steps are registered too: each runs its
own tools, so each has its own profile slot. Stored agents (manifest or Studio)
are agno components; :func:`stored_agent` reads the version that runs.

A stored agent's *surface* (:func:`definition_surface`) fingerprints what it can
run on IBM i. A binding records the surface its connection's owner consented
to, and agno stamps every agent it loads from the store with the surface of
the config it was built from (``app._agent_load``), so a tool call can tell
whether the object running is the definition the binding covers.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from agno.agent import Agent
from agno.db.base import ComponentType
from agno.team import Team
from agno.utils.string import generate_id_from_name

from db.session import get_postgres_db

# ``metadata.ixora.managed_by`` of a component that a manifest defines.
MANAGED_BY = "manifest"
# The ``dependencies`` key agno-loaded agents carry their surface under.
SURFACE_KEY = "ixora_surface"
# Slot declarations: what a slot needs is guidance, not what runs.
_NOT_SURFACE = frozenset({"ibmi_profiles"})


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
        return self.ixora.get("managed_by") == MANAGED_BY

    @property
    def carries_ibmi(self) -> bool:
        from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME

        return any(
            isinstance(tool, dict) and tool.get("toolkit") == IBMI_TOOLKIT_NAME
            for tool in self.config.get("tools") or []
        )

    @property
    def surface(self) -> str:
        return definition_surface(self.config)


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
    config: Mapping[str, Any], component_metadata: Any = None
) -> dict[str, Any]:
    """A stored agent's ``metadata.ixora``: its config version's, else the
    component row's; ``{}`` when neither carries one."""
    for metadata in (config.get("metadata"), component_metadata):
        ixora = metadata.get("ixora") if isinstance(metadata, dict) else None
        if isinstance(ixora, dict):
            return ixora
    return {}


def is_manifest_managed(metadata: Any) -> bool:
    """Whether a component's (or config's) ``metadata`` says a manifest defines it."""
    return ixora_metadata({"metadata": metadata}).get("managed_by") == MANAGED_BY


def stored_component_exists(component_id: str) -> bool:
    """Whether a live (not archived) stored component of any type has this id."""
    return get_postgres_db().get_component(component_id) is not None


def definition_surface(config: Mapping[str, Any]) -> str:
    """Fingerprint of what a stored agent config can run on IBM i.

    Its tool names and its ``ibmi_*`` dependencies — the YAML tools with their
    statements, the toolsets, and the slot each tool runs under — but not the
    slot declarations, instructions, or model: changing those does not change
    what SQL can run on a bound connection.
    """
    tools = config.get("tools")
    dependencies = config.get("dependencies")
    deps = dependencies if isinstance(dependencies, dict) else {}
    surface = {
        "tools": sorted(
            str(tool.get("name") if isinstance(tool, dict) else tool)
            for tool in (tools if isinstance(tools, list) else [])
        ),
        "ibmi": {
            key: value
            for key, value in deps.items()
            if key.startswith("ibmi_") and key not in _NOT_SURFACE
        },
    }
    canonical = json.dumps(surface, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def loaded_surface(agent: Any) -> str | None:
    """The surface stamped on an agent agno loaded from the store, else ``None``."""
    dependencies = getattr(agent, "dependencies", None)
    surface = dependencies.get(SURFACE_KEY) if isinstance(dependencies, dict) else None
    return surface if isinstance(surface, str) else None
