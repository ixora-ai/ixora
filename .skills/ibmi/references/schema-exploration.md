# Schema exploration

Discovering a library the user has not described. Match the depth to the
request: "what's in MYLIB" wants an inventory, while "how do orders relate
to customers" wants columns, keys and a sample.

## Where each answer lives

| Need | Default | Alternative |
|---|---|---|
| Tables, views, physical files | `list_tables('MYLIB')` | `QSYS2.SYSTABLES` for aliases, logical files or more than 100 rows |
| Every object type (programs, data areas, queues) | `TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))` | The `object_statistics` catalog tool, when it is in scope |
| Row counts, size, last use | `QSYS2.SYSTABLESTAT` | |
| Columns, types, nullability | `list_columns('MYLIB', 'CUSTMAST')` | `QSYS2.SYSCOLUMNS2` |
| Full definition | `describe('MYLIB.CUSTMAST', 'TABLE')` | |
| What depends on a table (indexes, views, triggers, foreign keys that reference it) | `list_related('MYLIB', 'CUSTMAST')` | `QSYS2.SYSINDEXES` joined to `QSYS2.SYSKEYS` |
| A table's own foreign keys | The query below | |
| Members of a file | `QSYS2.SYSPARTITIONSTAT` (one row per member) | |

## Ranking what matters

Size and activity separate core data from leftovers:

```sql
SELECT TABLE_NAME, NUMBER_ROWS, DATA_SIZE, LAST_USED_TIMESTAMP, DAYS_USED_COUNT
FROM QSYS2.SYSTABLESTAT
WHERE TABLE_SCHEMA = 'MYLIB'
ORDER BY DATA_SIZE DESC
FETCH FIRST 20 ROWS ONLY
```

Large and in daily use is usually core business data. Small and heavily
used is usually a code or configuration table. Large and unused for months
is usually history. Zero rows is a template or a new table.

## Relationships

`list_related` answers "what uses this table". For the tables a table
points at, read its declared foreign keys:

```sql
SELECT R.CONSTRAINT_NAME,
       P.TABLE_SCHEMA AS PARENT_SCHEMA,
       P.TABLE_NAME   AS PARENT_TABLE,
       K.COLUMN_NAME, K.ORDINAL_POSITION
FROM QSYS2.SYSCST C
JOIN QSYS2.SYSREFCST R ON R.CONSTRAINT_SCHEMA = C.CONSTRAINT_SCHEMA
                      AND R.CONSTRAINT_NAME   = C.CONSTRAINT_NAME
JOIN QSYS2.SYSCST P    ON P.CONSTRAINT_SCHEMA = R.UNIQUE_CONSTRAINT_SCHEMA
                      AND P.CONSTRAINT_NAME   = R.UNIQUE_CONSTRAINT_NAME
JOIN QSYS2.SYSKEYCST K ON K.CONSTRAINT_SCHEMA = C.CONSTRAINT_SCHEMA
                      AND K.CONSTRAINT_NAME   = C.CONSTRAINT_NAME
WHERE C.TABLE_SCHEMA = 'MYLIB' AND C.TABLE_NAME = 'ORDHDR'
ORDER BY R.CONSTRAINT_NAME, K.ORDINAL_POSITION
```

Most RPG-era applications declare no foreign keys; the relationships live
in program code. Infer candidates from matching column names and types,
state them as inferences, and confirm with the user before relying on them.

## Previewing data

A bounded sample shows what the catalog does not: sentinel values in
place of NULL (`' '`, `0`, `99999999`), dates stored as numbers
(`YYYYMMDD`, or `CYYMMDD` where `C` is 0 for 19xx and 1 for 20xx), and
what codes like `STATUS = 'A'` mean. Preview only the tables the question
needs.

## Gotchas

- **`describe` needs the right `object_type`.** A view described as
  `TABLE` returns "No DDL generated". Check `TABLE_TYPE` in `list_tables`
  (`T` table, `V` view, `P` physical file) first.
- **Usage statistics lag and reset.** `LAST_USED_TIMESTAMP` and
  `DAYS_USED_COUNT` are reset by some maintenance operations, so "unused
  for 30 days" is a hint, not proof.
- **Quoted names are case-sensitive.** A table created as `"Customer"` is
  not found as `CUSTOMER`.
- **A file can look empty** when its first member is empty and data sits
  in another member. `SYSPARTITIONSTAT` shows the row count per member.

## Output

Keep the inventory short: the object counts and total size, the three to
five tables that matter with a one-line purpose guess each, the
relationships found (declared or inferred, labeled as such), and the next
table or join worth looking at.
