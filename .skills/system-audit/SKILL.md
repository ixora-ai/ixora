---
name: system-audit
description: >
  System security baseline assessment and code-level vulnerability detection.
  Load when: (1) checking system configuration (QSECURITY, QAUDCTL, password
  policy), (2) investigating SQL injection vulnerabilities, (3) reviewing
  wrapped/obfuscated SQL PL code.
---

# System Audit & Code Inspection

Procedures for assessing system security configuration and detecting
code-level vulnerabilities. These investigations answer: "Is the system
configured securely?" and "Is the application code safe?"

## Quick Dispatch

| Domain | Tool | Reference |
|--------|------|-----------|
| System Security Baseline | `introspect_security` | `baseline-thresholds.md` |
| SQL Injection Detection | `validate_and_run_sql` (ad-hoc) | `sql-injection-detection.md` |
| SQL PL Obfuscation | `introspect_security` (wrapped_procedures) | `obfuscation-analysis.md` |

## Investigation Flow

1. Call `introspect_security` with the relevant category
2. Execute the returned SQL via `validate_and_run_sql` to gather the data
3. Interpret results against baseline thresholds (see `baseline-thresholds.md`)

## Tool Availability Note

`introspect_security` and `validate_and_run_sql` are available to the security
agent but are **not** part of the standard security toolsets (`security_all`,
etc.). `introspect_security` is a built-in Python tool that returns SQL recipes.
`validate_and_run_sql` is the built-in ad-hoc SQL tool — it validates the
statement, then runs it under a confirmation gate. The named toolset tools are
reached through the catalog workflow: `describe_tool(name)` for the schema, then
`run_tool(name, params)` to execute.

## Critical Gotchas

- NAMING(*SQL) defaults DYNUSRPRF=*OWNER — injected SQL runs under the procedure
  owner's authority, not the caller's.
- QTEMP objects are per-job and invisible across jobs — check for procedures that
  build SQL from QTEMP tables, as these cannot be inspected externally.
- There is no `parse_statement` MCP tool. To analyze suspicious SQL for injection
  patterns, use `validate_and_run_sql` with `qsys2.parse_statement()` as a SQL
  table function (e.g., `SELECT * FROM TABLE(qsys2.parse_statement('...'))`).
- `qsys2.qcmdexc` embedded in SELECT or WHERE clauses is the primary IBM i SQL
  injection vector — even SELECT-only access can execute CL commands.
- Wrapped procedures are legitimate for IP protection — not all are malicious.
  Focus on non-system libraries with recent creation dates.

## Reference Documentation

- [Baseline Thresholds](./references/baseline-thresholds.md) — System value recommendations and introspect_security categories
- [SQL Injection Detection](./references/sql-injection-detection.md) — Three injection surfaces with investigation procedures
- [Obfuscation Analysis](./references/obfuscation-analysis.md) — Wrapped procedure investigation procedure
- [SQL Examples](./references/system-audit.sql) — Working SQL for baseline checks, qsys2.parse_statement() usage, and audit prerequisites
