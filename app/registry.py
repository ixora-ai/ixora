"""Component registry for agents, teams, workflows, and knowledge bases.

Single source of truth for what deployable components exist, their module
paths, export attributes, and dependency relationships. Deployment logic
(YAML config, dependency resolution, loading) lives in ``app.deployment``.
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass
from os import getenv as _getenv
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
    """Read a string constant from a module source file without importing it.

    Recognises three forms at module top-level:
      - bare:       NAME = "value"
      - annotated:  NAME: str = "value"
      - decorated:  NAME = wrapper("value")  — returns "value", the first
                    positional string arg of a single-name function call.
                    Used by agents/teams where NAME = system_agent_name("X").
    """
    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None or not spec.origin.endswith(".py"):
        return None

    path = Path(spec.origin)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    def _value(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            return node.args[0].value
        return None

    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            if any(target.id == constant_name for target in targets):
                extracted = _value(node.value)
                if extracted is not None:
                    return extracted
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == constant_name:
                if node.value is not None:
                    extracted = _value(node.value)
                    if extracted is not None:
                        return extracted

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

# Knowledge dependencies shared by IBM i-aware agents that consume both the
# product knowledge base and the security knowledge base.
_IBMI_KNOWLEDGE_DEPS: tuple[ComponentRef, ...] = (
    ref("knowledge", "ibmi-knowledge"),
    ref("knowledge", "security-knowledge"),
)

# Single declarative agent table: (module, attr, dependencies).
# Module order here defines the canonical order used by
# _DEFAULT_AGENT_MODULE_ORDER below.
_AGENT_MODULES: list[tuple[str, str, tuple[ComponentRef, ...]]] = [
    ("agents.security_assistant", "security_assistant", _IBMI_KNOWLEDGE_DEPS),
    ("agents.knowledge_agent", "knowledge_agent", ()),
    ("agents.system_health", "system_health_agent", ()),
    ("agents.db_explorer", "db_explorer_agent", ()),
    ("agents.db_performance", "db_performance_agent", ()),
    ("agents.work_management", "work_management_agent", ()),
    ("agents.system_config", "system_config_agent", ()),
    ("agents.sql_service_guide", "sql_service_guide_agent", ()),
    ("agents.text2sql", "text2sql_agent", ()),
]

# Env-gated optional agents — appended to _AGENT_MODULES when their flag is
# set, then naturally flow into _DEFAULT_AGENT_MODULE_ORDER below.
#   IXORA_ENABLE_BUILDER:      agent builder (local Docker only)
#   IXORA_ENABLE_EXPERIMENTAL: experimental CLI/Skills R&D variants;
#       coexist with production agents for A/B experimentation. Not wired
#       into team routing (teams/ibmi_team.py remains unchanged).
#   IXORA_ENABLE_LEARNING_DEMO: experimental expo-floor IBM i Learning
#       agent that captures user-contributed gems via save_learning. Not
#       wired into team routing.
_ENV_GATED_AGENTS: tuple[tuple[str, tuple[str, str, tuple[ComponentRef, ...]]], ...] = (
    (
        "IXORA_ENABLE_BUILDER",
        ("agents.agent_builder", "agent_builder_agent", ()),
    ),
    (
        "IXORA_ENABLE_EXPERIMENTAL",
        ("agents.experimental.system_health_cli", "system_health_cli_agent", ()),
    ),
    (
        "IXORA_ENABLE_LEARNING_DEMO",
        ("agents.experimental.ibmi_learning", "ibmi_learning_agent", ()),
    ),
)

for _env_var, _entry in _ENV_GATED_AGENTS:
    if _getenv(_env_var):
        _AGENT_MODULES.append(_entry)


def _build_agent_registry() -> tuple[dict[str, ComponentSpec], dict[str, str]]:
    registry: dict[str, ComponentSpec] = {}
    keys_by_module: dict[str, str] = {}
    for module, attr, deps in _AGENT_MODULES:
        key = _agent_key(module)
        if key in registry:
            raise DeploymentConfigError(f"Duplicate agent key in registry: {key}")
        registry[key] = ComponentSpec(key, module, attr, dependencies=deps)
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
)

WORKFLOWS: dict[str, ComponentSpec] = {}
_WORKFLOW_KEYS_BY_MODULE: dict[str, str] = {}
for _module, _attr, _fallback_key in _WORKFLOW_DEFS:
    _key = _workflow_key(_module, fallback=_fallback_key)
    WORKFLOWS[_key] = ComponentSpec(_key, _module, _attr)
    _WORKFLOW_KEYS_BY_MODULE[_module] = _key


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
}

# ===========================================================================
# Knowledge registry
# ===========================================================================

KNOWLEDGE: dict[str, ComponentSpec] = {
    "ibmi-knowledge": ComponentSpec("ibmi-knowledge", "learning", "ibmi_knowledge"),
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
# Env-gated agents from _ENV_GATED_AGENTS are appended in declaration order.
_DEFAULT_AGENT_MODULE_ORDER: list[str] = [
    "agents.security_assistant",
    "agents.system_health",
    "agents.db_explorer",
    "agents.db_performance",
    "agents.work_management",
    "agents.system_config",
    "agents.sql_service_guide",
    "agents.text2sql",
    "agents.knowledge_agent",
]

for _env_var, _entry in _ENV_GATED_AGENTS:
    if _getenv(_env_var):
        _DEFAULT_AGENT_MODULE_ORDER.append(_entry[0])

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


# ===========================================================================
# Manifest emission
# ===========================================================================
#
# The manifest is a JSON snapshot of every deployable component (id, label,
# description, dependencies, gated_by) that the ixora-cli reads to discover
# what's installable without duplicating the agent list. It's generated by
# running this module (``python -m app.registry``), committed to git, and
# regenerated at image build time so it stays in sync with this file.


def emit_manifest() -> dict[str, object]:
    """Build a JSON-serialisable snapshot of all deployable components.

    Captures every component that *could* load — including env-gated agents
    that aren't currently in AGENTS — so the manifest is deterministic
    regardless of which env vars happened to be set at build time.
    """
    gates_by_module = {entry[0]: env_var for env_var, entry in _ENV_GATED_AGENTS}

    def serialize(spec: ComponentSpec) -> dict[str, object]:
        return {
            "id": spec.key,
            "label": _extract_string_constant(spec.module, "NAME") or spec.key,
            "description": _extract_string_constant(spec.module, "DESCRIPTION") or "",
            "dependencies": [
                {"kind": dep.kind, "key": dep.key} for dep in spec.dependencies
            ],
            "gated_by": gates_by_module.get(spec.module),
        }

    enabled_modules = {spec.module for spec in AGENTS.values()}
    agent_specs = list(AGENTS.values())
    for _env_var, (module, attr, deps) in _ENV_GATED_AGENTS:
        if module not in enabled_modules:
            agent_specs.append(
                ComponentSpec(_agent_key(module), module, attr, dependencies=deps)
            )

    return {
        "version": 1,
        "components": {
            "agents": [serialize(spec) for spec in agent_specs],
            "teams": [serialize(spec) for spec in TEAMS.values()],
            "workflows": [serialize(spec) for spec in WORKFLOWS.values()],
            "knowledge": [serialize(spec) for spec in KNOWLEDGE.values()],
        },
    }


if __name__ == "__main__":
    import json

    out_path = Path(__file__).parent / "config/deployments/manifest.json"
    out_path.write_text(json.dumps(emit_manifest(), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}")
