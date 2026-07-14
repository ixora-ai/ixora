---
name: audit-journal-analysis
description: >
  Reference for analyzing the IBM i audit journal (QAUDJRN) via SYSTOOLS
  table functions. Load when: (1) investigating security events or unauthorized
  activity, (2) analyzing authority failures or password events, (3) tracking
  profile swaps or system value changes, (4) running an incident investigation.
---

# Audit Journal Analysis

The IBM i audit journal (QAUDJRN) records security-relevant events. SYSTOOLS
provides table functions to query these entries via SQL. Each function
corresponds to a journal entry type.

## Prerequisites

Audit journal analysis requires:
1. QAUDCTL system value includes *AUDLVL (audit control is active)
2. QAUDLVL includes the relevant entry types
3. The QAUDJRN journal exists and is being written to

See `audit-journal.sql` for the prerequisite check query.

## High-Priority Entry Types

| Type | SYSTOOLS Table Function | Use When |
|------|-------------------------|----------|
| AF | `SYSTOOLS.AUDIT_JOURNAL_AF` | Investigating brute force, unauthorized access |
| PS | `SYSTOOLS.AUDIT_JOURNAL_PS` | Detecting impersonation / profile swap attacks |
| SV | `SYSTOOLS.AUDIT_JOURNAL_SV` | Detecting security configuration drift |
| PW | `SYSTOOLS.AUDIT_JOURNAL_PW` | Sign-on failures, password changes, lockouts |
| CA | `SYSTOOLS.AUDIT_JOURNAL_CA` | Tracking GRTOBJAUT/RVKOBJAUT operations |
| CP | `SYSTOOLS.AUDIT_JOURNAL_CP` | CHGUSRPRF operations, special authority grants |
| AP | `SYSTOOLS.AUDIT_JOURNAL_AP` | Adopted authority usage frequency |

See `journal-entry-types.md` for full descriptions of all entry types including
object lifecycle (CO, DO, OM, OR, OW), command & session (CD, CV, JS, SM, ST),
and 37 additional entry types.

## Investigation Playbooks

Three guided investigation procedures are available in `investigation-playbooks.md`:

1. **Impersonation Investigation** — PS + AF + CD + USER_INFO cross-reference
2. **Privilege Escalation Investigation** — AP + CO + CA + CD correlation
3. **Configuration Drift Detection** — SV + CP + CA + baseline comparison

## Critical Gotchas

- Always check prerequisites first — if QAUDCTL is *NONE, no entries exist.
- Use STARTING_TIMESTAMP parameter for performance — querying without a time
  bound scans the entire journal chain.
- Entry types must be in QAUDLVL to be recorded — missing types mean blind spots.
- Profile swap (PS) entries are the key indicator of impersonation attacks.

## Reference Documentation

- [Journal Entry Types](./references/journal-entry-types.md) — Complete reference for all SYSTOOLS.AUDIT_JOURNAL_* functions
- [Investigation Playbooks](./references/investigation-playbooks.md) — Step-by-step procedures for impersonation, escalation, and drift
- [SQL Examples](./references/audit-journal.sql) — Working SQL for all 7 high-priority entry types and prerequisites
