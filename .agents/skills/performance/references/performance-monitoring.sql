--
-- Performance Monitoring and System Health Analysis
--
-- Working SQL examples for IBM i performance monitoring using QSYS2 SQL services.
-- Covers: CPU utilization, memory pools, disk usage, ASP analysis, system status,
-- elapsed data collection, temporary storage, network connections, and top resource consumers.
--
-- Style follows Scott Forstie's SQL service examples.
-- Use stop; as separator between examples.
--
stop;
-- =============================================================================================
-- =============================================================================================
--                             System Status and CPU Monitoring
-- =============================================================================================
-- =============================================================================================

--
-- Get a full system status snapshot with all metrics and reset elapsed statistics
--
SELECT *
  FROM TABLE (
      QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')
    ) X;
stop;

--
-- Focus on CPU utilization metrics from system status
--
SELECT ELAPSED_TIME,
       ELAPSED_CPU_USED AS TOTAL_CPU_PCT,
       ELAPSED_CPU_SHARED AS SHARED_CPU_PCT,
       ELAPSED_CPU_UNCAPPED_CAPACITY AS UNCAPPED_CPU_PCT,
       CURRENT_CPU_CAPACITY,
       CONFIGURED_CPUS,
       ACTIVE_JOBS_IN_SYSTEM,
       TOTAL_JOBS_IN_SYSTEM,
       MAXIMUM_JOBS_IN_SYSTEM
  FROM TABLE (
      QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')
    ) X;
stop;

--
-- Check main storage (memory) utilization from system status
--
SELECT MAIN_STORAGE_SIZE AS TOTAL_MEMORY_MB,
       CURRENT_TEMPORARY_STORAGE AS TEMP_STORAGE_MB,
       CURRENT_UNPROTECTED_STORAGE AS UNPROTECTED_MB,
       TOTAL_AUXILIARY_STORAGE AS TOTAL_AUX_MB,
       SYSTEM_ASP_STORAGE AS SYSTEM_ASP_MB,
       SYSTEM_ASP_USED AS SYSTEM_ASP_USED_PCT,
       ACTIVE_JOBS_IN_SYSTEM,
       TOTAL_JOBS_IN_SYSTEM
  FROM TABLE (
      QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')
    ) X;
stop;

--
-- Get current system activity per memory pool (replacement for WRKSYSACT)
--
SELECT *
  FROM TABLE (
      QSYS2.SYSTEM_ACTIVITY_INFO()
    );
stop;

-- =============================================================================================
-- =============================================================================================
--                                    Memory Pool Analysis
-- =============================================================================================
-- =============================================================================================

--
-- List all memory pools with sizing and thread information
--
SELECT POOL_NAME, CURRENT_SIZE, DEFINED_SIZE, RESERVED_SIZE,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS
  FROM TABLE (
      QSYS2.MEMORY_POOL(RESET_STATISTICS => 'YES')
    ) X
  ORDER BY POOL_NAME;
stop;

--
-- Identify memory pools where current size differs from defined size
-- (indicates automatic tuning or manual adjustment)
--
SELECT POOL_NAME, CURRENT_SIZE, DEFINED_SIZE,
       CURRENT_SIZE - DEFINED_SIZE AS SIZE_DIFFERENCE_MB,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS
  FROM TABLE (
      QSYS2.MEMORY_POOL(RESET_STATISTICS => 'NO')
    ) X
  WHERE CURRENT_SIZE <> DEFINED_SIZE
  ORDER BY ABS(CURRENT_SIZE - DEFINED_SIZE) DESC;
stop;

--
-- Find memory pools with high thread utilization
-- (current threads approaching maximum)
--
SELECT POOL_NAME, CURRENT_SIZE, CURRENT_THREADS, MAXIMUM_ACTIVE_THREADS,
       CASE
         WHEN MAXIMUM_ACTIVE_THREADS > 0
         THEN DECIMAL(DECIMAL(CURRENT_THREADS, 10, 2) / MAXIMUM_ACTIVE_THREADS * 100, 5, 1)
         ELSE 0
       END AS THREAD_UTILIZATION_PCT
  FROM TABLE (
      QSYS2.MEMORY_POOL(RESET_STATISTICS => 'NO')
    ) X
  WHERE MAXIMUM_ACTIVE_THREADS > 0
  ORDER BY THREAD_UTILIZATION_PCT DESC;
stop;

-- =============================================================================================
-- =============================================================================================
--                              Disk and ASP Analysis
-- =============================================================================================
-- =============================================================================================

--
-- List all disk units with capacity and utilization
--
SELECT UNIT_NUMBER, UNIT_TYPE, CAPACITY, PERCENT_USED,
       ASP_NUMBER, DISK_TYPE, STATUS
  FROM QSYS2.SYSDISKSTAT
  ORDER BY ASP_NUMBER, UNIT_NUMBER;
stop;

--
-- Find disk units with high utilization (>75% used)
--
SELECT UNIT_NUMBER, UNIT_TYPE, CAPACITY, PERCENT_USED,
       ASP_NUMBER, DISK_TYPE, STATUS
  FROM QSYS2.SYSDISKSTAT
  WHERE PERCENT_USED > 75
  ORDER BY PERCENT_USED DESC;
stop;

--
-- Summarize disk capacity and usage by ASP
--
SELECT ASP_NUMBER,
       COUNT(*) AS DISK_UNITS,
       SUM(CAPACITY) AS TOTAL_CAPACITY_MB,
       DECIMAL(AVG(PERCENT_USED), 5, 1) AS AVG_PERCENT_USED,
       MAX(PERCENT_USED) AS MAX_PERCENT_USED
  FROM QSYS2.SYSDISKSTAT
  GROUP BY ASP_NUMBER
  ORDER BY ASP_NUMBER;
stop;

--
-- List ASP information with capacity and available space
--
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, RESOURCE_NAME,
       DISK_TYPE, DISK_MODEL, TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE,
       PERCENT_USED, STORAGE_STATUS, OVERFLOW_RECOVERY
  FROM QSYS2.ASP_INFO
  ORDER BY ASP_NUMBER;
stop;

--
-- Find ASPs approaching capacity thresholds
-- Yellow: >75%, Red: >90%
--
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME,
       TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE, PERCENT_USED,
       STORAGE_STATUS,
       CASE
         WHEN PERCENT_USED > 90 THEN 'RED - CRITICAL'
         WHEN PERCENT_USED > 75 THEN 'YELLOW - WARNING'
         ELSE 'GREEN - HEALTHY'
       END AS HEALTH_STATUS
  FROM QSYS2.ASP_INFO
  ORDER BY PERCENT_USED DESC;
stop;

-- =============================================================================================
-- =============================================================================================
--                              Temporary Storage Analysis
-- =============================================================================================
-- =============================================================================================

--
-- List named temporary storage buckets and their usage
--
SELECT REPLACE(UPPER(REPLACE(GLOBAL_BUCKET_NAME, '*', '')), ' ', '_') AS BUCKET_NAME,
       BUCKET_CURRENT_SIZE AS CURRENT_SIZE_MB,
       BUCKET_PEAK_SIZE AS PEAK_SIZE_MB
  FROM QSYS2.SYSTMPSTG
  WHERE GLOBAL_BUCKET_NAME IS NOT NULL
  ORDER BY BUCKET_CURRENT_SIZE DESC;
stop;

--
-- Get total unnamed temporary storage usage
--
SELECT SUM(BUCKET_CURRENT_SIZE) AS CURRENT_SIZE_MB,
       SUM(BUCKET_PEAK_SIZE) AS PEAK_SIZE_MB
  FROM QSYS2.SYSTMPSTG
  WHERE GLOBAL_BUCKET_NAME IS NULL;
stop;

--
-- Combined view of all temporary storage: named buckets plus unnamed total
--
SELECT COALESCE(
         REPLACE(UPPER(REPLACE(GLOBAL_BUCKET_NAME, '*', '')), ' ', '_'),
         '** UNNAMED TOTAL **'
       ) AS BUCKET_NAME,
       SUM(BUCKET_CURRENT_SIZE) AS CURRENT_SIZE_MB,
       SUM(BUCKET_PEAK_SIZE) AS PEAK_SIZE_MB
  FROM QSYS2.SYSTMPSTG
  GROUP BY GLOBAL_BUCKET_NAME
  ORDER BY SUM(BUCKET_CURRENT_SIZE) DESC;
stop;

-- =============================================================================================
-- =============================================================================================
--                           Top Resource Consumers (Active Jobs)
-- =============================================================================================
-- =============================================================================================

--
-- Find the top 10 CPU consumers across key subsystems
--
SELECT JOB_NAME, AUTHORIZATION_NAME AS USER_NAME, CPU_TIME,
       ELAPSED_CPU_PERCENTAGE, ELAPSED_CPU_TIME
  FROM TABLE (
      QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QUSRWRK,QBATCH,QSYSWRK')
    )
  ORDER BY CPU_TIME DESC
  FETCH FIRST 10 ROWS ONLY;
stop;

--
-- Find active jobs using the most temporary storage
-- (exclude system jobs for meaningful results)
--
SELECT JOB_NAME, AUTHORIZATION_NAME, TEMPORARY_STORAGE,
       CPU_TIME, TOTAL_DISK_IO_COUNT
  FROM TABLE (
      QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'ALL')
    )
  WHERE JOB_TYPE <> 'SYS'
  ORDER BY TEMPORARY_STORAGE DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find the top 10 consumers of elapsed I/O
--
SELECT JOB_NAME, AUTHORIZATION_NAME, ELAPSED_TOTAL_DISK_IO_COUNT,
       ELAPSED_ASYNC_DISK_IO_COUNT, ELAPSED_SYNC_DISK_IO_COUNT,
       ELAPSED_CPU_PERCENTAGE
  FROM TABLE (
      QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QUSRWRK,QBATCH')
    )
  ORDER BY ELAPSED_TOTAL_DISK_IO_COUNT DESC
  FETCH FIRST 10 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          Network and Connection Monitoring
-- =============================================================================================
-- =============================================================================================

--
-- Count active remote connections (excluding loopback)
--
SELECT COUNT(REMOTE_ADDRESS) AS REMOTE_CONNECTIONS
  FROM QSYS2.NETSTAT_INFO
  WHERE TCP_STATE = 'ESTABLISHED'
    AND REMOTE_ADDRESS NOT IN ('::1', '127.0.0.1');
stop;

--
-- List top 50 established connections by traffic volume
--
SELECT CONNECTION_TYPE, REMOTE_ADDRESS, REMOTE_PORT,
       LOCAL_ADDRESS, LOCAL_PORT, TCP_STATE,
       BYTES_SENT, BYTES_RECEIVED
  FROM QSYS2.NETSTAT_INFO
  WHERE TCP_STATE = 'ESTABLISHED'
  ORDER BY BYTES_SENT DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          System Values and Configuration
-- =============================================================================================
-- =============================================================================================

--
-- Retrieve key system values related to health and performance
--
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE SYSTEM_VALUE_NAME IN (
    'QMAXSIGN', 'QMAXSGNACN', 'QINACTITV', 'QINACTMSGQ',
    'QCCSID', 'QDATFMT', 'QTIMSEP', 'QPWDEXPITV',
    'QMCHPOOL', 'QBASPOOL', 'QTOTJOB', 'QACTJOB'
  )
  ORDER BY SYSTEM_VALUE_NAME;
stop;

--
-- Check Collection Services configuration
--
SELECT *
  FROM QSYS2.COLLECTION_SERVICES_INFO;
stop;

--
-- List Collection Services categories and their intervals
--
SELECT CS_CATEGORY, CS_INTERVAL
  FROM QSYS2.COLLECTION_SERVICES_INFO,
       LATERAL (
         SELECT *
           FROM JSON_TABLE(CATEGORY_LIST, 'lax $.category_list[*]'
                  COLUMNS(CS_CATEGORY CLOB(1K) CCSID 1208 PATH 'lax $."category"',
                          CS_INTERVAL CLOB(1K) CCSID 1208 PATH 'lax $."interval"'))
       ) A;
stop;

-- =============================================================================================
-- =============================================================================================
--                               HTTP Server Monitoring
-- =============================================================================================
-- =============================================================================================

--
-- Review HTTP server performance metrics
--
SELECT SERVER_NAME CONCAT '_' CONCAT REPLACE(HTTP_FUNCTION, ' ', '_') AS SERVER_FUNC,
       SERVER_NORMAL_CONNECTIONS, SERVER_SSL_CONNECTIONS,
       SERVER_ACTIVE_THREADS, SERVER_IDLE_THREADS,
       SERVER_TOTAL_REQUESTS, SERVER_TOTAL_REQUESTS_REJECTED,
       SERVER_TOTAL_RESPONSES, REQUESTS, RESPONSES,
       BYTES_RECEIVED, BYTES_SENT,
       NONCACHE_PROCESSING_TIME, CACHE_PROCESSING_TIME
  FROM QSYS2.HTTP_SERVER_INFO;
stop;
