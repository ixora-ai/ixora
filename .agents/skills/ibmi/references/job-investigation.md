# Job investigation

Cohesive procedure for investigating an IBM i job — finding it, reading its
joblog, checking what it's locking, and decoding its call stack. Load when
the user reports a problem with a specific job, asks "what's running on
the system," or needs to debug something that happens during a job.

## Job identity — the qualified job name

An IBM i job is uniquely identified by:

```
NUMBER/USER/NAME
000123/QUSER/QZDASOINIT
```

- **NUMBER** — a 6-digit job number assigned at start
- **USER** — the user profile that submitted the job (often `QUSER` for
  prestart server jobs)
- **NAME** — the descriptive job name (e.g., `QZDASOINIT` for ODBC server)

Tool calls and SQL functions use this qualified format. Get it wrong and
you'll see `Job not found` or empty results.

## Procedure

### 1. Find the job

If active right now:
```sql
SELECT JOB_NAME, JOB_USER, JOB_STATUS, ELAPSED_CPU_PERCENTAGE,
       FUNCTION, FUNCTION_TYPE, SQL_STATEMENT_TEXT
FROM TABLE(QSYS2.ACTIVE_JOB_INFO(
    DETAILED_INFO         => 'ALL',
    CURRENT_USER_LIST_FILTER => 'MYUSER'  -- or JOB_NAME_FILTER, SUBSYSTEM_LIST_FILTER
))
ORDER BY ELAPSED_CPU_PERCENTAGE DESC
FETCH FIRST 20 ROWS ONLY;
```

`JOB_NAME` here is already the qualified `NUMBER/USER/NAME` string —
`ACTIVE_JOB_INFO` does not expose a separate `QUALIFIED_JOB_NAME` column.
Same goes for `FUNCTION` (the column is named that, singular — not
`FUNCTION_NAME`).

Filter early. `ACTIVE_JOB_INFO` without filters scans every active job on
the system — expensive on large LPARs.

If the job ended recently (typically within 24h, depending on log retention):
```sql
SELECT JOB_NAME, JOB_END_REASON, JOB_END_TIME, JOB_QUEUE_PRIORITY
FROM TABLE(QSYS2.JOB_INFO(JOB_USER_FILTER => 'MYUSER'))
ORDER BY JOB_END_TIME DESC;
```

Note: `JOB_INFO` uses `JOB_USER_FILTER`, but `ACTIVE_JOB_INFO` (above)
uses `CURRENT_USER_LIST_FILTER`. The two services have different
parameter names — easy to confuse.

If older than that, the joblog may be in a spool file — see
`references/spool-output-investigation.md` (out of scope here).

### 2. Read the joblog

```sql
SELECT MESSAGE_TIMESTAMP, MESSAGE_ID, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT,
       SEVERITY, MESSAGE_TYPE, FROM_PROGRAM
FROM TABLE(QSYS2.JOBLOG_INFO('000123/QUSER/QZDASOINIT'))
WHERE SEVERITY >= 30   -- skip routine info messages
ORDER BY MESSAGE_TIMESTAMP DESC
FETCH FIRST 50 ROWS ONLY;
```

Key message classes by `MESSAGE_ID` prefix:

- **`CPF*`** — Control Program Facility. The system's own status / error
  messages. `CPF*` in the 9000-9999 range are usually serious (e.g.,
  `CPF9810` not found, `CPF1124` job started).
- **`SQL*`** — SQL errors and warnings. Map via
  `references/sql-error-diagnosis.md`.
- **`MCH*`** — Machine interface exceptions. Low-level. Usually programs
  hitting bad pointers or invalid operations.
- **`RNX*`** — RPG runtime errors.

`MESSAGE_SECOND_LEVEL_TEXT` has the long explanation. Always pull it for
non-trivial errors — it usually points at the cause.

### 3. Check what's locked

If a job appears stuck, it may be waiting on a lock. Two granularities:

**Object locks** (locks on files, programs, data areas):
```sql
SELECT OBJECT_NAME, OBJECT_SCHEMA, OBJECT_TYPE, LOCK_STATE, LOCK_STATUS,
       LOCK_SCOPE, JOB_NAME
FROM QSYS2.OBJECT_LOCK_INFO
WHERE OBJECT_SCHEMA = 'MYLIB' AND OBJECT_NAME = 'CUSTMAST';
```

Lock states most relevant:
- `*EXCL` — exclusive (others fully blocked)
- `*EXCLRD` — exclusive read-allowed (others can read but not change)
- `*SHRUPD` — shared for update
- `*SHRRD` — shared read

`LOCK_STATUS = 'HELD'` means the listed job has the lock now; `'WAIT'`
means it's waiting for someone else's lock.

**Record locks** (row-level locks inside files):
```sql
SELECT JOB_NAME, RELATIVE_RECORD_NUMBER, LOCK_STATE
FROM QSYS2.RECORD_LOCK_INFO
WHERE TABLE_SCHEMA = 'MYLIB' AND TABLE_NAME = 'CUSTMAST';
```

(`JOB_NAME` already includes the user — there's no separate user column.)

Finding **who's blocking whom**: combine `JOB_STATUS = 'LCKW'` (lock
wait) in `ACTIVE_JOB_INFO` with the lock owners above.

### 4. Look at the call stack

What is the job actually doing?

```sql
SELECT THREAD_ID, ORDINAL_POSITION,
       PROGRAM_NAME, PROGRAM_LIBRARY_NAME,
       PROCEDURE_NAME, STATEMENT_IDENTIFIERS, ACTIVATION_GROUP_NAME
FROM TABLE(QSYS2.STACK_INFO('000123/QUSER/QZDASOINIT'))
ORDER BY THREAD_ID, ORDINAL_POSITION;
```

Returns the call stack — the chain of program → service-program →
procedure calls. Lowest `ORDINAL_POSITION` is the top (what the job is
currently running). `STACK_INFO` returns one row per frame **per thread**,
so multi-threaded jobs (most server jobs) yield several stacks — keep the
`THREAD_ID` ordering or filter to one thread with `WHERE THREAD_ID = '...'`.
`STATEMENT_IDENTIFIERS` is a list because one statement can span lines.

Useful for identifying:
- Long-running queries (top frame is the SQL runtime)
- Hung programs (frame hasn't changed across multiple checks)
- Programs in `MSGW` (waiting on a message — user input or operator reply)

### 5. Decode SQL errors from the joblog

When the job ran SQL that failed, the SQLSTATE and full message live in
the joblog. Pull and map via `references/sql-error-diagnosis.md`:

```sql
SELECT MESSAGE_ID, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT
FROM TABLE(QSYS2.JOBLOG_INFO('000123/QUSER/QZDASOINIT'))
WHERE MESSAGE_ID LIKE 'SQL%' OR MESSAGE_ID LIKE 'CPF42%'
ORDER BY MESSAGE_TIMESTAMP DESC;
```

## Gotchas

- **`ACTIVE_JOB_INFO` is expensive.** Always pass a filter —
  `CURRENT_USER_LIST_FILTER`, `JOB_NAME_FILTER`, `SUBSYSTEM_LIST_FILTER`,
  or `DETAILED_INFO => 'NONE'` for a lighter scan. Unfiltered calls on
  busy systems can take seconds and hold system resources. (Reminder:
  `JOB_INFO` takes `JOB_USER_FILTER`; `ACTIVE_JOB_INFO` takes
  `CURRENT_USER_LIST_FILTER` — different services, different parameter.)
- **`DETAILED_INFO` levels.** `'NONE'` is fast (just identity);
  `'STATUS'` adds run state; `'ALL'` adds CPU, memory, SQL statement.
  Match the level to what you actually need.
- **Ended jobs vanish.** `JOB_INFO` shows jobs ended within the system's
  retention window. After that, only the spool file remains.
- **Subsystem jobs vs interactive jobs.** Don't confuse job *name* (e.g.,
  `QPADEV0001` for a 5250 session) with subsystem (`QINTER`). Use the
  qualified name for tool calls; the subsystem for filtering.
- **`JOBLOG_INFO` may be empty** if the job's `LOGCLPGM` is set to skip
  logging or if log levels are turned down. Check the job's `MSGLOGLEVEL`
  via `ACTIVE_JOB_INFO`.
- **`STACK_INFO` requires the job to be active.** Won't work on ended
  jobs — for those, the joblog is the only forensic source.

## Output

When reporting a job investigation:

1. **Identity**: qualified job name, user, subsystem
2. **State**: active/ended, status code, run time, CPU
3. **Top finding**: the relevant joblog message or lock or stack frame
4. **Suggested action**: read further into joblog, check related job,
   release a lock, or escalate to the user
