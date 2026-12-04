"""Static checks of tool SQL, and the ``requires`` they suggest per slot.

``QSYS2.PARSE_STATEMENT`` is faked with rows shaped as a real IBM i returns
them for the same statements (``USAGE_TYPE`` values captured on 7.4), so the
mapping is tested against what the service actually returns.
"""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import agents.tools.ibmi.backends.mapepire as mapepire_mod
import agents.utils.tools as tools_mod
import app.manifest.checks as checks_mod
import runtime.authority as authority_mod
from app.manifest import Bundle, compile_bundle
from app.manifest.checks import (
    PARSE_STATEMENT,
    SYSTEM_SCHEMA_NAME,
    CheckResult,
    static_checks,
    to_markers,
)
from mapepire import MapepireConnectionError, MapepireLookupBusy
from runtime.authority import SYSTEM_TABLE_NAMES
from tests.fixtures.manifests import ORDER_HOLDS_DIR, load_bundle, stub_platform


def _row(
    kind: str, schema: str | None, name: str, usage: str = "QUERY"
) -> dict[str, Any]:
    return {"NAME_TYPE": kind, "SCHEMA": schema, "NAME": name, "USAGE_TYPE": usage}


# Statement fragment → PARSE_STATEMENT rows (NAME_TYPE <> 'COLUMN'), as returned
# live for the order-holds tools and the extra statements below. The first
# fragment a statement contains wins.
_PARSED: dict[str, list[dict[str, Any]]] = {
    "FROM ORDLIB.ORDHDR H": [
        _row("FUNCTION", None, "DAYS"),
        _row("TABLE", "ORDLIB", "ORDHDR"),
        _row("TABLE", "ORDLIB", "CUSTMAS"),
        _row("FUNCTION", None, "DAYS"),
    ],
    "UPDATE ORDLIB.ORDHDR": [
        _row("TABLE", "ORDLIB", "ORDHDR"),
        _row("TABLE", "ORDLIB", "ORDHDR", "TARGET TABLE"),
        _row("TABLE", "ORDLIB", "ORDDTL"),
    ],
    "FROM ORDLIB.CUSTMAS": [_row("TABLE", "ORDLIB", "CUSTMAS")],
    "FROM ORDLIB.HOLDLOG": [_row("TABLE", "ORDLIB", "HOLDLOG")],
    "CALL ORDLIB.RELEASE_HOLD": [
        _row("PROC", "ORDLIB", "RELEASE_HOLD", "TARGET PROCEDURE")
    ],
    "CALL ORDER_MANAGEMENT.RELEASE": [
        _row("PROC", "ORDER_MANAGEMENT", "RELEASE", "TARGET PROCEDURE")
    ],
    # A delimited lower-case schema: CALL keeps its quotes, a function does not
    # (both as returned by a live IBM i).
    'CALL "mylib".RELEASE_HOLD': [
        _row("PROC", '"mylib"', "RELEASE_HOLD", "TARGET PROCEDURE")
    ],
    '"mylib".FN1': [_row("FUNCTION", "mylib", "FN1")],
    "FROM ORDLIB.ORDDTL": [_row("TABLE", "ORDLIB", "ORDDTL")],
    "FROM ORDLIB.ORDER_LINES": [_row("TABLE", "ORDLIB", "ORDER_LINES")],
    "FROM ORDLIB.ORDER_HEADERS_LONG": [_row("TABLE", "ORDLIB", "ORDER_HEADERS_LONG")],
    "FROM ORDLIB.ORDER_HEADERS": [_row("TABLE", "ORDLIB", "ORDER_HEADERS")],
    "FROM ORDHDR": [_row("TABLE", None, "ORDHDR")],
    "NEXT VALUE FOR ORDLIB.ORDSEQ": [
        _row("SEQUENCE", "ORDLIB", "ORDSEQ"),
        _row("TYPE", "ORDLIB", "MONEY"),
    ],
    # msgw-watch's msgw_jobs: ACTIVE_JOB_INFO joined laterally to JOBLOG_INFO.
    "DETAILED_INFO => 'NONE'": [
        _row("FUNCTION", "QSYS2", "ACTIVE_JOB_INFO"),
        _row("FUNCTION", "QSYS2", "JOBLOG_INFO"),
    ],
    "MESSAGE_QUEUE_INFO": [_row("FUNCTION", "QSYS2", "MESSAGE_QUEUE_INFO")],
    "ACTIVE_JOB_INFO": [_row("FUNCTION", "QSYS2", "ACTIVE_JOB_INFO")],
    "GET_JOB_INFO": [_row("FUNCTION", "QSYS2", "GET_JOB_INFO")],
    "STACK_INFO": [_row("FUNCTION", "QSYS2", "STACK_INFO")],
    "JOBLOG_INFO": [_row("FUNCTION", "QSYS2", "JOBLOG_INFO")],
    "PTF_INFO": [_row("TABLE", "QSYS2", "PTF_INFO")],
    "DELIMIT_NAME": [_row("FUNCTION", "QSYS2", "DELIMIT_NAME")],
    "QCMDEXC": [_row("PROC", "QSYS2", "QCMDEXC", "TARGET PROCEDURE")],
    "SYSDUMMY1": [_row("TABLE", "SYSIBM", "SYSDUMMY1")],
}


class _FakeConnections:
    def __init__(self) -> None:
        self.parsed: list[tuple[str, str]] = []
        # QSYS2.SYSTABLES rows: (schema, SQL name, system schema, system name)
        self.tables: list[tuple[str, str, str, str]] = []
        # QSYS2.SYSSCHEMAS: SQL name → system name
        self.schemas: dict[str, str] = {}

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
        if sql == SYSTEM_SCHEMA_NAME:
            system = self.schemas.get(params[0])
            return [{"SYSTEM_SCHEMA_NAME": system}] if system else []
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


# The order-holds files as ACMEDEV names them: SQL name = system name.
ORDLIB = [("ORDLIB", name, "ORDLIB", name) for name in ("CUSTMAS", "HOLDLOG", "ORDHDR")]


def _target(name: str) -> Any:
    return SimpleNamespace(name=name, user=name.split("@")[0].upper())


BOTH = {
    "inspect": _target("ohinspect@acmedev"),
    "release": _target("ohrelease@acmedev"),
}


def definition(body: dict[str, Any]) -> dict[str, Any]:
    return compile_bundle(Bundle.model_validate(body)).definition


def found(result: CheckResult) -> list[tuple[str, str | None, str, str]]:
    return [(c.level, c.tool, c.slot, c.message) for c in result.checks]


def _add_tool(body: dict[str, Any], name: str, statement: str, slot: str) -> None:
    body["manifest"]["tools"]["ibmi"] = {
        **body["manifest"]["tools"].get("ibmi", {}),
        name: {
            "description": f"The {name} tool.",
            "statement": statement,
            "profile": slot,
        },
    }


def _agent(
    tools: dict[str, str], requires: dict[str, Any] | None = None
) -> dict[str, Any]:
    """A one-slot agent: the implicit ``default`` slot, or ``jobs`` declaring
    ``requires``."""
    body: dict[str, Any] = {
        "manifest": {
            "kind": "Agent",
            "id": "probe",
            "name": "Probe",
            "tools": {
                "ibmi": {
                    name: {"description": f"The {name} tool.", "statement": sql}
                    for name, sql in tools.items()
                }
            },
        }
    }
    if requires is not None:
        body["manifest"]["profiles"] = {"jobs": {"requires": requires}}
    return body


DEFAULT = {"default": _target("adam@acmedev")}
JOBS = {"jobs": _target("mwjobs@acmedev")}


def _req(
    objects: Sequence[tuple[str, str, str]] = (),
    privileges: Sequence[str] = (),
    special: Sequence[str] = (),
    usage: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "objects": [{"object": o, "type": t, "authority": a} for o, t, a in objects],
        "sql_privileges": [{"privilege": "EXECUTE", "on": on} for on in privileges],
        "special_authorities": list(special),
        "function_usage": list(usage),
    }


def _refs(result: CheckResult) -> list[dict[str, Any]]:
    return [r.model_dump() for r in result.references]


def _ref(
    tool: str,
    slot: str,
    obj: str,
    kind: str,
    usage: str,
    requires: dict[str, Any],
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "tool": tool,
        "slot": slot,
        "object": obj,
        "type": kind,
        "usage": usage,
        "requires": requires,
        "note": note,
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


# ---------------------------------------------------------------------------
# Comparison with a slot's requires
# ---------------------------------------------------------------------------


async def test_the_spec_agent_declares_everything_its_tools_use(connections) -> None:
    connections.tables = ORDLIB
    result = await static_checks(definition(load_bundle(ORDER_HOLDS_DIR)), BOTH, [])
    assert result.checks == []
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
    result = await static_checks(definition(body), BOTH, [])
    assert found(result) == [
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
    result = await static_checks(definition(body), BOTH, [])
    assert found(result) == [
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
    result = await static_checks(definition(body), BOTH, [])
    # ACTIVE_JOB_INFO needs nothing with its default DETAILED_INFO: no check,
    # and never the old "declare the special authorities" note.
    assert found(result) == [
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
    ]
    assert not any("calls IBM service" in c.message for c in result.checks)
    # QCMDEXC stays out of the references; the free-form statement is never parsed.
    assert "QSYS2.QCMDEXC" not in {r.object for r in result.references}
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
    result = await static_checks(definition(body), BOTH, [])
    assert [c for c in result.checks if "declared but" in c.message] == []


async def test_parse_failure_is_a_note(connections) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    _add_tool(body, "broken", "SELECT BROKEN FROM", "release")
    result = await static_checks(definition(body), BOTH, [])
    assert found(result) == [
        (
            "note",
            "broken",
            "release",
            "could not parse the statement: SQL0104 Token BROKEN was not valid",
        )
    ]


async def test_an_unreachable_host_is_a_note_that_does_not_say_why(
    connections, monkeypatch, caplog
) -> None:
    """The check runs on a stored connection, whose host name a member may
    point at any address: why the daemon could not be reached (refused, no
    such host, ...) goes to the server log, not to the note."""
    error = "WebSocket connect to 10.9.8.7:8076 failed: [Errno 61] Connect call failed"

    async def unreachable(target: Any, sql: str, params: Any = ()) -> list[dict]:
        raise MapepireConnectionError(error)

    monkeypatch.setattr(connections, "query", unreachable)
    caplog.set_level("INFO", logger=checks_mod.__name__)
    tools = {"headers": "SELECT * FROM ORDLIB.ORDER_HEADERS"}
    result = await static_checks(definition(_agent(tools)), DEFAULT, [])

    [note] = [c.message for c in result.checks if c.tool == "headers"]
    assert note.startswith("could not parse the statement: could not reach the IBM i")
    assert "10.9.8.7" not in note and "Errno" not in note
    assert error in caplog.text


async def test_a_busy_lookup_is_a_note_that_says_try_again(
    connections, monkeypatch
) -> None:
    """Too many host lookups at once (F22): the note says to try again and
    names neither the host nor whose lookup ran."""

    async def busy(target: Any, sql: str, params: Any = ()) -> list[dict]:
        raise MapepireLookupBusy(
            "ibmi2.example was not looked up: another address lookup for the "
            "same person is running; try again"
        )

    monkeypatch.setattr(connections, "query", busy)
    tools = {"headers": "SELECT * FROM ORDLIB.ORDER_HEADERS"}
    result = await static_checks(definition(_agent(tools)), DEFAULT, [])

    [note] = [c.message for c in result.checks if c.tool == "headers"]
    assert note == (
        "could not parse the statement: could not open a job on connection "
        f"{DEFAULT['default'].name}: the server is busy looking up other "
        "addresses; try again in a moment"
    )


async def test_unbound_slots_are_skipped_with_one_note(connections) -> None:
    result = await static_checks(
        definition(load_bundle(ORDER_HOLDS_DIR)),
        {"release": BOTH["release"]},
        ["inspect"],
    )
    assert found(result) == [
        (
            "note",
            None,
            "inspect",
            "profile 'inspect' is not bound: its tools were not checked",
        )
    ]
    assert [target for target, _ in connections.parsed] == ["ohrelease@acmedev"]
    assert list(result.suggested) == ["release"]
    assert {r.slot for r in result.references} == {"release"}


async def test_nothing_bound_needs_no_connection(monkeypatch) -> None:
    def unavailable() -> Any:
        raise AssertionError("no connection is needed")

    monkeypatch.setattr(checks_mod, "get_connections_service", unavailable)
    result = await static_checks(
        definition(load_bundle(ORDER_HOLDS_DIR)), {}, ["inspect", "release"]
    )
    assert [c.slot for c in result.checks] == ["inspect", "release"]
    # A bound slot whose connection could not be resolved is neither checked
    # nor called unbound (apply reports why it was skipped).
    assert await static_checks(
        definition(load_bundle(ORDER_HOLDS_DIR)), {}, []
    ) == CheckResult([], [], {})


async def test_a_table_matches_under_either_of_its_names(connections) -> None:
    """A statement names ORDER_LINES (SQL); requires names ORDDTL (system):
    one file, so neither side is reported."""
    connections.tables = [*ORDLIB, ("ORDLIB", "ORDER_LINES", "ORDLIB", "ORDDTL")]
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["profiles"]["inspect"]["requires"]["objects"].append(
        {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"}
    )
    _add_tool(body, "lines", "SELECT * FROM ORDLIB.ORDER_LINES", "inspect")

    assert (await static_checks(definition(body), BOTH, [])).checks == []

    # Declared by its SQL name, used by its system name: the same.
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["profiles"]["inspect"]["requires"]["objects"].append(
        {"object": "ORDLIB/ORDER_LINES", "type": "*FILE", "authority": "*USE"}
    )
    _add_tool(body, "lines", "SELECT * FROM ORDLIB.ORDDTL", "inspect")

    assert (await static_checks(definition(body), BOTH, [])).checks == []


# ---------------------------------------------------------------------------
# Derived requires: references and suggested_requires
# ---------------------------------------------------------------------------

ORDLIB_LIB = ("ORDLIB", "*LIB", "*EXECUTE")
ORDLIB_OBJ = {"object": "ORDLIB", "type": "*LIB", "authority": "*EXECUTE"}


async def test_the_spec_agent_suggests_what_it_declares(connections) -> None:
    """Contract §4.6: order-holds through a connection that sees ORDLIB."""
    connections.tables = ORDLIB
    result = await static_checks(definition(load_bundle(ORDER_HOLDS_DIR)), BOTH, [])

    custmas = _req([ORDLIB_LIB, ("ORDLIB/CUSTMAS", "*FILE", "*USE")])
    assert {slot: r.model_dump() for slot, r in result.suggested.items()} == {
        "inspect": _req(
            [
                ORDLIB_LIB,
                ("ORDLIB/CUSTMAS", "*FILE", "*USE"),
                ("ORDLIB/HOLDLOG", "*FILE", "*USE"),
                ("ORDLIB/ORDHDR", "*FILE", "*USE"),
            ]
        ),
        "release": _req([ORDLIB_LIB], ["PROCEDURE ORDLIB.RELEASE_HOLD"]),
    }
    release = _req([ORDLIB_LIB], ["PROCEDURE ORDLIB.RELEASE_HOLD"])
    assert _refs(result) == [
        _ref("customer_credit", "inspect", "ORDLIB.CUSTMAS", "TABLE", "read", custmas),
        _ref("list_holds", "inspect", "ORDLIB.CUSTMAS", "TABLE", "read", custmas),
        _ref(
            "list_holds",
            "inspect",
            "ORDLIB.ORDHDR",
            "TABLE",
            "read",
            _req([ORDLIB_LIB, ("ORDLIB/ORDHDR", "*FILE", "*USE")]),
        ),
        _ref(
            "order_history",
            "inspect",
            "ORDLIB.HOLDLOG",
            "TABLE",
            "read",
            _req([ORDLIB_LIB, ("ORDLIB/HOLDLOG", "*FILE", "*USE")]),
        ),
        _ref(
            "release_hold",
            "release",
            "ORDLIB.RELEASE_HOLD",
            "PROCEDURE",
            "execute",
            release,
        ),
    ]


async def test_a_table_under_its_sql_name_suggests_its_system_name(
    connections,
) -> None:
    connections.tables = [("ORDLIB", "ORDER_HEADERS", "ORDLIB", "ORDHDR")]
    result = await static_checks(
        definition(_agent({"headers": "SELECT * FROM ORDLIB.ORDER_HEADERS"})),
        DEFAULT,
        [],
    )
    assert _refs(result) == [
        _ref(
            "headers",
            "default",
            "ORDLIB.ORDER_HEADERS",
            "TABLE",
            "read",
            _req([ORDLIB_LIB, ("ORDLIB/ORDHDR", "*FILE", "*USE")]),
        )
    ]


async def test_a_changed_table_suggests_change_once(connections) -> None:
    """An UPDATE that reads its own target: one reference, a write, *CHANGE;
    *CHANGE wins over another tool's *USE of the same file."""
    connections.tables = [*ORDLIB, ("ORDLIB", "ORDDTL", "ORDLIB", "ORDDTL")]
    body = _agent(
        {
            "hold": "UPDATE ORDLIB.ORDHDR SET STATUS = 'H' WHERE ORDNO IN "
            "(SELECT ORDNO FROM ORDLIB.ORDHDR WHERE ORDNO = :o)",
            "orders": "SELECT * FROM ORDLIB.ORDHDR H",
        }
    )
    result = await static_checks(definition(body), DEFAULT, [])
    hold = [r for r in result.references if r.tool == "hold"]
    assert [(r.object, r.usage) for r in hold] == [
        ("ORDLIB.ORDDTL", "read"),
        ("ORDLIB.ORDHDR", "write"),
    ]
    assert hold[1].requires.model_dump() == _req(
        [ORDLIB_LIB, ("ORDLIB/ORDHDR", "*FILE", "*CHANGE")]
    )
    assert result.suggested["default"].model_dump()["objects"] == [
        {"object": "ORDLIB", "type": "*LIB", "authority": "*EXECUTE"},
        {"object": "ORDLIB/CUSTMAS", "type": "*FILE", "authority": "*USE"},
        {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"},
        {"object": "ORDLIB/ORDHDR", "type": "*FILE", "authority": "*CHANGE"},
    ]


async def test_a_routine_in_a_long_schema_takes_its_system_library(
    connections,
) -> None:
    connections.schemas = {"ORDER_MANAGEMENT": "ORDER00001"}
    result = await static_checks(
        definition(_agent({"release": "CALL ORDER_MANAGEMENT.RELEASE(:o)"})),
        DEFAULT,
        [],
    )
    assert _refs(result) == [
        _ref(
            "release",
            "default",
            "ORDER_MANAGEMENT.RELEASE",
            "PROCEDURE",
            "execute",
            _req(
                [("ORDER00001", "*LIB", "*EXECUTE")],
                ["PROCEDURE ORDER_MANAGEMENT.RELEASE"],
            ),
        )
    ]
    # Not visible to the profile: EXECUTE only, no library to grant.
    connections.schemas = {}
    result = await static_checks(
        definition(_agent({"release": "CALL ORDER_MANAGEMENT.RELEASE(:o)"})),
        DEFAULT,
        [],
    )
    assert result.references[0].requires.model_dump() == _req(
        [], ["PROCEDURE ORDER_MANAGEMENT.RELEASE"]
    )
    assert result.references[0].note == (
        "No plain system name found for library ORDER_MANAGEMENT as ADAM: "
        "*EXECUTE on it is left out. Grant it under its system name "
        "(QSYS2.SYSSCHEMAS)."
    )


async def test_a_folded_long_schema_suggestion_leaves_no_warning(connections) -> None:
    """The suggested system library of a long schema, declared as suggested,
    matches the routine's library."""
    connections.schemas = {"ORDER_MANAGEMENT": "ORDER00001"}
    tools = {"release": "CALL ORDER_MANAGEMENT.RELEASE(:o)"}
    result = await static_checks(definition(_agent(tools)), DEFAULT, [])
    folded = result.suggested["default"].model_dump()
    assert folded == _req(
        [("ORDER00001", "*LIB", "*EXECUTE")], ["PROCEDURE ORDER_MANAGEMENT.RELEASE"]
    )
    result = await static_checks(definition(_agent(tools, folded)), JOBS, [])
    assert result.checks == []


async def test_a_delimited_schema_keeps_its_case(connections) -> None:
    """A lower-case schema has no plain system name: no library entry, a note,
    and the routine named as SQL writes it, never upper-cased."""
    result = await static_checks(
        definition(
            _agent(
                {
                    "release": 'CALL "mylib".RELEASE_HOLD(:o)',
                    "fn": 'VALUES "mylib".FN1(:c)',
                }
            )
        ),
        DEFAULT,
        [],
    )
    note = (
        "No plain system name found for library {} as ADAM: *EXECUTE on it is "
        "left out. Grant it under its system name (QSYS2.SYSSCHEMAS)."
    )
    assert _refs(result) == [
        _ref(
            "fn",
            "default",
            "mylib.FN1",
            "FUNCTION",
            "execute",
            _req([], ['FUNCTION "mylib".FN1']),
            note.format("mylib"),
        ),
        _ref(
            "release",
            "default",
            '"mylib".RELEASE_HOLD',
            "PROCEDURE",
            "execute",
            _req([], ['PROCEDURE "mylib".RELEASE_HOLD']),
            note.format('"mylib"'),
        ),
    ]
    assert result.suggested["default"].model_dump() == _req(
        [], ['FUNCTION "mylib".FN1', 'PROCEDURE "mylib".RELEASE_HOLD']
    )


JOBLOG = "SELECT * FROM TABLE(QSYS2.JOBLOG_INFO('*')) L"


async def test_a_missing_service_authority_is_named(connections) -> None:
    body = _agent({"joblog": JOBLOG}, {"objects": [ORDLIB_OBJ]})
    result = await static_checks(definition(body), JOBS, [])
    assert found(result)[0] == (
        "warning",
        "joblog",
        "jobs",
        "QSYS2.JOBLOG_INFO needs *JOBCTL to read other users' job logs: add it "
        "to profiles.jobs.requires.special_authorities",
    )
    assert result.references[0].requires.special_authorities == ["*JOBCTL"]

    # Declared: the warning goes away.
    body = _agent({"joblog": JOBLOG}, {"special_authorities": ["*JOBCTL"]})
    result = await static_checks(definition(body), JOBS, [])
    assert result.checks == []
    assert result.references[0].note == (
        "Needs *JOBCTL to read other users' job logs. A job whose user has "
        "*ALLOBJ also needs *ALLOBJ or QIBM_ACCESS_ALLOBJ_JOBLOG."
    )


GET_JOB = "SELECT * FROM TABLE(QSYS2.GET_JOB_INFO('123456/QUSER/QZDASOINIT')) J"


async def test_an_accepted_alternative_takes_the_suggestions_place(
    connections,
) -> None:
    body = _agent({"job": GET_JOB}, {"special_authorities": ["*JOBCTL"]})
    result = await static_checks(definition(body), JOBS, [])
    assert result.checks == []
    [reference] = result.references
    assert reference.requires.model_dump() == _req(special=["*JOBCTL"])
    assert reference.note == "Needs *JOBCTL to see other users' jobs."
    assert result.suggested["jobs"].function_usage == []

    body = _agent({"job": GET_JOB}, {"objects": [ORDLIB_OBJ]})
    result = await static_checks(definition(body), JOBS, [])
    assert result.references[0].note == (
        "Needs QIBM_DB_SYSMON (or *JOBCTL, QIBM_DB_SQLADM) to see other users' jobs."
    )
    assert result.references[0].requires.function_usage == ["QIBM_DB_SYSMON"]
    assert (
        "warning",
        "job",
        "jobs",
        "QSYS2.GET_JOB_INFO needs QIBM_DB_SYSMON (or *JOBCTL, QIBM_DB_SQLADM) to "
        "see other users' jobs: add one to profiles.jobs.requires",
    ) in found(result)


STACK = "SELECT * FROM TABLE(QSYS2.STACK_INFO('123456/QUSER/QZDASOINIT')) S"


async def test_an_alternative_another_service_suggests_takes_the_suggestions_place(
    connections,
) -> None:
    """JOBLOG_INFO needs *JOBCTL, which GET_JOB_INFO and STACK_INFO accept: one
    *JOBCTL covers all three, and folding it in leaves no warning."""
    tools = {"joblog": JOBLOG, "job": GET_JOB, "stack": STACK}
    result = await static_checks(definition(_agent(tools)), DEFAULT, [])
    assert result.suggested["default"].model_dump() == _req(special=["*JOBCTL"])
    assert {r.object: r.note for r in result.references if r.tool != "joblog"} == {
        "QSYS2.GET_JOB_INFO": "Needs *JOBCTL to see other users' jobs.",
        "QSYS2.STACK_INFO": "Needs *JOBCTL to read other users' call stacks.",
    }

    result = await static_checks(
        definition(_agent(tools, {"objects": [ORDLIB_OBJ]})), JOBS, []
    )
    assert (
        "warning",
        "job",
        "jobs",
        "QSYS2.GET_JOB_INFO needs *JOBCTL to see other users' jobs: add it to "
        "profiles.jobs.requires.special_authorities",
    ) in found(result)

    folded = {"special_authorities": ["*JOBCTL"]}
    result = await static_checks(definition(_agent(tools, folded)), JOBS, [])
    assert result.checks == []
    assert result.suggested["jobs"].model_dump() == _req(special=["*JOBCTL"])


ACTIVE_JOBS = "SELECT * FROM TABLE(QSYS2.ACTIVE_JOB_INFO()) A"
QSYSOPR = (
    "SELECT * FROM TABLE(QSYS2.MESSAGE_QUEUE_INFO(QUEUE_LIBRARY => 'QSYS', "
    "QUEUE_NAME => 'QSYSOPR'))"
)
QSYSOPR_OBJ = {"object": "QSYS/QSYSOPR", "type": "*MSGQ", "authority": "*USE"}


async def test_declared_keys_omit_a_services_note(connections) -> None:
    """A declared special authority only omits the note; a declared object of
    the named type also joins the reference's requires."""
    tools = {"jobs": ACTIVE_JOBS, "operator": QSYSOPR}
    without = await static_checks(
        definition(_agent(tools, {"objects": [ORDLIB_OBJ]})), JOBS, []
    )
    notes = {r.object: r.note for r in without.references}
    assert notes["QSYS2.ACTIVE_JOB_INFO"].startswith("DETAILED_INFO defaults to")
    assert notes["QSYS2.MESSAGE_QUEUE_INFO"].startswith("Needs *USE on the message")
    assert all(r.requires.model_dump() == _req() for r in without.references)

    declared = {"special_authorities": ["*JOBCTL"], "objects": [QSYSOPR_OBJ]}
    result = await static_checks(definition(_agent(tools, declared)), JOBS, [])
    assert [(r.object, r.note) for r in result.references] == [
        ("QSYS2.ACTIVE_JOB_INFO", None),
        ("QSYS2.MESSAGE_QUEUE_INFO", None),
    ]
    assert result.references[0].requires.model_dump() == _req()
    assert result.references[1].requires.model_dump() == _req(
        [("QSYS/QSYSOPR", "*MSGQ", "*USE")]
    )
    # Declared, not derived: neither is suggested back.
    assert result.suggested["jobs"].model_dump() == _req()


APPMSGQ = (
    "SELECT * FROM TABLE(QSYS2.MESSAGE_QUEUE_INFO(QUEUE_LIBRARY => 'APPLIB', "
    "QUEUE_NAME => 'APPMSGQ'))"
)


async def test_a_declared_queue_a_service_reads_is_referenced(connections) -> None:
    """The queue a parameter names, and its library, as the note asks: the
    reference carries both, neither is unused, and neither is suggested."""
    declared = [("APPLIB", "*LIB", "*EXECUTE"), ("APPLIB/APPMSGQ", "*MSGQ", "*USE")]
    body = _agent({"replies": APPMSGQ}, _req(declared))
    result = await static_checks(definition(body), JOBS, [])
    assert result.checks == []
    assert _refs(result) == [
        _ref(
            "replies",
            "jobs",
            "QSYS2.MESSAGE_QUEUE_INFO",
            "FUNCTION",
            "read",
            _req(declared),
        )
    ]
    assert result.suggested["jobs"].model_dump() == _req()


async def test_ibm_routines_outside_the_map_point_at_the_docs(connections) -> None:
    body = _agent(
        {
            "quote": "VALUES QSYS2.DELIMIT_NAME(:n)",
            "dummy": "SELECT 1 FROM SYSIBM.SYSDUMMY1",
        },
        {"objects": [ORDLIB_OBJ]},
    )
    result = await static_checks(definition(body), JOBS, [])
    assert _refs(result) == [
        _ref(
            "quote",
            "jobs",
            "QSYS2.DELIMIT_NAME",
            "FUNCTION",
            "read",
            _req(),
            "QSYS2.DELIMIT_NAME is not in ixora's IBM service authority map. The "
            "Authorization section of its page under "
            "https://www.ibm.com/docs/en/i/7.5.0?topic=optimization-i-services "
            "says what it needs.",
        )
    ]
    assert [c.level for c in result.checks] == ["warning"]  # ORDLIB unused only


async def test_a_slot_without_requires_gets_one_note(connections) -> None:
    body = _agent(
        {
            "loose": "SELECT * FROM ORDHDR",
            "joblog": JOBLOG,
            "cl": "CALL QSYS2.QCMDEXC(:command)",
            "free_form": ":sql",
            "orders": "SELECT * FROM ORDLIB.ORDDTL",
        }
    )
    result = await static_checks(definition(body), DEFAULT, [])
    assert found(result) == [
        (
            "warning",
            "loose",
            "default",
            "unqualified name ORDHDR: qualify it with its library (the library "
            "list decides what it resolves to)",
        ),
        (
            "note",
            None,
            "default",
            "profile 'default' declares no requires (optional): suggested_requires "
            "lists what its tools use (ixora agents diff -o json)",
        ),
    ]
    assert result.suggested["default"].special_authorities == ["*JOBCTL"]

    # Nothing beyond *PUBLIC: no note at all.
    result = await static_checks(definition(_agent({"jobs": ACTIVE_JOBS})), DEFAULT, [])
    assert result.checks == []
    assert result.suggested == {"default": result.suggested["default"]}
    assert result.suggested["default"].model_dump() == _req()


async def test_toolset_tools_are_checked_on_the_tools_profile_slot(
    connections, monkeypatch
) -> None:
    """A manifest tool of the same name wins over the toolset's."""
    monkeypatch.setattr(tools_mod, "list_toolsets", lambda: ["probe_set"])
    monkeypatch.setattr(
        tools_mod, "get_toolset_raw", lambda name: {"tools": ["joblog", "orders"]}
    )
    specs = {
        "joblog": {"statement": JOBLOG},
        "orders": {"statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"},
    }
    monkeypatch.setattr(
        mapepire_mod, "find_yaml_tool", lambda name, caller: specs.get(name)
    )
    body = _agent({"orders": "SELECT * FROM ORDLIB.ORDDTL"}, {"objects": [ORDLIB_OBJ]})
    body["manifest"]["tools"]["toolsets"] = ["probe_set"]
    result = await static_checks(definition(body), JOBS, [])
    assert sorted(statement for _, statement in connections.parsed) == [
        "SELECT * FROM ORDLIB.ORDDTL",
        JOBLOG,
    ]
    assert [(r.tool, r.object) for r in result.references] == [
        ("joblog", "QSYS2.JOBLOG_INFO"),
        ("orders", "ORDLIB.ORDDTL"),
    ]
    assert (
        "warning",
        "joblog",
        "jobs",
        "QSYS2.JOBLOG_INFO needs *JOBCTL to read other users' job logs: add it "
        "to profiles.jobs.requires.special_authorities",
    ) in found(result)


MSGW_JOBS = """\
SELECT J.JOB_NAME, J.AUTHORIZATION_NAME, J.SUBSYSTEM, J.JOB_TYPE,
       M.MESSAGE_ID, M.MESSAGE_TEXT, M.MESSAGE_TIMESTAMP, M.FROM_PROGRAM
  FROM TABLE(QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'NONE')) J
  LEFT JOIN LATERAL (
       SELECT L.MESSAGE_ID, L.MESSAGE_TEXT, L.MESSAGE_TIMESTAMP, L.FROM_PROGRAM
         FROM TABLE(QSYS2.JOBLOG_INFO(J.JOB_NAME)) L
        WHERE L.MESSAGE_TYPE IN ('SENDER', 'INQUIRY')
        ORDER BY L.ORDINAL_POSITION DESC
        FETCH FIRST 1 ROW ONLY) M ON 1 = 1
 WHERE J.JOB_STATUS = 'MSGW'
 ORDER BY M.MESSAGE_TIMESTAMP
 FETCH FIRST :limit ROWS ONLY
"""


async def test_msgw_watch_as_the_workbench_declares_it(connections) -> None:
    """The ACTIVE_JOB_INFO note is omitted by the declared *JOBCTL, the declared
    QSYSOPR queue joins MESSAGE_QUEUE_INFO's reference but is not suggested (no
    tool derives it), and the QSYS2 grants *PUBLIC already holds are neither
    compared nor suggested."""
    body = _agent(
        {"msgw_jobs": MSGW_JOBS, "qsysopr_pending_replies": QSYSOPR},
        {
            "objects": [
                {"object": "QSYS2", "type": "*LIB", "authority": "*EXECUTE"},
                QSYSOPR_OBJ,
            ],
            "sql_privileges": [
                {"privilege": "EXECUTE", "on": f"FUNCTION QSYS2.{name}"}
                for name in ("ACTIVE_JOB_INFO", "JOBLOG_INFO", "MESSAGE_QUEUE_INFO")
            ],
            "special_authorities": ["*JOBCTL"],
        },
    )
    result = await static_checks(definition(body), JOBS, [])
    assert result.checks == []
    assert {slot: r.model_dump() for slot, r in result.suggested.items()} == {
        "jobs": _req(special=["*JOBCTL"])
    }
    assert _refs(result) == [
        _ref("msgw_jobs", "jobs", "QSYS2.ACTIVE_JOB_INFO", "FUNCTION", "read", _req()),
        _ref(
            "msgw_jobs",
            "jobs",
            "QSYS2.JOBLOG_INFO",
            "FUNCTION",
            "read",
            _req(special=["*JOBCTL"]),
            "Needs *JOBCTL to read other users' job logs. A job whose user has "
            "*ALLOBJ also needs *ALLOBJ or QIBM_ACCESS_ALLOBJ_JOBLOG.",
        ),
        _ref(
            "qsysopr_pending_replies",
            "jobs",
            "QSYS2.MESSAGE_QUEUE_INFO",
            "FUNCTION",
            "read",
            _req([("QSYS/QSYSOPR", "*MSGQ", "*USE")]),
        ),
    ]


async def test_a_missing_object_a_service_needs_is_named(connections) -> None:
    body = _agent({"ptfs": "SELECT * FROM QSYS2.PTF_INFO"}, {"objects": [ORDLIB_OBJ]})
    result = await static_checks(definition(body), JOBS, [])
    assert found(result)[0] == (
        "warning",
        "ptfs",
        "jobs",
        "QSYS2.PTF_INFO needs *USE on QSYS/DSPPTF (*CMD) to run it: add it to "
        "profiles.jobs.requires.objects",
    )
    assert result.references[0].type == "TABLE"
    assert result.references[0].requires.model_dump() == _req(
        [("QSYS/DSPPTF", "*CMD", "*USE")]
    )


SEQUENCE = "VALUES NEXT VALUE FOR ORDLIB.ORDSEQ, CAST(:amount AS ORDLIB.MONEY)"


async def test_other_object_types_are_compared_but_not_derived(connections) -> None:
    body = _agent({"next": SEQUENCE}, {"objects": [ORDLIB_OBJ]})
    result = await static_checks(definition(body), JOBS, [])
    assert result.references == []
    assert result.suggested["jobs"].model_dump() == _req()
    assert found(result) == [
        (
            "warning",
            "next",
            "jobs",
            "ORDLIB/ORDSEQ is not in profiles.jobs.requires.objects",
        ),
        (
            "warning",
            "next",
            "jobs",
            "ORDLIB/MONEY is not in profiles.jobs.requires.objects",
        ),
    ]
    # Without requires: nothing at all.
    result = await static_checks(definition(_agent({"next": SEQUENCE})), DEFAULT, [])
    assert result == CheckResult([], [], {"default": result.suggested["default"]})
    assert result.suggested["default"].model_dump() == _req()


async def test_a_table_the_profile_cannot_see_keeps_its_written_name(
    connections,
) -> None:
    missing = (
        "Not found in QSYS2.SYSTABLES, or not visible to ADAM: check the name, "
        "and ADAM's authority to it."
    )
    result = await static_checks(
        definition(_agent({"lines": "SELECT * FROM ORDLIB.ORDDTL"})), DEFAULT, []
    )
    assert _refs(result) == [
        _ref(
            "lines",
            "default",
            "ORDLIB.ORDDTL",
            "TABLE",
            "read",
            _req([ORDLIB_LIB, ("ORDLIB/ORDDTL", "*FILE", "*USE")]),
            missing,
        )
    ]
    # Not a system name: only its library can be named.
    result = await static_checks(
        definition(_agent({"long": "SELECT * FROM ORDLIB.ORDER_HEADERS_LONG"})),
        DEFAULT,
        [],
    )
    assert result.references[0].requires.model_dump() == _req([ORDLIB_LIB])
    assert result.references[0].note == missing
