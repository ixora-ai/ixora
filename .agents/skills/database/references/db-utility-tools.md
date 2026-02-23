# Database Utility Tools Reference

Tools for database file inventory, member statistics, catalog analysis, file comparison, dependency analysis, and data validation on Db2 for i. This reference also covers the database application tools for SQL error diagnostics and statement analysis.

## Database Utility Tools

### list_sysfiles

**Description:** List database files and their attributes from QSYS2.SYSFILES. Shows file name, library, type, record length, reuse deleted records setting, and more. Use this for an inventory of files in a library or to check file-level attributes like REUSEDLT.

**Domain:** db-utility
**Category:** file-inventory

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `library_filter` | string | No | `*ALL` | Library name to filter files. Use '*ALL' for all libraries |
| `limit` | integer | No | 100 | Maximum number of files to return |

#### SQL Statement

```sql
SELECT TABLE_NAME AS FILE_NAME, LIB_NAME AS LIBRARY, FILE_TYPE,
       TABLE_TEXT AS DESCRIPTION, RECORD_LENGTH, REUSEDLT,
       NUMBER_ROWS, MBR_COUNT, CCSID
  FROM QSYS2.SYSFILES
  WHERE :library_filter = '*ALL' OR LIB_NAME = UPPER(:library_filter)
  ORDER BY LIB_NAME, TABLE_NAME
  FETCH FIRST :limit ROWS ONLY
```

#### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| FILE_NAME | VARCHAR | Name of the database file |
| LIBRARY | VARCHAR | Library containing the file |
| FILE_TYPE | VARCHAR | File type (e.g., DATA, SOURCE) |
| DESCRIPTION | VARCHAR | Text description of the file |
| RECORD_LENGTH | INTEGER | Record format length in bytes |
| REUSEDLT | VARCHAR | Whether deleted record space is reused (YES/NO) |
| NUMBER_ROWS | BIGINT | Number of rows in the file |
| MBR_COUNT | INTEGER | Number of members in the file |
| CCSID | INTEGER | Coded character set identifier |

---

### get_member_statistics

**Description:** Get member-level statistics from QSYS2.SYSMEMBERSTAT including row counts, deleted rows, last used timestamp, and data size. Useful for identifying unused or bloated members within physical files.

**Domain:** db-utility
**Category:** member-statistics

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_filter` | string | No | `*ALL` | Schema (library) to filter. Use '*ALL' for all schemas |
| `table_filter` | string | No | (empty) | Table (file) name to filter. Leave empty for all tables in the schema |
| `limit` | integer | No | 100 | Maximum number of member rows to return |

#### SQL Statement

```sql
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_PARTITION AS MEMBER_NAME,
       NUMBER_ROWS, NUMBER_DELETED_ROWS, DATA_SIZE,
       LAST_USED_TIMESTAMP, LAST_CHANGE_TIMESTAMP, LAST_SAVE_TIMESTAMP
  FROM QSYS2.SYSMEMBERSTAT
  WHERE (:schema_filter = '*ALL' OR TABLE_SCHEMA = UPPER(:schema_filter))
    AND (:table_filter = '' OR TABLE_NAME = UPPER(:table_filter))
  ORDER BY TABLE_SCHEMA, TABLE_NAME, TABLE_PARTITION
  FETCH FIRST :limit ROWS ONLY
```

#### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| TABLE_SCHEMA | VARCHAR | Schema (library) name |
| TABLE_NAME | VARCHAR | Table (file) name |
| MEMBER_NAME | VARCHAR | Member (partition) name |
| NUMBER_ROWS | BIGINT | Number of active rows |
| NUMBER_DELETED_ROWS | BIGINT | Number of deleted but not reclaimed rows |
| DATA_SIZE | BIGINT | Data size in bytes |
| LAST_USED_TIMESTAMP | TIMESTAMP | When the member was last used |
| LAST_CHANGE_TIMESTAMP | TIMESTAMP | When the member data was last changed |
| LAST_SAVE_TIMESTAMP | TIMESTAMP | When the member was last saved |

#### Notes

- High NUMBER_DELETED_ROWS indicates the file may benefit from RGZPFM (reorganize)
- LAST_USED_TIMESTAMP helps identify members that haven't been accessed recently
- Compare DATA_SIZE across members to find size anomalies

---

### analyze_catalog

**Description:** Analyze the SQL catalog for inconsistencies using QSYS2.ANALYZE_CATALOG. Checks for constraint mismatches (DBXREF), orphan objects, or other catalog anomalies in a given library. Useful for database health checks.

**Domain:** db-utility
**Category:** catalog-analysis

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `option` | string | No | `DBXREF` | Analysis option: 'DBXREF' for cross-reference/constraint checks |
| `library_name` | string | Yes | - | Library to analyze |
| `limit` | integer | No | 100 | Maximum number of results to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(QSYS2.ANALYZE_CATALOG(
    OPTION => :option,
    LIBRARY_NAME => UPPER(:library_name)))
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

#### Notes

- DBXREF option checks for cross-reference and constraint inconsistencies
- Empty result set means no issues found (healthy catalog)
- Run periodically as part of database health monitoring
- Issues found may require manual intervention or IBM support

---

### compare_file

**Description:** Compare data and attributes between two copies of a file using QSYS2.COMPARE_FILE. Compares structure, triggers, constraints, and data differences between files in two libraries -- ideal for verifying test vs. production parity.

**Domain:** db-utility
**Category:** file-comparison

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `library1` | string | Yes | - | First library (e.g., 'TEST') |
| `file1` | string | Yes | - | File name in the first library |
| `library2` | string | Yes | - | Second library (e.g., 'PROD') |
| `file2` | string | Yes | - | File name in the second library |
| `limit` | integer | No | 100 | Maximum number of attribute differences to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(QSYS2.COMPARE_FILE(
    LIBRARY1 => UPPER(:library1),
    FILE1 => UPPER(:file1),
    LIBRARY2 => UPPER(:library2),
    FILE2 => UPPER(:file2)))
  ORDER BY ATTRIBUTE_NAME
  FETCH FIRST :limit ROWS ONLY
```

#### Notes

- Compares file-level attributes, record format, triggers, constraints, and data
- Empty result set means the files are identical
- Useful for validating migrations, promotions, and backup restores
- Compares both structure (DDL) and content (data rows)

---

### find_related_objects

**Description:** Find all objects dependent on a specific file using SYSTOOLS.RELATED_OBJECTS. Returns views, logical files, indexes, triggers, constraints, and programs that reference the file -- essential for impact analysis before changes.

**Domain:** db-utility
**Category:** dependency-analysis

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `library_name` | string | Yes | - | Library containing the file |
| `file_name` | string | Yes | - | Name of the file to find dependents for |
| `limit` | integer | No | 100 | Maximum number of related objects to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(SYSTOOLS.RELATED_OBJECTS(
    LIBRARY_NAME => UPPER(:library_name),
    FILE_NAME => UPPER(:file_name)))
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

#### Notes

- Returns ALL types of dependents: views, logical files, indexes, triggers, constraints, programs
- Essential step before ALTER TABLE, DROP TABLE, or DLTF operations
- Helps understand the full blast radius of schema changes
- Related objects that would break should be addressed before making changes

---

### validate_data

**Description:** Validate the content of a database file using SYSTOOLS.VALIDATE_DATA. Checks for data integrity issues such as invalid numeric data, truncation, or encoding problems. Use this to verify data quality after migrations or conversions.

**Domain:** db-utility
**Category:** data-validation

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `library_name` | string | Yes | - | Library containing the file to validate |
| `file_name` | string | Yes | - | Name of the file to validate |
| `limit` | integer | No | 100 | Maximum number of validation results to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(SYSTOOLS.VALIDATE_DATA(
    UPPER(:library_name), UPPER(:file_name)))
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

#### Notes

- Checks for invalid numeric data, truncation, and encoding issues
- Empty result set means all data passes validation
- Run after data migrations, CPYF operations, or character set conversions
- Issues found may require data cleansing before further processing

---

## Database Application Tools

### list_sql_error_log

**Description:** Query the SQL error log from QSYS2.SQL_ERROR_LOG. Shows SQL errors recorded by the system including SQLCODE, SQLSTATE, program name, statement text, and timestamp. Use this to investigate application SQL failures and recurring error patterns.

**Domain:** db-application
**Category:** error-log

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `program_library` | string | No | (empty) | Filter by program library name. Leave empty for all libraries |
| `program_name` | string | No | (empty) | Filter by program name. Leave empty for all programs |
| `limit` | integer | No | 100 | Maximum number of error log entries to return |

#### SQL Statement

```sql
SELECT LOGGED_SQLCODE, LOGGED_SQLSTATE, PROGRAM_LIBRARY, PROGRAM_NAME,
       STATEMENT_TEXT, LOGGED_TIME, JOB_NAME, USER_NAME,
       MESSAGE_TEXT, REASON_CODE
  FROM QSYS2.SQL_ERROR_LOG
  WHERE (:program_library = '' OR PROGRAM_LIBRARY = UPPER(:program_library))
    AND (:program_name = '' OR PROGRAM_NAME = UPPER(:program_name))
  ORDER BY LOGGED_TIME DESC
  FETCH FIRST :limit ROWS ONLY
```

#### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| LOGGED_SQLCODE | INTEGER | SQL return code (negative = error, positive = warning) |
| LOGGED_SQLSTATE | CHAR(5) | SQL state code (5-character standard) |
| PROGRAM_LIBRARY | VARCHAR | Library containing the program that caused the error |
| PROGRAM_NAME | VARCHAR | Program name that caused the error |
| STATEMENT_TEXT | VARCHAR | SQL statement text that caused the error |
| LOGGED_TIME | TIMESTAMP | When the error was logged |
| JOB_NAME | VARCHAR(28) | Qualified job name where error occurred |
| USER_NAME | VARCHAR | User profile running the job |
| MESSAGE_TEXT | VARCHAR | Error message text |
| REASON_CODE | INTEGER | Additional reason code for the error |

---

### parse_sql_statement

**Description:** Parse a SQL statement to extract referenced tables, views, and other objects using QSYS2.PARSE_STATEMENT. Returns the schema, name, and type of each object referenced in the SQL text. Useful for static analysis of SQL embedded in programs.

**Domain:** db-application
**Category:** sql-analysis

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `sql_statement` | string | Yes | - | The SQL statement text to parse |
| `naming_mode` | string | No | `SQL` | Naming convention: 'SQL' for schema.table or 'SYS' for library/file |
| `decimal_point` | string | No | `.` | Decimal point character: '.' or ',' |
| `string_delimiter` | string | No | `'` | String delimiter character: apostrophe or quote |
| `limit` | integer | No | 100 | Maximum number of parsed objects to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(QSYS2.PARSE_STATEMENT(
    :sql_statement, :naming_mode, :decimal_point, :string_delimiter))
  ORDER BY SCHEMA, NAME
  FETCH FIRST :limit ROWS ONLY
```

---

### get_sqlcode_info

**Description:** Look up the message information for a given SQLCODE using SYSTOOLS.SQLCODE_INFO. Returns the message ID, message text, severity, and help text for the SQL return code. Essential for diagnosing SQL errors.

**Domain:** db-application
**Category:** sqlcode-reference

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `sqlcode` | integer | Yes | - | The SQLCODE value to look up (e.g., -204, -811, 100) |
| `limit` | integer | No | 10 | Maximum number of rows to return |

#### SQL Statement

```sql
SELECT *
  FROM TABLE(SYSTOOLS.SQLCODE_INFO(:sqlcode))
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

#### Common SQLCODEs

| SQLCODE | Meaning |
|---------|---------|
| -204 | Object not found (table, view, etc.) |
| -206 | Column not found |
| -302 | Data conversion or assignment error |
| -502 | Cursor already open |
| -530 | Referential integrity constraint violation (insert/update) |
| -532 | Referential integrity constraint violation (delete) |
| -811 | More than one row returned for subselect |
| 100 | Row not found or end of cursor |

---

### delimit_name

**Description:** Properly delimit a SQL identifier using QSYS2.DELIMIT_NAME. Takes a name and returns it quoted/delimited only if necessary (e.g., when it contains special characters or is a reserved word). Useful for generating safe dynamic SQL.

**Domain:** db-application
**Category:** sql-utilities

#### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `name_value` | string | Yes | - | The SQL name/identifier to delimit |
| `limit` | integer | No | 10 | Maximum number of rows to return |

#### SQL Statement

```sql
SELECT :name_value AS ORIGINAL_NAME,
       QSYS2.DELIMIT_NAME(:name_value) AS DELIMITED_NAME
  FROM SYSIBM.SYSDUMMY1
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

#### Notes

- Only adds quotes when necessary (special characters, reserved words, lowercase)
- Use when building dynamic SQL to prevent SQL injection and syntax errors
- Standard IBM i names (uppercase, no special chars) are returned unquoted

## Additional Discoverable Services

The following services are available in the DATABASE-UTILITY and DATABASE-APPLICATION categories but are not curated as tools. Use `list_sql_services` to discover them:

### DATABASE-UTILITY (Advanced Operations)
| Service | Purpose |
|---------|---------|
| QSYS2.CANCEL_SQL | Cancel active SQL statements in a job |
| QSYS2.GENERATE_SQL | Generate DDL for database objects |
| QSYS2.GENERATE_SQL_OBJECTS | Generate ordered DDL for multiple objects |
| QSYS2.RESTART_IDENTITY | Restart identity column values |
| QSYS2.SWAP_DYNUSRPRF | Swap dynamic user profile |
| SYSTOOLS.CHECK_SYSCST | Compare constraints between partitions |
| SYSTOOLS.CHECK_SYSROUTINE | Compare routine definitions between partitions |
| QSYS2.DUMP_SQL_CURSORS | Dump active SQL cursors for a job |
| QSYS2.END_IDLE_SQE_THREADS | End idle SQE threads |
| QSYS2.EXTRACT_STATEMENTS | Extract SQL statements from plan cache |
| QSYS2.FIND_AND_CANCEL_QSQSRVR_SQL | Find and cancel SQL server mode SQL |
| QSYS2.FIND_QSQSRVR_JOBS | Find SQL server mode jobs for an application |

### DATABASE-APPLICATION (Advanced Operations)
| Service | Purpose |
|---------|---------|
| QSYS2.OVERRIDE_QAQQINI | Temporarily override QAQQINI options |
| QSYS2.OVERRIDE_TABLE | Override table I/O settings |
| SYSPROC.WLM_SET_CLIENT_INFO | Set workload management client info |
| SYSIBMADM.SELFCODES | Global variable for SELF error capture |
| SYSIBMADM.VALIDATE_SELF | Validate SQLCODE strings for SELF configuration |

All write and management operations require user confirmation before execution.
