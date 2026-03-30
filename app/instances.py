"""Configuration loader for multi-instance AgentOS deployment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class InstancesConfigError(ValueError):
    """Raised when instances.yaml is invalid."""


@dataclass(frozen=True)
class AgentOSInstanceSpec:
    instance_id: str
    name: str
    mount_path: str
    deployment_config_path: str
    app_config_path: str
    tracing: bool
    enable_mcp_server: bool
    a2a_interface: bool


@dataclass(frozen=True)
class MultiInstanceConfig:
    instances: list[AgentOSInstanceSpec]
    default_instance_id: str | None
    redirect_root_to_default: bool
    source_path: Path


def _normalize_mount_path(value: str) -> str:
    path = value.strip()
    if not path:
        raise InstancesConfigError("mount_path cannot be empty.")
    if not path.startswith("/"):
        path = f"/{path}"
    if len(path) > 1:
        path = path.rstrip("/")
    if path == "/":
        raise InstancesConfigError("mount_path '/' is not allowed for instance mounts.")
    return path


def _require_str(source: dict[str, Any], key: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InstancesConfigError(f"'{key}' must be a non-empty string.")
    return value.strip()


def load_multi_instance_config(path: str | Path) -> MultiInstanceConfig:
    source_path = Path(path)
    if not source_path.exists():
        raise InstancesConfigError(f"Instances config not found: {source_path}")

    raw = yaml.safe_load(source_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise InstancesConfigError("Instances config must be a YAML mapping.")

    raw_instances = raw.get("instances")
    if not isinstance(raw_instances, list) or not raw_instances:
        raise InstancesConfigError("'instances' must be a non-empty list.")

    ids_seen: set[str] = set()
    mount_paths_seen: set[str] = set()
    instances: list[AgentOSInstanceSpec] = []
    for i, item in enumerate(raw_instances):
        if not isinstance(item, dict):
            raise InstancesConfigError(f"instances[{i}] must be a mapping.")

        instance_id = _require_str(item, "id")
        if instance_id in ids_seen:
            raise InstancesConfigError(f"Duplicate instance id: {instance_id}")
        ids_seen.add(instance_id)

        name = _require_str(item, "name")
        mount_path = _normalize_mount_path(_require_str(item, "mount_path"))
        if mount_path in mount_paths_seen:
            raise InstancesConfigError(f"Duplicate mount_path: {mount_path}")
        mount_paths_seen.add(mount_path)

        deployment_config_path = _require_str(item, "deployment_config")
        app_config_path = item.get("app_config", "app/config/app.yaml")
        if not isinstance(app_config_path, str) or not app_config_path.strip():
            raise InstancesConfigError(
                f"instances[{i}].app_config must be a non-empty string when provided."
            )

        tracing = bool(item.get("tracing", True))
        enable_mcp_server = bool(item.get("enable_mcp_server", True))
        a2a_interface = bool(item.get("a2a_interface", False))

        instances.append(
            AgentOSInstanceSpec(
                instance_id=instance_id,
                name=name,
                mount_path=mount_path,
                deployment_config_path=deployment_config_path,
                app_config_path=app_config_path.strip(),
                tracing=tracing,
                enable_mcp_server=enable_mcp_server,
                a2a_interface=a2a_interface,
            )
        )

    default_instance_id = raw.get("default_instance")
    if default_instance_id is not None:
        if not isinstance(default_instance_id, str) or not default_instance_id.strip():
            raise InstancesConfigError(
                "'default_instance' must be a non-empty string when set."
            )
        if default_instance_id not in ids_seen:
            raise InstancesConfigError(
                f"default_instance '{default_instance_id}' not found in instances list."
            )
        default_instance_id = default_instance_id.strip()

    redirect_root_to_default = bool(raw.get("redirect_root_to_default", True))
    return MultiInstanceConfig(
        instances=instances,
        default_instance_id=default_instance_id,
        redirect_root_to_default=redirect_root_to_default,
        source_path=source_path,
    )
