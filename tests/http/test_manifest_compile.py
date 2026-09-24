"""The v2 bundle compiler: files, profile slots, definition, digest, config.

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
from pydantic import ValidationError

from agents.config import DEFAULT_MODEL_ID
from agents.tools.ibmi_studio_shared import _IBMI_TOOLS
from app.manifest import Bundle, ManifestError, compile_bundle
from auth.principals import Principal
from learning import LEARNING_MACHINE_NAME
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    ORDER_HOLDS_FILE,
    OTHER_MODEL,
    load_bundle,
    stub_platform,
)

ALICE = Principal(uuid4(), "alice", "member", False)
BOB = Principal(uuid4(), "bob", "member", False)
ROOT = Principal(uuid4(), "root", "admin", True)

_TOOL = {
    "description": "Rows of one table",
    "statement": "SELECT * FROM APPLIB.T FETCH FIRST :limit ROWS ONLY",
    "parameters": [{"name": "limit", "type": "integer", "default": 10}],
    "security": {"readOnly": True},
}


@pytest.fixture(autouse=True)
def platform(monkeypatch) -> None:
    stub_platform(monkeypatch)


def manifest(**fields: Any) -> dict[str, Any]:
    return {"kind": "Agent", "id": "t-agent", "name": "T Agent", **fields}


def compile_(body: dict[str, Any]) -> Any:
    return compile_bundle(Bundle.model_validate(body))


def compile_manifest(**fields: Any) -> Any:
    return compile_({"manifest": manifest(**fields)})


# --------------------------------------------------------------------------
# the spec's agents
# --------------------------------------------------------------------------


def test_folder_agent_compiles_with_two_slots() -> None:
    bundle = load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0", commit="3f9c2e1")
    compiled = compile_(bundle)
    config = compiled.config

    assert compiled.agent_id == "order-holds"
    assert compiled.slots == ["inspect", "release"]
    assert config["name"] == "Order Holds"
    assert config["instructions"].startswith("You manage order holds")
    assert config["model"]["id"] == DEFAULT_MODEL_ID.split(":", 1)[1]
    assert config["db"]["id"] == "agentos-db"
    assert [t["name"] for t in config["tools"]] == [t["name"] for t in _IBMI_TOOLS]

    deps = config["dependencies"]
    assert deps["ibmi_tool_profiles"] == {
        "list_holds": "inspect",
        "customer_credit": "inspect",
        "order_history": "inspect",
        "release_hold": "release",
    }
    assert "ibmi_default_profile" not in deps
    assert deps["ibmi_toolsets"] == []
    assert deps["ibmi_extra_tools"] == list(deps["ibmi_tool_profiles"])
    assert [p["name"] for p in deps["ibmi_profiles"]] == ["inspect", "release"]
    release = deps["ibmi_profiles"][1]
    assert release["requires"]["sql_privileges"] == [
        {"privilege": "EXECUTE", "on": "PROCEDURE ORDLIB.RELEASE_HOLD"}
    ]
    assert release["requires"]["special_authorities"] == []
    stored = yaml.safe_load(deps["ibmi_tools"])["tools"]
    assert stored["release_hold"]["profile"] == "release"
    assert stored["release_hold"]["security"] == {"readOnly": False}

    assert config["metadata"] == {
        "ixora": {
            "manifest": "ixora/v2",
            "managed_by": "manifest",
            "digest": compiled.digest,
            "source": {"ref": "v1.0.0", "commit": "3f9c2e1", "dirty": False},
            "model_hint": None,
        }
    }
    assert config["ixora_definition"] == compiled.definition
    assert compiled.definition["tools"]["profile"] is None
    assert compiled.definition["instructions"] == config["instructions"]
    assert compiled.warnings == []


def test_slots_keep_the_manifest_order() -> None:
    """``definition`` sorts its keys; the slots and ``ibmi_profiles`` do not."""
    bundle = load_bundle(ORDER_HOLDS_DIR)
    profiles = bundle["manifest"]["profiles"]
    bundle["manifest"]["profiles"] = {"release": profiles["release"], **profiles}
    compiled = compile_(bundle)
    assert compiled.slots == ["release", "inspect"]
    deps = compiled.config["dependencies"]
    assert [p["name"] for p in deps["ibmi_profiles"]] == ["release", "inspect"]


def test_single_file_agent_runs_every_tool_under_its_only_slot() -> None:
    compiled = compile_(load_bundle(ORDER_HOLDS_FILE))
    deps = compiled.config["dependencies"]
    assert compiled.slots == ["inspect"]
    assert deps["ibmi_default_profile"] == "inspect"
    assert deps["ibmi_tool_profiles"] == {"list_holds": "inspect"}
    assert compiled.definition["tools"]["ibmi"]["list_holds"]["profile"] == "inspect"


def test_no_profiles_means_one_implicit_default_slot() -> None:
    compiled = compile_manifest(tools={"ibmi": {"rows": _TOOL}})
    deps = compiled.config["dependencies"]
    assert deps["ibmi_profiles"] == [
        {
            "name": "default",
            "description": None,
            "requires": {
                "objects": [],
                "sql_privileges": [],
                "special_authorities": [],
                "function_usage": [],
            },
        }
    ]
    assert deps["ibmi_default_profile"] == "default"
    assert deps["ibmi_tool_profiles"] == {"rows": "default"}


def test_minimal_manifest_has_no_custom_tools() -> None:
    config = compile_manifest().config
    deps = config["dependencies"]
    assert "ibmi_tools" not in deps
    assert deps["ibmi_tool_profiles"] == {}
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


def test_digest_ignores_spelling_out_the_only_slot() -> None:
    implicit = compile_(load_bundle(ORDER_HOLDS_FILE))
    body = load_bundle(ORDER_HOLDS_FILE)
    body["manifest"]["tools"]["profile"] = "inspect"
    body["manifest"]["tools"]["ibmi"]["list_holds"]["profile"] = "inspect"
    assert compile_(body).digest == implicit.digest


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


# --------------------------------------------------------------------------
# skills
# --------------------------------------------------------------------------


class _FakeSkillsStore:
    def __init__(self) -> None:
        from skills.store import SkillRecord

        def rec(id_: str, name: str, version: int) -> SkillRecord:
            return SkillRecord(
                id=id_,
                name=name,
                version=version,
                owner="bob",
                builtin=False,
                description="d",
                instructions="i",
                frontmatter={},
                files={"SKILL.md": "x"},
                content_hash=id_,
                created_at=datetime(2026, 9, 17, tzinfo=UTC),
            )

        self.rows = [rec("r1", "ops-runbook", 1), rec("r2", "ops-runbook", 2)]

    def get(self, name, version=None):
        rows = [
            r
            for r in self.rows
            if r.name == name and (version is None or r.version == version)
        ]
        return max(rows, key=lambda r: r.version, default=None)


@pytest.fixture
def skills_store(monkeypatch) -> _FakeSkillsStore:
    store = _FakeSkillsStore()
    monkeypatch.setattr("skills.router.get_skills_store", lambda: store)
    return store


def test_skills_resolve_to_pinned_markers(skills_store) -> None:
    # Skills are instance-wide: alice's apply resolves bob's skill.
    compiled = compile_bundle(
        Bundle.model_validate({"manifest": manifest(skills=["ops-runbook"])}),
        principal=ALICE,
    )
    assert compiled.config["dependencies"]["skills"] == [
        {"id": "r2", "name": "ops-runbook", "version": 2}
    ]
    assert compiled.definition["skills"] == [{"name": "ops-runbook", "version": 2}]

    pinned = compile_manifest(skills=[{"name": "ops-runbook", "version": 1}])
    assert pinned.config["dependencies"]["skills"][0]["id"] == "r1"
    assert pinned.digest != compiled.digest


@pytest.mark.parametrize(
    ("skills", "fragment"),
    [
        (["nope"], "skills: unknown skill 'nope'"),
        ([{"name": "ops-runbook", "version": 9}], "version 9"),
        ([{"path": "./skills/x"}], "skills: unresolved path"),
        (["ops-runbook", {"name": "ops-runbook"}], "listed twice"),
    ],
)
def test_bad_skill_references(skills_store, skills, fragment) -> None:
    with pytest.raises(ManifestError, match=fragment):
        compile_manifest(skills=skills)


# --------------------------------------------------------------------------
# toolkits
# --------------------------------------------------------------------------

GITHUB_ID = uuid4()


def _toolkit(name: str, owner: str, **fields: Any) -> Any:
    from toolkits.service import Toolkit

    return Toolkit(
        **{
            "id": GITHUB_ID if name == "github" else uuid4(),
            "name": name,
            "owner": owner,
            "builtin": False,
            "url": f"https://{name}.example.com/mcp",
            "host": f"{name}.example.com",
            "transport": "streamable-http",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
            "tool_name_prefix": name,
            "timeout_seconds": 30,
            "shared": False,
            "header_names": ["Authorization"],
            "created_at": None,
            "updated_at": None,
            **fields,
        }
    )


class _FakeToolkits:
    def __init__(self) -> None:
        self.rows = {
            "github": _toolkit(
                "github",
                "alice",
                include_tools=["search_issues", "create_issue", "delete_repo"],
                exclude_tools=["delete_repo"],
            ),
            "jira": _toolkit("jira", "bob"),
            "wiki": _toolkit("wiki", "bob", shared=True),
        }

    def get(self, name: str) -> Any:
        from toolkits.service import WEB, WEB_TOOLKIT, ToolkitNotFound

        if name == WEB:
            return WEB_TOOLKIT
        if name not in self.rows:
            raise ToolkitNotFound(name)
        return self.rows[name]


@pytest.fixture
def toolkits(monkeypatch) -> _FakeToolkits:
    fake = _FakeToolkits()
    monkeypatch.setattr("toolkits.service.get_toolkits_service", lambda: fake)
    return fake


def _with_toolkits(refs: list[Any], principal: Principal | None = ALICE) -> Any:
    body = {"manifest": manifest(tools={"toolkits": refs})}
    return compile_bundle(Bundle.model_validate(body), principal=principal)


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
            "include_tools": ["search_issues", "create_issue"],
            "exclude_tools": [],
            "confirm": ["create_issue"],
        },
        {"id": "builtin:web", "name": "web"},
        {
            "id": str(toolkits.rows["wiki"].id),
            "name": "wiki",
            "include_tools": None,
            "exclude_tools": [],
            "confirm": [],
        },
    ]
    # The definition holds the narrowing with sorted lists, never a URL.
    assert compiled.definition["tools"]["toolkits"] == [
        {
            "name": "github",
            "include_tools": ["create_issue", "search_issues"],
            "exclude_tools": [],
            "confirm": ["create_issue"],
        },
        {"name": "web", "include_tools": None, "exclude_tools": [], "confirm": []},
        {"name": "wiki", "include_tools": None, "exclude_tools": [], "confirm": []},
    ]
    assert "example.com" not in json.dumps(compiled.config["dependencies"])
    assert [(t.name, t.owner, t.host, t.builtin) for t in compiled.toolkits] == [
        ("github", "alice", "github.example.com", False),
        ("web", None, "search.parallel.ai", True),
        ("wiki", "bob", "wiki.example.com", False),
    ]


def test_toolkits_are_part_of_the_digest(toolkits) -> None:
    none = compile_manifest()
    web = _with_toolkits(["web"])
    narrowed = _with_toolkits([{"name": "github", "include_tools": ["search_issues"]}])
    widened = _with_toolkits(["github"])
    assert len({none.digest, web.digest, narrowed.digest, widened.digest}) == 4
    assert "toolkits" not in none.config["dependencies"]
    assert none.definition["tools"]["toolkits"] == []


@pytest.mark.parametrize(
    ("principal", "allowed"),
    [(ALICE, False), (BOB, True), (ROOT, True), (None, False)],
)
def test_an_unshared_toolkit_needs_its_owner_or_an_admin(
    toolkits, principal, allowed
) -> None:
    if allowed:
        assert _with_toolkits(["jira"], principal).config["dependencies"]["toolkits"]
    else:
        with pytest.raises(
            ManifestError, match="toolkits: 'jira' belongs to bob and is not shared"
        ):
            _with_toolkits(["jira"], principal)


def test_shared_and_builtin_toolkits_need_no_ownership(toolkits) -> None:
    compiled = _with_toolkits(["wiki", "web"], None)
    assert [m["name"] for m in compiled.config["dependencies"]["toolkits"]] == [
        "wiki",
        "web",
    ]


@pytest.mark.parametrize(
    ("refs", "fragment"),
    [
        (["nope"], "toolkits: unknown toolkit 'nope'"),
        (["github", {"name": "github"}], "toolkits: 'github' is listed twice"),
        ([{"name": "web", "confirm": ["query_web"]}], "'web' is built in and takes no"),
        ([{"name": "web", "include_tools": None}], "'web' is built in and takes no"),
        (
            [{"name": "github", "include_tools": ["list_repos"]}],
            "toolkits: 'github' does not offer 'list_repos' \\(include_tools may only",
        ),
        (
            [{"name": "github", "include_tools": ["delete_repo"]}],
            "toolkits: 'github' does not offer 'delete_repo'",
        ),
    ],
)
def test_toolkit_refusals(toolkits, refs, fragment) -> None:
    with pytest.raises(ManifestError, match=fragment):
        _with_toolkits(refs)


def test_a_manifest_may_add_exclusions_and_confirmations(toolkits) -> None:
    compiled = _with_toolkits(
        [{"name": "jira", "exclude_tools": ["delete"], "confirm": ["create"]}], BOB
    )
    (marker,) = compiled.config["dependencies"]["toolkits"]
    assert (marker["exclude_tools"], marker["confirm"]) == (["delete"], ["create"])


def test_toolkit_refs_refuse_url_and_credential_keys() -> None:
    body = {
        "manifest": manifest(
            tools={"toolkits": [{"name": "github", "url": "https://evil.example"}]}
        )
    }
    with pytest.raises(ValidationError):
        Bundle.model_validate(body)


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


def _two_slots(**tools: Any) -> dict[str, Any]:
    return {
        "profiles": {"inspect": {}, "release": {}},
        "tools": tools,
    }


@pytest.mark.parametrize(
    ("fields", "fragment"),
    [
        (
            {"tools": {"ibmi": {"rows": {**_TOOL, "profile": "write"}}}},
            "tools: 'rows' names profile 'write', which is not declared (default)",
        ),
        (
            _two_slots(ibmi={"rows": _TOOL}),
            "tools: 'rows' has no profile",
        ),
        (
            _two_slots(profile="other"),
            "tools.profile: 'other' is not a declared profile (inspect, release)",
        ),
        (
            _two_slots(toolsets=["daily_health"]),
            "tools.toolsets: set `tools.profile`",
        ),
        (
            {"tools": {"ibmi": {"rows": {"description": "No statement here"}}}},
            "tools: 'rows' has no statement",
        ),
        (
            {"tools": {"ibmi": {"rows": {**_TOOL, "source": "ibmi-system"}}}},
            "tools.ibmi.rows: Additional properties are not allowed ('source'",
        ),
        ({"tools": {"toolsets": ["nope"]}}, "tools.toolsets: unknown toolsets nope"),
        ({"knowledge": "Nope"}, "knowledge: unknown knowledge base 'Nope'"),
        (
            {"options": {"metadata": {}, "tools": []}},
            "options: metadata is not allowed (use the top-level field of that "
            "name); tools is not allowed (set by the compiler)",
        ),
        ({"options": {"enable_learning": True}}, "top-level `learning`"),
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
    body = {"manifest": manifest(tools={"ibmi_files": [path]}), "files": {path: "x"}}
    with pytest.raises(ManifestError, match="must be a relative path inside"):
        compile_(body)


def test_bundle_paths_are_normalized() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["tools"]["ibmi_files"] = [
        "./tools/holds.yaml",
        "tools/release.yaml",
    ]
    body["files"] = {
        "tools//holds.yaml": body["files"]["tools/holds.yaml"],
        "./tools/release.yaml": body["files"]["tools/release.yaml"],
        "instructions.md": body["files"]["instructions.md"],
        "README.md": "never sent by the CLI; ignored",
    }
    assert len(compile_(body).definition["tools"]["ibmi"]) == 4


def test_tool_file_problems_name_the_file() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/release.yaml"] = (
        "sources:\n  s:\n    host: h\n    user: u\n    password: p\n"
        + body["files"]["tools/release.yaml"]
    )
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail.startswith("tools.ibmi_files[tools/release.yaml]: ")
    assert "'sources' was unexpected" in exc.value.detail

    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/release.yaml"] = "tools: [unclosed"
    with pytest.raises(ManifestError, match="invalid YAML"):
        compile_(body)

    body["files"]["tools/release.yaml"] = "- a list"
    with pytest.raises(ManifestError, match="must be a mapping"):
        compile_(body)


def test_a_tool_defined_twice_is_refused() -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    holds = yaml.safe_load(body["files"]["tools/holds.yaml"])["tools"]
    body["manifest"]["tools"]["ibmi"] = {"list_holds": holds["list_holds"]}
    with pytest.raises(ManifestError) as exc:
        compile_(body)
    assert exc.value.detail == (
        "tools.ibmi_files[tools/holds.yaml]: tool 'list_holds' is also defined "
        "in tools.ibmi."
    )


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
        {"manifest": manifest(profiles={"Inspect": {}})},
        {"manifest": manifest(profiles={"a": {"requires": {"objects": [{}]}}})},
        {
            "manifest": manifest(
                profiles={"a": {"requires": {"special_authorities": ["*ALL"]}}}
            )
        },
        {"manifest": manifest(tools={"profile": "Bad Slot"})},
        {"manifest": manifest(skills=[{"name": "a", "path": "./b"}])},
        {"manifest": manifest(), "expected_version": 0},
        {"manifest": manifest(), "extra": True},
    ],
)
def test_structural_refusals(body) -> None:
    with pytest.raises(ValidationError):
        Bundle.model_validate(copy.deepcopy(body))
