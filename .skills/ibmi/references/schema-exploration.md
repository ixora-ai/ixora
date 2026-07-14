# Schema exploration

Systematic discovery of an unfamiliar library or schema. Use this when
the user asks "what's in `<library>`?", "show me the tables in `<schema>`",
"explore `<library>`", or wants to understand a system they haven't seen
before. Tool names vary by runtime; this procedure describes the
**capabilities** to invoke and the **SQL targets** to query — bind them
to whichever tools your runtime exposes.

## Procedure

### 1. List what exists

Use your catalog-listing capability for the schema's tables, views, and
aliases. (Most runtimes expose a dedicated tool; otherwise query
`QSYS2.SYSTABLES WHERE TABLE_SCHEMA = '<schema>'` directly.) Look for:

- Naming patterns suggesting a domain (e.g., `CUSTMAST`, `ORDHDR`, `INVDTL`)
- Views — often pre-joined or filtered perspectives worth preferring over
  raw tables
- Aliases — references to tables in other schemas

If the user mentioned a *library* (not just SQL tables), also call object
discovery to see programs, data areas, output queues, etc.:

```sql
SELECT OBJNAME, OBJTYPE, OBJOWNER, OBJCREATED, LAST_USED_TIMESTAMP, DAYS_USED_COUNT
FROM TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))
ORDER BY LAST_USED_TIMESTAMP DESC;
```

### 2. Prioritize by size and activity

For tables that look interesting, get the activity and size signal:

```sql
SELECT TABLE_NAME, NUMBER_ROWS, DATA_SIZE, LAST_USED_TIMESTAMP, DAYS_USED_COUNT
FROM QSYS2.SYSTABLESTAT
WHERE TABLE_SCHEMA = 'MYLIB'
ORDER BY DATA_SIZE DESC;
```

Prioritization rules of thumb:
- Large + frequently used → likely core business data
- Large + not used recently → historical or obsolete
- Very small + frequently used → configuration / code tables
- Zero rows → structure-only template or new table

### 3. Describe structure

For tables that look relevant, use your object-description capability to
see columns, types, nullability, and constraints. (If your runtime exposes
catalog-browsing tools for columns, use those; otherwise query
`QSYS2.SYSCOLUMNS WHERE TABLE_SCHEMA = '<schema>' AND TABLE_NAME = '<table>'`.)
Look for:

- Primary key columns (often `*_ID`, `*_KEY`, or matching the table name prefix)
- Foreign-key naming patterns (`<other_table>_ID`)
- Timestamp columns suggesting audit/created/modified tracking
- Decimal precision and scale on monetary columns
- CHAR columns — may be padded with spaces; trim when comparing

### 4. Preview data

Read a small bounded sample to see what the data actually looks like:

```sql
SELECT *
FROM MYLIB.CUSTMAST
FETCH FIRST 10 ROWS ONLY;
```

Always use `FETCH FIRST N ROWS ONLY` — never a bare `SELECT *`. Preview
matters for:

- How nullability is used in practice (literal NULL vs sentinel values
  like `' '` or `0`)
- Date / timestamp formats (some old files use packed decimal dates)
- Code-column meanings (`STATUS = 'A'` — what does 'A' mean?)
- Whether character columns are space-padded

### 5. Discover relationships

For tables you'll join, find indexes via the catalog:

```sql
-- index summary + key columns (joined for per-column detail)
SELECT I.INDEX_NAME, I.IS_UNIQUE, I.COLUMN_COUNT, I.INDEX_TEXT,
       K.ORDINAL_POSITION, K.COLUMN_NAME, K.ORDERING
FROM QSYS2.SYSINDEXES I
JOIN QSYS2.SYSKEYS K
  ON  K.INDEX_SCHEMA = I.INDEX_SCHEMA
  AND K.INDEX_NAME   = I.INDEX_NAME
WHERE I.TABLE_SCHEMA = 'MYLIB' AND I.TABLE_NAME = 'CUSTMAST'
ORDER BY I.INDEX_NAME, K.ORDINAL_POSITION;
```

For foreign keys (the parent-table info lives on `SYSCST`, joined via the
unique-constraint side):

```sql
SELECT R.CONSTRAINT_NAME,
       R.UNIQUE_CONSTRAINT_SCHEMA AS REFERENCED_TABLE_SCHEMA,
       UC.TABLE_NAME              AS REFERENCED_TABLE_NAME,
       K.COLUMN_NAME, K.ORDINAL_POSITION
FROM QSYS2.SYSREFCST R
JOIN QSYS2.SYSCST    C  USING (CONSTRAINT_SCHEMA, CONSTRAINT_NAME)
JOIN QSYS2.SYSCST    UC ON  UC.CONSTRAINT_SCHEMA = R.UNIQUE_CONSTRAINT_SCHEMA
                        AND UC.CONSTRAINT_NAME   = R.UNIQUE_CONSTRAINT_NAME
JOIN QSYS2.SYSKEYCST K  USING (CONSTRAINT_SCHEMA, CONSTRAINT_NAME)
WHERE C.TABLE_SCHEMA = 'MYLIB' AND C.TABLE_NAME = 'ORDHDR'
ORDER BY R.CONSTRAINT_NAME, K.ORDINAL_POSITION;
```

Many older RPG-era systems have *no declared foreign keys*. The
relationships exist in code, not metadata. Infer them from column-name
patterns and confirm with the user.

## Gotchas

- **Stale catalog stats.** `LAST_USED_TIMESTAMP` and `DAYS_USED_COUNT` can
  lag — running `RGZPFM` or other maintenance resets them. Don't treat
  "not used in 30 days" as authoritative.
- **Long names vs system names.** A query for `CUSTOMER_MASTER` may miss
  the table if it was created with the short name `CUSTMAST` only.
  Search both `TABLE_NAME` and `SYSTEM_TABLE_NAME` in `QSYS2.SYSTABLES`.
- **Case-sensitive lookups.** If a table was created with quoted
  identifiers (`"Customer"`), unquoted lookups won't find it.
- **Views with stale data.** A view's stats reflect the view, not the
  underlying tables. Drill into the underlying tables for true size.
- **Empty multi-member files.** A preview may return nothing on a
  multi-member file if the first member is empty. Check
  `QSYS2.SYSPARTITIONSTAT`.
- **Authority can block listing.** If a catalog-listing call returns
  fewer rows than `QSYS2.SYSTABLES` shows, the calling user may lack
  authority on some objects. Check via `QSYS2.OBJECT_PRIVILEGES`.

## Output

Present findings as a brief inventory:

1. **Schema summary**: count of tables, views, total data size
2. **Notable tables** (3-5): name, row count, last-used, one-line purpose guess
3. **Relationships observed**: PK/FK candidates inferred from naming
4. **Suggested next step**: which table to drill into, or a specific
   join the user might want
