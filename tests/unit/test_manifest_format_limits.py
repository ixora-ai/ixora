"""F20 (B2): every list, map and free-form field of the manifest format has a
maximum, far above real use, refused before pydantic builds its entries.

Each entry costs compile, and many cost the checks, memory: 131,071 empty
v2 profiles in a 2 MB body peaked at 863 MiB. The table of limits and the largest
real value of each is in docs/agent-builder.md.
"""

from __future__ import annotations

import time
import tracemalloc
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from agents.tools.ibmi_studio_shared import _validate_tools_yaml
from app.manifest.bundle import resolve_tools
from app.manifest.compile import compile_bundle
from app.manifest.schema import (
    AgentManifestV3,
    Bundle,
    ManifestError,
    ManifestTools,
    Requires,
)
from connections.explore import ExploreRequest
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    load_bundle,
    stub_named_connections,
)


def _bundle() -> dict[str, Any]:
    return {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": "limits",
            "name": "Limits",
        }
    }


def _manifest(body: dict[str, Any]) -> dict[str, Any]:
    return body["manifest"]


def _source(n: int) -> dict[str, Any]:
    return {"type": "ibmi", "connection": "acmedev", **({"requires": {}} if n else {})}


def _objects(n: int) -> list[dict[str, str]]:
    return [
        {"object": f"LIB/O{i:04d}", "type": "*FILE", "authority": "*USE"}
        for i in range(n)
    ]


def _json_of(size: int) -> dict[str, str]:
    """A mapping that is ``size`` bytes as canonical JSON."""
    return {"k": "x" * (size - len('{"k":""}'))}


def _at_the_limits() -> dict[str, Any]:
    body = _bundle()
    manifest = _manifest(body)
    sources = {f"s{i:02d}": _source(0) for i in range(32)}
    sources["s00"]["requires"] = {"objects": _objects(1997)}
    sources["s01"]["requires"] = {
        "sql_privileges": [{"privilege": "SELECT", "on": "TABLE A.B"}],
        "special_authorities": ["*JOBCTL"],
        "function_usage": ["QIBM_DB_SQLADM"],
    }
    manifest["sources"] = sources
    manifest["skills"] = [f"skill-{i}" for i in range(256)]
    manifest["metadata"] = _json_of(64 * 1024)
    manifest["options"] = _json_of(64 * 1024)
    manifest["prebuilt"] = [
        {"source": "s00", "toolsets": [f"set-{i}" for i in range(256)]}
    ]
    manifest["tools"] = {
        f"t{i:04d}": {"type": "ibmi-sql", "source": "s00", "statement": "SELECT 1"}
        for i in range(1000)
    }
    manifest["tools"]["t0000"] = _json_of(64 * 1024)
    manifest["tool_files"] = [f"f{i}.yaml" for i in range(256)]
    manifest["toolkits"] = [
        {
            "name": "kit",
            "include_tools": [f"a{n}" for n in range(1024)],
            "exclude_tools": [f"b{n}" for n in range(1024)],
            "confirm": [f"c{n}" for n in range(1024)],
        },
        *(f"kit-{i}" for i in range(255)),
    ]
    body["files"] = {f"f{i}.yaml": "" for i in range(256)}
    return body


def test_a_manifest_at_every_limit_is_valid() -> None:
    """The format accepts every container at its maximum (compile then checks
    what each names: skills, toolsets and toolkits that exist)."""
    Bundle.model_validate(_at_the_limits())


def _set(
    path: Callable[[dict[str, Any]], Any], key: str, value: Any
) -> Callable[[dict[str, Any]], None]:
    def change(body: dict[str, Any]) -> None:
        path(body)[key] = value

    return change


OVER: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    (
        "sources",
        _set(_manifest, "sources", {f"s{i}": _source(0) for i in range(33)}),
        "sources: at most 32 entries; this has 33",
    ),
    (
        "files",
        _set(lambda b: b, "files", {f"f{i}": "" for i in range(257)}),
        "files: at most 256 entries; this has 257",
    ),
    (
        "skills",
        _set(_manifest, "skills", [f"s{i}" for i in range(257)]),
        "skills: at most 256 entries; this has 257",
    ),
    (
        "toolsets",
        _set(
            _manifest,
            "prebuilt",
            [{"source": "s", "toolsets": [f"t{i}" for i in range(257)]}],
        ),
        "toolsets: at most 256 entries; this has 257",
    ),
    (
        "tools",
        _set(_manifest, "tools", {f"t{i}": {} for i in range(1001)}),
        "tools: at most 1,000 entries; this has 1,001",
    ),
    (
        "one tool",
        _set(_manifest, "tools", {"big": _json_of(64 * 1024 + 1)}),
        "tools 'big': at most 64 KiB as JSON; this is 65,537 bytes",
    ),
    (
        "tool_files",
        _set(_manifest, "tool_files", [f"f{i}" for i in range(257)]),
        "tool_files: at most 256 entries; this has 257",
    ),
    (
        "toolkits",
        _set(_manifest, "toolkits", [f"k{i}" for i in range(257)]),
        "toolkits: at most 256 entries; this has 257",
    ),
    (
        "include_tools",
        _set(_manifest, "toolkits", [{"name": "k", "include_tools": ["t"] * 1025}]),
        "include_tools: at most 1,024 entries; this has 1,025",
    ),
    (
        "exclude_tools",
        _set(_manifest, "toolkits", [{"name": "k", "exclude_tools": ["t"] * 1025}]),
        "exclude_tools: at most 1,024 entries; this has 1,025",
    ),
    (
        "confirm",
        _set(_manifest, "toolkits", [{"name": "k", "confirm": ["t"] * 1025}]),
        "confirm: at most 1,024 entries; this has 1,025",
    ),
    (
        "requires, all sources",
        _set(
            _manifest,
            "sources",
            {
                "p": {**_source(1), "requires": {"objects": _objects(1500)}},
                "q": {**_source(1), "requires": {"objects": _objects(501)}},
            },
        ),
        "the sources declare at most 2,000 requirements together",
    ),
    (
        "metadata",
        _set(_manifest, "metadata", _json_of(64 * 1024 + 1)),
        "metadata: at most 64 KiB as JSON; this is 65,537 bytes",
    ),
    (
        "options",
        _set(_manifest, "options", _json_of(64 * 1024 + 1)),
        "options: at most 64 KiB as JSON; this is 65,537 bytes",
    ),
]


@pytest.mark.parametrize(
    ("change", "message"), [(c, m) for _, c, m in OVER], ids=[i for i, _, _ in OVER]
)
def test_a_container_past_its_limit_is_refused(
    change: Callable[[dict[str, Any]], None], message: str
) -> None:
    body = _bundle()
    change(body)
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(body)
    # A toolkit is a name or a ToolkitRef: the refusal is the ToolkitRef's.
    assert any(
        error["msg"].startswith(f"Value error, {message}")
        for error in caught.value.errors()
    )


def _tool_op(**fields: Any) -> dict[str, Any]:
    return {"op": "tool", "tool": "t", "tools": {}, **fields}


@pytest.mark.parametrize(
    ("model", "body", "message"),
    [
        (
            ExploreRequest,
            _tool_op(files={f"f{i}": "" for i in range(257)}),
            "files: at most 256 entries; this has 257",
        ),
        (
            ExploreRequest,
            _tool_op(parameters=_json_of(64 * 1024 + 1)),
            "parameters: at most 64 KiB as JSON",
        ),
        (
            ExploreRequest,
            _tool_op(tools={"ibmi": {f"t{i}": {} for i in range(1001)}}),
            "ibmi: at most 1,000 entries",
        ),
        (
            Requires,
            {"objects": _objects(2001)},
            "objects: at most 2,000 entries; this has 2,001",
        ),
    ],
    ids=["explore files", "explore parameters", "explore tools", "requires"],
)
def test_other_bodies_are_bounded_too(
    model: type[BaseModel], body: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        model.model_validate(body)
    assert [error["msg"] for error in caught.value.errors()][0].startswith(
        f"Value error, {message}"
    )


def test_a_count_is_refused_before_any_entry_is_validated() -> None:
    """33 sources that are each invalid give only the count's refusal: no
    entry was built (pydantic's own max_length would validate them all first)."""
    body = _bundle()
    body["manifest"]["sources"] = {f"s{i}": "not a mapping" for i in range(33)}
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(body)
    assert [e["msg"] for e in caught.value.errors()] == [
        "Value error, sources: at most 32 entries; this has 33"
    ]


def test_metadata_nested_too_deeply_is_refused() -> None:
    deep: Any = []
    for _ in range(20_000):  # json.loads refuses this deep a body
        deep = [deep]
    body = _bundle()
    body["manifest"]["metadata"] = {"k": deep}
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(body)
    assert caught.value.errors()[0]["msg"] == "Value error, metadata: nested too deeply"


def test_a_tool_with_21000_bad_parameters_reports_20_errors_cheaply() -> None:
    """Every invalid entry was a jsonschema error of a few KB, all built and
    sorted before any was reported: 64 such tools held 7 GiB for 100 s. Only
    the first 20 are built now."""
    document = {
        "tools": {
            "t": {
                "description": "x",
                "statement": "SELECT 1",
                "parameters": [{}] * 21_000,
            }
        }
    }
    tracemalloc.start()
    started = time.monotonic()
    try:
        errors = _validate_tools_yaml(document)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(errors) == 21
    assert errors[-1] == "and more: only the first 20 errors are listed"
    assert peak < 5 * 2**20
    assert time.monotonic() - started < 2


def test_an_inline_tools_errors_end_with_there_being_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Apply names inline tools' errors by their place in tools; the line
    that says there are more is not a place."""
    stub_named_connections(monkeypatch)
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["tools"] = {
        "d": {
            "type": "ibmi-sql",
            "source": "inspect",
            "description": "x",
            "statement": "SELECT 1",
            "parameters": [{}] * 30,
        }
    }
    with pytest.raises(ManifestError) as caught:
        compile_bundle(Bundle.model_validate(body))
    errors = caught.value.detail.split("; ")
    assert len(errors) == 21
    assert all(e.startswith("tools.d.parameters.") for e in errors[:20])
    assert errors[20] == "and more: only the first 20 errors are listed"


def _values_tool(values: int) -> dict[str, Any]:
    """A tool whose spec holds ``values`` JSON values: the mapping, the list
    and its items."""
    return {"x": [0] * (values - 2)}


def test_the_tools_hold_at_most_32768_json_values() -> None:
    """Compile writes each value of each tool into the canonical YAML, about
    0.24 KB apiece: 64 tools of 10,000-value enums, each under 64 KiB, took
    151 MiB. All 176 curated tools hold 2,927."""
    at = {"a": _values_tool(16_384), "b": _values_tool(16_384)}
    ManifestTools.model_validate({"ibmi": at})
    over = {"a": _values_tool(16_384), "b": _values_tool(16_385)}
    with pytest.raises(ValidationError) as caught:
        ManifestTools.model_validate({"ibmi": over})
    assert caught.value.errors()[0]["msg"] == (
        "Value error, the SQL tools hold at most 32,768 JSON values together "
        "(tools.ibmi and tools.ibmi_files)"
    )


def test_tools_from_files_count_toward_the_json_values() -> None:
    inline = {"a": _values_tool(32_000)}
    enum = ", ".join("0" for _ in range(1_000))
    files = {
        "more.yaml": (
            "tools:\n  b:\n    description: x\n"
            "    statement: SELECT 1 FROM SYSIBM.SYSDUMMY1 WHERE 1 = :p\n"
            "    parameters:\n"
            f"      - {{name: p, type: integer, description: x, enum: [{enum}]}}\n"
        )
    }
    tools = ManifestTools.model_validate({"ibmi": inline, "ibmi_files": ["more.yaml"]})
    with pytest.raises(ManifestError) as caught:
        resolve_tools(tools, files)
    assert caught.value.detail == (
        "tools.ibmi_files[more.yaml]: the SQL tools hold at most 32,768 JSON "
        "values together (tools.ibmi and tools.ibmi_files)."
    )


def test_a_v3_manifests_tools_hold_at_most_32768_json_values() -> None:
    manifest = {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": "probe",
        "name": "Probe",
        "sources": {"system": {"type": "ibmi", "connection": "acmedev"}},
        "tools": {"a": _values_tool(16_384), "b": _values_tool(16_385)},
    }
    with pytest.raises(ValidationError) as caught:
        AgentManifestV3.model_validate(manifest)
    assert caught.value.errors()[0]["msg"] == (
        "Value error, the tools hold at most 32,768 JSON values together "
        "(tools and tool_files)"
    )
