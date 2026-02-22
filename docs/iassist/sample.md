# Sample Database Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-sample`
- **Name:** IBM i Sample Database
- **Domain:** Database / Education
- **Learning Namespace:** `sample`
- **Toolsets:** `sample_all` + `service_discovery`
- **Service Category:** N/A (uses SAMPLE schema, not a SERVICES_INFO category)

## Architecture: Curated + Discovery

The sample agent follows the iAssist factory pattern adapted for the IBM SAMPLE schema:

1. **8 curated YAML tools** — read-only operations against the SAMPLE schema tables (EMPLOYEE, DEPARTMENT, EMP_ACT, etc.)
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for ad-hoc exploration beyond the SAMPLE schema
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

This is a demo/educational agent using IBM's standard SAMPLE schema. It showcases query patterns, parameter types, and data analysis techniques that users can adapt to their own databases.

## Service Catalog

The SAMPLE schema is not a `QSYS2.SERVICES_INFO` category — it is IBM's standard demonstration database containing employee, department, and project data. All 8 tools query SAMPLE schema tables directly.

### Curated Tools (8)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_employee_details` | `SAMPLE.EMPLOYEE` | TABLE | Comprehensive employee info with department and manager |
| 2 | `find_employees_by_department` | `SAMPLE.EMPLOYEE` | TABLE | Employees filtered by department ID |
| 3 | `find_employees_by_job` | `SAMPLE.EMPLOYEE` | TABLE | Employees filtered by job title |
| 4 | `search_employees` | `SAMPLE.EMPLOYEE` | TABLE | Partial name matching with pagination |
| 5 | `get_employee_projects` | `SAMPLE.EMP_ACT` | TABLE | Project assignments for an employee |
| 6 | `find_project_team_members` | `SAMPLE.EMP_ACT` | TABLE | Team members across projects (array parameter) |
| 7 | `get_department_salary_stats` | `SAMPLE.EMPLOYEE` | TABLE | Aggregate salary metrics by department |
| 8 | `calculate_employee_bonus` | `SAMPLE.EMPLOYEE` | TABLE | Calculated bonus amounts based on performance multiplier |

### Not Curated (available via discovery + dynamic SQL)

- **SAMPLE.DEPARTMENT** — Joinable via curated tools; direct queries available through dynamic SQL.
- **SAMPLE.PROJECT** — Project details accessible via `get_employee_projects`; standalone queries via dynamic SQL.
- **SAMPLE.PROJACT / SAMPLE.ACT** — Activity details joined in project tools; raw access via dynamic SQL.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services(...)` for services beyond the SAMPLE schema
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Look up employees
   get_employee_details → search_employees

2. Explore departments
   find_employees_by_department → find_employees_by_job

3. Check projects
   get_employee_projects → find_project_team_members

4. Analyze salaries
   get_department_salary_stats → calculate_employee_bonus

5. Demonstrate SQL patterns
   Explain SQL concepts, JOIN patterns, and IBM i syntax as queries execute
```

## Files

| File | Purpose |
|------|---------|
| `tools/employee-info.yaml` | 8 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/sample_data_agent.py` | Agent + team member |
| `docs/iassist/sample.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent sample --prompt "Show me the employees in the SAMPLE database."

# Interactive REPL
uv run python cli.py --agent sample

# Department exploration
uv run python cli.py --agent sample --prompt "What are the salary statistics for each department?"

# Project tracking
uv run python cli.py --agent sample --prompt "Who is working on project MA2100?"
```
