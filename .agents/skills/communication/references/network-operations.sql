--
-- Communication, Messaging, and Network Operations
--
-- Author: Scott Forstie style
-- Date:   February, 2026
--
-- Working examples for message queue monitoring, history log analysis,
-- TCP/IP connection monitoring, network configuration, HTTP servers,
-- and time synchronization on IBM i using QSYS2 SQL services.
--
-- Below, you'll find working examples to get you started...
--
stop;

-- =============================================================================================
-- =============================================================================================
--                            Message Queue & History Log - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Read the most recent messages from the system operator message queue (QSYSOPR)
--
SELECT MESSAGE_ID, MESSAGE_TYPE, SEVERITY, MESSAGE_TEXT,
       FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find unanswered inquiry messages on QSYSOPR that need a reply
--
SELECT MESSAGE_ID, SEVERITY, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT,
       FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'
    AND MESSAGE_TYPE = 'INQUIRY'
  ORDER BY MESSAGE_TIMESTAMP DESC;
stop;

--
-- Find high-severity messages (errors and critical alerts) on QSYSOPR
--
SELECT MESSAGE_ID, SEVERITY, MESSAGE_TYPE, MESSAGE_TEXT,
       FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'
    AND SEVERITY >= 40
  ORDER BY SEVERITY DESC, MESSAGE_TIMESTAMP DESC
  FETCH FIRST 100 ROWS ONLY;
stop;

--
-- Read messages from a specific user's message queue
--
SELECT MESSAGE_ID, MESSAGE_TYPE, SEVERITY, MESSAGE_TEXT,
       FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QPGMR'
    AND MESSAGE_QUEUE_LIBRARY = 'QSYS'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Search the system history log for security-related events
--
SELECT MESSAGE_ID, SEVERITY, MESSAGE_TEXT, FROM_USER,
       FROM_JOB, FROM_PROGRAM, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE MESSAGE_ID LIKE 'CPF%'
    AND SEVERITY >= 30
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 100 ROWS ONLY;
stop;

--
-- Search history log for events related to a specific message ID
-- Common IDs: CPC1221 (IPL complete), CPF1124 (job ended abnormally),
--             CPI0953 (subsystem started), CPC1230 (abnormal IPL)
--
SELECT MESSAGE_ID, MESSAGE_TYPE, SEVERITY, MESSAGE_TEXT,
       MESSAGE_SECOND_LEVEL_TEXT, FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE MESSAGE_ID = 'CPF1124'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
stop;

--
-- Find all history log entries from the last hour
--
SELECT MESSAGE_ID, SEVERITY, MESSAGE_TEXT, FROM_USER,
       FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE MESSAGE_TIMESTAMP >= CURRENT_TIMESTAMP - 1 HOURS
  ORDER BY MESSAGE_TIMESTAMP DESC;
stop;

--
-- Determine whether the next IPL will be normal or abnormal
-- by checking for abnormal end indicators since last IPL
--
WITH last_ipl(ipl_time)
   AS (SELECT job_entered_system_time
          FROM TABLE(qsys2.job_info(job_status_filter => '*ACTIVE',
             job_user_filter => 'QSYS')) x
          WHERE job_name = '000000/QSYS/SCPF'),
   abnormal(abnormal_count)
   AS (SELECT COUNT(*)
          FROM last_ipl,
          TABLE(qsys2.history_log_info(ipl_time, CURRENT TIMESTAMP)) x
          WHERE message_id IN ('CPC1225'))
   SELECT
      CASE
         WHEN abnormal_count = 0
            THEN 'NEXT IPL WILL BE NORMAL'
            ELSE 'NEXT IPL WILL BE ABNORMAL - COUNT: '
               CONCAT abnormal_count
      END AS next_ipl_indicator FROM abnormal;
stop;

-- =============================================================================================
-- =============================================================================================
--                         Network Connections & TCP/IP - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Find the busiest network connections by total bytes transferred
--
SELECT LOCAL_ADDRESS, LOCAL_PORT, REMOTE_ADDRESS, REMOTE_PORT,
       CONNECTION_STATE,
       BYTES_SENT_REMOTELY, BYTES_RECEIVED_LOCALLY,
       BYTES_SENT_REMOTELY + BYTES_RECEIVED_LOCALLY AS TOTAL_BYTES,
       TCP_STATE, CONNECTION_TYPE, BOUND_USER
  FROM QSYS2.NETSTAT_INFO
  ORDER BY TOTAL_BYTES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find all established TCP connections and who they belong to
--
SELECT LOCAL_ADDRESS, LOCAL_PORT, REMOTE_ADDRESS, REMOTE_PORT,
       BOUND_USER, BYTES_SENT_REMOTELY, BYTES_RECEIVED_LOCALLY
  FROM QSYS2.NETSTAT_INFO
  WHERE CONNECTION_STATE = 'ESTABLISHED'
  ORDER BY BYTES_SENT_REMOTELY + BYTES_RECEIVED_LOCALLY DESC;
stop;

--
-- Find all listening ports and the services behind them
--
SELECT LOCAL_ADDRESS, LOCAL_PORT, CONNECTION_TYPE,
       BOUND_USER, TCP_STATE
  FROM QSYS2.NETSTAT_INFO
  WHERE CONNECTION_STATE = 'LISTEN'
  ORDER BY LOCAL_PORT;
stop;

--
-- Identify which jobs are handling the most network traffic
--
SELECT JOB_NAME, REMOTE_ADDRESS, REMOTE_PORT, LOCAL_PORT,
       LOCAL_PORT_NAME, CONNECTION_TYPE,
       BYTES_SENT, BYTES_RECEIVED,
       BYTES_SENT + BYTES_RECEIVED AS TOTAL_BYTES,
       CONNECTION_STATE
  FROM QSYS2.NETSTAT_JOB_INFO
  ORDER BY TOTAL_BYTES DESC
  FETCH FIRST 20 ROWS ONLY;
stop;

--
-- Find all network jobs communicating with a specific remote IP
--
SELECT JOB_NAME, REMOTE_ADDRESS, REMOTE_PORT, LOCAL_PORT,
       LOCAL_PORT_NAME, BYTES_SENT, BYTES_RECEIVED
  FROM QSYS2.NETSTAT_JOB_INFO
  WHERE REMOTE_ADDRESS = '10.0.0.1'
  ORDER BY BYTES_SENT + BYTES_RECEIVED DESC;
stop;

-- =============================================================================================
-- =============================================================================================
--                   Network Configuration & Interface Status - Examples
-- =============================================================================================
-- =============================================================================================

--
-- Review all TCP/IP interface configurations and their status
--
SELECT INTERNET_ADDRESS, NETWORK_ADDRESS, SUBNET_MASK,
       INTERFACE_LINE_TYPE, LINE_DESCRIPTION,
       INTERFACE_STATUS, INTERFACE_TYPE, CONFIGURED_MTU
  FROM QSYS2.NETSTAT_INTERFACE_INFO
  ORDER BY INTERFACE_STATUS, INTERNET_ADDRESS;
stop;

--
-- Show only active network interfaces
--
SELECT INTERNET_ADDRESS, SUBNET_MASK, LINE_DESCRIPTION,
       INTERFACE_TYPE, CONFIGURED_MTU
  FROM QSYS2.NETSTAT_INTERFACE_INFO
  WHERE INTERFACE_STATUS = 'ACTIVE'
  ORDER BY INTERNET_ADDRESS;
stop;

--
-- Review the TCP/IP routing table sorted by precedence
--
SELECT ROUTE_DESTINATION, SUBNET_MASK, NEXT_HOP,
       ROUTE_TYPE, ROUTE_PRECEDENCE, ROUTE_STATUS,
       MTU, INTERFACE_LINE_TYPE
  FROM QSYS2.NETSTAT_ROUTE_INFO
  ORDER BY ROUTE_PRECEDENCE;
stop;

--
-- Get the system hostname, domain, and TCP/IP stack configuration
--
SELECT LOCAL_HOST_NAME, LOCAL_DOMAIN_NAME, HOST_VERSION,
       CLIENT_IP_ADDRESS, DNS_SEARCH_ORDER, TCP_STATE
  FROM QSYS2.TCPIP_INFO;
stop;

--
-- Review system network attributes (DSPNETA equivalent)
--
SELECT *
  FROM QSYS2.NETWORK_ATTRIBUTE_INFO;
stop;

-- =============================================================================================
-- =============================================================================================
--                        HTTP Servers & Time Sync - Examples
-- =============================================================================================
-- =============================================================================================

--
-- List all HTTP server instances with their current status
--
SELECT SERVER_NAME, SERVER_TYPE, SERVER_STATUS,
       LISTENING_PORT, SERVER_ROOT_DIRECTORY,
       SERVER_DESCRIPTION, AUTOSTART
  FROM QSYS2.HTTP_SERVER_INFO
  ORDER BY SERVER_STATUS, SERVER_NAME;
stop;

--
-- Find only active (running) HTTP servers
--
SELECT SERVER_NAME, LISTENING_PORT, SERVER_ROOT_DIRECTORY, AUTOSTART
  FROM QSYS2.HTTP_SERVER_INFO
  WHERE SERVER_STATUS = 'ACTIVE'
  ORDER BY SERVER_NAME;
stop;

--
-- Check NTP/SNTP time synchronization configuration and status
--
SELECT TIME_SERVER, PROTOCOL, POLL_INTERVAL,
       SERVER_AUTHENTICATION, SERVER_STATUS,
       LAST_KNOWN_DIFFERENCE
  FROM QSYS2.TIME_PROTOCOL_INFO
  ORDER BY TIME_SERVER;
stop;

--
-- Summary: count of messages on QSYSOPR by severity range
--
SELECT CASE
         WHEN SEVERITY BETWEEN 0 AND 29 THEN 'INFORMATIONAL (0-29)'
         WHEN SEVERITY BETWEEN 30 AND 39 THEN 'WARNING (30-39)'
         WHEN SEVERITY >= 40 THEN 'ERROR/CRITICAL (40+)'
       END AS SEVERITY_RANGE,
       COUNT(*) AS MESSAGE_COUNT,
       MAX(MESSAGE_TIMESTAMP) AS MOST_RECENT
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'
  GROUP BY CASE
         WHEN SEVERITY BETWEEN 0 AND 29 THEN 'INFORMATIONAL (0-29)'
         WHEN SEVERITY BETWEEN 30 AND 39 THEN 'WARNING (30-39)'
         WHEN SEVERITY >= 40 THEN 'ERROR/CRITICAL (40+)'
       END
  ORDER BY SEVERITY_RANGE;
stop;
