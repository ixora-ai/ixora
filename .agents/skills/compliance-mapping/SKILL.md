---
name: compliance-mapping
description: >
  Map IBM i security findings to compliance framework controls. Load when:
  (1) producing compliance reports, (2) mapping findings to CIS, NIST, or
  PCI DSS controls, (3) verifying assessment coverage against a regulatory
  framework.
---

# Compliance Mapping

Map every security finding to the relevant compliance controls. Use this skill
when writing the compliance section of a security assessment report.

## Supported Frameworks

| Framework | Scope |
|-----------|-------|
| CIS IBM i Benchmark v1.0 | 5 sections: Initial Setup, System Values, Network, Users, Objects |
| NIST SP 800-53 Rev. 5 | 6 control families: AC, AU, CM, IA, SC, SI |
| PCI DSS v4.0 | 7 requirements: 2.2, 5.2, 6.4, 7.1, 7.2, 8.1, 10.1 |

See `framework-controls.md` for full section/control/requirement details.
See `vector-compliance-map.md` for the mapping table (10 vectors to 3 frameworks).

## Reference Documentation

- [Framework Controls](./references/framework-controls.md) — CIS, NIST, and PCI DSS control details
- [Vector Compliance Map](./references/vector-compliance-map.md) — Attack vector to compliance mapping table
