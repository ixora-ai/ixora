# IFS Operations & Object Management Tools

Tools for browsing, inspecting, and searching the IBM i Integrated File System (IFS), and for listing, inspecting, and analyzing IBM i objects, libraries, authorities, and locks.

---

# IFS Operations

**Source:** `tools/ifs-operations.yaml`
**Toolset:** `ifs_operations`

---

## list_ifs_directory

List contents of an IFS directory including file type, size, owner, and timestamps. Does not recurse into subdirectories.

**Domain:** ifs | **Category:** directory-listing

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `path` | string | Yes | - | IFS directory path to list (e.g., '/', '/home', '/QSYS.LIB') |
| `limit` | integer | No | 100 | Maximum number of entries to return |

### SQL Statement

```sql
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE,
       OBJECT_OWNER, CREATE_TIMESTAMP, LAST_USED_TIMESTAMP,
       DATA_SIZE AS SIZE_BYTES
FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
  START_PATH_NAME => :path,
  SUBTREE_DIRECTORIES => 'NO'
))
ORDER BY OBJECT_TYPE, PATH_NAME
FETCH FIRST :limit ROWS ONLY
```

---

## get_ifs_object_info

Get detailed information about a specific IFS object including size, ownership, timestamps, CCSID, and authorization list.

**Domain:** ifs | **Category:** file-metadata

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `path` | string | Yes | - | Full IFS path to the object (e.g., '/home/myuser/myfile.txt') |

### SQL Statement

```sql
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       CREATE_TIMESTAMP, LAST_USED_TIMESTAMP, LAST_CHANGE_TIMESTAMP,
       STORAGE_OPTION, CCSID, AUTHORIZATION_LIST
FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
  START_PATH_NAME => :path,
  SUBTREE_DIRECTORIES => 'NO'
))
WHERE PATH_NAME = :path
```

---

## search_ifs_by_name

Search for files in the IFS matching a name pattern, recursing into subdirectories.

**Domain:** ifs | **Category:** file-search

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `path` | string | Yes | - | Starting IFS path to search from (e.g., '/home', '/tmp') |
| `name_pattern` | string | Yes | - | Name pattern to search for using SQL LIKE syntax (e.g., '.log', 'config') |

### SQL Statement

```sql
SELECT PATH_NAME, OBJECT_TYPE, DATA_SIZE, OBJECT_OWNER,
       LAST_USED_TIMESTAMP
FROM TABLE(QSYS2.IFS_OBJECT_STATISTICS(
  START_PATH_NAME => :path,
  SUBTREE_DIRECTORIES => 'YES'
))
WHERE PATH_NAME LIKE '%' CONCAT :name_pattern CONCAT '%'
FETCH FIRST 100 ROWS ONLY
```

---

# Object Management

**Source:** `tools/object-management.yaml`
**Toolset:** `object_management`

---

## list_objects_in_library

List objects in a library with type, owner, creation date, size, and description. Optionally filter by object type.

**Domain:** object | **Category:** library-contents

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library` | string | Yes | - | Library name to list objects from (e.g., 'QGPL', 'MYLIB') |
| `object_type` | string | No | "" | Object type filter (e.g., '*FILE', '*PGM', '*SRVPGM'). Leave empty for all types. |
| `limit` | integer | No | 100 | Maximum number of objects to return |

### SQL Statement

```sql
SELECT OBJNAME, OBJTYPE, OBJOWNER, OBJDEFINER, OBJCREATED,
       LAST_USED_TIMESTAMP, OBJSIZE, OBJTEXT
FROM TABLE(QSYS2.OBJECT_STATISTICS(:library,
  CASE WHEN :object_type = '' THEN '*ALL' ELSE :object_type END))
ORDER BY OBJNAME
FETCH FIRST :limit ROWS ONLY
```

---

## get_object_authority

Get detailed authority information for a specific object including data and object-level permissions.

**Domain:** object | **Category:** authority

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library` | string | Yes | - | Library containing the object |
| `object` | string | Yes | - | Object name |
| `object_type` | string | No | "*FILE" | Object type (e.g., '*FILE', '*PGM') |

### SQL Statement

```sql
SELECT SYSTEM_OBJECT_NAME, OBJECT_TYPE, AUTHORIZATION_NAME,
       OBJECT_AUTHORITY, DATA_AUTHORITY, OBJECT_OPERATIONAL,
       OBJECT_MANAGEMENT, OBJECT_EXISTENCE, OBJECT_ALTER, OBJECT_REFERENCE,
       DATA_READ, DATA_ADD, DATA_UPDATE, DATA_DELETE, DATA_EXECUTE
FROM QSYS2.OBJECT_PRIVILEGES
WHERE SYSTEM_OBJECT_SCHEMA = :library
  AND SYSTEM_OBJECT_NAME = :object
  AND OBJECT_TYPE = :object_type
```

---

## get_object_locks

Show current locks on an object including lock state, type, and the job holding each lock.

**Domain:** object | **Category:** locks

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `library` | string | Yes | - | Library containing the object |
| `object` | string | Yes | - | Object name |
| `object_type` | string | No | "*FILE" | Object type (e.g., '*FILE', '*PGM') |

### SQL Statement

```sql
SELECT SYSTEM_OBJECT_NAME, OBJECT_TYPE, LOCK_STATE, LOCK_STATUS,
       LOCK_TYPE, JOB_NAME, LOCK_SCOPE, THREAD_ID
FROM QSYS2.OBJECT_LOCK_INFO
WHERE SYSTEM_OBJECT_SCHEMA = :library
  AND SYSTEM_OBJECT_NAME = :object
  AND OBJECT_TYPE = :object_type
```

---

## list_libraries

List libraries on the system with owner, creation date, and description. Optionally filter by name pattern.

**Domain:** object | **Category:** library-inventory

### Parameters

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `filter` | string | No | "" | Filter library names with a LIKE pattern (e.g., 'MY%', 'Q%'). Leave empty for all libraries. |

### SQL Statement

```sql
SELECT OBJNAME AS LIBRARY_NAME, OBJOWNER, OBJCREATED, OBJTEXT,
       OBJSIZE, LAST_USED_TIMESTAMP
FROM TABLE(QSYS2.OBJECT_STATISTICS('QSYS', '*LIB'))
WHERE OBJNAME LIKE CASE WHEN :filter = '' THEN '%' ELSE :filter END
ORDER BY OBJNAME
FETCH FIRST 200 ROWS ONLY
```
