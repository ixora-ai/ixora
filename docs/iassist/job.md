# Job Management Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-job-management`
- **Name:** IBM i Job Management
- **Domain:** Work Management
- **Learning Namespace:** `jobs`
- **Toolsets:** `job_management` + `service_discovery`
- **Service Category:** `WORK MANAGEMENT` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The job management agent follows the iAssist factory pattern:

1. **6 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the WORK MANAGEMENT category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

35 services exist in the WORK MANAGEMENT category. We curate 6 as read-only tools.

### Curated Tools (6)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_active_jobs` | `QSYS2.ACTIVE_JOB_INFO` | TABLE FUNCTION | Active jobs with CPU, storage, threads |
| 2 | `get_job_info` | `QSYS2.GET_JOB_INFO` | TABLE FUNCTION | Full detail for a specific job |
| 3 | `list_scheduled_jobs` | `QSYS2.SCHEDULED_JOB_INFO` | VIEW | Upcoming scheduled work entries |
| 4 | `list_subsystems` | `QSYS2.ACTIVE_JOB_INFO` | TABLE FUNCTION (aggregated) | Subsystem summary with metrics |
| 5 | `list_job_queues` | `QSYS2.JOB_QUEUE_INFO` | VIEW | Job queue depths, held/released counts |
| 6 | `get_job_log_entries` | `QSYS2.JOBLOG_INFO` | TABLE FUNCTION | Job log messages for diagnostics |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.MEMORY_POOL_INFO** — Memory pool allocation and activity
- **QSYS2.MEMORY_POOL** — Memory pool configuration (write operation, confirm first)
- **QSYS2.THREAD_INFO** — Thread details for a specific job
- **QSYS2.ROUTING_ENTRY_INFO** — Routing table entries for subsystems
- **QSYS2.PRESTART_JOB_INFO** — Prestart job configuration and status
- **QSYS2.SUBMITTED_JOB_INFO** — Recently submitted jobs
- **QSYS2.JOB_DESCRIPTION_INFO** — Job description attributes
- **QSYS2.OUTPUT_QUEUE_INFO** — Output queue status and entries
- **QSYS2.CLASS_INFO** — Class object attributes (run priority, time slice)
- **QSYS2.SUBSYSTEM_INFO** — Subsystem description configuration
- **QSYS2.SUBSYSTEM_JOB_QUEUE_INFO** — Job queues assigned to subsystems
- **QSYS2.SUBSYSTEM_POOL_INFO** — Storage pool assignments for subsystems
- **QSYS2.AUTOSTART_JOB_INFO** — Autostart job entries
- **QSYS2.COMMUNICATION_ENTRY_INFO** — Communication entries for subsystems
- **QSYS2.WORKSTATION_ENTRY_INFO** — Workstation entries for subsystems
- **QSYS2.OPEN_FILE_INFO** — Open files for a job
- **QSYS2.JOB_LOCK_INFO** — Lock contention for a job
- **QSYS2.HELD_JOB_INFO** — Jobs currently held
- **QSYS2.OBJECT_LOCK_INFO** — Object-level lock details
- **QSYS2.RECORD_LOCK_INFO** — Record-level lock details
- **QSYS2.SYSTEM_STATUS_INFO** — Real-time system status metrics
- **QSYS2.SYSTEM_ACTIVITY_INFO** — System activity snapshot
- **QSYS2.ELAPSED_JOB_INFO** — Elapsed statistics for active jobs
- **QSYS2.JOB_LOG_INFO** — Alternative job log access
- **QSYS2.CHANGE_JOB** — Change job attributes (write operation, confirm first)
- **QSYS2.HOLD_JOB / RELEASE_JOB** — Hold or release a job (write operations, confirm first)
- **QSYS2.END_JOB** — End a running job (destructive, confirm first)
- **QSYS2.CHANGE_SUBSYSTEM** — Change subsystem attributes (write operation, confirm first)
- **QSYS2.VARY_SUBSYSTEM** — Start or end a subsystem (write operation, confirm first)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('WORK MANAGEMENT')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Check subsystems
   list_subsystems

2. List active jobs
   list_active_jobs

3. Investigate specific jobs
   get_job_info

4. Read job logs
   get_job_log_entries

5. Check scheduled work
   list_scheduled_jobs

6. Review job queues
   list_job_queues

7. Advanced operations
   list_sql_services('WORK MANAGEMENT') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/job-management.yaml` | 6 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/job_agent.py` | Agent + team member |
| `docs/iassist/job.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent job --prompt "Show me the active subsystems and their job counts."

# Interactive REPL
uv run python cli.py --agent job

# Discovery test
uv run python cli.py --agent job --prompt "What other work management services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
