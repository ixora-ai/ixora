# Finding Output Template

Use these templates to produce consistent, structured output for security findings.

## Individual Finding

```
### [SEVERITY] — [Finding Title]

- **Vector ID:** [one of the 10 vector IDs, e.g. trigger_attack]
- **CWE:** [CWE-xxx]
- **Affected Objects:** [count and representative sample]
- **Impact:** [business impact description]
- **Context Checks Applied:** [which checks confirmed this severity]
- **Compliance:** [CIS x.x | NIST AC-x | PCI DSS x.x]
- **Remediation:** [specific CL commands]
- **Cross-References:** [related findings that form attack chains]
```

## Assessment Summary

```
## Executive Summary

[1-2 paragraphs covering scope, key risks, and overall posture]

Total Findings: X CRITICAL, Y HIGH, Z MEDIUM, W LOW

## Attack Chains Detected

[List compound patterns found, with component findings]

## Findings by Severity

### CRITICAL
[Individual findings using the template above]

### HIGH
[Individual findings]

### MEDIUM
[Individual findings]

### LOW
[Individual findings]

## Compliance Summary

| Framework | Section | Status | Findings |
|-----------|---------|--------|----------|
| CIS IBM i | x.x | Pass/Fail | [count] |
| NIST 800-53 | AC-x | Pass/Fail | [count] |
| PCI DSS | x.x | Pass/Fail | [count] |

## Security Posture Rating

[CRITICAL / POOR / FAIR / GOOD / EXCELLENT]

Based on: [summary of key factors]
```
