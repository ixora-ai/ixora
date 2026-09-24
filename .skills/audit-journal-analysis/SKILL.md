---
name: audit-journal-analysis
description: >
  Query the IBM i audit journal (QAUDJRN) through the
  SYSTOOLS.AUDIT_JOURNAL_xx table functions to reconstruct security events:
  authority failures, failed sign-ons and password guessing, profile swaps
  and impersonation, system value and user profile changes, authority
  grants, adopted-authority use, and objects created, renamed, restored or
  deleted. Use when the user asks who did something, what changed and
  when, whether auditing is on, for an incident timeline, or for evidence
  behind a finding from another security skill.
---

# Audit journal analysis

Each audit entry type has a SYSTOOLS table function. Run them through
`validate_and_run_sql`:

```sql
SELECT entry_timestamp, user_name, system_value, old_value, new_value
  FROM TABLE (SYSTOOLS.AUDIT_JOURNAL_SV(
         STARTING_TIMESTAMP => CURRENT TIMESTAMP - 7 DAYS))
  WHERE system_value LIKE 'QSEC%' OR system_value LIKE 'QAUD%'
  ORDER BY entry_timestamp DESC
```

An empty result means nothing happened only if the entry type was being
recorded. Check what the system records:

```sql
SELECT audit_journal_exists, auditing_control, auditing_level,
       auditing_level_extension
  FROM qsys2.security_info
```

Action auditing needs *AUDLVL in `auditing_control` (QAUDCTL), and each
entry type needs its value in `auditing_level` (QAUDLVL). A missing value
is a blind spot to report, not evidence that nothing happened.

A workable approach: aggregate over a short window first (GROUP BY user,
object or detail), then pull individual entries for the rows that matter,
and widen the window only when the question needs it.

## Core entry types

| Type | Records | Recorded when | Columns worth selecting |
|---|---|---|---|
| AF | Authority failures | QAUDLVL *AUTFAIL | `VIOLATION_TYPE_DETAIL`, `OBJECT_LIBRARY`, `OBJECT_NAME`, `OBJECT_TYPE` |
| PW | Invalid password or user ID | *AUTFAIL | `AUDIT_USER_NAME`, `VIOLATION_TYPE_DETAIL`, `REMOTE_ADDRESS` |
| PS | Profile swaps, handles, tokens | *SECURITY | `USER_PROFILE_NAME`, `ENTRY_TYPE_DETAIL` |
| SV | System value changes | *SECURITY | `SYSTEM_VALUE`, `OLD_VALUE`, `NEW_VALUE` |
| CP | Profile creates and changes | *SECURITY | `USER_PROFILE`, `COMMAND_TYPE`, `SPECIAL_AUTHORITIES`, `PREVIOUS_SPECIAL_AUTHORITIES` |
| CA | Authority changes | *SECURITY | `OBJECT_LIBRARY`, `OBJECT_NAME`, `USER_PROFILE_NAME`, `COMMAND_TYPE` |
| AP | Adopted authority obtained | *PGMADP | `OBJECT_LIBRARY`, `OBJECT_NAME`, `OBJECT_OWNER` |
| CD | Command strings | user AUDLVL(*CMD), set with CHGUSRAUD | `COMMAND_STRING` |
| CO | Object creation | *CREATE | `OBJECT_LIBRARY`, `OBJECT_NAME`, `OBJECT_TYPE` |
| OM | Object move or rename | *OBJMGT | `LIBRARY_NAME`, `OBJECT_NAME`, `PREV_LIBRARY_NAME`, `PREV_OBJECT_NAME` |

Every function also returns `ENTRY_TIMESTAMP`, `USER_NAME`,
`QUALIFIED_JOB_NAME`, `PROGRAM_LIBRARY`, `PROGRAM_NAME` and
`REMOTE_ADDRESS`.

Read `journal-entry-types.md` when you need an entry type outside this
table, or the function for a type is missing on the system. Read
`investigation-playbooks.md` when an incident spans entry types:
impersonation, privilege escalation, or configuration drift.

## Gotchas

- Omitting `STARTING_TIMESTAMP` returns only entries since midnight
  yesterday, not the whole journal. Pass it for any longer window.
- Each call reads every journal receiver in its window and runs under the
  tool timeout (30 seconds by default). A day of PS or AF on a busy system
  can time out; start with hours and aggregate.
- `USER_NAME` is the profile whose job caused the entry. The profile acted
  on is in a type-specific column: `USER_PROFILE_NAME` (PS, CA),
  `USER_PROFILE` (CP), `AUDIT_USER_NAME` (PW).
- PS is mostly normal traffic: host servers running as QUSER obtain a
  profile handle for every client sign-on, and some servers generate
  profile tokens constantly. Group by `USER_NAME`, `USER_PROFILE_NAME` and
  `ENTRY_TYPE_DETAIL`, then look for swappers that are not server profiles
  or targets with special authorities.
- QAUDCTL and QAUDLVL values are packed 10-character slots
  (`*NETSECURE*NETTELSVR`), not space-separated words. *AUDLVL2 in QAUDLVL
  means more values sit in QAUDLVL2 (`auditing_level_extension`).
- Object auditing (CHGOBJAUD settings; ZC and ZR entries) records only
  when QAUDCTL includes *OBJAUD.
- Time synchronization (QNTP) writes SV entries around the clock. Filter to
  the system values the question is about.
- The functions need *USE on QAUDJRN and its receivers and *OBJEXIST on
  QAUDJRN. An authority error means the connection's profile lacks them,
  not that auditing is off.
- Entries exist only while their receivers are on the system. An empty
  result for an old window may mean the receivers were deleted; ask about
  receiver retention before concluding nothing happened.
