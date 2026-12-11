"""Every example agent outside ``ibmi-examples/ibmi-agents`` (which
``test_ibmi_agent_examples.py`` covers) compiles: its tool files, its
toolsets, its sources and the names of its tools across sources. Each named
source resolves to a fake stored connection of the source's type, so nothing
reaches a database."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.manifest import Bundle, compile_bundle
from tests.fixtures.dns import fake_source_dns
from tests.fixtures.examples import EXAMPLES_DIR, example, manifests, requires_examples
from tests.fixtures.manifests import fake_connection, load_bundle, stub_platform
from tests.yaml.test_ibmi_agent_examples import ADMIN, _BuiltinSkills

EXAMPLES = [p.parent for p in manifests("agent.yaml") if "ibmi-agents" not in p.parts]

pytestmark = requires_examples


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.manifest.v3 import named_connections

    stub_platform(monkeypatch)
    fake_source_dns(monkeypatch)
    monkeypatch.setattr("skills.router.get_skills_store", _BuiltinSkills)

    def resolve(manifest: Any, principal: Any) -> dict[str, Any]:
        return {
            source: fake_connection(
                name,
                type=manifest.sources[source]["type"],
                scope="instance",
                access="read_only",
            )
            for source, name in named_connections(manifest).items()
        }

    monkeypatch.setattr("sources.service.resolve_sources", resolve)


def test_there_are_examples() -> None:
    assert len(EXAMPLES) > 10


@pytest.mark.parametrize(
    "folder", EXAMPLES, ids=[str(p.relative_to(EXAMPLES_DIR)) for p in EXAMPLES]
)
def test_an_example_compiles(folder: Path) -> None:
    body = load_bundle(folder)
    compiled = compile_bundle(Bundle.model_validate(body), principal=ADMIN)
    assert compiled.agent_id == body["manifest"]["id"]
    assert compiled.config["instructions"].strip()


def _compile(name: str) -> Any:
    body = load_bundle(example(name))
    return compile_bundle(Bundle.model_validate(body), principal=ADMIN)


def test_shop_overview_has_a_postgres_and_a_mysql_source() -> None:
    compiled = _compile("shop-overview")
    deps = compiled.config["dependencies"]
    sources = deps["toolbox"]["sources"]
    assert {name: s["type"] for name, s in sources.items()} == {
        "shop": "postgres",
        "support": "mysql",
    }
    assert compiled.ibmi_sources == []


def test_ibmi_postgres_health_runs_each_tool_on_its_own_source() -> None:
    compiled = _compile("ibmi-postgres-health")
    deps = compiled.config["dependencies"]
    assert compiled.ibmi_sources == ["system"]
    assert deps["ibmi_default_source"] == "system"
    assert set(deps["toolbox"]["sources"]) == {"postgres"}
    assert set(deps["ibmi_tool_sources"].values()) == {"system"}
    assert {t["source"] for t in deps["toolbox"]["tools"].values()} == {"postgres"}
