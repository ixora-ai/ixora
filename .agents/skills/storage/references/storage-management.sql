--
-- Storage, IFS, Object, and Spool Management
--
-- Working examples for IBM i storage analysis using QSYS2 and SYSTOOLS SQL services.
-- Covers ASP utilization, disk status, IFS browsing, object management,
-- spool file operations, and storage consumer analysis.
--
-- These queries use read-only SQL services and do not modify any data.
--
stop;
-- =============================================================================================
-- =============================================================================================
--                              ASP & Disk Storage - Examples
-- =============================================================================================
-- =============================================================================================

--
-- ASP overview — capacity, usage percentage, and storage type for all ASPs
--
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, ASP_STATE, ASP_TYPE,
       TOTAL_CAPACITY, CURRENT_USAGE_PERCENTAGE,
       STORAGE_TYPE, NUMBER_OF_DISK_UNITS,
       PROTECTED_CAPACITY, UNPROTECTED_CAPACITY
  FROM QSYS2.ASP_INFO
  ORDER BY ASP_NUMBER;
stop;

--
-- Find ASPs approaching capacity thresholds (over 80% used)
--
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, ASP_TYPE,
       TOTAL_CAPACITY, CURRENT_USAGE_PERCENTAGE,
       STORAGE_TYPE, NUMBER_OF_DISK_UNITS
  FROM QSYS2.ASP_INFO
  WHERE CURRENT_USAGE_PERCENTAGE > 80
  ORDER BY CURRENT_USAGE_PERCENTAGE DESC;
stop;

--
-- Disk unit status — quick overview sorted by percent used
--
SELECT PERCENT_USED,
       CASE WHEN UNIT_TYPE = 1 THEN 'SSD' ELSE 'DISK' END AS STORAGE_TYPE,
       ASP_NUMBER, UNIT_NUMBER, CAPACITY, DISK_USAGE, RESOURCE_NAME
  FROM QSYS2.SYSDISKSTAT
  ORDER BY PERCENT_USED DESC;
stop;

--
-- Detailed disk I/O statistics — read/write counts and response times
-- Uses the TABLE FUNCTION variant with RESET_STATISTICS => 'NO'
--
SELECT PERCENT_USED,
       CASE WHEN UNIT_TYPE = 1 THEN 'SSD' ELSE 'DISK' END AS STORAGE_TYPE,
       ASP_NUMBER, UNIT_NUMBER, CAPACITY, DISK_USAGE,
       RESOURCE_NAME, SAMPLE_READS, SAMPLE_WRITES,
       SAMPLE_READ_RESPONSE_TIME, SAMPLE_WRITE_RESPONSE_TIME
  FROM TABLE(QSYS2.SYSDISKSTAT(RESET_STATISTICS => 'NO'))
  ORDER BY SAMPLE_READS + SAMPLE_WRITES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Jobs active on Independent ASPs — check before IASP maintenance
--
SELECT IASP_NUMBER, IASP_NAME, JOB_NAME, JOB_USER_NAME,
       JOB_NUMBER, JOB_STATUS, JOB_TYPE
  FROM QSYS2.ASP_JOB_INFO
  ORDER BY IASP_NAME, JOB_NAME;
stop;

--
-- IASP vary-on/vary-off history — timing and completion status
--
SELECT IASP_NAME, OPERATION_TYPE, OPERATION_NUMBER,
       START_TIMESTAMP, END_TIMESTAMP,
       BIGINT(DURATION) AS DURATION_SECONDS,
       COMPLETION_STATUS, MESSAGE_ID
  FROM QSYS2.ASP_VARY_INFO
  ORDER BY START_TIMESTAMP DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Temporary & User Storage - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Top temporary storage consumers by active job
--
SELECT JOB_NAME, JOB_USER_NAME, JOB_NUMBER, JOB_STATUS,
       BUCKET_CURRENT_SIZE, BUCKET_PEAK_SIZE
  FROM QSYS2.SYSTMPSTG
  WHERE JOB_STATUS = '*ACTIVE'
  ORDER BY BUCKET_CURRENT_SIZE DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Top storage consumers by user profile
--
SELECT AUTHORIZATION_NAME, ASP_NUMBER,
       STORAGE_USED, MAXIMUM_STORAGE_ALLOWED,
       STORAGE_USED_BY_OWNED_OBJECTS
  FROM QSYS2.USER_STORAGE
  ORDER BY STORAGE_USED DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Users approaching their maximum storage allowed
--
SELECT AUTHORIZATION_NAME, ASP_NUMBER,
       STORAGE_USED, MAXIMUM_STORAGE_ALLOWED,
       CASE WHEN MAXIMUM_STORAGE_ALLOWED > 0
            THEN DECIMAL(STORAGE_USED * 100.0 / MAXIMUM_STORAGE_ALLOWED, 5, 1)
            ELSE 0 END AS PERCENT_OF_MAX
  FROM QSYS2.USER_STORAGE
  WHERE MAXIMUM_STORAGE_ALLOWED > 0
    AND STORAGE_USED > MAXIMUM_STORAGE_ALLOWED * 0.8
  ORDER BY PERCENT_OF_MAX DESC;
stop;

-- =============================================================================================
-- =============================================================================================
--                             IFS Operations - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List contents of the root IFS directory
--
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       CREATE_TIMESTAMP, LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
    START_PATH_NAME => '/',
    SUBTREE_DIRECTORIES => 'NO'))
  ORDER BY OBJECT_TYPE, PATH_NAME;
stop;

--
-- List contents of /home directory
--
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       CREATE_TIMESTAMP, LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
    START_PATH_NAME => '/home',
    SUBTREE_DIRECTORIES => 'NO'))
  ORDER BY OBJECT_TYPE, PATH_NAME;
stop;

--
-- Find large files under /tmp (recursive search)
--
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
    START_PATH_NAME => '/tmp',
    SUBTREE_DIRECTORIES => 'YES'))
  WHERE DATA_SIZE > 10000000
  ORDER BY DATA_SIZE DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Search for log files under /var
--
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
    START_PATH_NAME => '/var',
    SUBTREE_DIRECTORIES => 'YES'))
  WHERE PATH_NAME LIKE '%.log%'
  FETCH FIRST 100 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          Object Management - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all libraries on the system (equivalent to WRKLIB)
--
SELECT OBJNAME AS LIBRARY_NAME, OBJOWNER, OBJCREATED, OBJTEXT, OBJSIZE
  FROM TABLE(QSYS2.OBJECT_STATISTICS('QSYS', '*LIB'))
  ORDER BY OBJNAME
  FETCH FIRST 200 ROWS ONLY;
stop;

--
-- Find user libraries (exclude Q* and # system libraries)
--
SELECT OBJNAME AS LIBRARY_NAME, OBJOWNER, OBJCREATED, OBJTEXT, OBJSIZE
  FROM TABLE(QSYS2.OBJECT_STATISTICS('QSYS', '*LIB'))
  WHERE OBJNAME NOT LIKE 'Q%'
    AND OBJNAME NOT LIKE '#%'
  ORDER BY OBJNAME;
stop;

--
-- List all objects in a library sorted by size (largest first)
--
SELECT OBJNAME, OBJTYPE, OBJSIZE, OBJOWNER, OBJTEXT,
       OBJCREATED, LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.OBJECT_STATISTICS('QGPL', '*ALL'))
  ORDER BY OBJSIZE DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find all programs in a library
--
SELECT OBJNAME, OBJTYPE, OBJSIZE, OBJOWNER, OBJTEXT,
       OBJCREATED, LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*PGM'))
  ORDER BY OBJNAME;
stop;

--
-- Find objects not used in the last 365 days (cleanup candidates)
--
SELECT OBJNAME, OBJTYPE, OBJSIZE, OBJOWNER, OBJTEXT,
       OBJCREATED, LAST_USED_TIMESTAMP
  FROM TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))
  WHERE LAST_USED_TIMESTAMP < CURRENT_TIMESTAMP - 365 DAYS
  ORDER BY LAST_USED_TIMESTAMP ASC
  FETCH FIRST 100 ROWS ONLY;
stop;

--
-- Check authority on a specific object
--
SELECT SYSTEM_OBJECT_NAME, OBJECT_TYPE, AUTHORIZATION_NAME,
       OBJECT_AUTHORITY, DATA_AUTHORITY,
       DATA_READ, DATA_ADD, DATA_UPDATE, DATA_DELETE, DATA_EXECUTE
  FROM QSYS2.OBJECT_PRIVILEGES
  WHERE SYSTEM_OBJECT_SCHEMA = 'MYLIB'
    AND SYSTEM_OBJECT_NAME = 'MYFILE'
    AND OBJECT_TYPE = '*FILE';
stop;

--
-- Find locks on an object (who is using it?)
--
SELECT SYSTEM_OBJECT_NAME, OBJECT_TYPE, LOCK_STATE, LOCK_STATUS,
       LOCK_TYPE, JOB_NAME, LOCK_SCOPE, THREAD_ID
  FROM QSYS2.OBJECT_LOCK_INFO
  WHERE SYSTEM_OBJECT_SCHEMA = 'MYLIB'
    AND SYSTEM_OBJECT_NAME = 'MYFILE'
    AND OBJECT_TYPE = '*FILE';
stop;

-- =============================================================================================
-- =============================================================================================
--                         Spool File Management - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Find output queues with the most spool files
--
SELECT OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME,
       NUMBER_OF_FILES, OUTPUT_QUEUE_STATUS,
       WRITER_JOB_NAME, WRITER_JOB_STATUS
  FROM QSYS2.OUTPUT_QUEUE_INFO
  ORDER BY NUMBER_OF_FILES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find spool files for a specific user across all output queues
--
SELECT SPOOLED_FILE_NAME, JOB_NAME, STATUS, TOTAL_PAGES, SIZE,
       CREATE_TIMESTAMP, OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  WHERE USER_NAME = 'MYUSER'
  ORDER BY CREATE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Top spool storage consumers by user
--
SELECT USER_NAME, COUNT(*) AS TOTAL_FILES,
       SUM(TOTAL_PAGES) AS TOTAL_PAGES,
       SUM(SIZE) AS TOTAL_SIZE_BYTES
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  GROUP BY USER_NAME
  ORDER BY TOTAL_SIZE_BYTES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find held spool files system-wide
--
SELECT SPOOLED_FILE_NAME, JOB_NAME, STATUS, TOTAL_PAGES, SIZE,
       USER_NAME, CREATE_TIMESTAMP, OUTPUT_QUEUE_NAME
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  WHERE STATUS = 'HELD'
  ORDER BY CREATE_TIMESTAMP ASC
  FETCH FIRST 100 ROWS ONLY;
stop;

--
-- Spool file detail for a specific job
--
SELECT SPOOLED_FILE_NAME, FILE_NUMBER, FILE_STATUS, TOTAL_PAGES,
       NUMBER_OF_COPIES, OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME,
       CREATE_TIMESTAMP, SIZE, USER_DATA, FORM_TYPE, PRINTER_FILE_NAME
  FROM TABLE(QSYS2.SPOOLED_FILE_INFO(JOB_NAME => '012345/MYUSER/MYJOB'))
  ORDER BY FILE_NUMBER;
stop;

--
-- List printer file definitions in a library
--
SELECT SYSTEM_TABLE_SCHEMA AS LIBRARY, SYSTEM_TABLE_NAME AS PRINTER_FILE,
       TABLE_TEXT AS DESCRIPTION
  FROM QSYS2.SYSTABLES
  WHERE FILE_TYPE = 'P'
  ORDER BY SYSTEM_TABLE_SCHEMA, SYSTEM_TABLE_NAME
  FETCH FIRST 100 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          NVMe Device Monitoring - Examples
-- =============================================================================================
-- =============================================================================================

--
-- NVMe device inventory — firmware, capacity, temperature, and health
--
SELECT RESOURCE_NAME, SERIAL_NUMBER, FIRMWARE_LEVEL,
       NAMESPACE_CAPACITY, NAMESPACE_UTILIZATION,
       CONTROLLER_TEMPERATURE, COMPOSITE_TEMPERATURE,
       PERCENTAGE_USED, AVAILABLE_SPARE
  FROM QSYS2.NVME_INFO
  ORDER BY RESOURCE_NAME;
stop;

--
-- NVMe locking policy status
--
SELECT RESOURCE_NAME, LOCKING_SUPPORTED, ELIGIBLE_POLICY, UNDER_POLICY
  FROM QSYS2.LOCKING_POLICY_INFO
  ORDER BY RESOURCE_NAME;
stop;
