# SQL discipline

The full validate→describe→preview→execute pattern, plus rules for bulk
operations, transactions, and reading slow-query output. `SKILL.md`
covers the 4-step skeleton; load this when the task is anything more
than a trivial SELECT.

Tool names vary by runtime; this reference describes the **capabilities**
to invoke. Bind each to whatever tool your runtime exposes.

## The full pattern

### 1. Validate

Use your SQL-validation capability before running anything. It is a
parse that lists the objects the statement references — a cheap sanity
check on what the query touches. Always do this first for any
non-trivial SQL, but do not treat it as a correctness gate: it does
**not** catch typos, missing columns, type mismatches, or authority
errors. Those surface only at execution.

When execution fails (e.g. `SQL0204` object-not-found, usually a missing
library qualifier, or `SQL0206` column-not-found), re-inspect the columns
of the tables involved via your object-description capability, fix the
statement, and retry until it runs clean.

### 2. Describe

Before writing predicates or joins, describe the involved objects via
your object-description capability. Confirms:

- Column names (long vs short, case sensitivity)
- Types (CHAR vs VARCHAR — padding matters in comparisons)
- Nullability (does NULL or a sentinel value mean "missing"?)
- Decimal precision / scale (for monetary or quantity columns)

Skip this if you've already described the same object in the current
session.

### 3. Preview

Read a small bounded sample to see what the data actually looks like:

```sql
SELECT * FROM MYLIB.CUSTMAST FETCH FIRST 10 ROWS ONLY;
```

`FETCH FIRST N ROWS ONLY` is mandatory — never a bare `SELECT *`.
Critical for:

- CHAR columns: are they space-padded? Trim before comparison.
- Date / timestamp formats: some legacy tables store dates as decimal
  `YYYYMMDD` or even packed `YYMMDD`.
- Status code values: `STATUS = 'A'` — what does 'A' mean? Preview reveals.
- Surrogate-key patterns: are IDs sequential or hashed?

### 4. Execute

SQL execution is **confirmation-required** through your runtime. Before
invoking:

- Surface the final SQL you'll run
- State what it will affect (read-only? rows touched? side effects?)
- For `UPDATE` / `DELETE` / `INSERT`, run a row-count check first (see
  below)

## Bulk-operation safety

Any `UPDATE`, `DELETE`, or `INSERT` that touches more than a handful of
rows needs a pre-check. **Never run a `DELETE` without a `WHERE` clause** —
refuse and ask the user to scope it.

The pattern:

```sql
-- Step 1: confirm the predicate matches the expected rows
SELECT COUNT(*) AS ROWS_AFFECTED
FROM MYLIB.CUSTMAST
WHERE STATUS = 'X' AND LAST_ORDER_DATE < CURRENT DATE - 90 DAYS;

-- Step 2: if the count looks right, run the action with the same predicate
DELETE FROM MYLIB.CUSTMAST
WHERE STATUS = 'X' AND LAST_ORDER_DATE < CURRENT DATE - 90 DAYS;
```

Present the count to the user before executing the mutation. A 100x
larger count than expected almost always means a missing predicate.

## Transactions and commit modes

IBM i SQL runs under one of several commit modes. The default depends
on the connection settings:

- **`*NONE`** — auto-commit per statement. Each `UPDATE` is its own
  transaction. Common default for ad-hoc tools.
- **`*CHG`** / **`*CS`** / **`*ALL`** — explicit transactions. Requires
  the table to be **journaled**. Use `COMMIT` and `ROLLBACK`.

To run under a real transaction:
```sql
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
-- multiple statements
COMMIT;  -- or ROLLBACK if something looks wrong
```

Gotchas:
- A table without a journal can't participate in transactions. Attempts
  to UPDATE under `*CHG` fail with `SQL7008` (file not journaled).
- Cursors close on commit by default. If you fetch + update + commit in
  a loop, the next fetch fails with `SQL0501` (cursor closed). Use
  `WITH HOLD` cursors or batch differently.

## Reading slow-query output

When a query is slow, get the execution plan:

```sql
CALL QSYS2.DUMP_SQL_PLAN(...);
```

The database-monitor path is heavier (collects plan + runtime stats for
a session) — overkill for ad-hoc; suggest a performance specialist for
deep tuning.

Quick wins to look for in plan output:
- **Table scans on large tables** — missing index. Check
  `QSYS2.SYSINDEXES` for what exists, and `SYSIXADV` for advised
  indexes.
- **Joins on type-mismatched columns** — implicit conversion kills
  index use. If `CUSTOMER_ID` is `DECIMAL(10,0)` in one table and
  `CHAR(10)` in another, the join can't use an index.
- **Predicates on functions** — `WHERE UPPER(NAME) = 'X'` won't use a
  plain `NAME` index. Either add a function-based index or rewrite.

## Gotchas

- **`SELECT *` on a wide table** — slow, may exceed result-set buffers.
  List columns explicitly for any non-trivial query.
- **Implicit casts in `WHERE`** — comparing `CHAR(10)` to `'ABC'` works
  but pads with spaces; `WHERE NAME = 'ABC'` may miss `'ABC       '`
  (or the other way). Use `TRIM(NAME) = 'ABC'` or store as VARCHAR.
- **Date arithmetic** — `CURRENT DATE - 90 DAYS` is correct;
  `CURRENT DATE - 90` is interpreted as 90 *years*. The unit matters.
- **NULL in IN-lists** — `WHERE X IN (NULL, 'A')` does NOT match `X IS
  NULL`. NULL comparisons need `IS NULL` / `IS NOT NULL`.
- **`COUNT(*)` vs `COUNT(col)`** — `COUNT(col)` excludes NULLs.
  Mismatched counts often surface here.

## Output

When presenting query results:
- Show the SQL you ran
- Lead with the count of rows affected / returned
- For row results, format as a markdown table if ≤20 rows; summarize
  otherwise
- Flag any anomalies (unexpected NULLs, zero rows when rows were
  expected, surprising type-mismatch behavior)
