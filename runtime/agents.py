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

The load also stamps the principal who applied the loaded version
(``metadata.ixora.applied_by``, written by manifest apply). An agent is
*covered* for a principal — its unbound slots may run on that principal's
default connection — when it is code-defined, or when that principal applied
the definition that runs (:func:`covered`).

An agent's *owner* is agno's ``components.user_id``: who created it (manifest
apply stamps the creator). Changing a stored agent — apply, rollback, its
default model — follows agno's rule (:func:`require_owner`): its owner or an
admin. A code-defined agent, and a stored one with no owner, change only by
an admin.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from agno.agent import Agent
from agno.agent._storage import is_learning_reference
from agno.db.base import DELETED_CONFIG_STAGE, ComponentType
from agno.db.utils import with_current_goals_table
from agno.team import Team
from agno.utils.string import generate_id_from_name
from sqlalchemy import or_, select

from db.session import get_postgres_db

# ``metadata.ixora.managed_by`` of a component that a manifest defines.
MANAGED_BY = "manifest"
# The ``dependencies`` keys agno-loaded agents carry their surface, and the
# principal who applied the loaded version, under.
SURFACE_KEY = "ixora_surface"
AUTHOR_KEY = "ixora_applied_by"
# The ``dependencies`` key ``app._agent_load`` sets on every agent agno loads
# from the store: whether a manifest defines the loaded config.
MANIFEST_KEY = "ixora_manifest"
# The ``dependencies`` key ``app._agent_load`` sets on every team agno loads
# from the store, replacing any value the config carries.
STORED_TEAM_KEY = "ixora_stored_team"
# The built-in IBM i team and the other code components of the ibmi-core
# pack run on this source of this catalog agent (``catalog/ibmi-agent``),
# once an admin has applied it (:func:`sources.service.builtin_connection`).
BUILTIN_AGENT = "ibmi-agent"
BUILTIN_SOURCE = "system"
BUILTIN_TEAM = "ibmi-team"
# agno Agent and Team config keys a stored component never carries. A stored
# ``filesystem`` roots the agent's files at any host path or database schema
# the config names, and ``save_response_to_file`` writes each response to any
# host path: either lets a run write a file the API runs at its next start.
# ``offload_tool_results`` writes tool output through the database engine,
# past the masking of ``db.redacted``. The definition guard refuses them on
# write, the manifest compiler in ``options``, and agno's load drops them
# (``app._agent_load``). A stored ``db`` may only name the OS database
# (:func:`db_divergence`).
REFUSED_CONFIG_KEYS = ("filesystem", "offload_tool_results", "save_response_to_file")
# Slot declarations: their names and what each slot needs are guidance, not
# what runs. The one thing they decide about where a tool runs, whether a tool
# with no profile has a slot at all (:func:`unslotted_tools`), is in the
# surface on its own.
_NOT_SURFACE = frozenset({"ibmi_profiles"})


def learning_refused(config: Mapping[str, Any]) -> bool:
    """Whether a stored config's ``learning`` is a value no stored agent or
    team carries: anything but absent, a bool, or a reference to a learning
    machine of the instance (``{"name": <str>}``). agno rebuilds any other
    dict as an inline machine, importing each store's ``schema`` by the path
    it names (``LearningMachine.from_dict``). The definition guard refuses it
    on write, and agno's load drops it (``app._agent_load``)."""
    value = config.get("learning")
    return not (
        value is None or isinstance(value, bool) or is_learning_reference(value)
    )


def db_divergence(db_config: Mapping[str, Any]) -> list[str]:
    """The keys on which a stored config's ``db`` differs from the OS
    database's serialized form, sorted; empty when it names that database.

    Every stored agent, team and workflow runs on the OS database. agno would
    build a ``db`` with its own ``db_url``, ``db_file``, ``type``, schema, id
    or table names as a fresh engine, past the masking of ``db.redacted``. The
    definition guard refuses such a ``db`` on write, and agno's load runs the
    component on the OS database whatever it names (``app._agent_load``).
    """
    db = get_postgres_db()
    expected = db.to_dict()
    # agno 3.2 serializes the deprecated metrics_table only when it was
    # renamed; agno 3.1 always did, so a 3.1-stored block names it.
    expected.setdefault("metrics_table", db.metrics_table_name)
    # agno 3.2 named the Goals table under "products_table"; agno reads a
    # 3.2-stored block with this same normalizer.
    stored = with_current_goals_table(dict(db_config))
    return sorted(
        key
        for key, value in stored.items()
        if value is not None and expected.get(key) != value
    )


@dataclass(frozen=True)
class CodeComponent:
    """A code-defined agent or team (the live object AgentOS serves)."""

    obj: Agent | Team
    # The model the code built it with. Clearing an override restores it, or
    # the current platform default when the code built it from the default
    # (``runtime.models.code_model``).
    default_model: Any
    carries_ibmi: bool


_code_components: dict[str, list[CodeComponent]] = {}
_code_workflows: dict[str, list[Any]] = {}
# The team-member copy of a built-in agent has no id of its own, so agno
# serves it under one derived from its name (``ibm-i-agent``): by that id, the
# agent it copies (``ibmi-agent``), whose approval mode it runs with.
_team_member_of: dict[str, str] = {}
# agno's ``list_components`` page size when every stored agent is listed.
_COMPONENT_PAGE = 100


def _component_id(obj: Any) -> str | None:
    """The id AgentOS serves a code-defined agent, team, or workflow under."""
    name = getattr(obj, "name", None)
    return obj.id or (generate_id_from_name(name) if name else None)


def _carries_ibmi(obj: Agent | Team) -> bool:
    from agents.tools.ibmi import IBMiToolkit

    tools = obj.tools if isinstance(obj.tools, list) else []
    return any(isinstance(t, IBMiToolkit) for t in tools)


def register_code_components(
    agents: Iterable[Any], teams: Iterable[Any], workflows: Iterable[Any]
) -> None:
    """Record every agent and team a deployment runs, keyed by id, and each
    workflow, so the agents it runs can be found.

    Idempotent per object: several AgentOS apps built in one process from the
    same module-level components record them more than once.
    """
    for workflow in workflows:
        workflow_id = _component_id(workflow)
        if workflow_id:
            registered = _code_workflows.setdefault(workflow_id, [])
            if not any(entry is workflow for entry in registered):
                registered.append(workflow)
    for obj in _walk([*agents, *teams, *workflows], set()):
        component_id = _component_id(obj)
        if not component_id:
            continue
        components = _code_components.setdefault(component_id, [])
        if any(entry.obj is obj for entry in components):
            continue
        components.append(
            CodeComponent(
                obj=obj, default_model=obj.model, carries_ibmi=_carries_ibmi(obj)
            )
        )


def team_member_of(member: Agent, agent_id: str) -> Agent:
    """Record ``member`` as the team-member copy of the code-defined agent
    ``agent_id``; returns ``member``."""
    member_id = _component_id(member)
    if member_id:
        _team_member_of[member_id] = agent_id
    return member


def copied_agent(agent_id: str) -> str | None:
    """The agent a team-member copy (by its id) was made from, else ``None``."""
    return _team_member_of.get(agent_id)


def code_components(agent_id: str) -> list[CodeComponent]:
    """The live code-defined components with this id (empty when none)."""
    return list(_code_components.get(agent_id, ()))


def all_code_components() -> list[CodeComponent]:
    """Every registered code-defined agent and team."""
    return [c for components in _code_components.values() for c in components]


def code_ibmi_runners(kind: str, component_id: str) -> list[str] | None:
    """The ids of the agents and teams carrying the IBM i toolkit that a
    code-defined team (``kind="teams"``, itself included: a team leader's own
    tools run on the team's slot) or workflow (``kind="workflows"``) runs.

    ``None`` when no code-defined component of that kind has the id: a stored
    team or workflow names its members by reference, resolved only when it runs.
    """
    if kind == "teams":
        roots: list[Any] = [
            c.obj for c in code_components(component_id) if isinstance(c.obj, Team)
        ]
    elif kind == "workflows":
        roots = list(_code_workflows.get(component_id, ()))
    else:
        return None
    if not roots:
        return None
    ids: list[str] = []
    for obj in _walk(roots, set()):
        runner = _component_id(obj)
        if runner and _carries_ibmi(obj) and runner not in ids:
            ids.append(runner)
    return ids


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


class ConnectionRequired(Exception):
    """The built-in IBM i team has no connection: the catalog agent
    ``ibmi-agent`` is not applied, or has no ibmi source ``system``."""

    def __init__(self) -> None:
        super().__init__(
            "The built-in IBM i team runs on the connection of agent ibmi-agent, "
            "which is not applied. An admin applies it with: ixora agents apply "
            "--catalog ibmi-agent --connection system=<connection>"
        )


class NotAgentOwner(PermissionError):
    """Only the agent's owner or an admin may change it (HTTP 403 ``not_agent_owner``)."""


def require_owner(agent_id: str, owner: str | None, scoped_user_id: str | None) -> None:
    """Refuse a change to the agent unless the caller owns it: agno's
    ``_require_write_ownership`` rule, answered as :class:`NotAgentOwner`.

    ``scoped_user_id`` is agno's ``get_scoped_user_id(request)``: ``None`` for
    an admin (or with user isolation off), who may change any agent; else the
    caller's identity (``sa:<name>`` for a service account). An agent with no
    owner — code-defined, or stored without one — is shared: admin-only.
    """
    if scoped_user_id is None:
        return
    if owner is None:
        raise NotAgentOwner(
            f"{agent_id} is shared (it has no owner): only an admin may change it"
        )
    if owner != scoped_user_id:
        raise NotAgentOwner(
            f"{agent_id} is owned by {owner}: only its owner or an admin may change it"
        )


@dataclass(frozen=True)
class StoredAgent:
    """A stored agent component and the config version that runs."""

    id: str
    name: str | None
    version: int | None
    config: dict[str, Any]
    # ``metadata.ixora`` written by manifest apply ({} for Studio agents).
    ixora: dict[str, Any]
    # agno's ``components.user_id``: who created it; ``None`` when shared.
    owner: str | None = None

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

    @property
    def applied_by(self) -> str | None:
        """Who applied the version that runs: its config's own stamp only —
        agno projects a component row's metadata, never the other way."""
        author = ixora_metadata(self.config).get("applied_by")
        return author if isinstance(author, str) else None


def stored_agent(agent_id: str, user_id: str | None = None) -> StoredAgent | None:
    """The stored agent ``agent_id`` with its current version (current
    published, else latest draft), or ``None`` when there is no such agent.

    ``user_id`` is agno's ``get_scoped_user_id``: when set, ``None`` also for
    an agent that caller may not see under agno's catalog rule (another
    caller's draft). ``None`` reads unscoped (an admin, or the server)."""
    db = get_postgres_db()
    component = db.get_component(
        agent_id, component_type=ComponentType.AGENT, user_id=user_id
    )
    if component is None:
        return None
    return _stored(agent_id, component, db.get_config(agent_id))


def stored_agents(user_id: str | None, exclude: Iterable[str]) -> list[StoredAgent]:
    """The stored agents ``GET /agents`` lists for ``user_id`` (agno's
    ``get_scoped_user_id``: ``None`` for an admin), in its order, without the
    ``exclude`` ids: agno's ``list_components`` a page at a time, then the
    current version of each in one query (:func:`_current_configs`). As in
    ``GET /agents``, a component with no current config is left out."""
    db = get_postgres_db()
    excluded = set(exclude)
    components: dict[str, dict[str, Any]] = {}
    scanned = 0
    while True:
        page, total = db.list_components(
            component_type=ComponentType.AGENT,
            exclude_component_ids=excluded or None,
            user_id=user_id,
            limit=_COMPONENT_PAGE,
            offset=scanned,
        )
        scanned += len(page)
        for row in page:
            components.setdefault(row["component_id"], row)
        if not page or scanned >= total:
            break
    configs = _current_configs(db, list(components))
    return [
        _stored(agent_id, component, config)
        for agent_id, component in components.items()
        if (config := configs.get(agent_id)) is not None
        and config.get("config") is not None
    ]


def _current_configs(db: Any, component_ids: list[str]) -> dict[str, dict[str, Any]]:
    """agno's ``get_config(component_id)`` for many components in one query:
    the current version when one is set (none when it is tombstoned), else
    the latest version that is not. agno reads them one at a time, so this
    queries its tables through its own handles (``_get_table``)."""
    if not component_ids:
        return {}
    configs = db._get_table(table_type="component_configs")
    components = db._get_table(table_type="components")
    if configs is None or components is None:
        return {}
    query = (
        select(configs)
        .join(components, components.c.component_id == configs.c.component_id)
        .where(
            configs.c.component_id.in_(component_ids),
            components.c.deleted_at.is_(None),
            configs.c.stage != DELETED_CONFIG_STAGE,
            or_(
                components.c.current_version.is_(None),
                configs.c.version == components.c.current_version,
            ),
        )
        .order_by(configs.c.component_id, configs.c.version.desc())
        .distinct(configs.c.component_id)
    )
    with db.Session() as session:
        return {
            row["component_id"]: dict(row) for row in session.execute(query).mappings()
        }


def _stored(
    agent_id: str, component: Mapping[str, Any], row: Mapping[str, Any] | None
) -> StoredAgent:
    """A stored agent from its component row and its current config row."""
    row = row or {}
    config = row.get("config") or {}
    return StoredAgent(
        id=agent_id,
        name=component.get("name") or config.get("name"),
        version=row.get("version"),
        config=config,
        ixora=ixora_metadata(config, component.get("metadata")),
        owner=component.get("user_id"),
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


def unslotted_tools(dependencies: Mapping[str, Any]) -> bool:
    """Whether a config's slot declarations leave its built-in tools, and each
    YAML tool it maps to no profile, without a slot: it declares
    ``ibmi_profiles`` and sets no ``ibmi_default_profile``. Without the
    declarations those tools run under ``default``
    (:func:`runtime.resolve.tool_slot`)."""
    declared = dependencies.get("ibmi_profiles")
    default = dependencies.get("ibmi_default_profile")
    return (
        isinstance(declared, list)
        and bool(declared)
        and not (isinstance(default, str) and default)
    )


def definition_surface(config: Mapping[str, Any]) -> str:
    """Fingerprint of what a stored agent config can run on IBM i, and where
    else it can send what it reads there.

    Its tool names, its ``ibmi_*`` dependencies — the YAML tools with their
    statements, the toolsets, and the slot each tool runs under — and its
    toolkits (external MCP servers: each one's id, scope, owner for a personal
    one, and the manifest's filters), but not the slot declarations,
    instructions, or model: changing those changes neither what SQL can run on
    a bound connection nor where its results can go. The declarations do
    decide one thing about where a tool runs: when they leave tools without a
    slot (:func:`unslotted_tools`), dropping them moves those tools onto the
    ``default`` slot's binding. That case alone adds an ``unslotted`` key, so
    every other definition keeps the surface its bindings recorded. Its file
    systems (``filesystem``: the Company files and its store) are in it when
    set: what the agent writes there, others on the instance read. So are an
    ixora/v3 agent's Toolbox sources and tools (``toolbox``), when it has any.
    """
    tools = config.get("tools")
    dependencies = config.get("dependencies")
    deps = dependencies if isinstance(dependencies, dict) else {}
    surface: dict[str, Any] = {
        "tools": sorted(
            str(tool.get("name") if isinstance(tool, dict) else tool)
            for tool in (tools if isinstance(tools, list) else [])
        ),
        "ibmi": {
            key: value
            for key, value in deps.items()
            if key.startswith("ibmi_") and key not in _NOT_SURFACE
        },
        "toolkits": deps.get("toolkits", []),
    }
    if unslotted_tools(deps):
        surface["unslotted"] = True
    # Company files and a shared store publish what the agent writes to other
    # people on the instance. Only when set, so an agent without file systems
    # keeps the surface its bindings recorded.
    if deps.get("filesystem"):
        surface["filesystem"] = deps["filesystem"]
    # An ixora/v3 agent's Toolbox sources, tools and prebuilt collections
    # (``${NAME}`` references, never values). Only when set, as above.
    if deps.get("toolbox"):
        surface["toolbox"] = deps["toolbox"]
    canonical = json.dumps(surface, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def personal_toolkits(dependencies: Any) -> list[str]:
    """The personal toolkits a config's ``dependencies`` use (its compiled
    ``toolkits`` marker), by name. While it uses any, a binding's override
    does not apply: a caller's IBM i data would reach a host only the
    toolkit's owner approved."""
    refs = dependencies.get("toolkits") if isinstance(dependencies, Mapping) else None
    return [
        str(ref.get("name"))
        for ref in (refs if isinstance(refs, list) else [])
        if isinstance(ref, Mapping) and ref.get("scope") == "personal"
    ]


def _stamped(agent: Any, key: str) -> str | None:
    """A load stamp: only an agent carries one. The load hook stamps agent
    loads only (a team gets :data:`STORED_TEAM_KEY` alone), so a stored
    team's other ``dependencies`` are its config's, as whoever wrote the
    config set them."""
    if not isinstance(agent, Agent):
        return None
    dependencies = getattr(agent, "dependencies", None)
    value = dependencies.get(key) if isinstance(dependencies, dict) else None
    return value if isinstance(value, str) else None


def loaded_surface(agent: Any) -> str | None:
    """The surface stamped on an agent agno loaded from the store, else ``None``."""
    return _stamped(agent, SURFACE_KEY)


def loaded_from_manifest(agent: Any) -> bool:
    """Whether agno loaded this agent from a stored config a manifest
    defines (the load stamp, never the agent's metadata)."""
    if not isinstance(agent, Agent):
        return False
    dependencies = getattr(agent, "dependencies", None)
    return isinstance(dependencies, dict) and dependencies.get(MANIFEST_KEY) is True


def loaded_author(agent: Any) -> str | None:
    """Who applied the version an agent agno loaded from the store was built
    from, else ``None`` (a Studio agent, or an object agno did not load)."""
    return _stamped(agent, AUTHOR_KEY)


def covered(code: bool, author: str | None, principal_name: str | None) -> bool:
    """Whether a principal's default connection may run the agent's unbound
    slots: a code-defined agent (shipped with the instance), or a definition
    that principal applied. Running someone else's definition under your own
    password takes an explicit binding."""
    return principal_name is not None and (code or author == principal_name)
