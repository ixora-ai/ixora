# Db2 Mirror Monitoring Tools

Tools for monitoring Db2 Mirror replication status, cluster health, network redundancy groups, RDMA links, replication criteria, and resynchronization.

All tools are **read-only** and connect to the IBM i system via the `ibmi-mcp-server`.

---

## list_mirror_status

**Description:** List the current Db2 Mirror replication status for SYSBAS and all configured IASPs. Shows replication state, role (primary/secondary), suspend state, and auto-resume settings. Use this as the primary health check for mirror replication.

**Domain:** mirror | **Category:** product

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `replication_state_filter` | string | `""` | Filter by replication state (e.g., `'ACTIVE'`, `'SUSPENDED'`, `'INACTIVE'`). Leave empty for all states. |
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT IASP_NAME, REPLICATION_STATE, MIRROR_ROLE, SUSPEND_STATE,
       AUTO_RESUME, DEFAULT_INCLUSION_STATE, MIRROR_STATE,
       IASP_NUMBER
  FROM QSYS2.MIRROR_INFO
  WHERE (:replication_state_filter = '' OR REPLICATION_STATE = UPPER(:replication_state_filter))
  ORDER BY IASP_NUMBER
  FETCH FIRST :limit ROWS ONLY
```

---

## list_mirror_cluster

**Description:** View cluster information about the Db2 Mirror nodes including node names, IP addresses, cluster name, device domain, and node status. Essential for understanding the mirror topology.

**Domain:** mirror | **Category:** product

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT CLUSTER_NAME, DEVICE_DOMAIN, NODE_NAME, NODE_STATUS,
       PRIMARY_ADDRESS, SECONDARY_ADDRESS, NODE_ROLE
  FROM QSYS2.MIRROR_CLUSTER_INFO
  ORDER BY NODE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## list_mirror_health_monitor

**Description:** Review the current Db2 Mirror Health Monitor configuration including storage thresholds, monitoring intervals, and alert settings. Use this to verify health monitoring is properly configured.

**Domain:** mirror | **Category:** product

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT AVAILABLE_STORAGE_THRESHOLD, MONITOR_STATE,
       MONITOR_INTERVAL, ALERT_STATE
  FROM QSYS2.MIRROR_HEALTH_MONITOR_INFO
  ORDER BY MONITOR_STATE
  FETCH FIRST :limit ROWS ONLY
```

---

## list_mirror_takeover

**Description:** List takeover IP address groups and their current state. Shows preferred node, current node, IP addresses, and auto-switchback settings. Useful for verifying IP takeover readiness and identifying groups not on their preferred node.

**Domain:** mirror | **Category:** product

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT GROUP_NAME, IP_ADDRESS, PREFERRED_NODE, CURRENT_NODE,
       AUTO_SWITCHBACK, IASP_NAME, TEXT_DESCRIPTION
  FROM QSYS2.MIRROR_TAKEOVER_INFO
  ORDER BY GROUP_NAME, IP_ADDRESS
  FETCH FIRST :limit ROWS ONLY
```

---

## list_nrg_info

**Description:** Show network redundancy group (NRG) configuration including active link counts, load balance settings, and NRG status. Use this to verify network redundancy for mirror communication.

**Domain:** mirror | **Category:** communication

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT NRG_NAME, NRG_TYPE, ACTIVE_LINK_COUNT,
       LOAD_BALANCE_LINK_COUNT, NRG_STATUS
  FROM QSYS2.NRG_INFO
  ORDER BY NRG_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## list_nrg_links

**Description:** Review all links defined for network redundancy groups including source/target addresses, link priority, status, and traffic statistics. Use this to check link health and identify connectivity issues.

**Domain:** mirror | **Category:** communication

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `nrg_name_filter` | string | `""` | Filter by NRG name (e.g., `'*MIRROR'`). Leave empty for all NRGs. |
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT NRG_NAME, SOURCE_ADDRESS, TARGET_ADDRESS,
       LINK_PRIORITY, LINK_STATUS, LINK_TYPE
  FROM QSYS2.NRG_LINK_INFO
  WHERE (:nrg_name_filter = '' OR NRG_NAME = UPPER(:nrg_name_filter))
  ORDER BY NRG_NAME, LINK_PRIORITY
  FETCH FIRST :limit ROWS ONLY
```

---

## list_rdma_links

**Description:** Examine RDMA link information including traffic statistics, link state, and connection details. Use this to monitor RDMA performance and identify links with heavy traffic or errors.

**Domain:** mirror | **Category:** communication

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT LOCAL_ADDRESS, REMOTE_ADDRESS, LINK_STATE,
       INBOUND_RDMA_BYTES, OUTBOUND_RDMA_BYTES,
       NRG_NAME, LINK_PRIORITY
  FROM QSYS2.RDMA_LINK_INFO
  ORDER BY OUTBOUND_RDMA_BYTES DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## list_replication_criteria

**Description:** List all active replication criteria rules that determine which objects are included or excluded from Db2 Mirror replication. Shows IASP, library, object type, and inclusion state.

**Domain:** mirror | **Category:** replication

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `iasp_filter` | string | `""` | Filter by IASP name (e.g., `'*SYSBAS'`). Leave empty for all IASPs. |
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT IASP_NAME, LIBRARY_NAME, OBJECT_TYPE, OBJECT_NAME,
       INCLUSION_STATE, APPLY_STATE, APPLY_LABEL, RULE_TYPE
  FROM QSYS2.REPLICATION_CRITERIA_INFO
  WHERE (:iasp_filter = '' OR IASP_NAME = UPPER(:iasp_filter))
  ORDER BY IASP_NAME, LIBRARY_NAME, OBJECT_TYPE, OBJECT_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## list_resync_status

**Description:** Show the current resynchronization tracking list (OTL) entries. Displays objects pending resync, their tracking time, resync type, and completion status. Use this to monitor resync progress after a mirror event.

**Domain:** mirror | **Category:** resynchronization

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `pending_only` | string | `"YES"` | Set to `'YES'` to show only unprocessed entries (ENDTIME IS NULL). Leave empty for all entries. |
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT IASP_NAME, LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE,
       RESYNC_TYPE, TRACKING_TIME, ENDTIME, PRIORITY
  FROM QSYS2.RESYNC_STATUS
  WHERE (:pending_only <> 'YES' OR ENDTIME IS NULL)
  ORDER BY TRACKING_TIME
  FETCH FIRST :limit ROWS ONLY
```

---

## list_mirror_flight_recorder

**Description:** Review the Db2 Mirror flight recorder configuration including retention settings, storage limits, and logging levels for each component. Use this to verify diagnostic data capture is properly configured.

**Domain:** mirror | **Category:** serviceability

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `100` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT ARCHIVE_RETENTION_DAY_COUNT, MAX_SYSBAS_PERCENTAGE,
       RCL_LOGGING_LEVEL
  FROM QSYS2.MIRROR_FLIGHT_RECORDER_INFO
  ORDER BY ARCHIVE_RETENTION_DAY_COUNT DESC
  FETCH FIRST :limit ROWS ONLY
```
