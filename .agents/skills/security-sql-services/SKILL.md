---
name: security-sql-services
description: >
  Catalog of QSYS2 SQL services and views for security investigation. Use when
  you need to run ad-hoc SQL queries beyond what the MCP tools provide — find
  the right view or table function for user profiles, object privileges, system
  values, network connections, exit programs, and more.
---

# Security SQL Services

These QSYS2 and SYSTOOLS services are available via `execute_sql` for
investigation beyond what the dedicated MCP tools provide.

## Security Services (QSYS2)

### User & Profile Analysis
| Service | Type | Use For |
|---------|------|---------|
| QSYS2.USER_INFO | VIEW | Full user profile attributes — status, special authorities, password settings, group membership |
| QSYS2.USER_INFO_BASIC | VIEW | Lightweight user profile summary — quick profile enumeration |
| QSYS2.GROUP_PROFILE_ENTRIES | VIEW | Group profile membership mapping — who belongs to which group |
| QSYS2.SPECIAL_AUTHORITY_INFO | TABLE | Users with each special authority — find all *ALLOBJ, *SECADM holders |
| QSYS2.PASSWORD_INFO | VIEW | Password policy compliance — expiration, last change, password level |

### Object Authority Analysis
| Service | Type | Use For |
|---------|------|---------|
| QSYS2.OBJECT_PRIVILEGES | VIEW | Object-level authority details — the core view for all authority analysis |
| QSYS2.AUTHORITY_COLLECTION | VIEW | Authority collection results — what authority was actually used (least-privilege analysis) |
| QSYS2.AUTHORIZATION_LIST_INFO | VIEW | Authorization list definitions — which lists exist |
| QSYS2.AUTHORIZATION_LIST_USER_INFO | VIEW | Users on each authorization list — who has access via lists |
| QSYS2.FUNCTION_USAGE | VIEW | Function usage settings — *ALLOBJ, SQL admin, etc. |

### Program & Object Analysis
| Service | Type | Use For |
|---------|------|---------|
| QSYS2.PROGRAM_INFO | VIEW | Program attributes — USRPRF(*OWNER/*USER) setting for adopted authority analysis |
| QSYS2.TRIGGER_INFO | VIEW | Trigger definitions on physical files — detect unauthorized triggers |
| QSYS2.COMMAND_INFO | VIEW | Command attributes — allowed-to-run (*ALWLMTUSR) and authority settings |
| QSYS2.LIBRARY_LIST_INFO | FUNCTION | Current library list composition and order — search path analysis |

### System Configuration
| Service | Type | Use For |
|---------|------|---------|
| QSYS2.SYSTEM_VALUE_INFO | VIEW | System security values — QSECURITY, QPWDLVL, QAUDCTL, QAUDLVL, QCRTAUT |
| QSYS2.EXIT_PROGRAM_INFO | VIEW | Registered exit programs — verify detective controls are in place |
| QSYS2.JOURNAL_INFO | VIEW | Journal configuration — audit completeness verification |
| QSYS2.OBJECT_LOCK_INFO | FUNCTION | Object locks — concurrent access analysis |

### Network & Session Analysis
| Service | Type | Use For |
|---------|------|---------|
| QSYS2.ACTIVE_JOB_INFO | FUNCTION | Active jobs — session monitoring, suspicious activity |
| QSYS2.NETSTAT_INFO | FUNCTION | Network connections — exposure analysis, open ports |
| QSYS2.HTTP_SERVER_INFO | VIEW | HTTP server configuration — web exposure assessment |
| QSYS2.SERVICES_INFO | VIEW | TCP/IP services configuration — which services are listening |

## Supporting Services

| Service | Type | Use For |
|---------|------|---------|
| QSYS2.SYSTEM_STATUS_INFO | VIEW | System status including security-relevant metrics |
| QSYS2.SOFTWARE_PRODUCT_INFO | VIEW | Installed software — vulnerability cross-reference |
| QSYS2.PTF_INFO | FUNCTION | PTF status — security patch verification |
| QSYS2.GROUP_PTF_INFO | FUNCTION | PTF group currency — security update compliance |
| QSYS2.IFS_OBJECT_INFO | FUNCTION | IFS object authority — web-exposed files |
| QSYS2.IFS_OBJECT_PRIVILEGES | FUNCTION | IFS authority details — permissions on stream files |
| QSYS2.DATA_QUEUE_INFO | VIEW | Data queue configuration — IPC security |
| QSYS2.OUTPUT_QUEUE_INFO | VIEW | Output queue authority — spool file security |
| QSYS2.MESSAGE_QUEUE_INFO | VIEW | Message queue authority settings |
| QSYS2.SUBSYSTEM_INFO | VIEW | Subsystem configuration — job initiation control |
| QSYS2.JOB_DESCRIPTION_INFO | VIEW | Job description authority and initial library list |
| QSYS2.SAVE_FILE_INFO | FUNCTION | Save file inventory — exfiltration detection |
| QSYS2.COMMUNICATIONS_ENTRY_INFO | VIEW | Communication entries — network access control |
| QSYS2.SQL_PLAN_CACHE_INFO | FUNCTION | SQL plan cache — detecting suspicious queries |

## Common Investigation Patterns

**Find all users with *ALLOBJ:**
```sql
SELECT * FROM QSYS2.USER_INFO WHERE SPECIAL_AUTHORITIES LIKE '%*ALLOBJ%'
```

**Check system security level:**
```sql
SELECT * FROM QSYS2.SYSTEM_VALUE_INFO WHERE SYSTEM_VALUE_NAME = 'QSECURITY'
```

**List adopted authority programs in a library:**
```sql
SELECT * FROM QSYS2.PROGRAM_INFO WHERE PROGRAM_SCHEMA = 'MYLIB' AND USER_PROFILE = '*OWNER'
```

**Find triggers on a file:**
```sql
SELECT * FROM QSYS2.TRIGGER_INFO WHERE EVENT_OBJECT_SCHEMA = 'MYLIB' AND EVENT_OBJECT_TABLE = 'MYFILE'
```

**Check exit program registrations:**
```sql
SELECT * FROM QSYS2.EXIT_PROGRAM_INFO ORDER BY EXIT_POINT_NAME
```
