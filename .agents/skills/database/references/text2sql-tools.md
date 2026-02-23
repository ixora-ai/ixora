# Text-to-SQL Tools Reference

Tools for schema discovery, query validation, data sampling, and table statistics on Db2 for i. These tools form the foundation of the text-to-SQL workflow.

## list_tables_in_schema

**Description:** List tables, views, and physical files in a specific schema with metadata including row counts. Essential for understanding schema structure.

**Domain:** development
**Category:** text2sql

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | - | Schema name to list tables from (e.g., 'QIWS', 'SAMPLE', 'MYLIB') |
| `table_filter` | string | No | `*ALL` | Filter tables by name pattern (e.g., 'CUST%', 'ORD%'). Use '*ALL' for all tables |

### SQL Statement

```sql
SELECT T.TABLE_SCHEMA,
       T.TABLE_NAME,
       T.TABLE_TYPE,
       T.TABLE_TEXT,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS,
       T.COLUMN_COUNT
FROM QSYS2.SYSTABLES T
LEFT JOIN QSYS2.SYSTABLESTAT S
  ON T.TABLE_SCHEMA = S.TABLE_SCHEMA
  AND T.TABLE_NAME = S.TABLE_NAME
WHERE T.TABLE_SCHEMA = UPPER(:schema_name)
  AND T.TABLE_TYPE IN ('T', 'V', 'P')
  AND (:table_filter = '*ALL' OR T.TABLE_NAME LIKE UPPER(:table_filter))
ORDER BY T.TABLE_TYPE, T.TABLE_NAME
FETCH FIRST 200 ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| TABLE_SCHEMA | VARCHAR | Schema (library) name |
| TABLE_NAME | VARCHAR | Table, view, or physical file name |
| TABLE_TYPE | CHAR | T = table, V = view, P = physical file |
| TABLE_TEXT | VARCHAR | Text description of the table |
| NUMBER_ROWS | BIGINT | Number of rows (0 if statistics unavailable) |
| COLUMN_COUNT | INTEGER | Number of columns in the table |

---

## validate_query

**Description:** Validate SQL query syntax using IBM i's native SQL parser. Returns statement type and parsing results without executing the query. If no results are returned, the statement is invalid.

**Domain:** development
**Category:** text2sql

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `sql_statement` | string | Yes | - | SQL statement to validate (5-10000 chars) |

### SQL Statement

```sql
SELECT *
FROM TABLE(QSYS2.PARSE_STATEMENT(
  SQL_STATEMENT => :sql_statement,
  NAMING => '*SQL',
  DECIMAL_POINT => '*PERIOD',
  SQL_STRING_DELIMITER => '*APOSTSQL'
)) AS P
```

### Notes

- Uses SQL naming convention (*SQL) for schema.table format
- Period decimal point and apostrophe string delimiter (standard settings)
- Returns parsing metadata including statement type and referenced objects
- Empty result set indicates the statement is invalid

---

## sample_rows

**Description:** Generate a sample query for a table. Returns the SQL statement to use with execute_sql to fetch sample data. YAML tools cannot dynamically query arbitrary tables, so use this to generate the query then execute it separately.

**Domain:** development
**Category:** text2sql

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | - | Schema name containing the table (e.g., 'QIWS', 'SAMPLE') |
| `table_name` | string | Yes | - | Table name to sample (e.g., 'QCUSTCDT', 'EMPLOYEE') |
| `sample_size` | integer | No | 10 | Number of rows to include in sample query (1-100) |

### SQL Statement

```sql
SELECT
  'SELECT * FROM ' || TRIM(T.TABLE_SCHEMA) || '.' || TRIM(T.TABLE_NAME) ||
  ' FETCH FIRST ' || CAST(:sample_size AS VARCHAR(10)) || ' ROWS ONLY' AS SAMPLE_QUERY,
  T.TABLE_SCHEMA,
  T.TABLE_NAME,
  COALESCE(S.NUMBER_ROWS, 0) AS TOTAL_ROWS
FROM QSYS2.SYSTABLES T
LEFT JOIN QSYS2.SYSTABLESTAT S
  ON T.TABLE_SCHEMA = S.TABLE_SCHEMA
  AND T.TABLE_NAME = S.TABLE_NAME
WHERE T.TABLE_SCHEMA = UPPER(:schema_name)
  AND T.TABLE_NAME = UPPER(:table_name)
  AND T.TABLE_TYPE IN ('T', 'V', 'P')
FETCH FIRST 1 ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| SAMPLE_QUERY | VARCHAR | Generated SELECT statement to execute for sampling |
| TABLE_SCHEMA | VARCHAR | Schema name |
| TABLE_NAME | VARCHAR | Table name |
| TOTAL_ROWS | BIGINT | Total row count in the table |

### Workflow

1. Call `sample_rows` with schema and table name
2. Take the SAMPLE_QUERY value from the result
3. Execute the SAMPLE_QUERY via `execute_sql` to get actual data

---

## get_table_statistics

**Description:** Get comprehensive statistics for a table including row count, physical size, last used timestamp, and I/O metrics. Combines data from SYSTABLES, SYSTABLESTAT, and OBJECT_STATISTICS.

**Domain:** development
**Category:** text2sql

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `schema_name` | string | Yes | - | Schema name containing the table |
| `table_name` | string | Yes | - | Table name to get statistics for |

### SQL Statement

```sql
SELECT
  T.TABLE_SCHEMA,
  T.TABLE_NAME,
  COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS,
  COALESCE(O.OBJSIZE, 0) AS SIZE_BYTES,
  COALESCE(O.OBJSIZE / 1024, 0) AS SIZE_KB,
  O.LAST_USED_TIMESTAMP,
  O.DAYS_USED_COUNT,
  COALESCE(S.NUMBER_DELETED_ROWS, 0) AS DELETED_ROWS,
  S.LAST_CHANGE_TIMESTAMP,
  T.LAST_ALTERED_TIMESTAMP
FROM QSYS2.SYSTABLES T
LEFT JOIN QSYS2.SYSTABLESTAT S
  ON T.TABLE_SCHEMA = S.TABLE_SCHEMA
  AND T.TABLE_NAME = S.TABLE_NAME
LEFT JOIN TABLE(QSYS2.OBJECT_STATISTICS(
  OBJECT_SCHEMA => UPPER(:schema_name),
  OBJTYPELIST => '*FILE',
  OBJECT_NAME => UPPER(:table_name)
)) O
  ON T.TABLE_NAME = O.OBJNAME
WHERE T.TABLE_SCHEMA = UPPER(:schema_name)
  AND T.TABLE_NAME = UPPER(:table_name)
FETCH FIRST 1 ROWS ONLY
```

### Result Columns

| Column | Type | Description |
|--------|------|-------------|
| TABLE_SCHEMA | VARCHAR | Schema name |
| TABLE_NAME | VARCHAR | Table name |
| NUMBER_ROWS | BIGINT | Row count |
| SIZE_BYTES | BIGINT | Physical size in bytes |
| SIZE_KB | BIGINT | Physical size in kilobytes |
| LAST_USED_TIMESTAMP | TIMESTAMP | When the object was last used |
| DAYS_USED_COUNT | INTEGER | Number of days the object has been used |
| DELETED_ROWS | BIGINT | Number of deleted (but not reclaimed) rows |
| LAST_CHANGE_TIMESTAMP | TIMESTAMP | When table data was last changed |
| LAST_ALTERED_TIMESTAMP | TIMESTAMP | When table definition was last altered |

### Notes

- Combines three sources: SYSTABLES (metadata), SYSTABLESTAT (row statistics), and OBJECT_STATISTICS (physical attributes)
- DELETED_ROWS indicates space that could be reclaimed with RGZPFM
- DAYS_USED_COUNT helps identify unused tables that may be candidates for archival
- SIZE_BYTES comes from OBJECT_STATISTICS which reflects actual disk usage
