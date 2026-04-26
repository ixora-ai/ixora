"""Deployment selection for AgentOS components.

This module handles YAML config parsing, dependency resolution, and
dynamic loading of components defined in ``app.registry``.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.registry import (
    KIND_ORDER,
    LEGACY_DEFAULT_SELECTION,
    REGISTRY,
    ComponentKind,
    ComponentRef,
    ComponentSpec,
    DeploymentConfigError,
    ref,
)

# Re-export so existing importers don't break
__all__ = [
    "ComponentKind",
    "ComponentRef",
    "ComponentSpec",
    "DeploymentConfigError",
    "DeploymentPlan",
    "DeploymentSelection",
    "load_deployment_selection",
    "resolve_deployment_plan",
]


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


CONFIG_KINDS: tuple[ComponentKind, ...] = ("agents", "teams", "workflows", "knowledge")


def _empty_selection() -> dict[ComponentKind, set[str]]:
    return {kind: set() for kind in CONFIG_KINDS}


def _add_new(
    selected: dict[ComponentKind, set[str]], kind: ComponentKind, key: str
) -> bool:
    """Insert key into selected[kind]; return True if it was newly added."""
    if key in selected[kind]:
        return False
    selected[kind].add(key)
    return True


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
    # source_path is set only when the file exists and is read; otherwise the
    # plan reports None to signal "no config was loaded."
    source_path: Path | None = None
    config: dict[str, Any] = {}
    if config_path is not None:
        candidate = Path(config_path)
        if candidate.exists():
            source_path = candidate
            config = _read_config(candidate)

    using_legacy_defaults = not config
    include_dependencies = bool(config.get("include_dependencies", True))

    selected = _empty_selection()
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
            if _add_new(selected, kind, key):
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
                if _add_new(selected, dependency.kind, dependency.key):
                    queue.append(dependency)
    else:
        for kind in CONFIG_KINDS:
            for key in list(selected[kind]):
                spec = REGISTRY[kind][key]
                missing = [
                    dependency
                    for dependency in spec.dependencies
                    if dependency.key not in selected[dependency.kind]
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
        kind: _ordered_keys(kind, selected[kind]) for kind in CONFIG_KINDS
    }
    return DeploymentPlan(
        selected_keys=selected_keys,
        include_dependencies=include_dependencies,
        source_path=source_path,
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
