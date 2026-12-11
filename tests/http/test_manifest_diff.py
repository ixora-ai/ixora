"""Change classes between two definitions (spec D7 and journey J4)."""

from __future__ import annotations

from typing import Any

import pytest

from app.manifest import Bundle, compile_bundle
from app.manifest.diff import authority_sources, classify
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    OTHER_MODEL,
    load_bundle,
    stub_named_connections,
    stub_platform,
)

_LINE_ITEMS = """
  line_items:
    type: ibmi-sql
    source: inspect
    description: "Lines of one order."
    parameters:
      - { name: order_id, type: integer }
    statement: SELECT * FROM ORDLIB.ORDDTL WHERE ORDNO = :order_id
"""
_ORDDTL = {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"}


@pytest.fixture(autouse=True)
def platform(monkeypatch) -> None:
    stub_platform(monkeypatch)
    stub_named_connections(monkeypatch)


def definition(body: dict[str, Any]) -> dict[str, Any]:
    return compile_bundle(Bundle.model_validate(body)).definition


def summaries(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c.class_, c.summary) for c in classify(old, new)]


@pytest.fixture
def base() -> dict[str, Any]:
    return load_bundle(ORDER_HOLDS_DIR)


def test_same_definition_has_no_changes(base) -> None:
    assert classify(definition(base), definition(base)) == []
    assert authority_sources(definition(base), definition(base)) == set()


def test_instructions_edit_is_content(base) -> None:
    old = definition(base)
    base["files"]["instructions.md"] = base["files"]["instructions.md"].replace(
        "oldest first", "newest first"
    )
    assert summaries(old, definition(base)) == [("content", "instructions ~2 lines")]


def test_new_tool_and_object_are_surface_and_authority(base) -> None:
    """J4: a line_items tool that reads ORDDTL, declared in inspect's requires."""
    old = definition(base)
    base["files"]["tools/holds.yaml"] += _LINE_ITEMS
    base["manifest"]["sources"]["inspect"]["requires"]["objects"].append(_ORDDTL)
    new = definition(base)
    assert summaries(old, new) == [
        ("surface", "+ line_items (inspect)"),
        ("authority", "+ ORDLIB/ORDDTL *FILE *USE → inspect"),
    ]
    assert authority_sources(old, new) == {"inspect"}


def test_tool_changes(base) -> None:
    old = definition(base)
    new = definition(base)
    tools = new["ibmi"]["tools"]
    tools["customer_credit"]["source"] = "release"
    tools["order_history"]["parameters"].append({"name": "x", "type": "string"})
    del tools["release_hold"]["confirm"]
    tools["list_holds"]["statement"] += "  -- comment\n"
    tools["list_holds"]["description"] = "Holds."
    del tools["order_history"]["annotations"]
    assert summaries(old, new) == [
        ("content", "list_holds statement ~1 line"),
        ("content", "list_holds description"),
        ("content", "order_history annotations"),
        ("surface", "customer_credit moved inspect → release"),
        ("surface", "order_history parameters"),
        ("surface", "release_hold confirm True → False"),
    ]


def test_prebuilt_toolsets_are_surface(base) -> None:
    old = definition(base)
    base["manifest"]["prebuilt"] = [{"source": "inspect", "toolsets": ["daily_health"]}]
    new = definition(base)
    assert summaries(old, new) == [
        ("surface", "prebuilt ibmi source (none) → inspect"),
        ("surface", "+ toolset daily_health"),
    ]
    assert summaries(new, old) == [
        ("surface", "prebuilt ibmi source inspect → (none)"),
        ("surface", "− toolset daily_health"),
    ]


def test_turning_the_company_tools_off_is_surface(base) -> None:
    old = definition(base)
    base["manifest"]["company"] = False
    new = definition(base)
    assert summaries(old, new) == [("surface", "company True → False")]
    assert summaries(new, old) == [("surface", "company False → True")]
    assert authority_sources(old, new) == set()


def test_removed_tool_is_surface(base) -> None:
    old = definition(base)
    base["manifest"]["tool_files"] = ["tools/holds.yaml"]
    base["manifest"]["sources"].pop("release")
    new = definition(base)
    assert summaries(old, new) == [
        ("surface", "− release_hold (release)"),
        ("surface", "− source release"),
        ("authority", "− ORDLIB *LIB *EXECUTE → release"),
        ("authority", "− EXECUTE ON PROCEDURE ORDLIB.RELEASE_HOLD → release"),
    ]
    assert authority_sources(old, new) == set()


def test_requires_changes_are_authority(base) -> None:
    old = definition(base)
    sources = base["manifest"]["sources"]
    sources["inspect"]["requires"]["objects"].pop()  # ORDLIB/ORDHDR
    sources["inspect"]["requires"]["special_authorities"] = ["*JOBCTL"]
    sources["audit"] = {
        "type": "ibmi",
        "connection": "acmedev",
        "requires": {
            "function_usage": ["QIBM_DB_SQLADM"],
            "sql_privileges": [{"privilege": "EXECUTE", "on": "FUNCTION X.F"}],
        },
    }
    new = definition(base)
    assert summaries(old, new) == [
        ("surface", "+ source audit (ibmi)"),
        ("authority", "+ EXECUTE ON FUNCTION X.F → audit"),
        ("authority", "+ QIBM_DB_SQLADM → audit"),
        ("authority", "+ *JOBCTL → inspect"),
        ("authority", "− ORDLIB/ORDHDR *FILE *USE → inspect"),
    ]
    assert authority_sources(old, new) == {"inspect", "audit"}


def test_other_content_fields(base) -> None:
    old = definition(base)
    new = definition(base)
    new.update(
        name="Holds",
        description="Different.",
        model=OTHER_MODEL,
        knowledge="User Documents",
        learning=False,
        skills=[{"name": "ops-runbook", "version": 2, "scope": "instance"}],
        options={"markdown": True},
        metadata={"team": "ops"},
    )
    assert summaries(old, new) == [
        ("content", "name Order Holds → Holds"),
        ("content", f"model (none) → {OTHER_MODEL}"),
        ("content", "knowledge (none) → User Documents"),
        ("content", "learning True → False"),
        ("content", "description ~2 lines"),
        ("content", "+ skill ops-runbook (instance) v2"),
        ("content", "options markdown"),
        ("content", "metadata team"),
    ]
    moved = dict(
        new, skills=[{"name": "ops-runbook", "version": 3, "scope": "instance"}]
    )
    assert summaries(new, moved) == [("content", "skill ops-runbook v2 → v3")]
    assert summaries(new, dict(new, skills=[])) == [
        ("content", "− skill ops-runbook (instance)")
    ]


def test_a_skill_resolved_to_another_scope_is_named(base) -> None:
    old = definition(base)
    old["skills"] = [{"name": "ibmi", "version": 1, "scope": "builtin"}]
    new = definition(base)
    new["skills"] = [
        {"name": "ibmi", "version": 1, "scope": "personal", "owner": "alice"}
    ]
    assert summaries(old, new) == [
        ("content", "skill ibmi (builtin) v1 → (personal: alice) v1")
    ]


def _kit(name: str, **fields: Any) -> dict[str, Any]:
    return {
        "name": name,
        "include_tools": None,
        "exclude_tools": [],
        "confirm": [],
        **fields,
    }


def test_toolkit_changes_are_surface(base) -> None:
    alice = {"scope": "personal", "owner": "alice"}
    old = definition(base)
    old["toolkits"] = [_kit("github", **alice), _kit("jira", **alice)]
    new = definition(base)
    new["toolkits"] = [
        _kit(
            "github",
            include_tools=["search_issues"],
            exclude_tools=["delete_repo"],
            confirm=["create_issue"],
            **alice,
        ),
        _kit("web", scope="builtin"),
    ]
    assert summaries(old, new) == [
        ("surface", "+ toolkit web (builtin)"),
        ("surface", "− toolkit jira (personal: alice)"),
        ("surface", "toolkit github include_tools"),
        ("surface", "toolkit github exclude_tools"),
        ("surface", "toolkit github confirm"),
    ]
    assert summaries(new, new) == []


def test_a_toolkit_resolved_to_another_scope_is_surface(base) -> None:
    old = definition(base)
    old["toolkits"] = [_kit("github", scope="personal", owner="alice")]
    new = definition(base)
    new["toolkits"] = [_kit("github", scope="instance")]
    assert summaries(old, new) == [
        ("surface", "toolkit github (personal: alice) → (instance)")
    ]


def test_model_role_changes_are_content(base) -> None:
    old = definition(base)
    new = dict(old, reasoning_model="openai:o3", followup_model=OTHER_MODEL)
    assert summaries(old, new) == [
        ("content", "reasoning_model (none) → openai:o3"),
        ("content", f"followup_model (none) → {OTHER_MODEL}"),
    ]
    assert summaries(new, dict(new, reasoning_model="openai:o4")) == [
        ("content", "reasoning_model openai:o3 → openai:o4")
    ]


def test_the_filesystem_is_surface(base) -> None:
    """A manifest without ``filesystem`` shows its defaults: the Company
    files read_write and the shared notes store."""
    old = definition(base)
    base["manifest"]["filesystem"] = {
        "company": "read",
        "store": {"scope": "shared", "name": "common1-perf", "access": "read"},
    }
    new = definition(base)

    assert summaries(old, new) == [
        ("surface", "filesystem.company read_write → read"),
        (
            "surface",
            "filesystem.store shared notes (read_write) → shared common1-perf (read)",
        ),
    ]
    base["manifest"]["filesystem"] = {"company": "none", "store": "none"}
    off = definition(base)
    assert summaries(old, off) == [
        ("surface", "filesystem.company read_write → none"),
        ("surface", "filesystem.store shared notes (read_write) → (none)"),
    ]
