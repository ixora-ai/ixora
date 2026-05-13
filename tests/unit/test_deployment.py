"""Unit tests for ``app.deployment``.

Covers ``_parse_selection``, ``_validate_known_kind_keys``, and the BFS
dependency expansion in ``resolve_deployment_plan``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.deployment import (
    DeploymentConfigError,
    _parse_selection,
    _validate_known_kind_keys,
    resolve_deployment_plan,
)
from app.registry import AGENTS, KIND_ORDER, _extract_string_constant


def _write(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


# ===========================================================================
# _parse_selection
# ===========================================================================


class TestParseSelection:
    def test_none_returns_default(self) -> None:
        assert _parse_selection("agents", None, default_if_missing=["a", "b"]) == [
            "a",
            "b",
        ]

    def test_default_is_copied_not_aliased(self) -> None:
        defaults = ["a", "b"]
        result = _parse_selection("agents", None, default_if_missing=defaults)
        result.append("c")
        assert defaults == ["a", "b"]

    def test_all_returns_kind_order(self) -> None:
        result = _parse_selection("agents", "all", default_if_missing=[])
        assert result == KIND_ORDER["agents"]

    def test_all_case_insensitive(self) -> None:
        assert (
            _parse_selection("teams", "ALL", default_if_missing=[])
            == KIND_ORDER["teams"]
        )

    def test_list_passes_through(self) -> None:
        assert _parse_selection("agents", ["a", "b"], default_if_missing=[]) == [
            "a",
            "b",
        ]

    def test_list_dedupes_preserving_order(self) -> None:
        assert _parse_selection(
            "agents", ["a", "b", "a", "c", "b"], default_if_missing=[]
        ) == ["a", "b", "c"]

    def test_empty_list(self) -> None:
        assert _parse_selection("agents", [], default_if_missing=["fallback"]) == []

    def test_invalid_string_raises(self) -> None:
        with pytest.raises(DeploymentConfigError, match="Invalid value"):
            _parse_selection("agents", "not-all", default_if_missing=[])

    def test_non_list_non_str_raises(self) -> None:
        with pytest.raises(DeploymentConfigError, match="expected a list"):
            _parse_selection("agents", 42, default_if_missing=[])

    def test_non_str_entry_raises(self) -> None:
        with pytest.raises(DeploymentConfigError, match="must be strings"):
            _parse_selection("agents", ["a", 42, "b"], default_if_missing=[])


# ===========================================================================
# _validate_known_kind_keys
# ===========================================================================


class TestValidateKnownKindKeys:
    def test_known_keys_pass(self) -> None:
        # Use the first agent key that's actually in the registry
        first_key = next(iter(AGENTS.keys()))
        _validate_known_kind_keys("agents", [first_key])

    def test_empty_list_passes(self) -> None:
        _validate_known_kind_keys("agents", [])

    def test_unknown_key_raises(self) -> None:
        with pytest.raises(DeploymentConfigError, match="Unknown agents"):
            _validate_known_kind_keys("agents", ["not-a-real-agent-xyz"])

    def test_error_lists_available_keys(self) -> None:
        with pytest.raises(DeploymentConfigError) as exc_info:
            _validate_known_kind_keys("agents", ["bogus"])
        msg = str(exc_info.value)
        assert "bogus" in msg
        assert "Available agents" in msg


# ===========================================================================
# resolve_deployment_plan — original tests retained
# ===========================================================================


def test_resolve_defaults_when_config_missing(tmp_path: Path) -> None:
    plan = resolve_deployment_plan(tmp_path / "missing.yaml")
    assert "ibmi-team" in plan.selected_keys["teams"]
    assert "ibmi-security-assistant" in plan.selected_keys["agents"]
    assert "security-assessment-v2" in plan.selected_keys["workflows"]
    assert plan.source_path is None  # Missing file → no source_path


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
    assert plan.source_path == config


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
    with pytest.raises(DeploymentConfigError, match="Missing dependencies"):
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


# ===========================================================================
# resolve_deployment_plan — additional coverage
# ===========================================================================


class TestResolveDeploymentPlan:
    def test_none_config_uses_legacy_defaults(self) -> None:
        plan = resolve_deployment_plan(None)
        assert "ibmi-team" in plan.selected_keys["teams"]
        assert plan.source_path is None

    def test_empty_yaml_uses_legacy_defaults(self, tmp_path: Path) -> None:
        config = _write(tmp_path / "empty.yaml", "")
        plan = resolve_deployment_plan(config)
        assert "ibmi-team" in plan.selected_keys["teams"]
        assert plan.source_path == config

    def test_explicit_empty_lists_yield_empty_plan(self, tmp_path: Path) -> None:
        config = _write(
            tmp_path / "deployment.yaml",
            """
include_dependencies: false
agents: []
teams: []
workflows: []
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)
        for kind in ("agents", "teams", "workflows", "knowledge"):
            assert plan.selected_keys[kind] == []

    def test_all_keyword_selects_everything(self, tmp_path: Path) -> None:
        config = _write(
            tmp_path / "deployment.yaml",
            """
include_dependencies: true
agents: all
teams: all
workflows: all
knowledge: all
""".strip(),
        )
        plan = resolve_deployment_plan(config)
        for kind, keys in plan.selected_keys.items():
            assert sorted(keys) == sorted(KIND_ORDER[kind])

    def test_non_dict_root_raises(self, tmp_path: Path) -> None:
        config = _write(tmp_path / "list.yaml", "- a\n- b\n")
        with pytest.raises(DeploymentConfigError, match="YAML mapping"):
            resolve_deployment_plan(config)

    def test_include_dependencies_default_true(self, tmp_path: Path) -> None:
        # When omitted, include_dependencies defaults to True
        config = _write(
            tmp_path / "deployment.yaml",
            """
agents: []
teams:
  - ibmi-team
workflows: []
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)
        assert plan.include_dependencies is True
        # Dependencies should be auto-added
        assert "ibmi-security-assistant" in plan.selected_keys["agents"]

    def test_explicit_dependency_satisfaction_passes(self, tmp_path: Path) -> None:
        """include_dependencies=false works when all deps are explicitly listed."""
        config = _write(
            tmp_path / "deployment.yaml",
            """
include_dependencies: false
agents:
  - ibmi-security-assistant
teams: []
workflows: []
knowledge:
  - ibmi-knowledge
  - security-knowledge
""".strip(),
        )
        plan = resolve_deployment_plan(config)
        assert "ibmi-security-assistant" in plan.selected_keys["agents"]

    def test_unknown_team_key(self, tmp_path: Path) -> None:
        config = _write(
            tmp_path / "deployment.yaml",
            """
agents: []
teams: [bogus-team]
workflows: []
knowledge: []
""".strip(),
        )
        with pytest.raises(DeploymentConfigError, match="Unknown teams"):
            resolve_deployment_plan(config)

    def test_ordered_output_follows_kind_order(self, tmp_path: Path) -> None:
        """Selected keys are returned in KIND_ORDER, regardless of config order."""
        # Pick two adjacent agents that have no dependencies (so we can use
        # include_dependencies=false to isolate the ordering behavior). Most
        # agents after security_assistant are dependency-free in this codebase.
        from app.registry import REGISTRY

        candidates = [
            k for k in KIND_ORDER["agents"] if not REGISTRY["agents"][k].dependencies
        ]
        if len(candidates) < 2:
            pytest.skip("Need at least 2 dependency-free agents")
        first = candidates[0]
        second = candidates[1]
        # Config has them reversed; plan must restore canonical order.
        config = _write(
            tmp_path / "deployment.yaml",
            f"""
include_dependencies: false
agents: [{second}, {first}]
teams: []
workflows: []
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)
        agents = plan.selected_keys["agents"]
        assert agents.index(first) < agents.index(second)


# ===========================================================================
# CLI-style user profile YAMLs (replaces the deleted named-profile YAMLs)
# ===========================================================================
#
# These tests exercise the same subset-deployment paths that
# `security.yaml` / `sql-services.yaml` / `knowledge.yaml` previously
# documented in-tree. They prove the schema written by ixora-cli into
# `~/.ixora/profiles/<id>.yaml` flows through `resolve_deployment_plan`
# unchanged — no loader changes were needed.


class TestCustomUserProfileYaml:
    def test_security_subset_resolves(self, tmp_path: Path) -> None:
        """A custom 'security only' profile pulls in the agent + team + workflow
        and auto-adds both knowledge bases via dependency resolution."""
        config = _write(
            tmp_path / "security-custom.yaml",
            """
include_dependencies: true
agents:
  - ibmi-security-assistant
teams:
  - multi-system-security
workflows:
  - security-assessment-v2
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)

        assert plan.selected_keys["agents"] == ["ibmi-security-assistant"]
        assert plan.selected_keys["teams"] == ["multi-system-security"]
        assert plan.selected_keys["workflows"] == ["security-assessment-v2"]
        # Dependencies auto-pulled in:
        assert set(plan.selected_keys["knowledge"]) == {
            "ibmi-knowledge",
            "security-knowledge",
        }
        assert plan.include_dependencies is True

    def test_sql_services_subset_resolves(self, tmp_path: Path) -> None:
        """The old sql-services.yaml shape: six focused agents, no teams,
        no workflows, no knowledge dependencies."""
        config = _write(
            tmp_path / "sql-custom.yaml",
            """
include_dependencies: true
agents:
  - ibmi-system-health
  - ibmi-db-explorer
  - ibmi-db-performance
  - ibmi-work-management
  - ibmi-system-config
  - ibmi-sql-service-guide
teams: []
workflows: []
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)

        assert set(plan.selected_keys["agents"]) == {
            "ibmi-system-health",
            "ibmi-db-explorer",
            "ibmi-db-performance",
            "ibmi-work-management",
            "ibmi-system-config",
            "ibmi-sql-service-guide",
        }
        assert plan.selected_keys["teams"] == []
        assert plan.selected_keys["workflows"] == []
        # None of these agents declare knowledge dependencies, so it stays empty.
        assert plan.selected_keys["knowledge"] == []

    def test_knowledge_only_subset_resolves(self, tmp_path: Path) -> None:
        """The old knowledge.yaml shape: a single knowledge agent and nothing else."""
        config = _write(
            tmp_path / "knowledge-custom.yaml",
            """
include_dependencies: true
agents:
  - ibmi-knowledge-agent
teams: []
workflows: []
knowledge: []
""".strip(),
        )
        plan = resolve_deployment_plan(config)

        assert plan.selected_keys["agents"] == ["ibmi-knowledge-agent"]
        assert plan.selected_keys["teams"] == []
        assert plan.selected_keys["workflows"] == []
        assert plan.selected_keys["knowledge"] == []

    def test_unknown_component_id_raises_with_available_listing(
        self, tmp_path: Path
    ) -> None:
        """Server-side validation still loud — CLI mirrors it client-side
        against the manifest, but the API must still reject bad YAMLs."""
        config = _write(
            tmp_path / "bad.yaml",
            """
include_dependencies: true
agents:
  - this-agent-does-not-exist
teams: []
workflows: []
knowledge: []
""".strip(),
        )
        with pytest.raises(DeploymentConfigError) as exc_info:
            resolve_deployment_plan(config)
        msg = str(exc_info.value)
        assert "this-agent-does-not-exist" in msg
        assert "Available agents" in msg
