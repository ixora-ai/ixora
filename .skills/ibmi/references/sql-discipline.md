# SQL discipline

Writing SQL that runs correctly on Db2 for i the first time, changing data
safely on a write-enabled connection, and looking into a slow query.

## Before the statement

Check the columns of every table or service you reference with
`list_columns`; names you remember from other releases may not exist here.
Preview a table you have not seen with a small bounded read. The sample
shows padded `CHAR` values, sentinel values in place of NULL, numeric
dates (`YYYYMMDD`, `CYYMMDD`) and code values whose meaning you need to ask
about.

## Db2 for i traps

- **Durations need a unit.** `CURRENT DATE - 90 DAYS` works;
  `CURRENT DATE - 90` fails with `SQL0182`.
- **`CHAR` padding matters for `LIKE`, not for `=`.** `=` ignores trailing
  blanks, but `LIKE '%C'` does not match `'ABC       '`. Use
  `RTRIM(col) LIKE ...`, and `RTRIM` before concatenating.
- **Numeric dates need conversion** before date arithmetic, for example
  `DATE(TIMESTAMP_FORMAT(CHAR(ORDDATE), 'YYYYMMDD'))`.

## Changing data

Data changes run only on a connection opened with `access=all`. On such a
connection:

1. Run `SELECT COUNT(*)` with the exact predicate you plan to use.
2. Show the user the count and the statement.
3. Run the `UPDATE`, `DELETE` or `INSERT` with the same predicate.
4. Compare `meta.update_count` with the count from step 1.

A count far above what the user expected almost always means a missing
predicate; stop and ask. Each call runs on whichever pooled job is free,
so a `COMMIT` or `ROLLBACK` in a later call does not reach an earlier
statement. Treat every statement as final.

## Slow queries

Start with what the catalog records:

- **Index advice.** `QSYS2.SYSIXADV` lists indexes the optimizer wanted,
  with `TIMES_ADVISED`, `KEY_COLUMNS_ADVISED` and `LAST_ADVISED`. Filter by
  `TABLE_SCHEMA` and `TABLE_NAME`.
- **Existing indexes.** `list_related(schema, table, 'INDEX')` or
  `QSYS2.SYSINDEXES` with `QSYS2.SYSKEYS`.
- **Join columns of different types** (`DECIMAL(10,0)` joined to
  `CHAR(10)`) prevent index use.
- **Functions on a column** (`WHERE UPPER(NAME) = 'X'`) prevent use of a
  plain index on that column.

Plan-cache dumps and Visual Explain write files or need IBM i Access
Client Solutions, so they are outside this toolkit. Suggest them to the
user when the catalog evidence is not enough.

## Output

Show the SQL you ran, lead with the row count, use a table for up to about
20 rows and a summary beyond that, and call out anomalies: unexpected
NULLs, zero rows where rows were expected, or a `meta.truncated` result.
