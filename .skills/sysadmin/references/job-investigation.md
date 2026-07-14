# Job Investigation

Iterative discovery for "find this job", "why is it slow", "what's
hung", "who holds this lock", "what errored". Broad → narrow → deep
→ recommend.

## Capabilities you'll use

- **System snapshot** — confirm whether the problem is system-wide or
  job-local.
- **Active job listing / inspection** — find the job, capture its
  qualified name (`number/user/name`).
- **Lock inspection** — who holds locks on an object. Must be filtered.
- **Call stack inspection** — what an active job is currently executing.
- **Job log inspection** — recent messages for a qualified job.
- **System value lookup** — when configuration may be the cause.

## Common patterns

### Lock investigation

1. Inspect locks on the object (filtered by object name) — identify
   holding job(s).
2. Get the call stack of the holder — see which program holds the lock.
3. Read the job log of the holder — check for errors or waits.
4. Recommend: wait for natural release, or `ENDJOB` if stuck (prefer
   `OPTION(*CNTRLD)` first; let the runtime gate confirm).

### Hung job

1. List active jobs filtered by user / subsystem — find the job, note status.
2. Inspect its call stack — see where it's stuck (program, procedure).
3. Read its job log — look for last activity and any errors.
4. Recommend per call-stack position: waiting for input? lock wait?
   infinite loop? Each implies a different fix.

### High-CPU diagnosis

1. System snapshot — confirm CPU is elevated.
2. List top consumers — capture qualified job names.
3. Inspect top consumers individually — get details on the worst one(s).
4. Call stack on suspicious jobs — see what they're executing.
5. Decide: normal workload vs runaway process. Recommend the appropriate
   action.

### Error diagnosis

1. Read the job log filtered to `ESCAPE` (or all messages if needed) —
   find the error messages.
2. If SQL-related, decode with the SQL error tools (see
   `error-diagnosis.md`).
3. If an unfamiliar IBM i message ID (e.g., `CPF5009`), use the IBM i
   docs sub-agent first, web second.
4. Recommend the fix based on the root cause.

## Cross-reference

Combine findings from multiple tools — that's where the story comes
from:

- Locked object + holder's call stack = WHY the lock is held
  (which program, which procedure).
- Hung job's call stack + its job log = what it was doing when it
  stopped progressing.
- High CPU job + its job log = is the CPU usage normal workload or a
  runaway process?

## Gotchas

- Qualified job names are `number/user/name`. Get the exact form from
  the job-inspection tool before passing to call-stack or job-log tools.
- Lock-inspection without an object filter is a system-wide scan —
  never do that.
- Call stacks vanish when the job ends. For ended jobs, the job log is
  your only post-mortem source.
- `ENDJOB OPTION(*IMMED)` does not let the job clean up — prefer
  `*CNTRLD` first.

## Output

Lead with: "Found job `123456/USER/JOB` — <status>, holds lock on X /
stuck at procedure Y / errored with SQLSTATE Z." Then supporting tool
output and the recommended next action.
