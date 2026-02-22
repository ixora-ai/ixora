# Storage Management Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-storage`
- **Name:** IBM i Storage Management
- **Domain:** Storage
- **Learning Namespace:** `storage`
- **Toolsets:** `storage_management` + `service_discovery`
- **Service Category:** `STORAGE` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The storage agent follows the iAssist factory pattern:

1. **9 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the STORAGE category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

17 services exist in the STORAGE category. We curate 9 as read-only tools.

### Curated Tools (9)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_asp_info` | `QSYS2.ASP_INFO` | VIEW | ASP capacity, usage, and health |
| 2 | `get_asp_job_info` | `QSYS2.ASP_JOB_INFO` | VIEW | Jobs active on an IASP |
| 3 | `get_asp_vary_info` | `QSYS2.ASP_VARY_INFO` | VIEW | IASP vary-on/vary-off history |
| 4 | `get_disk_status` | `QSYS2.SYSDISKSTAT` | VIEW | Quick disk unit status overview |
| 5 | `get_disk_status_detailed` | `QSYS2.SYSDISKSTAT` | TABLE FUNCTION | Detailed disk I/O statistics |
| 6 | `get_temp_storage` | `QSYS2.SYSTMPSTG` | VIEW | Temp storage usage by active jobs |
| 7 | `get_user_storage` | `QSYS2.USER_STORAGE` | VIEW | Storage consumption per user |
| 8 | `get_nvme_info` | `QSYS2.NVME_INFO` | VIEW | NVMe device inventory and health |
| 9 | `get_locking_policy_info` | `QSYS2.LOCKING_POLICY_INFO` | VIEW | NVMe locking policy status |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.CREATE_LOCKING_POLICY** — Write operation (creates NVMe locking policy). Agent generates the CALL statement for user review.
- **QSYS2.DELETE_LOCKING_POLICY** — Destructive operation. Agent generates the CALL statement with safety warnings.
- **QSYS2.ADD_DEVICE_LOCKING_POLICY** — Write operation (adds device to policy). Confirm first.
- **QSYS2.REMOVE_DEVICE_LOCKING_POLICY** — Write operation (removes device from policy). Confirm first.
- **QSYS2.CHANGE_DEVICE_LOCKING_POLICY** — Write operation (changes policy password). Confirm first.
- **QSYS2.UNLOCK_DEVICE** — Write operation (unlocks NVMe device). Confirm first.
- **QSYS2.CHANGE_DISK_PATHS** — Write operation (enables/disables disk paths). Confirm first.
- **QSYS2.FACTORY_RESET_DEVICE** — Destructive operation (factory resets NVMe device). Agent generates with strong warnings.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('STORAGE')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. ASP overview
   get_asp_info → get_asp_job_info (drill into specific IASP)

2. Disk analysis
   get_disk_status (quick) → get_disk_status_detailed (I/O metrics)

3. Storage consumers
   get_user_storage → get_temp_storage

4. NVMe hardware
   get_nvme_info → get_locking_policy_info

5. Advanced operations
   list_sql_services('STORAGE') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/storage.yaml` | 9 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/storage_agent.py` | Agent + team member |
| `tests/test_storage_tools.py` | Storage-specific tests |
| `docs/iassist/storage.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent storage --prompt "Show me ASP usage and which disks are most full"

# Interactive REPL
uv run python cli.py --agent storage

# Discovery test
uv run python cli.py --agent storage --prompt "What other storage services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
