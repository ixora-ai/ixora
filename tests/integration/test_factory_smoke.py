"""Smoke test for the pack-based deployment path used by ``app.factory``.

We verify the plumbing end-to-end in two layers:

1. ``resolve_selection`` / ``read_selection`` — the pack resolver — is
   infra-free (it only reads declared metadata), so we always assert it
   produces the expected component ids.
2. ``load_deployment`` actually imports and constructs every selected
   component. That needs an embedder/model, so it is gated on OPENAI_API_KEY
   and skipped in CI — the same policy the old registry smoke test used.
"""

from __future__ import annotations

import os

import pytest

from app.packs import Deployment, load_deployment, read_selection, resolve_selection


class TestPackResolution:
    def test_default_selection_resolves(self) -> None:
        ids, source_path = read_selection(None)
        plan = resolve_selection(ids)
        assert "ibmi-core" in plan.selected_packs
        assert "ibmi-team" in plan.selected_keys["teams"]
        assert "ibmi-security-agent" in plan.selected_keys["agents"]
        assert "ibmi-knowledge" in plan.selected_keys["knowledge"]
        assert source_path is None

    def test_full_yaml_matches_all_packs(self) -> None:
        ids, _ = read_selection("app/config/deployments/full.yaml")
        plan = resolve_selection(ids)
        # `packs: all` reproduces the full deployment set (the multi-system
        # security team is gated out of ibmi-core).
        assert plan.selected_keys["agents"][:4] == [
            "ibmi-agent",
            "ibmi-security-agent",
            "ibmi-sysadmin-agent",
            "ibmi-knowledge-agent",
        ]
        assert plan.selected_keys["teams"] == ["ibmi-team"]
        assert plan.selected_keys["workflows"] == ["security-assessment-v2"]


class TestComponentLoading:
    def test_load_core_pack(self, tmp_path) -> None:
        if not os.environ.get("OPENAI_API_KEY"):
            pytest.skip("OPENAI_API_KEY required: agents construct an embedder")
        config = tmp_path / "deploy.yaml"
        config.write_text("packs:\n  - ibmi-core\n")
        dep = load_deployment(config)
        assert isinstance(dep, Deployment)
        assert len(dep.agents) == 4
        assert len(dep.teams) == 1
        assert len(dep.workflows) == 1
        assert len(dep.knowledge) == 3
