# Performance triage

A severity-rated read of CPU, memory, disk, workload and temporary
storage. Cover the areas the question needs; a general "is it healthy?"
covers all of them.

## Sources

| Area | Tool | Notes |
|---|---|---|
| CPU, jobs, system ASP, temporary storage | `system_status` | `AVERAGE_CPU_UTILIZATION`, `SYSTEM_ASP_USED`, `CURRENT_TEMPORARY_STORAGE`, `TOTAL_JOBS_IN_SYSTEM` against `MAXIMUM_JOBS_IN_SYSTEM` |
| System CPU averages | `system_activity` | One row: average, minimum and maximum utilization |
| Memory pools | `memory_pools` for sizes; `QSYS2.MEMORY_POOL_INFO` for `ELAPSED_TOTAL_FAULTS` and `CURRENT_INELIGIBLE_THREADS` | |
| Workload | `list_active_jobs`, `list_subsystems` | |
| Temporary storage by job | `get_temp_storage` | `temp_storage_buckets` for system buckets |
| Every ASP | `QSYS2.ASP_INFO` | Compute percent used; see below |
| Activity limits | `system_values` (`QMAXACTLVL`, `QBASACTLVL`) | |

```sql
SELECT ASP_NUMBER, ASP_TYPE, ASP_STATE, STORAGE_THRESHOLD_PERCENTAGE,
       DECIMAL((TOTAL_CAPACITY - TOTAL_CAPACITY_AVAILABLE) * 100.0
               / NULLIF(TOTAL_CAPACITY, 0), 5, 2) AS USED_PERCENT
FROM QSYS2.ASP_INFO
```

ASP 1 has `ASP_TYPE = 'SYSTEM'`; independent ASPs (33 and up) report no
usage while varied off.

## Reading the numbers

- Pressure on activity levels shows as `CURRENT_INELIGIBLE_THREADS` above
  zero. `CURRENT_THREADS` can exceed `MAXIMUM_ACTIVE_THREADS` on a healthy
  `*BASE` pool.
- Faulting has no universal threshold. Compare pools with each other and
  across readings; a burst when a large job starts is normal.
- Temporary storage needs a baseline. Peak far above current means a past
  spike; current rising across readings means an active leak or a large
  query. Ask the user what is normal when nothing else says.

## Severity

| Area | Critical | Warning |
|---|---|---|
| CPU, over two readings | 90% or more | 70% to 90% |
| ASP use | At or above `STORAGE_THRESHOLD_PERCENTAGE` (90 by default) | Within 10 points of it |
| Jobs | `TOTAL_JOBS_IN_SYSTEM` near `MAXIMUM_JOBS_IN_SYSTEM`; lock waits blocking user work | One job above 50% CPU; jobs in `MSGW` |
| Memory | Ineligible threads that persist | Faulting rising across readings |
| Temporary storage | Growth continuing across readings | Peak far above current, or well above the user's baseline |

The overall status is the worst area, raised to Critical when related
areas are all at Warning (CPU, faulting and temporary storage together).

## Output

```text
System is Warning: *BASE faulting is rising and one batch job holds 62% CPU.

| Area         | Status   | Reading                               |
|--------------|----------|---------------------------------------|
| CPU          | Warning  | 78% and 81% over two readings         |
| System ASP   | Normal   | 67% used, threshold 90%               |
| Memory       | Warning  | *BASE faults up 40% between readings  |
| Temp storage | Normal   | 3.1 GB, stable                        |

Top consumers: 123456/DEVUSER/ORDUPD (62%), ...
Recommendations: ...
```
