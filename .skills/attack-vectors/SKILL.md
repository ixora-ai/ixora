---
name: attack-vectors
description: >
  Procedures for investigating IBM i privilege escalation attacks. Load when:
  (1) investigating trigger attacks, rename attacks, or adopted authority
  exploitation, (2) correlating authority exposure with exploitable attack paths,
  (3) assessing compound attack chains that escalate individual findings.
---

# Attack Vectors & Privilege Escalation

Procedures for investigating how authority weaknesses chain into active
privilege escalation. These investigations answer: "How can an attacker
use these exposures to gain elevated access?"

## Quick Dispatch

| Vector | MCP Tool | Severity |
|--------|----------|----------|
| Trigger Attack | `list_db_files_exposed_to_trigger_attack` | CRITICAL |
| Rename Attack | `list_files_exposed_to_rename_attack` | CRITICAL |
| Adopted Authority | `list_adopted_authority_programs_with_public_access` | HIGH-CRITICAL |
| Command Authority | `list_public_authority_on_attack_vector_commands` | HIGH |

Load `attack-procedures.md` for full investigation steps per vector.

## Critical Gotchas

- NAMING(*SQL) defaults USRPRF(*OWNER) for BOTH static AND dynamic SQL — many
  programs adopt authority unknowingly. Always check DYNUSRPRF settings.
- Trigger programs execute under the adopted authority of the *accessing* program,
  NOT the trigger creator — this is the core escalation mechanism.
- Rename attack creates a view that looks identical to the original table. Even
  read-only access triggers malicious code in the WHERE clause.
- Heritage Navigator is known to be exposed to trigger attacks.

## Compound Risk Patterns

Watch for combinations that escalate severity. See `compound-risk-patterns.md`
for the 6 named chains (Identity Takeover, Library List + Trigger, Trigger +
Adopted Authority, Rename + View Substitution, SQL Injection + Command Execution,
Service Account Exposure).

When you detect a compound pattern, call it out explicitly and escalate severity.

## Reference Documentation

- [Attack Procedures](./references/attack-procedures.md) — Full investigation procedures for all 4 attack vectors
- [Compound Risk Patterns](./references/compound-risk-patterns.md) — 6 escalation chains with cross-references
- [SQL Examples](./references/attack-vectors.sql) — Working SQL for DYNUSRPRF analysis, trigger detection, command audit
