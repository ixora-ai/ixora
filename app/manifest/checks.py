"""Static checks: each tool's SQL against its slot's declared ``requires``.

Warn-only, because ``requires`` is guidance. For a bound slot, every tool
statement is parsed by ``QSYS2.PARSE_STATEMENT`` through that slot's
connection (parsing only: the objects need not exist) and the references are
compared with the slot's ``requires``:

- warning: a qualified table, routine, or other object the slot does not
  declare, or whose library it does not declare;
- warning: an unqualified table or routine name (the library list decides it);
- warning: a declared object, library, or routine no tool references.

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
class _Slot:
    """What a slot declares, and what its tools were found to use."""

    objects: set[str]
    libraries: set[str]
    routines: set[str]
    used_objects: set[str] = field(default_factory=set)
    used_libraries: set[str] = field(default_factory=set)
    used_routines: set[str] = field(default_factory=set)
    # Declared-only tools or a failed parse: unused entries cannot be judged.
    complete: bool = True

    @classmethod
    def declared(cls, requires: Mapping[str, Any]) -> _Slot:
        objects: set[str] = set()
        libraries: set[str] = set()
        routines: set[str] = set()
        for obj in requires["objects"]:
            name = obj["object"].upper()
            if obj["type"].upper() == "*LIB":
                libraries.add(name.removeprefix("QSYS/"))
            else:
                objects.add(name)
        for privilege in requires["sql_privileges"]:
            kind, name = _privilege_target(privilege["on"])
            if kind == "TABLE":
                objects.add(name.replace(".", "/"))
            else:
                routines.add(f"{kind} {name}")
        return cls(objects, libraries, routines)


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
        slot.used_libraries.add(schema)
        if schema not in slot.libraries:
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
            slot.used_objects.add(obj)
            if obj not in slot.objects:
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
        *sorted(slot.libraries - slot.used_libraries),
        *sorted(slot.objects - slot.used_objects),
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
    slots = {
        name: _Slot.declared(profile["requires"])
        for name, profile in definition["profiles"].items()
        if name in targets
    }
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
