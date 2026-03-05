---
name: severity-classification
description: >
  Classify IBM i security findings by severity (CRITICAL/HIGH/MEDIUM/LOW) with
  context-aware checks and escalation rules for attack chains. Use when rating
  the severity of a finding, deciding whether to upgrade or downgrade a rating,
  or detecting attack chains that escalate combined risk.
---

# Severity Classification

Classify security findings using the criteria below. Always apply context checks
before assigning a severity level — raw findings without context produce false positives.

## CRITICAL — Immediate Action Required

**Criteria:**
- Actively exploitable privilege escalation path
- Chain of vulnerabilities leading to *ALLOBJ equivalent access
- *PUBLIC *ALL on production data files
- System library vulnerable to search path attack

**Context checks (before assigning):**
- Is the vulnerable profile enabled? (disabled = downgrade to HIGH)
- Is the file in a production schema? (test schemas = downgrade)
- Is the command actually accessible via the user's library list?

## HIGH — Action Within 1 Week

**Criteria:**
- *PUBLIC write/delete/update on business data
- Adopted authority programs with *PUBLIC *USE
- Impersonation-vulnerable profiles with special authorities
- Attack-vector commands with *PUBLIC *USE

**Context checks:**
- How many users can actually reach this object?
- Is there a compensating control (exit program, journal auditing)?
- Is the program actively called or legacy/unused?

## MEDIUM — Action Within 1 Month

**Criteria:**
- *PUBLIC read access on sensitive data
- Excessive special authorities on service accounts
- Missing audit configuration for security events
- Non-standard password policy settings

**Context checks:**
- What is the data classification?
- Is the account used interactively or only by batch?
- Are compensating detective controls in place?

## LOW — Informational / Best Practice

**Criteria:**
- Default system values not hardened
- Informational deviation from CIS benchmark
- *PUBLIC *USE on non-sensitive utility files
- Missing optional audit journal entries

**Context checks:**
- Does the deviation actually increase risk in this environment?
- Is there a documented business justification?

## Escalation Rules

These rules override individual finding severity when multiple findings combine:

- Two or more HIGH findings that form an attack chain = escalate chain to CRITICAL
- Any finding involving *ALLOBJ profile + exploitable path = CRITICAL
- Disabled profile findings that enable other exploits = keep at original severity

## Common Attack Chains

| Chain | Components | Escalated Severity |
|-------|-----------|-------------------|
| Trigger privilege escalation | trigger_attack + adopted_authority | CRITICAL |
| Library list code injection | library_list_attack + command_authority | CRITICAL |
| Identity takeover | impersonation + special authority profile | CRITICAL |
| Data exfiltration | public_read + SAVOBJ/SAVLIB command access | HIGH |
| Persistent backdoor | command_authority (ADDPFTRG) + public_write | CRITICAL |

## False Positive Indicators

Before finalizing severity, check for these common false positives:

- **Disabled profiles flagged CRITICAL**: A disabled profile cannot be used for
  impersonation. Downgrade to HIGH unless it owns objects used by triggers.
- **System files flagged as exposed**: QSYS2/QSYS files with *PUBLIC access are
  normal IBM i behavior. These are not security findings.
- **Test/development schemas**: Files in test libraries are lower risk than
  production. Check if the schema context was considered.
- **Compensating controls ignored**: If auditing is enabled for a vector, the
  effective risk may be lower than the raw finding suggests.
