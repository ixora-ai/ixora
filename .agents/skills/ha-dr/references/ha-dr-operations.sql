--
-- High Availability, Disaster Recovery, and Journal Management
--
-- Author: Scott Forstie style examples
-- Date:   February, 2026
--
--
-- Working SQL examples for HA/DR operations on IBM i.
-- Covers: journals, journal receivers, save/restore history,
-- media devices, Db2 Mirror, Migrate While Active, and replication.
--
-- All queries use QSYS2 SQL services (read-only).
--
stop;

-- =============================================================================================
-- =============================================================================================
--                            Journal Management - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all journals on the system with their attached receivers
--
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_TYPE,
       ATTACHED_RECEIVER_NAME, ATTACHED_RECEIVER_LIBRARY,
       MESSAGE_QUEUE, MESSAGE_QUEUE_LIBRARY
  FROM QSYS2.JOURNAL_INFO
  ORDER BY JOURNAL_LIBRARY, JOURNAL_NAME;
stop;

--
-- Find journals in a specific library
--
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_TYPE,
       ATTACHED_RECEIVER_NAME, ATTACHED_RECEIVER_LIBRARY
  FROM QSYS2.JOURNAL_INFO
  WHERE JOURNAL_LIBRARY = 'PRODLIB'
  ORDER BY JOURNAL_NAME;
stop;

--
-- Review the system audit journal (QAUDJRN)
--
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_TYPE,
       ATTACHED_RECEIVER_NAME, ATTACHED_RECEIVER_LIBRARY,
       MESSAGE_QUEUE, MESSAGE_QUEUE_LIBRARY
  FROM QSYS2.JOURNAL_INFO
  WHERE JOURNAL_NAME = 'QAUDJRN' AND JOURNAL_LIBRARY = 'QSYS';
stop;

--
-- List journal receivers ordered by size (largest first) to find oversized receivers
--
SELECT JOURNAL_RECEIVER_NAME, JOURNAL_RECEIVER_LIBRARY,
       JOURNAL_NAME, JOURNAL_LIBRARY,
       STATUS, SIZE,
       ATTACH_TIMESTAMP, DETACH_TIMESTAMP
  FROM QSYS2.JOURNAL_RECEIVER_INFO
  ORDER BY SIZE DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find currently attached receivers and their growth
--
SELECT JOURNAL_RECEIVER_NAME, JOURNAL_RECEIVER_LIBRARY,
       JOURNAL_NAME, JOURNAL_LIBRARY,
       SIZE, ATTACH_TIMESTAMP,
       TIMESTAMPDIFF(8, CAST(CURRENT TIMESTAMP - ATTACH_TIMESTAMP AS CHAR(22)))
         AS HOURS_ATTACHED
  FROM QSYS2.JOURNAL_RECEIVER_INFO
  WHERE STATUS = 'ATTACHED'
  ORDER BY SIZE DESC;
stop;

--
-- List objects journaled to a specific journal
--
SELECT OBJECT_NAME, OBJECT_LIBRARY, OBJECT_TYPE,
       JOURNAL_IMAGES, OMIT_JOURNAL_ENTRY
  FROM QSYS2.JOURNALED_OBJECTS
  WHERE JOURNAL_NAME = 'QAUDJRN'
    AND JOURNAL_LIBRARY = 'QSYS'
  ORDER BY OBJECT_LIBRARY, OBJECT_NAME;
stop;

--
-- Find all journaled physical files (*FILE) across the system
-- Useful for verifying journaling coverage of production data
--
SELECT j.OBJECT_NAME, j.OBJECT_LIBRARY, j.OBJECT_TYPE,
       j.JOURNAL_IMAGES, j.OMIT_JOURNAL_ENTRY,
       ji.JOURNAL_NAME, ji.JOURNAL_LIBRARY
  FROM QSYS2.JOURNAL_INFO ji
  CROSS JOIN LATERAL (
    SELECT OBJECT_NAME, OBJECT_LIBRARY, OBJECT_TYPE,
           JOURNAL_IMAGES, OMIT_JOURNAL_ENTRY
      FROM QSYS2.JOURNALED_OBJECTS
      WHERE JOURNAL_NAME = ji.JOURNAL_NAME
        AND JOURNAL_LIBRARY = ji.JOURNAL_LIBRARY
        AND OBJECT_TYPE = '*FILE'
  ) j
  ORDER BY j.OBJECT_LIBRARY, j.OBJECT_NAME
  FETCH FIRST 200 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                          Backup & Recovery - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List recent save files ordered by save timestamp
--
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, SAVE_TIMESTAMP,
       OBJECTS_SAVED, LIBRARY_NAME, SAVE_COMMAND,
       TARGET_RELEASE, SAVE_ACTIVE_OPTION
  FROM QSYS2.SAVE_FILE_INFO
  ORDER BY SAVE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find save files for a specific library
--
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, SAVE_TIMESTAMP,
       OBJECTS_SAVED, LIBRARY_NAME, SAVE_COMMAND,
       TARGET_RELEASE
  FROM QSYS2.SAVE_FILE_INFO
  WHERE LIBRARY_NAME = 'PRODLIB'
  ORDER BY SAVE_TIMESTAMP DESC;
stop;

--
-- Search for a specific object across all save files
--
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, LIBRARY_NAME,
       OBJECT_NAME, OBJECT_TYPE, SAVE_TIMESTAMP,
       OBJECT_SIZE, OBJECT_OWNER
  FROM QSYS2.SAVE_FILE_OBJECTS
  WHERE OBJECT_NAME = 'CUSTMAST'
  ORDER BY SAVE_TIMESTAMP DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Inspect objects in a specific save file
--
SELECT LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE,
       SAVE_TIMESTAMP, OBJECT_SIZE, OBJECT_OWNER,
       CREATE_TIMESTAMP
  FROM TABLE(QSYS2.SAVE_FILE_OBJECTS(
    SAVE_FILE => 'MYSAVF',
    SAVE_FILE_LIBRARY => 'BACKUP',
    OBJECT_TYPE_FILTER => '*ALL',
    DETAILED_INFO => 'ALL'))
  ORDER BY LIBRARY_NAME, OBJECT_NAME;
stop;

--
-- Check tape library device status
--
SELECT DEVICE_NAME, DEVICE_STATUS, RESOURCE_NAME,
       DEVICE_TYPE, DEVICE_MODEL, SERIAL_NUMBER,
       DEVICE_DESCRIPTION_TEXT
  FROM QSYS2.MEDIA_LIBRARY_INFO
  ORDER BY DEVICE_NAME;
stop;

--
-- Audit tape cartridge inventory and availability
--
SELECT VOLUME_IDENTIFIER, STATUS, CATEGORY,
       DEVICE_NAME, LOCATION, DENSITY,
       WRITE_PROTECTED
  FROM QSYS2.TAPE_CARTRIDGE_INFO
  ORDER BY VOLUME_IDENTIFIER;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Db2 Mirror Monitoring - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Primary mirror health check: replication status for SYSBAS and all IASPs
--
SELECT IASP_NAME, REPLICATION_STATE, MIRROR_ROLE, SUSPEND_STATE,
       AUTO_RESUME, DEFAULT_INCLUSION_STATE, MIRROR_STATE,
       IASP_NUMBER
  FROM QSYS2.MIRROR_INFO
  ORDER BY IASP_NUMBER;
stop;

--
-- View cluster topology: node names, addresses, roles, and status
--
SELECT CLUSTER_NAME, DEVICE_DOMAIN, NODE_NAME, NODE_STATUS,
       PRIMARY_ADDRESS, SECONDARY_ADDRESS, NODE_ROLE
  FROM QSYS2.MIRROR_CLUSTER_INFO
  ORDER BY NODE_NAME;
stop;

--
-- Check IP takeover group readiness
-- Look for groups where PREFERRED_NODE <> CURRENT_NODE (not on preferred)
--
SELECT GROUP_NAME, IP_ADDRESS, PREFERRED_NODE, CURRENT_NODE,
       AUTO_SWITCHBACK, IASP_NAME, TEXT_DESCRIPTION,
       CASE WHEN PREFERRED_NODE <> CURRENT_NODE
            THEN 'NOT ON PREFERRED NODE'
            ELSE 'OK'
       END AS TAKEOVER_STATUS
  FROM QSYS2.MIRROR_TAKEOVER_INFO
  ORDER BY GROUP_NAME, IP_ADDRESS;
stop;

--
-- Network redundancy group health
--
SELECT NRG_NAME, NRG_TYPE, ACTIVE_LINK_COUNT,
       LOAD_BALANCE_LINK_COUNT, NRG_STATUS
  FROM QSYS2.NRG_INFO
  ORDER BY NRG_NAME;
stop;

--
-- Pending resynchronization objects (objects still needing resync)
--
SELECT IASP_NAME, LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE,
       RESYNC_TYPE, TRACKING_TIME, PRIORITY
  FROM QSYS2.RESYNC_STATUS
  WHERE ENDTIME IS NULL
  ORDER BY TRACKING_TIME;
stop;

--
-- RDMA link traffic analysis: identify busiest links
--
SELECT LOCAL_ADDRESS, REMOTE_ADDRESS, LINK_STATE,
       INBOUND_RDMA_BYTES, OUTBOUND_RDMA_BYTES,
       NRG_NAME, LINK_PRIORITY
  FROM QSYS2.RDMA_LINK_INFO
  ORDER BY OUTBOUND_RDMA_BYTES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

-- =============================================================================================
-- =============================================================================================
--                      Migrate While Active - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Check overall Migrate While Active environment status
--
SELECT ENTRY_TYPE, SOURCE_NODE_STATE, COPY_NODE_STATE,
       MIGRATION_STAGE, MIGRATION_PHASE, PENDING_MIGRATION_PHASE,
       MIGRATION_PHASE_DETAIL, MIGRATION_DETAIL_INFO_TEXT,
       SOURCE_NODE, COPY_NODE, PRIMARY_NODE
  FROM QSYS2.MIGRATION_MANAGER_INFO
  ORDER BY ENTRY_TYPE;
stop;

--
-- Monitor library migration progress: find objects still migrating
--
SELECT LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE, TRACKING_STATE,
       INITIAL_TRACKING_TIME, OBJECT_SIZE, MIGRATION_START_TIME,
       FAILURE_MESSAGE
  FROM QSYS2.LIBRARY_MIGRATION_LIST
  WHERE TRACKING_STATE = 'MIGRATING'
  ORDER BY MIGRATION_START_TIME;
stop;

--
-- Estimate final synchronization time for cutover planning
--
SELECT *
  FROM TABLE(QSYS2.ESTIMATE_FINAL_SYNCHRONIZATION_TIME());
stop;

--
-- Check network bandwidth to the copy node (3 measurements)
--
SELECT *
  FROM TABLE(QSYS2.MIGRATION_NETWORK_BANDWIDTH(3));
stop;
