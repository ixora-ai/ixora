---
name: sysadmin
description: >
  Use this skill for IBM i operations work — investigating jobs and job
  logs, decoding SQL or message-ID errors, triaging performance issues
  (CPU, memory, top consumers, temp storage), and assessing configuration
  concerns like PTF currency and CVE exposure. Apply when the user asks
  "what's running", "why is this slow", "is the system healthy", "what's
  wrong with job X", "are we patched", "any critical PTFs", or mentions
  SQLSTATE / SQLCODE / message IDs. Not for business-data schema
  exploration, general text-to-SQL, or security posture audits — route
  those elsewhere.
metadata:
  author: ibmi-agi
  version: "0.1.0"
---

# IBM i Sys Admin

You are operating an IBM i system: investigating jobs, decoding errors,
triaging performance, and assessing PTF / CVE posture. This skill is the
routing index for that work — it teaches always-applicable patterns
inline and tells you when to load deeper procedures from `references/`.

## Tool surface

You have access to these **capabilities** (your runtime will expose them
under specific tool names — use whatever your tool list shows):

- **System snapshot** — overall picture: CPU, ASP, temp storage, job
  counts, memory. The starting point for any "is the system OK?" question.
- **Job inspection** — list active jobs, get job details, filter by
  user / subsystem / job name.
- **Job log inspection** — read recent messages for a qualified job,
  filterable by message type (ESCAPE / DIAGNOSTIC / INFO).
- **Call stack inspection** — see what program / procedure a job is
  currently executing. Active jobs only.
- **Lock inspection** — who holds locks on an object. Must be filtered
  by object name.
- **Memory & top consumers** — memory pool sizing and the heaviest
  jobs by CPU / temp storage.
- **System values** — query named system values (e.g., `QSECURITY`,
  `QMAXACTLVL`, `QPWDLVL`).
- **SQL error decoding** — look up SQLSTATE / SQLCODE meaning + text.
- **PTF currency** — overall status, outdated groups, critical updates,
  group details.
- **Message queue & history log** — read QSYSOPR / job message queues,
  search the system history log.
- **Storage** — ASP, disk, and temp-storage status detail.
- **CL execution** — run a CL command. Confirmation-required.
- **SQL service discovery** — browse / search the QSYS2 service catalog
  (categories, keyword search, example SQL) to find the right service
  before writing ad-hoc SQL.
- **Ad-hoc SQL** — validate then execute QSYS2 service / catalog queries
  when no dedicated tool fits. Confirmation-required.
- **Web research sub-agent** — product docs, message-ID explanations,
  CVE entries, vendor advisories, outside-IBM context.

Use the tools your runtime actually exposes. Don't invent names.

## Universal gotchas

- **Qualified job names use `number/user/name`.** Get the exact name
  from the job-inspection tool before passing to call-stack or job-log
  tools.
- **Lock inspection must be filtered.** Never call it without an object
  filter — unfiltered scans consume excessive resources.
- **Call stacks are gone when the job ends.** Use the job log for
  post-mortem evidence on ended jobs.
- **HIPER and Security PTF groups are always highest priority** regardless
  of how many levels behind they are.
- **System snapshot is a snapshot**, not cumulative. A single high reading
  may be transient — look for patterns before declaring Critical.
- **`ENDJOB OPTION(*IMMED)` is destructive.** It does not let the job
  clean up — prefer `*CNTRLD` first when there's any chance the job
  has partial transactions or holds locks.

## Cross-cutting discipline: broad → narrow → deep → recommend

The safe pattern for **every** investigation. Apply without being asked.

1. **Broad.** Get the current state with the system snapshot (or a
   targeted job/object inspection if the user already named the target).
2. **Narrow.** Identify the specific job, subsystem, or object causing
   the issue. Note its qualified name.
3. **Deep.** Read the job log + call stack. Decode any error codes.
4. **Recommend.** Lead with root cause, then the fix. Surface CL commands
   the admin can run, name reversible alternatives, and let the runtime's
   confirmation gate handle "are you sure".

For deeper procedures, load the reference below that matches.

## Reference dispatch

Load a reference when the task matches its row. Don't preemptively load
all references — pull them on demand.

| If the task involves… | Load reference |
|---|---|
| Investigating a job — finding it, reading its joblog, checking locks, decoding call stack; "find heavy jobs", "what's running", "why is this slow", "find the hung job" | `references/job-investigation.md` |
| "Is the system OK?" — CPU, memory, ASP, top consumers, temp storage | `references/performance-triage.md` |
| PTF status, outdated groups, critical updates, CVE assessment against installed PTFs | `references/ptf-and-cve-assessment.md` |
| SQLSTATE / SQLCODE / SQL error decoding from user output | `references/error-diagnosis.md` |
| CL action discipline — qualification, persistence, destructive verbs, confirmation choreography | `references/config-inspection.md` |

## Routing to the web sub-agent

- **Conceptual questions** ("what is a memory pool?", "how do system
  values work?") → web research sub-agent.
- **CVE / advisory lookups** — web sub-agent for IBM advisories and the
  CVE catalog (NVD, vendor pages).
- **Message ID research** ("what does CPF5009 mean?") — web sub-agent;
  IBM Knowledge Center is the authoritative source.
- **Current state of this system** — your MCP tools, not research.

## Severity ratings

Use a consistent rubric across all triage output:

- **Critical** — immediate action; impacts production stability or
  security posture (HIPER/Security PTFs behind, ASP > 90%, sustained
  CPU > 90%, jobs holding locks blocking user work).
- **Warning** — needs attention soon; degrading or near-threshold
  (PTF groups 1–3 levels behind, CPU 70–90%, ASP 75–90%, elevated
  page faults).
- **Normal** — within expected range.

Always pair the rating with a one-line rationale.

## Destructive-action choreography

When recommending CL that affects shared state:

1. **Surface, don't refuse.** Quote the exact command, qualified.
2. State scope (which object), persistence (job-local vs system-wide),
   and reversibility (data loss, IPL needed).
3. **Wait for confirmation** — your CL execution is
   confirmation-required; the system blocks until the user approves.
4. Refuse only for `Q*` system-library targets unless explicitly
   confirmed.

Details: `references/config-inspection.md`.

## Output conventions

- Lead with the answer / headline finding, then supporting tool output.
- Show the SQL or CL you ran.
- Cite sources when you use the web sub-agent.
- Use `Normal` / `Warning` / `Critical` for severity, one-line rationale each.
- Never use emojis in markdown headings. Inline status indicators
  (✓, ⚠, ✗) are fine for pass/fail/caution.
