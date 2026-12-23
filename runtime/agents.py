"""Where an agent's definition lives: in code, or in a stored agno component.

Code-defined agents and teams come from the deployment AgentOS serves. They are
registered once at startup (:func:`register_code_components`) together with the
model the code built them with. Team members and the agents behind workflow
steps are registered too: each runs its own tools. Only the top-level ones
(:func:`served_components`) are what agno serves at ``/agents/{id}`` and
``/teams/{id}`` ahead of a stored row with the id. Stored agents (manifest or
Studio) are agno components; :func:`stored_agent` reads the version that runs.

A stored agent's *surface* (:func:`definition_surface`) fingerprints what it can
run on IBM i and where else it can send what it reads. agno stamps every agent
it loads from the store with the surface of the config it was built from
(``app._agent_load``).

An agent's *owner* is agno's ``components.user_id``: who created it (manifest
apply stamps the creator). Changing a stored agent — apply, rollback, its
default model — follows agno's rule (:func:`require_owner`): its owner or an
admin. A code-defined agent, and a stored one with no owner, change only by
an admin.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping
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
# The ``dependencies`` key agno-loaded agents carry their surface under.
SURFACE_KEY = "ixora_surface"
# The ``dependencies`` key ``app._agent_load`` sets on every agent agno loads
# from the store: whether a manifest defines the loaded config.
MANIFEST_KEY = "ixora_manifest"
# The ``dependencies`` key ``app._agent_load`` sets on every team agno loads
# from the store, replacing any value the config carries.
STORED_TEAM_KEY = "ixora_stored_team"
# agno Agent and Team config keys a stored component never carries. A stored
# ``filesystem`` roots the agent's files at any host path or database schema
# the config names, and ``save_response_to_file`` writes each response to any
# host path: either lets a run write a file the API runs at its next start.
# ``offload_tool_results`` would build agno's plain ``ResultStore``, whose
# payloads miss the run's own sensitive values: a manifest's ``offload`` turns
# offloading on instead (``filesystems.offload``, through
# ``dependencies.offload``). The definition guard refuses them on
# write, the manifest compiler in ``options``, and agno's load drops them
# (``app._agent_load``). A stored ``db`` may only name the OS database
# (:func:`db_divergence`).
REFUSED_CONFIG_KEYS = ("filesystem", "offload_tool_results", "save_response_to_file")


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
    # ``agents`` or ``teams`` for a top-level one of the deployment, which
    # agno serves at ``/{served}/{id}`` ahead of a stored row with the id
    # (agno's ``get_agent_by_id`` / ``get_team_by_id`` match only the lists
    # passed to ``AgentOS``); None for a team member or the agent or team
    # behind a workflow step, which agno does not serve there.
    served: str | None = None

    @property
    def carries_ibmi(self) -> bool:
        """Whether its tools, or those of an agent or team it runs (a team's
        members, at any depth), include ``IBMiToolkit``. Such a component has
        no connection to run IBM i calls on (:class:`runtime.resolve.
        AgentNeedsConversion`)."""
        from agents.tools.ibmi import IBMiToolkit

        for obj in _walk([self.obj], set()):
            tools = getattr(obj, "tools", None)
            if isinstance(tools, list) and any(
                isinstance(t, IBMiToolkit) for t in tools
            ):
                return True
        return False


_code_components: dict[str, list[CodeComponent]] = {}
# agno's ``list_components`` page size when every stored agent is listed.
_COMPONENT_PAGE = 1000


def _component_id(obj: Any) -> str | None:
    """The id AgentOS serves a code-defined agent, team, or workflow under."""
    name = getattr(obj, "name", None)
    return obj.id or (generate_id_from_name(name) if name else None)


def register_code_components(
    agents: Iterable[Any], teams: Iterable[Any], workflows: Iterable[Any]
) -> None:
    """Record every agent and team a deployment runs, keyed by id: the
    top-level ones, team members, and the agents and teams behind workflow
    steps.

    Idempotent per object: several AgentOS apps built in one process from the
    same module-level components record them more than once.
    """
    agents, teams = list(agents), list(teams)
    served = {id(a): "agents" for a in agents if isinstance(a, Agent)}
    served.update({id(t): "teams" for t in teams if isinstance(t, Team)})
    for obj in _walk([*agents, *teams, *workflows], set()):
        component_id = _component_id(obj)
        if not component_id:
            continue
        components = _code_components.setdefault(component_id, [])
        if any(entry.obj is obj for entry in components):
            continue
        components.append(
            CodeComponent(obj=obj, default_model=obj.model, served=served.get(id(obj)))
        )


def code_components(agent_id: str) -> list[CodeComponent]:
    """The live code-defined components with this id (empty when none)."""
    return list(_code_components.get(agent_id, ()))


def served_components(kind: str, component_id: str) -> list[CodeComponent]:
    """The top-level code-defined agents (``kind`` ``agents``) or teams
    (``teams``) with this id: what agno serves at ``/{kind}/{component_id}``
    ahead of a stored row with it. Empty for any other kind, and for a team
    member or step agent, which agno does not serve there."""
    return [c for c in code_components(component_id) if c.served == kind]


def all_code_components() -> list[CodeComponent]:
    """Every registered code-defined agent and team."""
    return [c for components in _code_components.values() for c in components]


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


def stored_components(
    user_id: str | None, exclude: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """The component rows of the stored agents ``GET /agents`` lists for
    ``user_id`` (agno's ``get_scoped_user_id``: ``None`` for an admin), by id
    in its order, without the ``exclude`` ids: agno's ``list_components`` a
    page at a time."""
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
    return components


def stored_agents(components: Mapping[str, Mapping[str, Any]]) -> list[StoredAgent]:
    """The agents of these component rows (:func:`stored_components`) with
    their current versions, read in one query (:func:`current_configs`). As in
    ``GET /agents``, a component with no current config is left out."""
    configs = current_configs(get_postgres_db(), list(components))
    return [
        _stored(agent_id, component, config)
        for agent_id, component in components.items()
        if (config := configs.get(agent_id)) is not None
        and config.get("config") is not None
    ]


def file_markers(user_id: str | None) -> list[tuple[str, dict[str, Any]]]:
    """The id of every agent ``user_id`` may see that attaches file systems,
    with the ``dependencies.filesystem`` part of its config: the database
    reads only that part of each config."""
    rows = current_configs(
        get_postgres_db(),
        list(components := stored_components(user_id, exclude=())),
        lambda config: config["dependencies"]["filesystem"],
    )
    return [
        (agent_id, {"dependencies": {"filesystem": rows[agent_id]["config"]}})
        for agent_id in components
        if agent_id in rows and rows[agent_id]["config"]
    ]


def current_configs(
    db: Any,
    component_ids: list[str],
    config: Callable[[Any], Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """agno's ``get_config(component_id)`` for many components in one query:
    the current version when one is set (none when it is tombstoned), else
    the latest version that is not. agno reads them one at a time, so this
    queries its tables through its own handles (``_get_table``). ``config``
    maps the ``config`` column to what to read of it (default: all)."""
    if not component_ids:
        return {}
    configs = db._get_table(table_type="component_configs")
    components = db._get_table(table_type="components")
    if configs is None or components is None:
        return {}
    columns = [
        config(c).label(c.name) if config is not None and c.name == "config" else c
        for c in configs.c
    ]
    query = (
        select(*columns)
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


def definition_surface(config: Mapping[str, Any]) -> str:
    """Fingerprint of what a stored agent config can run on IBM i, and where
    else it can send what it reads there.

    Its tool names, its ``ibmi_*`` dependencies — the YAML tools with their
    statements, the toolsets, and the source each tool runs on — and its
    toolkits (external MCP servers: each one's id, scope, owner for a personal
    one, and the manifest's filters), but not its instructions or model:
    changing those changes neither what SQL can run nor where its results
    can go. Its file systems (``filesystem``: the Company files and its store) are in it when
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
        "ibmi": {key: value for key, value in deps.items() if key.startswith("ibmi_")},
        "toolkits": deps.get("toolkits", []),
    }
    # Company files and a shared store publish what the agent writes to other
    # people on the instance. Only when set.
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
    ``toolkits`` marker), by name. While it uses any, an override of the
    agent's connection does not apply: a caller's IBM i data would reach a
    host only the toolkit's owner approved."""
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
