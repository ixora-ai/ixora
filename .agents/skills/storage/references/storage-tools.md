# Storage Management Tools

Tools for querying ASP configuration, disk status, temporary storage, user storage consumption, and NVMe device information on IBM i.

**Source:** `tools/storage.yaml`
**Toolset:** `storage_management`

---

## get_asp_info

Show Auxiliary Storage Pool (ASP) information for the partition including capacity, usage percentage, and storage type. Use this to understand overall disk allocation and ASP health.

**Domain:** storage | **Category:** asp

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `asp_number_filter` | integer | No | 0 | Filter by specific ASP number. Use 0 for all ASPs. |
| `limit` | integer | No | 100 | Maximum number of ASP entries to return. |

### SQL Statement

```sql
SELECT ASP_NUMBER, DEVICE_DESCRIPTION_NAME, ASP_STATE, ASP_TYPE,
       TOTAL_CAPACITY, CURRENT_USAGE_PERCENTAGE,
       STORAGE_TYPE, NUMBER_OF_DISK_UNITS,
       PROTECTED_CAPACITY, UNPROTECTED_CAPACITY,
       OVERFLOW_RECOVERY_RESULT
  FROM QSYS2.ASP_INFO
  WHERE :asp_number_filter = 0 OR ASP_NUMBER = :asp_number_filter
  ORDER BY ASP_NUMBER
  FETCH FIRST :limit ROWS ONLY
```

---

## get_asp_job_info

Show jobs currently active on an Independent ASP (IASP). Useful for determining what workload is running against a specific IASP before vary-off or maintenance.

**Domain:** storage | **Category:** asp

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `iasp_name` | string | No | "" | Name of the Independent ASP to query (e.g., 'IASP33'). Leave empty for all IASPs. |
| `limit` | integer | No | 100 | Maximum number of job entries to return. |

### SQL Statement

```sql
SELECT IASP_NUMBER, IASP_NAME, JOB_NAME, JOB_USER_NAME,
       JOB_NUMBER, JOB_STATUS, JOB_TYPE
  FROM QSYS2.ASP_JOB_INFO
  WHERE :iasp_name = '' OR IASP_NAME = UPPER(:iasp_name)
  ORDER BY IASP_NAME, JOB_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_asp_vary_info

Analyze vary-on and vary-off history for Independent ASPs. Shows operation timing, duration, and results. Useful for tracking IASP availability and diagnosing slow vary operations.

**Domain:** storage | **Category:** asp

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `iasp_name` | string | No | "" | Filter by IASP name. Leave empty for all IASPs. |
| `limit` | integer | No | 100 | Maximum number of vary operation records to return. |

### SQL Statement

```sql
SELECT IASP_NAME, OPERATION_TYPE, OPERATION_NUMBER,
       START_TIMESTAMP, END_TIMESTAMP,
       BIGINT(DURATION) AS DURATION_SECONDS,
       COMPLETION_STATUS, MESSAGE_ID
  FROM QSYS2.ASP_VARY_INFO
  WHERE :iasp_name = '' OR IASP_NAME = UPPER(:iasp_name)
  ORDER BY START_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_disk_status

Query storage device status from the SYSDISKSTAT view. Shows percent used, storage type (SSD vs DISK), capacity, and disk unit details. Good for a quick overview without resetting statistics.

**Domain:** storage | **Category:** disk

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `asp_number_filter` | integer | No | 0 | Filter by ASP number. Use 0 for all ASPs. |
| `limit` | integer | No | 100 | Maximum number of disk units to return. |

### SQL Statement

```sql
SELECT PERCENT_USED,
       CASE WHEN UNIT_TYPE = 1 THEN 'SSD' ELSE 'DISK' END AS STORAGE_TYPE,
       ASP_NUMBER, UNIT_NUMBER, UNIT_TYPE,
       CAPACITY, DISK_USAGE, RESOURCE_NAME
  FROM QSYS2.SYSDISKSTAT
  WHERE :asp_number_filter = 0 OR ASP_NUMBER = :asp_number_filter
  ORDER BY PERCENT_USED DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_disk_status_detailed

Return detailed disk statistics using the SYSDISKSTAT table function. Provides I/O counters and performance metrics. Uses RESET_STATISTICS=>'NO' to avoid clearing counters.

**Domain:** storage | **Category:** disk

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | No | 100 | Maximum number of disk units to return. |

### SQL Statement

```sql
SELECT PERCENT_USED,
       CASE WHEN UNIT_TYPE = 1 THEN 'SSD' ELSE 'DISK' END AS STORAGE_TYPE,
       ASP_NUMBER, UNIT_NUMBER, CAPACITY, DISK_USAGE,
       RESOURCE_NAME, SAMPLE_READS, SAMPLE_WRITES,
       SAMPLE_READ_SIZE, SAMPLE_WRITE_SIZE,
       SAMPLE_READ_RESPONSE_TIME, SAMPLE_WRITE_RESPONSE_TIME
  FROM TABLE(QSYS2.SYSDISKSTAT(RESET_STATISTICS => 'NO'))
  ORDER BY PERCENT_USED DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_temp_storage

Analyze temporary storage usage by active jobs. Shows current and peak bucket sizes per job. Critical for diagnosing runaway temp storage consumption.

**Domain:** storage | **Category:** temp-storage

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `job_name_filter` | string | No | "" | Filter by job name (e.g., 'QZDASOINIT'). Leave empty for all jobs. |
| `limit` | integer | No | 100 | Maximum number of entries to return. |

### SQL Statement

```sql
SELECT JOB_NAME, JOB_USER_NAME, JOB_NUMBER, JOB_STATUS,
       BUCKET_CURRENT_SIZE, BUCKET_PEAK_SIZE
  FROM QSYS2.SYSTMPSTG
  WHERE JOB_STATUS = '*ACTIVE'
    AND (:job_name_filter = '' OR JOB_NAME = UPPER(:job_name_filter))
  ORDER BY BUCKET_CURRENT_SIZE DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_user_storage

Review storage consumption by user profile. Shows storage used per user and ASP. Useful for identifying top consumers and enforcing storage limits.

**Domain:** storage | **Category:** user-storage

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `user_filter` | string | No | "" | Filter by user name. Leave empty for all users. |
| `limit` | integer | No | 100 | Maximum number of user entries to return. |

### SQL Statement

```sql
SELECT AUTHORIZATION_NAME, ASP_NUMBER,
       STORAGE_USED, MAXIMUM_STORAGE_ALLOWED,
       STORAGE_USED_BY_OWNED_OBJECTS
  FROM QSYS2.USER_STORAGE
  WHERE :user_filter = '' OR AUTHORIZATION_NAME = UPPER(:user_filter)
  ORDER BY STORAGE_USED DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_nvme_info

Return information about NVMe storage devices including firmware, capacity, temperature, and health status. Useful for hardware inventory and health monitoring.

**Domain:** storage | **Category:** nvme

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | No | 100 | Maximum number of NVMe devices to return. |

### SQL Statement

```sql
SELECT RESOURCE_NAME, SERIAL_NUMBER, FIRMWARE_LEVEL,
       NAMESPACE_CAPACITY, NAMESPACE_UTILIZATION,
       CONTROLLER_TEMPERATURE, COMPOSITE_TEMPERATURE,
       PERCENTAGE_USED, AVAILABLE_SPARE
  FROM QSYS2.NVME_INFO
  ORDER BY RESOURCE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_locking_policy_info

List NVMe device locking policy status. Shows whether devices support locking, are eligible for a policy, and whether a policy is currently in effect.

**Domain:** storage | **Category:** nvme

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | No | 100 | Maximum number of devices to return. |

### SQL Statement

```sql
SELECT RESOURCE_NAME, LOCKING_SUPPORTED, ELIGIBLE_POLICY, UNDER_POLICY
  FROM QSYS2.LOCKING_POLICY_INFO
  ORDER BY RESOURCE_NAME
  FETCH FIRST :limit ROWS ONLY
```
