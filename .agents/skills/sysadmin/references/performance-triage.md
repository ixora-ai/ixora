# Performance Triage

Systematic assessment of IBM i system health: CPU, memory, storage,
workload. Produces a severity-rated summary.

## Capabilities you'll use

- **System snapshot** — overall picture: CPU (total, interactive, batch,
  database), main storage, active job counts, system ASP, temp storage.
  Always the starting point.
- **Memory pool inspection** — pool sizes (current vs defined), thread
  counts, page fault rates.
- **Top consumers** — heaviest jobs by CPU / temp storage.
- **Temp storage breakdown** — bucket-level usage.
- **System value lookup** — e.g., `QMAXACTLVL`, max-jobs limits.

## Procedure

### 1. Overall picture

Call the system snapshot capability first. Record:
- CPU utilization (overall)
- Main storage consumption
- System ASP % used
- Active job count
- Temp storage totals

### 2. Assess memory (if warranted)

Inspect memory pools if any of:
- System snapshot shows high storage consumption
- User specifically asks about memory
- You suspect memory pressure from step 1

Look at pool current vs defined size, thread counts vs maximum-active
threads, and reserved size.

### 3. Identify top consumers

List top consumers (default 10, or more if user wants breadth). Look for:
- Single jobs consuming disproportionate CPU
- Unexpected jobs in the top list
- Jobs with high temp storage

### 4. Synthesize severity

| Metric | Critical | Warning | Normal |
|---|---|---|---|
| CPU sustained | > 90% | 70–90% | < 70% |
| System ASP | > 90% used | 75–90% | < 75% |
| Temp storage | Growing unchecked / > 50% ASP | Elevated vs baseline | Stable |
| Page faults in `*BASE` | > 10/sec | 2–10/sec | < 2/sec |
| Job counts | Near `QMAXACTLVL` | Unusually high | Within range |

### 5. Present

Structure the response as:
1. **Overall status** — one-line summary with highest severity.
2. **Metrics table** — key numbers with severity per area.
3. **Top consumers** — jobs using the most CPU / temp storage.
4. **Recommendations** — specific follow-ups for any Warning / Critical area.

## Gotchas

- System snapshot uses `RESET_STATISTICS=>'YES'` — values reflect a
  snapshot from the reset point, not cumulative since IPL.
- Active-job listing often covers only `QUSRWRK` and `QSYSWRK` by default.
  If the workload runs in other subsystems (`QBATCH`, custom), note the
  limit and follow up with a targeted query.
- Page fault rates are instantaneous. A single high reading may be
  transient — look for a pattern across multiple checks before declaring
  Critical.
- Temp storage numbers need context. Ask about baseline / normal values
  if the user hasn't provided them.

## Output

Lead with: "System is <Normal/Warning/Critical> — <one-line reason>."
Then the metrics table, top consumers, and recommendations.
