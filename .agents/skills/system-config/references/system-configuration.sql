--
-- Category: System Configuration, Administration, and PTF Management
-- Date:     February, 2026
--
--
-- Working SQL examples for IBM i system configuration, software inventory,
-- PTF currency assessment, hardware resources, licensing, and administration.
--
-- These queries use QSYS2, SYSTOOLS, and SYSIBMADM SQL services.
-- All queries are read-only SELECT statements.
--
-- For both topics, it is a best practice to use as many of the optional UDTF filters as possible.
-- By using the UDTF filters instead of predicates on the WHERE clause, the performance of
-- your queries will likely be in the best possible range.
--
stop;

-- =============================================================================================
-- =============================================================================================
--                              System Values - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Review all security-related system values
--
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SYSTEM_VALUE_NAME_DESCRIPTION
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE SYSTEM_VALUE_NAME LIKE 'QSEC%'
  ORDER BY SYSTEM_VALUE_NAME;
stop;

--
-- Review key performance-related system values
--
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SYSTEM_VALUE_NAME_DESCRIPTION
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE SYSTEM_VALUE_NAME IN (
    'QBASACTLVL', 'QBASPOOL', 'QMCHPOOL', 'QPFRADJ',
    'QTOTJOB', 'QADLTOTJ', 'QMAXACTLVL', 'QDBFSTCCOL'
  )
  ORDER BY SYSTEM_VALUE_NAME;
stop;

--
-- Review password and authentication system values
--
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SYSTEM_VALUE_NAME_DESCRIPTION
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE SYSTEM_VALUE_NAME IN (
    'QPWDEXPITV', 'QPWDLVL', 'QPWDMAXLEN', 'QPWDMINLEN',
    'QPWDRQDDIF', 'QPWDRQDDGT', 'QPWDLMTCHR', 'QPWDLMTREP',
    'QMAXSIGN', 'QMAXSGNACN', 'QLMTSECOFR', 'QRETSVRSEC'
  )
  ORDER BY SYSTEM_VALUE_NAME;
stop;

--
-- Review all system values with their current settings
--
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SYSTEM_VALUE_NAME_DESCRIPTION
  FROM QSYS2.SYSTEM_VALUE_INFO
  ORDER BY SYSTEM_VALUE_NAME
  FETCH FIRST 200 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Subsystem Configuration - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all active subsystems with their job counts
--
SELECT SUBSYSTEM_DESCRIPTION, SUBSYSTEM_DESCRIPTION_LIBRARY,
       CURRENT_ACTIVE_JOBS, MAXIMUM_ACTIVE_JOBS, STATUS,
       CONTROLLING_SUBSYSTEM, TEXT_DESCRIPTION
  FROM QSYS2.SUBSYSTEM_INFO
  WHERE STATUS = 'ACTIVE'
  ORDER BY CURRENT_ACTIVE_JOBS DESC;
stop;

--
-- Review subsystem pool assignments and memory configuration
--
SELECT SUBSYSTEM_DESCRIPTION, SUBSYSTEM_DESCRIPTION_LIBRARY,
       SUBSYSTEM_POOL_ID, POOL_NAME, POOL_SIZE,
       ACTIVITY_LEVEL, TEXT_DESCRIPTION
  FROM QSYS2.SUBSYSTEM_POOL_INFO
  ORDER BY SUBSYSTEM_DESCRIPTION, SUBSYSTEM_POOL_ID;
stop;

--
-- Review job queues assigned to active subsystems
--
SELECT SUBSYSTEM_DESCRIPTION, JOB_QUEUE_NAME, JOB_QUEUE_LIBRARY,
       MAXIMUM_ACTIVE_JOBS, SEQUENCE_NUMBER, JOB_QUEUE_STATUS
  FROM QSYS2.SUBSYSTEM_JOB_QUEUE_INFO
  ORDER BY SUBSYSTEM_DESCRIPTION, SEQUENCE_NUMBER;
stop;

--
-- Review routing entries for a specific subsystem
--
SELECT SUBSYSTEM_DESCRIPTION, SUBSYSTEM_DESCRIPTION_LIBRARY,
       ROUTING_ENTRY_SEQUENCE_NUMBER, PROGRAM_NAME, PROGRAM_LIBRARY,
       CLASS_NAME, CLASS_LIBRARY, MAXIMUM_ACTIVE_ROUTING_STEPS,
       COMPARE_VALUE, STARTING_POSITION
  FROM QSYS2.ROUTING_ENTRY_INFO
  WHERE SUBSYSTEM_DESCRIPTION = 'QBATCH'
  ORDER BY ROUTING_ENTRY_SEQUENCE_NUMBER;
stop;

-- =============================================================================================
-- =============================================================================================
--                         PTF Management - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Get a high-level summary of PTF group currency
--
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
    FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT
  COUNT(*) AS TOTAL_PTF_GROUPS,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY LIKE '%CURRENT%' THEN 1 ELSE 0 END) AS CURRENT_GROUPS,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY = 'UPDATE AVAILABLE' THEN 1 ELSE 0 END) AS UPDATES_AVAILABLE,
  SUM(CASE WHEN P.PTF_GROUP_CURRENCY LIKE '%NOT AVAILABLE%' THEN 1 ELSE 0 END) AS INFO_NOT_AVAILABLE,
  MAX(P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS MAX_LEVELS_BEHIND
  FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
  WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0';
stop;

--
-- Check all PTF group currency for the current release
--
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
    FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_CURRENCY, P.PTF_GROUP_ID, P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED, P.PTF_GROUP_LEVEL_AVAILABLE,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND,
       P.LAST_UPDATED_BY_IBM
  FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
  WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
  ORDER BY LEVELS_BEHIND DESC;
stop;

--
-- Find PTF groups that are critically behind (5+ levels)
--
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE
    FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_ID, P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED, P.PTF_GROUP_LEVEL_AVAILABLE,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND,
       P.LAST_UPDATED_BY_IBM, P.PTF_GROUP_CURRENCY
  FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
  WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
    AND (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) >= 5
  ORDER BY LEVELS_BEHIND DESC;
stop;

--
-- List all installed PTF groups with their status
--
SELECT PTF_GROUP_NAME, PTF_GROUP_DESCRIPTION,
       PTF_GROUP_LEVEL, PTF_GROUP_TARGET_RELEASE,
       PTF_GROUP_STATUS
  FROM QSYS2.GROUP_PTF_INFO
  ORDER BY PTF_GROUP_NAME, PTF_GROUP_LEVEL DESC
  FETCH FIRST 100 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                     Hardware & Software Inventory - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all hardware resources and their operational status
--
SELECT RESOURCE_NAME, RESOURCE_CATEGORY, STATUS,
       DEVICE_TYPE, DEVICE_MODEL, SERIAL_NUMBER,
       TEXT_DESCRIPTION
  FROM QSYS2.HARDWARE_RESOURCE_INFO
  ORDER BY RESOURCE_CATEGORY, RESOURCE_NAME;
stop;

--
-- Get detailed processor information
--
SELECT RESOURCE_NAME, STATUS, DEVICE_TYPE, DEVICE_MODEL,
       SERIAL_NUMBER, PART_NUMBER, TEXT_DESCRIPTION,
       LOCATION_CODE, BUS_NUMBER, BOARD_NUMBER
  FROM TABLE(QSYS2.HARDWARE_RESOURCE_INFO(
    RESOURCE_CATEGORY => 'PROCESSOR',
    DETAILED_INFO => 'YES'))
  ORDER BY RESOURCE_NAME;
stop;

--
-- Find failed or non-operational hardware resources
--
SELECT RESOURCE_NAME, RESOURCE_CATEGORY, STATUS, EXTENDED_STATUS,
       DEVICE_TYPE, DEVICE_MODEL, TEXT_DESCRIPTION
  FROM QSYS2.HARDWARE_RESOURCE_INFO
  WHERE STATUS <> 'OPERATIONAL'
  ORDER BY STATUS, RESOURCE_CATEGORY;
stop;

--
-- List installed software products with error detection
--
SELECT PRODUCT_ID, PRODUCT_OPTION, RELEASE_LEVEL,
       SYMBOLIC_LOAD_STATE, LOAD_ERROR, SUPPORTED,
       COMPATIBLE, TEXT_DESCRIPTION
  FROM QSYS2.SOFTWARE_PRODUCT_INFO
  WHERE INSTALLED = 'YES'
  ORDER BY PRODUCT_ID, PRODUCT_OPTION
  FETCH FIRST 100 ROWS ONLY;
stop;

--
-- Check for software products with problems
--
SELECT *
  FROM TABLE(SYSTOOLS.CHECK_PRODUCT_OPTIONS())
  ORDER BY 1;
stop;

--
-- Review license compliance and usage
--
SELECT PRODUCT_ID, PRODUCT_TEXT, USAGE_LIMIT, USAGE_COUNT,
       PEAK_USAGE, LAST_PEAK, COMPLIANCE_TYPE,
       LICENSE_EXPIRATION, GRACE_PERIOD
  FROM QSYS2.LICENSE_INFO
  WHERE INSTALLED = 'YES'
  ORDER BY PRODUCT_ID;
stop;

-- =============================================================================================
-- =============================================================================================
--                   Configuration Status & Network - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all varied-off or failed configuration objects
--
SELECT OBJECT_NAME, OBJECT_TYPE, OBJECT_ATTRIBUTE,
       STATUS, STATUS_DESCRIPTION, TEXT_DESCRIPTION
  FROM SYSTOOLS.CONFIGURATION_STATUS
  WHERE STATUS NOT IN ('ACTIVE', 'VARIED ON')
  ORDER BY OBJECT_TYPE, OBJECT_NAME;
stop;

--
-- Review Service Tools Server configuration
--
SELECT SERVER_ENABLED, SERVER_START_ON_IPL, RESOURCE_NAME,
       SERVER_NAME, IPV4_ADDRESS, GATEWAY_ADDRESS,
       SUBNET_MASK, DUPLEX, NETWORK_SPEED
  FROM QSYS2.SERVICE_TOOLS_SERVER_INFO
  ORDER BY RESOURCE_NAME;
stop;

--
-- Review system environment information (OS version, serial number, etc.)
--
SELECT OS_NAME, OS_VERSION, OS_RELEASE,
       HOST_NAME, PARTITION_NAME,
       TOTAL_MEMORY, TOTAL_PROCESSORS
  FROM SYSIBMADM.ENV_SYS_INFO;
stop;

-- =============================================================================================
-- =============================================================================================
--                       Java Environment - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List JVMs consuming the most memory
--
SELECT JOB_NAME, JOB_USER, CURRENT_HEAP_SIZE, MAX_HEAP_SIZE,
       IN_USE_HEAP_SIZE, TOTAL_GC_TIME, JAVA_THREAD_COUNT,
       JAVA_HOME
  FROM QSYS2.JVM_INFO
  ORDER BY CURRENT_HEAP_SIZE DESC
  FETCH FIRST 10 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                     SQL Service Discovery - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all service categories with counts
--
SELECT SERVICE_CATEGORY, COUNT(*) AS SERVICE_COUNT
  FROM QSYS2.SERVICES_INFO
  GROUP BY SERVICE_CATEGORY
  ORDER BY SERVICE_COUNT DESC;
stop;

--
-- Find all services related to system configuration
--
SELECT SERVICE_SCHEMA_NAME, SERVICE_NAME, SQL_OBJECT_TYPE,
       EARLIEST_POSSIBLE_RELEASE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'CONFIGURATION'
  ORDER BY SERVICE_SCHEMA_NAME, SERVICE_NAME;
stop;
