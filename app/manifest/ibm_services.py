"""What the IBM i services agents commonly call need beyond ``*PUBLIC``.

One entry per service, read from its IBM documentation page (the Authorization
section) and checked read-only on IBM i 7.4. The static checks
(:mod:`app.manifest.checks`) turn an entry into a reference's ``requires`` and
note, and warn when a slot that declares ``requires`` lacks the suggestion:

- ``special_authorities`` / ``function_usage`` / ``objects`` — the suggestion:
  at most one item, what the service needs for ``why``;
- ``accepts`` — alternatives IBM documents; a slot that declares one gets it in
  place of the suggestion;
- ``note`` — conditional needs (other users' data, column groups, the object a
  parameter names), omitted when the slot declares a ``note_omitted_by`` key: a
  special authority, a ``QIBM_`` function usage id, an object ``LIB/OBJ``, or an
  object type ``*TYPE``.

``EXECUTE`` on the service and ``*EXECUTE`` on QSYS2 and SYSTOOLS are left
out: ``*PUBLIC`` holds them on a default IBM i, and a private grant would
replace ``*PUBLIC`` for that profile.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Final

from connections.signon import SpecialAuthority


def _doc(slug: str, release: str = "7.5.0") -> str:
    return f"https://www.ibm.com/docs/en/i/{release}?topic={slug}"


# The IBM i services pages: where a service outside the map is documented.
SERVICES_DOC = _doc("optimization-i-services")


@dataclass(frozen=True)
class ServiceAuthority:
    doc: str  # the IBM documentation page
    special_authorities: tuple[SpecialAuthority, ...] = ()
    function_usage: tuple[str, ...] = ()
    objects: tuple[tuple[str, str, str], ...] = ()  # (LIB/OBJ, *TYPE, authority)
    why: str | None = None  # what the suggestion is for: "read other users' job logs"
    accepts: tuple[str, ...] = ()  # alternatives that satisfy the suggestion
    note: str | None = None
    note_omitted_by: tuple[str, ...] = ()


_ACTIVE_JOB_INFO_NOTE = (
    "DETAILED_INFO defaults to 'NONE', which needs nothing, as does 'WORK'. "
    "'QTEMP' needs *JOBCTL. With 'ALL' or 'FULL', the WORK columns and "
    "CLIENT_IP_ADDRESS, PAGE_FAULTS, PRESTART_JOB_REUSE_COUNT, "
    "PRESTART_JOB_MAX_USE_COUNT, and WORKLOAD_GROUP need nothing, the SQL "
    "activity columns (SQL_STATEMENT_TEXT through PSEUDO_CLOSED_CURSOR_COUNT) "
    "need QIBM_DB_SQLADM or QIBM_DB_SYSMON, and every other detailed column "
    "needs *JOBCTL."
)
_SYSTEM_STATUS = ServiceAuthority(
    doc="",
    note=(
        "PARTITION_NAME through UNUSED_CPU_TIME_SHARED_POOL need *USE on "
        "QSYS/QPMLPMGT (*SRVPGM). TEMPORARY_JOB_STRUCTURES_AVAILABLE and "
        "PERMANENT_JOB_STRUCTURES_AVAILABLE need *JOBCTL and *USE on "
        "QSYS/QWTCTJBS (*PGM). The SMAPP columns need *JOBCTL. Without them "
        "these columns are null."
    ),
    note_omitted_by=("QSYS/QPMLPMGT",),
)
_OUTPUT_QUEUES = ServiceAuthority(
    doc="",
    note=(
        "Returns rows only for output queues it can read: *READ on the queue, "
        "*SPLCTL, or *JOBCTL for OPRCTL(*YES) queues."
    ),
    note_omitted_by=("*SPLCTL", "*OUTQ"),
)
_USER_PROFILES = ServiceAuthority(
    doc="",
    note=(
        "Returns rows only for user profiles it has *OBJOPR and *READ on. User "
        "profiles are commonly *PUBLIC *EXCLUDE."
    ),
    note_omitted_by=("*USRPRF",),
)
_AUDIT_VALUES = ServiceAuthority(
    doc="",
    note=(
        "The audit values (QAUDCTL, QAUDLVL, and others) read *NOTAVL without "
        "*AUDIT or *ALLOBJ."
    ),
    note_omitted_by=("*AUDIT", "*ALLOBJ"),
)


def _at(entry: ServiceAuthority, slug: str) -> ServiceAuthority:
    """A shared entry at one service's own page."""
    return replace(entry, doc=_doc(slug))


IBM_SERVICES: Final[Mapping[str, ServiceAuthority]] = {
    "QSYS2.ACTIVE_JOB_INFO": ServiceAuthority(
        doc=_doc("services-active-job-info-table-function"),
        note=_ACTIVE_JOB_INFO_NOTE,
        note_omitted_by=("*JOBCTL",),
    ),
    "QSYS2.JOBLOG_INFO": ServiceAuthority(
        doc=_doc("services-joblog-info-table-function"),
        special_authorities=("*JOBCTL",),
        why="read other users' job logs",
        note=(
            "A job whose user has *ALLOBJ also needs *ALLOBJ or "
            "QIBM_ACCESS_ALLOBJ_JOBLOG."
        ),
        note_omitted_by=("QIBM_ACCESS_ALLOBJ_JOBLOG", "*ALLOBJ"),
    ),
    "QSYS2.JOB_INFO": ServiceAuthority(
        doc=_doc("services-job-info-table-function", "7.4.0")
    ),
    "QSYS2.GET_JOB_INFO": ServiceAuthority(
        doc=_doc("services-get-job-info-table-function"),
        function_usage=("QIBM_DB_SYSMON",),
        why="see other users' jobs",
        accepts=("*JOBCTL", "QIBM_DB_SQLADM"),
    ),
    "QSYS2.STACK_INFO": ServiceAuthority(
        doc=_doc("services-stack-info-table-function"),
        function_usage=("QIBM_SERVICE_THREAD",),
        why="read other users' call stacks",
        accepts=("*JOBCTL",),
    ),
    "QSYS2.ACTIVE_QUERY_INFO": ServiceAuthority(
        doc=_doc("services-active-query-info-table-function"),
        function_usage=("QIBM_DB_SQLADM",),
        why="see other jobs' queries",
        accepts=("*JOBCTL",),
        note=(
            "QIBM_DB_SQLADM is database administration, not one read: it also "
            "lets the profile change other jobs' query attributes (CHGQRYA), "
            "override QAQQINI, and manage plan cache monitors and query "
            "thresholds. *JOBCTL, the alternative, lets it hold, change, and end "
            "other users' jobs. Choose one with the user."
        ),
        note_omitted_by=("QIBM_DB_SQLADM", "*JOBCTL"),
    ),
    "QSYS2.SYSTEM_ACTIVITY_INFO": ServiceAuthority(
        doc=_doc("services-system-activity-info-table-function"),
        special_authorities=("*JOBCTL",),
        why="run it",
    ),
    "QSYS2.SYSTEM_STATUS_INFO": _at(_SYSTEM_STATUS, "services-system-status-info-view"),
    "QSYS2.SYSTEM_STATUS": _at(_SYSTEM_STATUS, "services-system-status-table-function"),
    "QSYS2.MEMORY_POOL_INFO": ServiceAuthority(
        doc=_doc("services-memory-pool-info-view")
    ),
    "QSYS2.MEMORY_POOL": ServiceAuthority(
        doc=_doc("services-memory-pool-table-function")
    ),
    "QSYS2.SUBSYSTEM_INFO": ServiceAuthority(
        doc=_doc("services-subsystem-info-view"),
        note=(
            "Returns rows only for subsystem descriptions it has *USE on (IBM's "
            "are *PUBLIC *USE)."
        ),
    ),
    "QSYS2.JOB_QUEUE_INFO": ServiceAuthority(
        doc=_doc("services-job-queue-info-view"),
        note=(
            "Returns rows only for job queues it can read: *READ on the queue, "
            "*SPLCTL, or *JOBCTL for OPRCTL(*YES) queues."
        ),
        note_omitted_by=("*SPLCTL", "*JOBQ"),
    ),
    "QSYS2.SCHEDULED_JOB_INFO": ServiceAuthority(
        doc=_doc("services-scheduled-job-info-view"),
        note="Columns of entries someone else scheduled are null without *JOBCTL.",
        note_omitted_by=("*JOBCTL",),
    ),
    "QSYS2.JVM_INFO": ServiceAuthority(
        doc=_doc("services-jvm-info-view"),
        special_authorities=("*JOBCTL",),
        why="see more than the job name and PROCESS_ID",
    ),
    "QSYS2.MESSAGE_QUEUE_INFO": ServiceAuthority(
        doc=_doc("services-message-queue-info-table-function"),
        note=(
            "Needs *USE on the message queue it reads and *EXECUTE on its "
            "library. Declare a queue in objects only when *PUBLIC lacks *USE on "
            "it, since a private grant replaces *PUBLIC for the profile. "
            "QSYS/QSYSOPR is *PUBLIC *OBJOPR *READ *ADD *EXECUTE on a default "
            "IBM i, which includes *USE."
        ),
        note_omitted_by=("*MSGQ",),
    ),
    "QSYS2.HISTORY_LOG_INFO": ServiceAuthority(
        doc=_doc("services-history-log-info-table-function")
    ),
    "QSYS2.OUTPUT_QUEUE_ENTRIES": _at(
        _OUTPUT_QUEUES, "services-output-queue-entries-table-function"
    ),
    "QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC": _at(
        _OUTPUT_QUEUES, "services-output-queue-entries-basic-view"
    ),
    "QSYS2.OUTPUT_QUEUE_INFO": _at(_OUTPUT_QUEUES, "services-output-queue-info-view"),
    "QSYS2.SPOOLED_FILE_INFO": ServiceAuthority(
        doc=_doc("services-spooled-file-info-table-function"),
        note=(
            "Returns rows only for output queues it has *USE on, with *EXECUTE "
            "on their libraries."
        ),
        note_omitted_by=("*OUTQ",),
    ),
    "QSYS2.ASP_INFO": ServiceAuthority(
        doc=_doc("services-asp-info-view"),
        note="The SMAPP columns are null without *JOBCTL.",
        note_omitted_by=("*JOBCTL",),
    ),
    "QSYS2.OBJECT_STATISTICS": ServiceAuthority(
        doc=_doc("services-object-statistics-table-function"),
        note=(
            "Returns rows only for objects it has some authority to, in "
            "libraries it has *EXECUTE on. OBJECT_AUDIT needs *ALLOBJ or *AUDIT."
        ),
    ),
    "QSYS2.IFS_OBJECT_STATISTICS": ServiceAuthority(
        doc=_doc("services-ifs-object-statistics-table-function"),
        note=(
            "Needs *X on each directory of the start path and *RX on each "
            "directory it walks (*USE in QSYS.LIB). The audit columns need "
            "*ALLOBJ or *AUDIT."
        ),
    ),
    "QSYS2.OBJECT_LOCK_INFO": ServiceAuthority(
        doc=_doc("services-object-lock-info-view"),
        note=(
            "Returns rows only for objects it has some authority to, with "
            "*EXECUTE on their libraries."
        ),
    ),
    "QSYS2.DATA_AREA_INFO": ServiceAuthority(
        doc=_doc("services-data-area-info-table-function"),
        note="Needs *USE on the data area and *EXECUTE on its library.",
        note_omitted_by=("*DTAARA",),
    ),
    "QSYS2.DATA_QUEUE_INFO": ServiceAuthority(
        doc=_doc("services-data-queue-info-view"),
        note=("Needs *OBJOPR and *READ on the data queue and *EXECUTE on its library."),
        note_omitted_by=("*DTAQ",),
    ),
    "QSYS2.JOURNAL_INFO": ServiceAuthority(
        doc=_doc("services-journal-info-view"),
        note=(
            "Needs *OBJOPR and a data authority other than *EXECUTE on the "
            "journal, and *EXECUTE on its library."
        ),
        note_omitted_by=("*JRN",),
    ),
    "QSYS2.USER_INFO": _at(_USER_PROFILES, "services-user-info-view"),
    "QSYS2.USER_INFO_BASIC": _at(_USER_PROFILES, "services-user-info-basic-view"),
    "QSYS2.USER_STORAGE": _at(_USER_PROFILES, "services-user-storage-view"),
    "QSYS2.OBJECT_PRIVILEGES": ServiceAuthority(
        doc=_doc("services-object-privileges-view"),
        note=(
            "Returns every grantee of an object only with *OBJMGT on it, or with "
            "QIBM_DB_SECADM and QIBM_LIST_ALL_OBJS_SQL (not on every release). "
            "Otherwise it returns fewer rows."
        ),
    ),
    "QSYS2.AUTHORIZATION_LIST_USER_INFO": ServiceAuthority(
        doc=_doc("services-authorization-list-user-info-view"),
        note=(
            "Returns every user of a list only with *AUTLMGT on it, its "
            "ownership, or QIBM_DB_SECADM. Otherwise it returns only the "
            "caller's own rows."
        ),
        note_omitted_by=("QIBM_DB_SECADM",),
    ),
    "QSYS2.SYSTEM_VALUE_INFO": _at(_AUDIT_VALUES, "services-system-value-info-view"),
    "QSYS2.SECURITY_INFO": _at(_AUDIT_VALUES, "services-security-info-view"),
    "QSYS2.FUNCTION_USAGE": ServiceAuthority(
        doc=_doc("services-function-usage-view"),
        special_authorities=("*SECADM",),
        why="run it",
        note=(
            "*SECADM also lets the profile create, change, and delete user "
            "profiles. Give this tool a slot of its own, or leave it out."
        ),
        note_omitted_by=("*SECADM",),
    ),
    "QSYS2.PTF_INFO": ServiceAuthority(
        doc=_doc("services-ptf-info-view"),
        objects=(("QSYS/DSPPTF", "*CMD", "*USE"),),
        why="run it",
    ),
    "QSYS2.GROUP_PTF_INFO": ServiceAuthority(
        doc=_doc("services-group-ptf-info-view"),
        objects=(("QSYS/WRKPTFGRP", "*CMD", "*USE"),),
        why="run it",
    ),
    "SYSTOOLS.AUDIT_JOURNAL_*": ServiceAuthority(
        doc=_doc("services-audit-journal-table-function-common-information"),
        note=(
            "Needs *USE on QSYS/QAUDJRN and every receiver it reads, and "
            "*OBJEXIST on QSYS/QAUDJRN."
        ),
        note_omitted_by=("QSYS/QAUDJRN",),
    ),
    "QSYS2.PARSE_STATEMENT": ServiceAuthority(
        doc=_doc("services-parse-statement-table-function")
    ),
}


def service_authority(schema: str, name: str) -> ServiceAuthority | None:
    """The exact key, else the longest prefix key ending in ``*``."""
    key = f"{schema}.{name}"
    exact = IBM_SERVICES.get(key)
    if exact is not None:
        return exact
    prefixes = [k for k in IBM_SERVICES if k.endswith("*") and key.startswith(k[:-1])]
    return IBM_SERVICES[max(prefixes, key=len)] if prefixes else None
