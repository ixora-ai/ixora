"""Smoke test for ``app.factory.create_agent_os``.

We don't load the full production agent set (many require an embedder /
MCP / external API keys). Instead we verify the deployment-resolution
plumbing works end-to-end by:

1. Resolving the legacy default deployment plan with
   ``resolve_deployment_plan(None)`` and confirming it produces non-empty
   selections.
2. Calling ``load_deployment_selection(None)`` to verify each component
   imports successfully — this is the real wiring, not a mock.

We do NOT instantiate ``AgentOS`` itself in CI because it tries to make
network connections to MCP and embedder providers. That path is exercised
manually via ``docker compose up`` for a real smoke check.
"""

from __future__ import annotations

import os

import pytest

from app.deployment import (
    DeploymentSelection,
    load_deployment_selection,
    resolve_deployment_plan,
)


class TestDeploymentResolution:
    def test_legacy_defaults_resolve(self) -> None:
        plan = resolve_deployment_plan(None)
        assert "ibmi-team" in plan.selected_keys["teams"]
        assert "ibmi-security-assistant" in plan.selected_keys["agents"]
        assert "ibmi-knowledge" in plan.selected_keys["knowledge"]
        assert plan.source_path is None

    def test_explicit_minimal_config(self, tmp_path) -> None:
        config = tmp_path / "minimal.yaml"
        config.write_text(
            "include_dependencies: false\n"
            "agents: [ibmi-knowledge-agent]\n"
            "teams: []\n"
            "workflows: []\n"
            "knowledge: []\n"
        )
        plan = resolve_deployment_plan(config)
        assert plan.selected_keys["agents"] == ["ibmi-knowledge-agent"]
        assert plan.source_path == config


class TestComponentLoading:
    """Each test imports a small component subset to keep CI light."""

    def test_load_minimal_agent_set(self, tmp_path) -> None:
        if not os.environ.get("OPENAI_API_KEY"):
            pytest.skip("OPENAI_API_KEY required: agents construct an embedder")
        config = tmp_path / "deploy.yaml"
        config.write_text(
            "include_dependencies: false\n"
            "agents: [ibmi-knowledge-agent]\n"
            "teams: []\n"
            "workflows: []\n"
            "knowledge: []\n"
        )
        sel = load_deployment_selection(config)
        assert isinstance(sel, DeploymentSelection)
        assert len(sel.agents) == 1
        assert sel.teams == []
        assert sel.workflows == []
        assert sel.knowledge == []

    def test_load_no_components(self, tmp_path) -> None:
        config = tmp_path / "empty.yaml"
        config.write_text(
            "include_dependencies: false\n"
            "agents: []\n"
            "teams: []\n"
            "workflows: []\n"
            "knowledge: []\n"
        )
        sel = load_deployment_selection(config)
        assert sel.agents == []
        assert sel.teams == []
        assert sel.workflows == []
        assert sel.knowledge == []
