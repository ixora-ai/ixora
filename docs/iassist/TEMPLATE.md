# {Category Name} Agent — iAssist SQL Services

> Copy this template for each new iAssist agent category.

## Overview

- **Agent ID:** `ibmi-{slug}`
- **Name:** IBM i {Category Name}
- **Domain:** {domain}
- **Learning Namespace:** `{namespace}`
- **Toolset:** `{slug}_management`
- **Service Category:** `{SERVICE_CATEGORY}` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services in this category:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = '{SERVICE_CATEGORY}'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools

| # | Tool Name | Source Service | SQL Type | Notes |
|---|-----------|---------------|----------|-------|
| 1 | `{tool_name}` | `{SCHEMA}.{SERVICE}` | VIEW / TABLE FUNCTION | |

### Not Curated (available via discovery + dynamic SQL)

- `{SCHEMA}.{SERVICE}` — Reason not curated (e.g., write operation, duplicate coverage)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('{SERVICE_CATEGORY}')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Files

| File | Purpose |
|------|---------|
| `tools/{slug}.yaml` | Curated tool definitions |
| `agents/{slug}_agent.py` | Agent + team member |
| `tests/test_{slug}_tools.py` | Tool-specific tests |
| `docs/iassist/{slug}.md` | This documentation |

## Usage Examples

```bash
# CLI
uv run python cli.py --agent {slug} --prompt "{example prompt}"

# Interactive REPL
uv run python cli.py --agent {slug}
```
