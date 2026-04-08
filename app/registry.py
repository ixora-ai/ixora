"""Component registry for agents, teams, workflows, and knowledge bases.

Single source of truth for what deployable components exist, their module
paths, export attributes, and dependency relationships. Deployment logic
(YAML config, dependency resolution, loading) lives in ``app.deployment``.
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ComponentKind = Literal["agents", "teams", "workflows", "knowledge"]


class DeploymentConfigError(ValueError):
    """Raised when deployment configuration or registry is invalid."""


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


def ref(kind: ComponentKind, key: str) -> ComponentRef:
    return ComponentRef(kind=kind, key=key)


# ---------------------------------------------------------------------------
# Helpers: extract constants from module source without importing
# ---------------------------------------------------------------------------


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


# ===========================================================================
# Agent registry
# ===========================================================================

_AGENT_WITH_EXPLICIT_KEY: tuple[
    tuple[str, str, str, tuple[ComponentRef, ...]], ...
] = ()

_IBMI_AGENT_MODULES: tuple[tuple[str, str], ...] = (
    ("agents.security_assistant", "security_assistant"),
)

_RAG_AGENT_MODULES: tuple[tuple[str, str], ...] = ()

_STANDALONE_AGENT_MODULES: tuple[tuple[str, str], ...] = (
    ("agents.knowledge_agent", "knowledge_agent"),
    ("agents.system_health", "system_health_agent"),
    ("agents.db_explorer", "db_explorer_agent"),
    ("agents.db_performance", "db_performance_agent"),
    ("agents.work_management", "work_management_agent"),
    ("agents.system_config", "system_config_agent"),
    ("agents.sql_service_guide", "sql_service_guide_agent"),
    ("agents.text2sql", "text2sql_agent"),
    # Security posture scanner agents
    ("agents.security_authority_scanner", "security_authority_scanner"),
    ("agents.security_identity_scanner", "security_identity_scanner"),
    ("agents.security_liblist_scanner", "security_liblist_scanner"),
    ("agents.security_sysconfig_scanner", "security_sysconfig_scanner"),
    ("agents.security_network_scanner", "security_network_scanner"),
    ("agents.security_audit_scanner", "security_audit_scanner"),
    ("agents.security_remediation_planner", "security_remediation_planner"),
)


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
        registry[key] = ComponentSpec(
            key,
            module,
            attr,
            dependencies=(
                ref("knowledge", "ibmi-knowledge"),
                ref("knowledge", "security-knowledge"),
            ),
        )
        keys_by_module[module] = key

    for module, attr in _RAG_AGENT_MODULES:
        key = _agent_key(module)
        if key in registry:
            raise DeploymentConfigError(f"Duplicate agent key in registry: {key}")
        registry[key] = ComponentSpec(
            key,
            module,
            attr,
            dependencies=(ref("knowledge", "ibmi-knowledge"),),
        )
        keys_by_module[module] = key

    for module, attr in _STANDALONE_AGENT_MODULES:
        key = _agent_key(module)
        if key in registry:
            raise DeploymentConfigError(f"Duplicate agent key in registry: {key}")
        registry[key] = ComponentSpec(key, module, attr)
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


# ===========================================================================
# Workflow registry
# ===========================================================================

_WORKFLOW_DEFS: tuple[tuple[str, str, str], ...] = (
    ("workflows.security_assessment", "security_assessment", "security-assessment-v2"),
    ("workflows.security_posture_scan", "security_posture_scan", "security-posture-scan"),
)

WORKFLOWS: dict[str, ComponentSpec] = {}
_WORKFLOW_KEYS_BY_MODULE: dict[str, str] = {}
for _module, _attr, _fallback_key in _WORKFLOW_DEFS:
    _key = _workflow_key(_module, fallback=_fallback_key)
    WORKFLOWS[_key] = ComponentSpec(_key, _module, _attr)
    _WORKFLOW_KEYS_BY_MODULE[_module] = _key


def _workflow_ref(module: str) -> ComponentRef:
    try:
        return ref("workflows", _WORKFLOW_KEYS_BY_MODULE[module])
    except KeyError as exc:
        raise DeploymentConfigError(
            f"Unknown workflow module in dependency map: {module}"
        ) from exc


# ===========================================================================
# Team registry
# ===========================================================================

TEAMS: dict[str, ComponentSpec] = {
    "ibmi-team": ComponentSpec(
        "ibmi-team",
        "teams.ibmi_team",
        "ibmi_team",
        dependencies=(
            _agent_ref("agents.security_assistant"),
            _agent_ref("agents.system_health"),
            _agent_ref("agents.db_explorer"),
            _agent_ref("agents.db_performance"),
            _agent_ref("agents.work_management"),
            _agent_ref("agents.system_config"),
            _agent_ref("agents.sql_service_guide"),
            _agent_ref("agents.text2sql"),
            _agent_ref("agents.knowledge_agent"),
            ref("knowledge", "ibmi-knowledge"),
            ref("knowledge", "security-knowledge"),
        ),
    ),
    "multi-system-security": ComponentSpec(
        "multi-system-security",
        "teams.multi_system_security",
        "multi_system_security_team",
        dependencies=(
            _agent_ref("agents.security_assistant"),
            ref("knowledge", "security-knowledge"),
        ),
    ),
    "security-posture-team": ComponentSpec(
        "security-posture-team",
        "teams.security_posture_team",
        "security_posture_team",
        dependencies=(
            _agent_ref("agents.security_authority_scanner"),
            _agent_ref("agents.security_identity_scanner"),
            _agent_ref("agents.security_liblist_scanner"),
            _agent_ref("agents.security_sysconfig_scanner"),
            _agent_ref("agents.security_network_scanner"),
            _agent_ref("agents.security_audit_scanner"),
            _agent_ref("agents.security_remediation_planner"),
            ref("knowledge", "security-knowledge"),
        ),
    ),
}

# ===========================================================================
# Knowledge registry
# ===========================================================================

KNOWLEDGE: dict[str, ComponentSpec] = {
    "ibmi-knowledge": ComponentSpec("ibmi-knowledge", "learnings", "ibmi_knowledge"),
    "security-knowledge": ComponentSpec(
        "security-knowledge", "knowledge.security.knowledge_base", "security_knowledge"
    ),
}

# ===========================================================================
# Consolidated registry + ordering
# ===========================================================================

REGISTRY: dict[ComponentKind, dict[str, ComponentSpec]] = {
    "agents": AGENTS,
    "teams": TEAMS,
    "workflows": WORKFLOWS,
    "knowledge": KNOWLEDGE,
}

# Keep stable ordering by module order, while keys come from AGENT_ID constants.
_DEFAULT_AGENT_MODULE_ORDER: tuple[str, ...] = (
    "agents.security_assistant",
    "agents.system_health",
    "agents.db_explorer",
    "agents.db_performance",
    "agents.work_management",
    "agents.system_config",
    "agents.sql_service_guide",
    "agents.text2sql",
    "agents.knowledge_agent",
)

LEGACY_DEFAULT_SELECTION: dict[ComponentKind, list[str]] = {
    "agents": [_AGENT_KEYS_BY_MODULE[module] for module in _DEFAULT_AGENT_MODULE_ORDER],
    "teams": ["ibmi-team", "multi-system-security"],
    "workflows": [
        _WORKFLOW_KEYS_BY_MODULE.get(
            "workflows.security_assessment", "security-assessment-v2"
        )
    ],
    "knowledge": ["ibmi-knowledge", "security-knowledge"],
}

KIND_ORDER: dict[ComponentKind, list[str]] = {
    kind: list(LEGACY_DEFAULT_SELECTION[kind])
    + sorted(
        [key for key in REGISTRY[kind] if key not in LEGACY_DEFAULT_SELECTION[kind]]
    )
    for kind in REGISTRY
}
