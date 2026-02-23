# Database Performance Tools Reference

Tools for monitoring database performance, query supervision, active query inspection, and Maintained Temporary Index (MTI) analysis on Db2 for i.

## get_database_monitor_info

**Description:** List active and inactive database monitors showing monitor ID, library, file, status, and type. Use this to check which database performance monitors are configured and running on the system.

**Domain:** db-performance
**Category:** database-monitors

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `status_filter` | string | No | `*ALL` | Filter by monitor status (e.g., 'ACTIVE', 'INACTIVE'). Use '*ALL' for all statuses |
| `type_filter` | string | No | `*ALL` | Filter by monitor type (e.g., 'PUBLIC', 'PRIVATE'). Use '*ALL' for all types |
| `limit` | integer | No | 100 | Maximum number of monitors to return |

### SQL Statement

```sql
SELECT MONITOR_ID, MONITOR_LIBRARY, MONITOR_FILE,
       MONITOR_STATUS, MONITOR_TYPE, MONITOR_START_TIMESTAMP,
       MONITOR_END_TIMESTAMP
  FROM QSYS2.DATABASE_MONITOR_INFO
  WHERE (:status_filter = '*ALL' OR MONITOR_STATUS = UPPER(:status_filter))
    AND (:type_filter = '*ALL' OR MONITOR_TYPE = UPPER(:type_filter))
  ORDER BY MONITOR_STATUS, MONITOR_ID
  FETCH FIRST :limit ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| MONITOR_ID | INTEGER | Unique monitor identifier |
| MONITOR_LIBRARY | VARCHAR | Library containing monitor output file |
| MONITOR_FILE | VARCHAR | Name of the monitor output file |
| MONITOR_STATUS | VARCHAR | Current status: ACTIVE, INACTIVE |
| MONITOR_TYPE | VARCHAR | Monitor type: PUBLIC, PRIVATE |
| MONITOR_START_TIMESTAMP | TIMESTAMP | When the monitor was started |
| MONITOR_END_TIMESTAMP | TIMESTAMP | When the monitor was stopped (null if active) |

### Notes

- Database monitors capture detailed SQL execution data for performance analysis
- PUBLIC monitors are visible to all users; PRIVATE monitors are per-connection
- Active monitors consume system resources; review and stop unused monitors
- Monitor output files contain detailed query execution statistics

---

## get_query_supervisor_thresholds

**Description:** List all Query Supervisor threshold rules showing threshold name, type, value, and scope. Use this to understand what performance guardrails are in place for query execution on the system.

**Domain:** db-performance
**Category:** query-supervisor

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | No | 100 | Maximum number of threshold rules to return |

### SQL Statement

```sql
SELECT THRESHOLD_NAME, THRESHOLD_TYPE, THRESHOLD_VALUE,
       THRESHOLD_INTEREST, LONG_COMMENT
  FROM QSYS2.QUERY_SUPERVISOR
  ORDER BY THRESHOLD_TYPE, THRESHOLD_VALUE DESC
  FETCH FIRST :limit ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| THRESHOLD_NAME | VARCHAR | Name identifying the threshold rule |
| THRESHOLD_TYPE | VARCHAR | Type of threshold (e.g., estimated time, estimated rows) |
| THRESHOLD_VALUE | BIGINT | Threshold value (meaning depends on type) |
| THRESHOLD_INTEREST | VARCHAR | Scope or interest level of the threshold |
| LONG_COMMENT | VARCHAR | Descriptive comment about the threshold purpose |

### Notes

- Query Supervisor thresholds act as guardrails to prevent runaway queries
- Thresholds can be based on estimated time, estimated rows, estimated I/O, or actual runtime
- When a threshold is exceeded, the system can notify, hold, or cancel the query
- Use `QSYS2.ADD_QUERY_THRESHOLD` to add new thresholds (write operation - confirm first)
- Use `QSYS2.REMOVE_QUERY_THRESHOLD` to remove thresholds (write operation - confirm first)

---

## get_active_query_info

**Description:** Retrieve information about currently running queries for a specific job or all jobs. Shows MTI (Maintained Temporary Index) usage counts and sizes, helping identify jobs with heavy index activity.

**Domain:** db-performance
**Category:** active-queries

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `job_name_filter` | string | No | `*ALL` | Job name to filter (e.g., 'QZDASOINIT'). Use '*ALL' for all jobs |
| `limit` | integer | No | 100 | Maximum number of active query entries to return |

### SQL Statement

```sql
SELECT JOB_NAME, MTI_COUNT, MTI_SIZE,
       QUERY_ESTIMATED_TIME, QUERY_ESTIMATED_ROWS,
       QUERY_ESTIMATED_IO_COUNT
  FROM TABLE(QSYS2.ACTIVE_QUERY_INFO(
    JOB_NAME => CASE WHEN :job_name_filter = '*ALL' THEN '*' ELSE :job_name_filter END))
  ORDER BY MTI_COUNT DESC
  FETCH FIRST :limit ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| JOB_NAME | VARCHAR(28) | Qualified job name running the query |
| MTI_COUNT | INTEGER | Number of Maintained Temporary Indexes used by the query |
| MTI_SIZE | INTEGER | Total size of MTIs in use (MB) |
| QUERY_ESTIMATED_TIME | DECIMAL | Estimated query execution time |
| QUERY_ESTIMATED_ROWS | DECIMAL | Estimated number of rows to be processed |
| QUERY_ESTIMATED_IO_COUNT | DECIMAL | Estimated number of I/O operations |

### Notes

- High MTI_COUNT or MTI_SIZE values indicate queries that rely heavily on temporary indexes
- Queries with high estimated I/O or time may benefit from permanent index creation
- Filter by specific job names (e.g., QZDASOINIT) to focus on database server jobs
- Use alongside `get_mti_info` to drill into specific table MTI details

---

## get_mti_info

**Description:** Return information about Maintained Temporary Indexes (MTIs) over a specific table. Shows index details including column names, usage counts, and sizes -- useful for understanding implicit indexing and evaluating whether permanent indexes should be created.

**Domain:** db-performance
**Category:** mti-analysis

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | - | Schema (library) containing the table (e.g., 'TOYSTORE', 'QIWS') |
| `table_name` | string | Yes | - | Table name to inspect for MTIs |
| `limit` | integer | No | 50 | Maximum number of MTI entries to return |

### SQL Statement

```sql
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_PARTITION,
       SYSTEM_TABLE_SCHEMA, SYSTEM_TABLE_NAME,
       MTI_STATUS, MTI_CREATED, MTI_LAST_QUERY_USE,
       MTI_QUERY_USE_COUNT, MTI_SIZE,
       MTI_KEY_COLUMNS_ESTIMATED, MTI_KEY_COLUMNS_COUNT
  FROM TABLE(QSYS2.MTI_INFO(
    UPPER(:schema_name), UPPER(:table_name)))
  ORDER BY MTI_QUERY_USE_COUNT DESC
  FETCH FIRST :limit ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| TABLE_SCHEMA | VARCHAR | Schema (library) of the table |
| TABLE_NAME | VARCHAR | SQL table name |
| TABLE_PARTITION | VARCHAR | Member/partition name |
| SYSTEM_TABLE_SCHEMA | VARCHAR | System schema name |
| SYSTEM_TABLE_NAME | VARCHAR | System table name (10-char) |
| MTI_STATUS | VARCHAR | Status of the MTI (e.g., ACTIVE) |
| MTI_CREATED | TIMESTAMP | When the MTI was created |
| MTI_LAST_QUERY_USE | TIMESTAMP | When the MTI was last used by a query |
| MTI_QUERY_USE_COUNT | INTEGER | Number of times queries have used this MTI |
| MTI_SIZE | INTEGER | Size of the MTI in bytes |
| MTI_KEY_COLUMNS_ESTIMATED | VARCHAR | Whether key columns are estimated (YES/NO) |
| MTI_KEY_COLUMNS_COUNT | INTEGER | Number of key columns in the MTI |

### MTI Lifecycle

1. **Creation** - SQE creates an MTI when it determines a temporary index would improve query performance
2. **Usage** - MTI is reused across queries that benefit from the same key column ordering
3. **Evaluation** - High MTI_QUERY_USE_COUNT values indicate candidates for permanent index creation
4. **Promotion** - Use SYSTOOLS.ACT_ON_INDEX_ADVICE or manual CREATE INDEX to make permanent

### Notes

- MTIs are created by the SQL Query Engine (SQE) automatically
- They survive across jobs but are lost at IPL
- MTI_QUERY_USE_COUNT is the primary metric for deciding whether to create a permanent index
- Cross-reference with QSYS2.SYSIXADV for the full index advice picture
- Use SYSTOOLS.ACT_ON_INDEX_ADVICE to bulk-create recommended permanent indexes (write operation - confirm first)

## Additional Discoverable Services

The following services are available in the DATABASE-PERFORMANCE and DATABASE-PLAN CACHE categories but are not curated as tools. Use `list_sql_services` to discover them:

### DATABASE-PERFORMANCE (Write Operations)
| Service | Purpose |
|---------|---------|
| SYSTOOLS.ACT_ON_INDEX_ADVICE | Create permanent indexes from MTI advice |
| SYSTOOLS.HARVEST_INDEX_ADVICE | Harvest index creation statements |
| SYSTOOLS.REMOVE_INDEXES | Remove unused indexes |
| QSYS2.ADD_QUERY_THRESHOLD | Add a Query Supervisor threshold |
| QSYS2.REMOVE_QUERY_THRESHOLD | Remove a Query Supervisor threshold |
| QSYS2.RESET_TABLE_INDEX_STATISTICS | Reset index statistics |

### DATABASE-PLAN CACHE (All Write/Management Operations)
| Service | Purpose |
|---------|---------|
| QSYS2.CHANGE_PLAN_CACHE_SIZE | Resize the plan cache |
| QSYS2.CLEAR_PLAN_CACHE | Clear the entire plan cache |
| QSYS2.DUMP_PLAN_CACHE | Capture a complete plan cache snapshot |
| QSYS2.DUMP_PLAN_CACHE_TOPN | Capture top N heaviest queries |
| QSYS2.DUMP_PLAN_CACHE_PROPERTIES | Retrieve plan cache properties |
| QSYS2.DUMP_SNAP_SHOT_PROPERTIES | Retrieve snapshot properties |
| QSYS2.START_PLAN_CACHE_EVENT_MONITOR | Start an event monitor |
| QSYS2.END_PLAN_CACHE_EVENT_MONITOR | End a specific event monitor |
| QSYS2.END_ALL_PLAN_CACHE_EVENT_MONITORS | End all event monitors |
| QSYS2.IMPORT_PC_EVENT_MONITOR | Import an event monitor |
| QSYS2.IMPORT_PC_SNAPSHOT | Import a snapshot |
| QSYS2.REMOVE_PC_EVENT_MONITOR | Remove an event monitor |
| QSYS2.REMOVE_PC_SNAPSHOT | Remove a snapshot |
| QSYS2.REMOVE_PERFORMANCE_MONITOR | Remove a performance monitor |

All write and management operations require user confirmation before execution.
