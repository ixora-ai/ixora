# System Configuration Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-system-config`
- **Name:** IBM i System Configuration
- **Domain:** system-config
- **Learning Namespace:** `sys_config`
- **Toolset:** `system_configuration`
- **Service Categories:** `CONFIGURATION`, `PRODUCT`, `JAVA` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services across these categories:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY IN ('CONFIGURATION', 'PRODUCT', 'JAVA')
  ORDER BY SERVICE_CATEGORY, SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools

| # | Tool Name | Source Service | SQL Type | Category | Notes |
|---|-----------|---------------|----------|----------|-------|
| 1 | `get_hardware_resources` | `QSYS2.HARDWARE_RESOURCE_INFO` | VIEW | CONFIGURATION | Broad hardware overview |
| 2 | `get_hardware_resource_detail` | `QSYS2.HARDWARE_RESOURCE_INFO` | TABLE FUNCTION | CONFIGURATION | Detailed by category |
| 3 | `get_configuration_status` | `SYSTOOLS.CONFIGURATION_STATUS` | VIEW | CONFIGURATION | Controllers, devices, lines |
| 4 | `get_service_tools_server` | `QSYS2.SERVICE_TOOLS_SERVER_INFO` | VIEW | CONFIGURATION | STS network config |
| 5 | `get_license_info` | `QSYS2.LICENSE_INFO` | VIEW | PRODUCT | License compliance & expiration |
| 6 | `get_software_products` | `QSYS2.SOFTWARE_PRODUCT_INFO` | VIEW | PRODUCT | Installed products & errors |
| 7 | `check_product_options` | `SYSTOOLS.CHECK_PRODUCT_OPTIONS` | TABLE FUNCTION | PRODUCT | Detect product problems |
| 8 | `get_jvm_info` | `QSYS2.JVM_INFO` | VIEW | JAVA | Quick JVM overview |
| 9 | `get_jvm_detail` | `QSYS2.JVM_INFO` | TABLE FUNCTION | JAVA | Detailed JVM memory breakdown |

### Not Curated (available via discovery + dynamic SQL)

- `QSYS2.SET_JVM` — Write procedure (generate JVM diagnostics, heap dumps)
- `SYSTOOLS.LICENSE_EXPIRATION_CHECK` — Procedure (detect expiring licenses)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('CONFIGURATION')`, `list_sql_services('PRODUCT')`, `list_sql_services('JAVA')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Files

| File | Purpose |
|------|---------|
| `tools/system-config.yaml` | Curated tool definitions |
| `agents/system_config_agent.py` | Agent + team member |
| `tests/test_system_config_tools.py` | Tool-specific tests |
| `docs/iassist/system-config.md` | This documentation |

## Usage Examples

```bash
# CLI
uv run python cli.py --agent system-config --prompt "Show me all hardware resources that are not operational"

# Interactive REPL
uv run python cli.py --agent system-config
```
