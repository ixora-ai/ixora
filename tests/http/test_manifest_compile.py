"""The bundle compiler: files, sources, definition, digest, config.

Read-only, so only the registry database handle (its id is what
``_resolve_db_in_config`` stamps), the knowledge registry, and the model
catalog are stubbed; toolsets and models come from the real catalogs.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import yaml
from pydantic import SecretStr, ValidationError

from agents.config import DEFAULT_MODEL_ID
from app.manifest import Bundle, ManifestError, compile_bundle
from app.manifest.bundle import MAX_FILE_BYTES
from auth.principals import Principal
from learning import LEARNING_MACHINE_NAME
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    ORDER_HOLDS_FILE,
    OTHER_MODEL,
    load_bundle,
    stub_named_connections,
    stub_platform,
)

ALICE = Principal(uuid4(), "alice", "member", False)
BOB = Principal(uuid4(), "bob", "member", False)
ROOT = Principal(uuid4(), "root", "admin", True)

_TOOL = {
    "description": "Rows of one table",
    "statement": "SELECT * FROM APPLIB.T FETCH FIRST :limit ROWS ONLY",
    "parameters": [{"name": "limit", "type": "integer", "default": 10}],
}


@pytest.fixture(autouse=True)
def platform(monkeypatch) -> None:
    stub_platform(monkeypatch)
    stub_named_connections(monkeypatch)


def manifest(**fields: Any) -> dict[str, Any]:
    return {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": "t-agent",
        "name": "T Agent",
        **fields,
    }


def compile_(body: dict[str, Any]) -> Any:
    return compile_bundle(Bundle.model_validate(body))


def compile_manifest(**fields: Any) -> Any:
    return compile_({"manifest": manifest(**fields)})


# --------------------------------------------------------------------------
# the spec's agents
# --------------------------------------------------------------------------


def test_folder_agent_compiles_with_two_sources() -> None:
    bundle = load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0", commit="3f9c2e1")
    compiled = compile_(bundle)
    config = compiled.config

    assert compiled.agent_id == "order-holds"
    # The load hook reads the id before agno sets it on the agent.
    assert config["id"] == "order-holds"
    assert config["name"] == "Order Holds"
    assert config["instructions"].startswith("You manage order holds")
    assert config["model"]["id"] == DEFAULT_MODEL_ID.split(":", 1)[1]
    assert config["db"]["id"] == "agentos-db"
    # No prebuilt source: only the methods that run the agent's own tools.
    assert [t["name"] for t in config["tools"]] == [
        "run_tool",
        "run_write_tool",
        "describe_tool",
        "list_tools",
    ]

    deps = config["dependencies"]
    assert deps["ibmi_tool_sources"] == {
        "list_holds": "inspect",
        "customer_credit": "inspect",
        "order_history": "inspect",
        "release_hold": "release",
    }
    assert deps["ibmi_default_source"] is None
    assert deps["ibmi_toolsets"] == []
    assert deps["ibmi_extra_tools"] == list(deps["ibmi_tool_sources"])
    assert sorted(deps["sources"]) == ["inspect", "release"]
    assert "ibmi_profiles" not in deps
    release = compiled.definition["requires"]["release"]
    assert release["sql_privileges"] == [
        {"privilege": "EXECUTE", "on": "PROCEDURE ORDLIB.RELEASE_HOLD"}
    ]
    assert release["special_authorities"] == []
    stored = yaml.safe_load(deps["ibmi_tools"])["tools"]
    assert stored["release_hold"]["confirm"] is True
    assert "security" not in stored["release_hold"]
    assert compiled.definition["ibmi"]["tools"]["release_hold"]["source"] == "release"

    assert config["metadata"] == {
        "ixora": {
            "manifest": "ixora/v3",
            "managed_by": "manifest",
            "digest": compiled.digest,
            "source": {"ref": "v1.0.0", "commit": "3f9c2e1", "dirty": False},
            "model_hint": None,
        }
    }
    assert config["ixora_definition"] == compiled.definition
    assert compiled.definition["instructions"] == config["instructions"]
    assert compiled.warnings == []


def test_single_file_agent_runs_its_tool_on_its_source() -> None:
    compiled = compile_(load_bundle(ORDER_HOLDS_FILE))
    deps = compiled.config["dependencies"]
    assert deps["ibmi_tool_sources"] == {"list_holds": "inspect"}
    assert compiled.definition["ibmi"]["tools"]["list_holds"]["source"] == "inspect"


def _ibmi(**tools: dict[str, Any]) -> dict[str, Any]:
    """Manifest fields: one named ibmi source ``system`` and ``tools`` on it."""
    return {
        "sources": {"system": {"type": "ibmi", "connection": "acmedev"}},
        "tools": {
            name: {"type": "ibmi-sql", "source": "system", **tool}
            for name, tool in tools.items()
        },
    }


_NOT_A_QUERY = (
    "tools.release: the statement changes data or calls a procedure, and "
    "without confirm: true the IBM i refuses it at run time."
)


@pytest.mark.parametrize(
    "tool",
    [
        {"description": "x", "statement": "CALL ORDLIB.RELEASE_HOLD(1)"},
        {"description": "x", "statement": "DELETE FROM ORDLIB.HOLDLOG"},
    ],
)
def test_a_tool_that_is_not_a_query_and_not_confirmed_warns(
    tool: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``run_tool`` will refuse it whatever the connection's access; the
    warning changes nothing that is stored."""
    warned = compile_manifest(**_ibmi(rows=_TOOL, release=tool))
    assert warned.warnings == [_NOT_A_QUERY]

    monkeypatch.setattr("app.manifest.compile._not_queries", lambda tools: [])
    quiet = compile_manifest(**_ibmi(rows=_TOOL, release=tool))
    assert (quiet.digest, quiet.config) == (warned.digest, warned.config)


def test_a_confirmed_tool_and_a_query_do_not_warn() -> None:
    write = {
        "description": "x",
        "statement": "CALL ORDLIB.RELEASE_HOLD(1)",
        "confirm": True,
    }
    compiled = compile_manifest(**_ibmi(rows=_TOOL, release=write))
    assert compiled.warnings == []


def test_security_on_a_tool_is_refused() -> None:
    with pytest.raises(ManifestError) as exc:
        compile_manifest(**_ibmi(rows={**_TOOL, "security": {"readOnly": False}}))
    assert exc.value.detail == (
        "tools.rows: security.readOnly is gone: use confirm: true on a tool "
        "that changes data"
    )


def test_minimal_manifest_has_no_custom_tools() -> None:
    config = compile_manifest().config
    deps = config["dependencies"]
    assert "ibmi_tools" not in deps
    assert deps["ibmi_tool_sources"] == {}
    assert config["instructions"] == ""
    assert config["description"] == ""


# --------------------------------------------------------------------------
# digest
# --------------------------------------------------------------------------


def test_digest_ignores_git_source() -> None:
    a = compile_(load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0", commit="aaa"))
    b = compile_(load_bundle(ORDER_HOLDS_DIR, ref="main", commit="bbb", dirty=True))
    assert a.digest == b.digest
    assert a.config["metadata"] != b.config["metadata"]


def test_company_is_on_by_default_and_false_is_stored_for_the_load() -> None:
    """The load hook attaches the Company tools unless ``dependencies``
    says ``company: false``; the definition carries only the opt-out, so a
    manifest that keeps the tools has the digest it had before the field."""
    on, off = compile_manifest(), compile_manifest(company=False)

    assert "company" not in on.definition
    assert "company" not in on.config["dependencies"]
    assert off.definition["company"] is False
    assert off.config["dependencies"]["company"] is False
    assert on.digest != off.digest


def test_digest_follows_the_definition() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    before = compile_(body).digest
    body["files"]["instructions.md"] += "- Be terse.\n"
    assert compile_(body).digest != before


# --------------------------------------------------------------------------
# model preference (D8)
# --------------------------------------------------------------------------


def test_model_hint_in_catalog_is_used() -> None:
    compiled = compile_manifest(model=OTHER_MODEL)
    assert compiled.config["model"]["id"] == "claude-haiku-4-5"
    assert compiled.config["metadata"]["ixora"]["model_hint"] == OTHER_MODEL
    assert compiled.warnings == []


def test_model_hint_outside_catalog_warns_and_uses_default() -> None:
    compiled = compile_manifest(model="openai:gpt-4o")
    assert compiled.config["model"]["id"] == DEFAULT_MODEL_ID.split(":", 1)[1]
    assert compiled.config["metadata"]["ixora"]["model_hint"] == "openai:gpt-4o"
    assert compiled.warnings == [
        "model 'openai:gpt-4o' is not in this instance's catalog; the agent runs "
        "on the instance default unless `ixora agents set-model` overrides it."
    ]


# --------------------------------------------------------------------------
# model roles
# --------------------------------------------------------------------------


def test_model_roles_in_catalog_are_recorded_and_not_stored() -> None:
    """The roles are in the definition (so diff and versions see them) and
    resolved again at load, so the config carries none."""
    compiled = compile_manifest(
        model=OTHER_MODEL, reasoning_model=OTHER_MODEL, followup_model=OTHER_MODEL
    )

    assert compiled.definition["reasoning_model"] == OTHER_MODEL
    assert compiled.definition["followup_model"] == OTHER_MODEL
    assert "reasoning_model" not in compiled.config
    assert "followup_model" not in compiled.config
    assert compiled.warnings == []


def test_model_roles_outside_catalog_warn_that_they_are_off() -> None:
    compiled = compile_manifest(
        reasoning_model="openai:o3", followup_model="openai:gpt-4o-mini"
    )

    assert compiled.definition["reasoning_model"] == "openai:o3"
    assert compiled.warnings == [
        "reasoning_model 'openai:o3' is not in this instance's catalog; the "
        "agent runs with no reasoning step.",
        "followup_model 'openai:gpt-4o-mini' is not in this instance's "
        "catalog; the agent suggests no follow-up prompts.",
    ]


def test_a_manifest_without_roles_keeps_its_digest() -> None:
    """The roles are written only when set, so a manifest from before them
    re-applies unchanged."""
    plain = compile_manifest()

    assert "reasoning_model" not in plain.definition
    assert "followup_model" not in plain.definition
    assert compile_manifest(reasoning_model=OTHER_MODEL).digest != plain.digest


@pytest.mark.parametrize(
    "options",
    [
        {"reasoning_model": OTHER_MODEL},
        {"followup_model": OTHER_MODEL},
        {"followups": {"model": "openai:o3"}},
    ],
)
def test_options_cannot_name_a_role_model(options: dict[str, Any]) -> None:
    """A role model in ``options`` would bypass the catalog."""
    with pytest.raises(ManifestError, match="options: "):
        compile_manifest(options=options)


def test_a_followups_mapping_beside_followup_model_is_refused() -> None:
    with pytest.raises(ManifestError, match="followup_model"):
        compile_manifest(
            followup_model=OTHER_MODEL, options={"followups": {"num_followups": 2}}
        )


# --------------------------------------------------------------------------
# options, knowledge, learning, metadata
# --------------------------------------------------------------------------


def test_options_knowledge_learning_and_metadata() -> None:
    compiled = compile_manifest(
        options={"num_history_runs": 3, "markdown": True},
        knowledge="User Documents",
        learning=True,
        metadata={"owner": "ops"},
    )
    config = compiled.config
    assert config["num_history_runs"] == 3
    assert config["markdown"] is True
    assert config["knowledge"] == {"name": "User Documents"}
    assert config["learning"] == {"name": LEARNING_MACHINE_NAME}
    assert config["metadata"]["owner"] == "ops"
    assert config["metadata"]["ixora"]["managed_by"] == "manifest"
    assert compiled.definition["metadata"] == {"owner": "ops"}


@pytest.mark.parametrize(
    ("value", "mode"),
    [(True, "own"), ("shared", "shared"), ("isolated", "isolated")],
)
def test_each_learning_value_stores_its_mode(value: Any, mode: str) -> None:
    """``true`` is stored as ``own``; every mode names the registry's machine,
    and the loader picks the agent's own one from the marker."""
    compiled = compile_manifest(learning=value)
    assert compiled.config["learning"] == {"name": LEARNING_MACHINE_NAME}
    assert compiled.config["dependencies"]["learning"] == mode
    assert compiled.definition["learning"] == value


def test_learning_off_stores_no_machine_and_no_marker() -> None:
    compiled = compile_manifest(learning=False)
    assert "learning" not in compiled.config
    assert "learning" not in compiled.config["dependencies"]
    assert compiled.definition["learning"] is False


def test_learning_left_out_is_own() -> None:
    compiled = compile_manifest()
    assert compiled.config["dependencies"]["learning"] == "own"
    assert compiled.definition["learning"] is True
    assert compiled.digest == compile_manifest(learning=True).digest


def test_default_learning_on_an_id_with_a_dot_is_shared() -> None:
    """The refusal is for a written value; the default falls back."""
    compiled = compile_manifest(id="sales.eu")
    assert compiled.config["dependencies"]["learning"] == "shared"


def test_default_learning_gives_way_to_legacy_memory() -> None:
    """The refusal is for a written value; the default leaves learning off."""
    compiled = compile_manifest(options={"enable_agentic_memory": True})
    assert "learning" not in compiled.config["dependencies"]
    assert compiled.definition["learning"] is False
    with pytest.raises(ManifestError):
        compile_manifest(learning=True, options={"enable_agentic_memory": True})


def test_an_unknown_learning_value_is_refused() -> None:
    with pytest.raises(ValidationError):
        compile_manifest(learning="team")


@pytest.mark.parametrize("value", [True, "isolated"])
def test_an_own_namespace_needs_an_id_without_a_dot(value: Any) -> None:
    """An own namespace writes each ``_`` as ``.``, so ``a.b`` and ``a_b``
    would share one."""
    with pytest.raises(ManifestError) as exc:
        compile_manifest(id="sales.eu", learning=value)
    assert "without '.'" in exc.value.detail


def test_shared_learning_takes_an_id_with_a_dot() -> None:
    compiled = compile_manifest(id="sales.eu", learning="shared")
    assert compiled.config["dependencies"]["learning"] == "shared"


def test_search_chat_history_is_an_option() -> None:
    """agno 3.3's tool over the run's own session, set like read_chat_history
    (``tests/integration/test_search_chat_history.py`` runs it)."""
    compiled = compile_manifest(options={"search_chat_history": True})
    assert compiled.config["search_chat_history"] is True
    assert compiled.definition["options"] == {"search_chat_history": True}


# --------------------------------------------------------------------------
# skills
# --------------------------------------------------------------------------


class _FakeSkillsStore:
    """``ibmi`` in the builtin, instance and alice's scopes; bob's own
    ``ops-runbook``."""

    def __init__(self) -> None:
        from skills.store import SkillRecord

        def rec(id_: str, name: str, version: int, scope: str, owner=None):
            return SkillRecord(
                id=id_,
                name=name,
                version=version,
                scope=scope,  # type: ignore[arg-type]
                owner=owner,
                description="d",
                instructions="i",
                frontmatter={},
                files={"SKILL.md": "x"},
                content_hash=id_,
                created_at=datetime(2026, 9, 17, tzinfo=UTC),
            )

        self.rows = [
            rec("b1", "ibmi", 1, "builtin"),
            rec("i1", "ibmi", 1, "instance"),
            rec("a1", "ibmi", 1, "personal", "alice"),
            rec("a2", "ibmi", 2, "personal", "alice"),
            rec("r1", "ops-runbook", 1, "personal", "bob"),
            rec("r2", "ops-runbook", 2, "personal", "bob"),
        ]

    def resolve(self, name, *, person, scope=None):
        for candidate in ("personal", "instance", "builtin"):
            owner = person if candidate == "personal" else None
            if scope in (None, candidate) and any(
                (r.name, r.scope, r.owner) == (name, candidate, owner)
                for r in self.rows
            ):
                if candidate != "personal" or person is not None:
                    return candidate, owner
        return None

    def get(self, name, *, scope, owner=None, version=None):
        rows = [
            r
            for r in self.rows
            if (r.name, r.scope, r.owner) == (name, scope, owner)
            and (version is None or r.version == version)
        ]
        return max(rows, key=lambda r: r.version, default=None)


@pytest.fixture
def skills_store(monkeypatch) -> _FakeSkillsStore:
    store = _FakeSkillsStore()
    monkeypatch.setattr("skills.router.get_skills_store", lambda: store)
    return store


def _with_skills(refs: list[Any], principal: Principal | None = ALICE) -> Any:
    body = {"manifest": manifest(skills=refs)}
    return compile_bundle(Bundle.model_validate(body), principal=principal)


def test_a_skill_name_resolves_for_the_applier_and_is_pinned(skills_store) -> None:
    alice = _with_skills(["ibmi"])
    assert alice.config["dependencies"]["skills"] == [
        {"id": "a2", "name": "ibmi", "version": 2}
    ]
    assert alice.definition["skills"] == [
        {"name": "ibmi", "version": 2, "scope": "personal", "owner": "alice"}
    ]
    assert [s.model_dump() for s in alice.skills] == [
        {"name": "ibmi", "scope": "personal", "owner": "alice", "version": 2}
    ]

    # Bob has no ibmi of his own: the instance one; without an applier too.
    for principal in (BOB, ROOT, None):
        other = _with_skills(["ibmi"], principal)
        assert other.config["dependencies"]["skills"][0]["id"] == "i1"
        assert other.definition["skills"] == [
            {"name": "ibmi", "version": 1, "scope": "instance"}
        ]
    # The same manifest resolved to another scope is another definition.
    assert _with_skills(["ibmi"], BOB).digest != alice.digest


def test_a_skill_reference_may_pick_a_scope_and_a_version(skills_store) -> None:
    builtin = _with_skills([{"name": "ibmi", "scope": "builtin"}])
    assert builtin.config["dependencies"]["skills"][0]["id"] == "b1"
    assert builtin.skills[0].scope == "builtin"

    pinned = _with_skills([{"name": "ibmi", "version": 1}])
    assert pinned.config["dependencies"]["skills"][0]["id"] == "a1"
    assert pinned.digest != _with_skills(["ibmi"]).digest


@pytest.mark.parametrize(
    ("skills", "principal", "fragment"),
    [
        (["nope"], ALICE, "skills: unknown skill 'nope';"),
        # Another person's personal skill is never a candidate.
        (["ops-runbook"], ALICE, "skills: unknown skill 'ops-runbook';"),
        (["ops-runbook"], ROOT, "skills: unknown skill 'ops-runbook';"),
        (
            [{"name": "ibmi", "version": 9}],
            ALICE,
            "unknown skill 'ibmi' version 9 (personal: alice)",
        ),
        (
            [{"name": "ops-runbook", "scope": "instance"}],
            BOB,
            "unknown skill 'ops-runbook' (instance)",
        ),
        ([{"path": "./skills/x"}], ALICE, "skills: unresolved path"),
        (["ibmi", {"name": "ibmi", "scope": "builtin"}], ALICE, "listed twice"),
        (["ops-runbook", "bob/ops-runbook"], BOB, "listed twice"),
        (
            [{"name": "ops-runbook", "owner": "carol"}],
            ALICE,
            "unknown skill 'ops-runbook' (personal: carol)",
        ),
        (["bob/"], ALICE, "'bob/' is neither a name nor owner/name"),
        (["/ops-runbook"], ALICE, "is neither a name nor owner/name"),
    ],
)
def test_bad_skill_references(skills_store, skills, principal, fragment) -> None:
    with pytest.raises(ManifestError) as exc:
        _with_skills(skills, principal)
    assert fragment in exc.value.detail


def test_bob_resolves_his_own_personal_skill(skills_store) -> None:
    compiled = _with_skills([{"name": "ops-runbook", "version": 1}], BOB)
    assert compiled.config["dependencies"]["skills"][0]["id"] == "r1"
    assert compiled.skills[0].owner == "bob"


@pytest.mark.parametrize("principal", [ALICE, ROOT, None])
def test_an_owner_reference_reaches_another_members_skill(
    skills_store, principal
) -> None:
    shorthand = _with_skills(["bob/ops-runbook"], principal)
    assert shorthand.config["dependencies"]["skills"] == [
        {"id": "r2", "name": "ops-runbook", "version": 2}
    ]
    assert shorthand.definition["skills"] == [
        {"name": "ops-runbook", "version": 2, "scope": "personal", "owner": "bob"}
    ]
    assert [s.model_dump() for s in shorthand.skills] == [
        {"name": "ops-runbook", "scope": "personal", "owner": "bob", "version": 2}
    ]
    obj = _with_skills([{"name": "ops-runbook", "owner": "bob"}], principal)
    assert obj.digest == shorthand.digest
    pinned = _with_skills(
        [{"name": "ops-runbook", "owner": "bob", "version": 1}], principal
    )
    assert pinned.config["dependencies"]["skills"][0]["id"] == "r1"


def test_an_owner_reference_never_falls_back(skills_store) -> None:
    # Bob has no ibmi of his own: alice/bob/instance ibmi are not candidates.
    with pytest.raises(ManifestError) as exc:
        _with_skills(["bob/ibmi"], ALICE)
    assert "unknown skill 'ibmi' (personal: bob)" in exc.value.detail
    # alice/ibmi is alice's own, the same pin as her bare name.
    assert _with_skills(["alice/ibmi"]).digest == _with_skills(["ibmi"]).digest


# --------------------------------------------------------------------------
# toolkits
# --------------------------------------------------------------------------

GITHUB_ID = uuid4()
INSTANCE_GITHUB_ID = uuid4()


def _toolkit(name: str, scope: str, owner: str | None, **fields: Any) -> Any:
    from toolkits.service import Toolkit

    return Toolkit(
        **{
            "id": uuid4(),
            "name": name,
            "scope": scope,
            "owner": owner if scope == "personal" else None,
            "added_by": owner if scope == "instance" else None,
            "builtin": False,
            "url": f"https://{name}.example.com/mcp",
            "host": f"{name}.example.com",
            "transport": "streamable-http",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
            "tool_name_prefix": name,
            "timeout_seconds": 30,
            "header_names": ["Authorization"],
            "created_at": None,
            "updated_at": None,
            **fields,
        }
    )


class _FakeToolkits:
    """alice's own ``github``, an instance ``github`` and ``wiki``, bob's own
    ``jira``."""

    def __init__(self) -> None:
        self.rows = [
            _toolkit(
                "github",
                "personal",
                "alice",
                id=GITHUB_ID,
                include_tools=["search_issues", "create_issue", "delete_repo"],
                exclude_tools=["delete_repo"],
            ),
            _toolkit(
                "github",
                "instance",
                "root",
                id=INSTANCE_GITHUB_ID,
                host="ghe.acmedev.example.com",
            ),
            _toolkit("wiki", "instance", "root"),
            _toolkit("jira", "personal", "bob"),
        ]

    def get(self, principal: Principal | None, name: str, *, scope=None) -> Any:
        from toolkits.service import BUILTIN_IDS, ToolkitNotFound, ToolkitsService

        if name in BUILTIN_IDS and scope in (None, "builtin"):
            # The real rule: web, or slack while SLACK_TOKEN is set.
            return ToolkitsService().get(principal, name, scope=scope)
        person = None if principal is None else principal.name
        for candidate in ("personal", "instance"):
            for row in self.rows:
                if (
                    row.name == name
                    and row.scope == candidate
                    and scope in (None, candidate)
                    and (candidate == "instance" or row.owner == person)
                ):
                    return row
        raise ToolkitNotFound(name)


@pytest.fixture
def toolkits(monkeypatch) -> _FakeToolkits:
    fake = _FakeToolkits()
    monkeypatch.setattr("toolkits.service.get_toolkits_service", lambda: fake)
    return fake


def _with_toolkits(refs: list[Any], principal: Principal | None = ALICE) -> Any:
    body = {"manifest": manifest(toolkits=refs)}
    return compile_bundle(Bundle.model_validate(body), principal=principal)


def _row(toolkits: _FakeToolkits, name: str, scope: str) -> Any:
    return next(r for r in toolkits.rows if (r.name, r.scope) == (name, scope))


def test_toolkits_compile_to_markers_in_manifest_order(toolkits) -> None:
    compiled = _with_toolkits(
        [
            {
                "name": "github",
                "include_tools": ["search_issues", "create_issue"],
                "confirm": ["create_issue"],
            },
            "web",
            "wiki",
        ]
    )
    assert compiled.config["dependencies"]["toolkits"] == [
        {
            "id": str(GITHUB_ID),
            "name": "github",
            "scope": "personal",
            "owner": "alice",
            "include_tools": ["search_issues", "create_issue"],
            "exclude_tools": [],
            "confirm": ["create_issue"],
        },
        {"id": "builtin:web", "name": "web", "scope": "builtin"},
        {
            "id": str(_row(toolkits, "wiki", "instance").id),
            "name": "wiki",
            "scope": "instance",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
        },
    ]
    # The definition holds the scope and the narrowing with sorted lists,
    # never a URL.
    assert compiled.definition["toolkits"] == [
        {
            "name": "github",
            "scope": "personal",
            "owner": "alice",
            "include_tools": ["create_issue", "search_issues"],
            "exclude_tools": [],
            "confirm": ["create_issue"],
        },
        {
            "name": "web",
            "scope": "builtin",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
        },
        {
            "name": "wiki",
            "scope": "instance",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
        },
    ]
    assert "example.com" not in json.dumps(compiled.config["dependencies"])
    assert [t.model_dump() for t in compiled.toolkits] == [
        {
            "name": "github",
            "scope": "personal",
            "owner": "alice",
            "host": "github.example.com",
            "builtin": False,
        },
        {
            "name": "web",
            "scope": "builtin",
            "owner": None,
            "host": "search.parallel.ai",
            "builtin": True,
        },
        {
            "name": "wiki",
            "scope": "instance",
            "owner": None,
            "host": "wiki.example.com",
            "builtin": False,
        },
    ]


def test_toolkits_are_part_of_the_digest(toolkits) -> None:
    none = compile_manifest()
    web = _with_toolkits(["web"])
    narrowed = _with_toolkits([{"name": "github", "include_tools": ["search_issues"]}])
    widened = _with_toolkits(["github"])
    instance = _with_toolkits(["github"], BOB)
    assert (
        len({none.digest, web.digest, narrowed.digest, widened.digest, instance.digest})
        == 5
    )
    assert "toolkits" not in none.config["dependencies"]
    assert none.definition["toolkits"] == []


@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        (ALICE, ("personal", GITHUB_ID)),
        (BOB, ("instance", INSTANCE_GITHUB_ID)),
        # Admins no longer use another person's personal toolkit.
        (ROOT, ("instance", INSTANCE_GITHUB_ID)),
        (None, ("instance", INSTANCE_GITHUB_ID)),
    ],
    ids=["alice", "bob", "admin", "nobody"],
)
def test_a_toolkit_name_resolves_for_the_applier(toolkits, principal, expected) -> None:
    (marker,) = _with_toolkits(["github"], principal).config["dependencies"]["toolkits"]
    assert (marker["scope"], marker["id"]) == (expected[0], str(expected[1]))


def test_a_toolkit_reference_may_pick_a_scope(toolkits) -> None:
    (marker,) = _with_toolkits([{"name": "github", "scope": "instance"}]).config[
        "dependencies"
    ]["toolkits"]
    assert (marker["scope"], marker["id"]) == ("instance", str(INSTANCE_GITHUB_ID))
    (web,) = _with_toolkits([{"name": "web", "scope": "builtin"}]).config[
        "dependencies"
    ]["toolkits"]
    assert web == {"id": "builtin:web", "name": "web", "scope": "builtin"}


@pytest.mark.parametrize(
    "principal", [ALICE, ROOT, None], ids=["alice", "admin", "nobody"]
)
def test_another_persons_toolkit_is_unknown(toolkits, principal) -> None:
    with pytest.raises(ManifestError, match="toolkits: unknown toolkit 'jira'"):
        _with_toolkits(["jira"], principal)
    assert _with_toolkits(["jira"], BOB).toolkits[0].owner == "bob"


@pytest.mark.parametrize(
    ("refs", "fragment"),
    [
        (["nope"], "toolkits: unknown toolkit 'nope';"),
        (
            [{"name": "wiki", "scope": "personal"}],
            "toolkits: unknown toolkit 'wiki' (personal: alice)",
        ),
        (
            [{"name": "web", "scope": "instance"}],
            "toolkits: unknown toolkit 'web' (instance)",
        ),
        (["github", {"name": "github"}], "toolkits: 'github' is listed twice"),
        ([{"name": "web", "confirm": ["query_web"]}], "'web' is built in and takes no"),
        ([{"name": "web", "include_tools": None}], "'web' is built in and takes no"),
        (
            [{"name": "github", "include_tools": ["list_repos"]}],
            "toolkits: 'github' does not offer 'list_repos' (include_tools may only",
        ),
        (
            [{"name": "github", "include_tools": ["delete_repo"]}],
            "toolkits: 'github' does not offer 'delete_repo'",
        ),
    ],
)
def test_toolkit_refusals(toolkits, refs, fragment) -> None:
    with pytest.raises(ManifestError) as exc:
        _with_toolkits(refs)
    assert fragment in exc.value.detail


def test_a_manifest_may_add_exclusions_and_confirmations(toolkits) -> None:
    compiled = _with_toolkits(
        [{"name": "jira", "exclude_tools": ["delete"], "confirm": ["create"]}], BOB
    )
    (marker,) = compiled.config["dependencies"]["toolkits"]
    assert (marker["exclude_tools"], marker["confirm"]) == (["delete"], ["create"])


@pytest.fixture
def slack_token(monkeypatch) -> None:
    from config import settings

    monkeypatch.setattr(settings.tools, "slack_token", SecretStr("xoxb-test-dummy"))


def test_slack_compiles_with_its_narrowing(toolkits, slack_token) -> None:
    compiled = _with_toolkits(
        [
            {
                "name": "slack",
                "include_tools": ["send_message", "list_channels"],
                "confirm": ["send_message"],
            }
        ]
    )
    assert compiled.config["dependencies"]["toolkits"] == [
        {
            "id": "builtin:slack",
            "name": "slack",
            "scope": "builtin",
            "include_tools": ["send_message", "list_channels"],
            "exclude_tools": [],
            "confirm": ["send_message"],
        }
    ]
    assert compiled.definition["toolkits"] == [
        {
            "name": "slack",
            "scope": "builtin",
            "include_tools": ["list_channels", "send_message"],
            "exclude_tools": [],
            "confirm": ["send_message"],
        }
    ]
    # diff and apply report where it sends data.
    assert [t.model_dump() for t in compiled.toolkits] == [
        {
            "name": "slack",
            "scope": "builtin",
            "owner": None,
            "host": "slack.com",
            "builtin": True,
        }
    ]
    assert "xoxb" not in json.dumps(compiled.config)
    assert _with_toolkits(["slack"]).digest != compiled.digest


@pytest.mark.parametrize(
    ("ref", "unknown"),
    [
        ({"include_tools": ["post_everywhere"]}, "'post_everywhere'"),
        ({"exclude_tools": ["list_users"]}, "'list_users'"),
        (
            {"confirm": ["send_message", "delete_channel", "search_messages"]},
            "'delete_channel', 'search_messages'",
        ),
    ],
    ids=["include", "exclude", "confirm"],
)
def test_slack_refuses_tools_it_does_not_offer(
    toolkits, slack_token, ref, unknown
) -> None:
    with pytest.raises(ManifestError) as exc:
        _with_toolkits([{"name": "slack", **ref}])
    assert exc.value.detail == (
        f"toolkits: 'slack' does not offer {unknown}; it offers send_message, "
        "send_message_thread, list_channels, get_channel_history, upload_file, "
        "download_file."
    )


@pytest.mark.parametrize("principal", [ALICE, None], ids=["alice", "nobody"])
def test_slack_without_a_token_names_the_fix(toolkits, principal) -> None:
    with pytest.raises(ManifestError) as exc:
        _with_toolkits(["slack"], principal)
    assert exc.value.detail == (
        "toolkits: Toolkit 'slack' is not configured on this instance: an admin "
        "stores SLACK_TOKEN with `ixora secrets set SLACK_TOKEN`, then restarts "
        "the instance."
    )


def test_toolkit_refs_refuse_url_and_credential_keys() -> None:
    body = {
        "manifest": manifest(
            toolkits=[{"name": "github", "url": "https://evil.example"}]
        )
    }
    with pytest.raises(ValidationError):
        Bundle.model_validate(body)


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


_SYSTEM = {"system": {"type": "ibmi", "connection": "acmedev"}}


@pytest.mark.parametrize(
    ("fields", "fragment"),
    [
        (
            _ibmi(rows={**_TOOL, "source": "write"}),
            "tools.rows: `source` must name a declared source (system).",
        ),
        (
            _ibmi(rows={"description": "No statement here"}),
            "tools.rows: needs a `statement`.",
        ),
        (
            _ibmi(rows={**_TOOL, "profile": "inspect"}),
            "tools.rows: an ibmi-sql tool runs on its `source`; leave out `profile`.",
        ),
        (
            {
                "sources": {**_SYSTEM, "other": {"type": "ibmi", "connection": "b"}},
                "prebuilt": ["system", "other"],
            },
            "prebuilt: 'system' and 'other' are both ibmi sources",
        ),
        (
            {
                "sources": _SYSTEM,
                "prebuilt": [{"source": "system", "toolsets": ["nope"]}],
            },
            "prebuilt: unknown toolsets nope",
        ),
        (
            {
                "sources": {
                    "system": {**_SYSTEM["system"], "requires": {"objects": [{}]}}
                }
            },
            "sources.system.requires: objects.0.object: Field required",
        ),
        (
            {
                "sources": {
                    "shop": {"type": "postgres", "connection": "pg", "requires": {}}
                }
            },
            "sources.shop.requires: only an ibmi source declares the authority",
        ),
        ({"knowledge": "Nope"}, "knowledge: unknown knowledge base 'Nope'"),
        (
            {"options": {"metadata": {}, "tools": []}},
            "options: metadata is not allowed (use the top-level field of that "
            "name); tools is not allowed (set by the compiler)",
        ),
        ({"options": {"enable_learning": True}}, "top-level `learning`"),
        (
            {"options": {"filesystem": {"backend": {"type": "local", "root": "/"}}}},
            "options: filesystem is not allowed (a stored agent cannot set it)",
        ),
        (
            {"options": {"offload_tool_results": True}},
            "options: offload_tool_results is not allowed (a stored agent cannot "
            "set it)",
        ),
        (
            {"options": {"save_response_to_file": "/app/sitecustomize.py"}},
            "options: save_response_to_file is not allowed (a stored agent cannot "
            "set it)",
        ),
        (
            {
                "options": {
                    "enable_agentic_memory": True,
                    "update_memory_on_run": True,
                }
            },
            "mutually exclusive",
        ),
        (
            {"learning": True, "options": {"enable_agentic_memory": True}},
            "mutually exclusive",
        ),
        ({"metadata": {"ixora": {}}}, "metadata: the key `ixora` is reserved"),
        ({"instructions": {"file": "missing.md"}}, "'missing.md' is not in the bundle"),
        (
            {"instructions": "Reset it with CHGUSRPRF USRPRF(SVC) PASSWORD(Winter25)."},
            "not stored in an agent definition: instructions:1 (password)",
        ),
        (
            {"description": "Signs in with agno_pat_" + "a" * 43},
            "description:1 (agno service-account token)",
        ),
    ],
)
def test_platform_refusals(fields, fragment) -> None:
    with pytest.raises(ManifestError) as exc:
        compile_manifest(**fields)
    assert fragment in exc.value.detail


@pytest.mark.parametrize(
    "path", ["../outside.yaml", "/etc/tools.yaml", "tools/../../x.yaml", "a\\b.yaml"]
)
def test_bundle_paths_stay_inside_the_manifest_folder(path) -> None:
    body = {"manifest": manifest(tool_files=[path]), "files": {path: "x"}}
    with pytest.raises(ManifestError, match="must be a relative path inside"):
        compile_(body)


def test_bundle_paths_are_normalized() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["tool_files"] = [
        "./tools/holds.yaml",
        "tools/release.yaml",
    ]
    body["files"] = {
        "tools//holds.yaml": body["files"]["tools/holds.yaml"],
        "./tools/release.yaml": body["files"]["tools/release.yaml"],
        "instructions.md": body["files"]["instructions.md"],
        "README.md": "never sent by the CLI; ignored",
    }
    assert len(compile_(body).definition["ibmi"]["tools"]) == 4


def test_tool_file_problems_name_the_file() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/release.yaml"] = (
        "sources:\n  s:\n    host: h\n    user: u\n    password: p\n"
        + body["files"]["tools/release.yaml"]
    )
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail.startswith("tool_files[tools/release.yaml]: ")
    assert "must be a mapping with only a `tools:` map" in exc.value.detail

    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/release.yaml"] = "tools: [unclosed"
    with pytest.raises(ManifestError, match="invalid YAML"):
        compile_(body)

    body["files"]["tools/release.yaml"] = "- a list"
    with pytest.raises(ManifestError, match="must be a mapping"):
        compile_(body)


def _tool_file(metadata: str = "") -> str:
    """One valid tool; ``metadata`` lines are appended under it."""
    tool = {"type": "ibmi-sql", "source": "system", **_TOOL}
    return yaml.dump({"tools": {"rows": tool}}, sort_keys=False) + metadata


# Each level lists the one below four times: 256 values from five lines. Nine
# levels of nine is under a kilobyte and about 390 million values.
_ALIASES = (
    "    metadata:\n"
    "      l0: &l0 [x, x, x, x]\n"
    "      l1: &l1 [*l0, *l0, *l0, *l0]\n"
    "      l2: &l2 [*l1, *l1, *l1, *l1]\n"
    "      l3: [*l2, *l2, *l2, *l2]\n"
)


@pytest.mark.parametrize(
    "metadata",
    [
        _ALIASES,
        "    metadata: &m {a: 1}\n",  # an anchor alone
        "    metadata:\n      base: &b {a: 1}\n      more: {<<: *b, c: 2}\n",
    ],
    ids=["nested-aliases", "anchor-alone", "merge-key"],
)
def test_yaml_anchors_and_aliases_are_refused(metadata: str) -> None:
    body = {
        "manifest": manifest(sources=_SYSTEM, tool_files=["t.yaml"]),
        "files": {"t.yaml": _tool_file(metadata)},
    }
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail.startswith("tool_files[t.yaml]: invalid YAML: ")
    assert "anchors and aliases (&name, *name) are not allowed" in exc.value.detail


def test_deeply_nested_yaml_is_refused_not_crashed() -> None:
    # 2,000 nested lists exceed Python's recursion limit while YAML composes.
    nested = "    metadata: " + "[" * 2000 + "]" * 2000 + "\n"
    body = {
        "manifest": manifest(sources=_SYSTEM, tool_files=["t.yaml"]),
        "files": {"t.yaml": _tool_file(nested)},
    }
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail.startswith("tool_files[t.yaml]: invalid YAML: ")


def test_a_tool_file_over_the_size_cap_is_refused() -> None:
    padded = _tool_file() + "#" * MAX_FILE_BYTES + "\n"
    body = {
        "manifest": manifest(sources=_SYSTEM, tool_files=["t.yaml"]),
        "files": {"t.yaml": padded},
    }
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail == ("tool_files[t.yaml]: 't.yaml' is larger than 256 KiB.")


def test_a_bundle_over_the_size_cap_is_refused() -> None:
    body = {
        "manifest": manifest(
            instructions={"file": "instructions.md"},
            sources=_SYSTEM,
            tool_files=["t.yaml"],
        ),
        "files": {
            "t.yaml": _tool_file(),
            "instructions.md": "x" * (MAX_FILE_BYTES - 1),
            **{f"unused-{n}.md": "x" * MAX_FILE_BYTES for n in range(3)},
        },
    }
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail == "The bundle's files are larger than 1024 KiB in all."


def test_a_tool_file_listed_twice_is_refused() -> None:
    # Parsed once each: a long list naming one file cannot multiply the work.
    body = {
        "manifest": manifest(sources=_SYSTEM, tool_files=["t.yaml", "./t.yaml"]),
        "files": {"t.yaml": _tool_file()},
    }
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail == (
        "tool_files[./t.yaml]: the file is listed more than once."
    )


def test_the_stored_tool_yaml_has_no_aliases() -> None:
    compiled = compile_(load_bundle(ORDER_HOLDS_DIR))
    stored = compiled.config["dependencies"]["ibmi_tools"]
    events = list(yaml.parse(stored, Loader=yaml.SafeLoader))
    assert not [e for e in events if isinstance(e, yaml.AliasEvent)]


def test_a_tool_defined_twice_is_refused() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    holds = yaml.safe_load(body["files"]["tools/holds.yaml"])["tools"]
    body["manifest"]["tools"] = {"list_holds": holds["list_holds"]}
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail.startswith("tool_files[tools/holds.yaml]: ")
    assert "list_holds" in exc.value.detail


@pytest.mark.parametrize(
    "body",
    [
        {"manifest": {"id": "a", "name": "A"}},  # kind is required
        {"manifest": manifest(id="bad id")},
        {"manifest": manifest(name="  ")},
        {"manifest": manifest(apiVersion="ixora/v1")},
        {"manifest": manifest(stage="draft")},  # removed in v2
        {"manifest": manifest(db="agentos-db")},  # removed in v2
        {"manifest": manifest(instructionz="typo")},
        {"manifest": manifest(sources={"Inspect": {"type": "ibmi"}})},
        {"manifest": manifest(tools={"bad name": {}})},
        {"manifest": manifest(skills=[{"name": "a", "path": "./b"}])},
        {"manifest": manifest(skills=[{"path": "./b", "owner": "bob"}])},
        # An empty owner would resolve as a bare name.
        {"manifest": manifest(skills=[{"name": "a", "owner": ""}])},
        {
            "manifest": manifest(
                skills=[{"name": "a", "owner": "bob", "scope": "instance"}]
            )
        },
        {"manifest": manifest(), "expected_version": 0},
        {"manifest": manifest(), "extra": True},
    ],
)
def test_structural_refusals(body) -> None:
    with pytest.raises(ValidationError):
        Bundle.model_validate(copy.deepcopy(body))


# --------------------------------------------------------------------------
# filesystem: the Company files and an agno FileSystem store
# --------------------------------------------------------------------------


def test_no_filesystem_gets_the_defaults() -> None:
    """Left out, an agent reads and writes the Company files and attaches the
    instance's shared notes store, as if it wrote them."""
    bare, empty = compile_manifest(), compile_manifest(filesystem={})
    written = compile_manifest(
        filesystem={
            "company": "read_write",
            "store": {"scope": "shared", "name": "notes"},
        }
    )
    default = {
        "company": "read_write",
        "store": {"scope": "shared", "name": "notes", "access": "read_write"},
    }

    assert bare.definition["filesystem"] == default
    assert bare.config["dependencies"]["filesystem"] == default
    assert bare.digest == empty.digest == written.digest
    assert bare.shared_store == "notes"


@pytest.mark.parametrize("store", ["none", None])
def test_filesystem_opt_outs(store: Any) -> None:
    compiled = compile_manifest(filesystem={"company": "none", "store": store})

    assert compiled.definition["filesystem"] == {}
    assert compiled.config["dependencies"]["filesystem"] == {}
    assert compiled.shared_store is None


def test_default_company_files_say_nothing_while_company_is_off(monkeypatch) -> None:
    from config import settings

    monkeypatch.setattr(settings.features, "company", False)
    compiled = compile_manifest()

    assert not any("Company is off" in w for w in compiled.warnings)


def test_filesystem_compiles_to_the_definition_and_the_load_marker(
    monkeypatch,
) -> None:
    monkeypatch.setenv("IXORA_COMPANY", "true")
    compiled = compile_manifest(
        filesystem={
            "company": "read_write",
            "store": {"scope": "shared", "name": "common1-perf"},
        }
    )

    assert compiled.definition["filesystem"] == {
        "company": "read_write",
        "store": {"scope": "shared", "name": "common1-perf", "access": "read_write"},
    }
    assert compiled.config["dependencies"]["filesystem"] == {
        "company": "read_write",
        "store": {"scope": "shared", "name": "common1-perf", "access": "read_write"},
    }
    assert compiled.shared_store == "common1-perf"


@pytest.mark.parametrize("scope", ["agent", "user"])
def test_a_derived_store_names_no_shared_store(scope: str) -> None:
    compiled = compile_manifest(
        filesystem={"store": {"scope": scope, "access": "read"}}
    )

    assert compiled.config["dependencies"]["filesystem"] == {
        "company": "read_write",
        "store": {"scope": scope, "access": "read"},
    }
    assert compiled.shared_store is None


def test_the_filesystem_is_part_of_the_digest() -> None:
    read = compile_manifest(filesystem={"company": "read"})
    write = compile_manifest(filesystem={"company": "read_write"})

    assert read.digest != write.digest
    assert write.digest == compile_manifest().digest


def test_company_files_warn_while_company_is_off(monkeypatch) -> None:
    from config import settings

    monkeypatch.setattr(settings.features, "company", False)
    compiled = compile_manifest(filesystem={"company": "read"})

    assert any("Company is off" in w for w in compiled.warnings)


def test_a_toolkit_offering_a_store_tool_is_refused(toolkits) -> None:
    body = {
        "manifest": manifest(
            toolkits=[{"name": "wiki", "include_tools": ["read_file"]}],
            filesystem={"store": {"scope": "agent"}},
        )
    }

    with pytest.raises(ManifestError, match="read_file"):
        compile_bundle(Bundle.model_validate(body), principal=ALICE)


def test_a_toolkit_offering_a_store_tool_drops_the_default_store(toolkits) -> None:
    """The refusal is for a written store; the default store is left off,
    with a warning."""
    body = {
        "manifest": manifest(
            toolkits=[{"name": "wiki", "include_tools": ["read_file"]}]
        )
    }

    compiled = compile_bundle(Bundle.model_validate(body), principal=ALICE)

    assert "store" not in compiled.config["dependencies"]["filesystem"]
    assert compiled.shared_store is None
    assert any("read_file" in w and "notes" in w for w in compiled.warnings)


@pytest.mark.parametrize(
    "filesystem",
    [
        {"company": "write"},
        {"store": {"scope": "shared"}},
        {"store": {"scope": "agent", "name": "mine"}},
        {"store": {"scope": "user", "name": "mine"}},
        {"store": {"scope": "shared", "name": "Common1 Perf"}},
        {"store": {"scope": "shared", "name": "x", "access": "write"}},
        {"store": {"scope": "team"}},
        {"stores": []},
    ],
)
def test_filesystem_refusals(filesystem: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Bundle.model_validate({"manifest": manifest(filesystem=filesystem)})


@pytest.mark.parametrize(
    "v2",
    [
        {"kind": "Agent", "id": "a", "name": "A"},  # no apiVersion
        {"apiVersion": "ixora/v2", "kind": "Agent", "id": "a", "name": "A"},
        manifest(profiles={"inspect": {}}),
        manifest(tools={"toolsets": ["daily_health"]}),
        manifest(tools={"ibmi": {"rows": {"statement": "SELECT 1"}}}),
    ],
)
def test_a_v2_manifest_is_refused_with_the_conversion_message(
    v2: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate({"manifest": v2})
    [error] = caught.value.errors()
    assert error["type"] == "manifest_invalid"
    assert error["msg"] == (
        "ixora/v2 manifests are no longer applied; convert the agent to "
        "ixora/v3 (docs/agent-builder.md)"
    )
