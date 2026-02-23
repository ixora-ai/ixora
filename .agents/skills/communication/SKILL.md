---
name: communication
description: "IBM i communication management, message queue monitoring, SMTP configuration, network status, TCP/IP connections, SNA device management, and system messaging using SQL services via ibmi-mcp-server"
---

# IBM i Communication, Messaging & Network Operations

Monitor message queues, browse the system history log, analyze network connections, review TCP/IP configuration, and manage communication services on IBM i using SQL views and table functions from QSYS2.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### QSYS2.MESSAGE_QUEUE_INFO
**Purpose:** Read messages from any message queue on the system

**Use for:**
- Reading QSYSOPR (system operator) messages
- Browsing user or program message queues
- Filtering by severity, type, or message ID
- Identifying unanswered inquiry messages
- Replacing: DSPMSG, WRKMSGQ

### QSYS2.HISTORY_LOG_INFO
**Purpose:** Browse the system history log (QHST) for system-wide events

**Use for:**
- Reviewing recent system events (IPL, security, errors)
- Filtering by severity threshold or time range
- Searching for specific message IDs or text patterns
- Correlating events across time windows
- Replacing: DSPLOG, DSPMSG MSGQ(QHST)

### QSYS2.NETSTAT_INFO
**Purpose:** List active TCP/IP connections with traffic statistics

**Use for:**
- Monitoring network traffic volume (bytes sent/received)
- Identifying busiest connections
- Reviewing connection states (established, listening, time-wait)
- Finding connections by local or remote address/port
- Replacing: NETSTAT *CNN, WRKTCPCNN

### QSYS2.NETSTAT_INTERFACE_INFO
**Purpose:** List TCP/IP network interfaces with configuration details

**Use for:**
- Reviewing IP address assignments and subnet masks
- Checking interface status (active, inactive)
- Identifying line descriptions and MTU settings
- Replacing: NETSTAT *IFC

### QSYS2.NETSTAT_JOB_INFO
**Purpose:** Map network connections to IBM i jobs

**Use for:**
- Identifying which jobs handle specific connections
- Correlating network traffic with server jobs
- Finding jobs by remote IP address
- Replacing: NETSTAT option 3

### QSYS2.NETSTAT_ROUTE_INFO
**Purpose:** Display TCP/IP routing table entries

**Use for:**
- Reviewing route destinations and next hops
- Checking route precedence and status
- Validating network routing configuration
- Replacing: NETSTAT *RTE

### QSYS2.HTTP_SERVER_INFO
**Purpose:** List HTTP server instances and their status

**Use for:**
- Monitoring web server status (active, stopped)
- Reviewing listening ports and document roots
- Checking autostart configuration
- Replacing: WRKACTJOB SBS(QHTTPSVR)

### QSYS2.TCPIP_INFO
**Purpose:** Retrieve TCP/IP stack configuration and identity

**Use for:**
- Getting local hostname and domain name
- Checking DNS configuration
- Verifying OS version
- Replacing: CFGTCP option 12, DSPNETA

### QSYS2.NETWORK_ATTRIBUTE_INFO
**Purpose:** Retrieve system-level network attributes

**Use for:**
- Reviewing system name and default domain
- Checking DNS and DDNS settings
- Examining network authentication parameters
- Replacing: DSPNETA

### QSYS2.TIME_PROTOCOL_INFO
**Purpose:** List NTP/SNTP time server configuration

**Use for:**
- Verifying time synchronization servers
- Checking poll intervals and authentication
- Reviewing last known time drift
- Replacing: CHGNTPA display, WRKTIMZON

## Key Capabilities

### Message Queue Monitoring
- **QSYSOPR Messages** - Read the system operator message queue for critical alerts
- **User Message Queues** - Browse any user or program message queue
- **Severity Filtering** - Filter messages by severity level (0-99)
- **Message Types** - Identify informational, inquiry, completion, diagnostic, escape, and status messages
- **Unanswered Inquiries** - Find inquiry messages awaiting reply

### History Log Analysis
- **System Events** - IPL events, job start/end, subsystem activity
- **Security Events** - Authorization failures, profile changes, object access
- **Error Tracking** - Search for specific error message IDs
- **Pattern Detection** - Find recurring issues by text or message ID patterns
- **Time Correlation** - Filter events within specific time windows

### Network Connection Monitoring
- **Active Connections** - View all TCP/IP connections with state and traffic
- **Traffic Analysis** - Identify highest-volume connections by bytes sent/received
- **Job Mapping** - Correlate connections to IBM i jobs
- **Port Monitoring** - Track which services are listening on which ports

### TCP/IP Configuration
- **Interface Status** - IP addresses, subnet masks, line descriptions
- **Routing Tables** - Route destinations, next hops, precedence
- **Stack Configuration** - Hostname, domain, DNS settings
- **Network Attributes** - System name, authentication, DDNS

### Server Monitoring
- **HTTP Servers** - Status, ports, document roots, autostart settings
- **Time Servers** - NTP/SNTP configuration, synchronization status
- **Remote Database** - RDB directory entries (via QSYS2.RDB_ENTRY_INFO)

## Common Use Cases

### 1. System Operator Message Review
Read QSYSOPR for critical messages requiring attention, filter by severity

### 2. History Log Investigation
Search the history log for specific events, error patterns, or time-correlated issues

### 3. Network Traffic Monitoring
Identify the busiest connections, monitor bytes sent/received, find connection anomalies

### 4. TCP/IP Configuration Audit
Review interface configuration, routing tables, DNS settings, and network attributes

### 5. Connection-to-Job Mapping
Determine which IBM i jobs are handling specific network connections

### 6. HTTP Server Status Check
Monitor web server instances, check listening ports, verify autostart configuration

### 7. Time Synchronization Verification
Verify NTP/SNTP servers are configured and time drift is within acceptable range

### 8. Message Pattern Analysis
Search for recurring message IDs across QHST to detect systematic issues

### 9. Network Interface Health Check
Verify all expected interfaces are active, check MTU settings, review line descriptions

### 10. Security Event Correlation
Search history log for authorization failures and correlate with network activity

### 11. DNS and Name Resolution
Review DNS configuration, perform lookups via QSYS2.DNS_LOOKUP

### 12. Remote Database Connectivity
Review DRDA/DDM connections and RDB directory entries

## Essential Columns

### MESSAGE_QUEUE_INFO
- **MESSAGE_QUEUE_NAME** - Name of the message queue
- **MESSAGE_QUEUE_LIBRARY** - Library containing the queue
- **MESSAGE_ID** - 7-character message identifier (e.g., CPF1234)
- **MESSAGE_TYPE** - INFORMATIONAL, INQUIRY, COMPLETION, DIAGNOSTIC, ESCAPE, REQUEST, STATUS
- **MESSAGE_TEXT** - First-level message text
- **MESSAGE_SECOND_LEVEL_TEXT** - Detailed help text
- **SEVERITY** - Message severity (0-99)
- **FROM_USER** - User profile that sent the message
- **FROM_JOB** - Qualified job name that sent the message
- **MESSAGE_TIMESTAMP** - When the message was sent

### HISTORY_LOG_INFO
- **MESSAGE_ID** - Message identifier
- **MESSAGE_TYPE** - Message type
- **MESSAGE_TEXT** - Message text
- **MESSAGE_SECOND_LEVEL_TEXT** - Detailed help text
- **SEVERITY** - Message severity (0-99)
- **FROM_USER** - Originating user profile
- **FROM_JOB** - Originating job name
- **FROM_PROGRAM** - Program that issued the message
- **MESSAGE_TIMESTAMP** - When the event occurred

### NETSTAT_INFO
- **LOCAL_ADDRESS** - Local IP address
- **LOCAL_PORT** - Local port number
- **REMOTE_ADDRESS** - Remote IP address
- **REMOTE_PORT** - Remote port number
- **CONNECTION_STATE** - TCP connection state (ESTABLISHED, LISTEN, TIME_WAIT, etc.)
- **BYTES_SENT_REMOTELY** - Bytes sent to remote
- **BYTES_RECEIVED_LOCALLY** - Bytes received from remote
- **TCP_STATE** - TCP protocol state
- **CONNECTION_TYPE** - Connection type (TCP, UDP)
- **BOUND_USER** - User profile bound to the connection

### NETSTAT_INTERFACE_INFO
- **INTERNET_ADDRESS** - IP address assigned to the interface
- **NETWORK_ADDRESS** - Network address
- **SUBNET_MASK** - Subnet mask
- **INTERFACE_LINE_TYPE** - Line type (ELAN, etc.)
- **LINE_DESCRIPTION** - Associated line description
- **INTERFACE_STATUS** - ACTIVE or INACTIVE
- **INTERFACE_TYPE** - Interface type
- **CONFIGURED_MTU** - Maximum transmission unit

### NETSTAT_JOB_INFO
- **JOB_NAME** - Qualified job name handling the connection
- **REMOTE_ADDRESS** - Remote IP address
- **REMOTE_PORT** - Remote port
- **LOCAL_PORT** - Local port
- **LOCAL_PORT_NAME** - Service name for the local port
- **CONNECTION_TYPE** - TCP or UDP
- **BYTES_SENT** - Bytes sent by this job
- **BYTES_RECEIVED** - Bytes received by this job
- **CONNECTION_STATE** - Connection state

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| DSPMSG QSYSOPR | `SELECT * FROM QSYS2.MESSAGE_QUEUE_INFO WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'` |
| WRKMSGQ | `SELECT * FROM QSYS2.MESSAGE_QUEUE_INFO WHERE MESSAGE_QUEUE_NAME = 'queuename'` |
| SNDMSG | Not available (read-only); generate CL command for user confirmation |
| DSPLOG | `SELECT * FROM QSYS2.HISTORY_LOG_INFO ORDER BY MESSAGE_TIMESTAMP DESC` |
| NETSTAT *CNN | `SELECT * FROM QSYS2.NETSTAT_INFO` |
| NETSTAT *IFC | `SELECT * FROM QSYS2.NETSTAT_INTERFACE_INFO` |
| NETSTAT *RTE | `SELECT * FROM QSYS2.NETSTAT_ROUTE_INFO` |
| WRKTCPCNN | `SELECT * FROM QSYS2.NETSTAT_INFO` |
| DSPNETA | `SELECT * FROM QSYS2.NETWORK_ATTRIBUTE_INFO` |
| CFGTCP opt 12 | `SELECT * FROM QSYS2.TCPIP_INFO` |
| WRKACTJOB SBS(QHTTPSVR) | `SELECT * FROM QSYS2.HTTP_SERVER_INFO` |
| CHGNTPA display | `SELECT * FROM QSYS2.TIME_PROTOCOL_INFO` |

## Best Practices

1. **Default to QSYSOPR** - When no specific message queue is requested, read QSYSOPR first; it is the operator's primary alert channel
2. **Filter by severity** - Use severity thresholds to focus on actionable messages (severity >= 30 for warnings, >= 40 for errors)
3. **Limit result sets** - Message queues and history logs can be very large; always use FETCH FIRST N ROWS ONLY
4. **Use time ranges** - Filter HISTORY_LOG_INFO by timestamp to narrow results to the relevant window
5. **Correlate across services** - Combine message queue data with NETSTAT_INFO or ACTIVE_JOB_INFO to trace issues end-to-end
6. **Check message types** - Distinguish INQUIRY messages (need reply) from INFORMATIONAL (no action needed)
7. **Monitor connection states** - In NETSTAT_INFO, ESTABLISHED is normal traffic; large numbers of TIME_WAIT or CLOSE_WAIT may indicate problems
8. **Use describe_sql_object** - Before writing custom SQL against QSYS2 views, validate column names and types
9. **Track traffic volume** - Sort NETSTAT_INFO by BYTES_SENT_REMOTELY + BYTES_RECEIVED_LOCALLY to find heaviest connections
10. **Verify time sync** - Check TIME_PROTOCOL_INFO for LAST_KNOWN_DIFFERENCE to detect clock drift issues

## Quick Examples

### Read QSYSOPR messages
```sql
SELECT MESSAGE_ID, MESSAGE_TYPE, SEVERITY, MESSAGE_TEXT, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = 'QSYSOPR'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
```

### Find high-severity history log entries
```sql
SELECT MESSAGE_ID, SEVERITY, MESSAGE_TEXT, FROM_USER, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE SEVERITY >= 40
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 100 ROWS ONLY;
```

### Find busiest network connections
```sql
SELECT LOCAL_ADDRESS, LOCAL_PORT, REMOTE_ADDRESS, REMOTE_PORT,
       BYTES_SENT_REMOTELY, BYTES_RECEIVED_LOCALLY, CONNECTION_STATE
  FROM QSYS2.NETSTAT_INFO
  ORDER BY BYTES_SENT_REMOTELY + BYTES_RECEIVED_LOCALLY DESC
  FETCH FIRST 20 ROWS ONLY;
```

### Check TCP/IP interface status
```sql
SELECT INTERNET_ADDRESS, SUBNET_MASK, LINE_DESCRIPTION, INTERFACE_STATUS
  FROM QSYS2.NETSTAT_INTERFACE_INFO
  ORDER BY INTERFACE_STATUS, INTERNET_ADDRESS;
```

### Map connections to jobs
```sql
SELECT JOB_NAME, REMOTE_ADDRESS, LOCAL_PORT, LOCAL_PORT_NAME,
       BYTES_SENT, BYTES_RECEIVED
  FROM QSYS2.NETSTAT_JOB_INFO
  ORDER BY BYTES_SENT + BYTES_RECEIVED DESC
  FETCH FIRST 20 ROWS ONLY;
```

### Search history log for a message ID
```sql
SELECT MESSAGE_ID, MESSAGE_TEXT, SEVERITY, FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE MESSAGE_ID = 'CPF1124'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 50 ROWS ONLY;
```

### Check HTTP server status
```sql
SELECT SERVER_NAME, SERVER_STATUS, LISTENING_PORT, SERVER_ROOT_DIRECTORY, AUTOSTART
  FROM QSYS2.HTTP_SERVER_INFO
  ORDER BY SERVER_STATUS, SERVER_NAME;
```

### Verify time synchronization
```sql
SELECT TIME_SERVER, PROTOCOL, POLL_INTERVAL, SERVER_STATUS, LAST_KNOWN_DIFFERENCE
  FROM QSYS2.TIME_PROTOCOL_INFO
  ORDER BY TIME_SERVER;
```

## Reference Documentation

- [Communication Tools Reference](./references/communication-tools.md) - Network and TCP/IP tool definitions
- [Message Queue Tools Reference](./references/message-queue-tools.md) - Message queue and history log tool definitions
- [Example SQL Patterns](./references/network-operations.sql) - Working query examples
- [IBM NETSTAT_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-netstat-info-table-function) - Network connection details
- [IBM MESSAGE_QUEUE_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-message-queue-info-view) - Message queue view
- [IBM HISTORY_LOG_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-history-log-info-table-function) - History log table function
