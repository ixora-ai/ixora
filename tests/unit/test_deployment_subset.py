"""Subset-deployment tests covering the named-profile equivalents.

Replaces the implicit coverage that the now-deleted
``app/config/deployments/security.yaml`` / ``sql-services.yaml`` /
``knowledge.yaml`` profiles provided. Under the new Full-vs-Custom model
the CLI generates equivalent profiles on the fly at
``~/.ixora/profiles/<system-id>.yaml`` and bind-mounts them into the
container. These tests load representative subsets and assert
``resolve_deployment_plan()`` expands them correctly.
"""

from __future__ import annotations

from pathlib import Path

from app.deployment import resolve_deployment_plan


def test_security_subset_pulls_in_knowledge_deps(tmp_path: Path) -> None:
    """Equivalent of the old security.yaml: security agent + multi-system
    team + workflow, with knowledge dependencies auto-included."""
    config = tmp_path / "custom.yaml"
    config.write_text(
        "include_dependencies: true\n"
        "agents: [ibmi-security-assistant]\n"
        "teams: [multi-system-security]\n"
        "workflows: [security-assessment-v2]\n"
        "knowledge: []\n"
    )
    plan = resolve_deployment_plan(config)

    assert plan.selected_keys["agents"] == ["ibmi-security-assistant"]
    assert plan.selected_keys["teams"] == ["multi-system-security"]
    assert plan.selected_keys["workflows"] == ["security-assessment-v2"]
    assert set(plan.selected_keys["knowledge"]) == {
        "ibmi-knowledge",
        "security-knowledge",
    }


def test_ops_subset_no_teams_or_workflows(tmp_path: Path) -> None:
    """Equivalent of the old sql-services.yaml: ops-only agents, no team,
    no workflow, no knowledge."""
    ops = [
        "ibmi-system-health",
        "ibmi-db-explorer",
        "ibmi-db-performance",
        "ibmi-work-management",
        "ibmi-system-config",
        "ibmi-sql-service-guide",
    ]
    config = tmp_path / "custom.yaml"
    config.write_text(
        "include_dependencies: true\n"
        f"agents: {ops!r}\n"
        "teams: []\n"
        "workflows: []\n"
        "knowledge: []\n"
    )
    plan = resolve_deployment_plan(config)

    assert plan.selected_keys["agents"] == ops
    assert plan.selected_keys["teams"] == []
    assert plan.selected_keys["workflows"] == []
    # None of these agents have knowledge dependencies.
    assert plan.selected_keys["knowledge"] == []


def test_knowledge_only_subset(tmp_path: Path) -> None:
    """Equivalent of the old knowledge.yaml: just the knowledge agent."""
    config = tmp_path / "custom.yaml"
    config.write_text(
        "include_dependencies: true\n"
        "agents: [ibmi-knowledge-agent]\n"
        "teams: []\n"
        "workflows: []\n"
        "knowledge: []\n"
    )
    plan = resolve_deployment_plan(config)

    assert plan.selected_keys["agents"] == ["ibmi-knowledge-agent"]
    assert plan.selected_keys["knowledge"] == []
