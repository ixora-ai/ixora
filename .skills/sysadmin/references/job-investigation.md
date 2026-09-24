# Job investigation

Heuristics for the four common job problems. Each names the evidence that
settles the question; gather it in whatever order the user's description
suggests.

## Lock contention

- `object_lock_info(object_name=..., schema_filter=...)` lists holders and
  waiters. `LOCK_STATUS` is `HELD`, `WAITING` or `REQUESTED`; `*EXCL`
  blocks everyone and `*SHRRD` blocks only exclusive requests.
- The holder's `stack_info` shows which program holds the lock; its
  joblog shows whether it is itself waiting or failing.
- Row-level waits are in `QSYS2.RECORD_LOCK_INFO` (filter by
  `TABLE_SCHEMA` and `TABLE_NAME`).
- Remedy, least disruptive first: wait for a batch job that is making
  progress, ask the job's owner to release it, then
  `ENDJOB JOB(123456/DEVUSER/ORDUPD) OPTION(*CNTRLD) DELAY(60)`.

## A job that is hung

- `JOB_STATUS` narrows it: `MSGW` waits for a reply to a message (read
  the joblog or `read_message_queue` for QSYSOPR); `LCKW` waits on a
  lock; `DEQW` and `EVTW` wait for work, which is normal for servers.
- Two `stack_info` reads a few seconds apart: the same top frame and no
  CPU growth means a wait at that statement; the same few frames with CPU
  climbing suggests a loop.
- The last joblog messages show what it did before it stopped.

## High CPU

- Confirm the system-level load before blaming a job (`system_status`).
- Rank current consumers from the second of two readings a few seconds
  apart, in the same job (`meta.job`):

```sql
SELECT JOB_NAME, SUBSYSTEM, JOB_STATUS, ELAPSED_CPU_PERCENTAGE,
       FUNCTION_TYPE, FUNCTION, SQL_STATEMENT_TEXT
FROM TABLE(QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QBATCH,QUSRWRK',
                                 DETAILED_INFO => 'ALL')) A
ORDER BY ELAPSED_CPU_PERCENTAGE DESC
FETCH FIRST 10 ROWS ONLY
```

- For the top jobs, the stack and `SQL_STATEMENT_TEXT` show what they
  run; the joblog shows whether the work is expected (a scheduled batch
  run) or failing and retrying.
- A runaway job is the exception. Most high-CPU findings are expected
  workload at an unexpected time; say which it is and why.

## A job that failed

- `get_job_log_entries(job_name)` for recent messages; `JOBLOG_INFO` with
  `WHERE MESSAGE_TYPE = 'ESCAPE'` or `SEVERITY >= 30` for the failure
  itself.
- `SQL` message IDs go through `error-diagnosis.md`; `CPF`, `MCH` and
  application message IDs go to `query_web` when the second-level text
  does not explain them.
- An ended job no longer has a stack. `job_info` with `status_filter`
  `*OUTQ` finds it; `COMPLETION_STATUS` and `JOB_END_REASON` in
  `QSYS2.JOB_INFO` say how it ended.

## Output

Lead with the finding: "`123456/DEVUSER/ORDUPD` holds `*EXCL` on
`MYLIB/CUSTMAST` and has been in `MSGW` since 09:14, waiting for a reply to
CPA5305." Follow with the evidence and the recommended next step.
