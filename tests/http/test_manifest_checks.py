"""Static checks of tool SQL against each slot's ``requires``.

``QSYS2.PARSE_STATEMENT`` is faked with rows captured from a real IBM i
(7.5) for the same statements, so the mapping is tested against what the
service actually returns.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import app.manifest.checks as checks_mod
import runtime.authority as authority_mod
from app.manifest import Bundle, compile_bundle
from app.manifest.checks import PARSE_STATEMENT, static_checks, to_markers
from runtime.authority import SYSTEM_TABLE_NAMES
from tests.fixtures.manifests import ORDER_HOLDS_DIR, load_bundle, stub_platform


def _row(kind: str, schema: str | None, name: str) -> dict[str, Any]:
    return {"NAME_TYPE": kind, "SCHEMA": schema, "NAME": name}


# Statement fragment → PARSE_STATEMENT rows (NAME_TYPE <> 'COLUMN'), as returned
# live for the order-holds tools and the extra statements below.
_PARSED: dict[str, list[dict[str, Any]]] = {
    "FROM ORDLIB.ORDHDR H": [
        _row("FUNCTION", None, "DAYS"),
        _row("TABLE", "ORDLIB", "ORDHDR"),
        _row("TABLE", "ORDLIB", "CUSTMAS"),
        _row("FUNCTION", None, "DAYS"),
    ],
    "FROM ORDLIB.CUSTMAS": [_row("TABLE", "ORDLIB", "CUSTMAS")],
    "FROM ORDLIB.HOLDLOG": [_row("TABLE", "ORDLIB", "HOLDLOG")],
    "CALL ORDLIB.RELEASE_HOLD": [_row("PROC", "ORDLIB", "RELEASE_HOLD")],
    "FROM ORDLIB.ORDDTL": [_row("TABLE", "ORDLIB", "ORDDTL")],
    "FROM ORDLIB.ORDER_LINES": [_row("TABLE", "ORDLIB", "ORDER_LINES")],
    "FROM ORDHDR": [_row("TABLE", None, "ORDHDR")],
    "ACTIVE_JOB_INFO": [_row("FUNCTION", "QSYS2", "ACTIVE_JOB_INFO")],
    "QCMDEXC": [_row("PROC", "QSYS2", "QCMDEXC")],
    "SYSDUMMY1": [_row("TABLE", "SYSIBM", "SYSDUMMY1")],
}


class _FakeConnections:
    def __init__(self) -> None:
        self.parsed: list[tuple[str, str]] = []
        # QSYS2.SYSTABLES rows: (schema, SQL name, system schema, system name)
        self.tables: list[tuple[str, str, str, str]] = []

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        if sql == SYSTEM_TABLE_NAMES:
            schema, name = params[:2]
            return [
                {
                    "TABLE_SCHEMA": t[0],
                    "TABLE_NAME": t[1],
                    "SYSTEM_TABLE_SCHEMA": t[2],
                    "SYSTEM_TABLE_NAME": t[3],
                }
                for t in self.tables
                if (schema, name) in ((t[0], t[1]), (t[2], t[3]))
            ]
        assert sql == PARSE_STATEMENT
        (statement,) = params
        self.parsed.append((target.name, statement))
        if "BROKEN" in statement:
            raise RuntimeError("SQL0104 Token BROKEN was not valid")
        return next(rows for key, rows in _PARSED.items() if key in statement)


@pytest.fixture(autouse=True)
def platform(monkeypatch) -> None:
    stub_platform(monkeypatch)


@pytest.fixture
def connections(monkeypatch) -> _FakeConnections:
    fake = _FakeConnections()
    monkeypatch.setattr(checks_mod, "get_connections_service", lambda: fake)
    monkeypatch.setattr(authority_mod, "get_connections_service", lambda: fake)
    return fake


def _target(name: str) -> Any:
    return SimpleNamespace(name=name)


BOTH = {
    "inspect": _target("ohinspect@acmedev"),
    "release": _target("ohrelease@acmedev"),
}


def definition(body: dict[str, Any]) -> dict[str, Any]:
    return compile_bundle(Bundle.model_validate(body)).definition


def found(checks) -> list[tuple[str, str | None, str, str]]:
    return [(c.level, c.tool, c.slot, c.message) for c in checks]


def _add_tool(body: dict[str, Any], name: str, statement: str, slot: str) -> None:
    body["manifest"]["tools"]["ibmi"] = {
        **body["manifest"]["tools"].get("ibmi", {}),
        name: {
            "description": f"The {name} tool.",
            "statement": statement,
            "profile": slot,
        },
    }


def test_to_markers_replaces_parameters_outside_literals() -> None:
    sql = "SELECT 'a:b', ':x' FROM T WHERE A = :a AND B IN (:b_2) AND T > '12:30';\n"
    assert (
        to_markers(sql)
        == "SELECT 'a:b', ':x' FROM T WHERE A = ? AND B IN (?) AND T > '12:30'"
    )
    assert to_markers("SELECT 'it''s :x' FROM T WHERE N = :n") == (
        "SELECT 'it''s :x' FROM T WHERE N = ?"
    )


async def test_the_spec_agent_declares_everything_its_tools_use(connections) -> None:
    checks = await static_checks(definition(load_bundle(ORDER_HOLDS_DIR)), BOTH, [])
    assert checks == []
    # Each statement is parsed through its own slot's connection, markers bound.
    by_target = sorted(target for target, _ in connections.parsed)
    assert by_target == ["ohinspect@acmedev"] * 3 + ["ohrelease@acmedev"]
    assert ("ohrelease@acmedev", "CALL ORDLIB.RELEASE_HOLD(?, ?)") in connections.parsed
    assert all(
        ":" not in statement.split("'")[0] for _, statement in connections.parsed
    )


async def test_undeclared_and_unused_objects(connections) -> None:
    """J4 before the requires edit: line_items reads ORDDTL, not declared."""
    body = load_bundle(ORDER_HOLDS_DIR)
    _add_tool(
        body, "line_items", "SELECT * FROM ORDLIB.ORDDTL WHERE ORDNO = :o", "inspect"
    )
    release = body["manifest"]["profiles"]["release"]["requires"]
    release["objects"] = []  # the ORDLIB *LIB line
    release["sql_privileges"].append(
        {"privilege": "SELECT", "on": "TABLE ORDLIB.ORDHDR"}
    )
    checks = await static_checks(definition(body), BOTH, [])
    assert found(checks) == [
        (
            "warning",
            "line_items",
            "inspect",
            "ORDLIB/ORDDTL is not in profiles.inspect.requires.objects",
        ),
        (
            "warning",
            "release_hold",
            "release",
            "library ORDLIB (*LIB) is not in profiles.release.requires.objects",
        ),
        (
            "warning",
            None,
            "release",
            "ORDLIB/ORDHDR is declared but no tool references it",
        ),
    ]


async def test_undeclared_routine_and_unqualified_names(connections) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["profiles"]["release"]["requires"]["sql_privileges"] = []
    _add_tool(body, "loose", "SELECT * FROM ORDHDR", "inspect")
    checks = await static_checks(definition(body), BOTH, [])
    assert found(checks) == [
        (
            "warning",
            "loose",
            "inspect",
            "unqualified name ORDHDR: qualify it with its library (the library "
            "list decides what it resolves to)",
        ),
        (
            "warning",
            "release_hold",
            "release",
            "EXECUTE ON PROCEDURE ORDLIB.RELEASE_HOLD is not in "
            "profiles.release.requires.sql_privileges",
        ),
    ]


async def test_declared_only_tools_suppress_the_unused_check(connections) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    inspect = body["manifest"]["profiles"]["inspect"]["requires"]
    inspect["objects"].append(
        {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"}
    )
    _add_tool(body, "jobs", "SELECT * FROM TABLE(QSYS2.ACTIVE_JOB_INFO()) A", "inspect")
    _add_tool(body, "cl", "CALL QSYS2.QCMDEXC(:command)", "inspect")
    _add_tool(body, "catalog", "SELECT 1 FROM SYSIBM.SYSDUMMY1", "release")
    _add_tool(body, "free_form", ":sql", "release")
    checks = await static_checks(definition(body), BOTH, [])
    assert found(checks) == [
        (
            "note",
            "free_form",
            "release",
            "free-form statement: declared only, requires taken as stated",
        ),
        (
            "note",
            "cl",
            "inspect",
            "runs CL through QCMDEXC: declared only, requires taken as stated",
        ),
        (
            "note",
            "jobs",
            "inspect",
            "calls IBM service QSYS2.ACTIVE_JOB_INFO: declare the special "
            "authorities or function usage it needs",
        ),
    ]
    # The free-form statement is never sent to the parser.
    assert all(statement != "?" for _, statement in connections.parsed)


async def test_declared_ibm_objects_are_never_reported_unused(connections) -> None:
    """IBM schemas are not compared: PARSE_STATEMENT names QSYS2 services by
    their SQL names, the manifest declares them in CL form."""
    body = load_bundle(ORDER_HOLDS_DIR)
    inspect = body["manifest"]["profiles"]["inspect"]["requires"]
    inspect["objects"] += [
        {"object": "QSYS2", "type": "*LIB", "authority": "*EXECUTE"},
        {"object": "QSYS2/SYS_STATUS", "type": "*FILE", "authority": "*USE"},
    ]
    inspect["sql_privileges"] = [
        {"privilege": "EXECUTE", "on": "FUNCTION QSYS2.ACTIVE_JOB_INFO"}
    ]
    checks = await static_checks(definition(body), BOTH, [])
    assert [c for c in checks if "declared but" in c.message] == []


async def test_parse_failure_is_a_note(connections) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    _add_tool(body, "broken", "SELECT BROKEN FROM", "release")
    checks = await static_checks(definition(body), BOTH, [])
    assert found(checks) == [
        (
            "note",
            "broken",
            "release",
            "could not parse the statement: SQL0104 Token BROKEN was not valid",
        )
    ]


async def test_unbound_slots_are_skipped_with_one_note(connections) -> None:
    checks = await static_checks(
        definition(load_bundle(ORDER_HOLDS_DIR)),
        {"release": BOTH["release"]},
        ["inspect"],
    )
    assert found(checks) == [
        (
            "note",
            None,
            "inspect",
            "profile 'inspect' is not bound: its tools were not checked",
        )
    ]
    assert [target for target, _ in connections.parsed] == ["ohrelease@acmedev"]


async def test_nothing_bound_needs_no_connection(monkeypatch) -> None:
    def unavailable() -> Any:
        raise AssertionError("no connection is needed")

    monkeypatch.setattr(checks_mod, "get_connections_service", unavailable)
    checks = await static_checks(
        definition(load_bundle(ORDER_HOLDS_DIR)), {}, ["inspect", "release"]
    )
    assert [c.slot for c in checks] == ["inspect", "release"]
    # A bound slot whose connection could not be resolved is neither checked
    # nor called unbound (apply reports why it was skipped).
    assert await static_checks(definition(load_bundle(ORDER_HOLDS_DIR)), {}, []) == []


async def test_a_table_matches_under_either_of_its_names(connections) -> None:
    """A statement names ORDER_LINES (SQL); requires names ORDDTL (system):
    one file, so neither side is reported."""
    connections.tables = [("ORDLIB", "ORDER_LINES", "ORDLIB", "ORDDTL")]
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["profiles"]["inspect"]["requires"]["objects"].append(
        {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"}
    )
    _add_tool(body, "lines", "SELECT * FROM ORDLIB.ORDER_LINES", "inspect")

    assert await static_checks(definition(body), BOTH, []) == []

    # Declared by its SQL name, used by its system name: the same.
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["profiles"]["inspect"]["requires"]["objects"].append(
        {"object": "ORDLIB/ORDER_LINES", "type": "*FILE", "authority": "*USE"}
    )
    _add_tool(body, "lines", "SELECT * FROM ORDLIB.ORDDTL", "inspect")

    assert await static_checks(definition(body), BOTH, []) == []
