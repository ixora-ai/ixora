---
name: health-check
description: >
  System health assessment procedure. Load when the user asks about system
  health, performance overview, CPU usage, memory pressure, "how is the
  system doing?", or wants a morning health check.
---

# Health Check Procedure

Systematic assessment of IBM i system health using performance and daily health
tools. Produces a severity-rated summary across CPU, memory, storage, and
workload.

## Quick Dispatch

| Question | Tool | Toolset |
|----------|------|---------|
| Overall system health / CPU / ASP / job counts | `system_status` | performance |
| Memory pool sizing, threads, faulting | `memory_pools` | performance |
| Top CPU-consuming jobs | `active_job_info` | performance |
| Current system activity snapshot | `system_activity` | performance |
| Temp storage usage by bucket | `temp_storage_buckets` | performance |
| Job log messages for a specific job | `joblog_info` | daily_health |
| System value settings | `system_value_lookup` | daily_health |

## Procedure

### Step 1: Get the overall picture

Call `system_status` first. This is always the starting point. It returns CPU
utilization (total, interactive, batch, database), main storage usage, active
job counts, system ASP capacity, and temp storage totals.

Record the key metrics for severity assessment in Step 4.

### Step 2: Assess memory (if warranted)

Call `memory_pools` if any of these are true:
- System status shows high main storage consumption
- User specifically asks about memory
- You suspect memory pressure from the overall picture

Review pool sizes (CURRENT_SIZE vs DEFINED_SIZE), thread counts
(CURRENT_THREADS vs MAXIMUM_ACTIVE_THREADS), and reserved size.

### Step 3: Identify top consumers

Call `active_job_info` to find the top CPU-consuming jobs in QUSRWRK and
QSYSWRK subsystems. Use the default limit of 10, or increase if the user
wants a broader view.

Look for:
- Any single job consuming disproportionate CPU
- Unexpected jobs in the top consumers list
- Jobs with high temp storage usage

### Step 4: Synthesize and rate severity

Rate each metric area using these thresholds:

**CPU Utilization**
| Threshold | Severity |
|-----------|----------|
| > 90% sustained | Critical |
| 70-90% | Warning |
| < 70% | Normal |

**System ASP (disk)**
| Threshold | Severity |
|-----------|----------|
| > 90% used | Critical |
| 75-90% used | Warning |
| < 75% used | Normal |

**Temp Storage**
| Threshold | Severity |
|-----------|----------|
| Growing unchecked or > 50% of ASP | Critical |
| Elevated vs. normal baseline | Warning |
| Stable, within expected range | Normal |

**Memory Pools**
| Indicator | Severity |
|-----------|----------|
| High page fault rate (> 10 faults/sec in *BASE) | Critical |
| Elevated faults (2-10/sec) or pools near max threads | Warning |
| Low faults, adequate sizing | Normal |

**Job Counts**
| Indicator | Severity |
|-----------|----------|
| Jobs approaching MAXJOBS system value | Critical |
| Unusually high vs. normal workload | Warning |
| Within expected range | Normal |

### Step 5: Present findings

Structure the response as:
1. **Overall status** -- one-line summary with highest severity
2. **Metrics table** -- key numbers with severity ratings per area
3. **Top consumers** -- jobs using the most CPU
4. **Recommendations** -- specific follow-up actions if any area is Warning or Critical

## Critical Gotchas

- `system_status` uses `RESET_STATISTICS=>'YES'` -- values reflect a snapshot
  from the reset point, not cumulative since IPL.
- `active_job_info` only covers QUSRWRK and QSYSWRK subsystems by default.
  If the user's workload runs in other subsystems (e.g., QBATCH, custom
  subsystems), note this limitation and suggest ad-hoc SQL if needed.
- Memory pool faulting rates are instantaneous. A single high reading may be
  transient -- look for patterns across multiple checks before declaring Critical.
- Temp storage numbers need context. Ask about baseline or normal values if
  the user hasn't provided them.
