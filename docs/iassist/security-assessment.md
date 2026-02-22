# Security Assessment Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-security-assessment`
- **Name:** IBM i Security Assessment
- **Domain:** Security (read-only scanning)
- **Learning Namespace:** `security`
- **Toolsets:** `security_vulnerability_assessment` + `service_discovery`
- **Service Category:** `SECURITY` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The security assessment agent follows the iAssist factory pattern:

1. **13 curated YAML tools** — highest-value, pre-optimized read-only vulnerability scanning
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the SECURITY category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

All operations are strictly read-only. This agent discovers and reports vulnerabilities — it never modifies the system.

## Service Catalog

22 services exist in the SECURITY category. We curate 13 as read-only tools.

### Curated Tools (13)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `users_with_limited_capabilities` | Derived | VIEW | Limited-capability user profiles |
| 2 | `commands_allowed_for_users_with_limited_capabilities` | Derived | VIEW | Command access for limited users |
| 3 | `list_users_who_can_see_all_db2_data` | Derived | VIEW | Users with *ALLOBJ/*SAVSYS |
| 4 | `list_db_files_readable_by_any_user` | Derived | VIEW | Files *PUBLIC can read |
| 5 | `list_db_files_writable_by_any_user` | Derived | VIEW | Files *PUBLIC can insert into |
| 6 | `list_db_files_deletable_by_any_user` | Derived | VIEW | Files *PUBLIC can delete from |
| 7 | `list_db_files_updatable_by_any_user` | Derived | VIEW | Files *PUBLIC can update |
| 8 | `list_db_files_exposed_to_trigger_attack` | Derived | VIEW | Trigger-based attack vectors |
| 9 | `list_files_exposed_to_rename_attack` | Derived | VIEW | Rename-based attack vectors |
| 10 | `list_system_libraries_allowing_table_creation` | Derived | VIEW | Library list attack vectors |
| 11 | `list_adopted_authority_programs_with_public_access` | Derived | VIEW | Privilege escalation risks |
| 12 | `list_user_profiles_vulnerable_to_impersonation` | Derived | VIEW | Impersonation targets |
| 13 | `list_public_authority_on_attack_vector_commands` | Derived | VIEW | Dangerous command authorities |

### Not Curated (available via discovery + dynamic SQL)

- Remaining SECURITY services (user profile details, authority collection, function usage) available via `list_sql_services('SECURITY')` and dynamic SQL

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('SECURITY')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. User privilege assessment
   users_with_limited_capabilities
   → commands_allowed_for_users_with_limited_capabilities
   → list_users_who_can_see_all_db2_data

2. File permission scan
   list_db_files_readable_by_any_user
   → list_db_files_writable_by_any_user
   → list_db_files_deletable_by_any_user
   → list_db_files_updatable_by_any_user

3. Attack vector identification
   list_db_files_exposed_to_trigger_attack
   → list_files_exposed_to_rename_attack
   → list_system_libraries_allowing_table_creation
   → list_adopted_authority_programs_with_public_access
   → list_user_profiles_vulnerable_to_impersonation

4. Command security review
   list_public_authority_on_attack_vector_commands

5. Severity classification
   Rate findings: CRITICAL → HIGH → MEDIUM → LOW
```

## Files

| File | Purpose |
|------|---------|
| `tools/security-ops.yaml` | 13 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/security_assessment_agent.py` | Agent + team member |
| `docs/iassist/security-assessment.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent security-assessment --prompt "Perform a security vulnerability assessment of user privileges on this system."

# Interactive REPL
uv run python cli.py --agent security-assessment

# Discovery test
uv run python cli.py --agent security-assessment --prompt "What other security services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
