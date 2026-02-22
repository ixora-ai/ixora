# PTF Management Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-ptf-management`
- **Name:** IBM i PTF Management
- **Domain:** PTF / Patch Management
- **Learning Namespace:** `ptf`
- **Toolsets:** `ptf_management` + `service_discovery`
- **Service Category:** `PTF` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The PTF management agent follows the iAssist factory pattern:

1. **6 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the PTF category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

8 services exist in the PTF category. We curate 6 as read-only tools.

### Curated Tools (6)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `check_ptf_currency` | `SYSTOOLS.GROUP_PTF_CURRENCY` | VIEW | PTF group currency status |
| 2 | `list_outdated_ptf_groups` | `SYSTOOLS.GROUP_PTF_CURRENCY` | VIEW | Groups with updates available |
| 3 | `get_ptf_group_details` | `QSYS2.GROUP_PTF_INFO` | VIEW | Detailed PTF group information |
| 4 | `list_installed_ptf_groups` | `QSYS2.GROUP_PTF_INFO` | VIEW | All installed PTF groups |
| 5 | `summarize_ptf_status` | `SYSTOOLS.GROUP_PTF_CURRENCY` | VIEW | High-level PTF health summary |
| 6 | `find_critical_ptf_updates` | `SYSTOOLS.GROUP_PTF_CURRENCY` | VIEW | Groups significantly behind |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.PTF_INFO** — Individual PTF details (applied, superseded, status)
- **QSYS2.COVER_LETTER_INFO** — PTF cover letter text and instructions

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('PTF')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Summarize PTF status
   summarize_ptf_status

2. Check currency
   check_ptf_currency

3. Find critical updates
   find_critical_ptf_updates

4. List outdated groups
   list_outdated_ptf_groups

5. Get group details
   get_ptf_group_details

6. Review installed groups
   list_installed_ptf_groups

7. Advanced operations
   list_sql_services('PTF') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/ptf_tools.yaml` | 6 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/ptf_agent.py` | Agent + team member |
| `docs/iassist/ptf.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent ptf --prompt "What is the PTF status of this system? Are there any critical updates needed?"

# Interactive REPL
uv run python cli.py --agent ptf

# Discovery test
uv run python cli.py --agent ptf --prompt "What other PTF services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
