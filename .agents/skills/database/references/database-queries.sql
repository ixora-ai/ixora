--
-- Database Management and SQL Analysis
--
-- Working SQL examples for Db2 for i database discovery, performance
-- monitoring, index analysis, error diagnostics, and utility operations.
--
-- These queries use QSYS2 catalog views, SQL services, and SYSTOOLS
-- utilities. All statements are read-only SELECT queries.
--
stop;
-- =============================================================================================
-- =============================================================================================
--                           Schema Discovery & Table Exploration
-- =============================================================================================
-- =============================================================================================

--
-- List all tables, views, and physical files in a schema with row counts
--
SELECT T.TABLE_SCHEMA, T.TABLE_NAME, T.TABLE_TYPE, T.TABLE_TEXT,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS, T.COLUMN_COUNT
  FROM QSYS2.SYSTABLES T
  LEFT JOIN QSYS2.SYSTABLESTAT S
    ON T.TABLE_SCHEMA = S.TABLE_SCHEMA
    AND T.TABLE_NAME = S.TABLE_NAME
  WHERE T.TABLE_SCHEMA = 'MYLIB'
    AND T.TABLE_TYPE IN ('T', 'V', 'P')
  ORDER BY T.TABLE_TYPE, T.TABLE_NAME;
stop;

--
-- Get detailed column information for a specific table
--
SELECT COLUMN_NAME, DATA_TYPE, LENGTH, NUMERIC_SCALE, NUMERIC_PRECISION,
       IS_NULLABLE, HAS_DEFAULT, COLUMN_DEFAULT, COLUMN_TEXT, ORDINAL_POSITION
  FROM QSYS2.SYSCOLUMNS
  WHERE TABLE_SCHEMA = 'MYLIB'
    AND TABLE_NAME = 'MYTABLE'
  ORDER BY ORDINAL_POSITION;
stop;

--
-- Find the largest tables in a library by row count
--
SELECT T.TABLE_SCHEMA, T.TABLE_NAME, T.TABLE_TEXT,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS,
       COALESCE(S.NUMBER_DELETED_ROWS, 0) AS DELETED_ROWS,
       COALESCE(S.DATA_SIZE, 0) AS DATA_SIZE
  FROM QSYS2.SYSTABLES T
  LEFT JOIN QSYS2.SYSTABLESTAT S
    ON T.TABLE_SCHEMA = S.TABLE_SCHEMA
    AND T.TABLE_NAME = S.TABLE_NAME
  WHERE T.TABLE_SCHEMA = 'MYLIB'
    AND T.TABLE_TYPE IN ('T', 'P')
  ORDER BY NUMBER_ROWS DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Get comprehensive table statistics combining catalog views and object statistics
--
SELECT T.TABLE_SCHEMA, T.TABLE_NAME,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS,
       COALESCE(O.OBJSIZE, 0) AS SIZE_BYTES,
       COALESCE(O.OBJSIZE / 1024, 0) AS SIZE_KB,
       O.LAST_USED_TIMESTAMP, O.DAYS_USED_COUNT,
       COALESCE(S.NUMBER_DELETED_ROWS, 0) AS DELETED_ROWS,
       S.LAST_CHANGE_TIMESTAMP
  FROM QSYS2.SYSTABLES T
  LEFT JOIN QSYS2.SYSTABLESTAT S
    ON T.TABLE_SCHEMA = S.TABLE_SCHEMA AND T.TABLE_NAME = S.TABLE_NAME
  LEFT JOIN TABLE(QSYS2.OBJECT_STATISTICS(
    OBJECT_SCHEMA => 'MYLIB', OBJTYPELIST => '*FILE', OBJECT_NAME => 'MYTABLE')) O
    ON T.TABLE_NAME = O.OBJNAME
  WHERE T.TABLE_SCHEMA = 'MYLIB'
    AND T.TABLE_NAME = 'MYTABLE'
  FETCH FIRST 1 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                            Index Analysis & MTI Management
-- =============================================================================================
-- =============================================================================================

--
-- Examine index advice where MTIs have been used since the last IPL
--
WITH last_ipl(ipl_time)
   AS (SELECT job_entered_system_time
          FROM TABLE(QSYS2.JOB_INFO(
            JOB_STATUS_FILTER => '*ACTIVE',
            JOB_USER_FILTER   => 'QSYS')) x
          WHERE job_name = '000000/QSYS/SCPF')
   SELECT mti_used, mti_created, i.*
      FROM last_ipl, QSYS2.SYSIXADV i
      WHERE last_mti_used > ipl_time
         OR last_mti_used_for_stats > ipl_time
      ORDER BY mti_used DESC;
stop;

--
-- Analyze Maintained Temporary Indexes on a specific table
-- Shows usage counts, sizes, and key column info
--
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_PARTITION,
       MTI_STATUS, MTI_CREATED, MTI_LAST_QUERY_USE,
       MTI_QUERY_USE_COUNT, MTI_SIZE,
       MTI_KEY_COLUMNS_ESTIMATED, MTI_KEY_COLUMNS_COUNT
  FROM TABLE(QSYS2.MTI_INFO('MYLIB', 'MYTABLE'))
  ORDER BY MTI_QUERY_USE_COUNT DESC;
stop;

--
-- Find most-advised indexes across the system (top recommendations)
--
SELECT TABLE_SCHEMA, TABLE_NAME, KEY_COLUMNS_ADVISED,
       TIMES_ADVISED, MTI_USED, MTI_CREATED,
       LAST_ADVISED, LAST_MTI_USED, INDEX_TYPE
  FROM QSYS2.SYSIXADV
  WHERE TIMES_ADVISED > 10
  ORDER BY TIMES_ADVISED DESC
  FETCH FIRST 25 ROWS ONLY;
stop;

--
-- Review existing indexes on a table with key column details
--
SELECT I.INDEX_SCHEMA, I.INDEX_NAME, I.TABLE_SCHEMA, I.TABLE_NAME,
       I.IS_UNIQUE, I.INDEX_TYPE, K.COLUMN_NAME, K.ORDINAL_POSITION,
       K.ORDERING
  FROM QSYS2.SYSINDEXES I
  JOIN QSYS2.SYSKEYS K
    ON I.INDEX_SCHEMA = K.INDEX_SCHEMA
    AND I.INDEX_NAME = K.INDEX_NAME
  WHERE I.TABLE_SCHEMA = 'MYLIB'
    AND I.TABLE_NAME = 'MYTABLE'
  ORDER BY I.INDEX_NAME, K.ORDINAL_POSITION;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Database Performance Monitoring
-- =============================================================================================
-- =============================================================================================

--
-- Check active and inactive database monitors
--
SELECT MONITOR_ID, MONITOR_LIBRARY, MONITOR_FILE,
       MONITOR_STATUS, MONITOR_TYPE,
       MONITOR_START_TIMESTAMP, MONITOR_END_TIMESTAMP
  FROM QSYS2.DATABASE_MONITOR_INFO
  ORDER BY MONITOR_STATUS, MONITOR_ID;
stop;

--
-- Review Query Supervisor threshold rules
--
SELECT THRESHOLD_NAME, THRESHOLD_TYPE, THRESHOLD_VALUE,
       THRESHOLD_INTEREST, LONG_COMMENT
  FROM QSYS2.QUERY_SUPERVISOR
  ORDER BY THRESHOLD_TYPE, THRESHOLD_VALUE DESC;
stop;

--
-- Inspect active queries with MTI usage and estimated costs
--
SELECT JOB_NAME, MTI_COUNT, MTI_SIZE,
       QUERY_ESTIMATED_TIME, QUERY_ESTIMATED_ROWS,
       QUERY_ESTIMATED_IO_COUNT
  FROM TABLE(QSYS2.ACTIVE_QUERY_INFO(JOB_NAME => '*'))
  ORDER BY MTI_COUNT DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find long-running SQL statements with execution duration
--
SELECT job_name, authorization_name AS user_name,
       TIMESTAMPDIFF(2, CAST(CURRENT TIMESTAMP - sql_statement_start_timestamp AS CHAR(22)))
         AS execution_seconds,
       sql_statement_text
  FROM TABLE(QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'ALL'))
  WHERE sql_statement_status = 'ACTIVE'
  ORDER BY execution_seconds DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          SQL Error Diagnostics & Analysis
-- =============================================================================================
-- =============================================================================================

--
-- Query recent SQL errors from the error log
--
SELECT LOGGED_SQLCODE, LOGGED_SQLSTATE, PROGRAM_LIBRARY, PROGRAM_NAME,
       STATEMENT_TEXT, LOGGED_TIME, JOB_NAME, USER_NAME,
       MESSAGE_TEXT, REASON_CODE
  FROM QSYS2.SQL_ERROR_LOG
  ORDER BY LOGGED_TIME DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find the most frequent SQL errors by SQLCODE
--
SELECT LOGGED_SQLCODE, COUNT(*) AS ERROR_COUNT,
       MIN(LOGGED_TIME) AS FIRST_OCCURRENCE,
       MAX(LOGGED_TIME) AS LAST_OCCURRENCE,
       COUNT(DISTINCT PROGRAM_NAME) AS PROGRAM_COUNT,
       COUNT(DISTINCT USER_NAME) AS USER_COUNT
  FROM QSYS2.SQL_ERROR_LOG
  GROUP BY LOGGED_SQLCODE
  ORDER BY ERROR_COUNT DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Database Health & Utility Operations
-- =============================================================================================
-- =============================================================================================

--
-- Inventory database files in a library with attributes
--
SELECT TABLE_NAME AS FILE_NAME, LIB_NAME AS LIBRARY, FILE_TYPE,
       TABLE_TEXT AS DESCRIPTION, RECORD_LENGTH, REUSEDLT,
       NUMBER_ROWS, MBR_COUNT, CCSID
  FROM QSYS2.SYSFILES
  WHERE LIB_NAME = 'MYLIB'
  ORDER BY TABLE_NAME;
stop;

--
-- Get member-level statistics to find bloated or unused members
--
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_PARTITION AS MEMBER_NAME,
       NUMBER_ROWS, NUMBER_DELETED_ROWS, DATA_SIZE,
       LAST_USED_TIMESTAMP, LAST_CHANGE_TIMESTAMP
  FROM QSYS2.SYSMEMBERSTAT
  WHERE TABLE_SCHEMA = 'MYLIB'
  ORDER BY NUMBER_DELETED_ROWS DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find tables with high deleted-row ratios (candidates for RGZPFM)
--
SELECT TABLE_SCHEMA, TABLE_NAME,
       NUMBER_ROWS, NUMBER_DELETED_ROWS,
       CASE WHEN NUMBER_ROWS > 0
         THEN DECIMAL(NUMBER_DELETED_ROWS * 100.0 / (NUMBER_ROWS + NUMBER_DELETED_ROWS), 5, 2)
         ELSE 0
       END AS DELETE_RATIO_PCT
  FROM QSYS2.SYSTABLESTAT
  WHERE TABLE_SCHEMA = 'MYLIB'
    AND NUMBER_DELETED_ROWS > 0
  ORDER BY DELETE_RATIO_PCT DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find unused tables (not accessed in over 90 days)
--
SELECT T.TABLE_SCHEMA, T.TABLE_NAME, T.TABLE_TEXT,
       O.LAST_USED_TIMESTAMP, O.DAYS_USED_COUNT,
       COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS
  FROM QSYS2.SYSTABLES T
  LEFT JOIN QSYS2.SYSTABLESTAT S
    ON T.TABLE_SCHEMA = S.TABLE_SCHEMA AND T.TABLE_NAME = S.TABLE_NAME
  LEFT JOIN TABLE(QSYS2.OBJECT_STATISTICS(
    OBJECT_SCHEMA => 'MYLIB', OBJTYPELIST => '*FILE')) O
    ON T.TABLE_NAME = O.OBJNAME
  WHERE T.TABLE_SCHEMA = 'MYLIB'
    AND T.TABLE_TYPE IN ('T', 'P')
    AND O.LAST_USED_TIMESTAMP < CURRENT TIMESTAMP - 90 DAYS
  ORDER BY O.LAST_USED_TIMESTAMP ASC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find all dependent objects for impact analysis before changes
--
SELECT *
  FROM TABLE(SYSTOOLS.RELATED_OBJECTS(
    LIBRARY_NAME => 'MYLIB',
    FILE_NAME => 'MYFILE'))
  ORDER BY 1;
stop;

--
-- Analyze catalog consistency for a library (DBXREF check)
--
SELECT *
  FROM TABLE(QSYS2.ANALYZE_CATALOG(
    OPTION => 'DBXREF',
    LIBRARY_NAME => 'MYLIB'))
  ORDER BY 1;
stop;

--
-- Compare file structure between test and production libraries
--
SELECT *
  FROM TABLE(QSYS2.COMPARE_FILE(
    LIBRARY1 => 'TESTLIB', FILE1 => 'CUSTMAST',
    LIBRARY2 => 'PRODLIB', FILE2 => 'CUSTMAST'))
  ORDER BY ATTRIBUTE_NAME;
stop;
