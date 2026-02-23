# Spool File Management Tools

Tools for querying spooled files, output queues, and printer configurations on IBM i.

**Source:** `tools/spool.yaml`
**Toolset:** `spool_management`

---

## list_output_queues

List output queues on the IBM i system with status, number of files, and writer information. Use this to find which output queues exist and their current state.

**Domain:** spool | **Category:** output-queues

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library_filter` | string | No | "*ALL" | Library name to filter output queues. Use '*ALL' for all libraries. |
| `limit` | integer | No | 100 | Maximum number of output queues to return. |

### SQL Statement

```sql
SELECT OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME, OUTPUT_QUEUE_STATUS,
       NUMBER_OF_FILES, WRITER_JOB_NAME, WRITER_JOB_STATUS,
       OUTPUT_QUEUE_DESCRIPTION, ORDER_ON_QUEUE
  FROM QSYS2.OUTPUT_QUEUE_INFO
  WHERE :library_filter = '*ALL' OR OUTPUT_QUEUE_LIBRARY_NAME = UPPER(:library_filter)
  ORDER BY NUMBER_OF_FILES DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## list_output_queue_entries

List spooled file entries in a specific output queue with detailed information including job name, status, pages, and size. Requires the output queue library and name.

**Domain:** spool | **Category:** output-queue-entries

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `output_queue_library` | string | Yes | - | Library containing the output queue (e.g., 'QUSRSYS', 'QGPL'). |
| `output_queue_name` | string | Yes | - | Name of the output queue to list entries from. |
| `limit` | integer | No | 100 | Maximum number of entries to return. |

### SQL Statement

```sql
SELECT SPOOLED_FILE_NAME, JOB_NAME, FILE_STATUS, TOTAL_PAGES,
       SIZE, USER_NAME, CREATE_TIMESTAMP, OUTPUT_QUEUE_NAME
  FROM TABLE(QSYS2.OUTPUT_QUEUE_ENTRIES(
    OUTPUT_QUEUE_LIBRARY_NAME => UPPER(:output_queue_library),
    OUTPUT_QUEUE_NAME => UPPER(:output_queue_name),
    RESET_STATISTICS => '*NO'))
  ORDER BY CREATE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## list_output_queue_entries_basic

List all spooled file entries system-wide from the basic output queue view. Lighter weight than the detailed TABLE FUNCTION variant. Good for broad searches across all output queues.

**Domain:** spool | **Category:** output-queue-entries

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `status_filter` | string | No | "" | Filter by spool file status (e.g., 'READY', 'HELD', 'SAVED'). Leave empty for all statuses. |
| `user_filter` | string | No | "" | Filter by user name. Leave empty for all users. |
| `limit` | integer | No | 100 | Maximum number of entries to return. |

### SQL Statement

```sql
SELECT SPOOLED_FILE_NAME, JOB_NAME, STATUS, TOTAL_PAGES, SIZE,
       USER_NAME, CREATE_TIMESTAMP, OUTPUT_QUEUE_LIBRARY_NAME,
       OUTPUT_QUEUE_NAME
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  WHERE (:status_filter = '' OR STATUS = UPPER(:status_filter))
    AND (:user_filter = '' OR USER_NAME = UPPER(:user_filter))
  ORDER BY CREATE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_spooled_file_info

Get detailed information about spooled files for a specific job, including file attributes, page count, copies, and output queue placement. Use this for deep inspection of individual job spool output.

**Domain:** spool | **Category:** spooled-files

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `job_name` | string | Yes | - | Qualified job name in format 'NUMBER/USER/NAME' (e.g., '012345/QUSER/MYJOB'). |
| `limit` | integer | No | 50 | Maximum number of spooled files to return. |

### SQL Statement

```sql
SELECT SPOOLED_FILE_NAME, FILE_NUMBER, FILE_STATUS, TOTAL_PAGES,
       NUMBER_OF_COPIES, OUTPUT_QUEUE_LIBRARY_NAME, OUTPUT_QUEUE_NAME,
       CREATE_TIMESTAMP, SIZE, USER_DATA, FORM_TYPE, PRINTER_FILE_NAME
  FROM TABLE(QSYS2.SPOOLED_FILE_INFO(JOB_NAME => :job_name))
  ORDER BY FILE_NUMBER
  FETCH FIRST :limit ROWS ONLY
```

---

## read_spooled_file_data

Read the actual content (data lines) of a spooled file. Returns the text data line by line. Useful for previewing report output or extracting data from spool files.

**Domain:** spool | **Category:** spooled-files

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `job_name` | string | Yes | - | Qualified job name in format 'NUMBER/USER/NAME' (e.g., '012345/QUSER/MYJOB'). |
| `spooled_file_name` | string | Yes | - | Name of the spooled file to read. |
| `spooled_file_number` | integer | No | -1 | Spooled file number within the job. Use -1 for the latest. |
| `limit` | integer | No | 200 | Maximum number of lines to return. |

### SQL Statement

```sql
SELECT ORDINAL_POSITION, SPOOLED_DATA
  FROM TABLE(SYSTOOLS.SPOOLED_FILE_DATA(
    JOB_NAME => :job_name,
    SPOOLED_FILE_NAME => :spooled_file_name,
    SPOOLED_FILE_NUMBER => :spooled_file_number))
  ORDER BY ORDINAL_POSITION
  FETCH FIRST :limit ROWS ONLY
```

---

## top_spool_consumers

Identify the top spool storage consumers by user. Shows total files, total pages, and total size per user across all output queues. Useful for storage analysis and cleanup planning.

**Domain:** spool | **Category:** analysis

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | No | 20 | Number of top consumers to return. |

### SQL Statement

```sql
SELECT USER_NAME, COUNT(*) AS TOTAL_FILES,
       SUM(TOTAL_PAGES) AS TOTAL_PAGES,
       SUM(SIZE) AS TOTAL_SIZE_BYTES
  FROM QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC
  GROUP BY USER_NAME
  ORDER BY TOTAL_SIZE_BYTES DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_printer_file_info

List printer file definitions on the system showing configuration like output queue, page size, and print attributes. Use this to understand how print output is configured.

**Domain:** spool | **Category:** printer-files

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library_filter` | string | No | "*ALL" | Library name to filter printer files. Use '*ALL' for all libraries. |
| `limit` | integer | No | 100 | Maximum number of printer files to return. |

### SQL Statement

```sql
SELECT SYSTEM_TABLE_SCHEMA AS LIBRARY, SYSTEM_TABLE_NAME AS PRINTER_FILE,
       TABLE_TEXT AS DESCRIPTION, IASP_NUMBER
  FROM QSYS2.SYSTABLES
  WHERE FILE_TYPE = 'P'
    AND (:library_filter = '*ALL' OR SYSTEM_TABLE_SCHEMA = UPPER(:library_filter))
  ORDER BY SYSTEM_TABLE_SCHEMA, SYSTEM_TABLE_NAME
  FETCH FIRST :limit ROWS ONLY
```
