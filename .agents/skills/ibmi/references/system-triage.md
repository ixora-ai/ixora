# System triage

The 5-thing health quick-look. Load when the user asks "is the system OK?",
"how's it doing?", or wants a fast read on system state before drilling into
a specific issue.

This is the generalist version — sufficient for a quick assessment with
severity flags. For deep performance analysis (database monitors, MTI
strategy, plan-cache tuning), suggest the user explicitly request a
performance investigation rather than expanding the triage here.

## The 5 checks

Run them in order. Each maps to a single QSYS2 service. Report a
severity rating (`Normal` / `Warning` / `Critical`) per check with a
one-line rationale.

### 1. CPU and overall load

```sql
SELECT TOTAL_CPU_TIME, ELAPSED_CPU_USED, AVERAGE_CPU_UTILIZATION,
       ELAPSED_CPU_SHARED, SYSTEM_ASP_USED, MAIN_STORAGE_SIZE,
       ACTIVE_JOBS_IN_SYSTEM, TOTAL_JOBS_IN_SYSTEM
FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'NO',
                                DETAILED_INFO => 'ALL'));
```

Thresholds (rule of thumb for general-purpose systems):
- `AVERAGE_CPU_UTILIZATION` ≥ 90% sustained → **Critical**
- ≥ 75% sustained → **Warning**
- `SYSTEM_ASP_USED` ≥ 90% → **Critical** (system ASP near full)
- ≥ 80% → **Warning**

`ELAPSED_CPU_SHARED` matters for partitioned systems — high values mean
neighboring LPARs are competing for shared cores.

### 2. Memory pool faulting

Faulting (page faults / second) is the most reliable indicator of memory
pressure on IBM i. Each memory pool faults independently.

```sql
SELECT POOL_NAME, CURRENT_SIZE, RESERVED_SIZE,
       ELAPSED_DATABASE_FAULTS, ELAPSED_NON_DATABASE_FAULTS,
       MAXIMUM_ACTIVE_THREADS, CURRENT_THREADS
FROM QSYS2.MEMORY_POOL_INFO
ORDER BY ELAPSED_DATABASE_FAULTS + ELAPSED_NON_DATABASE_FAULTS DESC;
```

The `ELAPSED_*` columns return zero on the first reference in a
connection — they're "since last collection" deltas. Run the query
twice with a short pause to get meaningful values, or read
`TOTAL_*_FAULTS` for cumulative.

Per-pool guidance (faults / second, rough):
- `*MACHINE` (pool 1): typically < 10 faults/sec. > 50 → **Critical**.
- `*BASE` (pool 2): 50-200 normal; > 1000 sustained → **Warning**.
- `*INTERACT` / `*SPOOL`: variable by workload; spikes during heavy
  printing are normal.
- Custom pools (3+): depends on what runs there. Trend matters more than
  absolute number.

`CURRENT_THREADS` approaching `MAXIMUM_ACTIVE_THREADS` means jobs are
waiting on the activity limit — increase via `CHGSHRPOOL` or `CHGSBSD`.

### 3. ASP / disk

```sql
SELECT ASP_NUMBER, ASP_TYPE, ASP_STATE,
       TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE,
       DECIMAL((TOTAL_CAPACITY - TOTAL_CAPACITY_AVAILABLE) * 100.0
               / NULLIF(TOTAL_CAPACITY, 0), 5, 2) AS USED_PERCENT
FROM QSYS2.ASP_INFO;
```

`ASP_INFO` doesn't expose a usage-percent column directly — compute it
from `TOTAL_CAPACITY` and `TOTAL_CAPACITY_AVAILABLE`. Alternatively pull
`SYSTEM_ASP_USED` from `QSYS2.SYSTEM_STATUS` for the system ASP alone.

Thresholds:
- Computed used-percent ≥ 90% → **Critical** (urgent — risk of allocation
  failures)
- ≥ 80% → **Warning**

`ASP_TYPE = 'PRIMARY'` is ASP 1, the system ASP. User ASPs (2-32) are
optional. IASPs (33+) are switchable for HA/clustering. The system ASP
is the one to watch closest — running out there can crash the system.

For disk balance:
```sql
SELECT UNIT_NUMBER, UNIT_TYPE, PERCENT_USED, ELAPSED_PERCENT_BUSY,
       ELAPSED_READ_REQUESTS, ELAPSED_WRITE_REQUESTS
FROM QSYS2.SYSDISKSTAT
ORDER BY ELAPSED_PERCENT_BUSY DESC;
```

Same `ELAPSED_*` caveat as memory pools — first reference in a
connection returns zero. Use `TOTAL_READ_REQUESTS` /
`TOTAL_WRITE_REQUESTS` for cumulative.

Sustained `ELAPSED_PERCENT_BUSY > 70` on multiple units suggests I/O
bottleneck.

### 4. Top jobs by CPU

```sql
SELECT JOB_NAME, JOB_USER, SUBSYSTEM, ELAPSED_CPU_PERCENTAGE,
       ELAPSED_CPU_TIME, JOB_STATUS, FUNCTION, FUNCTION_TYPE
FROM TABLE(QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'ALL'))
ORDER BY ELAPSED_CPU_PERCENTAGE DESC
FETCH FIRST 10 ROWS ONLY;
```

Things to flag:
- A single job consuming > 50% of CPU → **Warning** (investigate further)
- Many jobs in `LCKW` (lock wait) status → **Warning** (lock contention)
- Many jobs in `MSGW` (message wait) → look for an operator message
  blocking work

Cross-reference with `references/job-investigation.md` to drill into
specific jobs.

### 5. Temporary storage

```sql
SELECT BUCKET_CURRENT_SIZE, BUCKET_PEAK_SIZE, GLOBAL_BUCKET_NAME
FROM QSYS2.SYSTMPSTG
ORDER BY BUCKET_CURRENT_SIZE DESC
FETCH FIRST 10 ROWS ONLY;
```

Temp storage growth often indicates:
- A job creating large intermediate result sets (SQL sort/join workspaces)
- A program leaking — repeated runs growing without bound
- Old job temp storage not getting cleaned up (rare; usually job-cleanup
  handles this on job end)

Thresholds aren't fixed — focus on **trend**. A bucket that's grown 10x
over the day, or a peak much higher than current, suggests something
spiked.

## Composite verdict

After running all 5, give the user one overall rating:

- **Normal** — all 5 within normal range
- **Warning** — any one check raised a Warning, none Critical
- **Critical** — any check raised Critical, OR multiple Warnings on
  related metrics (e.g., high CPU + memory pressure + temp storage growth)

Lead the response with the verdict, then the per-check findings.

## Gotchas

- **`SYSTEM_STATUS` with `RESET_STATISTICS => 'NO'`** returns cumulative
  values since the last reset. For a snapshot of *current* behavior, you
  want recent counters — call with `RESET_STATISTICS => 'YES'` only if
  you can wait 60-120 seconds and re-call. Most ad-hoc checks use `'NO'`
  and accept the cumulative view.
- **`MEMORY_POOL_INFO` `ELAPSED_*` columns return zero on first read** in
  a fresh connection — they're since-last-collection deltas. Run twice or
  use the `TOTAL_*_FAULTS` cumulative columns. For one-shot, look at
  `CURRENT_THREADS` vs `MAXIMUM_ACTIVE_THREADS` as a steadier signal.
- **`ACTIVE_JOB_INFO` is expensive without filters** (see
  `references/job-investigation.md`). For triage, `DETAILED_INFO => 'NONE'`
  is enough for a first pass; only use `'ALL'` after narrowing.
- **High CPU on idle jobs is OK.** A job in `LCKW` or `MSGW` showing high
  `ELAPSED_CPU_PERCENTAGE` is reporting historical CPU, not current. The
  current `JOB_STATUS` matters more.
- **Shared-pool faulting spikes during initial loads.** First-touch
  workloads pull pages from disk; transient faulting is normal. Worry
  about sustained patterns.

## Output

A complete triage looks like:

```
Verdict: Warning

1. CPU         | Normal  | 42% average, system ASP 67%
2. Memory      | Warning | *BASE faulting 1200/sec, ACTIVE_THREADS near max
3. ASP / disk  | Normal  | system ASP 67%, no unit > 60% busy
4. Top jobs    | Normal  | nothing above 18% CPU
5. Temp storage| Normal  | top bucket 240MB, no growth spike

Next step: investigate memory pool *BASE configuration (CHGSHRPOOL) or
identify what's driving the faulting — likely a heavy SQL workload.
Consider: `references/job-investigation.md` filtered to *BASE jobs.
```
