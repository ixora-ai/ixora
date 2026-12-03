# Audit journal entry types

Entry types beyond the core table in SKILL.md, and how to read a type the
system has no function for.

## Finding the function

`discover_services("AUDIT_JOURNAL_%")` lists the SYSTOOLS functions the
system has, each with an IBM example query to adapt. The set grows with each
Technology Refresh; IBM i 7.4 at a current level has 41: the ten in
SKILL.md and the ones below.
Each function returns the common columns (`ENTRY_TIMESTAMP`, `USER_NAME`,
`QUALIFIED_JOB_NAME`, ...) plus type-specific ones; read them from a
`FETCH FIRST 1 ROW ONLY` run, since `list_columns` does not describe table
functions.

For a type with no function (for example CV connection verification, X0
Kerberos, SE subsystem routing changes), `QSYS2.DISPLAY_JOURNAL` returns the
raw entries:

```sql
SELECT entry_timestamp, "CURRENT_USER", journal_entry_type,
       INTERPRET(SUBSTR(entry_data, 1, 200) AS CHAR(200) CCSID 37) AS entry_text
  FROM TABLE (QSYS2.DISPLAY_JOURNAL('QSYS', 'QAUDJRN',
         JOURNAL_CODES => 'T', JOURNAL_ENTRY_TYPES => 'CV',
         STARTING_TIMESTAMP => CURRENT TIMESTAMP - 1 HOUR))
```

`ENTRY_DATA` is the entry's fixed layout, described per type in IBM's
security reference. The cast makes character fields readable (use the
system's CCSID); numeric fields stay binary.

## Objects and authority

| Type | Records |
|---|---|
| AD | Auditing changes (CHGOBJAUD, CHGUSRAUD) |
| AX | Row and column access control activated or deactivated |
| DO | Object deletion |
| LD | Directory link, unlink and search |
| OR | Object restore |
| OW | Ownership change |
| PA | Program changed to adopt its owner's authority |
| PG | Primary group change |
| RA | Authority changed during a restore |
| RO | Ownership changed during a restore |
| RZ | Primary group changed during a restore |
| ZC | Object changes (object auditing) |
| ZR | Object reads (object auditing) |

## Jobs, sign-on and services

| Type | Records |
|---|---|
| DS | SST users created or deleted, DST password changes |
| GR | Function usage and other registration changes |
| IM | Intrusion detection events |
| JS | Job actions: start, end (ENDJOB), hold, change |
| SK | Secure socket connections, with protocol and cipher |
| ST | Service tools use (STRSST and similar) |
| VP | Network server password failures |

## System configuration

| Type | Records |
|---|---|
| AU | EIM configuration attribute changes |
| EV | Environment variable changes |
| NA | Network and TCP/IP attribute changes |
| PF | PTF operations |
| PU | Objects changed by PTFs |
| SM | Systems management changes, such as DRDA and network configuration |
| M0, M6, M7, M8, M9 | Db2 Mirror setup, NRG configuration, replication changes and suspensions |

Common recording values: *DELETE (DO), *SAVRST (OR, RA, RO, RZ), *SERVICE
(ST), *SYSMGT (SM), *JOBDTA (JS), and object auditing for ZC and ZR.
