# Audit Journal Entry Types

Complete reference for SYSTOOLS.AUDIT_JOURNAL_* table functions.

## High-Priority Entry Types

### AF — Authority Failures
**Function:** `SYSTOOLS.AUDIT_JOURNAL_AF`
**Use when:** Investigating brute force attempts, unauthorized access patterns,
or verifying that authority restrictions are working.

### PS — Profile Swap Events
**Function:** `SYSTOOLS.AUDIT_JOURNAL_PS`
**Use when:** Detecting impersonation attacks. Profile swaps are the mechanism
for identity takeover on IBM i.

### SV — System Value Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_SV`
**Use when:** Detecting security configuration drift. Changes to QSECURITY,
QAUDCTL, QAUDLVL, or QCRTAUT are critical security events.

### PW — Password Events
**Function:** `SYSTOOLS.AUDIT_JOURNAL_PW`
**Use when:** Investigating sign-on failures, password changes, or account
lockout patterns.

### CA — Authority Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CA`
**Use when:** Tracking GRTOBJAUT/RVKOBJAUT operations. Detect unauthorized
authority grants or revocations.

### CP — User Profile Changes
**Function:** `SYSTOOLS.AUDIT_JOURNAL_CP`
**Use when:** Tracking CHGUSRPRF operations — special authority grants, status
changes, group profile modifications.

### AP — Adopted Authority Usage
**Function:** `SYSTOOLS.AUDIT_JOURNAL_AP`
**Use when:** Identifying which programs are running under adopted authority and
how frequently. Essential for adopted authority risk assessment.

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
