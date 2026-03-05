---
name: audit-journal-analysis
description: >
  Reference for SYSTOOLS.AUDIT_JOURNAL_* table functions for analyzing the IBM i
  audit journal (QAUDJRN). Use when investigating security events, detecting
  unauthorized activity, analyzing authority failures, tracking profile swaps,
  or monitoring system value changes.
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

Check with:
```sql
SELECT * FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME IN ('QAUDCTL', 'QAUDLVL')
```

## High-Priority Entry Types

These are the most important for security investigations:

### AF — Authority Failures
**Function:** `SYSTOOLS.AUDIT_JOURNAL_AF`
**Use when:** Investigating brute force attempts, unauthorized access patterns,
or verifying that authority restrictions are working.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_AF(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 24 HOURS
)) ORDER BY ENTRY_TIMESTAMP DESC FETCH FIRST 100 ROWS ONLY
```

### PS — Profile Swap Events
**Function:** `SYSTOOLS.AUDIT_JOURNAL_PS`
**Use when:** Detecting impersonation attacks. Profile swaps are the mechanism
for identity takeover on IBM i.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_PS(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

### SV — System Value Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_SV`
**Use when:** Detecting security configuration drift. Changes to QSECURITY,
QAUDCTL, QAUDLVL, or QCRTAUT are critical security events.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_SV(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 30 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

### PW — Password Events
**Function:** `SYSTOOLS.AUDIT_JOURNAL_PW`
**Use when:** Investigating sign-on failures, password changes, or account
lockout patterns.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_PW(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

### CA — Authority Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CA`
**Use when:** Tracking GRTOBJAUT/RVKOBJAUT operations. Detect unauthorized
authority grants or revocations.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_CA(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

### CP — User Profile Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CP`
**Use when:** Tracking CHGUSRPRF operations — special authority grants, status
changes, group profile modifications.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_CP(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 30 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

### AP — Adopted Authority Usage
**Function:** `SYSTOOLS.AUDIT_JOURNAL_AP`
**Use when:** Identifying which programs are running under adopted authority and
how frequently. Essential for adopted authority risk assessment.

```sql
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_AP(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC
```

## Object Lifecycle Entry Types

### CO — Create Object
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CO`
**Use when:** Detecting unauthorized object creation — especially in system libraries
(library list attack indicator).

### DO — Delete Object
**Function:** `SYSTOOLS.AUDIT_JOURNAL_DO`
**Use when:** Detecting unauthorized object deletion or evidence destruction.

### OM — Object Move/Rename
**Function:** `SYSTOOLS.AUDIT_JOURNAL_OM`
**Use when:** Detecting rename attacks — objects renamed in system libraries.

### OR — Object Restored
**Function:** `SYSTOOLS.AUDIT_JOURNAL_OR`
**Use when:** Detecting unauthorized restore operations that could replace
legitimate objects.

### OW — Object Ownership Change
**Function:** `SYSTOOLS.AUDIT_JOURNAL_OW`
**Use when:** Tracking ownership transfers that could affect adopted authority chains.

## Command & Session Entry Types

### CD — Command String Audit
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CD`
**Use when:** Reviewing what CL commands were executed — especially security-sensitive
commands like ADDPFTRG, CHGUSRPRF, GRTOBJAUT.

### CV — Connection Verification
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CV`
**Use when:** Analyzing network authentication events — FTP, ODBC, DRDA connections.

### JS — Job Action Entries
**Function:** `SYSTOOLS.AUDIT_JOURNAL_JS`
**Use when:** Tracking job starts, ends, and session activity.

### SM — System Management Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_SM`
**Use when:** Detecting system configuration changes beyond system values.

### ST — Service Tools Usage
**Function:** `SYSTOOLS.AUDIT_JOURNAL_ST`
**Use when:** Detecting use of service tools (SST/DST) which provide low-level
system access.

## Additional Entry Types

| Function | Entry Type | Description |
|----------|-----------|-------------|
| AUDIT_JOURNAL_AU | AU | Attribute change — object attribute modifications |
| AUDIT_JOURNAL_CQ | CQ | CHGMSGQ operations — message queue security changes |
| AUDIT_JOURNAL_CU | CU | Cluster operations |
| AUDIT_JOURNAL_CY | CY | Cryptographic operations |
| AUDIT_JOURNAL_DI | DI | Directory server operations |
| AUDIT_JOURNAL_DS | DS | DST security operations |
| AUDIT_JOURNAL_EV | EV | Environment variable changes |
| AUDIT_JOURNAL_GR | GR | Generic record |
| AUDIT_JOURNAL_GS | GS | Socket operations |
| AUDIT_JOURNAL_IP | IP | Interprocess communication |
| AUDIT_JOURNAL_IR | IR | IP rules/filtering changes |
| AUDIT_JOURNAL_IS | IS | Internet security management |
| AUDIT_JOURNAL_KF | KF | Key ring file operations |
| AUDIT_JOURNAL_LD | LD | Link/unlink directory entries |
| AUDIT_JOURNAL_ML | ML | Office mail operations |
| AUDIT_JOURNAL_NA | NA | Network attribute changes |
| AUDIT_JOURNAL_ND | ND | APPN directory changes |
| AUDIT_JOURNAL_NE | NE | Endpoint changes |
| AUDIT_JOURNAL_PA | PA | Program adoption — adopted authority usage |
| AUDIT_JOURNAL_PG | PG | Primary group change |
| AUDIT_JOURNAL_PO | PO | Print output audit |
| AUDIT_JOURNAL_RA | RA | Authority change via RSTAUT |
| AUDIT_JOURNAL_RJ | RJ | Restore job description |
| AUDIT_JOURNAL_RO | RO | Restore authority for objects |
| AUDIT_JOURNAL_RP | RP | Restore user profile |
| AUDIT_JOURNAL_RQ | RQ | Restore message queue |
| AUDIT_JOURNAL_RU | RU | Restore authority for user profile |
| AUDIT_JOURNAL_RZ | RZ | Restore of user profile authority changes |
| AUDIT_JOURNAL_SE | SE | Subsystem/routing entry changes |
| AUDIT_JOURNAL_SF | SF | Spooled file actions |
| AUDIT_JOURNAL_SG | SG | ASP vary/configuration changes |
| AUDIT_JOURNAL_SK | SK | Socket connections |
| AUDIT_JOURNAL_SO | SO | Server security/auth events |
| AUDIT_JOURNAL_VA | VA | Validation list changes |
| AUDIT_JOURNAL_VO | VO | Verify object audit |
| AUDIT_JOURNAL_X0 | X0 | Network authentication (Kerberos) events |
| AUDIT_JOURNAL_XD | XD | Directory services audit |
| AUDIT_JOURNAL_YC | YC | DLO object changes |
| AUDIT_JOURNAL_YR | YR | DLO read operations |
| AUDIT_JOURNAL_ZC | ZC | IFS object changes |
| AUDIT_JOURNAL_ZR | ZR | IFS read operations |

## Investigation Playbooks

### Impersonation Investigation
1. Query `AUDIT_JOURNAL_PS` for profile swap events
2. Cross-reference with `AUDIT_JOURNAL_AF` for failed attempts before success
3. Check `AUDIT_JOURNAL_CD` for commands executed after the swap
4. Verify the swapped-to profile via `QSYS2.USER_INFO`

### Privilege Escalation Investigation
1. Query `AUDIT_JOURNAL_AP` for adopted authority usage
2. Cross-reference with `AUDIT_JOURNAL_CO` for trigger creation on those files
3. Check `AUDIT_JOURNAL_CA` for recent authority grants that enabled the path
4. Review `AUDIT_JOURNAL_CD` for ADDPFTRG command execution

### Configuration Drift Detection
1. Query `AUDIT_JOURNAL_SV` for system value changes
2. Check `AUDIT_JOURNAL_CP` for user profile modifications
3. Review `AUDIT_JOURNAL_CA` for authority changes
4. Compare current values against baseline via `QSYS2.SYSTEM_VALUE_INFO`
