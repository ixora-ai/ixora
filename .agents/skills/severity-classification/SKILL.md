---
name: severity-classification
description: >
  Classify IBM i security findings by severity with context-aware checks. Load
  when: (1) rating severity of a finding, (2) deciding whether to upgrade or
  downgrade based on context, (3) detecting attack chains that escalate risk,
  (4) formatting a finding for output.
---

# Severity Classification

Classify security findings using context-aware criteria. Always apply context
checks before assigning severity — raw findings without context produce false positives.

## Quick Reference

| Level | When | Action Timeline |
|-------|------|----------------|
| CRITICAL | Exploitable escalation path, *PUBLIC *ALL on production, system library attack | Immediate |
| HIGH | *PUBLIC write/delete/update, adopted authority exposure, impersonation + spcaut | Within 1 week |
| MEDIUM | *PUBLIC read on sensitive data, excessive spcaut, missing audit config | Within 1 month |
| LOW | Default system values not hardened, informational CIS deviations | Best practice |

See `severity-criteria.md` for full criteria, context checks, escalation rules,
attack chain table, and false positive indicators.

## Key Escalation Rules

- Two or more HIGH findings forming an attack chain = escalate to CRITICAL
- Any finding involving *ALLOBJ profile + exploitable path = CRITICAL
- Disabled profile findings = keep at original severity (cannot be impersonated)

## Output Format

Use `finding-template.md` for consistent output structure — individual findings
and full assessment summary templates with field definitions.

## Reference Documentation

- [Severity Criteria](./references/severity-criteria.md) — Full criteria, context checks, escalation rules, and false positives
- [Finding Template](./references/finding-template.md) — Standardized output templates for findings and assessment reports
