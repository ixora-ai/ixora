---
name: attack-vector-scanning
description: >
  Reference for the 10 IBM i security attack vectors with scanning tools and
  remediation. Load when: (1) scanning for specific vulnerabilities by vector
  ID, (2) verifying assessment coverage across all 10 vectors, (3) looking up
  remediation commands for a finding.
---

# Attack Vector Scanning

There are 10 known attack vectors on IBM i. Each maps to a dedicated MCP tool.
A complete security assessment must scan all 10 — partial scans miss attack chains.

## Quick Reference

| # | Vector ID | MCP Tool | Default Severity |
|---|-----------|----------|-----------------|
| 1 | trigger_attack | `list_db_files_exposed_to_trigger_attack` | CRITICAL |
| 2 | rename_attack | `list_files_exposed_to_rename_attack` | CRITICAL |
| 3 | library_list_attack | `list_system_libraries_allowing_table_creation` | CRITICAL |
| 4 | adopted_authority | `list_adopted_authority_programs_with_public_access` | HIGH |
| 5 | impersonation | `list_user_profiles_vulnerable_to_impersonation` | HIGH |
| 6 | public_read | `list_db_files_readable_by_any_user` | MEDIUM |
| 7 | public_write | `list_db_files_writable_by_any_user` | HIGH |
| 8 | public_delete | `list_db_files_deletable_by_any_user` | HIGH |
| 9 | public_update | `list_db_files_updatable_by_any_user` | HIGH |
| 10 | command_authority | `list_public_authority_on_attack_vector_commands` | HIGH |

## Scanning Workflow

1. Call `introspect_security` with category="all" for baseline context
2. For each vector, call the corresponding MCP tool
3. Record raw results (counts, object names, authority levels)
4. Call `save_finding` for each significant result
5. Present structured data report organized by vector

See `vector-details.md` for CWE mappings and authority chains per vector.
See `gotchas.md` for common false positives and misinterpretations.
See `remediation-commands.md` for GRTOBJAUT/CHGPGM commands by vector.

## Reference Documentation

- [Vector Details](./references/vector-details.md) — CWE, authority chain, and description for all 10 vectors
- [Gotchas](./references/gotchas.md) — Common false positives and gotchas organized by vector ID
- [Remediation Commands](./references/remediation-commands.md) — CL commands for remediating each vector
