# SQL error diagnosis

Decoding `SQL0XXX` codes and SQLSTATE values returned by SQL-execution
or validation tool calls. Load when the user shares an error message or
a tool call returns an error.

## Anatomy of an IBM i SQL error

A typical error has three components:

1. **SQLCODE** — the IBM-specific 4-digit code (negative for errors, positive
   for warnings): `SQL0204`, `SQL0438`, `SQL0501`.
2. **SQLSTATE** — the 5-char standard code: `42704`, `38501`, `24501`.
3. **Message text** — the human-readable line, sometimes with token
   substitutions: `CUSTMAST in MYLIB type *FILE not found.`

When a tool returns an error, capture all three. If only the SQLCODE is
visible, pull the full message from the joblog (see "Getting the full
message" below).

## High-frequency codes

### SQL0204 — Object not found
SQLSTATE `42704`. The query referenced a name that didn't resolve.

Likely causes (in order of frequency):
1. **Missing library qualification.** `SELECT * FROM CUSTMAST` failed
   because `*LIBL` didn't include the library. **Fix**: qualify it —
   `SELECT * FROM MYLIB.CUSTMAST`.
2. **Wrong case via quoted identifier.** The table was created as
   `"Customer"` but the query says `CUSTOMER` (which upper-folds and
   doesn't match).
3. **Long vs short name mismatch.** The query used the long SQL name but
   the table has only a short name (or vice versa). Search both:
   ```sql
   SELECT TABLE_SCHEMA, TABLE_NAME, SYSTEM_TABLE_NAME
   FROM QSYS2.SYSTABLES
   WHERE TABLE_NAME = 'CUSTMAST' OR SYSTEM_TABLE_NAME = 'CUSTMAST';
   ```
4. **Authority issue masquerading as not-found.** If the user lacks `*USE`
   on the object, the system reports "not found" rather than leaking
   existence. Check via `QSYS2.OBJECT_PRIVILEGES`.

### SQL0501 — Cursor not open
SQLSTATE `24501`. A `FETCH` ran against a cursor that's been closed.

Likely cause: a `COMMIT` or `ROLLBACK` closed the cursor between fetches.
This is the default behavior — cursors close on commit unless declared
`WITH HOLD`.

**Fix**: declare cursors `WITH HOLD` if you need to commit while
iterating, or restructure to fetch all rows first.

### SQL0438 — User-defined error
SQLSTATE varies (often `38xxx` or `42xxx`). The error came from inside an
SQL routine, trigger, or function — code raised it explicitly via `SIGNAL`.

Treat the SQLSTATE and message as the routine author's intended error,
not a system error. Look up the routine:
```sql
SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_DEFINITION
FROM QSYS2.SYSROUTINES
WHERE ROUTINE_NAME = '<name>';
```
Read the SQL body to find the `SIGNAL` statement and understand what
condition triggered it.

### SQL0803 — Duplicate key
SQLSTATE `23505`. An `INSERT` or `UPDATE` violates a unique constraint.

Likely causes:
- Inserting a row whose PK collides with an existing row
- Updating a key column to a value already in use

**Fix**: query the existing row to see what's there, decide whether to
update-instead-of-insert or pick a different key.

### SQL0407 — Cannot insert NULL
SQLSTATE `23502`. A NOT NULL column got NULL on insert/update.

Common when:
- The column was added later with `NOT NULL DEFAULT ...` and the default
  doesn't apply on the path you're using
- A trigger removed a value
- An old application is inserting via a partial column list

### SQL0530 — FK violation
SQLSTATE `23503`. The row references a missing parent.

Insert the parent first, or relax the constraint deliberately.

### SQL0911 / SQL0913 — Deadlock or lock timeout
SQLSTATE `40001` or `57033`. Another process held a lock the query needed.

Investigate via `references/job-investigation.md` — find the lock holder
and decide whether to retry, wait, or kill it.

### SQL0901 — System internal error
SQLSTATE varies. Something went wrong inside the database engine. Often
preceded by a related more-specific error in the joblog. **Always check
the joblog** for the real cause — `SQL0901` is the symptom, not the
diagnosis.

## SQLSTATE class ranges

When the SQLCODE is unfamiliar, the SQLSTATE class (first two digits)
narrows the category:

| Class | Meaning |
|---|---|
| `00` | Successful completion |
| `01` | Warning (statement succeeded but check the message) |
| `02` | No data (e.g., `FETCH` past end) |
| `22` | Data exception (overflow, division by zero, bad date format) |
| `23` | Constraint violation (PK, FK, NOT NULL, CHECK) |
| `24` | Invalid cursor state |
| `25` | Invalid transaction state |
| `26` / `34` | Invalid SQL statement / cursor name |
| `38` | External routine exception |
| `40` | Transaction rollback (deadlock, serialization failure) |
| `42` | Syntax / access / authority |
| `57` | Resource not available (lock timeout, log full, …) |

## Getting the full message

If only a code is visible, pull the full message from the joblog of the
job that ran the query. The qualified job name format is `NUMBER/USER/NAME`.

```sql
SELECT MESSAGE_ID, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT, MESSAGE_TIMESTAMP
FROM TABLE(QSYS2.JOBLOG_INFO('000123/QUSER/QZDASOINIT'))
WHERE SEVERITY >= 30
ORDER BY MESSAGE_TIMESTAMP DESC
FETCH FIRST 20 ROWS ONLY;
```

`MESSAGE_SECOND_LEVEL_TEXT` contains the long explanation IBM provides for
the message — often points directly at the cause. For server-side SQL
(triggers, routines), this is where the originating `SIGNAL` text lives.

## Gotchas

- **Negative SQLCODE = error; positive = warning.** `+100` means "no data
  found," not an error.
- **Tool output may not show the SQLSTATE.** If only `SQLCODE: -204` is
  visible, refer to the table above. Don't assume `42704` without
  confirming.
- **`SQL0901` is a wrapper.** Don't stop at it — find the underlying
  error in the joblog.
- **Routine errors may be hours old.** If a trigger fires asynchronously
  (rare but possible), the joblog timestamp matters for correlation.

## Output

For an error report:
1. Lead with the code, SQLSTATE, and one-line cause hypothesis
2. Show the query that triggered it
3. Propose the specific fix (qualified name, missing column, etc.)
4. If the cause needs joblog investigation, surface that as the next step
   rather than guessing
