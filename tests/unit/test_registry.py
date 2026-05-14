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
    _ENV_GATED_AGENTS,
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
# Decorated string constants (NAME = system_agent_name("X") form)
# ===========================================================================


class TestExtractDecoratedConstant:
    """The Call branch was added so emit_manifest() can read agent NAMEs
    without importing the module. Bare strings and annotated strings still
    behave as before."""

    def test_decorated_call_with_string_arg(self, syn_module) -> None:
        syn_module("syn_dec", "NAME = wrapper('decorated-value')\n")
        assert _extract_string_constant("syn_dec", "NAME") == "decorated-value"

    def test_decorated_call_with_non_string_arg_returns_none(self, syn_module) -> None:
        # `str(42)` is a Call but its first arg is not a string Constant.
        syn_module("syn_dec_int", "NAME = wrapper(42)\n")
        assert _extract_string_constant("syn_dec_int", "NAME") is None

    def test_decorated_call_with_no_args_returns_none(self, syn_module) -> None:
        syn_module("syn_dec_empty", "NAME = wrapper()\n")
        assert _extract_string_constant("syn_dec_empty", "NAME") is None

    def test_annotated_decorated_call(self, syn_module) -> None:
        syn_module("syn_dec_ann", "NAME: str = wrapper('annotated-decorated')\n")
        assert _extract_string_constant("syn_dec_ann", "NAME") == "annotated-decorated"

    def test_real_agent_name_extracted_from_decorated_form(self) -> None:
        # agents/ibmi_assistant.py uses NAME = system_agent_name("...") — the
        # exact pattern emit_manifest() relies on.
        label = _extract_string_constant("agents.ibmi_assistant", "NAME")
        assert label is not None
        assert "IBM i Assistant" in label


# ===========================================================================
# emit_manifest()
# ===========================================================================


class TestEmitManifest:
    def test_top_level_shape(self) -> None:
        manifest = emit_manifest()
        assert manifest["version"] == 1
        assert set(manifest["components"].keys()) == {
            "agents",
            "teams",
            "workflows",
            "knowledge",
        }

    def test_every_agent_in_registry_appears(self) -> None:
        manifest = emit_manifest()
        ids = {entry["id"] for entry in manifest["components"]["agents"]}
        for key in AGENTS:
            assert key in ids, f"agent {key} missing from manifest"

    def test_env_gated_agents_appear_even_when_disabled(self) -> None:
        """The manifest must be deterministic regardless of build-time env
        state — gated agents that aren't currently loaded into AGENTS still
        appear in the manifest.

        Default-false flags emit ``gated_by: <env var>`` (hard gate, CLI
        shows "(requires X)"). Default-true flags emit ``gated_by: null``
        (opt-out, not a hard gate)."""
        from config import settings

        manifest = emit_manifest()
        manifest_agents = {a["id"]: a for a in manifest["components"]["agents"]}
        feature_fields = type(settings.features).model_fields

        for flag, (module, _attr, _deps) in _ENV_GATED_AGENTS:
            key = _agent_key(module)
            assert key in manifest_agents, (
                f"env-gated agent {key} missing from manifest"
            )
            field = feature_fields[flag]
            expected = None if field.default is True else (field.alias or flag)
            assert manifest_agents[key]["gated_by"] == expected

    def test_ungated_agents_have_null_gated_by(self) -> None:
        from config import settings

        manifest = emit_manifest()
        feature_fields = type(settings.features).model_fields
        hard_gated_modules = {
            entry[0]
            for flag, entry in _ENV_GATED_AGENTS
            if feature_fields[flag].default is not True
        }
        for agent in manifest["components"]["agents"]:
            spec = AGENTS.get(agent["id"])
            # Skip hard-gated synthesised entries (non-null gated_by).
            if spec is None or spec.module in hard_gated_modules:
                continue
            assert agent["gated_by"] is None, (
                f"{agent['id']} unexpectedly carries gated_by={agent['gated_by']}"
            )

    def test_dependencies_serialised_as_kind_key_dicts(self) -> None:
        manifest = emit_manifest()
        agent = next(
            a
            for a in manifest["components"]["agents"]
            if a["id"] == "ibmi-security-assistant"
        )
        assert {"kind": "knowledge", "key": "ibmi-knowledge"} in agent["dependencies"]
        assert {"kind": "knowledge", "key": "security-knowledge"} in agent[
            "dependencies"
        ]

    def test_labels_falls_back_to_id_when_no_NAME(self, monkeypatch) -> None:
        """If a module has no NAME constant the label should fall back to id."""
        # Patch _extract_string_constant to simulate a module without NAME.
        from app import registry as registry_mod

        original = registry_mod._extract_string_constant

        def fake_extract(module: str, name: str) -> str | None:
            if name == "NAME":
                return None
            return original(module, name)

        monkeypatch.setattr(registry_mod, "_extract_string_constant", fake_extract)
        manifest = registry_mod.emit_manifest()
        for kind in ("agents", "teams", "workflows", "knowledge"):
            for entry in manifest["components"][kind]:
                assert entry["label"] == entry["id"]

    def test_manifest_is_json_serialisable(self) -> None:
        import json

        # Just round-trip through json — catches any non-serialisable values.
        round_tripped = json.loads(json.dumps(emit_manifest()))
        assert round_tripped["version"] == 1
