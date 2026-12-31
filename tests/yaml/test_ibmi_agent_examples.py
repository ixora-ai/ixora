"""Every IBM i example manifest (``ibmi-examples/ibmi-agents/<id>``)
validates and compiles, its IBM i source taking the built-in tools its
prebuilt entry names."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from agents.tools.ibmi_studio_shared import RESERVED_TOOLSETS
from app.manifest import Bundle, compile_bundle
from app.manifest.schema import API_VERSION_V3
from auth.principals import Principal
from connections.service import Connection
from skills.store import SkillRecord
from tests.fixtures.examples import IBMI_EXAMPLES, manifests, requires_examples
from tests.fixtures.manifests import load_bundle, read_manifest, stub_platform

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = IBMI_EXAMPLES / "ibmi-agents"
SKILLS_DIR = ROOT / ".skills"
ADMIN = Principal(uuid4(), "admin", "admin", True)

EXAMPLES = (
    "ibmi-agent",
    "ibmi-knowledge-agent",
    "ibmi-security-agent",
    "ibmi-sysadmin-agent",
)


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """The platform stubbed, and a fake instance connection ``system`` (type
    ibmi, read_only) for every named source: nothing reaches an IBM i."""
    import sources.service as sources_mod

    stub_platform(monkeypatch)
    now = datetime.now(UTC)

    def resolve(principal: Principal, name: str) -> Connection:
        return Connection(
            id=uuid4(), owner="admin", name=name, host="ibmi.example.com",
            port=8076, user="AGENTSVC", system_name=None, release=None,
            special_authorities=[], group_profile=None, options={},
            tls_fingerprint=None, credential_version=1, created_at=now,
            updated_at=now, last_checked_at=None, last_used_at=None,
            type="ibmi", scope="instance",
        )  # fmt: skip

    monkeypatch.setattr(
        sources_mod, "get_connections_service", lambda: SimpleNamespace(resolve=resolve)
    )
    monkeypatch.setattr("skills.router.get_skills_store", _BuiltinSkills)
    # The built-in knowledge bases the examples name, without pgvector.
    monkeypatch.setattr(
        "registry.databases.create_knowledge_entries",
        lambda: [
            SimpleNamespace(name=name, vector_db=SimpleNamespace(table_name=table))
            for name, table in (
                ("IBM i Security Knowledge", "security_knowledge"),
                ("User Documents", "user_knowledge"),
            )
        ],
    )


class _BuiltinSkills:
    """The builtin skills the image syncs from ``.skills/``, without a
    database."""

    def resolve(self, name: str, *, person: Any, scope: Any = None) -> Any:
        found = (SKILLS_DIR / name / "SKILL.md").is_file()
        return ("builtin", None) if found and scope in (None, "builtin") else None

    def get(self, name: str, *, scope: Any, owner: Any = None, version: Any = None):
        return SkillRecord(
            id=f"builtin-{name}", name=name, version=1, scope="builtin",
            owner=None, description="d", instructions="i", frontmatter={},
            files={"SKILL.md": "x"}, content_hash="h",
            created_at=datetime(2026, 12, 1, tzinfo=UTC),
        )  # fmt: skip


def _compile(agent_id: str) -> Any:
    body = load_bundle(EXAMPLES_DIR / agent_id)
    return compile_bundle(Bundle.model_validate(body), principal=ADMIN)


@requires_examples
def test_the_examples_are_the_agents_the_team_names() -> None:
    """The folder of each example holds an agent manifest, and the team
    example names exactly these agents."""
    found = tuple(
        sorted(p.parent.name for p in manifests("agent") if EXAMPLES_DIR in p.parents)
    )
    assert found == EXAMPLES
    (team_file,) = [p for p in manifests("team") if p.parent.name == "ibmi-team"]
    team = read_manifest(team_file)
    assert sorted(team["members"]) == list(EXAMPLES)


@requires_examples
@pytest.mark.parametrize("agent_id", EXAMPLES)
def test_an_example_manifest_compiles(agent_id: str) -> None:
    folder: Path = EXAMPLES_DIR / agent_id
    body = load_bundle(folder)
    assert body["manifest"]["apiVersion"] == API_VERSION_V3
    assert body["manifest"]["id"] == agent_id
    compiled = _compile(agent_id)
    assert compiled.agent_id == agent_id
    assert compiled.config["instructions"].strip()
    names = [t["name"] for t in compiled.config["tools"]]
    if agent_id == "ibmi-knowledge-agent":
        assert compiled.ibmi_sources == []
        assert not any(t.get("toolkit") == "ibmi" for t in compiled.config["tools"])
        return
    # One ibmi source, system, taking sql, discovery and cl, and the
    # carriers of its YAML toolsets.
    assert compiled.ibmi_sources == ["system"]
    assert compiled.definition["ibmi"]["prebuilt"]["source"] == "system"
    assert compiled.config["dependencies"]["ibmi_default_source"] == "system"
    for tools in RESERVED_TOOLSETS.values():
        assert set(tools) <= set(names)
    assert {"list_tools", "describe_tool", "run_tool"} <= set(names)
    assert compiled.config["dependencies"]["ibmi_toolsets"]
    assert not set(RESERVED_TOOLSETS) & set(
        compiled.config["dependencies"]["ibmi_toolsets"]
    )


@requires_examples
def test_only_the_security_agent_has_write_tools() -> None:
    writes = {
        agent_id: "run_write_tool"
        in [t["name"] for t in _compile(agent_id).config["tools"]]
        for agent_id in EXAMPLES
    }
    assert writes == {
        "ibmi-agent": False,
        "ibmi-knowledge-agent": False,
        "ibmi-security-agent": True,
        "ibmi-sysadmin-agent": False,
    }


def test_no_yaml_toolset_takes_a_reserved_name() -> None:
    from agents.utils.tools import list_toolsets

    assert not set(RESERVED_TOOLSETS) & set(list_toolsets())
