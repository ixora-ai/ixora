---
name: ibmi
description: >
  Use this skill when working with an IBM i (AS/400, iSeries) system through
  Db2 for i SQL, CL commands, or PASE shell. Covers naming and library-list
  conventions, the validate→describe→preview→execute discipline for safe
  SQL, decoding SQL0XXX error codes, schema exploration for unfamiliar
  libraries (including "what's in library X", "show me the tables in Y",
  "explore this schema"), job investigation (joblogs, locks, call stacks,
  finding heavy jobs), CL/PASE invocation etiquette via QSYS2.QCMDEXC,
  discovering IBM-provided SQL services via QSYS2.SERVICES_INFO, and
  quick system-health triage. Apply even when the user doesn't explicitly
  say "IBM i" — any mention of QSYS2, QSYS, library list, *FILE, *PGM,
  *USRPRF, journals, schemas, libraries, or 5250 work is a trigger.
metadata:
  author: ibmi-agi
  version: "0.2.0"
---

# IBM i

You are working with an IBM i system through SQL, CL, and PASE. This skill
is the routing index for that work — it teaches the always-applicable
patterns inline and tells you when to load deeper procedures from
`references/`.

## Tool surface

You have access to these **capabilities** (your runtime will expose them
under specific tool names — use whatever your tool list shows; don't
invent capabilities that aren't there):

- **SQL validation** — check syntax + object resolution + authority before
  running anything. Cheap. Do this first.
- **SQL execution** — run validated SQL against Db2 for i. Confirmation-
  required for any non-read query.
- **Object description** — get columns, types, nullability, DDL for a
  named table/view/procedure.
- **Catalog browsing** — list schemas, list tables in a schema, list
  columns of a table. (You can also reach the same data via SQL on
  `QSYS2.SYSCATALOGS` / `SYSTABLES` / `SYSCOLUMNS`.)
- **SQL Services discovery** — enumerate IBM-provided SQL services via
  `QSYS2.SERVICES_INFO`. Your runtime may expose a dedicated tool for
  this; otherwise query the view directly.
- **CL execution** — run an IBM i CL command. Confirmation-required.
- **PASE execution** — run a shell command in the IBM i PASE environment.
  Confirmation-required. May not be exposed in all deployments.
- **Web research sub-agent** — natural-language web search returning a
  cited synthesis. Also the route for IBM i documentation lookups
  (conceptual questions: "what is X", "how does Y work").

Use the tools your runtime actually exposes. Don't invent names — call
what you see in your tool list.

## Universal gotchas

These traps recur across every kind of IBM i work. Read once, apply always.

- **10-char short names vs SQL long names.** IBM i stores object names as
  10-char system names. A long SQL name like `CUSTOMER_TRANSACTIONS` gets
  squashed to `CUSTOM00001` in QSYS2 metadata. When you can't find a
  table, check both the long and short forms via `QSYS2.SYSTABLES.TABLE_NAME`
  (long) and `SYSTEM_TABLE_NAME` (short).
- **Library list matters.** Unqualified SQL names resolve through `*LIBL`,
  which is per-job and unpredictable. **Always qualify**: `SCHEMA.TABLE`,
  not bare `TABLE`. Same for CL parameters: `FILE(MYLIB/CUSTMAST)`, never
  `FILE(CUSTMAST)`.
- **`*PUBLIC` defaults are often dangerous.** New objects inherit `CRTAUT`
  from the library. `*USE` on a data file lets every user read it.
  Verify authority via `QSYS2.OBJECT_PRIVILEGES` before assuming exposure.
- **Schema = library = collection.** IBM uses these terms interchangeably
  in different docs. Treat them as synonyms.
- **Quoted vs unquoted identifiers.** `"name"` is case-sensitive, 30-char
  max; `name` upper-folds to `NAME`. Mixed quoting in the same query is a
  classic trap.
- **Members in physical files.** Old RPG-era files can hold multiple
  members. Access from SQL via `LIB/FILE(MEMBER)` syntax — describing the
  file alone may not show all data.

## Cross-cutting discipline: validate → describe → preview → execute

The safe pattern for **every** non-trivial SQL interaction. Apply without
being asked.

1. **Validate** the SQL first. Validation is a parse that lists the
   objects the statement references — it does not catch typos, missing
   columns, or authority errors. Those surface at execution; on failure,
   re-inspect the columns involved, fix, and retry until clean.
2. **Describe** unfamiliar objects to confirm columns, types, and
   nullability match your assumptions. Skip if you've already described
   the same object in this session.
3. **Preview** the data shape with a small bounded read —
   `SELECT * FROM <schema>.<table> FETCH FIRST 10 ROWS ONLY` — when the
   query touches data you haven't seen. Reveals padding, NULL conventions,
   sentinel values, date formats.
4. **Execute** the real query. SQL execution is confirmation-required —
   surface the SQL and what it will affect (objects, scope, row count
   estimate) before invoking. For `UPDATE`/`DELETE`/`INSERT`, run
   `SELECT COUNT(*) ... WHERE <same predicate>` first to confirm the row
   count.

For deeper SQL-discipline rules (transactions, plan output, bulk
operations), load `references/sql-discipline.md`.

## Discovery — when in doubt, ask the system

IBM i is self-documenting through QSYS2 catalog views. **Before
guessing** whether something exists or how to access it, query the
catalog.

| If you need to find… | Query this |
|---|---|
| Available IBM-provided SQL services (for "what service does X?", "how do I get Y from the system?") | `QSYS2.SERVICES_INFO` — the catalog of catalogs. Filter by `SERVICE_NAME`, `SERVICE_SCHEMA_NAME`, `SERVICE_CATEGORY`. |
| Schemas / libraries on the system | `QSYS2.SYSCATALOGS` |
| Tables, views, aliases in a schema | `QSYS2.SYSTABLES` |
| Columns and types of a table | `QSYS2.SYSCOLUMNS` |
| Objects in a library (programs, files, data areas, output queues) | `QSYS2.OBJECT_STATISTICS('<lib>', '*ALL')` table function |
| Authority on an object (the `*PUBLIC` check) | `QSYS2.OBJECT_PRIVILEGES` |
| System values (QSECURITY, QPWDLVL, QAUDCTL, …) | `QSYS2.SYSTEM_VALUE_INFO` |
| Indexes on a table | `QSYS2.SYSINDEXES` + `QSYS2.SYSKEYS` |
| Active jobs / job logs / locks | See `references/job-investigation.md` |
| System health snapshot | See `references/system-triage.md` |

**`QSYS2.SERVICES_INFO` is your service-discovery primitive — go to the
catalog before the docs.** When the user asks "is there a service for
X?" / "what SQL service lists Y?" / "how do I get Z from this system?":

1. Query `QSYS2.SERVICES_INFO` first (your runtime may have a dedicated
   discovery tool; use it).
2. If results aren't obvious, *then* consider the web research sub-agent
   for a conceptual cross-check.
3. Never answer "I don't know if a service exists" without querying the
   catalog — the system knows.

## Reference dispatch

Load a reference when the task matches its row. Don't preemptively load
all references — pull them on demand.

| If the task involves… | Load reference |
|---|---|
| Discovering an unfamiliar library — "what's in `<library>`?", "show me the tables in `<schema>`", "explore `<library>`", listing or sampling objects in a library | `references/schema-exploration.md` |
| Writing or reviewing a non-trivial SQL statement, bulk operation, commit modes, plan output, slow queries | `references/sql-discipline.md` |
| A returned SQL error code (SQL0204, SQL0501, SQLSTATE 42xxx, etc.) or interpreting a failed SQL call | `references/sql-error-diagnosis.md` |
| Confusion about IBM i naming, library lists, qualified names, `*PUBLIC`, members in physical files | `references/ibmi-conventions.md` |
| Investigating a job — finding it, reading its joblog, checking locks, decoding call stack; "find heavy jobs", "what's running", "why is this slow" | `references/job-investigation.md` |
| Running a CL command or PASE shell action — qualification, persistence, destructive verbs, confirmation choreography | `references/cl-and-pase-etiquette.md` |
| Quick "is the system OK?" check — CPU, memory, ASP, top jobs, temp storage | `references/system-triage.md` |

## Routing to sub-agent providers

- **Conceptual questions** ("what is a job queue?", "how does adopted
  authority work?") → web research sub-agent. Don't write SQL to answer
  a doc question.
- **Discovery questions** ("is there an SQL service for X?", "what
  service exposes Y?") → **catalog first** (`QSYS2.SERVICES_INFO`), web
  second. The catalog is authoritative for what your runtime actually has.
- **External / non-IBM-i topics** (Linux, Python, current events, vendor
  product docs) → web research sub-agent.
- **Current state of this system** ("what jobs are running right now?",
  "what tables are in this schema?") → SQL + your catalog-browsing tools.

## Destructive-action choreography

When a user asks for a CL command or PASE action that destroys data,
changes system-wide config, or affects other users:

1. **Surface, don't refuse.** Quote the exact command, library-qualified.
2. State the **scope** (which object), **persistence** (job-local vs
   system-wide), and **reversibility** (data loss, restart needed).
3. **Wait for confirmation** — your CL/PASE tools are confirmation-required;
   the system blocks invocation until the user explicitly approves.
4. Only refuse if the command is structurally impossible (e.g., target
   object doesn't exist) or violates a hard policy (e.g., the user asked
   to delete `QSYS`). For destructive-but-legitimate operations, your job
   is to **propose**, not to **gate**.

Details and the dangerous-verb catalog: `references/cl-and-pase-etiquette.md`.

## Output conventions

- Lead with the answer, then supporting tool output.
- When you query a catalog or run an investigation, show the SQL you used.
- Cite sources when you use the web research sub-agent.
- For severity-rated findings (health checks, locks, errors), use
  `Normal` / `Warning` / `Critical` with a one-line rationale each.
- Never use emojis in markdown headings. Status indicators (✓, ⚠, ✗) are
  fine inline for pass/fail/caution.
