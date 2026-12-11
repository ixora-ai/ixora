"""A v3 manifest's ``offload``: what the compiler writes for the load hook
(``dependencies.offload``), what it keeps out of the IBM i tools YAML and the
Toolbox marker, what it refuses, and how ``agents diff`` classifies it."""

from __future__ import annotations

from typing import Any

import pytest

from app.manifest.diff import classify
from app.manifest.schema import ManifestError
from tests.fixtures.dns import fake_source_dns
from tests.fixtures.manifests import stub_platform
from tests.http.test_manifest_v3 import HOLDS, IBMI, PG, TOP, _compile


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_platform(monkeypatch)
    fake_source_dns(monkeypatch)


def _mixed(**fields: Any) -> Any:
    tools = fields.pop("tools", {"top_customers": TOP, "open_holds": HOLDS})
    return _compile(sources={"shop": PG, "prod": IBMI}, tools=tools, **fields)


def test_without_offload_nothing_is_written() -> None:
    compiled = _mixed()

    assert "offload" not in compiled.config["dependencies"]
    assert "offload" not in compiled.definition


def test_named_tools_of_every_kind_offload_alone() -> None:
    compiled = _mixed(
        tools={
            "top_customers": {**TOP, "offload": True},
            "open_holds": {**HOLDS, "offload": True},
        },
        prebuilt=[
            {"source": "shop", "offload": ["execute_sql"]},
            {
                "source": "prod",
                "toolsets": ["sql"],
                "offload": ["validate_and_run_sql"],
            },
        ],
    )
    deps = compiled.config["dependencies"]

    assert deps["offload"] == {
        "default": False,
        "tools": ["execute_sql", "open_holds", "top_customers", "validate_and_run_sql"],
    }
    # Neither the IBM i tools YAML nor the Toolbox marker carries it.
    assert "offload" not in deps["ibmi_tools"]
    assert deps["toolbox"]["tools"]["top_customers"] == TOP
    assert "offload" not in deps["toolbox"]["prebuilt"][0]
    # The definition keeps what the manifest wrote.
    assert compiled.definition["ibmi"]["tools"]["open_holds"]["offload"] is True
    assert compiled.definition["ibmi"]["prebuilt"]["offload"] == [
        "validate_and_run_sql"
    ]


def test_agent_level_offload_covers_every_tool_but_the_opted_out() -> None:
    compiled = _mixed(
        offload={"threshold_chars": 4000, "ttl": "12h"},
        tools={"top_customers": {**TOP, "offload": False}, "open_holds": HOLDS},
    )

    assert compiled.config["dependencies"]["offload"] == {
        "default": True,
        "tools": ["top_customers"],
        "threshold_chars": 4000,
        "ttl_seconds": 43200,
    }
    assert compiled.definition["offload"] == {"threshold_chars": 4000, "ttl": "12h"}
    assert _mixed(offload=True).config["dependencies"]["offload"] == {
        "default": True,
        "tools": [],
    }


def test_agent_level_false_turns_every_tool_off() -> None:
    compiled = _mixed(offload=False, tools={"top_customers": {**TOP, "offload": True}})

    assert "offload" not in compiled.config["dependencies"]
    assert compiled.definition["offload"] is False
    assert any("top_customers included" in w for w in compiled.warnings)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (
            {"tools": {"top_customers": {**TOP, "offload": "yes"}}},
            "tools.top_customers.offload: must be true or false",
        ),
        (
            {"prebuilt": [{"source": "shop", "offload": ["drop_everything"]}]},
            "Unknown prebuilt tool 'drop_everything'",
        ),
        (
            {
                "prebuilt": [
                    {
                        "source": "shop",
                        "exclude": ["execute_sql"],
                        "offload": ["execute_sql"],
                    }
                ]
            },
            "prebuilt offload for 'shop' names execute_sql, which is not attached",
        ),
        (
            {
                "prebuilt": [
                    {"source": "prod", "toolsets": ["sql"], "offload": ["run_cl"]}
                ]
            },
            r"prebuilt\[prod\].offload: run_cl is not a tool of its toolsets",
        ),
        (
            {"offload": True, "options": {"compress_tool_results": True}},
            "offload and options.compress_tool_results cannot be on together",
        ),
        (
            {"options": {"offload_tool_results": True}},
            "offload_tool_results is not allowed",
        ),
    ],
)
def test_offload_refusals(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        _mixed(**fields)


def test_a_ttl_without_a_unit_is_refused() -> None:
    with pytest.raises(Exception, match="ttl is a number and a unit"):
        _mixed(offload={"ttl": "12"})


def test_offload_changes_are_content() -> None:
    base = _mixed()
    on = _mixed(offload=True)
    tool = _mixed(
        tools={"top_customers": {**TOP, "offload": True}, "open_holds": HOLDS}
    )
    holds = _mixed(
        tools={"top_customers": TOP, "open_holds": {**HOLDS, "offload": True}}
    )
    prebuilt = _mixed(prebuilt=[{"source": "shop", "offload": ["execute_sql"]}])
    plain = _mixed(prebuilt=[{"source": "shop"}])

    def changes(new: Any, old: Any = base) -> list[tuple[str, str]]:
        return [(c.class_, c.summary) for c in classify(old.definition, new.definition)]

    assert changes(on) == [("content", "offload (none) → True")]
    assert changes(tool) == [("content", "top_customers offload")]
    assert changes(holds) == [("content", "open_holds offload")]
    assert changes(prebuilt, plain) == [
        ("content", "prebuilt shop offload (none) → execute_sql")
    ]
