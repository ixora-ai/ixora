---
name: storage
description: "IBM i storage management, ASP utilization, IFS file operations, object management, library analysis, spool file management, and disk space monitoring using SQL services via ibmi-mcp-server. Use when user asks about: (1) ASP capacity, disk usage, or storage health, (2) browsing or searching the IFS, (3) listing objects in libraries or checking authorities/locks, (4) viewing spool files, output queues, or printer configurations, (5) analyzing storage consumers by user or job, (6) replacing WRKDSKSTS, WRKLNK, WRKOBJOWN, WRKSPLF, WRKOUTQ commands, or (7) any IBM i storage, IFS, object, or spool management task."
---

# IBM i Storage, IFS, Object & Spool Management

Query, monitor, and analyze storage resources on IBM i using SQL views, table functions, and services from `QSYS2` and `SYSTOOLS`.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### Storage Services (QSYS2.ASP_INFO, QSYS2.SYSDISKSTAT, etc.)
**Purpose:** Monitor ASP utilization, disk health, and storage capacity

**Use for:**
- ASP capacity and usage percentages
- Disk unit status (SSD vs spinning disk)
- Disk I/O performance metrics
- Temporary storage consumption by job
- User storage consumption and quotas
- NVMe device health and temperature
- Replacing: WRKDSKSTS, WRKASPBRM

### IFS Services (QSYS2.IFS_OBJECT_STATISTICS)
**Purpose:** Browse, inspect, and search the Integrated File System

**Use for:**
- Directory listings with file type, size, and owner
- Detailed metadata for specific IFS objects
- Recursive file search by name pattern
- Replacing: WRKLNK, DSPF, QShell `ls`

### Object Services (QSYS2.OBJECT_STATISTICS, QSYS2.OBJECT_PRIVILEGES, etc.)
**Purpose:** Explore libraries, objects, authorities, and locks

**Use for:**
- Listing objects in a library by type
- Checking object and data authorities
- Viewing current locks and holding jobs
- Library inventory and sizing
- Replacing: WRKOBJOWN, WRKOBJ, DSPLIB, WRKOBJLCK, DSPOBJAUT

### Spool Services (QSYS2.OUTPUT_QUEUE_INFO, QSYS2.SPOOLED_FILE_INFO, etc.)
**Purpose:** Manage spool files, output queues, and printer configurations

**Use for:**
- Output queue inventory and status
- Spool file listings by queue, user, or job
- Reading spool file content line by line
- Identifying top spool storage consumers
- Printer file definitions
- Replacing: WRKSPLF, WRKOUTQ, DSPSPLF, WRKJOB OPTION(*SPLF)

## Key Capabilities

### ASP & Disk Monitoring
- **ASP Overview** - Capacity, usage percentage, storage type, disk unit count
- **Disk Unit Status** - Percent used, SSD vs DISK, capacity per unit
- **Disk I/O Metrics** - Read/write counts, response times, throughput
- **IASP Management** - Jobs on IASPs, vary-on/vary-off history and timing
- **NVMe Health** - Firmware, temperature, percentage used, available spare

### Storage Analysis
- **By User** - Storage consumed per user profile and ASP
- **By Job** - Temporary storage (bucket current/peak) by active job
- **By Library** - Total object sizes within a library
- **By Object** - Individual object sizes, creation dates, last-used timestamps

### IFS Operations
- **Directory Browsing** - List contents of any IFS path (non-recursive)
- **File Inspection** - Size, owner, CCSID, timestamps, authorization list
- **File Search** - Recursive search by name pattern (SQL LIKE syntax)
- **Key Directories** - `/home`, `/QSYS.LIB`, `/QOpenSys`, `/tmp`, `/var`, `/QIBM`

### Object Management
- **Library Discovery** - List libraries with optional name pattern filter
- **Object Exploration** - List objects by library and type (*FILE, *PGM, *SRVPGM, etc.)
- **Authority Inspection** - Object authority, data authority, public authority
- **Lock Analysis** - Lock state, lock type, holding job, thread ID

### Spool File Management
- **Output Queue Status** - Queue status, file count, writer info
- **Spool File Listing** - By queue (detailed), system-wide (lightweight), or by job
- **Content Reading** - Line-by-line spool file data via SYSTOOLS.SPOOLED_FILE_DATA
- **Storage Analysis** - Top consumers by user (files, pages, bytes)
- **Printer Files** - Printer file definitions and configuration

## Common Use Cases

### 1. ASP Health Check
Check overall storage capacity and utilization across all ASPs

### 2. Disk Space Analysis
- Identify disks approaching capacity thresholds
- Compare SSD vs spinning disk utilization
- Monitor disk I/O response times for performance issues

### 3. Storage Consumer Identification
- Find top storage consumers by user profile
- Identify jobs using excessive temporary storage
- Analyze library sizes for cleanup opportunities

### 4. IFS Navigation
- Browse directory trees step by step
- Find files by name pattern across the IFS
- Check file ownership, size, and CCSID

### 5. Library & Object Inventory
- Catalog objects in a library by type and size
- Find unused objects (last used timestamp analysis)
- Check object authorities for security review

### 6. Lock Troubleshooting
- Identify which jobs hold locks on an object
- Distinguish exclusive vs shared locks
- Resolve "object in use" situations

### 7. Spool File Review
- Find spool files for a specific user or job
- Preview report output before printing
- Identify output queues with accumulated files

### 8. Spool Storage Cleanup Planning
- Find top spool consumers by user
- Identify old or large spool files for deletion
- Analyze output queue accumulation trends

### 9. IASP Operations
- Check which jobs are active on an IASP before maintenance
- Review vary-on/vary-off history and operation timing
- Monitor IASP availability

### 10. NVMe Device Monitoring
- Check NVMe firmware levels and health indicators
- Monitor temperature and wear (percentage used)
- Review locking policy status for encryption

### 11. Object Authority Audit
- Check who has access to sensitive objects
- Identify overly permissive *PUBLIC authorities
- Review data-level permissions (read/add/update/delete)

## Key SQL Services

### Storage Views & Functions
| Service | Type | Purpose |
|---------|------|---------|
| `QSYS2.ASP_INFO` | View | ASP capacity, usage, storage type |
| `QSYS2.ASP_JOB_INFO` | View | Jobs active on IASPs |
| `QSYS2.ASP_VARY_INFO` | View | IASP vary operation history |
| `QSYS2.SYSDISKSTAT` | View/UDTF | Disk unit status and I/O metrics |
| `QSYS2.SYSTMPSTG` | View | Temporary storage by job |
| `QSYS2.USER_STORAGE` | View | Storage per user profile |
| `QSYS2.NVME_INFO` | View | NVMe device inventory and health |
| `QSYS2.LOCKING_POLICY_INFO` | View | NVMe locking policy status |

### IFS Functions
| Service | Type | Purpose |
|---------|------|---------|
| `QSYS2.IFS_OBJECT_STATISTICS` | UDTF | IFS directory listing and file metadata |

### Object Views & Functions
| Service | Type | Purpose |
|---------|------|---------|
| `QSYS2.OBJECT_STATISTICS` | UDTF | Objects in a library with size and metadata |
| `QSYS2.OBJECT_PRIVILEGES` | View | Object and data authority details |
| `QSYS2.OBJECT_LOCK_INFO` | View | Current locks on objects |

### Spool Views & Functions
| Service | Type | Purpose |
|---------|------|---------|
| `QSYS2.OUTPUT_QUEUE_INFO` | View | Output queue inventory and status |
| `QSYS2.OUTPUT_QUEUE_ENTRIES` | UDTF | Spool files in a specific output queue |
| `QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC` | View | System-wide spool file listing |
| `QSYS2.SPOOLED_FILE_INFO` | UDTF | Spool file attributes for a job |
| `SYSTOOLS.SPOOLED_FILE_DATA` | UDTF | Read spool file content line by line |

## Essential Columns

### ASP_INFO
ASP number, device description, state, type, total capacity, usage percentage, storage type, disk unit count, protected/unprotected capacity

### SYSDISKSTAT
Percent used, unit type (SSD/DISK), ASP number, unit number, capacity, disk usage, resource name, I/O read/write counts and response times (UDTF variant)

### IFS_OBJECT_STATISTICS
Path name, object type, data size, object owner, create timestamp, last used timestamp, last change timestamp, CCSID, authorization list, storage option

### OBJECT_STATISTICS
Object name, type, owner, definer, created timestamp, last used timestamp, size, text description

### OBJECT_PRIVILEGES
Object name, type, authorization name, object authority, data authority, individual permissions (operational, management, existence, alter, reference, read, add, update, delete, execute)

### OBJECT_LOCK_INFO
Object name, type, lock state, lock status, lock type, job name, lock scope, thread ID

### OUTPUT_QUEUE_INFO
Queue library, queue name, status, number of files, writer job name, writer status, description, order on queue

### SPOOLED_FILE_INFO
File name, file number, status, total pages, copies, output queue, create timestamp, size, user data, form type, printer file name

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| WRKDSKSTS | QSYS2.SYSDISKSTAT or QSYS2.ASP_INFO |
| WRKLNK | QSYS2.IFS_OBJECT_STATISTICS() |
| WRKOBJ | QSYS2.OBJECT_STATISTICS() |
| WRKOBJOWN | QSYS2.OBJECT_STATISTICS() + owner filter |
| WRKLIB | QSYS2.OBJECT_STATISTICS('QSYS', '*LIB') |
| DSPOBJAUT | QSYS2.OBJECT_PRIVILEGES |
| WRKOBJLCK | QSYS2.OBJECT_LOCK_INFO |
| WRKSPLF | QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC + user filter |
| WRKOUTQ | QSYS2.OUTPUT_QUEUE_INFO |
| DSPSPLF | SYSTOOLS.SPOOLED_FILE_DATA() |
| WRKJOB *SPLF | QSYS2.SPOOLED_FILE_INFO() |

## Best Practices

1. **Use UDTF parameters** - For SYSDISKSTAT and IFS_OBJECT_STATISTICS, use function parameters instead of WHERE clause for best performance
2. **Avoid IFS recursion on large trees** - Set SUBTREE_DIRECTORIES => 'NO' for directory listing; use 'YES' only for targeted searches
3. **Filter by ASP number** - When querying disk status, filter to a specific ASP to reduce result set
4. **Limit object listings** - Large libraries can have thousands of objects; always use FETCH FIRST with a reasonable limit
5. **Use OUTPUT_QUEUE_ENTRIES_BASIC for broad searches** - The basic view is lighter weight than the table function for system-wide spool queries
6. **Use SPOOLED_FILE_INFO for job-specific detail** - The table function provides richer attributes when you know the job name
7. **Check PERCENT_USED thresholds** - Alert when ASP or disk usage exceeds 80-90% capacity
8. **Monitor temporary storage** - Jobs with runaway BUCKET_CURRENT_SIZE can exhaust system temp storage
9. **Track last-used timestamps** - Use LAST_USED_TIMESTAMP on objects and IFS files to identify candidates for cleanup
10. **Combine services** - Join OBJECT_STATISTICS with OBJECT_PRIVILEGES for a complete object inventory with security posture

## Quick Examples

### Check ASP utilization
```sql
SELECT ASP_NUMBER, TOTAL_CAPACITY, CURRENT_USAGE_PERCENTAGE, STORAGE_TYPE
  FROM QSYS2.ASP_INFO
  ORDER BY ASP_NUMBER;
```

### Find disks over 80% full
```sql
SELECT PERCENT_USED, ASP_NUMBER, UNIT_NUMBER,
       CASE WHEN UNIT_TYPE = 1 THEN 'SSD' ELSE 'DISK' END AS STORAGE_TYPE,
       CAPACITY, RESOURCE_NAME
  FROM QSYS2.SYSDISKSTAT
  WHERE PERCENT_USED > 80
  ORDER BY PERCENT_USED DESC;
```

### List contents of /home directory
```sql
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER
  FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
    START_PATH_NAME => '/home',
    SUBTREE_DIRECTORIES => 'NO'))
  ORDER BY OBJECT_TYPE, PATH_NAME;
```

### Find largest objects in a library
```sql
SELECT OBJNAME, OBJTYPE, OBJSIZE, OBJOWNER, OBJTEXT
  FROM TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))
  ORDER BY OBJSIZE DESC
  FETCH FIRST 20 ROWS ONLY;
```

### List all libraries matching a pattern
```sql
SELECT OBJNAME AS LIBRARY_NAME, OBJOWNER, OBJCREATED, OBJTEXT, OBJSIZE
  FROM TABLE(QSYS2.OBJECT_STATISTICS('QSYS', '*LIB'))
  WHERE OBJNAME LIKE 'MY%'
  ORDER BY OBJNAME;
```

### Check locks on an object
```sql
SELECT SYSTEM_OBJECT_NAME, LOCK_STATE, LOCK_TYPE, JOB_NAME, LOCK_SCOPE
  FROM QSYS2.OBJECT_LOCK_INFO
  WHERE SYSTEM_OBJECT_SCHEMA = 'MYLIB'
    AND SYSTEM_OBJECT_NAME = 'MYFILE'
    AND OBJECT_TYPE = '*FILE';
```

### Find output queues with the most spool files
```sql
SELECT OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME,
       NUMBER_OF_FILES, OUTPUT_QUEUE_STATUS
  FROM QSYS2.OUTPUT_QUEUE_INFO
  ORDER BY NUMBER_OF_FILES DESC
  FETCH FIRST 20 ROWS ONLY;
```

### Find spool files for a user
```sql
SELECT SPOOLED_FILE_NAME, JOB_NAME, STATUS, TOTAL_PAGES, SIZE,
       CREATE_TIMESTAMP, OUTPUT_QUEUE_NAME
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  WHERE USER_NAME = 'MYUSER'
  ORDER BY CREATE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
```

## Reference Documentation

- [Storage Tools Reference](./references/storage-tools.md) - ASP, disk, temp storage, user storage, NVMe tools
- [IFS & Object Tools Reference](./references/ifs-and-object-tools.md) - IFS operations and object management tools
- [Spool Tools Reference](./references/spool-tools.md) - Output queue, spool file, and printer tools
- [Example SQL Patterns](./references/storage-management.sql) - Working query examples
- [IBM ASP_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-asp-info-view) - ASP information view
- [IBM SYSDISKSTAT](https://www.ibm.com/docs/en/i/7.5?topic=services-sysdiskstat-view) - Disk status view
- [IBM IFS_OBJECT_STATISTICS](https://www.ibm.com/docs/en/i/7.5?topic=services-ifs-object-statistics-table-function) - IFS statistics UDTF
- [IBM OBJECT_STATISTICS](https://www.ibm.com/docs/en/i/7.5?topic=services-object-statistics-table-function) - Object statistics UDTF
- [IBM OUTPUT_QUEUE_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-output-queue-info-view) - Output queue view
- [IBM SPOOLED_FILE_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-spooled-file-info-table-function) - Spool file UDTF
