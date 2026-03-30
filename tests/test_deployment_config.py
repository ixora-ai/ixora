from __future__ import annotations

from pathlib import Path

import pytest

from app.deployment import (
    DeploymentConfigError,
    resolve_deployment_plan,
)
from app.registry import AGENTS, _extract_string_constant


def _write(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def test_resolve_defaults_when_config_missing(tmp_path: Path) -> None:
    plan = resolve_deployment_plan(tmp_path / "missing.yaml")
    assert "ibmi-team" in plan.selected_keys["teams"]
    assert "ibmi-security-assistant" in plan.selected_keys["agents"]
    assert "security-assessment-v2" in plan.selected_keys["workflows"]


def test_team_selection_auto_adds_dependencies(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "deployment.yaml",
        """
include_dependencies: true
agents: []
teams:
  - ibmi-team
workflows: []
knowledge: []
""".strip(),
    )
    plan = resolve_deployment_plan(config)
    assert "ibmi-team" in plan.selected_keys["teams"]
    assert "ibmi-security-assistant" in plan.selected_keys["agents"]
    assert "ibmi-system-health" in plan.selected_keys["agents"]
    assert "ibmi-db-explorer" in plan.selected_keys["agents"]
    assert "ibmi-knowledge-agent" in plan.selected_keys["agents"]
    assert "ibmi-knowledge" in plan.selected_keys["knowledge"]
    assert "security-knowledge" in plan.selected_keys["knowledge"]


def test_missing_dependencies_fail_when_auto_resolve_disabled(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "deployment.yaml",
        """
include_dependencies: false
agents: []
teams:
  - ibmi-team
workflows: []
knowledge: []
""".strip(),
    )
    with pytest.raises(DeploymentConfigError):
        resolve_deployment_plan(config)


def test_rejects_unknown_keys(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "deployment.yaml",
        """
include_dependencies: true
agents:
  - not-a-real-agent
teams: []
workflows: []
knowledge: []
""".strip(),
    )
    with pytest.raises(DeploymentConfigError):
        resolve_deployment_plan(config)


def test_registry_keys_follow_agent_id_constant() -> None:
    agent_id = _extract_string_constant("agents.security_assistant", "AGENT_ID")
    assert agent_id is not None
    assert agent_id in AGENTS
    assert AGENTS[agent_id].module == "agents.security_assistant"
