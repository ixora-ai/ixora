# Db2 Mirror Monitor Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-mirror`
- **Name:** IBM i Db2 Mirror Monitor
- **Domain:** mirror
- **Learning Namespace:** `mirror`
- **Toolset:** `mirror_monitoring`
- **Service Categories:** `MIRROR-PRODUCT`, `MIRROR-COMMUNICATION`, `MIRROR-REPLICATION`, `MIRROR-RECLONE`, `MIRROR-RESYNCHRONIZATION`, `MIRROR-SERVICEABILITY` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services across mirror categories:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE, SERVICE_CATEGORY
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY LIKE 'MIRROR%'
  ORDER BY SERVICE_CATEGORY, SQL_OBJECT_TYPE, SERVICE_NAME
```

~62 services across 6 subcategories. Most are PROCEDUREs (write/admin operations). This agent curates the read-only monitoring VIEWs.

### Curated Tools

| # | Tool Name | Source Service | SQL Type | Category | Notes |
|---|-----------|---------------|----------|----------|-------|
| 1 | `list_mirror_status` | `QSYS2.MIRROR_INFO` | VIEW | MIRROR-PRODUCT | Primary replication state for SYSBAS and IASPs |
| 2 | `list_mirror_cluster` | `QSYS2.MIRROR_CLUSTER_INFO` | VIEW | MIRROR-PRODUCT | Cluster topology, node names, status |
| 3 | `list_mirror_health_monitor` | `QSYS2.MIRROR_HEALTH_MONITOR_INFO` | VIEW | MIRROR-PRODUCT | Health monitor config and thresholds |
| 4 | `list_mirror_takeover` | `QSYS2.MIRROR_TAKEOVER_INFO` | VIEW | MIRROR-PRODUCT | IP takeover groups and preferred nodes |
| 5 | `list_nrg_info` | `QSYS2.NRG_INFO` | VIEW | MIRROR-COMMUNICATION | Network redundancy group overview |
| 6 | `list_nrg_links` | `QSYS2.NRG_LINK_INFO` | VIEW | MIRROR-COMMUNICATION | NRG link details, priority, status |
| 7 | `list_rdma_links` | `QSYS2.RDMA_LINK_INFO` | VIEW | MIRROR-COMMUNICATION | RDMA link traffic and state |
| 8 | `list_replication_criteria` | `QSYS2.REPLICATION_CRITERIA_INFO` | VIEW | MIRROR-REPLICATION | Active replication inclusion/exclusion rules |
| 9 | `list_resync_status` | `QSYS2.RESYNC_STATUS` | VIEW | MIRROR-RESYNCHRONIZATION | Resync tracking list entries |
| 10 | `list_mirror_flight_recorder` | `QSYS2.MIRROR_FLIGHT_RECORDER_INFO` | VIEW | MIRROR-SERVICEABILITY | Flight recorder diagnostic config |

### Not Curated (available via discovery + dynamic SQL)

**MIRROR-PRODUCT (PROCEDUREs — write/admin operations):**
- `QSYS2.ADD_MIRROR_IASP` — Add IASP to mirror environment
- `QSYS2.ADD_MIRROR_TAKEOVER_ADDRESS` — Add IP to takeover group
- `QSYS2.ADD_MIRROR_VERSION` — Register version in MVL
- `QSYS2.CHANGE_MIRROR` — Change mirror configuration (auto-resume, etc.)
- `QSYS2.CHANGE_MIRROR_HEALTH_MONITOR` — Configure health monitor thresholds
- `QSYS2.CHANGE_MIRROR_OBJECTCONNECT` — Start/stop ObjectConnect server
- `QSYS2.CHANGE_MIRROR_TAKEOVER_GROUP` — Change takeover group settings
- `QSYS2.CREATE_MIRROR_TAKEOVER_GROUP` — Create takeover IP group
- `QSYS2.DELETE_MIRROR_TAKEOVER_GROUP` — Delete takeover IP group
- `QSYS2.PROCESS_PENDING_MIRROR_VERSION` — Promote pending version entries
- `QSYS2.REMOVE_MIRROR_IASP` — Remove IASP from mirror
- `QSYS2.REMOVE_MIRROR_TAKEOVER_ADDRESS` — Remove IP from takeover group
- `QSYS2.REMOVE_MIRROR_VERSION` — Remove version from MVL
- `QSYS2.SET_DEFAULT_INCLUSION_STATE` — Set default replication inclusion
- `QSYS2.SET_MIRROR_CLUSTER` — Create/configure cluster
- `QSYS2.SETUP_MIRROR` — Define primary/secondary nodes
- `QSYS2.SWAP_MIRROR_ROLES` — Reverse node roles
- `QSYS2.SWAP_MIRROR_TAKEOVER_GROUP` — Move takeover group to other node
- `QSYS2.TERMINATE_MIRROR` — End all replication (DESTRUCTIVE)

**MIRROR-PRODUCT (SCALAR FUNCTIONs):**
- `QSYS2.CHECK_MIRROR_VERSION` — Check version number against threshold
- `QSYS2.COMPARE_MIRROR_VERSION` — Compare two version identifiers

**MIRROR-PRODUCT (VIEWs — not curated):**
- `QSYS2.MIRROR_OBJECTCONNECT_INFO` — ObjectConnect server configuration
- `QSYS2.MIRROR_VERSION_LIST` — Registered version entries in MVL

**MIRROR-COMMUNICATION (PROCEDUREs):**
- `QSYS2.ADD_NRG_LINK` — Add link to NRG
- `QSYS2.CHANGE_NRG` — Change NRG settings
- `QSYS2.CHANGE_NRG_LINK` — Change link priority
- `QSYS2.REMOVE_NRG_LINK` — Remove link from NRG

**MIRROR-COMMUNICATION (VIEWs — not curated):**
- `QSYS2.RDMA_CONNECTION_INFO` — RDMA connection state (overlaps with RDMA_LINK_INFO)

**MIRROR-REPLICATION (PROCEDUREs):**
- `QSYS2.ADD_REPLICATION_CRITERIA` — Add replication rule
- `QSYS2.PROCESS_PENDING_REPLICATION_CRITERIA` — Promote pending rules
- `QSYS2.REMOVE_REPLICATION_CRITERIA` — Remove replication rule

**MIRROR-REPLICATION (SCALAR FUNCTIONs):**
- `QSYS2.CHECK_REPLICATION_CRITERIA` — Check inclusion state for object

**MIRROR-REPLICATION (TABLE FUNCTIONs):**
- `QSYS2.EVALUATE_PENDING_REPLICATION_CRITERIA` — List objects with pending changes
- `QSYS2.INSPECT_REPLICATION_CRITERIA` — List rules for specific object
- `QSYS2.VALIDATE_PENDING_REPLICATION_CRITERIA` — List active/pending rules by label

**MIRROR-RECLONE (PROCEDUREs):**
- `QSYS2.RECLONE_OBJECT` — Reclone specific object
- `QSYS2.RECLONE_REPLICATED_OBJECTS` — Software reclone for IASP

**MIRROR-RECLONE (TABLE FUNCTIONs):**
- `QSYS2.CONFIRM_RECLONED_LIBRARY_DIFFERENCES` — Compare replicated objects between nodes
- `QSYS2.EVALUATE_RECLONE_JOURNALED_OBJECTS` — List non-replicated journaled objects
- `QSYS2.EVALUATE_RECLONE_RELATED_OBJECTS` — List objects deleted during reclone
- `QSYS2.EVALUATE_RECLONE_REPLICATION_CRITERIA` — List objects deleted per criteria

**MIRROR-RECLONE (VIEWs — not curated):**
- `QSYS2.CONFIRM_RECLONE_SECURITY_OBJECTS` — Security differences between nodes

**MIRROR-RESYNCHRONIZATION (PROCEDUREs):**
- `QSYS2.CHANGE_RESYNC_ENTRIES` — Remove historical/error OTL entries
- `QSYS2.SET_RESYNC_PRIORITIES` — Set resync priority for objects

**MIRROR-RESYNCHRONIZATION (TABLE FUNCTIONs):**
- `QSYS2.COMPARE_RESYNC_STATUS` — Compare resync status between nodes
- `QSYS2.MIRROR_SUSPENDING_JOBS` — Jobs not yet completed suspend processing

**MIRROR-SERVICEABILITY (PROCEDUREs):**
- `QSYS2.MIRROR_COMPARE_LIBRARY` — Compare replicated objects in library
- `QSYS2.MIRROR_COMPARE_NODE` — Compare all replicated objects between nodes
- `QSYS2.SET_MIRROR_FLIGHT_RECORDER_ALL_LEVELS` — Set logging level for all components
- `QSYS2.SET_MIRROR_FLIGHT_RECORDER_INFO` — Configure flight recorder retention/logging

**MIRROR-SERVICEABILITY (TABLE FUNCTIONs):**
- `QSYS2.MIRROR_COMPARE_OBJECT` — Compare specific object attributes between nodes
- `QSYS2.MIRROR_DISPLAY_JOURNAL` — Review mirror audit journal entries

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('MIRROR-PRODUCT')`, `list_sql_services('MIRROR-COMMUNICATION')`, etc. for additional services
3. **Dynamic SQL** — `validate_query` followed by `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Files

| File | Purpose |
|------|---------|
| `tools/mirror.yaml` | Curated tool definitions |
| `agents/mirror_agent.py` | Agent + team member |
| `tests/test_mirror_tools.py` | Tool-specific tests |
| `docs/iassist/mirror.md` | This documentation |

## Usage Examples

```bash
# CLI
uv run python cli.py --agent mirror --prompt "Show me the Db2 Mirror replication status"

# Interactive REPL
uv run python cli.py --agent mirror
```
