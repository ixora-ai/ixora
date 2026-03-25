"""Configuration loader for A2A gateway federation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml


class GatewayConfigError(ValueError):
    """Raised when gateway.yaml is invalid."""


@dataclass(frozen=True)
class RemoteInstanceSpec:
    id: str
    name: str
    base_url: str
    protocol: Literal["a2a", "agentos"]
    timeout: float


@dataclass(frozen=True)
class FleetTeamSpec:
    id: str
    name: str
    description: str
    mode: str  # "coordinate" or "route"
    remote_agent_id: str  # agent ID to target on each remote
    remotes: list[str] | None  # None = all remotes


@dataclass(frozen=True)
class GatewayConfig:
    remotes: list[RemoteInstanceSpec]
    fleet_teams: list[FleetTeamSpec]
    source_path: Path


def _require_str(source: dict[str, Any], key: str, context: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GatewayConfigError(f"'{key}' must be a non-empty string in {context}.")
    return value.strip()


def load_gateway_config(path: str | Path) -> GatewayConfig:
    """Load and validate a gateway configuration YAML file."""
    source_path = Path(path)
    if not source_path.exists():
        raise GatewayConfigError(f"Gateway config not found: {source_path}")

    raw = yaml.safe_load(source_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise GatewayConfigError("Gateway config must be a YAML mapping.")

    # -- Parse remotes --
    raw_remotes = raw.get("remotes")
    if not isinstance(raw_remotes, list) or not raw_remotes:
        raise GatewayConfigError("'remotes' must be a non-empty list.")

    remote_ids: set[str] = set()
    remotes: list[RemoteInstanceSpec] = []
    for i, item in enumerate(raw_remotes):
        if not isinstance(item, dict):
            raise GatewayConfigError(f"remotes[{i}] must be a mapping.")
        rid = _require_str(item, "id", f"remotes[{i}]")
        if rid in remote_ids:
            raise GatewayConfigError(f"Duplicate remote id: {rid}")
        remote_ids.add(rid)

        protocol = item.get("protocol", "a2a")
        if protocol not in ("a2a", "agentos"):
            raise GatewayConfigError(
                f"remotes[{i}].protocol must be 'a2a' or 'agentos', got '{protocol}'."
            )

        remotes.append(
            RemoteInstanceSpec(
                id=rid,
                name=_require_str(item, "name", f"remotes[{i}]"),
                base_url=_require_str(item, "base_url", f"remotes[{i}]"),
                protocol=protocol,
                timeout=float(item.get("timeout", 120.0)),
            )
        )

    # -- Parse fleet teams --
    raw_teams = raw.get("fleet_teams", [])
    fleet_teams: list[FleetTeamSpec] = []
    team_ids: set[str] = set()
    for i, item in enumerate(raw_teams):
        if not isinstance(item, dict):
            raise GatewayConfigError(f"fleet_teams[{i}] must be a mapping.")
        tid = _require_str(item, "id", f"fleet_teams[{i}]")
        if tid in team_ids:
            raise GatewayConfigError(f"Duplicate fleet team id: {tid}")
        team_ids.add(tid)

        remotes_filter: list[str] | None = None
        raw_remotes_filter = item.get("remotes")
        if raw_remotes_filter is not None:
            if not isinstance(raw_remotes_filter, list):
                raise GatewayConfigError(f"fleet_teams[{i}].remotes must be a list.")
            unknown = [r for r in raw_remotes_filter if r not in remote_ids]
            if unknown:
                raise GatewayConfigError(
                    f"fleet_teams[{i}].remotes references unknown remotes: {unknown}"
                )
            remotes_filter = raw_remotes_filter

        fleet_teams.append(
            FleetTeamSpec(
                id=tid,
                name=_require_str(item, "name", f"fleet_teams[{i}]"),
                description=item.get("description", ""),
                mode=item.get("mode", "coordinate"),
                remote_agent_id=_require_str(
                    item, "remote_agent_id", f"fleet_teams[{i}]"
                ),
                remotes=remotes_filter,
            )
        )

    return GatewayConfig(
        remotes=remotes,
        fleet_teams=fleet_teams,
        source_path=source_path,
    )
