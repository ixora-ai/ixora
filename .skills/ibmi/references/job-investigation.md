# Job investigation

Finding a job, reading its joblog, seeing what it locks or waits on, and
reading its call stack. Start wherever the user's description points: a
named job goes straight to its joblog; "something is slow" starts with
the heaviest active jobs.

Contents: Job names, Finding the job, Reading the joblog, Locks, Call
stack, Gotchas, Output.

## Job names

A job is `number/user/name`, for example `123456/QUSER/QZDASOINIT`. The
`JOB_NAME` column of `ACTIVE_JOB_INFO` and `JOB_INFO` already holds that
qualified form; pass it unchanged to `JOBLOG_INFO`, `STACK_INFO` and
`GET_JOB_INFO`.

## Finding the job

Active jobs, heaviest first:

```sql
SELECT JOB_NAME, SUBSYSTEM, JOB_STATUS, ELAPSED_CPU_PERCENTAGE,
       FUNCTION_TYPE, FUNCTION, SQL_STATEMENT_TEXT
FROM TABLE(QSYS2.ACTIVE_JOB_INFO(
       CURRENT_USER_LIST_FILTER => 'DEVUSER',
       DETAILED_INFO => 'ALL')) A
ORDER BY ELAPSED_CPU_PERCENTAGE DESC
FETCH FIRST 20 ROWS ONLY
```

Pass at least one filter (`CURRENT_USER_LIST_FILTER`,
`SUBSYSTEM_LIST_FILTER` or `JOB_NAME_FILTER`) on a busy system, and ask
for `DETAILED_INFO => 'ALL'` only when you need the extra columns.

Jobs that have ended, or that wait on a job queue, come from `JOB_INFO`,
whose filters are named differently:

```sql
SELECT JOB_NAME, JOB_STATUS, JOB_END_TIME, JOB_END_REASON, COMPLETION_STATUS
FROM TABLE(QSYS2.JOB_INFO(JOB_STATUS_FILTER => '*OUTQ',
                          JOB_USER_FILTER   => 'DEVUSER')) J
ORDER BY JOB_END_TIME DESC
FETCH FIRST 20 ROWS ONLY
```

`JOB_STATUS_FILTER` takes `*ACTIVE`, `*JOBQ`, `*OUTQ` or `*ALL`.

## Reading the joblog

```sql
SELECT MESSAGE_TIMESTAMP, MESSAGE_ID, MESSAGE_TYPE, SEVERITY,
       MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT, FROM_PROGRAM
FROM TABLE(QSYS2.JOBLOG_INFO('123456/QUSER/QZDASOINIT')) J
WHERE SEVERITY >= 30
ORDER BY MESSAGE_TIMESTAMP DESC
FETCH FIRST 50 ROWS ONLY
```

Message prefixes: `CPF` and `CPD` are operating-system messages, `SQL` are
Db2 messages (decode with `sql-error-diagnosis.md`), `MCH` are machine
exceptions such as bad pointers, `RNX` and `RNQ` are RPG runtime errors.
`MESSAGE_SECOND_LEVEL_TEXT` usually names the cause. An empty joblog can
also mean the job logs little (`MESSAGE_LOGGING_LEVEL` in `JOB_INFO`).

## Locks

Who holds or waits on an object (use the system name):

```sql
SELECT JOB_NAME, LOCK_STATE, LOCK_STATUS, LOCK_SCOPE, MEMBER_LOCK_TYPE
FROM QSYS2.OBJECT_LOCK_INFO
WHERE SYSTEM_OBJECT_SCHEMA = 'MYLIB' AND SYSTEM_OBJECT_NAME = 'CUSTMAST'
```

`LOCK_STATUS` is `HELD`, `WAITING` or `REQUESTED`. `*EXCL` blocks
everyone, `*EXCLRD` allows readers, `*SHRUPD` and `*SHRRD` are shared.
Row locks are in `QSYS2.RECORD_LOCK_INFO` (filter on `TABLE_SCHEMA` and
`TABLE_NAME`; `RELATIVE_RECORD_NUMBER` identifies the row). Always filter
lock views by object; an unfiltered read scans every lock on the system.

To connect waiters to holders, find jobs with `JOB_STATUS = 'LCKW'` in
`ACTIVE_JOB_INFO`, then look up the objects they wait on.

## Call stack

What an active job is running now:

```sql
SELECT THREAD_ID, ORDINAL_POSITION, PROGRAM_LIBRARY_NAME, PROGRAM_NAME,
       PROCEDURE_NAME, STATEMENT_IDENTIFIERS
FROM TABLE(QSYS2.STACK_INFO('123456/QUSER/QZDASOINIT', 'ALL')) S
ORDER BY THREAD_ID, ORDINAL_POSITION
```

Without the second argument `STACK_INFO` returns the initial thread only,
and server jobs often do their work on another thread. Read the stack
twice a few seconds apart: a frame that does not move points at a hang or
a loop; a job in `MSGW` is waiting for a reply to a message.

## Gotchas

- **A stack exists only while the job runs.** For an ended job the joblog
  is the evidence, if the job kept one.
- **High CPU on a job in `LCKW` or `MSGW` is history.** Its current status
  matters more than its CPU figure.
- **`QPADEV0001` is a device-named interactive job, not a subsystem.**
  Filter by `SUBSYSTEM` (`QINTER`, `QBATCH`) for a subsystem-wide view.

## Output

Report the qualified job name and subsystem, its state (status, CPU, run
time), the one finding that explains the problem (a joblog message, a
lock, a stack frame), and the next step: read further, look at a related
job, or a remediation for the user to approve.
