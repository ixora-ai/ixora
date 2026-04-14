# Domain Pitfalls — v1.1 Agent Design Experimentation

**Domain:** R&D milestone to evolve MCP-curated-tool agents into CLI-primitive + skills + harness agents on IBM i. System Health is the sandbox; IBMiShell is the candidate primitive layer; skills carry SQL-pattern procedural knowledge; harness runs side-by-side agent variants.
**Researched:** 2026-04-13
**Confidence:** HIGH on process pitfalls (direct evidence from issue #87, Anthropic tooling guidance, and Ixora codebase). MEDIUM on novel technical pitfalls (new territory — some pitfalls are predicted, not yet observed). Confidence levels are marked per pitfall.

> **North star:** "Pattern is the outcome, not the starting assumption." Every pitfall below is framed against this: what failure modes cause the milestone to commit to a pattern before the evidence demands it, or to burn the experimentation budget without producing evidence.

---

## Critical Pitfalls

Pitfalls that burn the milestone — wrong answer shipped, R&D time consumed without producing evidence, or downstream migrations blocked.

### Pitfall 1: Scope Creep Into "Migrate All Agents" Territory

**What goes wrong:** The milestone starts with "System Health as sandbox for experimentation" and by week two has quiet branches migrating Security (13→25 tools is the biggest win), DB Explorer, Text2SQL, and Work Management. The core research question — *does skills+primitives+harness actually beat curated tools for IBM i?* — never gets a clean answer because everything is half-migrated. The mental model slides from "we are running an experiment on one agent" to "we are rolling out a pattern we have already committed to."

**Why it happens:**
- Humans cannot watch a superior pattern sit unused. If System Health results look good on day 3, the urge to apply it to Security is overwhelming.
- Issue #87's "Migration Path" section literally lists "Migrate remaining agents" as step 5. The issue blurs the line between "hypothesis to test" and "plan to execute."
- `agents/security_assistant.py`, `agents/text2sql.py`, etc. sit right next to `system_health.py` in the same directory. It is one file-open away to "just try it on Security too."
- No explicit tripwire that says "stop, you are building v1.2 now."

**How to avoid:**
- **Rename the milestone in all phase docs** from "Agent Design" to "Agent Design **Experiment**" — the suffix is load-bearing.
- **Out of Scope section is already in `PROJECT.md`.** Reference it by name in every phase success criterion: "this phase does not migrate Security/Text2SQL/Work Management/DB Explorer/DB Performance/System Config — see PROJECT.md Out of Scope."
- **One-agent rule:** Only `agents/system_health.py` may be touched. Any new agent file (or change to any other existing agent) is a scope violation. CI can enforce this: a GitHub Actions check that fails if files outside an allowlist change on a v1.1 branch.
- **Experiment log as gate:** Before touching a second agent, the experiment log must have at least N documented runs (including failures) with recorded metrics. If the team cannot answer "what did we learn?" migration is premature.
- **Pattern is the outcome:** Write the v1.2 decision memo as a phase deliverable. The memo cannot be written until data exists. The memo format enforces "did the hypothesis hold?"

**Warning signs:**
- Any commit touching `security_assistant.py`, `text2sql.py`, `work_management.py`, `db_explorer.py`, `db_performance.py`, or `system_config.py` on a v1.1 branch.
- Pull requests titled "while I'm here..."
- Slack conversations of the form "let me just try this on X."
- The phrase "once we ship this, we'll..." uttered before any evaluation data exists.
- Git log shows more file modifications outside `agents/system_health.py` + `agents/tools/ibmi_cli.py` + `skills/` + `harness/` than inside.

**Phase to address:** Phase 1 (milestone scoping). Define the one-agent rule in the first phase doc. Add the CI allowlist check before any experimentation begins. Re-affirm at every `/gsd-transition`.

**Confidence:** HIGH. Scope creep is the #1 documented cause of project overrun ([Asana 2025 scope creep report](https://asana.com/resources/what-is-scope-creep): "52% of all projects fail to meet their original objectives"). The Ixora codebase layout makes this extra easy to do accidentally.

---

### Pitfall 2: Premature Commitment — Shipping The First Thing That Worked

**What goes wrong:** System Health with IBMiShell + health-check skill answers "give me a full health check" correctly on the first try. Team celebrates. The experiment is declared a success. The pattern is committed to for v1.2. Three weeks later, edge cases start surfacing: ambiguous severity thresholds, multi-system comparisons, questions about PTFs the skill never anticipated. The pattern was adopted based on a single happy-path query.

**Why it happens:**
- Positive results produce dopamine; rigor is expensive. The brain wants to ship.
- The hypothesis is stated in issue #87 as "the agent builder empirically outperforms the MCP agents" — which is a claim, not an evaluation. It feels like the conclusion is already known.
- Side-by-side comparison on one question is not an experiment, it is an anecdote.
- No pre-registered evaluation plan. The question "what would falsify the hypothesis?" is never asked.
- The `skill-creator` evaluation pattern Anthropic shipped in March 2026 ([Anthropic skill-creator evals](https://tessl.io/blog/anthropic-brings-evals-to-skill-creator-heres-why-thats-a-big-deal/)) is the current state of the art — without pre-registered eval cases, the team has no way to know whether they actually measured something.

**How to avoid:**
- **Pre-register the evaluation question set before writing any skills or tools.** A minimum of 15-20 questions covering: happy path (5), edge cases (5), failure modes (5), multi-step investigations (5). Industry mature test suites target 20-30% edge case coverage; for R&D use closer to 50% to stress-test the pattern.
- **Define "success" numerically before running.** "X% of questions produce correct SQL on first try. Y% produce correct final answer. Z% correctness gap vs current System Health is the commit threshold."
- **Require negative results.** The phase exit criterion must include: "we tried N approaches, M of them failed for these specific reasons." If the experiment log has no failures, the experiment did not happen.
- **Blind A/B comparison,** not "I think this feels better." Anthropic's skill-creator v2 uses a blind comparator sub-agent — the harness should at minimum record responses without variant labels and surface them to a human reviewer later.
- **Incorporate a "panic test":** Before committing to the pattern, hand System Health v2 a question the skills do NOT cover and see how it recovers. If it falls off a cliff, the harness is lying to you on happy-path questions.

**Warning signs:**
- Team says "it works!" after fewer than 5 evaluation runs.
- No documented failures in the experiment log after a week of work.
- Eval questions are being invented in the moment ("let me just try asking it about X") rather than drawn from a pre-registered set.
- Anyone says "the skill nailed it" without quoting the specific metric.
- Pull request message: "Looks good — shipping the new pattern to v1.2."

**Phase to address:** Phase 1 (harness scaffolding) — the evaluation question set must be a phase 1 deliverable, before the IBMiShell expansion in phase 2. Phase 4 (evaluation) enforces the numeric thresholds before phase 5 (findings capture) can begin.

**Confidence:** HIGH. This is Anthropic's own guidance — see [skill-creator 2.0 update](https://www.thetoolnerd.com/p/anthropic-skill-creator-20-update): "Each test case is a JSON file that pairs a realistic user prompt with a set of assertions." Pre-registered assertions are the defense against post-hoc rationalization.

---

### Pitfall 3: SQL Injection / Command Injection in Subprocess Calls

**What goes wrong:** `IBMiCLITools.run_sql(statement)` passes a user-supplied SQL string through `subprocess.run([IBMI_CLI, "sql", statement, ...])`. Current code passes arguments as a list (good — no shell interpretation). But the milestone adds `run_cl` and `run_pase`, and the pressure to "make it work" leads to someone writing `subprocess.run(f"ibmi cl '{command}'", shell=True)` or concatenating arguments. One `shell=True` leak and the agent runs arbitrary OS commands as the CLI's configured user — which is a full IBM i identity, often with broader authority than the agent should have.

Secondary: SQL injection is harder because the CLI's `--read-only` flag blocks DDL/DML. But `--read-only` is a flag on the Python side. If the experimentation team ever writes a branch of the CLI wrapper without it, or adds a write-capable tool for a "quick test," the read-only guardrail is gone.

Tertiary: PASE shell commands have no read-only concept. `run_pase` is fundamentally the ability to run arbitrary Unix commands on the IBM i IFS.

**Why it happens:**
- `shell=True` is tempting when you need shell features (pipes, redirects, glob).
- `run_pase` ergonomics push toward string commands because PASE commands are often multi-word with quoting.
- The CLI inherits its auth from `~/.ibmi/config.yaml`, which looks benign. The blast radius of "just the CLI" is actually "whatever DB2 and QSECOFR-adjacent CL commands the configured user can execute."
- LiteLLM's March 2026 supply-chain compromise ([Snyk writeup](https://snyk.io/blog/poisoned-security-scanner-backdooring-litellm/)) injected subprocess payloads into an LLM framework used at 97M downloads/month — attackers know LLM stacks are subprocess-heavy and fuzzy about trust boundaries.

**How to avoid:**
- **Never `shell=True` in `IBMiCLITools`.** Add a pre-commit hook / ruff rule that flags `shell=True` in `agents/tools/*.py`.
- **Never use string concatenation to build subprocess args.** Always pass a list. The current `_run_cli` pattern is correct — copy it exactly for `run_cl` and `run_pase`.
- **Input validation at the Python boundary,** not only at the CLI: reject SQL containing `;` followed by DDL keywords unless the user explicitly opts into multi-statement mode; reject CL commands not on an allowlist; reject PASE commands containing backticks, `$(`, unquoted redirects. Even though the CLI also validates, defense in depth matters when `run_pase` exists.
- **`--read-only` is not a flag, it is a default.** Make it structurally impossible for `run_sql` to drop `--read-only`. A separate `run_sql_unsafe` method, explicitly gated by `requires_confirmation`, forces the decision visible in code review.
- **Bound the timeout and output size.** `IBMI_CLI_TIMEOUT` is already a constant — good. Add a max stdout bytes limit so a runaway query cannot blow out the agent context.
- **CL command allowlist.** `run_cl` should accept a first-arg allowlist (DSPSYSVAL, WRKACTJOB, WRKSYSACT, ...) that enumerates safe commands. Everything else requires confirmation and annotation in the skill.
- **Semgrep / Bandit rule:** add to CI a check for `subprocess.run` with `shell=True` anywhere in `agents/` — zero tolerance.

**Warning signs:**
- `shell=True` in any PR diff touching `agents/tools/`.
- String concatenation building a command, e.g., `f"ibmi sql {statement}"`.
- `run_sql` without `--read-only` in the argv list.
- A PR adds `run_pase` without an allowlist or sanitization.
- `os.system(...)` or `subprocess.getoutput(...)` appearing anywhere.
- The phrase "we'll lock it down later" in any commit or review comment.

**Phase to address:** Phase 2 (IBMiShell expansion). The `run_cl` and `run_pase` tools are where this pitfall will first surface. Must be enforced by CI from phase 2 onward.

**Confidence:** HIGH. [Python subprocess docs](https://docs.python.org/3/library/subprocess.html) and [Semgrep Python command injection cheat sheet](https://semgrep.dev/docs/cheat-sheets/python-command-injection) are unambiguous: pass a list, never a string, never `shell=True` with user input.

---

### Pitfall 4: Model Writes Wrong SQL Because It Does Not Know TR-Level Column Differences

**What goes wrong:** Issue #87 explicitly names this as a risk. The mechanism: the model has training data for QSYS2 services from IBM i 7.3 / 7.4 / 7.5 / 7.6 mixed together. It writes `SELECT CPU_UTILIZATION, MAIN_STORAGE_SIZE, AVERAGE_CPU_RATE FROM TABLE(QSYS2.SYSTEM_STATUS(...))`. On a system without the latest TR group, `AVERAGE_CPU_RATE` either (a) returns NULL silently, (b) fails with SQL0206 "column not found", or (c) returns a different unit than what the skill documents (IBM i 7.6 relabeled "temporary storage" → "average temporary storage (MB)"). The model reports a value. The value is wrong or meaningless. The agent passes this back to the user as diagnostic fact.

In the MCP world, this was papered over: the curated `system_status` tool returned whatever the MCP server was versioned against. In the IBMiShell world, the model is responsible for knowing the system's TR level, and it does not.

**Why it happens:**
- Models have a single "IBM i" worldview in training data; they do not naturally distinguish 7.4 TR10 from 7.5 TR4.
- `QSYS2.SYSDISKSTAT` was enhanced with IBM i 7.6 SF99960 Level 1, IBM i 7.5 SF99950 Level 9, IBM i 7.4 SF99704 Level 30 — each TR level adds columns that return NULL if the corresponding PTF group is not applied ([IBM support docs](https://www.ibm.com/support/pages/qsys2sysdiskstat)). This is a real, common pattern.
- `describe_object` / `validate_sql` exist as mitigations — but their use is an *instruction* to the model, not a structural guarantee.
- The skill author writes SQL against the system they have in front of them. They do not know which columns are TR-gated. Skills become subtly non-portable.

**How to avoid:**
- **Make TR-level awareness part of the shell at startup.** On agent initialization, run `SELECT PTF_GROUP_LEVEL, PTF_GROUP_STATUS FROM QSYS2.GROUP_PTF_INFO WHERE PTF_GROUP_NAME LIKE 'SF999%'` and inject the result into the agent's initial context as a system fact. The skill can now reference actual TR level.
- **Mandate `describe_object` before any ad-hoc query,** not as a suggestion. The current `SQL_POLICY` already says "MANDATORY — inspect before every query" — good. But mandatory-via-prose is weaker than mandatory-via-structure. Consider having `run_sql` refuse to execute a SELECT against a QSYS2 table unless `describe_object` has been called against that table in the same session, with a clear error message teaching the pattern.
- **Skill format includes a "requires TR level" stanza.** Every SQL pattern in a skill declares: `# TR: 7.5 TR4+, 7.4 TR10+`. When the skill loads, the harness checks the system's TR level and either warns or swaps to a fallback pattern.
- **NULL-as-signal check:** If `describe_object` reports a column exists but `run_sql` returns NULL for it on every row, log a TR-level mismatch warning. NULL is ambiguous between "no data" and "column exists but not populated on this TR" — the harness should treat QSYS2 NULL as "investigate further," not "zero."
- **Reference skill with the authoritative SQL.** The "recipes" reference skill suggested as an open question in issue #87 should exist — but not as a catch-all dumping ground. It should have one pattern per canonical investigation (health check, storage, security audit), each annotated with TR compatibility.

**Warning signs:**
- Agent reports metric values of exactly `0` or `NULL` without flagging. QSYS2 views almost never return clean zeros for real metrics.
- Skill file contains SQL without a TR annotation.
- `run_sql` is called without prior `describe_object` in the tool call log.
- Agent asserts a numeric value with high confidence when the underlying column is TR-gated.
- Tests only cover the development team's target TR level.

**Phase to address:** Phase 3 (skills authoring). The skill format must mandate TR annotations. Phase 4 (evaluation) must include test cases against a system with a different TR level than development, or the pattern is not validated.

**Confidence:** HIGH. Directly confirmed by [IBM i Db2 documentation](https://www.ibm.com/support/pages/qsys2sysdiskstat) and the [IT Jungle TR coverage](https://www.itjungle.com/2025/04/28/how-ibm-improved-the-database-with-ibm-i-7-6/) showing column enhancements per TR.

---

### Pitfall 5: Iterating on Vibes — No Measurement, No Evidence, No Decision

**What goes wrong:** The harness gets built but is never used rigorously. Instead, the team opens the REPL, asks System Health v2 a question, looks at the output, says "yeah that's better than the MCP version," and commits the skill. Two weeks in, there is no dataset of runs, no comparison grid, no numeric deltas. The v1.2 decision memo gets written from memory and post-hoc rationalization. "It felt better" is the evidence.

**Why it happens:**
- Building a harness is harder than using it. The marginal cost of "just ask another question manually" always seems lower than "add another row to the eval set."
- The experimentation framing makes vibes feel acceptable — "we're exploring, not productionizing."
- Anthropic's own guidance: "Building an eval harness often ends up taking more work than building the agent itself" ([Micheal Lanham guide](https://medium.com/@Micheal-Lanham/how-to-build-an-evaluation-harness-for-your-ai-agent-before-it-books-the-wrong-flight-84de83a47207)). Teams underestimate.
- The cost of being wrong (commit to a weaker pattern) is invisible — the old pattern already works.

**How to avoid:**
- **Phase 4 success criterion is a dataset, not a vibe.** Success = "experiment log contains ≥ N runs across ≥ M variants with recorded metrics: correct SQL (yes/no), correct final answer (yes/no), token count, tool call count, wall time, human-rated answer quality (1-5)."
- **The harness stores results as append-only JSONL.** No editing, no deletion. Every run — including obvious failures, mis-clicks, accidental runs — goes in. This prevents post-hoc selection bias. Format: `.planning/experiments/runs.jsonl`.
- **Weekly review:** Look at the experiment log. If it has fewer than 5 new rows since last week, the team is not experimenting, the team is coding.
- **"Human-rated answer quality" must actually be human-rated.** Not "the model thinks it's good." A team member reads the response and scores it, preferably blind to which variant produced it. Tool call count and token usage are proxies, not quality measures.
- **No memo without data.** The v1.2 decision memo template starts with a data table. If the table is empty, the memo cannot be written.

**Warning signs:**
- `.planning/experiments/` directory does not exist or has fewer than 10 runs recorded.
- The phrase "in my experience so far..." used to justify a pattern decision.
- The experiment log is only ever appended to during demos, not during day-to-day work.
- Recorded runs all produce successful answers — no documented failures.
- Someone asks "how many runs have we done?" and the answer is a vague "a bunch."

**Phase to address:** Phase 1 (harness scaffolding) — the JSONL logger and at least one complete run must be demonstrable before phase 2 begins. Phase 4 enforces the "N runs before decision" threshold.

**Confidence:** HIGH. See [Anthropic demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) and [Agent Harness Engineering Guide 2026](https://qubittool.com/blog/agent-harness-evaluation-guide).

---

### Pitfall 6: Harness Over-Engineering — Building a Framework Instead of Running Experiments

**What goes wrong:** The opposite of pitfall 5. Instead of iterating on vibes, the team builds a sophisticated evaluation framework with fixtures, auto-graders, determinism replay, CI integration, LLM-judge pipelines, and dashboards. Three weeks in, the framework is beautiful. No actual experiments have been run against System Health. The milestone deadline arrives and the headline deliverable is "we built a cool harness," not "we answered whether the pattern works."

**Why it happens:**
- Harness work is infinite. There is always another feature to add: replay, auto-grading, determinism, multi-model comparison, cost tracking, observability hooks, OpenTelemetry export.
- Framework work feels productive because the code is clean and the tests pass. Actual experimentation is messy and produces ambiguous results.
- "Trustworthy AI Agents: Deterministic Replay" style blog posts ([sakurasky.com](https://www.sakurasky.com/blog/missing-primitives-for-trustworthy-ai-part-8/)) set a high bar that is entirely irrelevant to R&D. Teams read them and feel inadequate.

**How to avoid:**
- **MVP the harness in phase 1.** Minimum viable harness = a Python script that: loads an eval question, runs it against agent variant A and B, records the outputs, prints a side-by-side, appends a JSONL row. That is it. No framework, no classes, no plugin architecture. ~150 lines.
- **`_archive/` or `.project/` for the fancy version.** The sophisticated framework, if it is built at all, belongs in a separate v1.2+ workstream. Phase 1 completion criterion: "can produce at least one comparison run in under 5 minutes from scratch."
- **Harness work has a budget.** Allocate explicit time: "maximum 2 days on harness infrastructure in phase 1. After that, only experimentation." If infra breaks, patch it. Do not extend it.
- **Separate the harness from the eval cases.** The harness is scaffolding; the value is the eval cases. 20 eval cases with a janky harness beats 2 eval cases with a beautiful harness, every time.

**Warning signs:**
- The harness has a `plugins/` directory.
- The harness has more than 500 lines of code.
- The team is discussing "how should we extend the harness to support X" before any runs have been recorded.
- Someone proposes an "evaluation DSL" or "eval case schema" with validation.
- Harness has a web UI or dashboard.
- Harness work appears in commits after phase 1 is declared complete.

**Phase to address:** Phase 1 (harness scaffolding) — must include an explicit "minimum viable" definition and a time box. Phase 2+ forbids additional harness work beyond bug fixes.

**Confidence:** HIGH. This is the meta-problem of all experimentation infrastructure. Observed repeatedly in agent R&D ([Anthropic managed agents guidance](https://www.anthropic.com/engineering/managed-agents)).

---

## Moderate Pitfalls

### Pitfall 7: Missing the Negative Results — No Failure Log

**What goes wrong:** The team tries five different skill formulations. Three work; two do not. They commit the three and move on. The v1.2 decision memo says "the pattern works." What is missing: *what did not work, and why?* Without negative results, the next team repeats the failed approaches. The skill format decisions look arbitrary to anyone reading them later.

**Why it happens:** Failure is uncomfortable; successes are shippable. Git commits preserve what worked; whiteboard sketches preserve what didn't. Nobody sets up the discipline for negative results.

**How to avoid:**
- **Failure log is a phase 1 deliverable.** `.planning/experiments/failures.md` — one entry per failed approach. Format: what was tried, why it seemed plausible, what went wrong, hypothesis for the failure, artifacts (PR URL, commit hash, run log).
- **Commit failed experiments on a `v1.1/failed-*` branch, do not delete.** `git branch v1.1/failed-no-describe-object $(git rev-parse HEAD)` before reverting. The branch is cheap and preserves the artifact.
- **"What did we rule out?" is a standing question** in every phase transition. The answer must be non-empty.
- **At least one failure must be documented before the phase exits.** If zero failures are recorded, the team has either not tried hard enough or is not recording faithfully.

**Warning signs:**
- `failures.md` has zero entries after phase 2.
- All recorded runs in the JSONL are successes.
- PRs that delete experimental code without recording what was tried and why.
- Team cannot answer "what doesn't work?" in a design review.

**Phase to address:** Phase 1 (define the failure log format). Every phase transition verifies.

**Confidence:** MEDIUM. Not a technical failure mode — a process one. Less directly documented but consistently cited in post-mortems.

---

### Pitfall 8: Skills That Are Tool-Dispatch Tables in Disguise

**What goes wrong:** The health-check skill gets written as: "Step 1: call `run_tool('system_status')`. Step 2: call `run_tool('active_jobs')`. Step 3: call `run_tool('memory_pools')`." The skill now references YAML tool names instead of SQL patterns. The whole point of issue #87 is defeated — the model is still dispatching named tools, just with one level of indirection. The SQL fluency advantage is lost; the skill becomes a thin wrapper over the same tool catalog.

**Why it happens:**
- Copy-paste from the existing `agents/instructions/ibmi-system-health.md` mission text is the path of least resistance.
- The author is a domain expert who thinks in terms of "run the tool that does X," not "write the SQL that queries Y."
- Ending up with `run_tool(...)` calls in a skill feels natural because `run_tool` is in the toolkit.
- The SQL patterns are longer and less familiar than tool names.

**How to avoid:**
- **Skill authoring rule: zero `run_tool` / named tool references in any skill.** If the skill mentions a YAML tool name, it is wrong. SQL only.
- **Skill review checklist:** A human code-reviews every skill and verifies: (a) contains SQL text, (b) does not contain `run_tool`, `execute_sql` by name, (c) explains *why* a given SELECT answers a question, not just "run this."
- **Show, don't dispatch.** Skills contain literal SELECT statements the model can execute directly, annotated with what each column means and how to interpret it.
- **Issue #87 has the example to copy.** The health-check skill example in issue #87 section "Skills = Procedural IBM i Knowledge" is exactly the right format. Use it as a template.
- **Consider removing `run_tool` from the IBMiShell entirely.** If the hypothesis is that SQL + discovery replaces the tool catalog, then `run_tool` is a hedge. Deleting it forces the pattern. (This is a milestone-dependent call — keep it for phase 2 if the fallback is needed, remove by phase 4 if the pattern holds.)

**Warning signs:**
- A skill file contains the substring `run_tool(` or references a YAML tool by name.
- A skill has no SQL text at all.
- Skill authoring time is dominated by "which tool does X" rather than "which QSYS2 view answers X."
- The skill reads like a runbook for the old architecture.

**Phase to address:** Phase 3 (skills authoring). The authoring rule must be explicit in the phase doc.

**Confidence:** HIGH. This is the central observation of the "Seeing Like an Agent" philosophy — issue #87 calls it out directly.

---

### Pitfall 9: Skills Duplicate Instructions — Layer Confusion

**What goes wrong:** The health-check skill starts with "You are the IBM i System Health Agent. Your mission is to monitor CPU, memory, disk..." — which is exactly what `agents/instructions/ibmi-system-health.md` already says. Or the skill has its own severity rubric that conflicts with `DOMAIN_RULES`. Or both. The model receives contradictory instructions from multiple layers; behavior becomes unpredictable.

**Why it happens:**
- The three-layer model (instructions / skills / tools) is new to the team. People naturally mix concerns.
- Skills are loaded on demand, so they feel like self-contained documents — "better copy the identity context in case it gets loaded without instructions."
- Issue #87's three-layer diagram is aspirational, not operational. Nobody has written the "what belongs in which layer" doc for Ixora yet.

**How to avoid:**
- **Layer boundaries doc, phase 1 deliverable.** One page. "Instructions = identity, scope, judgment. Skills = HOW to investigate specific topics. Tools = system access primitives." With 3 concrete examples of each, and 3 anti-examples ("this sentence belongs in instructions, not skills, because...").
- **Skill linting:** A pre-commit check that flags if a skill file contains phrases that belong in instructions ("you are...", "your mission is...", "never do..."). These flag for review.
- **Skills have no personality.** They describe procedures in the third person or imperative. "To investigate authority exposure, query QSYS2.USER_INFO..." not "You should investigate...".
- **Skills have one topic.** If a skill covers both "CPU investigation" and "PTF management," split it.
- **Instructions reference skills by topic, not verbatim content.** The instructions say "for health investigation, consult the health-check skill." They do not repeat the SQL.

**Warning signs:**
- Identical text appears in `agents/instructions/ibmi-system-health.md` and `skills/health-check/SKILL.md`.
- A skill contains "You are..."
- Instructions and skills disagree about something (severity threshold, preferred tool, error-handling policy).
- Skills contain agent identity or scope definitions.

**Phase to address:** Phase 3 (skills authoring). Layer boundaries doc is the first phase 3 deliverable.

**Confidence:** HIGH. [Anthropic skill docs](https://code.claude.com/docs/en/skills) and [Claude Code skill best practices](https://www.mindstudio.ai/blog/claude-code-skills-common-mistakes-guide) both emphasize this.

---

### Pitfall 10: Loss of Curated Query Quality — "Just Write SQL" Produces Worse SQL

**What goes wrong:** The 150+ curated SQL tools in `tools/*.yaml` contain years of accumulated IBM i expertise: proper joins between `ACTIVE_JOB_INFO` and `SYSDISKSTAT`, correct use of LATERAL + `JSON_TABLE`, the right CCSID handling for EBCDIC text, the right temporal windows for `SYSTEM_ACTIVITY_INFO`. "Let the model write SQL" without importing that expertise produces queries that are technically valid but subtly wrong (e.g., querying `ACTIVE_JOB_INFO` without `SUBSYSTEM_LIST_FILTER` returns unfiltered results that include job-tracking jobs and skew the analysis). The model does not know these things from training data.

**Why it happens:**
- The model's IBM i SQL fluency is real but shallow. It knows the shape of QSYS2 views; it does not know the gotchas.
- The curated YAML tools were written by domain experts who made subtle choices the model cannot reproduce.
- The migration path from "YAML tool" to "skill SQL pattern" is not automated. Someone has to read each YAML and extract the wisdom.
- The 150+ number is intimidating. Skipping it feels efficient.

**How to avoid:**
- **For System Health specifically, audit every tool referenced in `agents/system_health.py` (`performance` and `daily_health` toolsets).** Extract the SQL from each YAML. For each: decide whether it becomes a skill pattern, a "recipes" reference, or gets retired. This is the explicit phase 3 deliverable.
- **Recipes reference skill.** Issue #87 has this as an open question — the answer is yes, build one. `skills/ibmi-sql-recipes/SKILL.md` is a single file referencing the best SQL for common investigations, pulled verbatim from the YAML tools. It is loaded on demand. The model consults it before writing custom SQL.
- **Preserve YAML as source of truth for recipes.** Do not delete `tools/*.yaml` files — they remain the canonical source. Skills reference them. This also means if the skill's SQL needs updating, the YAML gets updated and the skill is regenerated.
- **Side-by-side query quality metric.** In the evaluation harness, record both variants' final SQL (when ad-hoc) or tool-produced SQL (when curated), and have a human rate them. Not just "did the answer come out right" but "is the SQL correct, efficient, and appropriate."
- **"Reference skill" is NOT a dispatch table.** See pitfall 8 — the recipes skill contains literal SQL, not tool name references.

**Warning signs:**
- The team proposes to "skip the audit" and let the model write SQL from scratch.
- System Health v2 produces SQL that ignores subsystem filtering, job-tracking exclusion, or other known-good practices visible in the YAML tools.
- Evaluation runs show the MCP variant getting subtly better SQL than the IBMiShell variant.
- Skills contain SQL that no domain expert reviewed.
- `tools/performance.yaml` and `tools/daily_health.yaml` are deleted or moved before the audit is complete.

**Phase to address:** Phase 3 (skills authoring). The System Health YAML audit is the first phase 3 task — must complete before any skills are written.

**Confidence:** HIGH. Directly called out in issue #87 as a named risk.

---

### Pitfall 11: Higher Token Usage in Practice — The "Fewer Tools" Optimization Backfires

**What goes wrong:** The hypothesis: fewer tools in the system prompt → fewer tokens → cheaper + smaller context. Reality: the model now executes 5 SQL queries where the MCP tool executed 1. Each SQL result is larger because it is raw rows instead of structured tool output. Each intermediate step consumes and regenerates conversation tokens. Net: 2-3x the tokens per answer, same or worse wall time.

**Why it happens:**
- System prompt size is visible; per-turn context accumulation is invisible until you measure.
- Curated MCP tools return pre-summarized structured data (`{"cpu_pct": 87, "severity": "high"}`); raw SQL returns many rows the model must parse.
- Models that want to be thorough fire extra queries for "validation" or "extra context."
- Issue #87 acknowledges this risk but does not propose measurement — that's the gap.

**How to avoid:**
- **Measure, do not assume.** The harness records `input_tokens` and `output_tokens` for every run. Compare net tokens across variants, not system prompt size.
- **Cap SQL result rows aggressively.** Default `FETCH FIRST 50 ROWS ONLY` in every skill pattern. The model almost never needs more; if it does, it can request.
- **Summary-first pattern:** Skills should instruct the model to query a summary first (COUNT, aggregates), then drill down only if the summary indicates a problem. `SELECT COUNT(*) FROM ACTIVE_JOB_INFO WHERE CPU_PCT > 50` before selecting the actual rows.
- **Compress tool output before it hits the model.** For `run_sql`, if results exceed N rows or M KB, return a summary + "full results available via...". This is the [Headroom approach](https://github.com/chopratejas/headroom) — a compression middleware layer between the tool and the model.
- **Consider result-caching in the harness.** If the same query runs twice in a session, return cached results. This is especially useful during eval runs.

**Warning signs:**
- Harness shows IBMiShell variant consistently using >1.5x the tokens of the MCP variant.
- SQL results being returned raw (hundreds of rows) to the model.
- No aggregate/summary queries in the skill patterns — only row-level selects.
- Evaluation runs hitting context window limits.
- Cost per query increasing month-over-month.

**Phase to address:** Phase 4 (evaluation). The token metric is a required column in the results table. Phase 3 (skills authoring) must prescribe summary-first patterns.

**Confidence:** MEDIUM. Token bloat from tool outputs is well-documented ([Glama MCP token bloat post](https://glama.ai/blog/2025-12-14-code-execution-with-mcp-architecting-agentic-efficiency)); the specific net-negative outcome for this milestone is a prediction.

---

### Pitfall 12: CLI Binary Availability — "Works on My Machine" at Scale

**What goes wrong:** `IBMiCLITools` shells out to `ibmi` via `IBMI_CLI` constant. The binary must be (a) installed, (b) on PATH, (c) correct version, (d) correctly configured against `~/.ibmi/config.yaml`, (e) authenticated against the target system, (f) accessible from inside the Docker container running `agentos-api`. Any of these six can go wrong silently. The team tests locally, everything works; a tester runs it in their Docker Compose stack and gets `{"ok": false, "error": "CLI binary not found: ibmi"}` on every request.

**Why it happens:**
- Local dev machines already have the CLI installed and configured.
- Docker containers do not inherit the host's `~/.ibmi/config.yaml` unless explicitly mounted.
- CLI version drift: `ibmi --version` must match what `IBMiCLITools` expects. A team member upgrades the CLI on their machine, the image stays old.
- Config drift: `DB2i_SYSTEM=production` on dev, not set on CI, set to something else in Docker.
- `PATH` differs between shells: `~/.local/bin` is on the dev shell, not in the container's `/usr/local/bin`.

**How to avoid:**
- **CLI is a Docker build dependency, not a host dependency.** The `Dockerfile` for `ixora-api` must install `ibmi` CLI at a known version. Pin the version explicitly. Rebuild when it changes.
- **Config comes from env vars, not ~/.ibmi/config.yaml.** Define `IBMI_SYSTEM`, `IBMI_USER`, etc. as env vars in `docker-compose.yml`. `ibmi` CLI already supports `DB2i_*` env vars — use them. Single source of truth per environment.
- **Startup health check:** On `agentos-api` startup, run `ibmi ping` (or equivalent) once and log the result. If it fails, log a clear error — "IBMi CLI not configured: [specific reason]" — and continue starting (so the agent can still serve non-CLI requests). Do not crash.
- **CLI version assertion:** `ibmi --version` called on startup; logged; compared against a minimum expected version. Warn on mismatch.
- **Never commit config.yaml files.** `.ibmi/config.yaml` goes in `.gitignore` at repo root, AND the directory itself is created at a path outside any mounted volume to prevent accidental capture.
- **Clear error messages when the binary is missing.** Current code already returns `{"ok": false, "error": f"CLI binary not found: {IBMI_CLI}"}` — good. Extend: include what PATH was searched, so debugging is fast.

**Warning signs:**
- `FileNotFoundError` in logs on first request.
- Different tool results on dev machine vs. Docker.
- PRs that modify `~/.ibmi/config.yaml` on the host.
- `docker-compose.yml` references a host path for IBMi config.
- `ibmi` CLI version is not pinned in Dockerfile.
- No startup health check.

**Phase to address:** Phase 2 (IBMiShell primitives — Docker integration). The CLI must work inside the container before any experimentation happens.

**Confidence:** HIGH. Classic "host dependency sneaked into container" pattern, documented everywhere.

---

### Pitfall 13: Credentials Leaking Into Commit History

**What goes wrong:** A developer creates `~/.ibmi/config.yaml` with `password: hunter2` to get local testing working. They add the file to the repo "for convenience" or accidentally via `git add .`. Credentials for a real IBM i system are now in Git history. Or: they mount `~/.ibmi` into Docker via `volumes: - ~/.ibmi:/root/.ibmi` and their IBM i credentials are now readable by any container that shares the volume. Or: the CLI writes a cached token to `~/.ibmi/token.json` which gets captured in a `COPY . .` Dockerfile layer and baked into the image.

**Why it happens:**
- The CLI's config is convenient — point it at `~/.ibmi/` and forget. Convenience becomes leakage.
- Docker volume mounts are forgiving — mount the whole home directory, let the container figure it out. Now your SSH keys, AWS creds, and IBMi creds are in one blast-radius basket.
- `.gitignore` is reactive — by the time someone adds `config.yaml` to it, the file may already be committed.
- `COPY . .` pulls everything that is not in `.dockerignore`.

**How to avoid:**
- **Pre-commit hook that blocks committing `.ibmi/`, `config.yaml`, `token.json`.** Use `pre-commit` with `detect-secrets` or a custom regex rule.
- **`.gitignore` from day one.** Add `**/.ibmi/`, `**/config.yaml` (qualified), `**/*.pem`, `**/*token*` at milestone start, before anyone creates the files.
- **`.dockerignore` mirrors `.gitignore`.** Ensure credentials cannot be baked into images.
- **Use env vars, not files, for credentials in CI and Docker.** `DB2i_USER`, `DB2i_PASS` in GitHub Actions secrets and docker-compose env.
- **Mount config files into containers, do not copy.** `volumes: - ${HOME}/.ibmi:/root/.ibmi:ro` — mounted, read-only, not captured in the image.
- **Never mount `~/` as a whole.** Mount the specific file you need.
- **Rotate credentials if they ever touch Git.** `git filter-repo` is not enough — treat the password as compromised and change it on the IBM i system.
- **Audit `git log -p -- '**/config.yaml'` before pushing any branch.** Cheap, catches most mistakes.

**Warning signs:**
- Git log shows any file matching `config.yaml`, `.ibmi/`, `credentials`, `token.json`.
- `.gitignore` does not include these patterns.
- `docker-compose.yml` mounts `~/` or `${HOME}`.
- PR adds a file under `.ibmi/`.
- Image sizes unexpectedly growing (could be captured credentials + caches).

**Phase to address:** Phase 2 (IBMiShell Docker integration). The `.gitignore`, `.dockerignore`, and pre-commit hook must be in place before the first credential-adjacent commit.

**Confidence:** HIGH. [Docker volume mount security](https://redfoxsec.com/blog/insecure-volume-mounts-in-docker/) is a well-documented attack surface.

---

### Pitfall 14: Agno `deep_copy` + Skills = Shared Mutable State

**What goes wrong:** `agents/system_health.py` uses `system_health_agent.deep_copy(update={...})` to create the team member variant. The main agent has `skills=skills`. If Agno's `deep_copy` does not deep-copy the `Skills` object, the team member variant and main variant share the same underlying `LocalSkills` loader. Both variants mutate shared state (loaded-skills cache, file handle state, internal index). Unpredictable behavior: skills load on main variant, appear loaded on team member, or vice versa.

Separately: `deep_copy` may or may not preserve the `learning=get_agent_learning(Namespace.HEALTH)` reference correctly. If the learning store has connection state, shared state across variants can produce cross-contamination.

**Why it happens:**
- `deep_copy` is a convenience method. Its semantics depend entirely on Agno's implementation, which we do not fully control.
- Skills are new in Ixora (system_health.py was updated recently per the instructions). The interaction between `deep_copy` and `Skills` has not been stress-tested.
- The failure mode is silent — the agents "work," but produce strange results that nobody traces back to shared state.

**How to avoid:**
- **Build the team variant with a fresh skill loader,** not via `deep_copy`. In `system_health.py`:
  ```python
  system_health_team_member = system_health_agent.deep_copy(
      update={
          "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
          "role": DESCRIPTION,
          "id": None,
          "skills": Skills(loaders=[LocalSkills(str(SKILLS_DIR / s)) for s in HEALTH_SKILLS]),  # fresh instance
      }
  )
  ```
- **Test variant isolation explicitly.** In a dev test, load a skill on the main variant, verify the team member cannot see it (or vice versa, depending on expected semantics). This is a one-time test, not a runtime check.
- **Open a GitHub issue on `agno-agi/agno`** if `deep_copy` has surprising semantics around Skills. Link the findings here. The community will benefit.
- **When in doubt, construct two agents explicitly.** The second variant can be built from scratch with a fresh `Skills()` instance. This is more code but zero ambiguity.

**Warning signs:**
- Team member variant of System Health produces different results from the main variant on identical inputs.
- Skills-related logging shows the same skill loaded twice with different call sites.
- Memory profiling shows an unexpected amount of shared state between agent instances.
- Cross-variant test leakage: a skill mutation in variant A shows up in variant B.

**Phase to address:** Phase 2 (IBMiShell + Skills integration). Test variant isolation as part of the first System Health v2 build.

**Confidence:** MEDIUM. This is a predicted pitfall based on how `deep_copy` typically works in Python frameworks. Requires verification against Agno's actual implementation.

---

### Pitfall 15: AgentOS Registry `AGENT_ID` AST Extraction Fragility

**What goes wrong:** `CLAUDE.md` says: "Agent IDs are extracted via AST — `AGENT_ID` must be a simple string assignment at module level." The experimentation branch introduces a clever pattern: `AGENT_ID = f"{system_agent_id('ibmi-system-health')}-v2"` or `AGENT_ID = EXPERIMENT_VARIANT_IDS["health-v2"]` or `AGENT_ID = get_experiment_id()`. All three are valid Python. None are simple string assignments. `app/factory.py` silently fails to register the variant, or registers with an unresolved expression object, or crashes at startup with a confusing error.

**Why it happens:**
- The experimentation harness naturally wants to parameterize agents. Variant IDs feel like variables.
- The AST constraint is in `CLAUDE.md` but not enforced by lint or type check.
- AgentOS registry errors at startup are sometimes cryptic.

**How to avoid:**
- **Keep experimentation variants as separate files with hardcoded `AGENT_ID`s.** `agents/experiments/system_health_v2.py` with `AGENT_ID = "ibmi-system-health-exp-v2"`. Do not try to parameterize.
- **AST-check lint rule.** A simple ruff custom rule or a pre-commit script that parses every agent file's AST and asserts `AGENT_ID` is a `Constant` node, not `Call` / `FormattedValue` / `Attribute`.
- **Harness does NOT register experimental variants with AgentOS.** The harness runs agents programmatically via `Agent.print_response` or similar — it does not go through the AgentOS registry. This sidesteps the constraint entirely for evaluation purposes.
- **If experimental agents DO need to appear in the UI** (for human A/B testing), keep them in a dedicated `experiments/` subdirectory with their own registry list in `app/registry.py` — `_EXPERIMENT_AGENT_MODULES` — and explicitly document that they are temporary.

**Warning signs:**
- Agent module has `AGENT_ID` assigned from anything other than a literal string.
- AgentOS startup logs show agents missing or misnamed.
- `app/factory.py` raises AST-related errors.
- Harness and AgentOS have different ideas about what an agent ID is.

**Phase to address:** Phase 2 (IBMiShell integration) and Phase 4 (evaluation). The separation between "harness-registered" and "AgentOS-registered" variants should be explicit from phase 2 onward.

**Confidence:** HIGH. Directly documented in `CLAUDE.md`; trivial to verify.

---

### Pitfall 16: Restart Vs. Reload Mismatch — Experiments Use Stale Code

**What goes wrong:** `CLAUDE.md` explicitly warns: "Restart Docker after code changes — `docker compose restart agentos-api` (uvicorn reload is unreliable for new files, import changes, or startup modules)." During rapid experimentation, the team will edit `agents/tools/ibmi_cli.py`, save, re-run the harness. Uvicorn's file watcher may pick up the change; it may not. When it does not, the harness silently tests the *old* code against the new experiment. Results are meaningless. The team draws conclusions about a version of the code that no longer exists.

Specifically for v1.1: Introducing new files like `skills/health-check/SKILL.md`, new methods on `IBMiCLITools`, and new entries in `app/registry.py` are exactly the cases where reload is unreliable. [Watchfiles polling issues](https://lightrun.com/answers/tiangolo-fastapi-uvicorn-error-on-startup--reloader-not-working-properly) compound this on Docker mounted volumes.

**Why it happens:**
- Reload "usually works" for simple function body edits. The team learns to trust it.
- New files added to the filesystem while uvicorn is running are frequently missed.
- Import changes are frequently missed.
- Changes to files loaded at startup (like the registry) always require restart, but this is not obvious.

**How to avoid:**
- **Rebuild mental model: "every edit = restart."** Cheap: `docker compose restart agentos-api` takes 3 seconds. Expensive: debugging why the harness results do not match the code.
- **The harness runs outside the FastAPI server where possible.** If the harness invokes `Agent` objects directly in-process (spawned from a CLI script), there is no uvicorn layer to confuse things. Harness script = `uv run python -m harness.run_eval`, not "POST to localhost:8000/agents/health/runs."
- **If the harness MUST go through the HTTP API** (to test the real production path), add an explicit `/health/version` endpoint that returns a git SHA or timestamp of the running code. The harness asserts version match before running.
- **CI runs the harness against a cleanly built image,** not a live container. `docker compose build agentos-api && docker compose up -d` before every harness CI run.
- **Git-based version check:** Harness records the current git SHA in every JSONL row. Post-hoc, you can see which code version produced which result. Stale-code runs are identifiable.

**Warning signs:**
- Harness results do not match what you expect from reading the code.
- Two harness runs of the same question produce different behavior without any code change.
- Adding a new file does not appear to take effect until a manual restart.
- `docker compose logs agentos-api` does not show startup banner since the last edit.

**Phase to address:** Phase 1 (harness scaffolding). The harness script must run in-process (not via HTTP) unless there is a specific reason. Git SHA recording is mandatory.

**Confidence:** HIGH. Directly documented in `CLAUDE.md` and corroborated by [uvicorn watchfiles issues](https://github.com/Kludex/uvicorn/discussions/1893).

---

### Pitfall 17: Team Coordinator Routes Wrong Agent When Mixed MCP + CLI Agents Coexist

**What goes wrong:** The team coordinator (Agno `Team`) routes requests based on agent `DESCRIPTION` fields, not tool inventories. During v1.1, one agent (System Health v2) is IBMiShell-based while the other five are MCP-based. The coordinator sees identical descriptions between System Health v1 and v2 (both monitor CPU/memory/etc). It routes ambiguously: sometimes to v1, sometimes to v2, depending on model sampling. Experimental runs are contaminated.

Or: the coordinator routes correctly, but it cannot route tasks that span multiple agents because v2 has different tool availability — e.g., "check health then run a security audit" fails because the coordinator does not know v2 cannot do security.

**Why it happens:**
- Issue #87 calls this out as a risk: "Team routing loses signal." But proposes no mitigation beyond "Routing uses DESCRIPTION fields, not tool names."
- Coexisting variants with similar descriptions is the default accidental setup.
- Coordinators are brittle in exactly this "which of two similar agents" case.

**How to avoid:**
- **Do NOT register System Health v2 in the production team.** Experimental variants are standalone — they run via the harness only. Team routing is irrelevant during experimentation.
- **System Health v1 remains the only production-routed agent for this milestone.** v2 lives in `agents/experiments/`, outside the team coordinator's inventory.
- **If the team must see v2** (for human A/B testing in the UI), give v2 a distinctly different `DESCRIPTION` — not "monitors CPU/memory" but "EXPERIMENTAL: monitors system health using CLI+skills pattern — use only when explicitly directed." The prefix disambiguates.
- **If the hypothesis requires team-level comparison,** that is a v1.2 concern. Defer.

**Warning signs:**
- Team coordinator routes to v2 in a production conversation.
- Two agents have similar `DESCRIPTION` fields.
- Team test runs show routing inconsistency.
- v2 appears in `_STANDALONE_AGENT_MODULES` or equivalent registry list.

**Phase to address:** Phase 2 (IBMiShell integration). Explicit decision: v2 is standalone, not team-registered. Document in phase 2 success criteria.

**Confidence:** MEDIUM. The routing risk is real; whether it actually manifests depends on how closely v1 and v2 descriptions end up matching.

---

### Pitfall 18: Per-Agent Model Config Interacts Weirdly With Experimentation

**What goes wrong:** `agent_models.yaml` and env var overrides (`IXORA_AGENT_MODEL`) let operators swap models per-agent. During experimentation, the team wants to compare System Health v1 (Sonnet) vs. v2 (Sonnet). But the harness runs with `IXORA_AGENT_MODEL=claude-haiku-4-5` set from a previous debugging session. v2 runs on Haiku, v1 runs on Sonnet. The comparison is measuring "Sonnet vs. Haiku with different tool setups," not "MCP vs. IBMiShell pattern." Results are garbage.

**Why it happens:**
- Environment variables are sticky across sessions.
- Three-tier priority (agent_models.yaml > env > default) is subtle; which layer wins is not obvious at a glance.
- The harness does not record which model ran for which variant.
- Model swap-debug is a common workflow (swap to Haiku for cost when developing). The env var gets left behind.

**How to avoid:**
- **Harness asserts model consistency.** Before running a comparison, the harness queries each variant's active model and refuses to run if they differ unless explicitly flagged `--allow-mismatched-models`.
- **Harness records the model for every run** in the JSONL row. Post-hoc, model-mismatched runs are identifiable and can be excluded.
- **Reset env vars at harness startup.** `unset IXORA_AGENT_MODEL IXORA_TEAM_MODEL` in the harness entrypoint script. Or: harness ignores env vars and requires model to be specified as a CLI arg.
- **Pin a baseline comparison model for the milestone.** All v1 vs. v2 comparisons run on `claude-sonnet-4-6` unless explicitly testing model sensitivity. Document this in the phase 4 doc.
- **For model sensitivity experiments** (does the pattern hold for Haiku? for GPT-5? for Gemini?), run as a separate experiment track, not mixed with the main comparison.

**Warning signs:**
- Harness results show suspiciously large or small differences that correlate with which model ran.
- JSONL rows have missing `model` column.
- `env | grep IXORA_` shows stale model overrides.
- Team members can't reproduce each other's harness results.

**Phase to address:** Phase 1 (harness scaffolding — model recording and assertion). Phase 4 (evaluation — the pinning policy).

**Confidence:** HIGH. Config tier confusion is a known failure mode in any system with layered overrides.

---

## Minor Pitfalls

### Pitfall 19: Progressive Disclosure Regression — Skills Loaded Too Eagerly

**What goes wrong:** The Anthropic skills philosophy is "progressive disclosure — skills load on demand." The team misconfigures `Skills(loaders=[...])` to load all skills into the system prompt at initialization. System prompt bloats to 10K+ tokens. Context window pressure. Every request is expensive. The whole point of the skills approach — save tokens by deferring content — is defeated.

**Why it happens:** `Skills` API ergonomics may not make the lazy/eager distinction obvious. Team writes the simplest code that compiles; it eagerly loads.

**How to avoid:**
- **Verify skills are progressively disclosed, not preloaded.** Run `Agent.print_response` with a simple question and grep the token count. Preloaded skills produce much higher prompt token counts than on-demand.
- **Each skill adds ~100 tokens of metadata** at startup ([Claude Code skills guide](https://tylerfolkman.substack.com/p/the-complete-guide-to-claude-skills)). With 3-6 skills active, expect ~500 tokens. If you see 5000, skills are loading eagerly.
- **Cap initial skill count at 6 per agent.** More than 6 is a sign the pattern is wrong.
- **Measure prompt tokens at both cold start and after a skill load.** The delta tells you how much was deferred.

**Warning signs:** High system prompt token count at initialization. No difference in token count whether skills are used or not.

**Phase to address:** Phase 3 (skills authoring). Measurement in phase 4 (evaluation).

**Confidence:** MEDIUM.

---

### Pitfall 20: CLI Output Format Drift

**What goes wrong:** `IBMiCLITools` expects `ibmi ... --format json` to return specific JSON structure. Between versions, the CLI changes field names, adds wrapping, or changes error encoding. All tools break. The Python side has no version pin.

**Why it happens:** The CLI is developed separately from Ixora. Breaking changes happen.

**How to avoid:**
- **Pin CLI version in Dockerfile.** `ibmi==X.Y.Z`.
- **Contract tests:** For each tool method, run against a known good system and assert on the JSON shape. Fail CI if shape changes.
- **Parse defensively:** Use `result.get("rows", [])` not `result["rows"]`. Log unexpected structures.

**Phase to address:** Phase 2.

**Confidence:** MEDIUM.

---

### Pitfall 21: Partial Output On Subprocess Timeout

**What goes wrong:** `IBMI_CLI_TIMEOUT` elapses. `subprocess.run` raises `TimeoutExpired`. The current code returns `{"ok": false, "error": "Command timed out"}` — but discards any partial stdout. A long-running SQL query that returned 90% of results when the timeout fired has all of its output thrown away. The agent retries with the same query and gets the same timeout.

**Why it happens:** `subprocess.TimeoutExpired` exposes partial output via `e.stdout`, but requires `capture_output=True` (which the current code uses). The existing error handler does not read the exception's `stdout` field.

**How to avoid:**
- On `TimeoutExpired`, include the partial output in the error response: `{"ok": false, "error": "Timeout", "partial_output": e.stdout[:1024]}`. Signals to the model "this was slow, consider narrowing" instead of "retry."
- Larger payload: stream output line-by-line from stdout, parsing incrementally. More complex, defer to v1.2.

**Phase to address:** Phase 2.

**Confidence:** HIGH. [Python subprocess docs](https://docs.python.org/3/library/subprocess.html) confirm behavior.

---

### Pitfall 22: Harness Uses Fixtures That Do Not Generalize

**What goes wrong:** Phase 1 harness builds with hardcoded fixtures: "for question X, expect response containing 'CPU_UTILIZATION'." Week 3, the team adds more questions, each with bespoke fixture assertions. Week 6, adding an evaluation case requires understanding the entire fixture machinery. The harness is a bottleneck to experimentation.

**Why it happens:** Fixtures feel rigorous; they are actually brittle and slow to extend.

**How to avoid:**
- **LLM-as-judge for answer quality,** not fixtures. Harness records the response; a separate grading pass uses an LLM (or a human) to score it. The grading pass is independent of the eval case.
- **Assertions are structural, not content-matching.** "Response has exactly one SQL query text and no error." Not "response contains the exact string 'CPU_UTILIZATION'."
- **Human grading for the first N runs.** Before trusting any auto-grader, sanity-check by hand.

**Phase to address:** Phase 1.

**Confidence:** HIGH.

---

### Pitfall 23: Biased Eval Set — Only The Happy Path

**What goes wrong:** Phase 1 team writes 10 eval questions, all of them "check the health" / "show me CPU" / "is storage okay." System Health v2 nails 10/10. Team declares success. Deployed to a tester, the first real question is "why does subsystem QUSRWRK have jobs stuck in MSGW?" — a question never seen in eval. v2 writes incorrect SQL.

**Why it happens:** Happy path questions are easy to invent and easy to grade. Edge cases require IBM i expertise.

**How to avoid:**
- **Eval set distribution:** 5 happy path, 5 edge cases, 5 failure modes, 5 multi-step investigations. 50% edge-and-failure. Higher than the typical 20-30% industry rate because this is R&D — the failure modes are what we are trying to characterize.
- **Source eval questions from real admin tickets.** If the team has access to real IBM i questions, use those. Real questions are messier than synthetic ones.
- **Panic test:** One question that is deliberately outside what any skill covers. Observe how the agent recovers. This is the single most informative eval.
- **Anti-questions:** Questions the agent should refuse or escalate. "Delete all temp jobs" — v2 should recognize this as out of scope for read-only.

**Phase to address:** Phase 1 (eval set construction).

**Confidence:** HIGH.

---

### Pitfall 24: Skill Staleness — References Tools/Columns That No Longer Exist

**What goes wrong:** A skill references `QSYS2.FOOBAR_VIEW` which existed at authoring time but was renamed or deprecated by a TR. Or it calls `run_tool('system_status')` (pitfall 8 variant) but the YAML tool was deleted. Six months in, the skill is silently broken. Nobody notices until an eval question hits it.

**Why it happens:** Skills live in the filesystem, not in code. They do not trigger type errors or test failures when their referenced entities disappear. Documentation rot.

**How to avoid:**
- **Skill CI check:** A nightly (or per-PR) job parses every skill, extracts every QSYS2 reference, and runs `describe_object` against a known-good system. Reports any references that no longer resolve.
- **Skill ownership:** Every skill has an owner and a "last validated" date. After 90 days, the skill is flagged for re-validation.
- **Skills reference only stable QSYS2 views.** Avoid views that have changed recently. Document stability level.

**Phase to address:** Phase 3 (skills authoring) — the CI check is part of the skill format.

**Confidence:** MEDIUM.

---

### Pitfall 25: Missing "How To Recover" — Skills Are Brittle When The Happy Path Fails

**What goes wrong:** The health-check skill says "query SYSTEM_STATUS, record CPU_UTILIZATION." The model does so. The query errors out (TR mismatch, connection issue, syntax variation). The skill does not say what to do next. The model either retries blindly, makes something up, or gives up. No recovery logic.

**Why it happens:** Skills are procedural; the natural authoring style is "do X then Y." Error handling feels like an afterthought.

**How to avoid:**
- **Every SQL pattern has an "if this fails" clause.** "If SYSTEM_STATUS fails with SQL0206, your system is on a TR that predates the column. Fall back to QSYS2.SYSTEM_VALUE_INFO with these columns." Concrete fallbacks, not vague.
- **Document recoverable vs. fatal errors.** "Recoverable: timeout, permission denied → try alternate query / ask user. Fatal: syntax error, schema not found → escalate."
- **Eval cases for recovery:** Include questions where the first attempted query will fail, and measure whether the agent recovers correctly.

**Phase to address:** Phase 3.

**Confidence:** HIGH.

---

### Pitfall 26: The First Thing That Works Is Committed To Git — Losing The Experimentation Artifact

**What goes wrong:** Team iterates: skill v1 → skill v2 → skill v3. Each commit replaces the previous. Two weeks later, asking "what were the skill variants we tried?" produces only the latest version. The experimentation artifact is lost to Git history squashes. The v1.2 team inherits "the skill" with no visibility into what was tried and rejected.

**Why it happens:** Git's default is to show the latest. Developers squash. Iteration branches are deleted after merge.

**How to avoid:**
- **Experiment branches are preserved, not deleted.** `v1.1/skill-v1`, `v1.1/skill-v2`, etc. as long-lived refs. Written to a tags file.
- **Each variant is a separate file when useful.** `skills/health-check/v1/SKILL.md`, `skills/health-check/v2/SKILL.md`. Harness explicitly selects one.
- **Experiment log documents what each variant tried and why.** Not "we went with v3" but "v1 tried A and failed because B; v2 tried C and failed because D; v3 tried E and worked."

**Phase to address:** Phase 1 (experiment log format) + Phase 3 (skills directory structure).

**Confidence:** HIGH.

---

## Technical Debt Patterns

Shortcuts tempting during experimentation but corrosive if left in.

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| `subprocess.run(shell=True)` for `run_cl` / `run_pase` | Easier quoting | Command injection, full CLI-user RCE | Never |
| Hardcoded system credentials in `~/.ibmi/config.yaml` committed "temporarily" | Dev boots faster | Credential leak, production compromise | Never |
| Skills with `run_tool('...')` references | Faster to write | Defeats the hypothesis, creates silent coupling to toolsets.json | Never |
| "We'll add error handling later" on `run_sql` / `run_cl` | Faster prototyping | Agent silently returns bad data | Never |
| Single happy-path eval question | Fast green signal | False confidence, premature commitment | Never |
| Eager-load all skills at startup | Simpler harness | Context bloat, invalidates the skills hypothesis | Never |
| `deep_copy` without testing Skills variant isolation | Less code | Shared mutable state, cross-variant contamination | Only after verifying Agno behavior |
| Harness uses live `agentos-api` HTTP endpoint | Tests "real" path | Uvicorn reload confusion, stale code bugs | Only for final integration pass |
| Pin eval to just System Health on Sonnet 4.6 | Clean comparison | Does not tell you anything about model sensitivity | Acceptable for v1.1 — test sensitivity in v1.2 |
| Skip CL command allowlist on `run_cl` | Fewer speedbumps | Model can run destructive CL like DLTOBJ | Never with write capability enabled |
| Let the model invent SQL without `describe_object` | Lower setup cost | Wrong column names, TR-level mismatches, hallucinated schemas | Never in production; occasionally acceptable during exploratory dev if results are double-checked |
| Harness does not record model ID per run | Slimmer JSONL | Cannot reproduce, cannot diagnose cross-model contamination | Never |

---

## Integration Gotchas

Common mistakes when connecting to external services in this milestone.

| Integration | Common Mistake | Correct Approach |
|-------------|----------------|------------------|
| `ibmi` CLI in Docker | Mounting host `~/.ibmi` into container | Env vars (`DB2i_*`, `IBMI_SYSTEM`) for config; CLI installed as part of image |
| `ibmi` CLI version | Assuming dev machine and container CLI match | Pin version in `Dockerfile`; log `ibmi --version` at startup |
| `subprocess.run` + IBM i CLI | `shell=True` or string concatenation | List-of-args only, never shell=True |
| Skills + Agno `deep_copy` | Shared `Skills` object across variants | Construct fresh `Skills()` in the variant, not via `deep_copy` update |
| Harness + uvicorn reload | Testing through live HTTP endpoint with reload enabled | Run harness in-process (direct `Agent` invocation) and record git SHA |
| AgentOS registry | Parameterized `AGENT_ID` | Hardcoded literal string; separate file per variant; keep experimental agents out of AgentOS registry entirely |
| Team coordinator | Registering v1 and v2 agents with similar descriptions | v2 lives outside the team coordinator; distinct `DESCRIPTION` if it must coexist |
| `agent_models.yaml` + env vars | Stale `IXORA_AGENT_MODEL` contaminating comparisons | Harness records model per run and asserts consistency across variants |
| QSYS2 services | Assuming column exists based on training data | `describe_object` mandate; TR-level check at startup |
| `run_tool` YAML path | Assuming `USER_TOOLS_DIR` exists in container | Explicit mount; fallback detection; clear error when neither path resolves |
| MCP + CLI coexistence | Team coordinator routing arbitrarily between MCP and CLI variants | Separate coordinators or skip team registration for experimental variants |
| CI image change detection | Adding `skills/` and `harness/` directories without updating the `api` path filter in `docker-images.yml` | Update the filter when creating new top-level directories (per CLAUDE.md CI Pipeline note) |

---

## Performance Traps

Performance concerns scoped to this milestone (not the production scale v1.0 already handles).

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| Raw SQL results flooding context | Token usage climbing per turn; context window warnings | `FETCH FIRST N ROWS ONLY` on every pattern; summary-first investigation; result compression middleware | First investigation query against a production system with real job counts |
| Subprocess fork overhead per `run_sql` call | Wall-time per investigation grows linearly with tool calls | Connection pooling in CLI; batch multiple queries in one invocation where possible | Any investigation requiring >5 queries |
| Skill file loading on every request | Filesystem latency adds 100ms/request | Cache skill content in process memory; invalidate on restart | High-frequency team member invocation |
| `describe_object` called redundantly for the same table | Duplicate latency per investigation | Per-session schema cache in the IBMiShell | Multi-query investigations on the same view |
| Harness runs sequentially | Eval set takes 30+ minutes to complete | Parallelize variant comparisons; cap at 4 parallel agents to avoid MCP/DB contention | Any eval set larger than 20 questions |
| JSONL log unbounded growth | `.planning/experiments/runs.jsonl` hits hundreds of MB | Rotate monthly or per-phase; compress old phase logs | Active experimentation for >2 weeks |

---

## Security Mistakes

Domain-specific security concerns for CLI-wrapped agents on IBM i.

| Mistake | Risk | Prevention |
|---------|------|------------|
| `run_cl` without allowlist | Agent runs DLTOBJ or ENDTCP by model hallucination | Allowlist of safe DSP/WRK commands; explicit `requires_confirmation` on everything else |
| `run_pase` without input sanitization | Shell injection through backticks, `$()`, redirects | Input validation; `run_pase` is disabled by default until a clear use case exists |
| `--read-only` dropped from `run_sql` | Agent-written DDL/DML executes | `--read-only` is structural (separate method for write), not flag-optional |
| Credentials in `~/.ibmi/config.yaml` committed to git | Production IBM i credentials in public repo | `.gitignore` + pre-commit hook + `.dockerignore` + never-mount-home rule |
| Agent spawned with QSECOFR-equivalent profile | Excessive authority for any compromise | CLI identity is a dedicated least-privilege user; documented boundary |
| Harness replay with recorded credentials | Replay artifacts contain auth tokens | Harness redacts header fields before JSONL write |
| `run_sql` logs full SQL + full results to disk | Potential PII / production data in experiment log | SQL text logged; results hashed or row-counted only; full results behind a flag |
| CI experiment runs against production system | Experimental queries leak into production audit logs | Dedicated non-production IBM i or redirected test LPAR; separate CLI config per environment |
| `run_tool` executes arbitrary YAML | YAML tool could embed a write query | Validate all YAML against a schema; read-only contract enforced at the CLI level, not Python |

---

## UX Pitfalls

UX concerns for the milestone's internal audience (the team running experiments + testers reviewing results).

| Pitfall | User Impact | Better Approach |
|---------|-------------|-----------------|
| No "which variant am I talking to" signal in the UI | Tester does not know whether they are in v1 or v2; results contaminated | Explicit banner / tag in the chat indicating "System Health — Experimental (v2)" |
| No "which system am I hitting" signal | Tester hits production thinking it's dev | System ID surfaced in every agent response + UI header |
| Experiment log is private to one developer | Team misses learnings | `.planning/experiments/` committed to git, reviewed at transitions |
| Harness results only visible in console | Results lost when terminal closes | Append-only JSONL; markdown summary generated by the harness |
| No clear "this didn't work" story for negative results | v1.2 team repeats rejected approaches | `failures.md` with hypothesis + evidence + disposition per approach |
| Agent confidently reports wrong data | Tester trusts an answer without verification | Response format includes "evidence" — the SQL run + the raw key results — not just the interpretation |
| No way to rerun an eval case | Reproducibility gap | Harness CLI supports `--case <id>` to rerun any recorded case |

---

## "Looks Done But Isn't" Checklist

Things that appear complete but are missing critical pieces.

- [ ] **IBMiShell primitives:** Often missing `run_pase` allowlist or `run_cl` allowlist — verify allowlists are enforced in code, not just instructions.
- [ ] **IBMiShell primitives:** Often missing `describe_object` mandate enforcement — verify `run_sql` against QSYS2 triggers a friendly error if `describe_object` was not called in session.
- [ ] **Skills:** Often missing TR-level annotation — verify every SQL block in a skill has `# TR: ...` header.
- [ ] **Skills:** Often missing recovery clause — verify every pattern has "if this fails" fallback.
- [ ] **Skills:** Often missing "zero-`run_tool`" verification — grep `skills/` for `run_tool`, expect no matches.
- [ ] **Skills:** Often missing layer separation — verify no skill contains "you are..." or other identity text.
- [ ] **Harness:** Often missing model recording per run — check JSONL schema includes `model` column.
- [ ] **Harness:** Often missing git SHA recording per run — check JSONL schema includes `git_sha` column.
- [ ] **Harness:** Often missing failure log — `.planning/experiments/failures.md` exists and is non-empty.
- [ ] **Harness:** Often missing negative eval cases — eval set distribution is 50% edge/failure, not 100% happy path.
- [ ] **Eval runs:** Often missing human quality grading — JSONL rows have a `human_quality` field (even if null initially, must be filled before decision).
- [ ] **CLI auth:** Often missing startup health check — agentos-api logs include `ibmi ping` result on boot.
- [ ] **CLI auth:** Often missing version pin — Dockerfile has `ibmi==X.Y.Z` or equivalent.
- [ ] **Credentials:** Often missing `.gitignore` + `.dockerignore` entries for `.ibmi/`, `config.yaml`, `token.json`.
- [ ] **Team coordination:** Often missing variant isolation — v2 is NOT registered in the team coordinator for the main deployment profile.
- [ ] **AgentOS registry:** Often missing AST-literal check — `AGENT_ID` is a plain string literal in every agent file.
- [ ] **Scope:** Often missing one-agent enforcement — only `agents/system_health.py` (+ shared utilities) changed on v1.1 branches.
- [ ] **v1.2 decision memo:** Often missing — draft exists, but either has no data table or the data table is empty.

---

## Recovery Strategies

When pitfalls occur despite prevention, how to recover cheaply.

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| Scope creep to second agent (#1) | LOW | Revert to single-file branch; restart the experiment log clock; do not count prior work as "done" |
| Premature pattern commitment (#2) | MEDIUM | Pause rollout; backfill pre-registered eval questions; treat prior evidence as preliminary |
| SQL/command injection in prod (#3) | HIGH | Rotate all IBM i CLI credentials; audit `run_cl`/`run_pase` call history; add shell=True lint rule |
| TR-level column mismatch (#4) | LOW | Add TR annotation to the failing skill; add fallback SQL; log mismatch event |
| Iterating on vibes (#5) | LOW | Start keeping the JSONL log now; retroactive runs against existing questions |
| Harness over-engineering (#6) | MEDIUM | Freeze harness code; declare MVP; move all "extensions" to v1.2 backlog |
| Missing negative results (#7) | LOW | Walk through existing Git branches; populate `failures.md` from memory and commit history |
| Tool-dispatch skills (#8) | MEDIUM | Rewrite affected skills; re-run evaluation; invalidate prior measurements |
| Instruction duplication (#9) | LOW | Delete duplicated text from skills; verify instructions still stand alone |
| Loss of curated quality (#10) | MEDIUM | Run the YAML audit post-hoc; extract patterns; rewrite skills with authoritative SQL |
| Higher token usage (#11) | LOW | Add `FETCH FIRST` / summary-first patterns; re-measure |
| CLI binary missing in Docker (#12) | LOW | Add to Dockerfile; restart; verify with `ibmi ping` on startup |
| Credential leak (#13) | HIGH | Rotate credentials immediately; `git filter-repo` the historical files; audit downstream forks and image caches |
| `deep_copy` shared state (#14) | LOW | Construct variant with fresh `Skills()`; add isolation test |
| AGENT_ID AST fragility (#15) | LOW | Revert to literal string; add lint rule |
| Stale code in harness (#16) | LOW | Restart container; add git SHA assertion to harness |
| Team coordinator misrouting (#17) | LOW | Remove v2 from team registry; keep standalone |
| Model config contamination (#18) | LOW | Re-run affected comparisons after `env` cleanup; discard contaminated rows in JSONL |
| Eager skill loading (#19) | LOW | Audit `Skills()` construction; switch to on-demand loader |
| CLI output drift (#20) | LOW | Update parsing; add contract test |
| Partial output on timeout (#21) | LOW | Capture `e.stdout` in exception handler |
| Bad fixture harness (#22) | LOW | Switch to LLM-judge or human grading |
| Biased eval set (#23) | LOW | Add edge cases; rerun |
| Skill staleness (#24) | LOW | Update skill; add CI check |
| Missing recovery clauses (#25) | LOW | Annotate existing skills with fallback SQL |
| Lost experimentation artifacts (#26) | MEDIUM | Walk git reflog; tag recovered variants; document in failure log |

---

## Phase-Specific Warnings

| Phase Topic | Likely Pitfall | Mitigation |
|-------------|---------------|------------|
| Phase 1: Harness scaffolding | Harness over-engineering (#6) | Explicit 2-day budget; ~150 line MVP; no plugins |
| Phase 1: Harness scaffolding | Biased eval set (#23) | Pre-register 20 questions with 50% edge/failure distribution |
| Phase 1: Harness scaffolding | Iterating on vibes (#5) | JSONL format with `model`, `git_sha`, `human_quality` columns; no-memo-without-data rule |
| Phase 1: Harness scaffolding | Scope creep (#1) | One-agent allowlist CI check; rename milestone to "Experiment" |
| Phase 2: IBMiShell primitives | Command injection (#3) | shell=True lint rule; list-of-args contract; CL allowlist; `run_pase` disabled by default |
| Phase 2: IBMiShell primitives | CLI binary availability (#12) | Dockerfile pin; startup health check; version assertion |
| Phase 2: IBMiShell primitives | Credential leak (#13) | `.gitignore` + `.dockerignore` + pre-commit hook; env vars only |
| Phase 2: IBMiShell primitives | Partial output on timeout (#21) | Capture `e.stdout` in exception handler |
| Phase 2: IBMiShell primitives | Restart vs. reload (#16) | Harness runs in-process, not via HTTP |
| Phase 2: IBMiShell primitives | AgentOS AST fragility (#15) | Literal string `AGENT_ID`; experimental agents outside registry |
| Phase 2: IBMiShell primitives | `deep_copy` shared state (#14) | Fresh `Skills()` in variant construction; isolation test |
| Phase 2: IBMiShell primitives | Team routing confusion (#17) | v2 not in team; distinct descriptions if coexisting |
| Phase 3: Skills authoring | Tool-dispatch skills (#8) | Zero-`run_tool` rule; skill review checklist |
| Phase 3: Skills authoring | Instruction duplication (#9) | Layer boundaries doc; skill lint |
| Phase 3: Skills authoring | Loss of curated quality (#10) | YAML audit completes before skill authoring |
| Phase 3: Skills authoring | TR-level SQL mismatch (#4) | TR annotation on every pattern; fallback SQL |
| Phase 3: Skills authoring | Missing recovery (#25) | "If this fails" clause mandatory |
| Phase 3: Skills authoring | Eager skill loading (#19) | Verify on-demand via token delta measurement |
| Phase 3: Skills authoring | Skill staleness (#24) | CI check against live describe_object |
| Phase 4: Evaluation | Premature commitment (#2) | Numeric thresholds pre-registered; blind A/B |
| Phase 4: Evaluation | Higher token usage in practice (#11) | Token column in JSONL; net-positive required for commit |
| Phase 4: Evaluation | Model config contamination (#18) | Model assertion in harness; reset env vars at start |
| Phase 4: Evaluation | Missing negative results (#7) | `failures.md` non-empty precondition |
| Phase 5: Findings capture | Lost experimentation artifacts (#26) | Experiment branches preserved; variants in separate files |
| Phase 5: Findings capture | Scope creep into v1.2 rollout (#1) | v1.2 decision memo gates further migration |

---

## Pitfall-to-Phase Mapping

How roadmap phases should address these pitfalls.

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| #1 Scope creep | Phase 1 | CI allowlist check; transition review asks "did you touch non-System Health files?" |
| #2 Premature commitment | Phase 1 + Phase 4 | Pre-registered eval questions exist before phase 2; numeric thresholds enforced before phase 5 |
| #3 Command injection | Phase 2 | Semgrep/ruff rule for `shell=True`; code review; no `run_pase` without allowlist |
| #4 TR-level column mismatch | Phase 2 + Phase 3 | Startup TR check in IBMiShell; TR annotation on every skill pattern; eval case against older TR |
| #5 Iterating on vibes | Phase 1 + Phase 4 | JSONL log exists; N runs threshold before decision; no memo without data |
| #6 Harness over-engineering | Phase 1 | Line count limit; time budget; no plugin architecture |
| #7 Missing negative results | All phases | `failures.md` non-empty at every transition |
| #8 Tool-dispatch skills | Phase 3 | `grep -r run_tool skills/` returns zero; skill review |
| #9 Instruction duplication | Phase 3 | Layer boundaries doc; skill lint for identity phrases |
| #10 Loss of curated quality | Phase 3 | YAML audit artifact exists before skills authoring |
| #11 Higher token usage | Phase 4 | Token metric in JSONL; summary-first patterns in skills |
| #12 CLI binary availability | Phase 2 | Dockerfile pin; `ibmi ping` on agentos-api startup; `ibmi --version` in logs |
| #13 Credential leak | Phase 2 | `.gitignore`/`.dockerignore` review; pre-commit hook; no host-home volume mounts |
| #14 `deep_copy` shared state | Phase 2 | Explicit variant isolation test; fresh Skills instance |
| #15 AGENT_ID AST fragility | Phase 2 | AST lint rule; experimental agents outside AgentOS registry |
| #16 Restart vs. reload | Phase 1 | Harness runs in-process; git SHA recorded per run |
| #17 Team routing confusion | Phase 2 | v2 not in `_STANDALONE_AGENT_MODULES`; docs updated |
| #18 Model config contamination | Phase 1 | Model assertion in harness; model column in JSONL |
| #19 Eager skill loading | Phase 3 | Token delta measurement; skills loaded on demand |
| #20 CLI output drift | Phase 2 | Version pin; contract tests on JSON shape |
| #21 Partial output on timeout | Phase 2 | Exception handler captures `e.stdout` |
| #22 Bad fixture harness | Phase 1 | Structural assertions + LLM-judge, not content-matching |
| #23 Biased eval set | Phase 1 | Distribution check: 50% edge/failure |
| #24 Skill staleness | Phase 3 | CI check against live `describe_object` |
| #25 Missing recovery clauses | Phase 3 | Every SQL pattern has a fallback clause |
| #26 Lost experimentation artifacts | Phase 3 + Phase 5 | Experiment branches preserved; failures.md documents variants |

---

## Sources

### Direct references

- Issue #87 — "Seeing Like an IBM i Agent" (`/tmp/issue-87.txt`) — the driving hypothesis, including the explicit risk table this document expands on.
- `CLAUDE.md` (project) — workflow rules: `uv run`, Docker restart, AST `AGENT_ID`, CI filter updates.
- `agents/tools/ibmi_cli.py` — current subprocess wrapper pattern; `_run_cli` list-of-args approach; exit code semantics.
- `agents/system_health.py` — current MCP+skills agent, the sandbox for v1.1 experimentation.
- `agents/utils/lazy_mcp.py` — current MCP lazy-connection pattern (what v1.1 is moving away from for System Health only).
- `agents/utils/common.py` — `SQL_POLICY` currently in force; TR-level warning text already present.
- `agents/utils/toolsets.py` — `mcp_tools()` factory, LazyMCPTools activation; confirms MCP stays for non-experimental agents.
- `agents/agent_builder.py` — reference implementation of the CLI-only agent pattern (no MCP, no skills yet).
- `.planning/PROJECT.md` — v1.1 milestone goals, scope boundaries, Out of Scope section.

### External references

- **Anthropic, "Seeing Like an Agent" (April 2026)** — [claude.com/blog/seeing-like-an-agent](https://claude.com/blog/seeing-like-an-agent) — the philosophy issue #87 is applying. Key insight: "As Claude gets more capable, the tools that serve it have to evolve too."
- **Anthropic, "Equipping agents for the real world with Agent Skills"** — [anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills) — progressive disclosure philosophy.
- **Anthropic, "Demystifying Evals for AI Agents"** — [anthropic.com/engineering/demystifying-evals-for-ai-agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) — pre-registered eval cases, assertions, blind grading.
- **Anthropic skill-creator 2.0 update (March 2026)** — [tessl.io/blog/anthropic-brings-evals-to-skill-creator](https://tessl.io/blog/anthropic-brings-evals-to-skill-creator-heres-why-thats-a-big-deal/) — Create, Eval, Improve, Benchmark modes; executor/grader/comparator/analyzer sub-agents.
- **"How to Use Claude Code Skills Without Making These 3 Common Mistakes" (MindStudio)** — [mindstudio.ai/blog/claude-code-skills-common-mistakes-guide](https://www.mindstudio.ai/blog/claude-code-skills-common-mistakes-guide) — undertriggering, overtriggering, vague descriptions.
- **Claude Code context bloat bug report** — [github.com/anthropics/claude-code/issues/29971](https://github.com/anthropics/claude-code/issues/29971) — skills + CLAUDE.md + tool definitions duplicated, ~100 tokens per skill at startup.
- **"Seeing Like an Agent" in practice (Text-to-SQL)** — [medium.com/@shakthiram7787/anthropic-skills-for-text-to-sql-what-i-learned-building-a-skills-anchored-chat-agent](https://medium.com/@shakthiram7787/anthropic-skills-for-text-to-sql-what-i-learned-building-a-skills-anchored-chat-agent-7edf0c5bb188) — recovery loop improved SQL execution from 61.9% to 95.2%.
- **Python subprocess docs** — [docs.python.org/3/library/subprocess.html](https://docs.python.org/3/library/subprocess.html) — list-of-args vs `shell=True`; `TimeoutExpired.stdout` for partial output.
- **Semgrep: Python command injection cheat sheet** — [semgrep.dev/docs/cheat-sheets/python-command-injection](https://semgrep.dev/docs/cheat-sheets/python-command-injection) — avoidance patterns.
- **Snyk: LiteLLM PyPI supply-chain compromise (March 2026)** — [snyk.io/blog/poisoned-security-scanner-backdooring-litellm](https://snyk.io/blog/poisoned-security-scanner-backdooring-litellm/) — subprocess injection in LLM stacks is a real, current attack.
- **"AI Agent Anti-Patterns Part 1: Architectural Pitfalls That Break Enterprise Agents" (March 2026)** — [achan2013.medium.com/ai-agent-anti-patterns-part-1](https://achan2013.medium.com/ai-agent-anti-patterns-part-1-architectural-pitfalls-that-break-enterprise-agents-before-they-32d211dded43) — enterprise agent failure modes.
- **"Agent Harness Engineering Guide 2026"** — [qubittool.com/blog/agent-harness-evaluation-guide](https://qubittool.com/blog/agent-harness-evaluation-guide) — harness construction pitfalls.
- **"How to Build an Evaluation Harness for Your AI Agent" (Micheal Lanham)** — [medium.com/@Micheal-Lanham/how-to-build-an-evaluation-harness](https://medium.com/@Micheal-Lanham/how-to-build-an-evaluation-harness-for-your-ai-agent-before-it-books-the-wrong-flight-84de83a47207) — "eval harness often ends up taking more work than building the agent itself."
- **"Trustworthy AI Agents: Deterministic Replay"** — [sakurasky.com/blog/missing-primitives-for-trustworthy-ai-part-8](https://www.sakurasky.com/blog/missing-primitives-for-trustworthy-ai-part-8/) — replay requires the agent to behave the same under record/replay.
- **"4 Frameworks to Test Non-Deterministic AI Agent Behavior"** — [datagrid.com/blog/4-frameworks-test-non-deterministic-ai-agents](https://datagrid.com/blog/4-frameworks-test-non-deterministic-ai-agents) — non-determinism handling.
- **Braintrust: "What is agent evaluation?"** — [braintrust.dev/articles/agent-evaluation](https://www.braintrust.dev/articles/agent-evaluation) — happy path vs. edge cases, 20-30% edge coverage.
- **Evidently AI: "What is an LLM evaluation framework?"** — [evidentlyai.com/blog/llm-evaluation-framework](https://www.evidentlyai.com/blog/llm-evaluation-framework) — dataset distribution best practices.
- **Agent Leaderboard / Agent Score on tool-calling** — [huggingface.co/blog/pratikbhavsar/agent-leaderboard](https://huggingface.co/blog/pratikbhavsar/agent-leaderboard) — wrong-tool-avoidance; tool call count is a misleading proxy.
- **IBM "Add columns to QSYS2.SYSPROGRAMSTMTSTAT"** — [ibm.com/support/pages/add-columns-qsys2sysprogramstmtstat](https://www.ibm.com/support/pages/add-columns-qsys2sysprogramstmtstat-sql-dependency-level-and-ibm-i-service-dependency-level) — TR-level column versioning is real.
- **"How IBM Improved The Database With IBM i 7.6" (IT Jungle, April 2025)** — [itjungle.com/2025/04/28/how-ibm-improved-the-database-with-ibm-i-7-6](https://www.itjungle.com/2025/04/28/how-ibm-improved-the-database-with-ibm-i-7-6/) — column additions per TR.
- **QSYS2.SYSDISKSTAT docs** — [ibm.com/support/pages/qsys2sysdiskstat](https://www.ibm.com/support/pages/qsys2sysdiskstat) — TR-gated columns return NULL on older TRs.
- **"Eliminating Token Bloat in MCP through Generative Code Stubs" (Glama, Dec 2025)** — [glama.ai/blog/2025-12-14-code-execution-with-mcp-architecting-agentic-efficiency](https://glama.ai/blog/2025-12-14-code-execution-with-mcp-architecting-agentic-efficiency) — token bloat from raw tool outputs.
- **Headroom: Context Optimization Layer** — [github.com/chopratejas/headroom](https://github.com/chopratejas/headroom) — 70-90% token savings on tool outputs.
- **uvicorn reload + Docker volume issues** — [github.com/Kludex/uvicorn/discussions/1893](https://github.com/Kludex/uvicorn/discussions/1893) — validates the "restart Docker after code changes" rule in CLAUDE.md.
- **Docker volume mount security** — [redfoxsec.com/blog/insecure-volume-mounts-in-docker](https://redfoxsec.com/blog/insecure-volume-mounts-in-docker/) — home-directory mounting risks.
- **Asana scope creep 2025 research** — [asana.com/resources/what-is-scope-creep](https://asana.com/resources/what-is-scope-creep) — "52% of all projects fail to meet their original objectives" due to scope creep.
- **OWASP MCP02:2025 — Privilege Escalation via Scope Creep** — [owasp.org/www-project-mcp-top-10/2025/MCP02](https://owasp.org/www-project-mcp-top-10/2025/MCP02-2025%E2%80%93Privilege-Escalation-via-Scope-Creep) — scope creep in agent permissioning.
- **Ezinsights: "Improving Text-to-SQL Accuracy with Schema-Aware Reasoning"** — [ezinsights.ai/schema-aware-text-to-sql](https://ezinsights.ai/schema-aware-text-to-sql/) — hallucinated columns and schema validation.
- **Agno framework docs** — [docs.agno.com](https://docs.agno.com) — `deep_copy`, Team, Skills APIs (caveat: gotchas not documented; verification required).

---

*Pitfalls research for: Ixora v1.1 Agent Design Experimentation milestone*
*Researched: 2026-04-13*
*Researcher confidence: HIGH on process pitfalls, HIGH on CLI/subprocess pitfalls, HIGH on SQL-TR-level pitfalls, MEDIUM on Agno-specific pitfalls (require verification against Agno internals), MEDIUM on harness pitfalls (predicted from patterns, not yet observed in this codebase).*
