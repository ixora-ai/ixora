# Backup & Recovery Tools

Tools for querying save files, save file contents, media library devices, and tape cartridge inventory on IBM i systems.

All tools are **read-only** and connect to the IBM i system via the `ibmi-mcp-server`.

---

## get_save_file_info

**Description:** List save files with details including save timestamp, objects saved, library saved from, and save file size. Use this to audit backup history, find save files for a specific library, or verify backup completeness.

**Domain:** backup | **Category:** save-files

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `library_filter` | string | `""` | Filter by save file library (e.g., `'BACKUP'`). Leave empty for all libraries. |
| `source_library_filter` | string | `""` | Filter by the library that was saved (e.g., `'APPLIB'`). Leave empty for all source libraries. |
| `limit` | integer | `100` | Maximum number of save file records to return. |

### SQL Statement

```sql
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, SAVE_TIMESTAMP,
       OBJECTS_SAVED, LIBRARY_NAME, SAVE_COMMAND,
       TARGET_RELEASE, SAVE_ACTIVE_OPTION
  FROM QSYS2.SAVE_FILE_INFO
  WHERE (:library_filter = '' OR SAVE_FILE_LIBRARY = UPPER(:library_filter))
    AND (:source_library_filter = '' OR LIBRARY_NAME = UPPER(:source_library_filter))
  ORDER BY SAVE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_save_file_objects_view

**Description:** List objects contained in save files across the system. This VIEW variant scans all save files -- useful for broad searches like finding where a specific object was saved. Can be long-running on systems with many save files.

**Domain:** backup | **Category:** save-file-objects

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `object_name_filter` | string | `""` | Filter by object name (supports pattern like `'CUST%'`). Leave empty for all objects. |
| `library_filter` | string | `""` | Filter by save file library. Leave empty for all libraries. |
| `limit` | integer | `100` | Maximum number of object records to return. |

### SQL Statement

```sql
SELECT SAVE_FILE_LIBRARY, SAVE_FILE, LIBRARY_NAME,
       OBJECT_NAME, OBJECT_TYPE, SAVE_TIMESTAMP,
       OBJECT_SIZE, OBJECT_OWNER
  FROM QSYS2.SAVE_FILE_OBJECTS
  WHERE (:object_name_filter = '' OR OBJECT_NAME LIKE UPPER(:object_name_filter))
    AND (:library_filter = '' OR SAVE_FILE_LIBRARY = UPPER(:library_filter))
  ORDER BY SAVE_TIMESTAMP DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_save_file_objects_detail

**Description:** List objects in a specific save file using the TABLE FUNCTION variant. Faster and more targeted than the VIEW -- requires specifying the save file name and library. Supports filtering by object type and includes detailed info.

**Domain:** backup | **Category:** save-file-objects

### Parameters

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `save_file` | string | -- | **Yes** | Name of the save file to inspect (e.g., `'SAVF1'`). |
| `save_file_library` | string | -- | **Yes** | Library containing the save file (e.g., `'MYLIB'`). |
| `object_type_filter` | string | `""` | No | Filter by object type (e.g., `'*PGM'`, `'*FILE'`, `'*OUTQ'`). Leave empty for all types. |
| `limit` | integer | `100` | No | Maximum number of object records to return. |

### SQL Statement

```sql
SELECT LIBRARY_NAME, OBJECT_NAME, OBJECT_TYPE,
       SAVE_TIMESTAMP, OBJECT_SIZE, OBJECT_OWNER,
       SPOOLED_FILE_NAME, SPOOLED_FILE_NUMBER, CREATE_TIMESTAMP
  FROM TABLE(QSYS2.SAVE_FILE_OBJECTS(
    SAVE_FILE => UPPER(:save_file),
    SAVE_FILE_LIBRARY => UPPER(:save_file_library),
    OBJECT_TYPE_FILTER => CASE WHEN :object_type_filter = '' THEN '*ALL' ELSE UPPER(:object_type_filter) END,
    DETAILED_INFO => 'ALL'))
  ORDER BY LIBRARY_NAME, OBJECT_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_media_library_info

**Description:** Return media library (tape library) device information including device status, resource name, and configuration. Use this to check tape drive availability, find unavailable devices, or inventory media hardware.

**Domain:** backup | **Category:** media

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `status_filter` | string | `""` | Filter by device status (e.g., `'VARIED OFF'`, `'VARIED ON'`). Leave empty for all statuses. |
| `limit` | integer | `100` | Maximum number of media library entries to return. |

### SQL Statement

```sql
SELECT DEVICE_NAME, DEVICE_STATUS, RESOURCE_NAME,
       DEVICE_TYPE, DEVICE_MODEL, SERIAL_NUMBER,
       DEVICE_DESCRIPTION_TEXT
  FROM QSYS2.MEDIA_LIBRARY_INFO
  WHERE :status_filter = '' OR DEVICE_STATUS = UPPER(:status_filter)
  ORDER BY DEVICE_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_tape_cartridge_info

**Description:** Return information about tape cartridges including status, volume ID, location, and usage. Use this to check cartridge availability, find cartridges by status, or audit tape inventory.

**Domain:** backup | **Category:** media

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `status_filter` | string | `""` | Filter by cartridge status (e.g., `'AVAILABLE'`, `'MOUNTED'`). Leave empty for all statuses. |
| `limit` | integer | `100` | Maximum number of tape cartridge entries to return. |

### SQL Statement

```sql
SELECT VOLUME_IDENTIFIER, STATUS, CATEGORY,
       DEVICE_NAME, LOCATION, DENSITY,
       WRITE_PROTECTED
  FROM QSYS2.TAPE_CARTRIDGE_INFO
  WHERE :status_filter = '' OR STATUS = UPPER(:status_filter)
  ORDER BY VOLUME_IDENTIFIER
  FETCH FIRST :limit ROWS ONLY
```
