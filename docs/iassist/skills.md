# Management Skills Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-skills`
- **Name:** IBM i Management Skills
- **Domain:** Cross-domain / Skills
- **Learning Namespace:** N/A
- **Toolsets:** `service_discovery` + SQL tools only (no domain-specific curated tools)
- **Service Category:** Cross-category (can discover any SERVICES_INFO category)

## Architecture: Curated + Discovery

The skills agent is a special meta-agent that combines Agno Skills with SQL capabilities:

1. **No curated YAML tools** — relies on Agno `LocalSkills` loaded from a YAML directory for structured, repeatable tasks
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` across all categories as an escape hatch
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Skills-first precedence**: select skill → execute workflow → discovery → custom SQL

Unlike other iAssist agents, this agent does not curate domain-specific tools from a single SERVICES_INFO category. Instead, it loads management skills from `app/.agents/skills/` and uses service discovery + SQL tools as its fallback for ad-hoc queries.

## Service Catalog

No curated tools from `QSYS2.SERVICES_INFO`. The agent accesses all 369 services across all 28 categories through service discovery and dynamic SQL.

### Curated Tools (0)

This agent has no curated YAML tools. Its primary interface is through Agno Skills.

### Not Curated (available via discovery + dynamic SQL)

- All services across all categories are available through `list_sql_services(...)` and dynamic SQL execution.

## Tool Precedence

1. **Agno Skills** — structured, repeatable management workflows loaded from YAML
2. **Service discovery** — `list_sql_services(...)` for any category
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Select skill
   Browse available management skills from the loaded YAML directory

2. Execute structured workflow
   Follow the skill's defined steps and parameters

3. Use discovery for ad-hoc queries
   list_sql_services(...) when skills don't cover the request

4. Dynamic SQL as fallback
   validate_query → execute_sql for custom data retrieval
```

## Files

| File | Purpose |
|------|---------|
| `agents/skills_agent.py` | Agent + team member |
| `app/.agents/skills/` | YAML skill definitions directory |
| `docs/iassist/skills.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent skills --prompt "Show me the available management skills."

# Interactive REPL
uv run python cli.py --agent skills

# Ad-hoc SQL query
uv run python cli.py --agent skills --prompt "What tables are available in the QIWS schema?"
```
