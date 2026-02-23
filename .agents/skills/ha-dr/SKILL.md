---
name: ha-dr
description: "IBM i high availability and disaster recovery, journal management, save/restore operations, BRMS backup analysis, system mirroring, data migration, and replication monitoring using SQL services via ibmi-mcp-server"
---

# IBM i High Availability & Disaster Recovery

Monitor and analyze HA/DR environments on IBM i including journal management, save/restore operations, Db2 Mirror replication, Migrate While Active, media devices, and backup inventory using QSYS2 SQL services.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### QSYS2.JOURNAL_INFO / JOURNAL_RECEIVER_INFO / JOURNALED_OBJECTS
**Purpose:** Inspect journals, receiver chains, and journaled objects

**Use for:**
- Listing journals and their attached receivers
- Monitoring receiver sizes and lifecycle status
- Verifying which objects are journaled
- Auditing journaling coverage for critical production files
- Checking the system audit journal (QAUDJRN)
- Replacing: WRKJRN, DSPJRN, WRKJRNA

### QSYS2.SAVE_FILE_INFO / SAVE_FILE_OBJECTS
**Purpose:** Query save files, backup history, and saved object contents

**Use for:**
- Auditing backup history and save timestamps
- Finding which save file contains a specific object
- Inspecting save file contents with object-level detail
- Verifying backup completeness for libraries
- Replacing: DSPSAVF, WRKSAVF

### QSYS2.MEDIA_LIBRARY_INFO / TAPE_CARTRIDGE_INFO
**Purpose:** Inventory media library devices and tape cartridges

**Use for:**
- Checking tape drive availability and status
- Auditing tape cartridge inventory
- Finding unavailable or write-protected media
- Replacing: WRKMEDBRM, WRKTAPSTS

### QSYS2.MIRROR_INFO / MIRROR_CLUSTER_INFO / MIRROR_TAKEOVER_INFO
**Purpose:** Monitor Db2 Mirror replication status, cluster topology, and IP takeover

**Use for:**
- Verifying replication state across SYSBAS and IASPs
- Checking cluster node status and roles (primary/secondary)
- Auditing IP takeover group readiness
- Monitoring network redundancy groups (NRG) and RDMA links
- Tracking resynchronization progress after mirror events
- Reviewing replication inclusion/exclusion criteria

### QSYS2.MIGRATION_MANAGER_INFO / LIBRARY_MIGRATION_LIST / IFS_MIGRATION_LIST
**Purpose:** Monitor Migrate While Active environments

**Use for:**
- Checking overall migration environment status (nodes, stage, phase)
- Tracking library and IFS object migration progress
- Verifying completed migrations
- Estimating final synchronization cutover time
- Testing network bandwidth to the copy node

## Key Capabilities

### Journal Management
- **Journal Discovery** - List all journals, filter by library, identify journal types (LOCAL/REMOTE)
- **Receiver Monitoring** - Track receiver chain status, sizes, attach/detach timestamps
- **Journaled Object Tracking** - Verify which objects are journaled, check image settings
- **Audit Journal** - Inspect QAUDJRN for security-relevant event logging
- **Receiver Lifecycle** - Monitor ATTACHED, ONLINE, SAVED, FREED status progression

### Backup & Recovery
- **Save File Audit** - List save files with timestamps, object counts, and commands used
- **Object Recovery** - Search across all save files to locate where an object was saved
- **Save File Inspection** - Drill into a specific save file for object-level detail
- **Save-While-Active** - Check SAVE_ACTIVE_OPTION to verify concurrent backup capability
- **Target Release** - Track TARGET_RELEASE to verify cross-release restore compatibility

### Media Management
- **Tape Library Devices** - Check device status, resource names, models, and serial numbers
- **Tape Cartridge Inventory** - Audit cartridge availability, location, density, write protection
- **Device Availability** - Find VARIED ON/OFF devices for maintenance planning

### Db2 Mirror Replication
- **Replication Health** - Check REPLICATION_STATE across SYSBAS and all IASPs
- **Cluster Topology** - View node names, IP addresses, roles, and cluster status
- **IP Takeover** - Verify takeover groups are on their preferred nodes
- **Network Redundancy** - Monitor NRG link counts, load balancing, and status
- **RDMA Performance** - Track RDMA link traffic bytes and link state
- **Replication Criteria** - Audit inclusion/exclusion rules for replicated objects
- **Resynchronization** - Monitor pending resync entries after mirror events
- **Flight Recorder** - Verify diagnostic data capture configuration

### Migrate While Active
- **Migration Status** - Check source/copy node states, migration stage and phase
- **Library Migration** - Track library-based objects being migrated, find failures
- **IFS Migration** - Track IFS objects being migrated to the copy node
- **Migration Verification** - Confirm completed migrations with timing details
- **Cutover Planning** - Estimate final synchronization time for cutover windows
- **Network Bandwidth** - Measure bandwidth to copy node for capacity planning
- **Compression** - Review compression factors for data transfer efficiency

## Common Use Cases

### 1. Journal Health Check
Review all journals, their attached receivers, and identify oversized receivers that may impact IPL time or recovery operations.

### 2. Journaling Coverage Audit
Verify that critical production files are being journaled with appropriate image settings (*BOTH vs *AFTER) for point-in-time recovery.

### 3. Backup History Review
List recent save files and their contents to verify that scheduled backups completed successfully and contain expected objects.

### 4. Object Recovery Search
Find which save file contains a specific object (e.g., after accidental deletion) by searching across all save files on the system.

### 5. Media Inventory
Audit tape library devices and cartridge inventory to verify availability for scheduled backup windows.

### 6. Db2 Mirror Health Check
Verify replication is ACTIVE across all IASPs, cluster nodes are healthy, and IP takeover groups are on preferred nodes.

### 7. Network Redundancy Verification
Check NRG link counts and RDMA traffic to ensure mirror communication paths have proper redundancy and performance.

### 8. Resync Progress Monitoring
After a mirror event (suspend/resume, failover), monitor the object tracking list (OTL) to track resynchronization completion.

### 9. Migration Readiness Assessment
Check Migrate While Active environment status, estimate final synchronization time, and test network bandwidth for cutover planning.

### 10. Migration Progress Tracking
Monitor library and IFS object migration, identify failed migrations, and verify completed migrations with timing details.

### 11. Replication Criteria Review
Audit which objects and libraries are included or excluded from Db2 Mirror replication to ensure critical data is protected.

### 12. Receiver Chain Management
Monitor the journal receiver lifecycle (ATTACHED to ONLINE to SAVED to FREED) and identify receivers that need attention.

## Filter Parameters

### JOURNAL_INFO Filters
- `JOURNAL_LIBRARY` - Library containing the journal, or compare against `'*ALL'`

### JOURNAL_RECEIVER_INFO Filters
- `JOURNAL_LIBRARY` - Library containing the journal, or compare against `'*ALL'`
- `JOURNAL_NAME` - Specific journal name, or compare against `'*ALL'`

### SAVE_FILE_INFO Filters
- `SAVE_FILE_LIBRARY` - Library containing the save file
- `LIBRARY_NAME` - Library that was saved (source library)

### SAVE_FILE_OBJECTS (Table Function) Filters
- `SAVE_FILE` - Name of the save file to inspect (required)
- `SAVE_FILE_LIBRARY` - Library of the save file (required)
- `OBJECT_TYPE_FILTER` - Object type filter (`*ALL`, `*PGM`, `*FILE`, etc.)
- `DETAILED_INFO` - Detail level (`ALL` for complete info)

### MIRROR_INFO Filters
- `REPLICATION_STATE` - Filter by `'ACTIVE'`, `'SUSPENDED'`, `'INACTIVE'`

### REPLICATION_CRITERIA_INFO Filters
- `IASP_NAME` - Filter by IASP (e.g., `'*SYSBAS'`)

### RESYNC_STATUS Filters
- `ENDTIME IS NULL` - Show only pending (unprocessed) resync entries

### LIBRARY_MIGRATION_LIST Filters
- `TRACKING_STATE` - Filter by `'MIGRATING'`, `'TRACKED'`, `'COMPLETED'`
- `LIBRARY_NAME` - Filter by specific library

## Essential Columns

### JOURNAL_INFO
Journal name, library, type (LOCAL/REMOTE), attached receiver name/library, message queue

### JOURNAL_RECEIVER_INFO
Receiver name, library, journal name/library, attach/detach timestamps, status (ATTACHED/ONLINE/SAVED/FREED), size

### JOURNALED_OBJECTS
Object name, library, type, journal images (*BOTH/*AFTER), omit journal entry setting

### SAVE_FILE_INFO
Save file library/name, save timestamp, objects saved count, source library, save command, target release, save-active option

### SAVE_FILE_OBJECTS
Save file library/name, object library/name/type, save timestamp, object size, owner, create timestamp

### MIRROR_INFO
IASP name/number, replication state, mirror role, suspend state, auto-resume, default inclusion state, mirror state

### MIRROR_CLUSTER_INFO
Cluster name, device domain, node name/status/role, primary/secondary address

### MIGRATION_MANAGER_INFO
Entry type, source/copy node state, migration stage/phase, phase detail, qualified job name, source/copy/primary node

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| WRKJRN | QSYS2.JOURNAL_INFO |
| DSPJRN | QSYS2.JOURNAL_RECEIVER_INFO + JOURNALED_OBJECTS |
| WRKJRNA | QSYS2.JOURNAL_INFO + JOURNAL_RECEIVER_INFO |
| DSPSAVF | QSYS2.SAVE_FILE_OBJECTS (table function) |
| WRKSAVF | QSYS2.SAVE_FILE_INFO |
| WRKMEDBRM | QSYS2.MEDIA_LIBRARY_INFO + TAPE_CARTRIDGE_INFO |
| WRKTAPSTS | QSYS2.MEDIA_LIBRARY_INFO |
| SAVLIB | QSYS2.SAVE_FILE_INFO (verify via SAVE_COMMAND) |
| RSTLIB | QSYS2.SAVE_FILE_OBJECTS (find objects to restore) |

## Best Practices

1. **Monitor receiver sizes** - Large journal receivers increase IPL time and recovery windows. Detach and manage receivers regularly using CHGJRN.
2. **Journal critical objects** - All production database files should be journaled with `*BOTH` images for complete point-in-time recovery capability.
3. **Verify backup completeness** - After scheduled backups, query SAVE_FILE_INFO to confirm expected libraries were saved with correct timestamps.
4. **Use SAVE_FILE_OBJECTS table function** - For inspecting a specific save file, the table function variant is faster than the view which scans all save files.
5. **Check replication state regularly** - Monitor MIRROR_INFO for any IASP not in ACTIVE replication state; suspended replication means data is diverging.
6. **Verify IP takeover readiness** - Compare PREFERRED_NODE to CURRENT_NODE in MIRROR_TAKEOVER_INFO; mismatches indicate a previous failover that was not switched back.
7. **Track resync progress** - After mirror events, monitor RESYNC_STATUS with ENDTIME IS NULL to track how many objects still need resynchronization.
8. **Plan migration cutover windows** - Use ESTIMATE_FINAL_SYNCHRONIZATION_TIME and MIGRATION_NETWORK_BANDWIDTH before scheduling cutover to ensure adequate time.
9. **Audit replication criteria** - Periodically review REPLICATION_CRITERIA_INFO to ensure new libraries and objects are included in replication rules.
10. **Monitor RDMA link traffic** - Uneven traffic distribution across RDMA links may indicate load balancing issues or link degradation.

## Quick Examples

### List all journals with attached receivers
```sql
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_TYPE,
       ATTACHED_RECEIVER_NAME, ATTACHED_RECEIVER_LIBRARY
  FROM QSYS2.JOURNAL_INFO
  ORDER BY JOURNAL_LIBRARY, JOURNAL_NAME;
```

### Find oversized journal receivers
```sql
SELECT JOURNAL_RECEIVER_NAME, JOURNAL_RECEIVER_LIBRARY,
       JOURNAL_NAME, STATUS, SIZE
  FROM QSYS2.JOURNAL_RECEIVER_INFO
  ORDER BY SIZE DESC
  FETCH FIRST 10 ROWS ONLY;
```

### List recent save files
```sql
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, SAVE_TIMESTAMP,
       OBJECTS_SAVED, LIBRARY_NAME, SAVE_COMMAND
  FROM QSYS2.SAVE_FILE_INFO
  ORDER BY SAVE_TIMESTAMP DESC
  FETCH FIRST 20 ROWS ONLY;
```

### Search for a saved object across all save files
```sql
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, OBJECT_NAME,
       OBJECT_TYPE, SAVE_TIMESTAMP
  FROM QSYS2.SAVE_FILE_OBJECTS
  WHERE OBJECT_NAME = 'CUSTMAST'
  ORDER BY SAVE_TIMESTAMP DESC;
```

### Check Db2 Mirror replication status
```sql
SELECT IASP_NAME, REPLICATION_STATE, MIRROR_ROLE,
       SUSPEND_STATE, AUTO_RESUME
  FROM QSYS2.MIRROR_INFO
  ORDER BY IASP_NUMBER;
```

### View mirror cluster topology
```sql
SELECT CLUSTER_NAME, NODE_NAME, NODE_STATUS,
       NODE_ROLE, PRIMARY_ADDRESS
  FROM QSYS2.MIRROR_CLUSTER_INFO
  ORDER BY NODE_NAME;
```

### Check migration environment status
```sql
SELECT ENTRY_TYPE, SOURCE_NODE_STATE, COPY_NODE_STATE,
       MIGRATION_STAGE, MIGRATION_PHASE
  FROM QSYS2.MIGRATION_MANAGER_INFO
  ORDER BY ENTRY_TYPE;
```

### Find pending resync objects
```sql
SELECT IASP_NAME, LIBRARY_NAME, OBJECT_NAME,
       OBJECT_TYPE, RESYNC_TYPE, TRACKING_TIME
  FROM QSYS2.RESYNC_STATUS
  WHERE ENDTIME IS NULL
  ORDER BY TRACKING_TIME;
```

## Reference Documentation

- [Mirror Tools Reference](./references/mirror-tools.md) - Db2 Mirror monitoring tool definitions and SQL
- [Migration Tools Reference](./references/migration-tools.md) - Migrate While Active tool definitions and SQL
- [Backup Tools Reference](./references/backup-tools.md) - Save file and media tool definitions and SQL
- [Journal Tools Reference](./references/journal-tools.md) - Journal management tool definitions and SQL
- [Example SQL Patterns](./references/ha-dr-operations.sql) - Working query examples for HA/DR operations
- [IBM Db2 Mirror](https://www.ibm.com/docs/en/i/7.5?topic=availability-db2-mirror) - Db2 Mirror documentation
- [IBM Journal Management](https://www.ibm.com/docs/en/i/7.5?topic=management-journal) - Journal management documentation
- [IBM Backup and Recovery](https://www.ibm.com/docs/en/i/7.5?topic=concepts-backup-recovery) - Backup and recovery documentation
