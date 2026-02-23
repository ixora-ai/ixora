---
name: system-config
description: "IBM i system configuration, system values management, subsystem configuration, PTF analysis, software inventory, TCP/IP setup, and system administration using SQL services via ibmi-mcp-server"
---

# IBM i System Configuration, Administration & PTF Management

Query, monitor, and manage IBM i system configuration using SQL services across `QSYS2`, `SYSTOOLS`, and `SYSIBMADM` schemas. Covers hardware resources, software products, licensing, PTF currency, system values, subsystem configuration, network interfaces, and SQL service discovery.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.


## Service Selection Guide

### System Configuration Services
**Purpose:** Hardware inventory, software products, licensing, configuration status, and Java environments

**Use for:**
- Hardware resource inventory and status (processors, disks, communication adapters)
- Software product listing and error detection
- License compliance auditing and capacity planning
- Configuration object status (controllers, devices, lines)
- JVM monitoring and memory analysis
- Service Tools Server connectivity

### PTF Management Services
**Purpose:** PTF group currency assessment, critical update identification, and maintenance planning

**Use for:**
- PTF group currency status (current, update available, not available)
- Critical update identification with severity ranking
- Installed PTF group inventory and levels
- PTF maintenance planning and prioritization
- Replacing: DSPPTF, WRKPTFGRP

### System Administration / SQL Services Discovery
**Purpose:** Discover and explore available SQL services across QSYS2, SYSTOOLS, and SYSIBMADM

**Use for:**
- Browsing services by category (Configuration, Product, PTF, Security, Work Management, etc.)
- Searching for services by name or keyword
- Retrieving example SQL for any service
- Understanding service schemas, types, and release requirements
- Replacing: GO CMDPTF, DSPSFWRSC, WRKSYSVAL, WRKSBSD

## Key Capabilities

### Hardware & Configuration
- **Hardware Inventory** - List all hardware resources: processors, disks, tapes, communication adapters, crypto devices
- **Resource Detail** - Drill into specific resource categories with bus/board/card position info
- **Configuration Status** - Monitor controllers, devices, and lines for varied-off or failed states
- **Service Tools Server** - Verify STS IP addresses, network speed, duplex, and VLAN config

### Software & Licensing
- **Software Products** - List installed products, release levels, load states, and error status
- **Product Health Check** - Detect missing options, incompatible releases, broken dependencies
- **License Compliance** - Review usage limits, peak usage, compliance type, and expiration dates
- **Software Inventory** - Track product IDs, features, and release dates

### PTF Management
- **Currency Assessment** - Check all PTF groups against IBM-published levels
- **Critical Updates** - Identify groups significantly behind with severity ranking
- **Group Details** - Examine specific PTF groups with installed levels and status
- **Status Summary** - High-level counts of current, outdated, and unavailable groups
- **Maintenance Planning** - Prioritize updates based on levels behind and group type

### Java Environments
- **JVM Overview** - List all active JVMs with memory, GC, and thread info
- **JVM Detail** - Deep analysis including malloc, internal, JIT, and shared class memory

### SQL Service Discovery
- **Category Browsing** - Explore services by functional category
- **Schema Browsing** - List services in QSYS2, SYSTOOLS, SYSIBMADM
- **Name Search** - Find services matching a keyword
- **Example Retrieval** - Get working SQL examples for any service

## Common Use Cases

### 1. System Health Check
Get a broad overview of hardware, software, and PTF status for overall system health assessment

### 2. Hardware Inventory
- List all hardware resources and operational status
- Drill into specific categories (PROCESSOR, DISK, COMMUNICATION)
- Identify failed or varied-off hardware

### 3. Software Audit
- List all installed software products and their release levels
- Detect products in error state or with broken dependencies
- Identify unsupported or incompatible releases

### 4. License Compliance
- Review license usage against limits
- Track peak usage and violation logging
- Check expiration dates and grace periods

### 5. PTF Currency Assessment
- Summarize overall PTF group currency
- Identify groups with updates available
- Find critical updates significantly behind IBM levels

### 6. PTF Maintenance Planning
- Prioritize PTF groups by levels behind
- Distinguish security, HIPER, and routine updates
- Plan maintenance windows based on criticality

### 7. Configuration Troubleshooting
- Find varied-off or failed controllers, devices, lines
- Verify Service Tools Server connectivity
- Check configuration object timestamps

### 8. Java Environment Monitoring
- List active JVMs with memory consumption
- Identify JVMs with excessive GC time
- Analyze heap utilization and thread counts

### 9. SQL Service Discovery
- Find available SQL services for a specific domain
- Get example SQL for unfamiliar services
- Discover new services added in recent IBM i releases

### 10. System Value Review
- Query system values for security, performance, and configuration settings
- Compare current values against recommended baselines
- Track system value changes

### 11. Network Configuration Review
- Review TCP/IP interface configuration
- Check network route and DNS settings
- Verify Service Tools Server network setup

## Key SQL Services

### System Configuration
- `QSYS2.HARDWARE_RESOURCE_INFO` - Hardware resource inventory (view and UDTF)
- `SYSTOOLS.CONFIGURATION_STATUS` - Configuration object status
- `QSYS2.SERVICE_TOOLS_SERVER_INFO` - STS network configuration
- `QSYS2.LICENSE_INFO` - Software license information
- `QSYS2.SOFTWARE_PRODUCT_INFO` - Installed software products
- `SYSTOOLS.CHECK_PRODUCT_OPTIONS()` - Software product health check
- `QSYS2.JVM_INFO` - Java Virtual Machine information (view and UDTF)
- `QSYS2.SYSTEM_VALUE_INFO` - System values (WRKSYSVAL replacement)
- `QSYS2.SUBSYSTEM_INFO` - Subsystem descriptions and attributes
- `QSYS2.SUBSYSTEM_JOB_QUEUE_INFO` - Job queues assigned to subsystems
- `QSYS2.ROUTING_ENTRY_INFO` - Subsystem routing entries
- `QSYS2.TCPIP_INFO` - TCP/IP stack configuration

### PTF Management
- `SYSTOOLS.GROUP_PTF_CURRENCY` - PTF group currency vs IBM levels
- `QSYS2.GROUP_PTF_INFO` - Installed PTF group details
- `SYSIBMADM.ENV_SYS_INFO` - System release for PTF filtering

### SQL Service Discovery
- `QSYS2.SERVICES_INFO` - Master catalog of all SQL services

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| WRKSYSVAL | QSYS2.SYSTEM_VALUE_INFO |
| DSPSYSVAL | QSYS2.SYSTEM_VALUE_INFO + WHERE |
| WRKSBSD | QSYS2.SUBSYSTEM_INFO |
| DSPSBSD | QSYS2.SUBSYSTEM_INFO + detail views |
| DSPPTF | QSYS2.GROUP_PTF_INFO |
| WRKPTFGRP | SYSTOOLS.GROUP_PTF_CURRENCY |
| DSPSFWRSC | QSYS2.SOFTWARE_PRODUCT_INFO |
| DSPHDWRSC | QSYS2.HARDWARE_RESOURCE_INFO |
| DSPLICKEY | QSYS2.LICENSE_INFO |
| WRKCFGSTS | SYSTOOLS.CONFIGURATION_STATUS |
| DSPNETA | QSYS2.TCPIP_INFO |
| NETSTAT | QSYS2.NETSTAT_INFO |
| WRKJVMJOB | QSYS2.JVM_INFO |

## Best Practices

1. **Use curated tools first** - Prefer pre-built tools (get_hardware_resources, check_ptf_currency, etc.) over raw SQL
2. **Filter early** - Use UDTF parameters and WHERE clauses to limit result sets on large systems
3. **Check PTF currency regularly** - Use summarize_ptf_status for quick assessments before detailed analysis
4. **Distinguish PTF severity** - HIPER and Security PTF groups are higher priority than cumulative or technology refreshes
5. **Use SYSTOOLS.CHECK_PRODUCT_OPTIONS()** - Run periodically to detect software installation problems before they cause issues
6. **Validate before writing** - For any write operations (SET_JVM, license changes), present SQL to user for confirmation first
7. **Combine hardware and config views** - Cross-reference HARDWARE_RESOURCE_INFO with CONFIGURATION_STATUS for complete device health
8. **Track levels behind** - PTF groups more than 2-3 levels behind typically indicate deferred maintenance
9. **Use service discovery** - When curated tools don't cover the need, search QSYS2.SERVICES_INFO for additional services
10. **Limit results** - Always use FETCH FIRST N ROWS ONLY on views that can return large result sets

## Quick Examples

### Check overall PTF currency status
```sql
WITH iLevel(iVersion, iRelease) AS (
  SELECT OS_VERSION, OS_RELEASE FROM SYSIBMADM.ENV_SYS_INFO
)
SELECT P.PTF_GROUP_CURRENCY, P.PTF_GROUP_ID, P.PTF_GROUP_TITLE,
       P.PTF_GROUP_LEVEL_INSTALLED, P.PTF_GROUP_LEVEL_AVAILABLE,
       (P.PTF_GROUP_LEVEL_AVAILABLE - P.PTF_GROUP_LEVEL_INSTALLED) AS LEVELS_BEHIND
  FROM iLevel, SYSTOOLS.GROUP_PTF_CURRENCY P
  WHERE PTF_GROUP_RELEASE = 'R' CONCAT iVersion CONCAT iRelease CONCAT '0'
  ORDER BY LEVELS_BEHIND DESC;
```

### List all hardware resources
```sql
SELECT RESOURCE_NAME, RESOURCE_CATEGORY, STATUS, DEVICE_TYPE,
       DEVICE_MODEL, SERIAL_NUMBER, TEXT_DESCRIPTION
  FROM QSYS2.HARDWARE_RESOURCE_INFO
  ORDER BY RESOURCE_CATEGORY, RESOURCE_NAME;
```

### Find software products in error state
```sql
SELECT PRODUCT_ID, PRODUCT_OPTION, RELEASE_LEVEL,
       SYMBOLIC_LOAD_STATE, LOAD_ERROR, TEXT_DESCRIPTION
  FROM QSYS2.SOFTWARE_PRODUCT_INFO
  WHERE LOAD_ERROR = 'YES'
  ORDER BY PRODUCT_ID;
```

### Review system values
```sql
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SYSTEM_VALUE_NAME_DESCRIPTION
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE SYSTEM_VALUE_NAME LIKE 'QSEC%'
  ORDER BY SYSTEM_VALUE_NAME;
```

### List active subsystems
```sql
SELECT SUBSYSTEM_DESCRIPTION, SUBSYSTEM_DESCRIPTION_LIBRARY,
       CURRENT_ACTIVE_JOBS, MAXIMUM_ACTIVE_JOBS, STATUS
  FROM QSYS2.SUBSYSTEM_INFO
  WHERE STATUS = 'ACTIVE'
  ORDER BY CURRENT_ACTIVE_JOBS DESC;
```

### Check license compliance
```sql
SELECT PRODUCT_ID, PRODUCT_TEXT, USAGE_LIMIT, USAGE_COUNT,
       PEAK_USAGE, COMPLIANCE_TYPE, LICENSE_EXPIRATION
  FROM QSYS2.LICENSE_INFO
  WHERE INSTALLED = 'YES'
  ORDER BY PRODUCT_ID;
```

### Find active JVMs consuming the most memory
```sql
SELECT JOB_NAME, JOB_USER, CURRENT_HEAP_SIZE, MAX_HEAP_SIZE,
       IN_USE_HEAP_SIZE, TOTAL_GC_TIME, JAVA_THREAD_COUNT
  FROM QSYS2.JVM_INFO
  ORDER BY CURRENT_HEAP_SIZE DESC
  FETCH FIRST 10 ROWS ONLY;
```

### Discover SQL services by category
```sql
SELECT SERVICE_SCHEMA_NAME, SERVICE_NAME, SQL_OBJECT_TYPE,
       EARLIEST_POSSIBLE_RELEASE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'CONFIGURATION'
  ORDER BY SERVICE_SCHEMA_NAME, SERVICE_NAME;
```

## Reference Documentation

- [System Configuration Tools](./references/system-config-tools.md) - Hardware, software, licensing, and JVM tools
- [PTF Management Tools](./references/ptf-tools.md) - PTF currency, group details, and critical updates
- [System Administration Tools](./references/sysadmin-tools.md) - SQL service discovery and exploration
- [Example SQL Patterns](./references/system-configuration.sql) - Working query examples
- [IBM Software Product Info](https://www.ibm.com/support/pages/node/1128579) - Enhancement history
- [IBM Group PTF Currency](https://www.ibm.com/support/pages/node/6486853) - PTF group currency service
