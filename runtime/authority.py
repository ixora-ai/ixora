"""Check a connection's user profile against a slot's declared ``requires``.

Warn-only (DECISIONS #16): every requirement becomes one :class:`Finding` —
``ok``, ``missing`` with the line that grants it, or ``unknown`` when it cannot
be checked. Each check runs as the connection's user profile:

- ``objects`` — ``CHKOBJ OBJ(lib/obj) OBJTYPE(type) AUT(authority)`` through
  ``QSYS2.QCMDEXC``, which returns 1 when the user holds the authority (its
  own, a group's, ``*PUBLIC``'s, or through ``*ALLOBJ``) and -1 when it does
  not or the object does not exist. A library is the object ``QSYS/<lib>``.
  A ``*FILE`` named by its SQL name (``QSYS2/SYSDISKSTAT``) is checked under
  its system name (``QSYS2/SYSDISKS``), looked up in ``QSYS2.SYSTABLES``.
- ``special_authorities`` — ``QSYS2.SQL_CHECK_SPECIAL_AUTHORITY`` (own or
  through a group profile).
- ``function_usage`` — ``QSYS2.SQL_CHECK_FUNCTION_USAGE``.
- ``sql_privileges`` — best effort: ``EXECUTE`` on a ``PROCEDURE`` or
  ``FUNCTION`` checks ``*OBJOPR *EXECUTE`` on the program behind it
  (``QSYS2.SYSROUTINES.EXTERNAL_NAME``); anything else is ``unknown``.

Names are validated as IBM i system names before they reach a CL command.
Every check is one ``SELECT`` with bound values, which a ``read only`` or
``read call`` job accepts (the JDBC driver gates by statement type); a check
that fails for any reason — an older release, a refused job — is ``unknown``,
never an error. Verified live on IBM i 7.4.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from auth.principals import Principal
from connections.service import Connection, ConnectionTarget, get_connections_service

logger = logging.getLogger(__name__)

Status = Literal["ok", "missing", "unknown"]


@dataclass(frozen=True)
class Finding:
    """One declared requirement and whether the connection's profile has it."""

    slot: str
    kind: str
    target: str
    required: str
    status: Status
    fix: str | None  # the GRTOBJAUT / GRANT / CHGUSRPRF line to run


_SYSTEM_NAME = re.compile(r"[A-Z$#@][A-Z0-9$#@_.]{0,9}")
_OBJECT_TYPE = re.compile(r"\*[A-Z]{2,10}")
_AUTHORITIES = re.compile(r"\*[A-Z]+( \*[A-Z]+)*")
_SPECIAL_AUTHORITY = re.compile(r"\*[A-Z]{3,10}")
_FUNCTION_ID = re.compile(r"[A-Z][A-Z0-9_]{0,29}")
_ROUTINE = re.compile(
    r"(PROCEDURE|FUNCTION)\s+([A-Z$#@][A-Z0-9$#@_]*)\.([A-Z$#@][A-Z0-9$#@_]*)"
)
# ``LIB/PGM`` for a program, ``LIB/SRVPGM(ENTRY)`` for a service program entry.
_EXTERNAL_NAME = re.compile(r"([A-Z0-9$#@_]{1,10})/([A-Z0-9$#@_]{1,10})(\(.*\))?")

_CHECK_OBJECT = (
    "SELECT QSYS2.QCMDEXC(CAST(? AS VARCHAR(512))) AS RC FROM SYSIBM.SYSDUMMY1"
)
_CHECK_SPECIAL_AUTHORITY = (
    "SELECT QSYS2.SQL_CHECK_SPECIAL_AUTHORITY(CAST(? AS VARCHAR(10))) AS RC "
    "FROM SYSIBM.SYSDUMMY1"
)
_CHECK_FUNCTION_USAGE = (
    "SELECT QSYS2.SQL_CHECK_FUNCTION_USAGE(CAST(? AS VARCHAR(30))) AS RC "
    "FROM SYSIBM.SYSDUMMY1"
)
_ROUTINE_PROGRAMS = (
    "SELECT EXTERNAL_NAME FROM QSYS2.SYSROUTINES "
    "WHERE ROUTINE_SCHEMA = ? AND ROUTINE_NAME = ? AND ROUTINE_TYPE = ?"
)
# A table, view, or alias by its SQL or its system name.
SYSTEM_TABLE_NAMES = (
    "SELECT TABLE_SCHEMA, TABLE_NAME, SYSTEM_TABLE_SCHEMA, SYSTEM_TABLE_NAME "
    "FROM QSYS2.SYSTABLES WHERE (TABLE_SCHEMA = ? AND TABLE_NAME = ?) "
    "OR (SYSTEM_TABLE_SCHEMA = ? AND SYSTEM_TABLE_NAME = ?)"
)


@dataclass(frozen=True)
class TableNames:
    """Both names of a table, view, or alias: SQL and system (10 characters)."""

    schema: str
    name: str
    system_schema: str
    system_name: str


async def table_names(
    target: ConnectionTarget, schema: str, name: str
) -> TableNames | None:
    """Both names of the table ``schema``/``name`` names in either form, as the
    connection's user sees it; ``None`` when it is not visible to that user,
    or the lookup fails."""
    try:
        rows = await get_connections_service().query(
            target, SYSTEM_TABLE_NAMES, [schema, name, schema, name]
        )
    except Exception as exc:  # warn-only: the caller compares names as written
        logger.info("table name lookup could not run on %s: %s", target.name, exc)
        return None
    if not rows:
        return None
    row = rows[0]
    names = TableNames(
        *(
            str(row.get(column) or "").strip()
            for column in (
                "TABLE_SCHEMA",
                "TABLE_NAME",
                "SYSTEM_TABLE_SCHEMA",
                "SYSTEM_TABLE_NAME",
            )
        )
    )
    system = (names.system_schema, names.system_name)
    if not all(_SYSTEM_NAME.fullmatch(part) for part in system):
        return None
    # QSYS2.SYSTABLES' TABLE_SCHEMA and TABLE_NAME are VARCHAR(128): a longer
    # name is not the IBM i's, and a manifest diff keeps every one it finds.
    return names if len(names.schema) <= 128 and len(names.name) <= 128 else None


def allobj_note(slot: str, connection: Connection) -> str | None:
    """The note for findings checked as a profile with *ALLOBJ, else None:
    CHKOBJ passes every object for it, so its findings prove no least
    privilege. The special authorities are the connection row's, refreshed by
    each sign-on."""
    if "*ALLOBJ" not in connection.special_authorities:
        return None
    return (
        f"profile '{slot}' was checked as {connection.user} ({connection.name}), "
        "which has *ALLOBJ: every object check passes, so these findings say "
        "nothing about least privilege. Check it under a profile without *ALLOBJ."
    )


# A person (a principal id, which their service accounts share) runs the
# checks of at most CHECK_RUNS_PER_PERSON diffs, applies or binds at once: the
# findings and references one run keeps are bounded (MAX_CHECKED), and its
# response carries them, so a run keeps its place until that response has been read
# (connections.explore.ExploreResponseHold). Over the limit the diff, apply or
# bind goes ahead unchecked: checks are warnings only.
CHECK_RUNS_PER_PERSON = 2
_checking: Counter[UUID] = Counter()  # runs checking, by principal id; event loop only
# What one check run (a diff, apply or bind) checks at most: requirements here,
# in slot and list order (each a query or two, and a finding of about 340
# bytes), and in app.manifest.checks the declared requirements, tools and the
# objects their statements name together (each a lookup, a comparison, a query
# or a Reference). Past it, the rest are not checked, with a note.
# All 176 curated tool statements together name 313 objects, and a manifest
# declares tens of requirements.
MAX_CHECKED = 2000
_KINDS = ("objects", "special_authorities", "function_usage", "sql_privileges")


def take_check_place(principal: Principal) -> Callable[[], None] | None:
    """One of ``principal``'s places for a check run, and its release; ``None``
    when they are all taken."""
    if _checking[principal.id] >= CHECK_RUNS_PER_PERSON:
        return None
    _checking[principal.id] += 1
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            _checking[principal.id] -= 1
            if not _checking[principal.id]:
                del _checking[principal.id]

    return release


def checks_running(again: str) -> str:
    """The note for a run that found no place: ``again`` says how to get them."""
    return (
        f"not checked: {CHECK_RUNS_PER_PERSON} other diffs, applies or binds of "
        f"yours are running their checks; {again}"
    )


def too_many_requirements(
    targets: Mapping[str, ConnectionTarget],
    requires: Mapping[str, Mapping[str, Any]],
) -> str | None:
    """The note when :func:`check_slots` leaves requirements unchecked."""
    declared = sum(
        len(needs.get(kind) or [])
        for slot, needs in requires.items()
        if slot in targets
        for kind in _KINDS
    )
    if declared <= MAX_CHECKED:
        return None
    return (
        f"not checked: the profiles declare more than {MAX_CHECKED:,} "
        f"requirements; the first {MAX_CHECKED:,} were checked"
    )


async def check_slots(
    targets: Mapping[str, ConnectionTarget],
    requires: Mapping[str, Mapping[str, Any]],
) -> list[Finding]:
    """:func:`check_requires` for each slot in ``requires`` that has a target:
    after a bind, the stored slots' requirements; on apply and diff, the
    incoming manifest's. At most :data:`MAX_CHECKED` of them, in slot and list
    order (:func:`too_many_requirements`)."""
    findings: list[Finding] = []
    left = MAX_CHECKED
    for slot, needs in requires.items():
        target = targets.get(slot)
        if target is None or not any(needs.values()):
            continue
        first: dict[str, list[Any]] = {}
        for kind in _KINDS:
            first[kind] = list(needs.get(kind) or [])[: max(left, 0)]
            left -= len(first[kind])
        findings += await check_requires(target, slot, first)
    return findings


async def check_requires(
    target: ConnectionTarget, slot: str, requires: Mapping[str, Any]
) -> list[Finding]:
    """One finding per requirement in ``requires``, checked as ``target.user``."""
    user = target.user
    findings: list[Finding] = []
    for entry in requires.get("objects") or []:
        findings.append(await _check_object(target, slot, user, entry))
    for name in requires.get("special_authorities") or []:
        findings.append(await _check_special_authority(target, slot, user, name))
    for function_id in requires.get("function_usage") or []:
        findings.append(await _check_function_usage(target, slot, user, function_id))
    for entry in requires.get("sql_privileges") or []:
        findings.append(await _check_sql_privilege(target, slot, user, entry))
    return findings


async def _holds(target: ConnectionTarget, sql: str, param: str) -> bool | None:
    """Run a one-value check: ``True`` for 1, ``False`` otherwise, ``None`` when
    the check itself fails (an older release, a read-only job refusing it)."""
    try:
        rows = await get_connections_service().query(target, sql, [param])
    except Exception as exc:  # warn-only: any failure makes the finding unknown
        logger.info("authority check could not run on %s: %s", target.name, exc)
        return None
    value = next(iter(rows[0].values()), None) if rows else None
    return None if value is None else value == 1


def _status(held: bool | None) -> Status:
    return "unknown" if held is None else "ok" if held else "missing"


def _chkobj(library: str, name: str, object_type: str, authority: str) -> str:
    return f"CHKOBJ OBJ({library}/{name}) OBJTYPE({object_type}) AUT({authority})"


async def _check_object(
    target: ConnectionTarget, slot: str, user: str, entry: Mapping[str, Any]
) -> Finding:
    raw = str(entry.get("object", "")).strip().upper()
    object_type = str(entry.get("type", "")).strip().upper()
    authority = str(entry.get("authority") or "*USE").strip().upper()
    library, _, name = raw.rpartition("/")
    if object_type == "*LIB" and not library:
        library, name = "QSYS", raw
    finding = Finding(
        slot, "object", f"{raw} ({object_type})", authority, "unknown", None
    )
    if not (
        library
        and _OBJECT_TYPE.fullmatch(object_type)
        and _AUTHORITIES.fullmatch(authority)
    ):
        return finding  # unqualified, or not a type and authority CL accepts
    if not (_SYSTEM_NAME.fullmatch(library) and _SYSTEM_NAME.fullmatch(name)):
        names = (
            await table_names(target, library, name) if object_type == "*FILE" else None
        )
        if names is None:
            return finding  # an SQL name with no system name to check it under
        library, name = names.system_schema, names.system_name
    held = await _holds(
        target, _CHECK_OBJECT, _chkobj(library, name, object_type, authority)
    )
    fix = (
        f"GRTOBJAUT OBJ({library}/{name}) OBJTYPE({object_type}) "
        f"USER({user}) AUT({authority})"
    )
    return Finding(
        slot,
        "object",
        finding.target,
        authority,
        _status(held),
        fix if not held else None,
    )


async def _check_special_authority(
    target: ConnectionTarget, slot: str, user: str, value: Any
) -> Finding:
    name = str(value).strip().upper()
    if not _SPECIAL_AUTHORITY.fullmatch(name):
        return Finding(slot, "special_authority", name, "SPCAUT", "unknown", None)
    held = await _holds(target, _CHECK_SPECIAL_AUTHORITY, name)
    # SPCAUT replaces the profile's whole list, so the line says so.
    fix = (
        f"CHGUSRPRF USRPRF({user}) SPCAUT({name}) "
        "/* list the profile's other special authorities too */"
    )
    return Finding(
        slot,
        "special_authority",
        name,
        "SPCAUT",
        _status(held),
        fix if not held else None,
    )


async def _check_function_usage(
    target: ConnectionTarget, slot: str, user: str, value: Any
) -> Finding:
    function_id = str(value).strip().upper()
    if not _FUNCTION_ID.fullmatch(function_id):
        return Finding(slot, "function_usage", function_id, "*ALLOWED", "unknown", None)
    held = await _holds(target, _CHECK_FUNCTION_USAGE, function_id)
    fix = f"CHGFCNUSG FCNID({function_id}) USER({user}) USAGE(*ALLOWED)"
    return Finding(
        slot,
        "function_usage",
        function_id,
        "*ALLOWED",
        _status(held),
        fix if not held else None,
    )


async def _check_sql_privilege(
    target: ConnectionTarget, slot: str, user: str, entry: Mapping[str, Any]
) -> Finding:
    privilege = str(entry.get("privilege", "")).strip().upper()
    on = " ".join(str(entry.get("on", "")).upper().split())
    unknown = Finding(slot, "sql_privilege", on, privilege, "unknown", None)
    routine = _ROUTINE.fullmatch(on)
    if privilege != "EXECUTE" or routine is None:
        return unknown
    kind, schema, name = routine.groups()
    fix = f"GRANT EXECUTE ON {kind} {schema}.{name} TO {user}"
    try:
        rows = await get_connections_service().query(
            target, _ROUTINE_PROGRAMS, [schema, name, kind]
        )
    except Exception as exc:  # warn-only: any failure makes the finding unknown
        logger.info("routine lookup could not run on %s: %s", target.name, exc)
        return unknown
    programs = [
        match.groups()
        for row in rows
        if (
            match := _EXTERNAL_NAME.fullmatch(
                str(row.get("EXTERNAL_NAME") or "").strip()
            )
        )
    ]
    if not rows or len(programs) != len(rows):
        # Not visible to the profile, not created yet, or not a program (Java).
        return Finding(slot, "sql_privilege", on, privilege, "unknown", fix)
    held_each = [
        await _holds(
            target,
            _CHECK_OBJECT,
            _chkobj(library, obj, "*SRVPGM" if entry else "*PGM", "*OBJOPR *EXECUTE"),
        )
        for library, obj, entry in programs
    ]
    held = None if None in held_each else all(held_each)
    return Finding(
        slot, "sql_privilege", on, privilege, _status(held), fix if not held else None
    )
