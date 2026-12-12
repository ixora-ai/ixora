"""F20 (tail): every string a manifest response repeats has a maximum, the
diff's line comparison is bounded, a daemon's text in a note is cut, and a
body with many unknown keys is one error.

The diff response repeats a tool's name for each object its statement names:
37 tools with names of 100,000 characters (a 3.5 MiB body) gave a 573 MiB
response. Requirement strings repeat in findings, and other names in checks
and the definition. The longest real name is a curated tool's 52 characters.
"""

from __future__ import annotations

import difflib
import tracemalloc
from collections.abc import Callable
from typing import Any

import pytest
import yaml
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from websockets.asyncio.server import ServerConnection

from agents.tools.ibmi_studio_shared import _validate_tools_yaml
from app.errors import _invalid_request
from app.manifest.bundle import resolve_v3_tools
from app.manifest.checks import static_checks
from app.manifest.diff import classify
from app.manifest.schema import Bundle, ManifestError, Requires
from connections.explore import ExploreRequest
from mapepire import close_all_pools
from tests.unit.test_manifest_check_limits import _definition, _target
from tests.unit.test_manifest_format_limits import _bundle, _manifest
from tests.unit.test_mapepire_hostile_daemon import _reply, _rows, _serve

# ---------------------------------------------------------------------------
# B3: names
# ---------------------------------------------------------------------------


def test_a_tool_name_is_at_most_1024_characters() -> None:
    over = _bundle()
    _manifest(over)["tools"] = {"t" * 100_000: {"statement": "SELECT 1"}}
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(over)
    [message] = [e["msg"] for e in caught.value.errors()]
    assert message.startswith(
        "Value error, a tool's name is at most 1,024 characters; these are "
        "longer: 'tttt"
    )
    assert len(message) < 200  # the name is not repeated whole


def test_a_tool_name_from_a_file_is_at_most_1024_characters() -> None:
    """Tool files carry names too: 36 names of 28,400 characters in four
    256 KiB files gave a 106 MB response."""
    text = yaml.safe_dump(
        {"tools": {"t" * 1025: {"description": "x", "statement": "SELECT 1"}}},
        width=10**9,
    )
    with pytest.raises(ManifestError) as caught:
        resolve_v3_tools({}, ["more.yaml"], {"more.yaml": text})
    assert caught.value.detail.startswith(
        "tool_files[more.yaml]: a tool's name is at most 1,024 characters"
    )


def test_explores_tool_request_takes_a_tool_name() -> None:
    with pytest.raises(ValidationError) as caught:
        ExploreRequest.model_validate(
            {
                "op": "tool",
                "tool": "t" * 1025,
                "definition": {"type": "ibmi-sql"},
                "source_type": "ibmi",
            }
        )
    assert caught.value.errors()[0]["loc"][-1] == "tool"


NAMES: list[tuple[str, Callable[[int], Callable[[dict[str, Any]], None]]]] = [
    (
        "toolset",
        lambda n: (
            lambda b: _manifest(b).update(
                prebuilt=[{"source": "s", "toolsets": ["s" * n]}]
            )
        ),
    ),
    ("toolkit", lambda n: lambda b: _manifest(b).update(toolkits=["k" * n])),
    (
        "toolkit ref",
        lambda n: lambda b: _manifest(b).update(toolkits=[{"name": "k" * n}]),
    ),
    (
        "toolkit tool",
        lambda n: (
            lambda b: _manifest(b).update(
                toolkits=[{"name": "k", "include_tools": ["t" * n]}]
            )
        ),
    ),
    ("skill", lambda n: lambda b: _manifest(b).update(skills=["s" * n])),
    (
        "skill owner",
        lambda n: (
            lambda b: _manifest(b).update(skills=[{"name": "s", "owner": "o" * n}])
        ),
    ),
]


@pytest.mark.parametrize(("make",), [(m,) for _, m in NAMES], ids=[i for i, _ in NAMES])
def test_a_repeated_name_is_at_most_1024_characters(
    make: Callable[[int], Callable[[dict[str, Any]], None]],
) -> None:
    at, over = _bundle(), _bundle()
    make(1024)(at)
    Bundle.model_validate(at)
    make(1025)(over)
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(over)
    assert any(
        "at most 1024 characters" in error["msg"] for error in caught.value.errors()
    )


REQUIRES: list[tuple[str, Callable[[int], dict[str, Any]]]] = [
    (
        "object",
        lambda n: {
            "objects": [
                {"object": "L/" + "O" * (n - 2), "type": "*FILE", "authority": "*USE"}
            ]
        },
    ),
    (
        "object type",
        lambda n: {
            "objects": [
                {"object": "L/O", "type": "*" + "A" * (n - 1), "authority": "*USE"}
            ]
        },
    ),
    (
        "authority",
        lambda n: {
            "objects": [{"object": "L/O", "type": "*FILE", "authority": "*" * n}]
        },
    ),
    (
        "privilege",
        lambda n: {"sql_privileges": [{"privilege": "S" * n, "on": "TABLE A.B"}]},
    ),
    (
        "privilege on",
        lambda n: {"sql_privileges": [{"privilege": "SELECT", "on": "T" * n}]},
    ),
    ("function usage", lambda n: {"function_usage": ["Q" * n]}),
]


@pytest.mark.parametrize(
    ("make",), [(m,) for _, m in REQUIRES], ids=[i for i, _ in REQUIRES]
)
def test_a_requirement_name_is_at_most_1024_characters(
    make: Callable[[int], dict[str, Any]],
) -> None:
    """An ibmi source's ``requires`` is a :class:`Requires`, which compile
    validates."""
    Requires.model_validate(make(1024))
    with pytest.raises(ValidationError) as caught:
        Requires.model_validate(make(1025))
    assert any(
        "at most 1024 characters" in error["msg"] for error in caught.value.errors()
    )


# ---------------------------------------------------------------------------
# S1: what the diff compares line by line
# ---------------------------------------------------------------------------


def test_inline_instructions_are_at_most_256_kib_like_a_file() -> None:
    at = _bundle()
    _manifest(at)["instructions"] = "i" * (256 * 1024)
    Bundle.model_validate(at)
    over = _bundle()
    _manifest(over)["instructions"] = "i" * (256 * 1024 + 1)
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(over)
    assert caught.value.errors()[0]["msg"] == (
        "Value error, at most 256 KiB, as a file; this is 262,145 bytes"
    )


def test_a_description_is_at_most_2048_characters() -> None:
    def body(n: int) -> dict[str, Any]:
        b = _bundle()
        _manifest(b)["description"] = "d" * n
        return b

    Bundle.model_validate(body(2048))
    with pytest.raises(ValidationError) as caught:
        Bundle.model_validate(body(2049))
    assert "at most 2048 characters" in caught.value.errors()[0]["msg"]


def _text(lines: list[str]) -> str:
    return "\n".join(lines)


def test_one_diff_compares_at_most_5000_lines() -> None:
    """difflib's time grows with the square of a field's lines in the worst
    order: 500,000 lines took 469 s through the route."""
    within = classify(
        {"instructions": _text([f"a{i}" for i in range(2000)])},
        {"instructions": _text([f"b{i}" for i in range(2000)])},
    )
    assert [c.summary for c in within] == ["instructions ~4000 lines"]
    past = classify(
        {"instructions": _text([f"a{i}" for i in range(3000)])},
        {"instructions": _text([f"b{i}" for i in range(3000)])},
    )
    assert [c.summary for c in past] == [
        "instructions changed (too large to show line by line)"
    ]


def test_tool_statements_share_the_diffs_5000_lines() -> None:
    def definition(prefix: str) -> dict[str, Any]:
        statement = _text([f"{prefix}{i}" for i in range(1000)])
        return {
            "ibmi": {
                "tools": {
                    name: {"statement": statement, "source": "p"}
                    for name in ("t1", "t2", "t3")
                }
            }
        }

    summaries = [c.summary for c in classify(definition("a"), definition("b"))]
    assert summaries == [
        "t1 statement ~2000 lines",
        "t2 statement ~2000 lines",
        "t3 statement changed (too large to show line by line)",
    ]


def _worst_order(lines_a_side: int) -> tuple[str, str]:
    """The same lines on each side, in the order slowest for difflib (pairs
    interleaved)."""
    lines = [f"a{i:x}" for i in range(lines_a_side)]
    half = lines_a_side // 2
    shuffled = [lines[j] for r in range(half) for j in range(r, lines_a_side, half)]
    return _text(lines), _text(shuffled)


def _count_diffs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The lines (both sides) of each difflib comparison ``classify`` makes."""
    compared: list[int] = []
    unified_diff = difflib.unified_diff

    def counting(a: list[str], b: list[str], *args: Any, **kwargs: Any) -> Any:
        compared.append(len(a) + len(b))
        return unified_diff(a, b, *args, **kwargs)

    monkeypatch.setattr(difflib, "unified_diff", counting)
    return compared


def test_the_worst_order_within_the_budget_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2,500 lines a side, all the budget, go to difflib as one comparison of
    5,000 lines, the most one diff hands it: 0.32 s here, 1.5 s on a CI
    runner under coverage. The test counts what difflib is given instead of
    timing it, so a slow runner cannot fail it."""
    compared = _count_diffs(monkeypatch)
    old, new = _worst_order(2500)
    [change] = classify({"instructions": old}, {"instructions": new})
    assert change.summary == "instructions ~2498 lines"
    assert compared == [5000]


def test_past_the_budget_nothing_is_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    """12,000 lines a side in the worst order took 8.3 s before the budget;
    now difflib never sees them."""
    compared = _count_diffs(monkeypatch)
    old, new = _worst_order(12_000)
    [change] = classify({"instructions": old}, {"instructions": new})
    assert change.summary == "instructions changed (too large to show line by line)"
    assert compared == []


# ---------------------------------------------------------------------------
# S2: a daemon's text in a note
# ---------------------------------------------------------------------------


async def test_a_daemons_text_in_a_note_is_cut_and_escaped() -> None:
    """The member's daemon may answer every statement with 8 KiB of control
    characters, which JSON writes as six bytes each: 1,000 such tools gave a
    47 MB response."""

    async def failing(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        await _reply(ws, msg, success=False, error="\x01" * 8192)

    async with _serve(failing) as daemon:
        try:
            result = await static_checks(
                _definition({"T": "one"}), {"one": _target(daemon, 12)}
            )
        finally:
            await close_all_pools()
    [note] = [c.message for c in result.checks if c.tool == "T"]
    assert note.startswith("could not parse the statement: ")
    assert "\x01" not in note
    assert "\\x01" in note
    assert len(note) <= len("could not parse the statement: ") + 512 + 3


# ---------------------------------------------------------------------------
# S3: a refused body is one error, and a 422 lists at most 20
# ---------------------------------------------------------------------------


def test_400000_unknown_keys_are_one_error_in_little_memory() -> None:
    """pydantic built one error for each unknown key: 400,000 of them (a
    3.75 MiB body) held 385 MiB and stalled the event loop for 0.97 s. One
    error and a small peak (3 MiB here) show that path is gone; the test
    does not time the call, because under tracemalloc and coverage on a
    loaded runner the one-error path itself took 1.3 to 2.5 s."""
    body = _bundle()
    _manifest(body).update({f"{i:x}": 0 for i in range(400_000)})
    tracemalloc.start()
    try:
        with pytest.raises(ValidationError) as caught:
            Bundle.model_validate(body)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert [e["msg"] for e in caught.value.errors()] == [
        "Value error, 400,000 unknown keys: '0', '1', '2', ..."
    ]
    assert peak < 16 * 2**20


def test_explore_refuses_unknown_keys_with_one_error() -> None:
    body = {"op": "schemas", **{f"k{i}": 0 for i in range(1000)}}
    with pytest.raises(ValidationError) as caught:
        ExploreRequest.model_validate(body)
    [error] = caught.value.errors()
    assert error["msg"] == "Value error, 1,000 unknown keys: 'k0', 'k1', 'k2', ..."


def test_a_422_lists_at_most_20_errors_and_cuts_long_keys() -> None:
    errors = [
        {"loc": ("body", "x" * 10_000, i), "msg": "Input should be a valid string"}
        for i in range(100)
    ]
    detail = _invalid_request(RequestValidationError(errors)).detail
    problems = detail.split("; ")
    assert len(problems) == 21
    assert problems[-1] == "and 80 more errors"
    assert problems[0] == f"body.{'x' * 64}.0: Input should be a valid string"


def test_a_tool_schema_error_keeps_512_characters() -> None:
    """jsonschema writes the offending value into its message: a 200 KB
    parameters string made one error line of 200 KB, and a refusal lists 20."""
    errors = _validate_tools_yaml(
        {
            "tools": {
                "t": {"description": "x", "statement": "S", "parameters": "p" * 200_000}
            }
        }
    )
    assert [len(e) for e in errors] == [515]
