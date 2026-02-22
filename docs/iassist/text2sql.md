# Text-to-SQL Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-text2sql`
- **Name:** IBM i Text-to-SQL
- **Domain:** Database / SQL
- **Learning Namespace:** `sql`
- **Toolsets:** `text2sql` + `service_discovery`
- **Service Category:** Cross-category (meta agent — translates natural language to SQL for any schema)

## Architecture: Curated + Discovery

The text2sql agent follows a distinct variant of the iAssist pattern. Rather than curating tools from a single `SERVICES_INFO` category, it acts as a meta agent whose MCP-native tools can reach any service or schema:

1. **4 curated MCP-native tools** — schema exploration, validation, and execution primitives
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` across all categories
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

> **Note:** The text2sql toolset uses MCP-native tools rather than `SERVICES_INFO` services directly. Its SQL_TOOLS (`execute_sql`, `validate_query`, `describe_sql_object`) can reach any service across all categories.

## Service Catalog

This is a cross-category meta agent. It does not map to a single `SERVICES_INFO` category. Instead, it provides general-purpose SQL tools that work against any schema.

### Curated Tools (4)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_tables_in_schema` | MCP native | TABLE | List tables/views in a schema with row counts |
| 2 | `validate_query` | MCP native | PROCEDURE | Validate SQL syntax before execution |
| 3 | `sample_rows` | MCP native | TABLE FUNCTION | Generate sample query for a table |
| 4 | `get_table_statistics` | MCP native | TABLE | Table statistics overview |

### Not Curated (available via discovery + dynamic SQL)

- This is a meta agent — its SQL_TOOLS (`execute_sql`, `validate_query`, `describe_sql_object`) can reach any service across all `SERVICES_INFO` categories.
- Any `QSYS2.SERVICES_INFO` service can be discovered and executed dynamically through the text2sql pipeline.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('{CATEGORY}')` for any category
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Schema discovery
   list_tables_in_schema → understand available objects

2. Table exploration
   sample_rows → get_table_statistics → understand data shape

3. Query planning
   Translate natural language to SQL

4. Validation
   validate_query → check syntax before execution

5. Execution
   execute_sql → return results

6. Presentation
   Format and explain results to user
```

## Files

| File | Purpose |
|------|---------|
| `tools/text2sql.yaml` | 4 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/text2sql_agent.py` | Agent + team member |
| `docs/iassist/text2sql.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent text2sql --prompt "What tables are available in the QIWS schema?"

# Interactive REPL
uv run python cli.py --agent text2sql

# Natural language query
uv run python cli.py --agent text2sql --prompt "Show me the top 10 customers by order total"

# Cross-schema exploration
uv run python cli.py --agent text2sql --prompt "What schemas have tables with more than 1000 rows?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
