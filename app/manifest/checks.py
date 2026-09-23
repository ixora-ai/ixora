"""Static checks: each tool's SQL against its slot's declared ``requires``.

Warn-only, because ``requires`` is guidance. For a bound slot, every tool
statement is parsed by ``QSYS2.PARSE_STATEMENT`` through that slot's
connection (parsing only: the objects need not exist) and the references are
compared with the slot's ``requires``:

- warning: a qualified table, routine, or other object the slot does not
  declare, or whose library it does not declare;
- warning: an unqualified table or routine name (the library list decides it);
- warning: a declared object, library, or routine no tool references.

A table is the same object under its SQL name and its system name: both
sides are looked up in ``QSYS2.SYSTABLES`` through the slot's connection and
compared by system name, so ``ORDLIB/ORDER_HEADERS`` in ``requires`` matches
``ORDLIB.ORDHDR`` in a statement when they name one file.

IBM-supplied schemas are not compared, in either direction: a declared
``QSYS2/SYS_STATUS`` is never reported unused. A call to an IBM service, CL
through ``QCMDEXC``, and a free-form statement (the whole statement is a
parameter) are "declared only": the slot's ``requires`` is taken as stated,
reported as a note. An unbound slot is skipped with one note.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.manifest.schema import CheckLevel, StaticCheck
from connections.service import ConnectionTarget, get_connections_service
from runtime.authority import table_names

PARSE_STATEMENT = (
    "SELECT NAME_TYPE, SCHEMA, NAME FROM TABLE(QSYS2.PARSE_STATEMENT("
    "SQL_STATEMENT => ?, NAMING => '*SQL', DECIMAL_POINT => '*PERIOD', "
    "SQL_STRING_DELIMITER => '*APOSTSQL')) P WHERE NAME_TYPE <> 'COLUMN'"
)
IBM_SCHEMAS = frozenset(
    {"QSYS", "QSYS2", "SYSIBM", "SYSIBMADM", "SYSPROC", "SYSTOOLS", "SYSFUN"}
)
# A string literal (kept as is) or a ``:name`` parameter (becomes ``?``).
_LITERAL_OR_PARAM = re.compile(r"'(?:[^']|'')*'|(?<![:\w]):[A-Za-z_]\w*")
_ROUTINE_KINDS = {"PROC": "PROCEDURE", "FUNCTION": "FUNCTION"}


def to_markers(statement: str) -> str:
    """``statement`` with ``:name`` parameters as ``?`` and no trailing ``;``."""
    sql = _LITERAL_OR_PARAM.sub(
        lambda m: m.group() if m.group().startswith("'") else "?", statement
    )
    return sql.strip().rstrip(";").rstrip()


def _privilege_target(on: str) -> tuple[str, str]:
    """``("PROCEDURE"|"FUNCTION"|"TABLE", "LIB.NAME")`` for a privilege's ``on``."""
    words = on.upper().split()
    name = words[-1].replace("/", ".")
    kind = next((k for k in ("PROCEDURE", "FUNCTION") if k in words[:-1]), "TABLE")
    return kind, name


@dataclass
class _Names:
    """A slot connection's view of table names: either form → system form."""

    objects: dict[str, str] = field(default_factory=dict)
    libraries: dict[str, str] = field(default_factory=dict)

    def object(self, name: str) -> str:
        return self.objects.get(name, name)

    def library(self, name: str) -> str:
        return self.libraries.get(name, name)


@dataclass
class _Slot:
    """What a slot declares (system form → as declared), and what its tools
    were found to use (system form)."""

    objects: dict[str, str]
    libraries: dict[str, str]
    routines: set[str]
    names: _Names
    used_objects: set[str] = field(default_factory=set)
    used_libraries: set[str] = field(default_factory=set)
    used_routines: set[str] = field(default_factory=set)
    # Declared-only tools or a failed parse: unused entries cannot be judged.
    complete: bool = True

    @classmethod
    def declared(cls, requires: Mapping[str, Any], names: _Names) -> _Slot:
        objects: dict[str, str] = {}
        libraries: dict[str, str] = {}
        routines: set[str] = set()
        for name in _declared_objects(requires):
            objects[names.object(name)] = name
        for obj in requires["objects"]:
            if obj["type"].upper() == "*LIB":
                library = obj["object"].upper().removeprefix("QSYS/")
                libraries[names.library(library)] = library
        for privilege in requires["sql_privileges"]:
            kind, name = _privilege_target(privilege["on"])
            if kind != "TABLE":
                routines.add(f"{kind} {name}")
        return cls(objects, libraries, routines, names)


def _declared_objects(requires: Mapping[str, Any]) -> list[str]:
    """``LIB/NAME`` of each declared object and table privilege."""
    objects = [
        obj["object"].upper()
        for obj in requires["objects"]
        if obj["type"].upper() != "*LIB"
    ]
    for privilege in requires["sql_privileges"]:
        kind, name = _privilege_target(privilege["on"])
        if kind == "TABLE":
            objects.append(name.replace(".", "/"))
    return objects


def _tables_used(rows: list[dict[str, Any]]) -> list[str]:
    """``LIB/NAME`` of the qualified tables a parsed statement uses."""
    return [
        f"{row['SCHEMA']}/{row['NAME']}"
        for row in rows
        if row["SCHEMA"] is not None and row["NAME_TYPE"] not in _ROUTINE_KINDS
    ]


async def _names(target: ConnectionTarget, objects: set[str]) -> _Names:
    """Both names of each non-IBM ``LIB/NAME`` in ``objects`` the connection
    can see."""
    qualified = sorted(
        (library, name)
        for library, _, name in (obj.partition("/") for obj in objects)
        if name and library not in IBM_SCHEMAS
    )
    found = await asyncio.gather(
        *(table_names(target, library, name) for library, name in qualified)
    )
    names = _Names()
    for table in found:
        if table is None:
            continue
        system = f"{table.system_schema}/{table.system_name}"
        names.objects[f"{table.schema}/{table.name}"] = system
        names.objects[system] = system
        names.libraries[table.schema] = table.system_schema
        names.libraries[table.system_schema] = table.system_schema
    return names


class _Report:
    def __init__(self) -> None:
        self.checks: list[StaticCheck] = []

    def add(self, level: CheckLevel, slot: str, tool: str | None, message: str) -> None:
        check = StaticCheck(tool=tool, slot=slot, level=level, message=message)
        if check not in self.checks:
            self.checks.append(check)


def _compare(
    report: _Report, slot_name: str, slot: _Slot, tool: str, rows: list[dict[str, Any]]
) -> None:
    for row in rows:
        kind, schema, name = row["NAME_TYPE"], row["SCHEMA"], row["NAME"]
        if schema is None:
            # Unqualified functions are built-ins (DAYS, UPPER) found on the SQL path.
            if kind != "FUNCTION":
                report.add(
                    "warning",
                    slot_name,
                    tool,
                    f"unqualified name {name}: qualify it with its library "
                    "(the library list decides what it resolves to)",
                )
            continue
        if schema in IBM_SCHEMAS:
            if name == "QCMDEXC":
                slot.complete = False
                report.add(
                    "note",
                    slot_name,
                    tool,
                    "runs CL through QCMDEXC: declared only, requires taken as stated",
                )
            elif kind in _ROUTINE_KINDS:
                report.add(
                    "note",
                    slot_name,
                    tool,
                    f"calls IBM service {schema}.{name}: declare the special "
                    "authorities or function usage it needs",
                )
            continue
        slot.used_libraries.add(slot.names.library(schema))
        if slot.names.library(schema) not in slot.libraries:
            report.add(
                "warning",
                slot_name,
                tool,
                f"library {schema} (*LIB) is not in profiles.{slot_name}.requires.objects",
            )
        if kind in _ROUTINE_KINDS:
            routine = f"{_ROUTINE_KINDS[kind]} {schema}.{name}"
            slot.used_routines.add(routine)
            if routine not in slot.routines:
                report.add(
                    "warning",
                    slot_name,
                    tool,
                    f"EXECUTE ON {routine} is not in "
                    f"profiles.{slot_name}.requires.sql_privileges",
                )
        else:
            obj = f"{schema}/{name}"
            slot.used_objects.add(slot.names.object(obj))
            if slot.names.object(obj) not in slot.objects:
                report.add(
                    "warning",
                    slot_name,
                    tool,
                    f"{obj} is not in profiles.{slot_name}.requires.objects",
                )


def _library(entry: str) -> str:
    """The library of a declared ``LIB``, ``LIB/OBJ``, or ``KIND LIB.NAME``."""
    return entry.split()[-1].replace(".", "/").split("/")[0]


def _unused(report: _Report, slot_name: str, slot: _Slot) -> None:
    unused = [
        *sorted(v for k, v in slot.libraries.items() if k not in slot.used_libraries),
        *sorted(v for k, v in slot.objects.items() if k not in slot.used_objects),
        *sorted(slot.routines - slot.used_routines),
    ]
    for entry in (e for e in unused if _library(e) not in IBM_SCHEMAS):
        report.add(
            "warning",
            slot_name,
            None,
            f"{entry} is declared but no tool references it",
        )


async def static_checks(
    definition: Mapping[str, Any],
    targets: Mapping[str, ConnectionTarget],
    unbound: Collection[str],
) -> list[StaticCheck]:
    """Check the manifest tools of every slot in ``targets``; note each slot in
    ``unbound`` that has tools."""
    report = _Report()
    tools: dict[str, dict[str, Any]] = definition["tools"]["ibmi"]
    profiles: dict[str, dict[str, Any]] = definition["profiles"]
    for slot_name in sorted(
        {tool["profile"] for tool in tools.values()} & set(unbound)
    ):
        report.add(
            "note",
            slot_name,
            None,
            f"profile '{slot_name}' is not bound: its tools were not checked",
        )

    statements = {
        name: to_markers(str(tool["statement"]))
        for name, tool in sorted(tools.items())
        if tool["profile"] in targets
    }
    free_form = {name for name, sql in statements.items() if sql == "?"}
    parsed = [name for name in statements if name not in free_form]
    results: list[Any] = []
    if parsed:
        service = get_connections_service()
        # A check is advice: any failure becomes a note, never a failed apply.
        results = await asyncio.gather(
            *(
                service.query(
                    targets[tools[name]["profile"]], PARSE_STATEMENT, [statements[name]]
                )
                for name in parsed
            ),
            return_exceptions=True,
        )
    # Every table each checked slot declares or uses, under both its names.
    checked = [name for name in profiles if name in targets]
    tables = {
        name: set(_declared_objects(profiles[name]["requires"])) for name in checked
    }
    for name, result in zip(parsed, results, strict=True):
        if not isinstance(result, BaseException):
            tables[tools[name]["profile"]].update(_tables_used(result))
    views = await asyncio.gather(
        *(_names(targets[name], tables[name]) for name in checked)
    )
    slots = {
        name: _Slot.declared(profiles[name]["requires"], view)
        for name, view in zip(checked, views, strict=True)
    }
    for name in sorted(free_form):
        slot_name = tools[name]["profile"]
        slots[slot_name].complete = False
        report.add(
            "note",
            slot_name,
            name,
            "free-form statement: declared only, requires taken as stated",
        )
    for name, result in zip(parsed, results, strict=True):
        slot_name = tools[name]["profile"]
        if isinstance(result, BaseException):
            slots[slot_name].complete = False
            report.add(
                "note", slot_name, name, f"could not parse the statement: {result}"
            )
        else:
            _compare(report, slot_name, slots[slot_name], name, result)
    for slot_name, slot in sorted(slots.items()):
        if slot.complete and any(t["profile"] == slot_name for t in tools.values()):
            _unused(report, slot_name, slot)
    return report.checks
