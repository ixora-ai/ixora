# System Configuration Tools

Tools extracted from `tools/system-config.yaml`. These are curated, read-only tools for querying IBM i hardware resources, configuration status, software products, licensing, and Java environments.

## get_hardware_resources

**Description:** List hardware resources on the IBM i system including processors, storage, communication adapters, and other devices. Shows resource name, status, device type/model, and location information. Use this for a broad overview of system hardware.

**Domain:** system-config | **Category:** hardware

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `status_filter` | string | No | `""` | Filter by resource status (e.g., `OPERATIONAL`, `FAILED`, `VARIED OFF`). Leave empty for all statuses. |
| `limit` | integer | No | `100` | Maximum number of resources to return. |

### SQL Statement

```sql
SELECT RESOURCE_NAME, RESOURCE_CATEGORY, STATUS, EXTENDED_STATUS,
       DEVICE_TYPE, DEVICE_MODEL, SERIAL_NUMBER,
       TEXT_DESCRIPTION, LOCATION_CODE
  FROM QSYS2.HARDWARE_RESOURCE_INFO
  WHERE (:status_filter = '' OR STATUS = UPPER(:status_filter))
  ORDER BY RESOURCE_CATEGORY, RESOURCE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_hardware_resource_detail

**Description:** Get detailed hardware resource information for a specific resource category (e.g., `PROCESSOR`, `TAPE`, `DISK`, `COMMUNICATION`). Uses the TABLE FUNCTION variant for deeper detail including serial numbers, bus/board/card positions.

**Domain:** system-config | **Category:** hardware

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `resource_category` | string | Yes | — | Resource category to query (e.g., `PROCESSOR`, `TAPE`, `DISK`, `COMMUNICATION`, `CRYPTO`, `OPTICAL`). |
| `detailed_info` | string | No | `YES` | Whether to include detailed information. `YES` or `NO`. |
| `limit` | integer | No | `50` | Maximum number of resources to return. |

### SQL Statement

```sql
SELECT RESOURCE_NAME, RESOURCE_CATEGORY, STATUS, EXTENDED_STATUS,
       DEVICE_TYPE, DEVICE_MODEL, SERIAL_NUMBER, PART_NUMBER,
       TEXT_DESCRIPTION, LOCATION_CODE,
       BUS_NUMBER, BOARD_NUMBER, CARD_NUMBER, CARD_POSITION
  FROM TABLE(QSYS2.HARDWARE_RESOURCE_INFO(
    RESOURCE_CATEGORY => UPPER(:resource_category),
    DETAILED_INFO => UPPER(:detailed_info)))
  ORDER BY RESOURCE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_configuration_status

**Description:** List the status of configuration objects (controllers, devices, lines) on the system. Shows object name, type, attribute, current status, and description. Useful for identifying varied-off or failed devices.

**Domain:** system-config | **Category:** configuration

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `object_type_filter` | string | No | `""` | Filter by object type (e.g., `*CTLD` for controllers, `*DEV` for devices, `*LIN` for lines). Leave empty for all types. |
| `limit` | integer | No | `100` | Maximum number of objects to return. |

### SQL Statement

```sql
SELECT OBJECT_NAME, OBJECT_TYPE, OBJECT_ATTRIBUTE,
       STATUS, STATUS_DESCRIPTION, TEXT_DESCRIPTION,
       CREATE_TIMESTAMP, LAST_USED_TIMESTAMP
  FROM SYSTOOLS.CONFIGURATION_STATUS
  WHERE (:object_type_filter = '' OR OBJECT_TYPE = UPPER(:object_type_filter))
  ORDER BY OBJECT_TYPE, OBJECT_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_service_tools_server

**Description:** Show information about the Service Tools Server (STS) configuration including IP addresses, network speed, duplex settings, and VLAN configuration. Useful for verifying service tools connectivity.

**Domain:** system-config | **Category:** service-tools

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | No | `20` | Maximum number of rows to return. |

### SQL Statement

```sql
SELECT SERVER_ENABLED, SERVER_START_ON_IPL, RESOURCE_NAME,
       SERVER_NAME, TYPE, SERIAL_NUMBER,
       IP_VERSION, IPV4_ADDRESS, GATEWAY_ADDRESS, SUBNET_MASK,
       IPV6_ADDRESS, VIRTUAL_LAN_ID, DUPLEX, NETWORK_SPEED
  FROM QSYS2.SERVICE_TOOLS_SERVER_INFO
  ORDER BY RESOURCE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_license_info

**Description:** Review software license information including product IDs, usage limits, peak usage, compliance type, and expiration dates. Useful for license compliance auditing and capacity planning.

**Domain:** system-config | **Category:** licensing

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `installed_only` | string | No | `YES` | Filter to only installed products. `YES` for installed only, `""` for all. |
| `limit` | integer | No | `100` | Maximum number of licenses to return. |

### SQL Statement

```sql
SELECT PRODUCT_ID, LICENSE_TERM, RELEASE_LEVEL, FEATURE_ID,
       INSTALLED, PRODUCT_TEXT, USAGE_LIMIT, USAGE_TYPE,
       USAGE_COUNT, PEAK_USAGE, LAST_PEAK,
       COMPLIANCE_TYPE, LOG_VIOLATION,
       LICENSE_EXPIRATION, GRACE_PERIOD, GRACE_END
  FROM QSYS2.LICENSE_INFO
  WHERE (:installed_only = '' OR INSTALLED = :installed_only)
  ORDER BY PRODUCT_ID, FEATURE_ID
  FETCH FIRST :limit ROWS ONLY
```

---

## get_software_products

**Description:** List installed software products and their status including release level, load state, errors, and compatibility. Useful for identifying products in error state or unsupported releases.

**Domain:** system-config | **Category:** software

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `installed_only` | string | No | `YES` | Filter to only installed products. `YES` for installed only, `""` for all. |
| `error_only` | string | No | `""` | Filter to only products with load errors. `YES` for errors only, `""` for all. |
| `limit` | integer | No | `100` | Maximum number of products to return. |

### SQL Statement

```sql
SELECT PRODUCT_ID, PRODUCT_OPTION, LOAD_ID, LOAD_TYPE,
       RELEASE_LEVEL, INSTALLED, SYMBOLIC_LOAD_STATE,
       LOAD_ERROR, SUPPORTED, COMPATIBLE,
       TEXT_DESCRIPTION, RELEASE_DATE
  FROM QSYS2.SOFTWARE_PRODUCT_INFO
  WHERE (:installed_only = '' OR INSTALLED = :installed_only)
    AND (:error_only = '' OR LOAD_ERROR = :error_only)
  ORDER BY PRODUCT_ID, PRODUCT_OPTION
  FETCH FIRST :limit ROWS ONLY
```

---

## check_product_options

**Description:** Check all installed software products for potential problems such as missing options, incompatible releases, or broken dependencies. Returns any issues found across the entire product catalog.

**Domain:** system-config | **Category:** software

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | No | `100` | Maximum number of issues to return. |

### SQL Statement

```sql
SELECT *
  FROM TABLE(SYSTOOLS.CHECK_PRODUCT_OPTIONS())
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

---

## get_jvm_info

**Description:** List all Java Virtual Machines (JVMs) running on the system with memory, garbage collection, and thread information. Use this for a quick overview of all active JVMs.

**Domain:** system-config | **Category:** java

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | No | `50` | Maximum number of JVMs to return. |

### SQL Statement

```sql
SELECT JOB_NAME, JOB_NAME_SHORT, JOB_USER, START_TIME,
       JAVA_THREAD_COUNT, TOTAL_GC_TIME, GC_CYCLE_NUMBER,
       JAVA_HOME, INITIAL_HEAP_SIZE, CURRENT_HEAP_SIZE,
       IN_USE_HEAP_SIZE, MAX_HEAP_SIZE, BIT_MODE
  FROM QSYS2.JVM_INFO
  ORDER BY TOTAL_GC_TIME DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_jvm_detail

**Description:** Get detailed JVM information using the TABLE FUNCTION variant, which allows specifying a wait time for collecting data from each JVM. Includes additional memory breakdown (malloc, internal, JIT, shared class).

**Domain:** system-config | **Category:** java

### Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `wait_time` | integer | No | `10` | Maximum seconds to wait for each JVM's data to be returned. |
| `limit` | integer | No | `50` | Maximum number of JVMs to return. |

### SQL Statement

```sql
SELECT JOB_NAME, JOB_NAME_SHORT, JOB_USER, START_TIME,
       JAVA_THREAD_COUNT, TOTAL_GC_TIME, GC_CYCLE_NUMBER, GC_POLICY_NAME,
       JAVA_HOME, USER_DIRECTORY,
       INITIAL_HEAP_SIZE, CURRENT_HEAP_SIZE, IN_USE_HEAP_SIZE, MAX_HEAP_SIZE,
       MALLOC_MEMORY_SIZE, INTERNAL_MEMORY_SIZE, JIT_MEMORY_SIZE,
       SHARED_CLASS_SIZE, BIT_MODE
  FROM TABLE(QSYS2.JVM_INFO(WAIT_TIME => :wait_time))
  ORDER BY TOTAL_GC_TIME DESC
  FETCH FIRST :limit ROWS ONLY
```
