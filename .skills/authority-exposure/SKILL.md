---
name: authority-exposure
description: >
  Investigation procedures for IBM i authority exposure. Load when:
  (1) checking what's exposed to *PUBLIC, (2) investigating library list
  security or search path vulnerabilities, (3) assessing impersonation risk
  on user profiles, (4) analyzing limited capabilities effectiveness.
---

# Authority & Access Exposure

Procedures for detecting *PUBLIC authority exposure across libraries, user profiles,
and database files. These investigations answer: "What is exposed to any user on
the system?"

## Quick Dispatch

| Domain | Toolset | Key Tool |
|--------|---------|----------|
| Library List Security | `library_list_all` | `find_vulnerable_libraries` |
| User Profile & Impersonation | `security_all` | `list_user_profiles_vulnerable_to_impersonation` |
| Limited Capabilities Bypass | `security_all` | `users_with_limited_capabilities` |
| Public Authority on DB Files | `security_all` | `list_db_files_*_by_any_user` (4 variants) |

Load `exposure-procedures.md` for full investigation steps per domain.

## Critical Gotchas

- *PUBLIC with *ADD or *CHANGE on system libraries = CWE-426 search path attack.
  *ADD on QSYS itself is the highest-severity case.
- Even disabled profiles with *USE *PUBLIC are exploitable for impersonation if
  the password is set — service accounts should have PASSWORD(*NOPWD).
- Limited capabilities provides a false sense of security — it only restricts the
  CL command line, NOT SQL-based interfaces or API access.
- Files exposed to both *PUBLIC update AND trigger attack = CRITICAL compound risk.

## Destructive Tools

- `execute_impersonation_lockdown` sets *PUBLIC to *EXCLUDE on vulnerable
  profiles, but as a write tool (readOnlyHint=false) it cannot be invoked via
  `run_tool`. Always run `generate_impersonation_lockdown_commands` first for
  admin review, then apply the generated GRTOBJAUT commands through `run_cl`,
  which enforces confirmation.

## Reference Documentation

- [Exposure Procedures](./references/exposure-procedures.md) — Full investigation procedures for all 4 domains
- [Authority Chain Reference](./references/authority-chain-reference.md) — Authority requirements table, IBM i 7.6 protection, excluded profiles
