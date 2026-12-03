"""F20 (R1 residual): what a manifest diff's checks may hold, against a daemon
a member runs.

A diff checks every tool's statement (``QSYS2.PARSE_STATEMENT``), then looks
up both names of each table those answers name, on the slot's own
connection, with no model call: a member sizes the work with the tool count,
and their daemon sizes every answer. The checks copy rows out of each
result and keep them until the report is built, so each check query takes a
small cap, the diff runs a few at a time, and a name longer than IBM i
allows is not kept.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from uuid import UUID

import pytest
from websockets.asyncio.server import ServerConnection

import app.manifest.checks as checks_mod
from app.manifest.checks import static_checks
from connections.service import ConnectionTarget
from mapepire import close_all_pools
from runtime.authority import table_names
from tests.unit.test_mapepire_hostile_daemon import _reply, _rows, _serve, _server

REQUIRES: dict[str, list[Any]] = {
    "objects": [],
    "sql_privileges": [],
    "special_authorities": [],
    "function_usage": [],
}


def _target(daemon: Any, n: int) -> ConnectionTarget:
    return ConnectionTarget(
        connection_id=UUID(int=n),
        name=f"alice{n}@acmedev",
        user="ALICE",
        system_name="ACMEDEV",
        server=_server(daemon),
        jdbc_options={"access": "read call"},
        access="read call",
        pool_key=f"conn:limits:{n}",
        owner="test",
    )


def _definition(tools: dict[str, str]) -> dict[str, Any]:
    """``tools``: name → slot, each with its own statement."""
    return {
        "tools": {
            "ibmi": {
                name: {"profile": slot, "statement": f"SELECT * FROM LIB.{name}"}
                for name, slot in tools.items()
            },
            "profile": None,
            "toolsets": [],
        },
        "profiles": {slot: {"requires": REQUIRES} for slot in set(tools.values())},
    }


async def test_a_diffs_checks_run_eight_at_a_time() -> None:
    """Two slots on two connections: two pools of 8 jobs, one diff."""
    running = most = 0

    async def slow_parse(ws: ServerConnection, msg: dict[str, Any]) -> None:
        nonlocal running, most
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.02)
        running -= 1
        await _reply(ws, msg, has_results=True, data=[], is_done=True)

    async with _serve(slow_parse) as daemon:
        targets = {"one": _target(daemon, 1), "two": _target(daemon, 2)}
        tools = {f"T{n}": ("one", "two")[n % 2] for n in range(40)}
        try:
            result = await static_checks(_definition(tools), targets, [])
        finally:
            await close_all_pools()

    assert not [c for c in result.checks if c.message.startswith("could not")]
    assert most <= 8  # 16 before: two pools of 8


async def test_a_check_that_waits_too_long_for_its_turn_is_a_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A daemon that answers every statement slowly holds a diff no longer
    than the wait plus one statement: the tools still waiting for their turn
    then are not checked, with one note for their profile (not one each)."""
    monkeypatch.setattr(checks_mod, "CHECK_WAIT_SECONDS", 0.6, raising=False)
    parsed = 0

    async def slow(ws: ServerConnection, msg: dict[str, Any]) -> None:
        nonlocal parsed
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        parsed += "PARSE_STATEMENT" in msg["sql"]
        await asyncio.sleep(0.2)
        await _reply(ws, msg, has_results=True, data=[], is_done=True)

    tools = {f"T{n}": "one" for n in range(80)}  # 2 s at 8 at a time
    async with _serve(slow) as daemon:
        started = time.monotonic()
        try:
            result = await static_checks(
                _definition(tools), {"one": _target(daemon, 5)}, []
            )
        finally:
            await close_all_pools()
        elapsed = time.monotonic() - started

    assert elapsed < 0.6 + 0.2 + 0.5
    assert 16 <= parsed < 80  # at least two rounds ran, and not all of them
    assert [
        (c.slot, c.tool, c.message)
        for c in result.checks
        if c.message.startswith("not checked")
    ] == [
        (
            "one",
            None,
            "not checked: timed out after 0.6 s waiting for the diff's other checks",
        )
    ]


async def test_a_check_answer_over_128_kib_is_a_note_and_not_kept() -> None:
    """About 590 KiB once parsed: under the 1 MiB a query used to take."""
    rows = json.dumps(
        [{"NAME_TYPE": "TABLE", "SCHEMA": "LIB", "NAME": "T", "USAGE_TYPE": "Q" * 400}]
        * 200
    )

    async def wide_parse(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] in ("sql", "prepare_sql_execute"):
            await ws.send(
                '{"id":"%s","success":true,"has_results":true,"is_done":true,'
                '"data":%s}' % (msg["id"], rows)
            )
        else:
            await _rows(ws, msg)

    async with _serve(wide_parse) as daemon:
        try:
            result = await static_checks(
                _definition({"T0": "one"}), {"one": _target(daemon, 3)}, []
            )
        finally:
            await close_all_pools()

    [note] = [c.message for c in result.checks if c.tool == "T0"]
    assert note == (
        "not checked: the statement names too many objects to check (its parse "
        "result is over 128 KiB); the apply is not affected"
    )
    assert result.references == []


def _parse_rows(rows_for: Any) -> Any:
    """A daemon whose PARSE_STATEMENT answers are ``rows_for(statement)``; it
    counts the statements it parses."""
    parsed: list[str] = []

    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        if "PARSE_STATEMENT" in msg["sql"]:
            parsed.append(msg["parameters"][0])
            data = rows_for(msg["parameters"][0])
        else:
            data = []
        await _reply(ws, msg, has_results=True, data=data, is_done=True)

    script.parsed = parsed  # type: ignore[attr-defined]
    return script


async def test_a_diff_checks_objects_up_to_the_cap_in_tool_name_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1: each object a statement names keeps a row, table names and a
    Reference, so a diff checks at most MAX_CHECKED of them. The cut falls
    in tool-name order, the same for the same manifest, and the tools past it
    are not even parsed."""
    monkeypatch.setattr(checks_mod, "MAX_CHECKED", 7)

    def three(statement: str) -> list[dict[str, str]]:
        tool = statement.rsplit(".", 1)[1]
        return [
            {
                "NAME_TYPE": "TABLE",
                "SCHEMA": "LIB",
                "NAME": f"{tool}_{i}",
                "USAGE_TYPE": "QUERY",
            }
            for i in range(3)
        ]

    script = _parse_rows(three)
    tools = {f"T{n:02d}": "one" for n in range(20)}
    notes = []
    for _ in range(2):  # the same manifest: the same cut
        async with _serve(script) as daemon:
            try:
                result = await static_checks(
                    _definition(tools), {"one": _target(daemon, 6)}, []
                )
            finally:
                await close_all_pools()
        notes.append(
            [
                (c.slot, c.tool, c.message)
                for c in result.checks
                if c.message.startswith("not checked")
            ]
        )

    # One note for the profile, not one per tool.
    assert (
        notes[0]
        == notes[1]
        == [
            (
                "one",
                None,
                "not checked: a diff checks at most 7 requirements, tools and "
                "objects, so 18 of its tools were not checked",
            )
        ]
    )
    assert sorted({r.tool for r in result.references}) == ["T00", "T01"]
    assert len(script.parsed) == 2 * 8  # one batch of 8 a diff; none after it


async def test_declared_requirements_count_toward_the_cap_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B2: each declared object is a table-name lookup and a possible
    "declared but no tool references it" warning, so the declarations count
    toward MAX_CHECKED first, in profile and list order. Those past it are
    not looked up and draw no warning; with the budget spent, no tool is
    checked against a partial declaration. Lookups run 8 at a time."""
    monkeypatch.setattr(checks_mod, "MAX_CHECKED", 5)
    running = most = 0
    looked_up: list[str] = []

    async def lookups(ws: ServerConnection, msg: dict[str, Any]) -> None:
        nonlocal running, most
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        data: list[dict[str, str]] = []
        if "SYSTABLES" in msg["sql"]:
            running += 1
            most = max(most, running)
            looked_up.append(msg["parameters"][1])
            await asyncio.sleep(0.01)
            running -= 1
        await _reply(ws, msg, has_results=True, data=data, is_done=True)

    declared = [
        {"object": f"LIB/T{n:02d}", "type": "*FILE", "authority": "*USE"}
        for n in range(12)
    ]
    definition = _definition({"A": "one", "B": "one"})
    definition["profiles"]["one"] = {"requires": {**REQUIRES, "objects": declared}}
    async with _serve(lookups) as daemon:
        try:
            result = await static_checks(definition, {"one": _target(daemon, 8)}, [])
        finally:
            await close_all_pools()

    assert sorted(looked_up) == ["T00", "T01", "T02", "T03", "T04"]
    assert most <= 8
    assert [(c.level, c.message) for c in result.checks] == [
        (
            "note",
            "not checked: a diff checks at most 5 requirements, tools and "
            "objects, so 2 of its tools and 7 of its declared requirements were "
            "not checked",
        )
    ]
    assert result.references == []


async def test_every_tool_costs_at_least_one_of_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tool whose parse fails or names nothing still costs a query, and its
    note if it fails; a free-form tool costs its note. So each costs at least
    one of MAX_CHECKED, free-form tools first after the declarations: tools
    past the cap are neither parsed nor noted one by one."""
    monkeypatch.setattr(checks_mod, "MAX_CHECKED", 5)

    async def failing(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        failing.parsed += 1  # type: ignore[attr-defined]
        await _reply(ws, msg, success=False, error="SQL0104 token not valid")

    failing.parsed = 0  # type: ignore[attr-defined]
    tools = {f"T{n:02d}": "one" for n in range(20)}
    definition = _definition(tools)
    for name in ("F0", "F1"):
        definition["tools"]["ibmi"][name] = {"profile": "one", "statement": ":sql"}
    definition["profiles"]["one"] = {
        "requires": {**REQUIRES, "special_authorities": ["*JOBCTL"]}
    }
    async with _serve(failing) as daemon:
        try:
            result = await static_checks(definition, {"one": _target(daemon, 10)}, [])
        finally:
            await close_all_pools()

    # 1 declaration + 2 free-form tools + the first 2 failed tools = 5; the
    # rest of that batch of 8 is past the cap, and no batch runs after it.
    assert failing.parsed == 8  # type: ignore[attr-defined]
    assert sorted((c.tool or "", c.message.split(":")[0]) for c in result.checks) == [
        ("", "not checked"),
        ("F0", "free-form statement"),
        ("F1", "free-form statement"),
        ("T00", "could not parse the statement"),
        ("T01", "could not parse the statement"),
    ]
    assert [c.message for c in result.checks if c.tool is None] == [
        "not checked: a diff checks at most 5 requirements, tools and objects, "
        "so 18 of its tools were not checked"
    ]


async def test_a_table_lookup_that_waits_too_long_is_a_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A declared object whose lookup gets no turn in time is noted for its
    profile, and nothing of that profile is judged unused."""
    monkeypatch.setattr(checks_mod, "CHECK_WAIT_SECONDS", 0.3)

    async def slow(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] not in ("sql", "prepare_sql_execute"):
            await _rows(ws, msg)
            return
        if "SYSTABLES" in msg["sql"]:
            await asyncio.sleep(0.2)
        await _reply(ws, msg, has_results=True, data=[], is_done=True)

    declared = [
        {"object": f"LIB/T{n:02d}", "type": "*FILE", "authority": "*USE"}
        for n in range(40)
    ]
    definition = _definition({"A": "one"})
    definition["profiles"]["one"] = {"requires": {**REQUIRES, "objects": declared}}
    async with _serve(slow) as daemon:
        try:
            result = await static_checks(definition, {"one": _target(daemon, 9)}, [])
        finally:
            await close_all_pools()

    messages = [c.message for c in result.checks]
    assert (
        "not checked: timed out after 0.3 s waiting for the diff's other checks"
        in messages
    )
    assert not [m for m in messages if "is declared but no tool references it" in m]


async def test_a_parse_row_longer_than_ibm_i_allows_is_a_note() -> None:
    """PARSE_STATEMENT's NAME and SCHEMA are VARCHAR(128), NAME_TYPE (30) and
    USAGE_TYPE (17): a longer value is not the IBM i's, and nothing of the
    answer is kept. Columns the checks do not read are dropped."""

    def rows(statement: str) -> list[dict[str, Any]]:
        name = "N" * (129 if statement.endswith("LONG") else 128)
        return [
            {
                "NAME_TYPE": "TABLE",
                "SCHEMA": "LIB",
                "NAME": name,
                "USAGE_TYPE": "QUERY",
                "EXTRA": "x" * 50_000,
            }
        ]

    async with _serve(_parse_rows(rows)) as daemon:
        try:
            result = await static_checks(
                _definition({"LONG": "one", "OK": "one"}),
                {"one": _target(daemon, 7)},
                [],
            )
        finally:
            await close_all_pools()

    assert [(c.tool, c.message) for c in result.checks if c.tool] == [
        (
            "LONG",
            "not checked: the answer holds a value longer than its "
            "PARSE_STATEMENT column allows, so it is not the IBM i's",
        )
    ]
    assert [(r.tool, r.object) for r in result.references] == [
        ("OK", "LIB." + "N" * 128)
    ]


async def test_a_table_name_longer_than_ibm_i_allows_is_not_kept() -> None:
    """TABLE_SCHEMA and TABLE_NAME are VARCHAR(128) in QSYS2.SYSTABLES."""

    def answer(schema: str) -> Any:
        async def names(ws: ServerConnection, msg: dict[str, Any]) -> None:
            if msg["type"] not in ("sql", "prepare_sql_execute"):
                await _rows(ws, msg)
                return
            row = {
                "TABLE_SCHEMA": schema,
                "TABLE_NAME": "ORDER_HEADERS",
                "SYSTEM_TABLE_SCHEMA": "ORDLIB",
                "SYSTEM_TABLE_NAME": "ORDHDR",
            }
            await _reply(ws, msg, has_results=True, data=[row], is_done=True)

        return names

    found = []
    for schema in ("S" * 128, "S" * 129):
        async with _serve(answer(schema)) as daemon:
            try:
                found.append(
                    await table_names(_target(daemon, 4), "ORDLIB", "ORDER_HEADERS")
                )
            finally:
                await close_all_pools()

    assert found[0] is not None and found[0].schema == "S" * 128
    assert found[1] is None
