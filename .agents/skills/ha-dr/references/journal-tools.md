# Journal Management Tools

Tools for inspecting IBM i journals, journal receivers, and journaled objects for audit, recovery, and replication purposes.

All tools are **read-only** and connect to the IBM i system via the `ibmi-mcp-server`.

---

## list_journals

**Description:** List journals on the system with their type, attached receiver, and message queue configuration.

**Domain:** journal-management | **Category:** journals

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `library` | string | `"*ALL"` | Library to filter by, or `'*ALL'` for all libraries. |

### SQL Statement

```sql
SELECT JOURNAL_NAME, JOURNAL_LIBRARY, JOURNAL_TYPE,
       ATTACHED_RECEIVER_NAME, ATTACHED_RECEIVER_LIBRARY,
       MESSAGE_QUEUE, MESSAGE_QUEUE_LIBRARY
  FROM QSYS2.JOURNAL_INFO
  WHERE JOURNAL_LIBRARY = :library OR :library = '*ALL'
  ORDER BY JOURNAL_LIBRARY, JOURNAL_NAME
```

### Key Columns

- **JOURNAL_NAME** -- Name of the journal object
- **JOURNAL_LIBRARY** -- Library containing the journal
- **JOURNAL_TYPE** -- Journal type: `LOCAL` (standard) or `REMOTE` (remote journal)
- **ATTACHED_RECEIVER_NAME** -- Currently attached receiver where entries are being written
- **ATTACHED_RECEIVER_LIBRARY** -- Library of the attached receiver
- **MESSAGE_QUEUE** -- Message queue for journal threshold messages
- **MESSAGE_QUEUE_LIBRARY** -- Library of the message queue

---

## list_journal_receivers

**Description:** List journal receivers with attach/detach timestamps, status, and size. Optionally filter by library and journal name.

**Domain:** journal-management | **Category:** receivers

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `library` | string | `"*ALL"` | Library to filter by, or `'*ALL'` for all libraries. |
| `journal_name` | string | `"*ALL"` | Journal name to filter by, or `'*ALL'` for all journals. |

### SQL Statement

```sql
SELECT JOURNAL_RECEIVER_NAME, JOURNAL_RECEIVER_LIBRARY, JOURNAL_NAME,
       JOURNAL_LIBRARY, ATTACH_TIMESTAMP, DETACH_TIMESTAMP, STATUS,
       SIZE
  FROM QSYS2.JOURNAL_RECEIVER_INFO
  WHERE (JOURNAL_LIBRARY = :library OR :library = '*ALL')
    AND (JOURNAL_NAME = :journal_name OR :journal_name = '*ALL')
  ORDER BY ATTACH_TIMESTAMP DESC
  FETCH FIRST 100 ROWS ONLY
```

### Key Columns

- **JOURNAL_RECEIVER_NAME** -- Name of the journal receiver
- **JOURNAL_RECEIVER_LIBRARY** -- Library containing the receiver
- **JOURNAL_NAME** / **JOURNAL_LIBRARY** -- The journal this receiver belongs to
- **ATTACH_TIMESTAMP** -- When the receiver was attached to the journal
- **DETACH_TIMESTAMP** -- When the receiver was detached (NULL if currently attached)
- **STATUS** -- Receiver status: `ATTACHED`, `ONLINE` (detached, on system), `SAVED` (saved, still on system), `FREED` (saved, storage freed)
- **SIZE** -- Receiver size in bytes

### Receiver Lifecycle

1. **ATTACHED** -- Currently receiving journal entries
2. **ONLINE** -- Detached but still on the system (available for apply operations)
3. **SAVED** -- Saved to media but storage not yet freed
4. **FREED** -- Saved to media and storage reclaimed

---

## list_journaled_objects

**Description:** List objects being journaled by a specific journal, including journaling options.

**Domain:** journal-management | **Category:** journaled-objects

### Parameters

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `library` | string | -- | **Yes** | Library containing the journal. |
| `journal_name` | string | -- | **Yes** | Journal name. |

### SQL Statement

```sql
SELECT OBJECT_NAME, OBJECT_LIBRARY, OBJECT_TYPE,
       JOURNAL_IMAGES, OMIT_JOURNAL_ENTRY
  FROM QSYS2.JOURNALED_OBJECTS
  WHERE JOURNAL_NAME = :journal_name
    AND JOURNAL_LIBRARY = :library
  ORDER BY OBJECT_LIBRARY, OBJECT_NAME
```

### Key Columns

- **OBJECT_NAME** -- Name of the journaled object
- **OBJECT_LIBRARY** -- Library containing the journaled object
- **OBJECT_TYPE** -- Object type (e.g., `*FILE`, `*DTAARA`, `*DTAQ`)
- **JOURNAL_IMAGES** -- `*BOTH` (before and after images) or `*AFTER` (after images only)
- **OMIT_JOURNAL_ENTRY** -- `*NONE` (journal all operations) or `*OPNCLO` (omit open/close entries)
