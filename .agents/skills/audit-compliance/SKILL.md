---
name: audit-compliance
description: >
  Procedures for assessing IBM i audit infrastructure and compliance posture.
  Load when: (1) checking audit journal health and receiver management,
  (2) evaluating PTF currency for security fixes, (3) detecting SQL
  obfuscation risks, (4) mapping findings to CIS/NIST/PCI frameworks.
---

# Audit & Compliance Assessment

Procedures for evaluating the health of IBM i's auditing infrastructure,
PTF currency, SQL obfuscation risks, and compliance posture against
CIS IBM i Benchmark, NIST SP 800-53, and PCI DSS.

## Quick Dispatch

| Check | Method | Key Table |
|-------|--------|-----------|
| Audit journal status | Ad-hoc SQL | QSYS2.JOURNAL_INFO |
| Journal receivers | `list_journal_receivers` | QSYS2.JOURNAL_RECEIVER_INFO |
| Journaled objects | `list_journaled_objects` | QSYS2.JOURNALED_OBJECTS_INFO |
| PTF group currency | `check_ptf_currency` | QSYS2.GROUP_PTF_CURRENCY |
| Outdated PTF groups | `list_outdated_ptf_groups` | QSYS2.GROUP_PTF_CURRENCY |
| Wrapped procedures | `introspect_security("wrapped_procedures")` | QSYS2.SYSROUTINES |
| Audit system values | `introspect_security("audit")` | QSYS2.SYSTEM_VALUE_INFO |

## Investigation Procedures

### 1. Audit Journal Health (QAUDJRN)

The security audit journal QAUDJRN must be active with an attached
receiver that is not full. If QAUDJRN is not active, ALL security
events go unrecorded.

**Step 1:** Check audit system values:
```
Call: introspect_security("audit")
Execute returned SQL via execute_sql
```

**Step 2:** Check QAUDJRN status:
```sql
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_STATE,
       ATTACHED_JOURNAL_RECEIVER_NAME,
       ATTACHED_JOURNAL_RECEIVER_LIBRARY
FROM QSYS2.JOURNAL_INFO
WHERE JOURNAL_NAME = 'QAUDJRN'
  AND JOURNAL_LIBRARY = 'QSYS'
FETCH FIRST 1 ROWS ONLY
```

**Step 3:** Check attached receiver capacity:
```sql
SELECT JOURNAL_RECEIVER_NAME, JOURNAL_RECEIVER_LIBRARY,
       ATTACH_TIMESTAMP, DETACH_TIMESTAMP, STATUS,
       SIZE AS RECEIVER_SIZE_BYTES
FROM QSYS2.JOURNAL_RECEIVER_INFO
WHERE JOURNAL_NAME = 'QAUDJRN'
  AND JOURNAL_LIBRARY = 'QSYS'
  AND STATUS = 'ATTACHED'
FETCH FIRST 1 ROWS ONLY
```

**Severity:**
- CRITICAL if QAUDCTL = *NONE (auditing disabled entirely)
- CRITICAL if QAUDJRN does not exist or is inactive
- HIGH if QAUDLVL is missing security-relevant entry types
  (*AUTFAIL, *SECURITY, *PGMFAIL, *SAVSEC recommended minimum)
- MEDIUM if receiver is >1GB (risk of filling and stopping audit)

### 2. Journal Receiver Management

Detached receivers consuming storage indicate poor lifecycle management.
Old receivers should be saved and deleted per retention policy.

**Step:** `list_journal_receivers`

Check for:
- Detached receivers older than retention period
- Very large receivers (>2GB)
- Gaps in receiver chain (missing sequence numbers)

**Severity:**
- MEDIUM if >10 detached receivers for QAUDJRN
- LOW if detached receivers exist but are within retention window

### 3. PTF Currency Assessment

Security group PTFs contain critical vulnerability fixes. Outdated
PTF groups indicate unpatched security vulnerabilities.

**Step 1:** `check_ptf_currency` — overall PTF group status
**Step 2:** `list_outdated_ptf_groups` — groups behind current level

**Critical security PTF groups:**
- SF99xxx (cumulative PTF packages)
- Security-related technology refresh PTFs
- Database group PTFs (contain SQL injection fixes)
- HTTP server group PTFs (contain web vulnerability fixes)

**Severity:**
- HIGH if security PTF groups are >2 levels behind
- MEDIUM if any PTF groups are >1 level behind
- INFO if all groups are current

### 4. SQL Obfuscation Detection

Wrapped (obfuscated) SQL procedures may hide malicious logic.
Legitimate uses include IP protection, but unexpected wrapped
procedures in user schemas warrant investigation.

**Step:** `introspect_security("wrapped_procedures")`
Execute returned SQL via `execute_sql`.

Check for:
- Wrapped procedures in non-IBM schemas (QSYS, QSYS2, SYSTOOLS are expected)
- Recently created wrapped procedures (created after last security review)
- Wrapped procedures owned by non-DBA profiles

**Severity:**
- HIGH if wrapped procedures exist in user schemas and were not
  previously documented
- MEDIUM if wrapped procedures exist but are from known vendors
- INFO if only IBM system procedures are wrapped

### 5. Compliance Posture Mapping

After gathering all findings, map them to compliance frameworks.

**CIS IBM i Benchmark v1.0 key sections:**
- 1.x Initial Setup — OS currency, PTF status
- 2.x System Values — QSECURITY, QPWDLVL, QAUDCTL, QCRTAUT
- 3.x Network — Telnet, FTP, DDM, exit programs
- 4.x User Management — profiles, passwords, groups, special authorities
- 5.x Object Security — adopted authority, library list, commands

**NIST SP 800-53 key families:**
- AC (Access Control), AU (Audit), CM (Configuration Management),
  IA (Identification & Authentication), SI (System Integrity)

**PCI DSS v4.0 key requirements:**
- 2.2 (system config), 7.1-7.2 (access), 8.1 (auth), 10.1 (audit logging)

## Gotchas

- `QSYS2.JOURNAL_INFO` may not have all columns on older TR levels.
  Always call `describe_sql_object` first.
- PTF currency data (`QSYS2.GROUP_PTF_CURRENCY`) requires internet
  connectivity on the IBM i to check against IBM's PTF database.
  If the system is air-gapped, this view may return stale data.
- QAUDJRN must have QAUDCTL set to *AUDLVL AND appropriate QAUDLVL
  entries — having the journal without the system values means nothing
  is actually being recorded.
- Wrapped procedure detection has false positives from vendor software —
  always cross-reference with known application inventories.
