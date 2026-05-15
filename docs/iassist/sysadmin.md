# SQL Services Explorer Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-sysadmin-agent`
- **Name:** IBM i SQL Services Explorer
- **Domain:** System Administration / Service Discovery
- **Learning Namespace:** `sysadmin`
- **Toolsets:** `sysadmin_discovery` + `sysadmin_browse` + `sysadmin_search` + `service_discovery`
- **Service Category:** Cross-category (meta agent for exploring ALL services)

## Architecture: Curated + Discovery

The sysadmin agent is the master discovery agent for IBM i SQL services:

1. **11 curated YAML tools** across 3 toolsets — browse, search, and explore all 369 SQL services across all 28 categories
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` (shared with all iAssist agents)
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

This agent does not focus on a single SERVICES_INFO category. Instead, it queries `QSYS2.SERVICES_INFO` itself to help users navigate the entire catalog of SQL services available on IBM i.

## Service Catalog

All 11 curated tools query `QSYS2.SERVICES_INFO` — the master catalog of IBM i SQL services.

### Curated Tools (11)

**sysadmin_discovery (4)**

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_service_categories` | `QSYS2.SERVICES_INFO` | VIEW | All service categories with counts |
| 2 | `count_services_by_schema` | `QSYS2.SERVICES_INFO` | VIEW | Service distribution by schema |
| 3 | `count_services_by_sql_object_type` | `QSYS2.SERVICES_INFO` | VIEW | Distribution by SQL object type |
| 4 | `list_categories_for_schema` | `QSYS2.SERVICES_INFO` | VIEW | Categories within a specific schema |

**sysadmin_browse (3)**

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 5 | `list_services_by_category` | `QSYS2.SERVICES_INFO` | VIEW | All services in a category |
| 6 | `list_services_by_schema` | `QSYS2.SERVICES_INFO` | VIEW | All services in a schema |
| 7 | `list_services_by_sql_object_type` | `QSYS2.SERVICES_INFO` | VIEW | Filter services by SQL object type |

**sysadmin_search (4)**

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 8 | `search_services_by_name` | `QSYS2.SERVICES_INFO` | VIEW | Search by service name keyword |
| 9 | `where_is_service` | `QSYS2.SERVICES_INFO` | VIEW | Locate a specific service |
| 10 | `search_examples_for_keyword` | `QSYS2.SERVICES_INFO` | VIEW | Find example SQL by keyword |
| 11 | `get_service_example` | `QSYS2.SERVICES_INFO` | VIEW | Full example SQL for a service |

### Not Curated (available via discovery + dynamic SQL)

- `QSYS2.SERVICES_INFO` columns not exposed by curated tools (e.g., `OBJECT_TYPE`, `SYSTEM_OBJECT_NAME`, `LATEST_DB2_GROUP_LEVEL`) are accessible via dynamic SQL.
- Any service discovered through the catalog can be executed directly using `validate_query` → `execute_sql`.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services(...)` for additional category-scoped lookups
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. List categories
   list_service_categories → list_categories_for_schema

2. Browse by category or schema
   list_services_by_category → list_services_by_schema → list_services_by_sql_object_type

3. Search by name or keyword
   search_services_by_name → where_is_service

4. Get examples
   search_examples_for_keyword → get_service_example

5. Execute via dynamic SQL
   validate_query → execute_sql (run discovered service examples directly)
```

## Files

| File | Purpose |
|------|---------|
| `tools/sys-admin.yaml` | 11 curated tool definitions (3 toolsets) |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/sysadmin_agent.py` | Agent + team member |
| `docs/iassist/sysadmin.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent sysadmin --prompt "What categories of SQL services are available on this system?"

# Interactive REPL
uv run python cli.py --agent sysadmin

# Schema exploration
uv run python cli.py --agent sysadmin --prompt "How many services are in the QSYS2 schema? Show me the categories."

# Service lookup
uv run python cli.py --agent sysadmin --prompt "Where is the ACTIVE_JOB_INFO service and show me its example SQL?"

# Discovery test
uv run python cli.py --agent sysadmin --prompt "Search for any services related to security"
```
