---
name: troubleshooting
description: >
  Iterative troubleshooting procedure for IBM i problems. Load when the user
  reports something is wrong, slow, hung, locked, or failing -- including
  object lock conflicts, hung jobs, high CPU, job errors, or unexpected
  system behavior.
---

# Troubleshooting Procedure

Iterative discovery workflow for diagnosing IBM i problems. Follows a
broad-to-narrow approach: get the big picture, isolate the problem, dig into
specifics, cross-reference findings, research unknowns, then recommend fixes.

## Quick Dispatch

| Problem Type | Start With | Then Use |
|--------------|-----------|----------|
| Object locked / record lock | `object_lock_info` | `job_info`, `stack_info` |
| Hung or long-running job | `job_info` | `stack_info`, `joblog_info` |
| High CPU / slow system | `system_status` | `active_job_info`, `job_info` |
| Job errors / failures | `joblog_info` | `sqlstate_info`, `sqlcode_info` |
| Unknown error message | `sqlstate_info` / `sqlcode_info` | `web_search_exa` |
| "Something is wrong" (vague) | `system_status` | `job_info`, `joblog_info` |

## Procedure

### Step 1: Start broad

Establish the current state. Choose based on what the user describes:

- **Vague / general complaint**: Call `system_status` for the overall picture.
  Look for abnormal CPU, ASP usage, temp storage, or job counts.
- **Specific job problem**: Call `job_info` filtered by the user or job name.
  Check job status, CPU time, temp storage, and function.
- **Specific object problem**: Call `object_lock_info` with the object name
  to see who holds locks.

### Step 2: Narrow down

Identify the specific job, object, or subsystem causing the issue:

- From `system_status`: If CPU is high, call `active_job_info` to find the
  top consumers. Note the job names.
- From `job_info`: Identify the problematic job(s) by status, CPU time, or
  function. Note the qualified job name (number/user/name).
- From `object_lock_info`: Identify which job(s) hold the conflicting lock.
  Note lock type, state, and the holding job name.

### Step 3: Dig deeper

Get detailed information on the identified job or error:

- **Call stack**: Use `stack_info` with the qualified job name to see what
  program/procedure the job is executing. This is equivalent to DSPJOB
  option 11 and reveals where a job is stuck.
- **Job log**: Use `joblog_info` with the qualified job name to see recent
  messages. Filter by `message_type_filter => 'ESCAPE'` to find errors, or
  `'DIAGNOSTIC'` for diagnostic messages.
- **System values**: Use `system_value_lookup` if the issue may relate to
  system configuration (e.g., `'%LMT%'` for limits, `'%LOG%'` for logging).

### Step 4: Cross-reference

Combine findings from multiple tools to build the full picture:

- A locked object + the holding job's call stack = understanding WHY the lock
  is held (which program, which procedure).
- A hung job's call stack + its job log = understanding what it was doing when
  it stopped progressing.
- High CPU job + its job log = understanding whether the CPU usage is normal
  workload or a runaway process.

### Step 5: Research unknowns

If you encounter unfamiliar error messages, message IDs, or behaviors:

- **SQL errors**: Use `sqlstate_info` and `sqlcode_info` to decode (see the
  sql-error-diagnosis skill for the full procedure).
- **IBM i messages**: Use `web_search_exa` to search for the message ID
  (e.g., "CPF5009 IBM i") in IBM Knowledge Center and community forums.
- **Unfamiliar programs**: Use `web_search_exa` to research the program name
  from the call stack if it's an IBM-supplied program you don't recognize.

### Step 6: Recommend

Provide actionable recommendations:

- **Specific CL commands** the admin can run to resolve the issue (e.g.,
  `ENDJOB JOB(number/user/name) OPTION(*IMMED)` for a hung job).
- **System value changes** if configuration is the root cause.
- **Follow-up monitoring** steps to confirm the fix worked.
- **Escalation path** if the issue requires IBM support or further
  investigation beyond available tools.

Always explain the root cause before the fix. The admin needs to understand
WHY, not just WHAT to do.

## Common Investigation Patterns

### Lock Investigation

1. `object_lock_info` with the object name -- identify holding job(s)
2. `stack_info` on the holding job -- see what program holds the lock
3. `joblog_info` on the holding job -- check for errors or waits
4. Recommend: wait for natural release, or `ENDJOB` if the job is stuck
   (requires user confirmation)

### Hung Job

1. `job_info` filtered by user or subsystem -- find the job, check status
2. `stack_info` on the job -- see where it's stuck (program, procedure)
3. `joblog_info` on the job -- look for the last activity and any errors
4. Recommend: based on call stack position (waiting for input? lock wait?
   infinite loop?)

### High CPU Diagnosis

1. `system_status` -- confirm CPU is elevated
2. `active_job_info` -- identify top consumers
3. `job_info` for the top consumer(s) -- get job details
4. `stack_info` on suspicious jobs -- see what they're executing
5. Recommend: normal workload vs. runaway process, actions per case

### Error Diagnosis

1. `joblog_info` with the job name -- find the error messages
2. `sqlstate_info` / `sqlcode_info` if SQL-related
3. `web_search_exa` for unfamiliar message IDs
4. Recommend: fix based on error cause

## Critical Gotchas

- `object_lock_info` MUST be filtered by object name. Never call it without
  a WHERE clause -- it will scan the entire system and consume excessive
  resources.
- Qualified job names use the format `number/user/name` (e.g.,
  `'123456/MYUSER/MYJOB'`). Get the exact name from `job_info` or
  `object_lock_info` before passing to `stack_info` or `joblog_info`.
- `stack_info` only works on active jobs. If the job has ended, the call
  stack is gone -- use `joblog_info` instead to see its final messages.
- Before recommending `ENDJOB`, always confirm with the user. `OPTION(*IMMED)`
  does not allow the job to clean up and can leave locks or partial
  transactions.
