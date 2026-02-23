# System Health Tools

Tools defined in `tools/system-health.yaml` for the `system_health` toolset. These tools are served by the `ibmi-mcp-server` and provide system health assessment data covering disk, ASP, network, system values, and overall system status.

**Source:** `ibmi-system` (Db2 for i via ODBC)
**Toolset:** `system_health`

---

## get_system_status_detail

**Description:** Get detailed system status including CPU utilization, memory, jobs, and I/O metrics with statistics reset.

**Parameters:** None

**SQL Statement:**
```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')) X
```

**Notes:**
- Uses `RESET_STATISTICS => 'YES'` to establish a baseline for elapsed metrics
- Uses `DETAILED_INFO => 'ALL'` to return the complete set of columns
- Returns one row with system-wide metrics
- Key columns: CPU utilization percentages (total, interactive, batch, database, uncapped), main storage (total, available), system ASP (capacity, used, percent), job counts (active, total, maximum), restricted state indicator, IPL information
- Similar to `system_status` in the performance toolset but used in the system health context

---

## list_disk_units

**Description:** List disk units with capacity, percent used, ASP assignment, disk type, and status.

**Parameters:** None

**SQL Statement:**
```sql
SELECT UNIT_NUMBER, UNIT_TYPE, CAPACITY, PERCENT_USED,
       ASP_NUMBER, DISK_TYPE, STATUS
FROM QSYS2.SYSDISKSTAT
ORDER BY ASP_NUMBER, UNIT_NUMBER
```

**Notes:**
- Returns one row per physical disk unit
- Ordered by ASP number and unit number for logical grouping
- Key columns: unit number, unit type, capacity (MB), percent used, ASP assignment, disk type (SSD, HDD), status
- Status values indicate disk health: normal operation, failed, degraded, etc.
- Critical for identifying disk units approaching capacity or experiencing problems

---

## list_asp_info

**Description:** List Auxiliary Storage Pool (ASP) information including capacity, available space, and storage status.

**Parameters:** None

**SQL Statement:**
```sql
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, RESOURCE_NAME,
       DISK_TYPE, DISK_MODEL, TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE,
       PERCENT_USED, STORAGE_STATUS, OVERFLOW_RECOVERY
FROM QSYS2.ASP_INFO
ORDER BY ASP_NUMBER
```

**Notes:**
- Returns one row per Auxiliary Storage Pool
- ASP 1 is the system ASP; ASPs 2-32 are basic user ASPs; ASPs 33-255 are independent ASPs (iASPs)
- Key columns: ASP number, device description, resource name, disk type, disk model, total capacity (MB), available capacity (MB), percent used, storage status, overflow recovery setting
- Storage status values: `AVAILABLE`, `VARIED OFF`, `FAILED`, etc.
- Overflow recovery indicates whether overflow storage recovery is pending

---

## get_system_values_health

**Description:** Retrieve key system values related to system health, security, and configuration.

**Parameters:** None

**SQL Statement:**
```sql
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME IN (
  'QMAXSIGN', 'QMAXSGNACN', 'QINACTITV', 'QINACTMSGQ',
  'QCCSID', 'QDATFMT', 'QTIMSEP', 'QPWDEXPITV',
  'QMCHPOOL', 'QBASPOOL', 'QTOTJOB', 'QACTJOB'
)
ORDER BY SYSTEM_VALUE_NAME
```

**Notes:**
- Returns a curated set of 12 health-related system values
- Includes both numeric and character representations
- System values covered:
  - **Security**: QMAXSIGN (max sign-on attempts), QMAXSGNACN (action on max sign-on), QPWDEXPITV (password expiration interval)
  - **Inactivity**: QINACTITV (inactive job timeout), QINACTMSGQ (inactive message queue)
  - **Performance**: QMCHPOOL (machine pool size), QBASPOOL (base pool size), QTOTJOB (max total jobs), QACTJOB (initial active jobs in base pool)
  - **Regional**: QCCSID (default CCSID), QDATFMT (date format), QTIMSEP (time separator)

---

## get_tcp_ip_info

**Description:** List established TCP/IP connections with remote/local addresses, ports, and byte transfer counts.

**Parameters:** None

**SQL Statement:**
```sql
SELECT CONNECTION_TYPE, REMOTE_ADDRESS, REMOTE_PORT,
       LOCAL_ADDRESS, LOCAL_PORT, TCP_STATE, BYTES_SENT, BYTES_RECEIVED
FROM QSYS2.NETSTAT_INFO
WHERE TCP_STATE = 'ESTABLISHED'
ORDER BY BYTES_SENT DESC
FETCH FIRST 50 ROWS ONLY
```

**Notes:**
- Filters to only established TCP connections
- Ordered by bytes sent descending to highlight highest-traffic connections
- Limited to top 50 connections to avoid overwhelming output
- Key columns: connection type, remote/local address and port, TCP state, bytes sent/received
- Useful for identifying heavy network consumers and verifying expected connections
