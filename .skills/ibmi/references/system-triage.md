# System triage

A quick read of system health with a severity per area. For a deep
performance investigation (plan cache, Collection Services history), say
so and suggest the Sys Admin agent or a dedicated review.

## What to check

Pick the areas the question needs; "is the system OK?" covers all five.

| Area | Default source | Look at |
|---|---|---|
| CPU and load | `QSYS2.SYSTEM_STATUS` (or the `get_system_status_detail` catalog tool) | `AVERAGE_CPU_UTILIZATION`, `ELAPSED_CPU_USED`, `TOTAL_JOBS_IN_SYSTEM` against `MAXIMUM_JOBS_IN_SYSTEM` |
| Memory pools | `QSYS2.MEMORY_POOL_INFO` | `ELAPSED_TOTAL_FAULTS`, `CURRENT_INELIGIBLE_THREADS` |
| Disk | `SYSTEM_ASP_USED` from `SYSTEM_STATUS`; `QSYS2.ASP_INFO` for every ASP | Percent used compared with `STORAGE_THRESHOLD_PERCENTAGE` |
| Top jobs | `QSYS2.ACTIVE_JOB_INFO` | CPU, status, temporary storage |
| Temporary storage | `QSYS2.SYSTMPSTG`; `CURRENT_TEMPORARY_STORAGE` in `SYSTEM_STATUS` | Growth, peak versus current |

`ASP_INFO` has no percent-used column; compute it:

```sql
SELECT ASP_NUMBER, ASP_TYPE, ASP_STATE, STORAGE_THRESHOLD_PERCENTAGE,
       DECIMAL((TOTAL_CAPACITY - TOTAL_CAPACITY_AVAILABLE) * 100.0
               / NULLIF(TOTAL_CAPACITY, 0), 5, 2) AS USED_PERCENT
FROM QSYS2.ASP_INFO
```

ASP 1 is the system ASP (`ASP_TYPE = 'SYSTEM'`); ASPs 33 and up are
independent ASPs (`PRIMARY`, `SECONDARY`), which report no usage while
varied off.

## Reading the numbers

- **Elapsed figures cover a short, uncontrolled interval.** `ELAPSED_*`
  columns and `AVERAGE_CPU_UTILIZATION` measure from the job's previous
  call. On a fresh pooled job that interval is about a second, and
  `AVERAGE_CPU_UTILIZATION` and `ELAPSED_CPU_PERCENTAGE` can read 0.
  Take a second reading a few seconds later; it is comparable only when
  `meta.job` shows the same job.
- **`CPU_TIME` is cumulative since the job started**, so long-running
  server jobs top a ranking by it. Rank by `ELAPSED_CPU_PERCENTAGE` from
  a second reading to see what is busy now.
- **Activity-level pressure shows as `CURRENT_INELIGIBLE_THREADS` above
  zero**, not as `CURRENT_THREADS` near `MAXIMUM_ACTIVE_THREADS`. A busy
  `*BASE` pool can show more current threads than its maximum.
- **Faulting has no universal threshold.** Compare pools with each other
  and with earlier readings; sustained growth matters more than one high
  value, and faulting after a large job starts is normal.
- **`SYSTMPSTG` job rows carry the short job name.** Build the qualified
  name from `JOB_NUMBER`, `JOB_USER_NAME` and `JOB_NAME`.
- **Unfiltered `ACTIVE_JOB_INFO` is expensive.** Keep `DETAILED_INFO` at
  its default for a system-wide ranking, and ask for `'ALL'` only for the
  few jobs you drill into.

## Severity

| Area | Critical | Warning |
|---|---|---|
| CPU, sustained over two readings | 90% or more | 70% to 90% |
| ASP use | At or above `STORAGE_THRESHOLD_PERCENTAGE` (90 by default) | Within 10 points of it |
| Jobs | Many jobs in `LCKW` blocking work; `TOTAL_JOBS_IN_SYSTEM` near `MAXIMUM_JOBS_IN_SYSTEM` | A single job above 50% CPU; jobs in `MSGW` |
| Memory | Ineligible threads that persist | Faulting rising across readings |
| Temporary storage | Growth that continues across readings | Peak far above current |

The overall verdict is the worst area, raised to Critical when several
related areas are at Warning (for example CPU, faulting and temporary
storage together).

## Output

```text
Verdict: Warning

CPU           Normal   38% average over two readings
Memory        Warning  *BASE faulting rising; no ineligible threads
Disk          Normal   system ASP 67% (threshold 90%)
Top jobs      Normal   nothing above 15% CPU
Temp storage  Normal   largest job 240 MB, stable

Next: find the jobs driving *BASE faulting (job-investigation.md).
```
