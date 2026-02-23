---
name: performance
description: "System performance monitoring, CPU and memory analysis, disk utilization, memory pool management, system health assessment, and resource tracking on IBM i using SQL services via ibmi-mcp-server"
---

# IBM i Performance Monitoring & System Health

Monitor system performance, analyze resource utilization, and assess overall system health on IBM i using QSYS2 SQL services including `SYSTEM_STATUS`, `SYSTEM_ACTIVITY_INFO`, `MEMORY_POOL`, `SYSDISKSTAT`, and `ASP_INFO`.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### QSYS2.SYSTEM_STATUS
**Purpose:** Overall system performance statistics with CPU, memory, jobs, and I/O metrics

**Use for:**
- System-wide CPU utilization (total, interactive, batch, database)
- Total and available main storage
- Job counts (active, total, maximum)
- System ASP storage capacity and utilization
- Elapsed statistics with baseline reset
- Replacing: WRKSYSSTS

### QSYS2.SYSTEM_ACTIVITY_INFO
**Purpose:** Current system activity with real-time resource utilization per pool

**Use for:**
- Per-pool CPU utilization percentages
- Per-pool page fault rates
- Active-to-pool and wait-to-ineligible transitions
- Real-time activity snapshot
- Replacing: WRKSYSACT

### QSYS2.MEMORY_POOL
**Purpose:** Memory pool sizes, thread utilization, and paging statistics

**Use for:**
- Pool sizing (current, defined, reserved, maximum)
- Thread counts per pool (current, active maximum)
- Page fault rates and paging activity
- Pool-level elapsed statistics with baseline reset
- Replacing: WRKSHRPOOL

### QSYS2.SYSDISKSTAT
**Purpose:** Physical disk unit status, capacity, and utilization

**Use for:**
- Disk capacity and percent used per unit
- ASP assignment per disk unit
- Disk type and model identification
- Disk status and error detection
- Replacing: WRKDSKSTS

### QSYS2.ASP_INFO
**Purpose:** Auxiliary Storage Pool capacity, availability, and configuration

**Use for:**
- ASP capacity and available space
- ASP percent used and growth tracking
- Storage status and overflow recovery
- Multi-ASP environment analysis
- Replacing: WRKDSKSTS (ASP summary)

### QSYS2.SYSTEM_VALUE_INFO
**Purpose:** System values affecting performance and configuration

**Use for:**
- Machine pool and base pool sizing (QMCHPOOL, QBASPOOL)
- Job limits (QTOTJOB, QACTJOB)
- Security-related values impacting performance
- Configuration health assessment

### QSYS2.NETSTAT_INFO
**Purpose:** TCP/IP connection status and network traffic

**Use for:**
- Active remote connections count
- Connection types and states
- Bytes sent/received per connection
- Network health assessment

## Key Capabilities

### CPU Monitoring
- **System-wide CPU** - Total, interactive, batch, and database CPU utilization
- **Elapsed CPU** - Delta measurements over time intervals with baseline reset
- **Per-pool CPU** - CPU utilization broken down by memory pool
- **Top consumers** - Active jobs ranked by CPU time or elapsed CPU percentage

### Memory Analysis
- **Main storage** - Total, available, and percent used
- **Memory pools** - Individual pool sizes, defined vs. current, reserved
- **Temporary storage** - Named and unnamed temp storage bucket usage
- **Page faults** - Pool-level and system-level page fault tracking

### Disk & Storage
- **Disk units** - Capacity, percent used, type, model, and status per unit
- **ASP analysis** - Per-ASP capacity, available space, percent used
- **Storage growth** - Track utilization trends for capacity planning
- **System ASP** - Overall system ASP from SYSTEM_STATUS

### Pool Management
- **Pool sizing** - Current, defined, maximum, and reserved sizes
- **Thread utilization** - Active threads vs. maximum allowed per pool
- **Activity rates** - Active-to-pool, wait-to-ineligible transitions
- **Paging** - Database and non-database page fault rates

### System Status
- **Job counts** - Active jobs, total jobs, maximum jobs allowed
- **System ASP** - Overall storage capacity and utilization
- **Restricted state** - Whether system is in restricted state
- **IPL information** - Last IPL type, date, and elapsed time

## Common Use Cases

### 1. System Performance Snapshot
Get a comprehensive view of CPU, memory, jobs, and storage utilization

### 2. CPU Bottleneck Analysis
- Identify system-wide CPU saturation levels
- Find top CPU-consuming jobs across subsystems
- Measure elapsed CPU over time intervals

### 3. Memory Pool Tuning
- Compare current pool sizes to defined sizes
- Identify pools with high page fault rates
- Evaluate thread utilization vs. maximum allowed
- Detect over-allocated or under-allocated pools

### 4. Disk Capacity Planning
- Monitor disk unit utilization percentages
- Track ASP growth over time
- Identify ASPs approaching capacity thresholds
- Detect failed or degraded disk units

### 5. Temporary Storage Analysis
- Track named temporary storage bucket usage
- Monitor unnamed temp storage consumption
- Identify peak temporary storage periods

### 6. Network Health Check
- Count active remote connections
- Analyze connection patterns and traffic
- Detect unusual network activity

### 7. System Configuration Review
- Audit system values against best practices
- Check job limits and pool sizing parameters
- Validate security-related configuration

### 8. Collection Services Review
- Verify Collection Services is active
- Check category settings and collection intervals
- Ensure performance data is being captured

### 9. HTTP Server Monitoring
- Track HTTP server connections (normal and SSL)
- Monitor request/response rates and rejection counts
- Analyze active and idle thread ratios

### 10. System Health Assessment
- Red/Yellow/Green status per domain (CPU, memory, disk, network)
- Top items needing attention with specific actions
- Trend indicators for capacity planning

### 11. Elapsed Statistics Collection
- Reset baseline and measure performance deltas
- Compare metrics over defined time intervals
- Track performance degradation or improvement

## Essential Columns

### SYSTEM_STATUS
System ASP capacity/used, total/available main storage, CPU utilization (total, interactive, batch, database, uncapped), active jobs, total jobs, maximum jobs, restricted state, IPL info, elapsed time, elapsed CPU percentages

### MEMORY_POOL
Pool name, pool ID, current size, defined size, reserved size, maximum size, current threads, maximum active threads, database faults, non-database faults, active-to-pool, wait-to-ineligible, pool activity level

### SYSDISKSTAT
Unit number, unit type, capacity, percent used, ASP number, disk type, disk model, status, protection type, compression status

### ASP_INFO
ASP number, device description, resource name, disk type, disk model, total capacity, total capacity available, percent used, storage status, overflow recovery

### SYSTEM_ACTIVITY_INFO
Pool ID, pool name, CPU utilization, database page faults, non-database page faults, active-to-pool transitions, wait-to-ineligible transitions

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| WRKSYSSTS | SYSTEM_STATUS() |
| WRKSYSACT | SYSTEM_ACTIVITY_INFO() |
| WRKDSKSTS | SYSDISKSTAT / ASP_INFO |
| WRKSHRPOOL | MEMORY_POOL() |
| DSPSYSVAL | SYSTEM_VALUE_INFO |
| NETSTAT | NETSTAT_INFO |
| WRKCFGSTS *LIN | NETSTAT_INFO (partial) |

## Best Practices

1. **Use RESET_STATISTICS** - Always reset for SYSTEM_STATUS and MEMORY_POOL to get meaningful elapsed metrics
2. **Use DETAILED_INFO => 'ALL'** - For SYSTEM_STATUS, use ALL to get the complete set of CPU and storage metrics
3. **Monitor trends, not snapshots** - Single readings can be misleading; collect multiple samples over time
4. **Set thresholds** - Red: >90% utilization, Yellow: >75%, Green: <75% for disk and ASP
5. **Check all ASPs** - In multi-ASP environments, monitor each ASP independently
6. **Watch page faults** - High page fault rates indicate memory pool sizing issues
7. **Correlate metrics** - High CPU with high page faults suggests memory pressure causing CPU overhead
8. **Monitor temp storage** - Runaway temporary storage can fill the system ASP
9. **Use Collection Services** - Ensure Collection Services is active for historical trend analysis
10. **Filter wisely** - Use SUBSYSTEM_LIST_FILTER on ACTIVE_JOB_INFO to scope CPU analysis

## Quick Examples

### Get system status with all metrics
```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')) X;
```

### Check memory pool sizes and threads
```sql
SELECT POOL_NAME, CURRENT_SIZE, DEFINED_SIZE,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS, RESERVED_SIZE
  FROM TABLE(QSYS2.MEMORY_POOL(RESET_STATISTICS => 'YES')) X;
```

### List disk units with utilization
```sql
SELECT UNIT_NUMBER, UNIT_TYPE, CAPACITY, PERCENT_USED,
       ASP_NUMBER, DISK_TYPE, STATUS
  FROM QSYS2.SYSDISKSTAT
  ORDER BY ASP_NUMBER, UNIT_NUMBER;
```

### Check ASP capacity and available space
```sql
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, TOTAL_CAPACITY,
       TOTAL_CAPACITY_AVAILABLE, PERCENT_USED, STORAGE_STATUS
  FROM QSYS2.ASP_INFO
  ORDER BY ASP_NUMBER;
```

### Count active remote connections
```sql
SELECT COUNT(REMOTE_ADDRESS) AS REMOTE_CONNECTIONS
  FROM QSYS2.NETSTAT_INFO
  WHERE TCP_STATE = 'ESTABLISHED'
    AND REMOTE_ADDRESS NOT IN ('::1', '127.0.0.1');
```

### Find top CPU consumers
```sql
SELECT JOB_NAME, AUTHORIZATION_NAME, CPU_TIME, ELAPSED_CPU_PERCENTAGE
  FROM TABLE(QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QUSRWRK,QBATCH,QSYSWRK'))
  ORDER BY CPU_TIME DESC
  FETCH FIRST 10 ROWS ONLY;
```

### Get current system activity per pool
```sql
SELECT * FROM TABLE(QSYS2.SYSTEM_ACTIVITY_INFO());
```

### Check temporary storage usage
```sql
SELECT REPLACE(UPPER(REPLACE(GLOBAL_BUCKET_NAME, '*', '')), ' ', '_') AS NAME,
       BUCKET_CURRENT_SIZE AS CURRENT_SIZE, BUCKET_PEAK_SIZE AS PEAK_SIZE
  FROM QSYS2.SYSTMPSTG
  WHERE GLOBAL_BUCKET_NAME IS NOT NULL;
```

## Reference Documentation

- [Performance Tools Reference](./references/performance-tools.md) - Complete tool definitions and SQL
- [System Health Tools Reference](./references/system-health-tools.md) - Complete tool definitions and SQL
- [Example SQL Patterns](./references/performance-monitoring.sql) - Working query examples
- [IBM SYSTEM_STATUS](https://www.ibm.com/docs/en/i/7.5?topic=services-system-status-table-function) - SYSTEM_STATUS documentation
- [IBM MEMORY_POOL](https://www.ibm.com/docs/en/i/7.5?topic=services-memory-pool-table-function) - MEMORY_POOL documentation
- [IBM SYSDISKSTAT](https://www.ibm.com/docs/en/i/7.5?topic=services-sysdiskstat-view) - Disk statistics view
- [IBM ASP_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-asp-info-view) - ASP information view
