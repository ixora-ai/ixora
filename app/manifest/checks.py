"""Static checks: each tool's SQL, the authority it needs, and its slot's ``requires``.

Warn-only, because ``requires`` is optional guidance. For a slot whose
connection is known, every tool statement is parsed by ``QSYS2.PARSE_STATEMENT``
through that connection (parsing only: the objects need not exist). A slot's
tools are its manifest tools and, on the ``tools.profile`` slot, the tools of
the agent's toolsets.

Each object a statement names becomes a :class:`Reference` carrying what the
slot needs for it, and ``suggested`` merges them per slot, in CL system names:

- a table or view: ``*USE`` on the file (``*CHANGE`` when the statement
  changes it) and ``*EXECUTE`` on its library;
- a user routine: ``EXECUTE`` on it and ``*EXECUTE`` on its library;
- an IBM service: what :mod:`app.manifest.ibm_services` says, an alternative
  it accepts when the slot declares one or another of its services suggests
  one; a routine outside that map gets a note pointing at its documentation.

A declared object a service's note names (the queue a parameter names) joins
that service's reference with its declared library, but not ``suggested``:
no statement derives it.

Nothing ``*PUBLIC`` gives on a default IBM i is suggested: a private grant
replaces ``*PUBLIC`` for that profile.

When the slot declares ``requires``, the statements are compared with it:

- warning: a qualified table, routine, or other object the slot does not
  declare, or whose library it does not declare;
- warning: an IBM service authority the slot neither declares nor satisfies
  with an alternative IBM accepts;
- warning: a declared object, library, or routine no tool references;
- note: CL through ``QCMDEXC`` and a free-form statement (the whole statement
  is a parameter) are "declared only": ``requires`` is taken as stated.

A slot that declares no ``requires`` gets one note pointing at the suggestion
instead. Every slot gets a warning for an unqualified table or routine name
(the library list decides it) and a note for a statement that did not parse;
an unbound slot is skipped with one note.

A table is the same object under its SQL name and its system name: both are
looked up in ``QSYS2.SYSTABLES`` through the slot's connection, so
``ORDLIB/ORDER_HEADERS`` in ``requires`` matches ``ORDLIB.ORDHDR`` in a
statement when they name one file. IBM-supplied schemas are not compared, in
either direction: a declared ``QSYS2/SYS_STATUS`` is never reported unused.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, TypeVar

from app.manifest.ibm_services import SERVICES_DOC, ServiceAuthority, service_authority
from app.manifest.schema import (
    CheckLevel,
    Reference,
    ReferenceType,
    ReferenceUsage,
    Requires,
    StaticCheck,
)
from connections.service import (
    CHECK_RESULT_BYTES,
    ConnectionTarget,
    get_connections_service,
)
from connections.signon import SPECIAL_AUTHORITIES
from mapepire import (
    LOOKUP_BUSY,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireConnectionError,
    MapepireLookupBusy,
    MapepireResultTooLarge,
)
from runtime.authority import MAX_CHECKED, table_names

logger = logging.getLogger(__name__)

PARSE_STATEMENT = (
    "SELECT NAME_TYPE, SCHEMA, NAME, USAGE_TYPE FROM TABLE(QSYS2.PARSE_STATEMENT("
    "SQL_STATEMENT => ?, NAMING => '*SQL', DECIMAL_POINT => '*PERIOD', "
    "SQL_STRING_DELIMITER => '*APOSTSQL')) P WHERE NAME_TYPE <> 'COLUMN'"
)
# The system (10-character) name of a schema whose SQL name is longer.
SYSTEM_SCHEMA_NAME = (
    "SELECT SYSTEM_SCHEMA_NAME FROM QSYS2.SYSSCHEMAS WHERE SCHEMA_NAME = ?"
)
IBM_SCHEMAS = frozenset(
    {"QSYS", "QSYS2", "SYSIBM", "SYSIBMADM", "SYSPROC", "SYSTOOLS", "SYSFUN"}
)
# A string literal (kept as is) or a ``:name`` parameter (becomes ``?``).
_LITERAL_OR_PARAM = re.compile(r"'(?:[^']|'')*'|(?<![:\w]):[A-Za-z_]\w*")
_ROUTINE_KINDS: dict[str, ReferenceType] = {
    "PROC": "PROCEDURE",
    "FUNCTION": "FUNCTION",
}
_TABLE_KINDS = frozenset({"TABLE", "ALIAS"})
_SYSTEM_NAME = re.compile(r"[A-Z$#@][A-Z0-9$#@_]{0,9}")
_ORDINARY = re.compile(r"[A-Z$#@][A-Z0-9$#@_]*")

# One requirement: ("objects", (LIB/OBJ, *TYPE, authority)),
# ("sql_privileges", (privilege, on)), or ("special_authorities" |
# "function_usage", (name,)).
_Item = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class CheckResult:
    checks: list[StaticCheck]
    references: list[Reference]
    # What each checked slot's tools use, in ``requires`` form.
    suggested: dict[str, Requires]


def to_markers(statement: str) -> str:
    """``statement`` with ``:name`` parameters as ``?`` and no trailing ``;``."""
    sql = _LITERAL_OR_PARAM.sub(
        lambda m: m.group() if m.group().startswith("'") else "?", statement
    )
    return sql.strip().rstrip(";").rstrip()


def declares(requires: Mapping[str, Any]) -> bool:
    """Whether a compiled slot's ``requires`` declares anything: its four
    lists are always present."""
    return any(requires.values())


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
    items: list[_Item]
    # What the IBM services its tools call suggest, and what its references derive.
    offered: list[_Item] = field(default_factory=list)
    derived: list[_Item] = field(default_factory=list)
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
        return cls(objects, libraries, routines, names, _items(requires))


def _items(requires: Mapping[str, Any]) -> list[_Item]:
    """A slot's declared ``requires`` as items, upper case."""
    items: list[_Item] = [
        (
            "objects",
            (o["object"].upper(), o["type"].upper(), str(o["authority"]).upper()),
        )
        for o in requires["objects"]
    ]
    items += [
        ("sql_privileges", (p["privilege"].upper(), " ".join(p["on"].upper().split())))
        for p in requires["sql_privileges"]
    ]
    items += [("special_authorities", (s,)) for s in requires["special_authorities"]]
    items += [("function_usage", (f.upper(),)) for f in requires["function_usage"]]
    return items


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


# A diff's check queries run at most CHECKS_AT_ONCE at a time, whatever the
# number of tools and slots, and each is reduced to what the checks keep (a
# failure to its note) before the next starts. Each takes at most
# connections.service.CHECK_RESULT_BYTES once parsed. Statements are parsed
# CHECKS_AT_ONCE at a time in tool-name order, and none starts later than
# CHECK_WAIT_SECONDS after the first; the table and schema lookups wait for a
# turn at most CHECK_WAIT_SECONDS. So a daemon that answers slowly holds each
# phase of a diff that long plus one statement, as the pool's acquire timeout
# did before the limit.
CHECKS_AT_ONCE = 8
CHECK_WAIT_SECONDS = 30.0
# A diff checks at most runtime.authority.MAX_CHECKED declared requirements,
# tools and objects together: first each checked profile's declared
# requirements, in profile and list order (each a table-name lookup or an entry
# to compare); then the free-form tools, in tool-name order (each a note); then
# the other tools, in tool-name order, each costing the objects its statement
# names (PARSE_STATEMENT rows, each use of a function one: a row, its table
# names and a Reference), and at least one (its query, and a note if it fails).
# Past it, the rest are not checked, with one note per profile.
_REQUIREMENT_KINDS = (
    "objects",
    "sql_privileges",
    "special_authorities",
    "function_usage",
)
# A table-name lookup or a tool that waited past CHECK_WAIT_SECONDS for its turn.
_WAITED: Any = object()
# A tool past MAX_CHECKED.
_PAST_CAP: Any = object()
# The PARSE_STATEMENT result columns the checks read, at their lengths: the
# result rows (ROW_TYPE 'R') of QSYS2.PARSE_STATEMENT in QSYS2.SYSPARMS, read
# on an IBM i. A row with a longer value is not the IBM i's.
_PARSED_COLUMNS = {"NAME_TYPE": 30, "SCHEMA": 128, "NAME": 128, "USAGE_TYPE": 17}
_T = TypeVar("_T")


async def _limited(
    limit: asyncio.Semaphore,
    timed_out: _T,
    check: Callable[..., Awaitable[_T]],
    *args: Any,
) -> _T:
    """``check(*args)`` in its turn, or ``timed_out`` when no turn comes within
    :data:`CHECK_WAIT_SECONDS`."""
    try:
        async with asyncio.timeout(CHECK_WAIT_SECONDS):
            await limit.acquire()
    except TimeoutError:
        return timed_out
    try:
        return await check(*args)
    finally:
        limit.release()


async def _names(
    target: ConnectionTarget,
    objects: set[str],
    limit: asyncio.Semaphore,
    deadline: float,
) -> tuple[_Names, bool]:
    """Both names of each non-IBM ``LIB/NAME`` in ``objects`` the connection
    can see, looked up CHECKS_AT_ONCE at a time, and whether some were not
    looked up: their turn did not come before ``deadline``."""
    qualified = sorted(
        (library, name)
        for library, _, name in (obj.partition("/") for obj in objects)
        if name and library not in IBM_SCHEMAS
    )
    found: list[Any] = []
    for at in range(0, len(qualified), CHECKS_AT_ONCE):
        if time.monotonic() >= deadline:
            return _named(found), True
        found += await asyncio.gather(
            *(
                _limited(limit, _WAITED, table_names, target, library, name)
                for library, name in qualified[at : at + CHECKS_AT_ONCE]
            )
        )
    return _named(found), any(table is _WAITED for table in found)


def _named(found: list[Any]) -> _Names:
    names = _Names()
    for table in found:
        if table is None or table is _WAITED:
            continue
        system = f"{table.system_schema}/{table.system_name}"
        names.objects[f"{table.schema}/{table.name}"] = system
        names.objects[system] = system
        names.libraries[table.schema] = table.system_schema
        names.libraries[table.system_schema] = table.system_schema
    return names


async def _system_schema(target: ConnectionTarget, schema: str) -> str | None:
    """The system name of a schema longer than 10 characters, else ``None``."""
    try:
        rows = await get_connections_service().query(
            target, SYSTEM_SCHEMA_NAME, [schema]
        )
    except Exception:  # warn-only: the reference goes without its library
        return None
    name = str(rows[0].get("SYSTEM_SCHEMA_NAME") or "").strip() if rows else ""
    return name if _SYSTEM_NAME.fullmatch(name) else None


# The most of a daemon's own text a note keeps: each note is in the response,
# and the member's daemon writes the text (up to 8 KiB, which JSON can make six
# times as long).
_NOTE_TEXT = 512


def _shown(text: str) -> str:
    """``text`` as a note keeps it: control characters escaped, and cut to
    _NOTE_TEXT characters."""
    escaped = "".join(
        ch if ch.isprintable() else repr(ch)[1:-1] for ch in text[:_NOTE_TEXT]
    )
    cut = len(text) > _NOTE_TEXT or len(escaped) > _NOTE_TEXT
    return escaped[:_NOTE_TEXT] + ("..." if cut else "")


def _failure(target: ConnectionTarget, exc: BaseException) -> str:
    """Why a check could not run, as its note says it. A transport failure
    says only that: the owner may point the connection's host name at any
    address, and the reason (refused, no such host, ...) would map the API's
    network. The server log has it. Too many host lookups at once says only
    to try again: it would name the owner's host and lookups."""
    if isinstance(exc, MapepireLookupBusy):
        return f"could not open a job on connection {target.name}: {LOOKUP_BUSY}"
    if isinstance(exc, MapepireConnectionError) and not isinstance(
        exc, (MapepireAuthError, MapepireCertificateError)
    ):
        logger.warning(
            "manifest check could not reach the IBM i of %s: %.300r",
            target.name,
            str(exc),
        )
        return (
            f"could not reach the IBM i of connection {target.name} at its "
            "stored address (the server log has the reason)"
        )
    return _shown(str(exc))


class _Report:
    def __init__(self) -> None:
        self.checks: list[StaticCheck] = []
        self._added: set[tuple[CheckLevel, str, str | None, str]] = set()

    def add(self, level: CheckLevel, slot: str, tool: str | None, message: str) -> None:
        if (level, slot, tool, message) not in self._added:
            self._added.add((level, slot, tool, message))
            self.checks.append(
                StaticCheck(tool=tool, slot=slot, level=level, message=message)
            )


def _compare(
    report: _Report,
    slot_name: str,
    slot: _Slot,
    tool: str,
    rows: list[dict[str, Any]],
    libraries: Mapping[str, str | None],
) -> None:
    """Compare a statement's objects with what its slot declares; a long
    schema's library by its system name from ``libraries``."""
    for row in rows:
        kind, schema, name = row["NAME_TYPE"], row["SCHEMA"], row["NAME"]
        if schema is None:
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
            continue
        library = libraries.get(schema) or slot.names.library(schema)
        slot.used_libraries.add(library)
        if library not in slot.libraries:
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


# ---------------------------------------------------------------------------
# What each reference needs
# ---------------------------------------------------------------------------


def _text(item: _Item) -> str:
    kind, values = item
    if kind == "objects":
        obj, object_type, authority = values
        return f"{authority} on {obj} ({object_type})"
    return values[-1]


def _suggestion(entry: ServiceAuthority) -> _Item | None:
    """A map entry's one suggested item, if it has one."""
    for special in entry.special_authorities:
        return "special_authorities", (special,)
    for function_id in entry.function_usage:
        return "function_usage", (function_id,)
    for obj in entry.objects:
        return "objects", obj
    return None


def _holds(item: _Item, declared: list[_Item]) -> bool:
    """Whether the slot declares ``item`` (an object at any authority)."""
    if item[0] == "objects":
        return any(d[0] == "objects" and d[1][:2] == item[1][:2] for d in declared)
    return item in declared


def _matching(key: str, declared: list[_Item]) -> list[_Item]:
    """The declared items a map key names: a special authority, a ``QIBM_``
    function usage id, an object ``LIB/OBJ``, or an object type ``*TYPE``."""
    if key in SPECIAL_AUTHORITIES:
        return [i for i in declared if i == ("special_authorities", (key,))]
    if key.startswith("QIBM_"):
        return [i for i in declared if i == ("function_usage", (key,))]
    position = 0 if "/" in key else 1
    return [i for i in declared if i[0] == "objects" and i[1][position] == key]


@dataclass(frozen=True)
class _Need:
    items: list[_Item]
    note: str | None = None
    # The service authority the slot lacks, when it declares requires.
    warning: str | None = None
    # Declared entries the reference carries that no statement derives.
    declared: list[_Item] = field(default_factory=list)


def _alternative(accepts: Iterable[str], items: list[_Item]) -> list[_Item]:
    """The items of ``items`` that the first alternative in ``accepts`` it
    holds names."""
    return next((m for key in accepts if (m := _matching(key, items))), [])


def _service_need(
    service: str,
    entry: ServiceAuthority,
    slot_name: str,
    declared: list[_Item],
    offered: list[_Item],
) -> _Need:
    """What a call to an IBM service in the map needs, given what the slot
    declares and what its services suggest (``offered``): an accepted
    alternative the slot declares, else one another service suggests, takes
    the suggestion's place. A declared ``note_omitted_by`` key omits the note;
    a declared object it names joins the reference with its declared library."""
    items: list[_Item] = []
    parts: list[str] = []
    warning = None
    suggestion = _suggestion(entry)
    if suggestion is not None:
        held = _holds(suggestion, declared)
        alternative = [] if held else _alternative(entry.accepts, declared)
        chosen = alternative or ([] if held else _alternative(entry.accepts, offered))
        placed = chosen or [suggestion]
        items += placed
        needs = " and ".join(_text(item) for item in placed)
        if entry.accepts and not chosen:
            needs += f" (or {', '.join(entry.accepts)})"
        parts.append(f"Needs {needs} to {entry.why}.")
        if not held and not alternative:
            where = (
                f"add one to profiles.{slot_name}.requires"
                if entry.accepts and not chosen
                else f"add it to profiles.{slot_name}.requires.{placed[0][0]}"
            )
            warning = f"{service} needs {needs} to {entry.why}: {where}"
    matched = [
        item for key in entry.note_omitted_by for item in _matching(key, declared)
    ]
    joined = [item for item in matched if item[0] == "objects"]
    libraries = {item[1][0].partition("/")[0] for item in joined}
    joined += [
        item
        for item in declared
        if item[0] == "objects"
        and item[1][1] == "*LIB"
        and item[1][0].removeprefix("QSYS/") in libraries
    ]
    if entry.note and not matched:
        parts.append(entry.note)
    return _Need(items, " ".join(parts) or None, warning, joined)


def _table_need(schema: str, name: str, write: bool, names: _Names, user: str) -> _Need:
    """``*USE`` (``*CHANGE``) on the file and ``*EXECUTE`` on its library,
    under its system names."""
    authority = "*CHANGE" if write else "*USE"
    system = names.objects.get(f"{schema}/{name}")
    if system is not None:
        library = system.partition("/")[0]
        return _Need(
            [
                ("objects", (library, "*LIB", "*EXECUTE")),
                ("objects", (system, "*FILE", authority)),
            ]
        )
    # A least-privilege profile sees only what it is authorized to.
    items: list[_Item] = []
    if _SYSTEM_NAME.fullmatch(schema):
        items.append(("objects", (schema, "*LIB", "*EXECUTE")))
        if _SYSTEM_NAME.fullmatch(name):
            items.append(("objects", (f"{schema}/{name}", "*FILE", authority)))
    return _Need(
        items,
        f"Not found in QSYS2.SYSTABLES, or not visible to {user}: check the "
        f"name, and {user}'s authority to it.",
    )


def _requires(items: Iterable[_Item]) -> Requires:
    """Items as ``requires``: duplicates removed, ``*CHANGE`` over ``*USE``,
    libraries first, then by name."""
    objects: dict[tuple[str, str], str] = {}
    privileges: set[tuple[str, ...]] = set()
    names: dict[str, set[str]] = {"special_authorities": set(), "function_usage": set()}
    for kind, values in items:
        if kind == "objects":
            key = (values[0], values[1])
            if key not in objects or values[2] == "*CHANGE":
                objects[key] = values[2]
        elif kind == "sql_privileges":
            privileges.add(values)
        else:
            names[kind].add(values[0])
    return Requires.model_validate(
        {
            "objects": [
                {"object": obj, "type": object_type, "authority": authority}
                for (obj, object_type), authority in sorted(
                    objects.items(), key=lambda o: (o[0][1] != "*LIB", o[0][0])
                )
            ],
            "sql_privileges": [
                {"privilege": privilege, "on": on}
                for privilege, on in sorted(privileges, key=lambda p: p[1])
            ],
            "special_authorities": sorted(names["special_authorities"]),
            "function_usage": sorted(names["function_usage"]),
        }
    )


def _sql_name(name: str) -> str:
    """``name`` as SQL writes it: PARSE_STATEMENT returns a function's
    delimited lower-case schema without its quotes, which it gets back."""
    if name.startswith('"') or _ORDINARY.fullmatch(name):
        return name
    return '"' + name.replace('"', '""') + '"'


@dataclass(frozen=True)
class _Ref:
    type: ReferenceType
    usage: ReferenceUsage
    need: _Need


def _reference(
    row: Mapping[str, Any],
    slot_name: str,
    slot: _Slot,
    user: str,
    libraries: Mapping[str, str | None],
) -> _Ref | None:
    """What one parsed object needs; ``None`` for what no grant is derived for:
    CL through QCMDEXC, other object types, and IBM tables outside the map."""
    kind, schema, name = row["NAME_TYPE"], row["SCHEMA"], row["NAME"]
    obj = f"{schema}.{name}"
    routine = _ROUTINE_KINDS.get(kind)
    usage: ReferenceUsage = "execute" if kind == "PROC" else "read"
    if schema in IBM_SCHEMAS:
        if name == "QCMDEXC" or (routine is None and kind not in _TABLE_KINDS):
            return None
        entry = service_authority(schema, name)
        if entry is not None:
            need = _service_need(obj, entry, slot_name, slot.items, slot.offered)
            return _Ref(routine or "TABLE", usage, need)
        if routine is None:
            return None
        note = (
            f"{obj} is not in ixora's IBM service authority map. The Authorization "
            f"section of its page under {SERVICES_DOC} says what it needs."
        )
        return _Ref(routine, usage, _Need([], note))
    if kind in _TABLE_KINDS:
        write = row["USAGE_TYPE"] == "TARGET TABLE"
        need = _table_need(schema, name, write, slot.names, user)
        return _Ref("TABLE", "write" if write else "read", need)
    if routine is None:
        return None
    on = f"{routine} {_sql_name(schema)}.{_sql_name(name)}"
    items: list[_Item] = [("sql_privileges", ("EXECUTE", on))]
    library = schema if _SYSTEM_NAME.fullmatch(schema) else libraries.get(schema)
    if library is None:
        note = (
            f"No plain system name found for library {schema} as {user}: "
            "*EXECUTE on it is left out. Grant it under its system name "
            "(QSYS2.SYSSCHEMAS)."
        )
        return _Ref(routine, "execute", _Need(items, note))
    items.insert(0, ("objects", (library, "*LIB", "*EXECUTE")))
    return _Ref(routine, "execute", _Need(items))


def _derive(
    report: _Report | None,
    slot_name: str,
    slot: _Slot,
    tool: str,
    rows: list[dict[str, Any]],
    user: str,
    libraries: Mapping[str, str | None],
) -> list[Reference]:
    """One reference per object the statement names; a service warning to
    ``report`` (a slot that declares ``requires``). What the references derive
    joins ``slot.derived``, and every object they carry is used."""
    found: dict[str, _Ref] = {}
    for row in rows:
        if row["SCHEMA"] is None:
            continue
        ref = _reference(row, slot_name, slot, user, libraries)
        obj = f"{row['SCHEMA']}.{row['NAME']}"
        # Named twice (an UPDATE reading its own target): the write wins.
        if ref is not None and (obj not in found or ref.usage == "write"):
            found[obj] = ref
    references = []
    for obj, ref in found.items():
        if report is not None and ref.need.warning is not None:
            report.add("warning", slot_name, tool, ref.need.warning)
        slot.derived += ref.need.items
        for kind, values in ref.need.items + ref.need.declared:
            if kind != "objects":
                continue
            target, object_type, _ = values
            if object_type == "*LIB":
                slot.used_libraries.add(
                    slot.names.library(target.removeprefix("QSYS/"))
                )
            else:
                slot.used_objects.add(slot.names.object(target))
                slot.used_libraries.add(slot.names.library(target.partition("/")[0]))
        references.append(
            Reference(
                tool=tool,
                slot=slot_name,
                object=obj,
                type=ref.type,
                usage=ref.usage,
                requires=_requires(ref.need.items + ref.need.declared),
                note=ref.need.note,
            )
        )
    return references


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


def _slot_tools(definition: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Each tool's slot and statement: the manifest tools, then the toolsets'
    tools on the ``tools.profile`` slot (a manifest tool of the same name wins)."""
    from agents.tools.ibmi.backends.mapepire import find_yaml_tool
    from agents.utils.tools import get_toolset_raw

    manifest = definition["tools"]
    tools = {
        name: (str(tool["profile"]), str(tool["statement"]))
        for name, tool in manifest["ibmi"].items()
    }
    slot = manifest["profile"]
    for toolset in manifest["toolsets"] if slot is not None else []:
        for name in get_toolset_raw(toolset)["tools"]:
            spec = None if name in tools else find_yaml_tool(name, None)
            if spec and spec.get("statement"):
                tools[name] = (slot, str(spec["statement"]))
    return tools


async def static_checks(
    definition: Mapping[str, Any],
    targets: Mapping[str, ConnectionTarget],
    unbound: Collection[str],
) -> CheckResult:
    """Check and derive the tools of every slot in ``targets``; note each slot
    in ``unbound`` that has tools."""
    report = _Report()
    tools = _slot_tools(definition)
    profiles: dict[str, dict[str, Any]] = definition["profiles"]
    for slot_name in sorted({slot for slot, _ in tools.values()} & set(unbound)):
        report.add(
            "note",
            slot_name,
            None,
            f"profile '{slot_name}' is not bound: its tools were not checked",
        )

    statements = {
        name: to_markers(sql)
        for name, (slot, sql) in sorted(tools.items())
        if slot in targets
    }
    free_form = {name for name, sql in statements.items() if sql == "?"}
    parsed = [name for name in statements if name not in free_form]
    limit = asyncio.Semaphore(CHECKS_AT_ONCE)

    async def parse(name: str) -> list[dict[str, Any]] | str:
        """The statement's objects (their four columns), or the note saying why
        they could not be read: a check is advice, so any failure becomes a
        note, never a failed apply."""
        target = targets[tools[name][0]]
        try:
            answer = await get_connections_service().query(
                target, PARSE_STATEMENT, [statements[name]]
            )
        except MapepireResultTooLarge:
            return (
                "not checked: the statement names too many objects to check (its "
                f"parse result is over {CHECK_RESULT_BYTES // 1024} KiB); the "
                "apply is not affected"
            )
        except Exception as exc:
            return f"could not parse the statement: {_failure(target, exc)}"
        parsed_rows = [
            {column: row.get(column) for column in _PARSED_COLUMNS} for row in answer
        ]
        if not all(
            value is None
            or (isinstance(value, str) and len(value) <= _PARSED_COLUMNS[column])
            for row in parsed_rows
            for column, value in row.items()
        ):
            return (
                "not checked: the answer holds a value longer than its "
                "PARSE_STATEMENT column allows, so it is not the IBM i's"
            )
        return parsed_rows

    waited = (
        f"not checked: timed out after {CHECK_WAIT_SECONDS:g} s waiting for the "
        "diff's other checks"
    )
    # The declared requirements count first: the ones past MAX_CHECKED are
    # neither looked up nor compared.
    checked = [name for name in profiles if name in targets]
    requires: dict[str, dict[str, list[Any]]] = {}
    unchecked_requirements: Counter[str] = Counter()
    left = MAX_CHECKED
    for name in checked:
        requires[name] = {}
        for kind in _REQUIREMENT_KINDS:
            entries = list(profiles[name]["requires"].get(kind) or [])
            requires[name][kind] = entries[:left]
            left -= len(requires[name][kind])
            unchecked_requirements[name] += len(entries) - len(requires[name][kind])
    named = MAX_CHECKED - left
    free_checked = set(sorted(free_form)[: max(0, MAX_CHECKED - named)])
    named += len(free_checked)
    results: list[Any] = []
    started = time.monotonic()
    for at in range(0, len(parsed), CHECKS_AT_ONCE):
        batch = parsed[at : at + CHECKS_AT_ONCE]
        if named >= MAX_CHECKED:
            results += [_PAST_CAP] * len(batch)
            continue
        if time.monotonic() - started >= CHECK_WAIT_SECONDS:
            results += [_WAITED] * len(batch)
            continue
        for answer in await asyncio.gather(*(parse(name) for name in batch)):
            if named <= MAX_CHECKED:
                named += max(1, len(answer)) if isinstance(answer, list) else 1
            results.append(_PAST_CAP if named > MAX_CHECKED else answer)
    rows = {
        name: result
        for name, result in zip(parsed, results, strict=True)
        if isinstance(result, list)
    }
    # Every table each checked slot declares or uses, under both its names, and
    # the system name of each long schema its routines live in.
    tables = {name: set(_declared_objects(requires[name])) for name in checked}
    long_schemas: set[tuple[str, str]] = set()
    for name, result in rows.items():
        slot_name = tools[name][0]
        tables[slot_name].update(_tables_used(result))
        long_schemas |= {
            (slot_name, row["SCHEMA"])
            for row in result
            if row["NAME_TYPE"] in _ROUTINE_KINDS
            and row["SCHEMA"] is not None
            and row["SCHEMA"] not in IBM_SCHEMAS
            and len(row["SCHEMA"]) > 10
        }
    deadline = time.monotonic() + CHECK_WAIT_SECONDS
    looked_up = await asyncio.gather(
        *(_names(targets[name], tables[name], limit, deadline) for name in checked)
    )
    views = [view for view, _ in looked_up]
    ordered = sorted(long_schemas)
    systems = await asyncio.gather(
        *(
            _limited(limit, None, _system_schema, targets[slot], schema)
            for slot, schema in ordered
        )
    )
    libraries: dict[str, dict[str, str | None]] = {name: {} for name in checked}
    for (slot_name, schema), system in zip(ordered, systems, strict=True):
        libraries[slot_name][schema] = system
    slots = {
        name: _Slot.declared(requires[name], view)
        for name, view in zip(checked, views, strict=True)
    }
    for name, (_, late) in zip(checked, looked_up, strict=True):
        if late:
            # Names compared as written: unused entries cannot be judged.
            slots[name].complete = False
            report.add("note", name, None, waited)
    declaring = {name for name in checked if declares(profiles[name]["requires"])}
    for name, result in rows.items():
        offered = slots[tools[name][0]].offered
        for row in result:
            entry = (
                service_authority(row["SCHEMA"], row["NAME"])
                if row["SCHEMA"] in IBM_SCHEMAS
                else None
            )
            suggestion = _suggestion(entry) if entry is not None else None
            if suggestion is not None and suggestion not in offered:
                offered.append(suggestion)

    unchecked_tools: Counter[str] = Counter()
    for name in sorted(free_form):
        slot_name = tools[name][0]
        slots[slot_name].complete = False
        if name not in free_checked:
            unchecked_tools[slot_name] += 1
        elif slot_name in declaring:
            report.add(
                "note",
                slot_name,
                name,
                "free-form statement: declared only, requires taken as stated",
            )
    references: list[Reference] = []
    for name, result in zip(parsed, results, strict=True):
        slot_name = tools[name][0]
        slot = slots[slot_name]
        if result is _PAST_CAP:
            slot.complete = False
            unchecked_tools[slot_name] += 1
            continue
        if result is _WAITED:
            # One note for the profile (the report keeps each note once).
            slot.complete = False
            report.add("note", slot_name, None, waited)
            continue
        if isinstance(result, str):
            slot.complete = False
            report.add("note", slot_name, name, result)
            continue
        for row in result:
            if row["SCHEMA"] is None and row["NAME_TYPE"] != "FUNCTION":
                # Unqualified functions are built-ins (DAYS, UPPER) on the SQL path.
                report.add(
                    "warning",
                    slot_name,
                    name,
                    f"unqualified name {row['NAME']}: qualify it with its library "
                    "(the library list decides what it resolves to)",
                )
        declared = slot_name in declaring
        if declared:
            _compare(report, slot_name, slot, name, result, libraries[slot_name])
        references += _derive(
            report if declared else None,
            slot_name,
            slot,
            name,
            result,
            targets[slot_name].user,
            libraries[slot_name],
        )
    for slot_name in checked:
        counts = [
            f"{n:,} of its {what}"
            for n, what in (
                (unchecked_tools[slot_name], "tools"),
                (unchecked_requirements[slot_name], "declared requirements"),
            )
            if n
        ]
        if counts:
            # Only what was checked is judged unused.
            slots[slot_name].complete = False
            report.add(
                "note",
                slot_name,
                None,
                f"not checked: a diff checks at most {MAX_CHECKED:,} requirements, "
                f"tools and objects, so {' and '.join(counts)} were not checked",
            )
    for slot_name, slot in sorted(slots.items()):
        used = any(s == slot_name for s, _ in tools.values())
        if slot_name in declaring and slot.complete and used:
            _unused(report, slot_name, slot)

    suggested = {name: _requires(slots[name].derived) for name in checked}
    for slot_name in sorted(set(checked) - declaring):
        if declares(suggested[slot_name].model_dump()):
            report.add(
                "note",
                slot_name,
                None,
                f"profile '{slot_name}' declares no requires (optional): "
                "suggested_requires lists what its tools use (ixora agents diff "
                "-o json)",
            )
    references.sort(key=lambda r: (r.slot, r.tool, r.object))
    return CheckResult(report.checks, references, suggested)
