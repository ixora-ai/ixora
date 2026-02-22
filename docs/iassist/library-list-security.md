# Library List Security Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-library-list-ops`
- **Name:** IBM i Library List Security
- **Domain:** Security (library list analysis)
- **Learning Namespace:** `security`
- **Toolsets:** `library_list_all` + `service_discovery`
- **Service Category:** `LIBRARIAN` (5 services) + `SECURITY` (22 services) — cross-category

## Architecture: Curated + Discovery

The library list security agent follows the iAssist factory pattern:

1. **8 curated YAML tools** — library list configuration, vulnerability scanning, and security analysis
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for LIBRARIAN and SECURITY categories
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **ReasoningTools** — structured reasoning for complex security analysis
5. **Instructions with precedence**: curated tools → discovery → custom SQL

This agent specializes in detecting 'Uncontrolled Search Path Element' attacks (CWE-427) on IBM i systems.

## Service Catalog

27 services across LIBRARIAN (5) and SECURITY (22) categories. We curate 8 as read-only tools.

### Curated Tools (8)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_system_library_list_config` | `QSYS2.SYSTEM_VALUE_INFO` | VIEW | Review QSYSLIBL system value |
| 2 | `get_user_library_list_config` | `QSYS2.SYSTEM_VALUE_INFO` | VIEW | Review QUSRLIBL system value |
| 3 | `get_system_library_list_details` | Derived | VIEW | Detailed system library info |
| 4 | `get_complete_library_list` | Derived | VIEW | Full library list hierarchy |
| 5 | `check_chgsyslibl_security` | Derived | VIEW | Verify CHGSYSLIBL command security |
| 6 | `analyze_library_list_security` | Derived | VIEW | Comprehensive library list security analysis |
| 7 | `find_vulnerable_libraries` | Derived | VIEW | Libraries with excessive authority |
| 8 | `check_library_security` | Derived | VIEW | Specific library security check |

### Not Curated (available via discovery + dynamic SQL)

- Remaining LIBRARIAN services available via `list_sql_services('LIBRARIAN')`
- Remaining SECURITY services available via `list_sql_services('SECURITY')`
- Cross-category discovery enables comprehensive library list security analysis

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('LIBRARIAN')` / `list_sql_services('SECURITY')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Review library list configuration
   get_system_library_list_config → get_user_library_list_config
   → get_system_library_list_details → get_complete_library_list

2. Check CHGSYSLIBL security
   check_chgsyslibl_security
   (CHGSYSLIBL should have *PUBLIC = *EXCLUDE)

3. Find vulnerable libraries
   find_vulnerable_libraries
   (libraries where *PUBLIC has more than *USE authority)

4. Analyze individual libraries
   check_library_security → analyze_library_list_security

5. Remediation recommendations
   Prioritize by risk → explain attack scenarios
   → provide EDTOBJAUT/GRTOBJAUT commands
```

## Files

| File | Purpose |
|------|---------|
| `tools/library-list-security.yaml` | 8 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/library_list_security_agent.py` | Agent + team member |
| `docs/iassist/library-list-security.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent library-list --prompt "Analyze the security of my library list configuration."

# Interactive REPL
uv run python cli.py --agent library-list

# Discovery test
uv run python cli.py --agent library-list --prompt "What other librarian and security services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
