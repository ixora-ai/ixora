# Performance Monitoring Tools

Tools defined in `tools/performance.yaml` for the `performance` toolset. These tools are served by the `ibmi-mcp-server` and provide real-time system performance metrics.

**Source:** `ibmi-system` (Db2 for i via ODBC)
**Toolset:** `performance`

---

## system_status

**Description:** Overall system performance statistics with CPU, memory, and I/O metrics

**Parameters:** None

**SQL Statement:**
```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS=>'YES',DETAILED_INFO=>'ALL')) X
```

**Notes:**
- Uses `RESET_STATISTICS => 'YES'` to establish a baseline for elapsed metrics
- Uses `DETAILED_INFO => 'ALL'` to return the complete set of columns
- Returns one row with system-wide metrics
- Key columns: CPU utilization (total, interactive, batch, database), main storage (total, available), system ASP (capacity, used, percent), active/total/maximum jobs, restricted state, IPL info

---

## system_activity

**Description:** Current system activity information including active jobs and resource utilization

**Parameters:** None

**SQL Statement:**
```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_ACTIVITY_INFO())
```

**Notes:**
- Returns one row per memory pool with current activity metrics
- Key columns: pool ID, pool name, CPU utilization, database page faults, non-database page faults, active-to-pool transitions, wait-to-ineligible transitions
- Provides real-time snapshot of system activity by pool

---

## remote_connections

**Description:** Number of established remote connections to the system

**Parameters:** None

**SQL Statement:**
```sql
SELECT COUNT(REMOTE_ADDRESS) as REMOTE_CONNECTIONS
FROM qsys2.netstat_info
WHERE TCP_STATE = 'ESTABLISHED'
AND REMOTE_ADDRESS != '::1'
AND REMOTE_ADDRESS != '127.0.0.1'
```

**Notes:**
- Excludes loopback addresses (IPv6 `::1` and IPv4 `127.0.0.1`)
- Returns a single count of established remote TCP connections
- Useful for monitoring connection load and detecting unusual network activity

---

## memory_pools

**Description:** Information about memory pool sizes and thread utilization

**Parameters:** None

**SQL Statement:**
```sql
SELECT POOL_NAME, CURRENT_SIZE, DEFINED_SIZE,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS, RESERVED_SIZE
FROM TABLE(QSYS2.MEMORY_POOL(RESET_STATISTICS=>'YES')) X
```

**Notes:**
- Uses `RESET_STATISTICS => 'YES'` to establish a baseline for elapsed pool metrics
- Returns one row per memory pool
- Key columns: pool name, current size (MB), defined size (MB), maximum active threads, current threads, reserved size (MB)
- Pool names include: `*MACHINE`, `*BASE`, `*INTERACT`, `*SPOOL`, `*SHRPOOL1`-`*SHRPOOL60`

---

## temp_storage_buckets

**Description:** Information about named temporary storage usage

**Parameters:** None

**SQL Statement:**
```sql
SELECT REPLACE(UPPER(REPLACE(GLOBAL_BUCKET_NAME, '*','')), ' ', '_') as NAME,
       BUCKET_CURRENT_SIZE as CURRENT_SIZE, BUCKET_PEAK_SIZE as PEAK_SIZE
FROM QSYS2.SystmpSTG
WHERE GLOBAL_BUCKET_NAME IS NOT NULL
```

**Notes:**
- Filters to only named temporary storage buckets
- Cleans bucket names by removing asterisks, uppercasing, and replacing spaces with underscores
- Key columns: cleaned name, current size, peak size
- Useful for identifying which system functions are consuming temporary storage

---

## unnamed_temp_storage

**Description:** Total usage of unnamed temporary storage buckets

**Parameters:** None

**SQL Statement:**
```sql
SELECT SUM(BUCKET_CURRENT_SIZE) as CURRENT_SIZE,
       SUM(BUCKET_PEAK_SIZE) as PEAK_SIZE
FROM QSYS2.SystmpSTG
WHERE GLOBAL_BUCKET_NAME IS NULL
```

**Notes:**
- Aggregates all unnamed temporary storage buckets
- Returns a single row with total current size and total peak size
- Complement to `temp_storage_buckets` for complete temporary storage picture

---

## http_server

**Description:** Performance metrics for HTTP servers including connections and request handling

**Parameters:** None

**SQL Statement:**
```sql
SELECT SERVER_NAME CONCAT '_' CONCAT REPLACE(HTTP_FUNCTION, ' ','_') as SERVER_FUNC,
       SERVER_NORMAL_CONNECTIONS, SERVER_SSL_CONNECTIONS, SERVER_ACTIVE_THREADS,
       SERVER_IDLE_THREADS, SERVER_TOTAL_REQUESTS, SERVER_TOTAL_REQUESTS_REJECTED,
       SERVER_TOTAL_RESPONSES, REQUESTS, RESPONSES, NONCACHE_RESPONSES,
       BYTES_RECEIVED, BYTES_SENT, NONCACHE_PROCESSING_TIME, CACHE_PROCESSING_TIME
FROM QSYS2.HTTP_SERVER_INFO
```

**Notes:**
- Returns one row per HTTP server function
- Concatenates server name and function for a unique identifier
- Key metrics: normal/SSL connections, active/idle threads, total requests/responses, rejected requests, bytes sent/received, cache vs. non-cache processing time
- Useful for monitoring IBM i web server workload and performance

---

## system_values

**Description:** Current numeric system values that affect performance

**Parameters:** None

**SQL Statement:**
```sql
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE CURRENT_NUMERIC_VALUE IS NOT NULL
```

**Notes:**
- Filters to system values that have a numeric value
- Returns system value name and current numeric value
- Covers performance-related values such as QMCHPOOL, QBASPOOL, QTOTJOB, QACTJOB, QMAXSIGN, and many others

---

## collection_services

**Description:** Current configuration of Collection Services

**Parameters:** None

**SQL Statement:**
```sql
SELECT * FROM QSYS2.COLLECTION_SERVICES_INFO
```

**Notes:**
- Returns the current Collection Services configuration
- Key columns: collection status, collection interval, retention period, category list (JSON)
- Important for verifying that performance data collection is active and properly configured

---

## collection_categories

**Description:** Collection Services category settings and intervals

**Parameters:** None

**SQL Statement:**
```sql
SELECT cs_category, cs_interval
FROM QSYS2.COLLECTION_SERVICES_INFO,
     LATERAL (SELECT * FROM JSON_TABLE(CATEGORY_LIST, 'lax $.category_list[*]'
     COLUMNS(cs_category CLOB(1K) CCSID 1208 PATH 'lax $."category"',
             cs_interval CLOB(1K) CCSID 1208 PATH 'lax $."interval"'))) a
```

**Notes:**
- Parses the JSON `CATEGORY_LIST` column from `COLLECTION_SERVICES_INFO`
- Uses `JSON_TABLE` with LATERAL join to unnest the category array
- Returns one row per collection category with its configured interval
- Useful for verifying which performance categories are being collected and how frequently

---

## active_job_info

**Description:** Find the top N consumers of CPU in the QUSRWRK and QSYSWRK subsystems

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | No | 10 | Number of top CPU consumers to return |

**SQL Statement:**
```sql
SELECT CPU_TIME, A.* FROM
TABLE(QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QUSRWRK,QSYSWRK')) A
ORDER BY CPU_TIME DESC
FETCH FIRST :limit ROWS ONLY
```

**Notes:**
- Parameterized query with `:limit` bind variable
- Filters to QUSRWRK and QSYSWRK subsystems
- Ordered by CPU_TIME descending to show top consumers first
- Uses `QSYS2.ACTIVE_JOB_INFO` UDTF with subsystem filter for efficient retrieval
