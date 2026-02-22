# SQL Services Coverage Report

> Auto-generated from `QSYS2.SERVICES_INFO`. Updated 2026-02-22.

## Summary

| Metric | Value |
|--------|-------|
| Total SERVICES_INFO categories | 28 |
| Categories with agent coverage | 28 (100%) |
| Total SQL services | 369 |
| Curated YAML tools | 161 |
| Service discovery | All agents via `list_sql_services` |
| Dynamic SQL fallback | All agents via `execute_sql` / `validate_query` |

Every agent follows the **curated + discovery + dynamic SQL** pattern:
1. **Curated tools** (pre-optimized, guardrailed YAML definitions)
2. **Service discovery** (`list_sql_services` / `list_service_categories`)
3. **Dynamic SQL** (`validate_query` → `execute_sql` as last resort)

---

## Coverage by Category

### Application & Development

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| APPLICATION | 45 | `application_agent` | 8 | Commands, data areas, data queues, programs, watches |
| DATABASE-APPLICATION | 9 | `db_application_agent` | 4 | SQL error log, statement parsing, SQLCODE lookup |
| DATABASE-UTILITY | 18 | `db_utility_agent` | 6 | File inventory, member stats, catalog analysis |
| JAVA | 3 | `system_config_agent` | (combined) | JVM info covered in system configuration |

### Database & Performance

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| DATABASE-PERFORMANCE | 10 | `db_performance_agent` | 4 | Database monitor, query supervisor, active queries |
| DATABASE-PLAN CACHE | 14 | `db_performance_agent` | 0 | All 14 are procedures; discoverable via `list_sql_services` |
| PERFORMANCE | 1 | `performance_agent` | 11 | System status, memory pools, collection services |

### Security

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| SECURITY | 22 | `security_assessment_agent` | 13 | Vulnerability scanning (read-only) |
| | | `security_remediation_agent` | 4 | Audit + remediation (write with confirmation) |
| LIBRARIAN | 5 | `library_list_security_agent` | 8 | Library list security analysis |
| | | `object_agent` | 4 | Object authorities and locks |

### Operations & Infrastructure

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| WORK MANAGEMENT | 35 | `job_agent` | 6 | Active jobs, subsystems, job queues, job logs |
| PTF | 8 | `ptf_agent` | 6 | PTF currency, group details, critical updates |
| SYSTEM HEALTH | 4 | `system_health_agent` | 5 | System status, disk, ASP, network |
| CONFIGURATION | 4 | `system_config_agent` | 9 | Hardware, software products, licensing |
| PRODUCT | 4 | `system_config_agent` | (combined) | Included in system configuration toolset |

### Storage & Backup

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| STORAGE | 17 | `storage_agent` | 9 | ASP, disk status, temp/user storage, NVMe |
| BACKUP AND RECOVERY | 5 | `backup_agent` | 5 | Save files, media library, tape cartridges |

### Communication & Network

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| COMMUNICATION | 21 | `communication_agent` | 8 | Netstat, HTTP servers, TCP/IP, routing |

### Navigation & Messaging

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| IFS | 12 | `ifs_agent` | 3 | Directory browsing, file metadata, search |
| JOURNAL | 50 | `journal_agent` | 3 | Journals, receivers, journaled objects |
| MESSAGE HANDLING | 8 | `message_queue_agent` | 3 | Message queues, history log |
| SPOOL | 9 | `spool_agent` | 7 | Output queues, spooled files, printer info |

### Db2 Mirror & Migration

| Category | Services | Agent | Curated | Notes |
|----------|----------|-------|---------|-------|
| MIRROR-COMMUNICATION | 8 | `mirror_agent` | 10 | All 6 mirror subcategories covered |
| MIRROR-PRODUCT | 27 | `mirror_agent` | (combined) | Cluster, health, NRG, RDMA, replication |
| MIRROR-RECLONE | 7 | `mirror_agent` | (combined) | |
| MIRROR-REPLICATION | 8 | `mirror_agent` | (combined) | |
| MIRROR-RESYNCHRONIZATION | 5 | `mirror_agent` | (combined) | |
| MIRROR-SERVICEABILITY | 7 | `mirror_agent` | (combined) | |
| MIGRATE WHILE ACTIVE | 9 | `migration_agent` | 8 | Library/IFS migration, sync estimates |

---

## Service Type Distribution

| SQL Object Type | Count |
|-----------------|-------|
| VIEW | 122 |
| TABLE FUNCTION | 107 |
| PROCEDURE | 87 |
| Other | 53 |

---

## Cross-Cutting Agents

These agents span multiple categories or provide meta-capabilities:

| Agent | Purpose | Toolset |
|-------|---------|---------|
| `sysadmin_agent` | SQL Services Explorer — browse/search all categories | `sysadmin_discovery` + `sysadmin_browse` + `sysadmin_search` (11 tools) |
| `text2sql_agent` | Natural language to SQL translation | `text2sql` (4 tools) |
| `sample_data_agent` | SAMPLE schema demo/education | `sample_all` (8 tools) |
| `skills_agent` | Management skills (cross-domain) | `service_discovery` + SQL tools |
| `knowledge_agent` | Knowledge base (no MCP tools) | N/A |
| `pal` | Personal assistant (DuckDB + Exa) | N/A |

---

## How Coverage Works

**Curated tools** are the highest-value, pre-optimized operations for each category. They cover the most common workflows and have built-in guardrails (pagination, read-only enforcement, sensible defaults).

**Service discovery** (`list_sql_services`, `list_service_categories`) lets every agent explore its full service catalog at runtime. An agent covering SPOOL (9 services, 7 curated) can discover the remaining 2 services (GENERATE_PDF, DELETE_OLD_SPOOLED_FILES) dynamically.

**Dynamic SQL** (`validate_query` → `execute_sql`) is the escape hatch. When neither curated tools nor discovered services fit, the agent can write custom SQL. Write operations require user confirmation.

This three-tier approach means **100% of SERVICES_INFO is accessible** even though only ~44% has dedicated curated tooling. The curated tools cover the 80% use case; discovery and dynamic SQL handle the long tail.
