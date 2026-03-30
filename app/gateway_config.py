"""Configuration loader for the gateway proxy."""

from __future__ import annotations

from dataclasses import dataclass, field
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
    agent_ids: list[str]
    protocol: Literal["agentos", "a2a"] = "agentos"
    timeout: float = 120.0


@dataclass(frozen=True)
class GatewayConfig:
    remotes: list[RemoteInstanceSpec]
    source_path: Path
    all_agent_ids: list[str] = field(default_factory=list)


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
    all_agent_ids: list[str] = []
    seen_agent_ids: set[str] = set()

    for i, item in enumerate(raw_remotes):
        if not isinstance(item, dict):
            raise GatewayConfigError(f"remotes[{i}] must be a mapping.")
        rid = _require_str(item, "id", f"remotes[{i}]")
        if rid in remote_ids:
            raise GatewayConfigError(f"Duplicate remote id: {rid}")
        remote_ids.add(rid)

        protocol = item.get("protocol", "agentos")
        if protocol not in ("agentos", "a2a"):
            raise GatewayConfigError(
                f"remotes[{i}].protocol must be 'agentos' or 'a2a', got '{protocol}'."
            )

        raw_agent_ids = item.get("agent_ids")
        if not isinstance(raw_agent_ids, list) or not raw_agent_ids:
            raise GatewayConfigError(
                f"remotes[{i}].agent_ids must be a non-empty list."
            )
        agent_ids: list[str] = []
        for j, aid in enumerate(raw_agent_ids):
            if not isinstance(aid, str) or not aid.strip():
                raise GatewayConfigError(
                    f"remotes[{i}].agent_ids[{j}] must be a non-empty string."
                )
            aid = aid.strip()
            if aid in seen_agent_ids:
                raise GatewayConfigError(
                    f"Duplicate agent_id '{aid}' in remotes[{i}]. "
                    "Each agent_id must appear in exactly one remote."
                )
            seen_agent_ids.add(aid)
            agent_ids.append(aid)
            all_agent_ids.append(aid)

        remotes.append(
            RemoteInstanceSpec(
                id=rid,
                name=_require_str(item, "name", f"remotes[{i}]"),
                base_url=_require_str(item, "base_url", f"remotes[{i}]"),
                agent_ids=agent_ids,
                protocol=protocol,
                timeout=float(item.get("timeout", 120.0)),
            )
        )

    return GatewayConfig(
        remotes=remotes,
        source_path=source_path,
        all_agent_ids=all_agent_ids,
    )
