# Message Queue & History Log Tools

Curated tool definitions extracted from `tools/message-queue.yaml`. Each tool queries a QSYS2 SQL service for message queue and system history log information.

---

## read_message_queue

**Description:** Read messages from a message queue with message text, severity, sender, and timestamps. Defaults to the system operator message queue (QSYSOPR).

**Domain:** messaging
**Category:** message-queues

### Parameters

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `queue_name` | string | QSYSOPR | No | Message queue name (e.g., 'QSYSOPR', 'QPGMR') |
| `queue_library` | string | *LIBL | No | Library containing the message queue |
| `limit` | integer | 50 | No | Maximum number of messages to return |

### SQL Statement

```sql
SELECT MESSAGE_ID, MESSAGE_TYPE, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT,
       SEVERITY, FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.MESSAGE_QUEUE_INFO
  WHERE MESSAGE_QUEUE_NAME = :queue_name
    AND MESSAGE_QUEUE_LIBRARY = :queue_library
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

### Notes

- **QSYSOPR** is the default system operator message queue; it receives critical system messages
- **QPGMR** is the default programmer message queue
- **QSECOFR** is the security officer's message queue
- The `MESSAGE_QUEUE_LIBRARY` parameter defaults to `*LIBL` (library list search); use `QSYS` for system message queues
- Message types include: INFORMATIONAL, INQUIRY, COMPLETION, DIAGNOSTIC, ESCAPE, REQUEST, STATUS

---

## get_history_log

**Description:** Retrieve system history log (QHST) entries filtered by minimum severity level.

**Domain:** messaging
**Category:** history-log

### Parameters

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `severity_min` | integer | 0 | No | Minimum message severity to include (0-99) |
| `limit` | integer | 100 | No | Maximum number of entries to return |

### SQL Statement

```sql
SELECT MESSAGE_ID, MESSAGE_TYPE, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT,
       SEVERITY, FROM_USER, FROM_JOB, FROM_PROGRAM, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE SEVERITY >= :severity_min
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

### Notes

- The history log (QHST) is a system-wide chronological record of significant events
- Severity levels: 0-29 informational, 30-39 warning, 40-99 error/critical
- Common message IDs: CPC1221 (IPL), CPF1124 (job ended abnormally), CPI0953 (subsystem started)
- HISTORY_LOG_INFO can also accept start and end timestamps for time-range filtering

---

## search_history_log

**Description:** Search the system history log by message ID or message text content.

**Domain:** messaging
**Category:** history-log

### Parameters

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `search_term` | string | - | Yes | Search term to match against message ID or message text |

### SQL Statement

```sql
SELECT MESSAGE_ID, MESSAGE_TYPE, MESSAGE_TEXT, SEVERITY,
       FROM_USER, FROM_JOB, MESSAGE_TIMESTAMP
  FROM QSYS2.HISTORY_LOG_INFO
  WHERE MESSAGE_ID LIKE '%' CONCAT :search_term CONCAT '%'
     OR UPPER(MESSAGE_TEXT) LIKE '%' CONCAT UPPER(:search_term) CONCAT '%'
  ORDER BY MESSAGE_TIMESTAMP DESC
  FETCH FIRST 100 ROWS ONLY
```

### Notes

- Searches both MESSAGE_ID and MESSAGE_TEXT columns (case-insensitive for text)
- Returns up to 100 matching rows sorted by most recent first
- Use specific message IDs (e.g., 'CPF1124') for precise results
- Use text fragments (e.g., 'authority') for broader pattern matching
