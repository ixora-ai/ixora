"""Unit tests for ``app.registry``.

Covers:
- ``_extract_string_constant`` against real and synthetic modules
- ``_agent_key`` fallback behavior and missing-AGENT_ID error path
- ``_agent_ref`` resolution and unknown-module error
- ``ComponentRef`` / ``ComponentSpec`` dataclass invariants
- ``REGISTRY`` and ``KIND_ORDER`` consistency
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from app.registry import (
    AGENTS,
    KIND_ORDER,
    LEGACY_DEFAULT_SELECTION,
    REGISTRY,
    ComponentRef,
    ComponentSpec,
    DeploymentConfigError,
    _agent_key,
    _agent_ref,
    _extract_string_constant,
    emit_manifest,
    ref,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def syn_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Yield a writer that creates importable synthetic modules under tmp_path."""
    monkeypatch.syspath_prepend(str(tmp_path))

    def _write(name: str, body: str) -> None:
        (tmp_path / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")
        # Bust importlib's caches so find_spec sees the new file
        sys.modules.pop(name, None)
        import importlib

        importlib.invalidate_caches()

    return _write


# ===========================================================================
# _extract_string_constant
# ===========================================================================


class TestExtractStringConstant:
    def test_real_module_with_agent_id(self) -> None:
        # security_assistant.py has AGENT_ID = "..." at module level
        result = _extract_string_constant("agents.security_assistant", "AGENT_ID")
        assert result is not None
        assert isinstance(result, str)

    def test_missing_submodule_returns_none(self) -> None:
        # Parent (agents) exists; child does not — find_spec returns None.
        assert _extract_string_constant("agents.does_not_exist_xyz", "AGENT_ID") is None

    def test_missing_constant_returns_none(self) -> None:
        # The agents package itself doesn't define AGENT_ID
        assert _extract_string_constant("agents", "AGENT_ID") is None

    def test_simple_assign(self, syn_module) -> None:
        syn_module("syn_simple", "AGENT_ID = 'hello-world'\n")
        assert _extract_string_constant("syn_simple", "AGENT_ID") == "hello-world"

    def test_annotated_assign(self, syn_module) -> None:
        syn_module("syn_ann", "AGENT_ID: str = 'annotated-value'\n")
        assert _extract_string_constant("syn_ann", "AGENT_ID") == "annotated-value"

    def test_non_string_constant_returns_none(self, syn_module) -> None:
        syn_module("syn_int", "AGENT_ID = 42\n")
        assert _extract_string_constant("syn_int", "AGENT_ID") is None

    def test_non_constant_value_returns_none(self, syn_module) -> None:
        syn_module("syn_call", "AGENT_ID = str(42)\n")
        assert _extract_string_constant("syn_call", "AGENT_ID") is None

    def test_multi_target_assignment(self, syn_module) -> None:
        syn_module("syn_multi", "AGENT_ID = OTHER = 'multi-target'\n")
        assert _extract_string_constant("syn_multi", "AGENT_ID") == "multi-target"
        assert _extract_string_constant("syn_multi", "OTHER") == "multi-target"

    def test_other_constants_ignored(self, syn_module) -> None:
        syn_module(
            "syn_mixed",
            """
            FOO = 'foo-value'
            AGENT_ID = 'right-answer'
            BAR: str = 'bar-value'
            """,
        )
        assert _extract_string_constant("syn_mixed", "AGENT_ID") == "right-answer"
        assert _extract_string_constant("syn_mixed", "FOO") == "foo-value"
        assert _extract_string_constant("syn_mixed", "BAR") == "bar-value"

    def test_constant_inside_function_not_found(self, syn_module) -> None:
        """Only top-level assignments count."""
        syn_module(
            "syn_nested",
            """
            def get_id():
                AGENT_ID = 'nested-not-found'
                return AGENT_ID
            """,
        )
        assert _extract_string_constant("syn_nested", "AGENT_ID") is None

    def test_decorated_call_form(self, syn_module) -> None:
        """NAME = wrapper("X") returns "X" — the form used by agents'
        ``NAME = system_agent_name("...")`` declarations."""
        syn_module(
            "syn_decorated",
            "NAME = system_agent_name('IBM i System Health Agent')\n",
        )
        assert (
            _extract_string_constant("syn_decorated", "NAME")
            == "IBM i System Health Agent"
        )

    def test_decorated_call_with_non_string_first_arg(self, syn_module) -> None:
        """str(42) — Call form whose first arg isn't a string — still returns None."""
        syn_module("syn_call_int", "AGENT_ID = str(42)\n")
        assert _extract_string_constant("syn_call_int", "AGENT_ID") is None

    def test_decorated_annotated_form(self, syn_module) -> None:
        """NAME: str = wrapper("X") also resolves."""
        syn_module(
            "syn_decorated_ann",
            "NAME: str = system_agent_name('Annotated Name')\n",
        )
        assert _extract_string_constant("syn_decorated_ann", "NAME") == "Annotated Name"

    def test_real_agent_name_decorated(self) -> None:
        """Verify against a real agent module that uses the decorated form."""
        assert (
            _extract_string_constant("agents.system_health", "NAME")
            == "IBM i System Health Agent"
        )


# ===========================================================================
# _agent_key
# ===========================================================================


class TestAgentKey:
    def test_returns_extracted_constant(self) -> None:
        key = _agent_key("agents.security_assistant")
        assert isinstance(key, str)
        assert len(key) > 0

    def test_falls_back_when_constant_missing(self) -> None:
        # `agents` package has no AGENT_ID; fallback is used
        assert _agent_key("agents", fallback="my-fallback") == "my-fallback"

    def test_raises_when_no_constant_and_no_fallback(self) -> None:
        with pytest.raises(DeploymentConfigError, match="agent key"):
            _agent_key("agents")

    def test_raises_for_missing_submodule_without_fallback(self) -> None:
        # Parent agents/ exists; child doesn't → spec is None → key is None
        with pytest.raises(DeploymentConfigError, match="agent key"):
            _agent_key("agents.does_not_exist_xyz")

    def test_extracted_wins_over_fallback(self) -> None:
        """When AGENT_ID is present, fallback is ignored."""
        real = _agent_key("agents.security_assistant", fallback="should-not-win")
        assert real != "should-not-win"


# ===========================================================================
# _agent_ref
# ===========================================================================


class TestAgentRef:
    def test_known_module_returns_ref(self) -> None:
        result = _agent_ref("agents.security_assistant")
        assert isinstance(result, ComponentRef)
        assert result.kind == "agents"
        assert result.key in AGENTS

    def test_unknown_module_raises(self) -> None:
        with pytest.raises(DeploymentConfigError, match="Unknown agent module"):
            _agent_ref("agents.fake_module_xyz")


# ===========================================================================
# Dataclasses
# ===========================================================================


class TestComponentRef:
    def test_frozen(self) -> None:
        r = ref("agents", "x")
        with pytest.raises(Exception):  # FrozenInstanceError
            r.kind = "teams"  # type: ignore[misc]

    def test_equality(self) -> None:
        assert ref("agents", "x") == ref("agents", "x")
        assert ref("agents", "x") != ref("teams", "x")
        assert ref("agents", "x") != ref("agents", "y")

    def test_hashable(self) -> None:
        s = {ref("agents", "x"), ref("agents", "x"), ref("teams", "y")}
        assert len(s) == 2


class TestComponentSpec:
    def test_default_dependencies_empty(self) -> None:
        spec = ComponentSpec(key="k", module="m", attr="a")
        assert spec.dependencies == ()

    def test_frozen(self) -> None:
        spec = ComponentSpec(key="k", module="m", attr="a")
        with pytest.raises(Exception):
            spec.key = "other"  # type: ignore[misc]

    def test_with_dependencies(self) -> None:
        deps = (ref("agents", "x"), ref("knowledge", "y"))
        spec = ComponentSpec(key="k", module="m", attr="a", dependencies=deps)
        assert spec.dependencies == deps


# ===========================================================================
# REGISTRY consistency
# ===========================================================================


class TestRegistryConsistency:
    def test_registry_has_all_kinds(self) -> None:
        assert set(REGISTRY.keys()) == {"agents", "teams", "workflows", "knowledge"}

    def test_kind_order_covers_each_registry_key(self) -> None:
        for kind, registry in REGISTRY.items():
            for key in registry:
                assert key in KIND_ORDER[kind], f"{kind}:{key} missing from KIND_ORDER"

    def test_kind_order_has_no_phantoms(self) -> None:
        for kind, ordered in KIND_ORDER.items():
            for key in ordered:
                assert key in REGISTRY[kind], (
                    f"{kind}:{key} in KIND_ORDER but not REGISTRY"
                )

    def test_legacy_defaults_subset_of_registry(self) -> None:
        for kind, defaults in LEGACY_DEFAULT_SELECTION.items():
            for key in defaults:
                assert key in REGISTRY[kind], (
                    f"{kind}:{key} in LEGACY_DEFAULT_SELECTION but not REGISTRY"
                )

    def test_team_dependencies_resolve(self) -> None:
        """Every dependency on a team or agent points at a real registry entry."""
        for kind, registry in REGISTRY.items():
            for key, spec in registry.items():
                for dep in spec.dependencies:
                    assert dep.key in REGISTRY[dep.kind], (
                        f"{kind}:{key} depends on missing {dep.kind}:{dep.key}"
                    )


# ===========================================================================
# emit_manifest
# ===========================================================================


class TestEmitManifest:
    def test_shape(self) -> None:
        manifest = emit_manifest()
        assert manifest["version"] == 1
        assert set(manifest["components"].keys()) == {
            "agents",
            "teams",
            "workflows",
            "knowledge",
        }

    def test_every_component_has_required_fields(self) -> None:
        manifest = emit_manifest()
        for kind, entries in manifest["components"].items():
            assert isinstance(entries, list), kind
            for entry in entries:
                assert set(entry.keys()) == {
                    "id",
                    "label",
                    "description",
                    "dependencies",
                    "gated_by",
                }, f"{kind}:{entry.get('id')}"
                assert isinstance(entry["id"], str) and entry["id"]
                assert isinstance(entry["label"], str) and entry["label"]
                assert isinstance(entry["description"], str)
                assert isinstance(entry["dependencies"], list)

    def test_dependency_shape(self) -> None:
        manifest = emit_manifest()
        for entries in manifest["components"].values():
            for entry in entries:
                for dep in entry["dependencies"]:
                    assert set(dep.keys()) == {"kind", "key"}
                    assert dep["kind"] in {"agents", "teams", "workflows", "knowledge"}

    def test_gated_agents_present_with_env_var(self) -> None:
        """Gated agents appear in the manifest regardless of whether their env
        var is set at manifest-emission time; ``gated_by`` records the gate."""
        manifest = emit_manifest()
        agents_by_id = {
            entry["id"]: entry for entry in manifest["components"]["agents"]
        }
        assert "ibmi-agent-builder" in agents_by_id
        assert agents_by_id["ibmi-agent-builder"]["gated_by"] == "IXORA_ENABLE_BUILDER"
        assert "ibmi-system-health-cli" in agents_by_id
        assert (
            agents_by_id["ibmi-system-health-cli"]["gated_by"]
            == "IXORA_ENABLE_EXPERIMENTAL"
        )
        assert "ibmi-learning" in agents_by_id
        assert agents_by_id["ibmi-learning"]["gated_by"] == "IXORA_ENABLE_LEARNING_DEMO"

    def test_ungated_agents_have_null_gated_by(self) -> None:
        manifest = emit_manifest()
        agents_by_id = {
            entry["id"]: entry for entry in manifest["components"]["agents"]
        }
        assert agents_by_id["ibmi-security-assistant"]["gated_by"] is None

    def test_agent_labels_match_module_names(self) -> None:
        """Labels come from each module's ``NAME`` constant (decorated form)."""
        manifest = emit_manifest()
        agents_by_id = {
            entry["id"]: entry for entry in manifest["components"]["agents"]
        }
        assert (
            agents_by_id["ibmi-system-health"]["label"] == "IBM i System Health Agent"
        )
        assert (
            agents_by_id["ibmi-security-assistant"]["label"] == "IBM i Security Agent"
        )

    def test_team_dependencies_serialized(self) -> None:
        manifest = emit_manifest()
        teams_by_id = {entry["id"]: entry for entry in manifest["components"]["teams"]}
        ibmi_team = teams_by_id["ibmi-team"]
        dep_keys = {(d["kind"], d["key"]) for d in ibmi_team["dependencies"]}
        assert ("agents", "ibmi-security-assistant") in dep_keys
        assert ("knowledge", "ibmi-knowledge") in dep_keys

    def test_json_serializable(self) -> None:
        import json

        # Round-trip through JSON to catch any non-serialisable values.
        json.dumps(emit_manifest())
