# Security Remediation Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-security-remediation`
- **Name:** IBM i Security Remediation
- **Domain:** Security (write operations with confirmation)
- **Learning Namespace:** `security`
- **Toolsets:** `security_audit` + `security_remediation` + `service_discovery`
- **Service Category:** `SECURITY` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The security remediation agent follows the iAssist factory pattern:

1. **4 curated YAML tools** — controlled write operations with confirmation gates
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the SECURITY category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

**IMPORTANT**: Write operations require explicit user confirmation. The `execute_impersonation_lockdown` tool is in `requires_confirmation_tools` and will prompt for approval before execution.

## Service Catalog

22 services exist in the SECURITY category. We curate 4 as controlled remediation tools.

### Curated Tools (4)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `repopulate_special_authority_detail` | Derived | PROCEDURE | Refresh special authority data (write) |
| 2 | `check_command_audit_settings` | Derived | VIEW | Verify audit logging for commands |
| 3 | `generate_impersonation_lockdown_commands` | Derived | TABLE FUNCTION | Preview lockdown commands |
| 4 | `execute_impersonation_lockdown` | Derived | PROCEDURE | Execute lockdown (REQUIRES USER APPROVAL) |

### Not Curated (available via discovery + dynamic SQL)

- Same SECURITY category services available via `list_sql_services('SECURITY')` and dynamic SQL
- Includes user profile details, authority collection, function usage, and vulnerability scanning services

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('SECURITY')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Refresh audit data
   repopulate_special_authority_detail
   (safe but resource-intensive — explain impact first)

2. Verify command auditing
   check_command_audit_settings
   Focus on: ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF

3. Preview lockdown commands
   generate_impersonation_lockdown_commands
   → Present all generated commands to the user
   → Explain each command's purpose and impact

4. Execute with user approval
   execute_impersonation_lockdown
   → ONLY after preview + explicit "yes, proceed" confirmation
   → Verify remediation was successful
   → Report any failures or partial completions
```

## Files

| File | Purpose |
|------|---------|
| `tools/security-ops.yaml` | 4 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/security_remediation_agent.py` | Agent + team member |
| `docs/iassist/security-remediation.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent security-remediation --prompt "Check if command auditing is enabled for security-relevant commands."

# Interactive REPL
uv run python cli.py --agent security-remediation

# Discovery test
uv run python cli.py --agent security-remediation --prompt "What other security services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
