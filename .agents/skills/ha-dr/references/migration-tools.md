# Migration Monitoring Tools

Tools for monitoring IBM i Migrate While Active environments, tracking library and IFS object migration progress, compression factors, and estimating synchronization times.

All tools are **read-only** and connect to the IBM i system via the `ibmi-mcp-server`.

---

## get_migration_manager_info

**Description:** Get the current state of the IBM i Migrate While Active environment including source/copy node states, migration stage, phase, and job information. Use this first to understand the overall migration status.

**Domain:** migration | **Category:** manager

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `50` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT ENTRY_TYPE, SOURCE_NODE_STATE, COPY_NODE_STATE,
       MIGRATION_STAGE, MIGRATION_PHASE, PENDING_MIGRATION_PHASE,
       MIGRATION_PHASE_DETAIL, MIGRATION_DETAIL_INFO_TEXT,
       MIGRATION_INTERVAL_COUNT, QUALIFIED_JOB_NAME,
       SOURCE_NODE, COPY_NODE, PRIMARY_NODE
  FROM QSYS2.MIGRATION_MANAGER_INFO
  ORDER BY ENTRY_TYPE
  FETCH FIRST :limit ROWS ONLY
```

---

## list_library_migration

**Description:** List library-based objects that are being tracked for migration to the copy node. Shows library name, object name, type, tracking state, size, and any failure information. Use this to monitor library migration progress.

**Domain:** migration | **Category:** library-migration

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `tracking_state_filter` | string | `""` | Filter by tracking state (e.g., `'MIGRATING'`, `'TRACKED'`, `'COMPLETED'`). Leave empty for all states. |
| `library_filter` | string | `""` | Filter by library name. Leave empty for all libraries. |
| `limit` | integer | `100` | Maximum number of objects to return. |

### SQL Statement

```sql
SELECT LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE, TRACKING_STATE,
       INITIAL_TRACKING_TIME, OBJECT_SIZE, MIGRATION_START_TIME,
       FAILURE_JOB_NAME, FAILURE_MESSAGE, TRACKING_LIST
  FROM QSYS2.LIBRARY_MIGRATION_LIST
  WHERE (:tracking_state_filter = '' OR TRACKING_STATE = UPPER(:tracking_state_filter))
    AND (:library_filter = '' OR LIBRARY_NAME = UPPER(:library_filter))
  ORDER BY LIBRARY_NAME, OBJECT_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## list_ifs_migration

**Description:** List IFS (Integrated File System) objects that are being tracked for migration to the copy node. Shows path, object type, tracking state, size, and any failure information.

**Domain:** migration | **Category:** ifs-migration

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `tracking_state_filter` | string | `""` | Filter by tracking state (e.g., `'MIGRATING'`, `'TRACKED'`). Leave empty for all states. |
| `limit` | integer | `100` | Maximum number of objects to return. |

### SQL Statement

```sql
SELECT PATH_NAME, OBJECT_TYPE, TRACKING_STATE,
       INITIAL_TRACKING_TIME, OBJECT_SIZE, MIGRATION_START_TIME,
       FAILURE_JOB_NAME, FAILURE_MESSAGE
  FROM QSYS2.IFS_MIGRATION_LIST
  WHERE (:tracking_state_filter = '' OR TRACKING_STATE = UPPER(:tracking_state_filter))
  ORDER BY PATH_NAME, OBJECT_TYPE
  FETCH FIRST :limit ROWS ONLY
```

---

## list_migrated_libraries

**Description:** List library-based objects that have successfully completed migration to the copy node. Shows migration start/end times, count of successful migrations, and object sizes. Useful for verifying migration completion.

**Domain:** migration | **Category:** migrated-objects

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `library_filter` | string | `""` | Filter by library name. Leave empty for all libraries. |
| `hours_ago` | integer | `0` | Only show objects migrated within the last N hours. Use `0` for no time filter. |
| `limit` | integer | `100` | Maximum number of objects to return. |

### SQL Statement

```sql
SELECT LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE,
       INITIAL_TRACKING_TIME, MIGRATION_START_TIME, MIGRATION_END_TIME,
       SUCCESSFUL_MIGRATION_COUNT, OBJECT_SIZE
  FROM QSYS2.MIGRATED_LIBRARY
  WHERE (:library_filter = '' OR LIBRARY_NAME = UPPER(:library_filter))
    AND (:hours_ago = 0 OR MIGRATION_END_TIME > CURRENT TIMESTAMP - :hours_ago HOURS)
  ORDER BY MIGRATION_END_TIME DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## list_migrated_ifs

**Description:** List IFS objects that have successfully completed migration to the copy node. Shows migration timing, success count, and object sizes. Useful for verifying IFS migration completion.

**Domain:** migration | **Category:** migrated-objects

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `hours_ago` | integer | `0` | Only show objects migrated within the last N hours. Use `0` for no time filter. |
| `limit` | integer | `100` | Maximum number of objects to return. |

### SQL Statement

```sql
SELECT PATH_NAME, OBJECT_TYPE,
       INITIAL_TRACKING_TIME, MIGRATION_START_TIME, MIGRATION_END_TIME,
       SUCCESSFUL_MIGRATION_COUNT, OBJECT_SIZE
  FROM QSYS2.MIGRATED_IFS
  WHERE (:hours_ago = 0 OR MIGRATION_END_TIME > CURRENT TIMESTAMP - :hours_ago HOURS)
  ORDER BY MIGRATION_END_TIME DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_data_compression_factor

**Description:** List the compression factors used for different types of compression in IBM i Migrate While Active. Shows compression type and factors for IFS, OS, and overall compression.

**Domain:** migration | **Category:** compression

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `20` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT COMPRESSION_TYPE, COMPRESSION_FACTOR,
       IFS_COMPRESSION_FACTOR, OS_COMPRESSION_FACTOR
  FROM SYSIBMADM.DATA_COMPRESSION_FACTOR
  ORDER BY COMPRESSION_TYPE
  FETCH FIRST :limit ROWS ONLY
```

---

## estimate_final_sync_time

**Description:** Estimate the length of time required to complete final synchronization of objects to the copy node in a Migrate While Active environment. Critical for planning migration cutover windows.

**Domain:** migration | **Category:** estimation

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | `10` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT *
  FROM TABLE(QSYS2.ESTIMATE_FINAL_SYNCHRONIZATION_TIME())
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

---

## check_migration_network_bandwidth

**Description:** Check the network bandwidth to the copy node in a Migrate While Active environment. Takes multiple measurements to calculate average, minimum, and maximum bandwidth values.

**Domain:** migration | **Category:** network

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `measurement_count` | integer | `3` | Number of bandwidth measurements to take for calculating values. |
| `limit` | integer | `10` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT *
  FROM TABLE(QSYS2.MIGRATION_NETWORK_BANDWIDTH(:measurement_count))
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```
