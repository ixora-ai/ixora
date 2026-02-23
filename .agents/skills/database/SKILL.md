---
name: database
description: "Db2 for i database management, SQL query generation, schema discovery, index analysis, database performance monitoring, application SQL analysis, and database utility operations via ibmi-mcp-server. Use when user asks about: (1) discovering schemas, tables, or columns, (2) writing SQL queries for Db2 for i, (3) analyzing database performance or plan cache, (4) inspecting MTIs or index advice, (5) diagnosing SQL errors or SQLCODE lookup, (6) comparing files or checking catalog health, (7) replacing DSPFD, DSPFFD, DSPDBR, PRTSQLINF commands, or (8) any IBM i database task."
---

# IBM i Database Management & SQL Analysis

Query, monitor, and analyze Db2 for i databases using QSYS2 catalog views, SQL services, and SYSTOOLS utilities.

## Available Tools

The `ibmi-mcp-server` should already be connected with three available tools:
- `describe_sql_object`
- `execute_sql`
- `validate_query`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to get column information for a given table, or function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### Text-to-SQL (Schema Discovery & Query Generation)
**Purpose:** Discover schemas, explore table structures, validate and execute SQL queries

**Use for:**
- Listing tables, views, and physical files in a schema
- Getting column definitions and data types
- Validating SQL syntax before execution
- Sampling table data for exploration
- Getting table statistics (row counts, sizes, last used)
- Replacing: DSPFD, DSPFFD, DSPPFM

### Database Performance
**Purpose:** Monitor database performance, query supervision, active queries, and MTI analysis

**Use for:**
- Checking database monitor status (active/inactive)
- Reviewing Query Supervisor threshold rules
- Inspecting active queries and their MTI usage
- Analyzing Maintained Temporary Indexes on specific tables
- Plan cache management and event monitoring
- Replacing: PRTSQLINF, STRDBMON, ENDDBMON

### Database Application
**Purpose:** Diagnose SQL errors, parse statements, look up SQLCODEs, and work with SQL naming

**Use for:**
- Querying the SQL error log for recent failures
- Parsing SQL statements to extract referenced objects
- Looking up SQLCODE message text and severity
- Properly delimiting SQL identifiers
- Investigating application SQL failures and patterns
- Replacing: PRTSQLINF (error analysis)

### Database Utility
**Purpose:** File inventory, catalog health, file comparison, dependency analysis, and data validation

**Use for:**
- Inventorying database files in a library
- Getting member-level statistics (row counts, sizes, timestamps)
- Checking catalog consistency (DBXREF analysis)
- Comparing files across test and production libraries
- Finding all dependents of a file (views, indexes, triggers, programs)
- Validating data integrity after migrations
- Replacing: DSPFD, DSPDBR, DSPFFD, DSPPFM

## Key Capabilities

### Schema Discovery & Exploration
- **Table Listing** - Tables, views, and physical files with row counts and column counts
- **Column Inspection** - Column names, data types, lengths, nullability via describe_sql_object
- **Data Sampling** - Generate and execute sample queries to preview table data
- **Table Statistics** - Row counts, physical size, last used timestamp, deleted rows
- **Object Statistics** - Size in bytes, days used count, last change timestamp

### SQL Query Generation
- **Natural Language to SQL** - Translate questions into valid Db2 for i queries
- **Query Validation** - Validate syntax using QSYS2.PARSE_STATEMENT before execution
- **Schema-Qualified Names** - Always use SCHEMA.TABLE format for unambiguous references
- **IBM i Conventions** - EBCDIC collation, 10-char column names, FETCH FIRST N ROWS ONLY

### Performance Monitoring
- **Database Monitors** - List active/inactive monitors with start/end timestamps
- **Query Supervisor** - Threshold rules, types, values, and scope
- **Active Queries** - Currently running queries with estimated time, rows, and I/O
- **MTI Analysis** - Maintained Temporary Indexes: status, usage counts, sizes, key columns
- **Plan Cache** - Snapshot, event monitoring, top-N queries, cache sizing

### Index Analysis
- **Index Advice** - QSYS2.SYSIXADV for recommended indexes
- **MTI Tracking** - Which MTIs have been created and used since IPL
- **Usage Statistics** - MTI query use count, last used timestamp, size
- **Permanent Index Recommendations** - Evaluate MTIs for promotion to permanent indexes

### SQL Error Diagnostics
- **Error Log** - QSYS2.SQL_ERROR_LOG with SQLCODE, SQLSTATE, program, statement text
- **SQLCODE Lookup** - Message ID, text, severity, and help via SYSTOOLS.SQLCODE_INFO
- **Statement Parsing** - Extract referenced objects from SQL text
- **Name Delimiting** - Properly quote identifiers for dynamic SQL generation

### Database Health & Utilities
- **File Inventory** - QSYS2.SYSFILES with file type, record length, CCSID, member count
- **Member Statistics** - QSYS2.SYSMEMBERSTAT with row counts, sizes, timestamps per member
- **Catalog Analysis** - QSYS2.ANALYZE_CATALOG for constraint and cross-reference checks
- **File Comparison** - QSYS2.COMPARE_FILE for structure and data parity between libraries
- **Dependency Analysis** - SYSTOOLS.RELATED_OBJECTS for views, indexes, triggers, programs
- **Data Validation** - SYSTOOLS.VALIDATE_DATA for integrity checks after migrations

## Common Use Cases

### 1. Schema Exploration
Discover what tables exist in a schema, their sizes, and column structures

### 2. Text-to-SQL Query Generation
Translate natural language questions into valid Db2 for i SQL statements

### 3. Query Performance Analysis
Identify slow queries via plan cache snapshots, active query inspection, and MTI usage

### 4. Index Optimization
Review index advice, analyze MTI usage patterns, and recommend permanent index creation

### 5. SQL Error Investigation
Trace SQL failures through the error log, look up SQLCODE meanings, and identify patterns

### 6. Database Health Check
Analyze catalog integrity, validate data quality, and inventory file structures

### 7. Impact Analysis
Before modifying a file, find all dependent objects (views, logical files, indexes, triggers, programs)

### 8. File Comparison
Compare file structures and data between test and production libraries

### 9. Plan Cache Management
Capture snapshots, monitor events, and analyze the heaviest queries in the plan cache

### 10. Migration Validation
After data migrations, validate data integrity and compare source/target file structures

### 11. Database Monitor Analysis
Check which database monitors are running and analyze their captured data

### 12. Query Supervisor Configuration
Review and understand the performance guardrails (thresholds) set for query execution

## Key Catalog Views and Services

### QSYS2 Catalog Views
- `QSYS2.SYSTABLES` - Table metadata (schema, name, type, text, column count)
- `QSYS2.SYSTABLESTAT` - Table statistics (row counts, deleted rows, timestamps)
- `QSYS2.SYSCOLUMNS` - Column definitions (name, data type, length, nullable)
- `QSYS2.SYSIXADV` - Index advice (recommended indexes, MTI usage counts)
- `QSYS2.SYSINDEXES` - Existing index definitions
- `QSYS2.SYSKEYS` - Index key columns
- `QSYS2.SYSFILES` - File-level attributes (type, record length, CCSID, REUSEDLT)
- `QSYS2.SYSMEMBERSTAT` - Member-level statistics

### QSYS2 Table Functions
- `QSYS2.OBJECT_STATISTICS()` - Object size, last used, days used
- `QSYS2.PARSE_STATEMENT()` - Validate SQL syntax and extract referenced objects
- `QSYS2.ACTIVE_QUERY_INFO()` - Currently running queries with MTI counts
- `QSYS2.MTI_INFO()` - Maintained Temporary Indexes for a table
- `QSYS2.ANALYZE_CATALOG()` - Catalog consistency checks
- `QSYS2.COMPARE_FILE()` - File structure and data comparison
- `QSYS2.DATABASE_MONITOR_INFO` - Database monitor status

### SYSTOOLS Utilities
- `SYSTOOLS.SQLCODE_INFO()` - SQLCODE message lookup
- `SYSTOOLS.RELATED_OBJECTS()` - Object dependency analysis
- `SYSTOOLS.VALIDATE_DATA()` - Data integrity validation
- `SYSTOOLS.ACT_ON_INDEX_ADVICE` - Create indexes from advice (write operation)
- `SYSTOOLS.HARVEST_INDEX_ADVICE` - Harvest index creation SQL (write operation)

## Essential Columns

### SYSTABLES
Table schema, table name, table type (T/V/P), table text, column count, last altered timestamp

### SYSTABLESTAT
Row count, deleted rows, data size, last change timestamp, last used timestamp

### SYSIXADV
Table schema, table name, index type, key columns, times advised, MTI used count, MTI created count, last MTI used timestamp

### SYSFILES
File name, library, file type, description, record length, REUSEDLT, number of rows, member count, CCSID

### SYSMEMBERSTAT
Table schema, table name, member name, row count, deleted rows, data size, last used/changed/saved timestamps

### SQL_ERROR_LOG
SQLCODE, SQLSTATE, program library, program name, statement text, logged time, job name, user name, message text

## CL Command Migration

| CL Command | SQL Equivalent |
|------------|----------------|
| DSPFD (file description) | QSYS2.SYSTABLES + QSYS2.SYSFILES |
| DSPFFD (field descriptions) | QSYS2.SYSCOLUMNS + describe_sql_object |
| DSPDBR (database relations) | SYSTOOLS.RELATED_OBJECTS() |
| DSPPFM (physical file member) | SELECT * FROM SCHEMA.TABLE FETCH FIRST N ROWS ONLY |
| PRTSQLINF (SQL info) | QSYS2.SQL_ERROR_LOG + plan cache services |
| STRDBMON (start DB monitor) | QSYS2.DATABASE_MONITOR_INFO |
| ENDDBMON (end DB monitor) | QSYS2.DATABASE_MONITOR_INFO |
| DSPFD TYPE(*MBR) | QSYS2.SYSMEMBERSTAT |
| WRKOBJ TYPE(*FILE) | QSYS2.SYSFILES + QSYS2.OBJECT_STATISTICS() |

## Best Practices

1. **Use fully qualified names** - Always use SCHEMA.TABLE (e.g., QIWS.QCUSTCDT) to avoid library list ambiguity
2. **Validate before executing** - Always use `validate_query` or QSYS2.PARSE_STATEMENT before running generated SQL
3. **Start with schema discovery** - Use `list_tables_in_schema` before writing queries against unfamiliar schemas
4. **Check table statistics first** - Use `get_table_statistics` to understand row counts and sizes before querying large tables
5. **Use FETCH FIRST N ROWS ONLY** - Always limit result sets, especially on production systems with large tables
6. **Leverage describe_sql_object** - Use this to inspect column definitions before writing WHERE clauses or JOINs
7. **Review index advice before creating** - Check QSYS2.SYSIXADV and MTI_INFO before recommending new indexes
8. **Use UPPER() for comparisons** - EBCDIC collation may cause unexpected results; normalize with UPPER()
9. **Check dependencies before changes** - Always use `find_related_objects` before altering or dropping database files
10. **Confirm write operations** - Plan cache operations, index creation, and DDL generation require user confirmation

## Quick Examples

### List tables in a schema
```sql
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, TABLE_TEXT,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS
  FROM QSYS2.SYSTABLES T
  LEFT JOIN QSYS2.SYSTABLESTAT S
    ON T.TABLE_SCHEMA = S.TABLE_SCHEMA AND T.TABLE_NAME = S.TABLE_NAME
  WHERE T.TABLE_SCHEMA = 'MYLIB'
  ORDER BY TABLE_NAME;
```

### Get column details for a table
```sql
SELECT COLUMN_NAME, DATA_TYPE, LENGTH, NUMERIC_SCALE,
       IS_NULLABLE, COLUMN_TEXT
  FROM QSYS2.SYSCOLUMNS
  WHERE TABLE_SCHEMA = 'MYLIB' AND TABLE_NAME = 'MYTABLE'
  ORDER BY ORDINAL_POSITION;
```

### Find index advice with MTI usage since IPL
```sql
WITH last_ipl(ipl_time) AS (
  SELECT job_entered_system_time
    FROM TABLE(QSYS2.JOB_INFO(
      JOB_STATUS_FILTER => '*ACTIVE', JOB_USER_FILTER => 'QSYS')) x
    WHERE job_name = '000000/QSYS/SCPF'
)
SELECT mti_used, mti_created, i.*
  FROM last_ipl, QSYS2.SYSIXADV i
  WHERE last_mti_used > ipl_time
     OR last_mti_used_for_stats > ipl_time
  ORDER BY mti_used DESC;
```

### Check active database monitors
```sql
SELECT MONITOR_ID, MONITOR_LIBRARY, MONITOR_FILE,
       MONITOR_STATUS, MONITOR_TYPE, MONITOR_START_TIMESTAMP
  FROM QSYS2.DATABASE_MONITOR_INFO
  ORDER BY MONITOR_STATUS, MONITOR_ID;
```

### Query the SQL error log
```sql
SELECT LOGGED_SQLCODE, LOGGED_SQLSTATE, PROGRAM_NAME,
       STATEMENT_TEXT, LOGGED_TIME, USER_NAME, MESSAGE_TEXT
  FROM QSYS2.SQL_ERROR_LOG
  ORDER BY LOGGED_TIME DESC
  FETCH FIRST 50 ROWS ONLY;
```

### Find all dependents of a file
```sql
SELECT *
  FROM TABLE(SYSTOOLS.RELATED_OBJECTS(
    LIBRARY_NAME => 'MYLIB', FILE_NAME => 'MYFILE'))
  ORDER BY 1;
```

### Analyze MTIs on a specific table
```sql
SELECT TABLE_SCHEMA, TABLE_NAME, MTI_STATUS,
       MTI_QUERY_USE_COUNT, MTI_SIZE,
       MTI_KEY_COLUMNS_COUNT, MTI_LAST_QUERY_USE
  FROM TABLE(QSYS2.MTI_INFO('MYLIB', 'MYTABLE'))
  ORDER BY MTI_QUERY_USE_COUNT DESC;
```

### Compare files between two libraries
```sql
SELECT *
  FROM TABLE(QSYS2.COMPARE_FILE(
    LIBRARY1 => 'TESTLIB', FILE1 => 'CUSTMAST',
    LIBRARY2 => 'PRODLIB', FILE2 => 'CUSTMAST'))
  ORDER BY ATTRIBUTE_NAME;
```

## Reference Documentation

- [Text-to-SQL Tools Reference](./references/text2sql-tools.md) - Schema discovery, validation, sampling tools
- [Database Performance Tools Reference](./references/db-performance-tools.md) - Monitors, query supervisor, MTI tools
- [Database Utility Tools Reference](./references/db-utility-tools.md) - File inventory, catalog, comparison, dependency tools
- [Example SQL Patterns](./references/database-queries.sql) - Working query examples for database analysis
- [IBM Db2 for i SQL Services](https://www.ibm.com/docs/en/i/7.5?topic=services-sql) - Full SQL services reference
- [IBM QSYS2 Catalog Views](https://www.ibm.com/docs/en/i/7.5?topic=views-catalog) - System catalog documentation
