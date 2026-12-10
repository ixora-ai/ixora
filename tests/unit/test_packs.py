"""Unit tests for ``app.packs`` — the pack-based component registry.

All tests are infra-free: components use fake ``lambda`` loaders, so nothing
imports an agent module or touches Postgres/MCP. The real catalog is exercised
only through metadata (``discover_packs``/``emit_manifest``), never by building.
"""

from __future__ import annotations

import json

import pytest

from app.packs import (
    Component,
    Pack,
    PackConfigError,
    agent,
    compile_packs,
    discover_packs,
    emit_manifest,
    knowledge,
    read_selection,
    resolve_selection,
    team,
    workflow,
    write_manifest,
)


def _obj(component_id: str) -> object:
    """A stand-in built object carrying an ``id`` like a real agno object."""
    return type("Built", (), {"id": component_id})()


def make_pack(
    pack_id: str,
    *,
    agents: tuple[Component, ...] = (),
    teams: tuple[Component, ...] = (),
    workflows: tuple[Component, ...] = (),
    knowledge_: tuple[Component, ...] = (),
    depends_on: tuple[str, ...] = (),
    gated_by: str | None = None,
) -> Pack:
    return Pack(
        id=pack_id,
        name=pack_id.title(),
        agents=agents,
        teams=teams,
        workflows=workflows,
        knowledge=knowledge_,
        depends_on=depends_on,
        gated_by=gated_by,
    )


def fake_agent(component_id: str, **kwargs: object) -> Component:
    """An agent component whose loader returns a fake object, no import."""
    obj = _obj(component_id)
    return Component("agents", component_id, lambda: obj, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Constructors + loaders
# ---------------------------------------------------------------------------


class TestConstructors:
    def test_constructors_attach_kind(self) -> None:
        assert agent("a", "m:x").kind == "agents"
        assert team("t", "m:x").kind == "teams"
        assert workflow("w", "m:x").kind == "workflows"
        assert knowledge("k", "m:x").kind == "knowledge"

    def test_loader_resolves_module_attr(self) -> None:
        comp = knowledge("json-dumps", "json:dumps")
        assert comp.load() is json.dumps

    def test_loader_rejects_missing_colon(self) -> None:
        with pytest.raises(PackConfigError, match="module.path:attribute"):
            agent("a", "no_colon_here")

    def test_loader_missing_attribute_raises_on_load(self) -> None:
        comp = knowledge("nope", "json:does_not_exist")
        with pytest.raises(PackConfigError, match="has no attribute"):
            comp.load()

    def test_components_concatenates_in_kind_order(self) -> None:
        pack = make_pack(
            "p",
            agents=(fake_agent("a"),),
            teams=(Component("teams", "t", lambda: None),),
            workflows=(Component("workflows", "w", lambda: None),),
            knowledge_=(Component("knowledge", "k", lambda: None),),
        )
        assert [c.id for c in pack.components()] == ["a", "t", "w", "k"]


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


class TestResolveSelection:
    def test_single_pack(self) -> None:
        pack = make_pack("core", agents=(fake_agent("a1"), fake_agent("a2")))
        plan = resolve_selection(["core"], packs=[pack])
        assert plan.selected_packs == ["core"]
        assert plan.selected_keys["agents"] == ["a1", "a2"]

    def test_depends_on_pulls_in_dependency(self) -> None:
        core = make_pack("core", agents=(fake_agent("a1"),))
        ext = make_pack("ext", depends_on=("core",), agents=(fake_agent("a2"),))
        plan = resolve_selection(["ext"], packs=[core, ext])
        assert set(plan.selected_packs) == {"ext", "core"}
        assert set(plan.selected_keys["agents"]) == {"a1", "a2"}

    def test_unknown_pack_raises(self) -> None:
        with pytest.raises(PackConfigError, match="Unknown pack 'ghost'"):
            resolve_selection(["ghost"], packs=[make_pack("core")])

    def test_unknown_depends_on_raises(self) -> None:
        broken = make_pack("broken", depends_on=("missing",))
        with pytest.raises(PackConfigError, match="Unknown pack 'missing'"):
            resolve_selection(["broken"], packs=[broken])

    def test_dedup_first_pack_wins(self) -> None:
        p1 = make_pack("p1", agents=(fake_agent("shared"),))
        p2 = make_pack("p2", agents=(fake_agent("shared"),))
        plan = resolve_selection(["p1", "p2"], packs=[p1, p2])
        assert plan.selected_keys["agents"] == ["shared"]

    def test_duplicate_pack_id_raises(self) -> None:
        dup = make_pack("dup")
        with pytest.raises(PackConfigError, match="Duplicate pack id"):
            resolve_selection(["dup"], packs=[dup, make_pack("dup")])


class TestGating:
    def test_gated_off_pack_excluded(self) -> None:
        # `a2a_interface` FeatureFlag defaults False.
        gated = make_pack("g", agents=(fake_agent("a"),), gated_by="a2a_interface")
        plan = resolve_selection(["g"], packs=[gated])
        assert plan.selected_packs == []
        assert plan.selected_keys["agents"] == []

    def test_gated_on_pack_included(self) -> None:
        # `agno_tracing` FeatureFlag defaults True.
        gated = make_pack("g", agents=(fake_agent("a"),), gated_by="agno_tracing")
        plan = resolve_selection(["g"], packs=[gated])
        assert plan.selected_packs == ["g"]

    def test_gated_component_excluded(self) -> None:
        comp = fake_agent("hidden", gated_by="a2a_interface")
        pack = make_pack("p", agents=(comp, fake_agent("shown")))
        plan = resolve_selection(["p"], packs=[pack])
        assert plan.selected_keys["agents"] == ["shown"]


class TestComponentNeeds:
    def test_satisfied_needs_ok(self) -> None:
        pack = make_pack(
            "p",
            agents=(fake_agent("a"), fake_agent("b", needs=("a",))),
        )
        plan = resolve_selection(["p"], packs=[pack])
        assert set(plan.selected_keys["agents"]) == {"a", "b"}

    def test_missing_need_raises(self) -> None:
        pack = make_pack("p", agents=(fake_agent("b", needs=("ghost",)),))
        with pytest.raises(PackConfigError, match="needs.*ghost"):
            resolve_selection(["p"], packs=[pack])


# ---------------------------------------------------------------------------
# compile_packs — builds objects via the loaders
# ---------------------------------------------------------------------------


class TestCompilePacks:
    def test_builds_objects_per_kind(self) -> None:
        pack = make_pack(
            "p",
            agents=(fake_agent("a"),),
            teams=(Component("teams", "t", lambda: _obj("t")),),
        )
        dep = compile_packs(["p"], packs=[pack])
        assert [a.id for a in dep.agents] == ["a"]
        assert [t.id for t in dep.teams] == ["t"]
        assert dep.workflows == []
        assert dep.selected_packs == ["p"]

    def test_loader_called_once_per_component(self) -> None:
        calls: list[str] = []

        def loader() -> object:
            calls.append("x")
            return _obj("a")

        pack = make_pack("p", agents=(Component("agents", "a", loader),))
        compile_packs(["p"], packs=[pack])
        assert calls == ["x"]


# ---------------------------------------------------------------------------
# Selection config
# ---------------------------------------------------------------------------


class TestReadSelection:
    def test_none_selects_all(self) -> None:
        ids, path = read_selection(None)
        assert ids == [p.id for p in discover_packs()]
        assert path is None

    def test_missing_file_selects_all(self, tmp_path) -> None:
        ids, path = read_selection(tmp_path / "absent.yaml")
        assert ids == [p.id for p in discover_packs()]
        assert path is None

    def test_all_keyword(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("packs: all\n")
        ids, path = read_selection(config)
        assert ids == [p.id for p in discover_packs()]
        assert path == config

    def test_missing_packs_key_selects_all(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("other: value\n")
        ids, _ = read_selection(config)
        assert ids == [p.id for p in discover_packs()]

    def test_explicit_list(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("packs:\n  - ibmi-core\n  - ibmi-core\n")
        ids, _ = read_selection(config)
        assert ids == ["ibmi-core"]  # de-duplicated

    def test_invalid_string_raises(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("packs: everything\n")
        with pytest.raises(PackConfigError, match="Invalid 'packs' value"):
            read_selection(config)

    def test_non_string_list_entry_raises(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("packs:\n  - 123\n")
        with pytest.raises(PackConfigError, match="list of pack ids"):
            read_selection(config)

    def test_non_mapping_raises(self, tmp_path) -> None:
        config = tmp_path / "c.yaml"
        config.write_text("- just\n- a\n- list\n")
        with pytest.raises(PackConfigError, match="YAML mapping"):
            read_selection(config)


class TestLoadDeployment:
    def test_load_deployment_builds_from_config(self, tmp_path, monkeypatch) -> None:
        pack = make_pack("p", agents=(fake_agent("a"),))
        monkeypatch.setattr("app.packs.discover_packs", lambda: (pack,))
        config = tmp_path / "c.yaml"
        config.write_text("packs:\n  - p\n")

        from app.packs import load_deployment

        dep = load_deployment(config)
        assert [a.id for a in dep.agents] == ["a"]
        assert dep.selected_packs == ["p"]
        assert dep.source_path == config


# ---------------------------------------------------------------------------
# Manifest — real catalog, infra-free
# ---------------------------------------------------------------------------


class TestManifest:
    def test_shape(self) -> None:
        manifest = emit_manifest()
        assert manifest["version"] == 2
        pack_ids = {p["id"] for p in manifest["packs"]}
        assert "ibmi-core" in pack_ids

    def test_core_components(self) -> None:
        manifest = emit_manifest()
        core = next(p for p in manifest["packs"] if p["id"] == "ibmi-core")
        ids = {c["id"] for c in core["components"]}
        assert "ibmi-team" in ids
        # The standalone IBM i agents are catalog manifests, not pack agents.
        assert not ids & {
            "ibmi-agent",
            "ibmi-security-agent",
            "ibmi-sysadmin-agent",
            "ibmi-knowledge-agent",
        }

    def test_default_true_gate_emits_null(self) -> None:
        # enable_builder defaults True -> opt-out -> gated_by null, not "requires".
        pack = make_pack("g", agents=(fake_agent("a"),), gated_by="enable_builder")
        manifest = emit_manifest(packs=[pack])
        assert manifest["packs"][0]["gated_by"] is None

    def test_hard_gate_resolves_env_alias(self) -> None:
        # A default-False flag (a2a_interface / A2A_INTERFACE) is a hard gate.
        pack = make_pack("g", agents=(fake_agent("a"),), gated_by="a2a_interface")
        manifest = emit_manifest(packs=[pack])
        assert manifest["packs"][0]["gated_by"] == "A2A_INTERFACE"

    def test_manifest_json_serializable(self) -> None:
        json.loads(json.dumps(emit_manifest()))

    def test_write_manifest(self, tmp_path) -> None:
        out = write_manifest(tmp_path / "m.json")
        written = json.loads(out.read_text())
        assert written["version"] == 2

    def test_version_defaults_to_constant(self) -> None:
        from app.packs import MANIFEST_VERSION

        assert emit_manifest()["version"] == MANIFEST_VERSION

    def test_version_override(self) -> None:
        assert emit_manifest(version=3)["version"] == 3

    def test_write_manifest_version_override(self, tmp_path) -> None:
        out = write_manifest(tmp_path / "m.json", version=5)
        assert json.loads(out.read_text())["version"] == 5


class TestPackFingerprint:
    """The per-pack ``version`` is a derived content digest, not a literal."""

    def _pack_version(self, pack: Pack) -> str:
        return emit_manifest(packs=[pack])["packs"][0]["version"]

    def test_pack_version_is_short_hex_digest(self) -> None:
        core = next(p for p in emit_manifest()["packs"] if p["id"] == "ibmi-core")
        assert core["version"] != "1.0"
        assert len(core["version"]) == 12
        int(core["version"], 16)  # a hex digest, not a semver literal

    def test_stable_across_calls(self) -> None:
        assert emit_manifest() == emit_manifest()

    def test_changes_when_component_added(self) -> None:
        base = make_pack("p", agents=(fake_agent("a"),))
        more = make_pack("p", agents=(fake_agent("a"), fake_agent("b")))
        assert self._pack_version(base) != self._pack_version(more)

    def test_changes_when_component_regated(self) -> None:
        # a2a_interface is a hard gate (default False) -> resolves to A2A_INTERFACE.
        plain = make_pack("p", agents=(fake_agent("a"),))
        gated = make_pack("p", agents=(fake_agent("a", gated_by="a2a_interface"),))
        assert self._pack_version(plain) != self._pack_version(gated)

    def test_ignores_label_and_description(self) -> None:
        plain = make_pack("p", agents=(fake_agent("a"),))
        cosmetic = make_pack(
            "p",
            agents=(fake_agent("a", label="Fancy", description="Docs reworded"),),
        )
        assert self._pack_version(plain) == self._pack_version(cosmetic)
