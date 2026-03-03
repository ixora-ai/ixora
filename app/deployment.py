"""Deployment selection for AgentOS components.

This module allows administrators to choose which agents, teams, and workflows
are deployed, while automatically resolving dependencies.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

ComponentKind = Literal["agents", "teams", "workflows", "knowledge"]


@dataclass(frozen=True)
class ComponentRef:
    """Reference to another component in the registry."""

    kind: ComponentKind
    key: str


@dataclass(frozen=True)
class ComponentSpec:
    """Registry metadata for a deployable component."""

    key: str
    module: str
    attr: str
    dependencies: tuple[ComponentRef, ...] = ()


@dataclass(frozen=True)
class DeploymentPlan:
    """Resolved component keys after dependency expansion."""

    selected_keys: dict[ComponentKind, list[str]]
    include_dependencies: bool
    source_path: Path | None = None


@dataclass(frozen=True)
class DeploymentSelection:
    """Loaded component objects ready for AgentOS."""

    agents: list[Any]
    teams: list[Any]
    workflows: list[Any]
    knowledge: list[Any]
    selected_keys: dict[ComponentKind, list[str]]
    include_dependencies: bool
    source_path: Path | None = None


class DeploymentConfigError(ValueError):
    """Raised when deployment configuration is invalid."""


def ref(kind: ComponentKind, key: str) -> ComponentRef:
    return ComponentRef(kind=kind, key=key)


def _extract_string_constant(module: str, constant_name: str) -> str | None:
    """Read a string constant from a module source file without importing it."""
    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None or not spec.origin.endswith(".py"):
        return None

    path = Path(spec.origin)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            if any(target.id == constant_name for target in targets):
                if isinstance(node.value, ast.Constant) and isinstance(
                    node.value.value, str
                ):
                    return node.value.value
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == constant_name:
                if isinstance(node.value, ast.Constant) and isinstance(
                    node.value.value, str
                ):
                    return node.value.value

    return None


def _agent_key(module: str, *, fallback: str | None = None) -> str:
    key = _extract_string_constant(module, "AGENT_ID")
    if key:
        return key
    if fallback:
        return fallback
    raise DeploymentConfigError(
        f"Could not determine agent key for module '{module}'. "
        "Define AGENT_ID in the module or provide an explicit fallback key."
    )


def _workflow_key(module: str, *, fallback: str | None = None) -> str:
    key = _extract_string_constant(module, "WORKFLOW_ID")
    if key:
        return key
    if fallback:
        return fallback
    raise DeploymentConfigError(
        f"Could not determine workflow key for module '{module}'. "
        "Define WORKFLOW_ID in the module or provide an explicit fallback key."
    )


# ---------------------------------------------------------------------------
# Agent registry (single source of truth: module AGENT_ID)
# ---------------------------------------------------------------------------

_AGENT_WITH_EXPLICIT_KEY: tuple[tuple[str, str, str, tuple[ComponentRef, ...]], ...] = (
    ("pal", "agents.pal", "pal", (ref("knowledge", "pal-knowledge"),)),
    ("knowledge-agent", "agents.knowledge_agent", "knowledge_agent", ()),
)

_IBMI_AGENT_MODULES: tuple[tuple[str, str], ...] = (
    ("agents.application_agent", "application_agent"),
    ("agents.backup_agent", "backup_agent"),
    ("agents.communication_agent", "communication_agent"),
    ("agents.db_application_agent", "db_application_agent"),
    ("agents.db_performance_agent", "db_performance_agent"),
    ("agents.db_utility_agent", "db_utility_agent"),
    ("agents.ifs_agent", "ifs_agent"),
    ("agents.job_agent", "job_agent"),
    ("agents.journal_agent", "journal_agent"),
    ("agents.message_queue_agent", "message_queue_agent"),
    ("agents.migration_agent", "migration_agent"),
    ("agents.mirror_agent", "mirror_agent"),
    ("agents.object_agent", "object_agent"),
    ("agents.performance_agent", "performance_agent"),
    ("agents.ptf_agent", "ptf_agent"),
    ("agents.sample_data_agent", "sample_agent"),
    ("agents.security_assessment_agent", "security_assessment_agent"),
    ("agents.security_remediation_agent", "security_remediation_agent"),
    ("agents.skills_agent", "skills_agent"),
    ("agents.spool_agent", "spool_agent"),
    ("agents.storage_agent", "storage_agent"),
    ("agents.sysadmin_agent", "sysadmin_agent"),
    ("agents.system_config_agent", "system_config_agent"),
    ("agents.system_health_agent", "system_health_agent"),
    ("agents.text2sql_agent", "text2sql_agent"),
    ("agents.library_list_security_agent", "library_list_agent"),
)

_IBMI_AGENTS_WITHOUT_KNOWLEDGE_DEP: set[str] = {"agents.skills_agent"}


def _build_agent_registry() -> tuple[dict[str, ComponentSpec], dict[str, str]]:
    registry: dict[str, ComponentSpec] = {}
    keys_by_module: dict[str, str] = {}

    for explicit_key, module, attr, deps in _AGENT_WITH_EXPLICIT_KEY:
        if explicit_key in registry:
            raise DeploymentConfigError(
                f"Duplicate agent key in registry: {explicit_key}"
            )
        registry[explicit_key] = ComponentSpec(
            explicit_key, module, attr, dependencies=deps
        )
        keys_by_module[module] = explicit_key

    for module, attr in _IBMI_AGENT_MODULES:
        key = _agent_key(module)
        if key in registry:
            raise DeploymentConfigError(f"Duplicate agent key in registry: {key}")
        ibmi_deps: tuple[ComponentRef, ...] = ()
        if module not in _IBMI_AGENTS_WITHOUT_KNOWLEDGE_DEP:
            ibmi_deps = (ref("knowledge", "ibmi-knowledge"),)
        registry[key] = ComponentSpec(key, module, attr, dependencies=ibmi_deps)
        keys_by_module[module] = key

    return registry, keys_by_module


AGENTS, _AGENT_KEYS_BY_MODULE = _build_agent_registry()


def _agent_ref(module: str) -> ComponentRef:
    try:
        return ref("agents", _AGENT_KEYS_BY_MODULE[module])
    except KeyError as exc:
        raise DeploymentConfigError(
            f"Unknown agent module in dependency map: {module}"
        ) from exc


# ---------------------------------------------------------------------------
# Team/workflow/knowledge registries
# ---------------------------------------------------------------------------

_WORKFLOW_DEFS: tuple[tuple[str, str, str], ...] = (
    ("workflows.security_compliance", "security_compliance", "security-compliance"),
    (
        "workflows.performance_investigation",
        "performance_investigation",
        "performance-investigation",
    ),
    ("workflows.system_health_check", "system_health_check", "system-health-check"),
)

WORKFLOWS: dict[str, ComponentSpec] = {}
_WORKFLOW_KEYS_BY_MODULE: dict[str, str] = {}
for module, attr, fallback_key in _WORKFLOW_DEFS:
    key = _workflow_key(module, fallback=fallback_key)
    WORKFLOWS[key] = ComponentSpec(key, module, attr)
    _WORKFLOW_KEYS_BY_MODULE[module] = key


def _workflow_ref(module: str) -> ComponentRef:
    try:
        return ref("workflows", _WORKFLOW_KEYS_BY_MODULE[module])
    except KeyError as exc:
        raise DeploymentConfigError(
            f"Unknown workflow module in dependency map: {module}"
        ) from exc


TEAMS: dict[str, ComponentSpec] = {
    "ibmi-team": ComponentSpec(
        "ibmi-team",
        "teams.ibmi_team",
        "ibmi_team",
        dependencies=(
            ref("teams", "security-team"),
            ref("teams", "operations-team"),
            ref("teams", "database-team"),
            ref("teams", "navigation-team"),
            _agent_ref("agents.sample_data_agent"),
            _workflow_ref("workflows.security_compliance"),
            _workflow_ref("workflows.performance_investigation"),
            _workflow_ref("workflows.system_health_check"),
            ref("knowledge", "ibmi-knowledge"),
        ),
    ),
    "security-team": ComponentSpec(
        "security-team",
        "teams.security_team",
        "security_team",
        dependencies=(
            _agent_ref("agents.security_assessment_agent"),
            _agent_ref("agents.security_remediation_agent"),
            _agent_ref("agents.library_list_security_agent"),
        ),
    ),
    "operations-team": ComponentSpec(
        "operations-team",
        "teams.operations_team",
        "operations_team",
        dependencies=(
            _agent_ref("agents.performance_agent"),
            _agent_ref("agents.ptf_agent"),
            _agent_ref("agents.job_agent"),
            _agent_ref("agents.system_health_agent"),
        ),
    ),
    "database-team": ComponentSpec(
        "database-team",
        "teams.database_team",
        "database_team",
        dependencies=(
            _agent_ref("agents.text2sql_agent"),
            _agent_ref("agents.sysadmin_agent"),
        ),
    ),
    "navigation-team": ComponentSpec(
        "navigation-team",
        "teams.navigation_team",
        "navigation_team",
        dependencies=(
            _agent_ref("agents.object_agent"),
            _agent_ref("agents.ifs_agent"),
            _agent_ref("agents.message_queue_agent"),
            _agent_ref("agents.journal_agent"),
        ),
    ),
    "ibmi-swarm": ComponentSpec(
        "ibmi-swarm",
        "teams.ibmi_swarm",
        "ibmi_swarm",
        dependencies=(
            _agent_ref("agents.application_agent"),
            _agent_ref("agents.backup_agent"),
            _agent_ref("agents.communication_agent"),
            _agent_ref("agents.db_application_agent"),
            _agent_ref("agents.db_performance_agent"),
            _agent_ref("agents.db_utility_agent"),
            _agent_ref("agents.ifs_agent"),
            _agent_ref("agents.job_agent"),
            _agent_ref("agents.journal_agent"),
            _agent_ref("agents.library_list_security_agent"),
            _agent_ref("agents.message_queue_agent"),
            _agent_ref("agents.migration_agent"),
            _agent_ref("agents.mirror_agent"),
            _agent_ref("agents.object_agent"),
            _agent_ref("agents.performance_agent"),
            _agent_ref("agents.ptf_agent"),
            _agent_ref("agents.sample_data_agent"),
            _agent_ref("agents.security_assessment_agent"),
            _agent_ref("agents.security_remediation_agent"),
            _agent_ref("agents.spool_agent"),
            _agent_ref("agents.storage_agent"),
            _agent_ref("agents.sysadmin_agent"),
            _agent_ref("agents.system_config_agent"),
            _agent_ref("agents.system_health_agent"),
            _agent_ref("agents.text2sql_agent"),
            ref("knowledge", "ibmi-knowledge"),
        ),
    ),
}

KNOWLEDGE: dict[str, ComponentSpec] = {
    "pal-knowledge": ComponentSpec("pal-knowledge", "agents.pal", "pal_knowledge"),
    "ibmi-knowledge": ComponentSpec("ibmi-knowledge", "agents.learn", "ibmi_knowledge"),
}

REGISTRY: dict[ComponentKind, dict[str, ComponentSpec]] = {
    "agents": AGENTS,
    "teams": TEAMS,
    "workflows": WORKFLOWS,
    "knowledge": KNOWLEDGE,
}

# Keep stable ordering by module order, while keys come from AGENT_ID constants.
_DEFAULT_AGENT_MODULE_ORDER: tuple[str, ...] = (
    "agents.pal",
    "agents.knowledge_agent",
    "agents.application_agent",
    "agents.backup_agent",
    "agents.communication_agent",
    "agents.db_application_agent",
    "agents.db_performance_agent",
    "agents.db_utility_agent",
    "agents.ifs_agent",
    "agents.job_agent",
    "agents.journal_agent",
    "agents.message_queue_agent",
    "agents.migration_agent",
    "agents.mirror_agent",
    "agents.object_agent",
    "agents.performance_agent",
    "agents.ptf_agent",
    "agents.sample_data_agent",
    "agents.security_assessment_agent",
    "agents.security_remediation_agent",
    "agents.skills_agent",
    "agents.spool_agent",
    "agents.storage_agent",
    "agents.sysadmin_agent",
    "agents.system_config_agent",
    "agents.system_health_agent",
    "agents.text2sql_agent",
)

LEGACY_DEFAULT_SELECTION: dict[ComponentKind, list[str]] = {
    "agents": [_AGENT_KEYS_BY_MODULE[module] for module in _DEFAULT_AGENT_MODULE_ORDER],
    "teams": [
        "ibmi-team",
        "security-team",
        "operations-team",
        "database-team",
        "navigation-team",
    ],
    "workflows": [
        _WORKFLOW_KEYS_BY_MODULE["workflows.security_compliance"],
        _WORKFLOW_KEYS_BY_MODULE["workflows.performance_investigation"],
        _WORKFLOW_KEYS_BY_MODULE["workflows.system_health_check"],
    ],
    "knowledge": ["pal-knowledge", "ibmi-knowledge"],
}

KIND_ORDER: dict[ComponentKind, list[str]] = {
    kind: list(LEGACY_DEFAULT_SELECTION[kind])
    + sorted(
        [key for key in REGISTRY[kind] if key not in LEGACY_DEFAULT_SELECTION[kind]]
    )
    for kind in REGISTRY
}

CONFIG_KINDS: tuple[ComponentKind, ...] = ("agents", "teams", "workflows", "knowledge")


@dataclass
class _MutableSelection:
    values: dict[ComponentKind, set[str]] = field(
        default_factory=lambda: {kind: set() for kind in CONFIG_KINDS}
    )

    def add(self, kind: ComponentKind, key: str) -> bool:
        if key in self.values[kind]:
            return False
        self.values[kind].add(key)
        return True

    def contains(self, kind: ComponentKind, key: str) -> bool:
        return key in self.values[kind]


def _ordered_keys(kind: ComponentKind, selected: set[str]) -> list[str]:
    preferred = [key for key in KIND_ORDER[kind] if key in selected]
    remaining = sorted(key for key in selected if key not in KIND_ORDER[kind])
    return preferred + remaining


def _validate_known_kind_keys(kind: ComponentKind, keys: list[str]) -> None:
    unknown = [key for key in keys if key not in REGISTRY[kind]]
    if unknown:
        available = ", ".join(sorted(REGISTRY[kind].keys()))
        raise DeploymentConfigError(
            f"Unknown {kind} in deployment config: {', '.join(unknown)}. Available {kind}: {available}"
        )


def _parse_selection(
    kind: ComponentKind, value: Any, *, default_if_missing: list[str]
) -> list[str]:
    if value is None:
        return list(default_if_missing)
    if isinstance(value, str):
        if value.lower() == "all":
            return list(KIND_ORDER[kind])
        raise DeploymentConfigError(
            f"Invalid value for '{kind}': '{value}'. Use a list, null, or 'all'."
        )
    if not isinstance(value, list):
        raise DeploymentConfigError(
            f"Invalid type for '{kind}': expected a list of keys, null, or 'all'; got {type(value).__name__}."
        )

    seen: set[str] = set()
    ordered: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            raise DeploymentConfigError(
                f"Invalid {kind} entry {raw!r}: keys must be strings."
            )
        if raw not in seen:
            seen.add(raw)
            ordered.append(raw)
    return ordered


def _read_config(config_path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise DeploymentConfigError(
            "Deployment config must be a YAML mapping at the top level."
        )
    return raw


def resolve_deployment_plan(config_path: str | Path | None) -> DeploymentPlan:
    """Resolve deployable component keys from config + dependency graph."""
    if config_path is None:
        source_path = None
        config: dict[str, Any] = {}
    else:
        source_path = Path(config_path)
        config = _read_config(source_path) if source_path.exists() else {}

    using_legacy_defaults = not config
    include_dependencies = bool(config.get("include_dependencies", True))

    mutable = _MutableSelection()
    queue: list[ComponentRef] = []

    for kind in CONFIG_KINDS:
        default_selection = (
            LEGACY_DEFAULT_SELECTION[kind] if using_legacy_defaults else []
        )
        keys = _parse_selection(
            kind, config.get(kind), default_if_missing=default_selection
        )
        _validate_known_kind_keys(kind, keys)
        for key in keys:
            if mutable.add(kind, key):
                queue.append(ref(kind, key))

    if include_dependencies:
        while queue:
            current = queue.pop(0)
            spec = REGISTRY[current.kind][current.key]
            for dependency in spec.dependencies:
                dep_registry = REGISTRY[dependency.kind]
                if dependency.key not in dep_registry:
                    raise DeploymentConfigError(
                        f"Invalid registry dependency {dependency.kind}:{dependency.key} "
                        f"(required by {current.kind}:{current.key})."
                    )
                if mutable.add(dependency.kind, dependency.key):
                    queue.append(dependency)
    else:
        for kind in CONFIG_KINDS:
            for key in list(mutable.values[kind]):
                spec = REGISTRY[kind][key]
                missing = [
                    dependency
                    for dependency in spec.dependencies
                    if not mutable.contains(dependency.kind, dependency.key)
                ]
                if missing:
                    missing_str = ", ".join(
                        f"{item.kind}:{item.key}" for item in missing
                    )
                    raise DeploymentConfigError(
                        f"Missing dependencies for {kind}:{key}: {missing_str}. "
                        "Enable include_dependencies=true or add them explicitly."
                    )

    selected_keys: dict[ComponentKind, list[str]] = {
        kind: _ordered_keys(kind, mutable.values[kind]) for kind in CONFIG_KINDS
    }
    return DeploymentPlan(
        selected_keys=selected_keys,
        include_dependencies=include_dependencies,
        source_path=source_path
        if (config_path is not None and Path(config_path).exists())
        else None,
    )


def _load_component(kind: ComponentKind, key: str) -> Any:
    spec = REGISTRY[kind][key]
    module = importlib.import_module(spec.module)
    try:
        return getattr(module, spec.attr)
    except AttributeError as exc:
        raise DeploymentConfigError(
            f"Component '{kind}:{key}' points to missing attribute '{spec.attr}' in module '{spec.module}'."
        ) from exc


def load_deployment_selection(config_path: str | Path | None) -> DeploymentSelection:
    """Resolve keys and load concrete objects for AgentOS initialization."""
    plan = resolve_deployment_plan(config_path)
    loaded: dict[ComponentKind, list[Any]] = {
        "agents": [],
        "teams": [],
        "workflows": [],
        "knowledge": [],
    }
    for kind in CONFIG_KINDS:
        loaded[kind] = [_load_component(kind, key) for key in plan.selected_keys[kind]]

    return DeploymentSelection(
        agents=loaded["agents"],
        teams=loaded["teams"],
        workflows=loaded["workflows"],
        knowledge=loaded["knowledge"],
        selected_keys=plan.selected_keys,
        include_dependencies=plan.include_dependencies,
        source_path=plan.source_path,
    )
