---
phase: 04-cli-system-health-rd
plan: 06
type: execute
wave: 4
depends_on: [05]
files_modified:
  - .planning/experiments/canonical-questions.md
  - .planning/experiments/skill-iteration-log.md
  - .planning/experiments/observations.md
  - .planning/experiments/README.md
  - .agents/skills/health-check-sql/SKILL.md
autonomous: false
requirements: [EXP-01, EXP-02]
tags: [r-and-d, ibmi, repl, findings-capture, interactive]
must_haves:
  truths:
    - "Developer has run the 3 canonical System Health questions against `system-health-cli` via REPL"
    - "Answers visibly use SQL patterns from the `health-check-sql` skill, NOT MCP tool names"
    - "Developer has iterated on the skill at least once based on REPL observations"
    - "`.planning/experiments/observations.md` contains 2-3 concrete observations about the pattern"
    - "Existing MCP-based `system_health_agent` still works (no regression)"
    - "`teams/ibmi_team.py` still does NOT route to the experimental agent (AGT-04 regression check)"
  artifacts:
    - path: ".planning/experiments/canonical-questions.md"
      provides: "The 3 canonical questions + each REPL run's redacted transcript"
      contains: "QMAXACTLVL"
    - path: ".planning/experiments/skill-iteration-log.md"
      provides: "Before/after of >=1 skill iteration with rationale"
      contains: "Iteration 1"
    - path: ".planning/experiments/observations.md"
      provides: "2-3 concrete observations about the CLI + skill + IBMiShell pattern"
      contains: "Observation"
      min_lines: 30
    - path: ".agents/skills/health-check-sql/SKILL.md"
      provides: "Skill with at least one iteration applied"
      contains: "QSYS2"
  key_links:
    - from: ".planning/experiments/observations.md"
      to: "v1.2 planning"
      via: "explicit recommendations or open questions feed the next milestone"
      pattern: "v1\\.2"
    - from: ".planning/experiments/canonical-questions.md"
      to: ".agents/skills/health-check-sql/SKILL.md"
      via: "Trace output grep-proves the SQL came from the skill patterns"
      pattern: "Pattern"
---

<objective>
Interactively run the 3 canonical System Health questions (CPU load, top storage consumers, QMAXACTLVL) against the experimental `system-health-cli` agent via the REPL, observe whether answers use the skill's SQL patterns vs invented SQL, iterate on the skill at least once based on what worked or didn't, and capture 2-3 concrete observations that inform v1.2+ decisions.

This plan is inherently interactive. The developer observes behavior, makes judgment calls about skill iterations, and writes freeform notes. Execution agents should understand that the `autonomous: false` flag means the plan has a checkpoint for the human to run REPL sessions and write observations — the agent CANNOT substitute its own observations for human experimental judgment.

Purpose: The actual deliverable of Phase 4. Everything before this was infrastructure.
Output: Canonical question transcripts, iteration log, observations.md — all in `.planning/experiments/`.

Requirements:
- **EXP-01**: Informal notes on what worked and didn't work captured in `.planning/experiments/` (freeform markdown)
- **EXP-02**: 2-3 concrete observations about the CLI + skill + IBMiShell pattern that inform next milestone

CAUTION for the execution agent: this plan has a human-verify checkpoint. DO NOT write observations.md autonomously without the human running REPL sessions. The agent's role is to SCAFFOLD the files and RUN the REPL commands at the human's direction, not to hallucinate observations.
</objective>

<execution_context>
@$HOME/.claude/get-shit-done/workflows/execute-plan.md
@$HOME/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@.planning/PROJECT.md
@.planning/ROADMAP.md
@.planning/STATE.md
@.planning/phases/04-cli-system-health-rd/04-CONTEXT.md
@.planning/phases/04-cli-system-health-rd/04-01-empirical-baseline-SUMMARY.md
@.planning/phases/04-cli-system-health-rd/04-04-health-check-sql-skill-SUMMARY.md
@.planning/phases/04-cli-system-health-rd/04-05-experimental-agent-SUMMARY.md
@.planning/experiments/open-questions.md
@./CLAUDE.md
@.agents/skills/health-check-sql/SKILL.md
@agents/experimental/system_health_cli.py
@agents/instructions/ibmi-system-health-cli.md
@cli.py
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Scaffold the experiments files and run pre-checks</name>
  <files>.planning/experiments/canonical-questions.md, .planning/experiments/skill-iteration-log.md, .planning/experiments/observations.md, .planning/experiments/README.md</files>
  <read_first>
    - .planning/experiments/README.md (from Plan 01 — update the TOC to include the new files)
    - .planning/experiments/open-questions.md (Q4 result — whether `Skills.reload()` works without rebinding, determines iteration loop)
    - .agents/skills/health-check-sql/SKILL.md (the skill under test — 3-5 SQL patterns)
    - agents/experimental/system_health_cli.py (confirm it imports cleanly)
  </read_first>
  <action>
    Create three new files in `.planning/experiments/` and update the README index. These files are empty scaffolds at this stage — they are populated in Task 2 (by human) and Task 3 (agent, with human input).

    **File 1: `.planning/experiments/canonical-questions.md`** — pre-populated with 3 questions and empty run sections.

    Structure the file with:
    - H1 title: "Canonical System Health Questions — Phase 4 REPL Runs"
    - Intro paragraph referencing the 3 canonical questions from Phase 4 CONTEXT.md Success Criterion #1
    - A "Rule" paragraph: the agent MUST call `run_sql` with SQL text that came from `health-check-sql` SKILL.md patterns. Invented SQL or MCP tool name references are findings.
    - Three `## Qn:` sections (Q1, Q2, Q3). For each:
      - One-line expected skill pattern reference (e.g. "Expected skill pattern used: Pattern 1 — Overall system snapshot")
      - `### Run 1` subsection with fields: Date, Skill version (pre-iteration), "Transcript (redacted)" fenced code block with a placeholder, "Did the agent use a skill SQL pattern?" YES/NO/PARTIAL, "Which pattern?" line, "Notes:" line
    - Final `## Post-iteration re-runs` section explaining that after Task 2's iteration, `### Run 2` sections get added

    The 3 questions:
    - Q1: "What is the current CPU load on the system?" — expected Pattern 1 (QSYS2.SYSTEM_STATUS)
    - Q2: "Who is consuming the most storage on the system?" — expected Pattern 3 (QSYS2.ASP_INFO or QSYS2.USER_STORAGE)
    - Q3: "What is QMAXACTLVL set to on this system?" — expected Pattern 5 (QSYS2.SYSTEM_VALUE_INFO) OR the `run_cl("DSPSYSVAL QMAXACTLVL")` recovery clause from the skill

    Include explicit instruction in the file: "Redact any IBM i hostname, username, or password to `<host>`, `<user>`, `<password>` before committing."

    **File 2: `.planning/experiments/skill-iteration-log.md`** — empty scaffold for skill iteration entries.

    Structure:
    - H1 title: "Skill Iteration Log — health-check-sql"
    - Intro: "Freeform log of iterations applied to `.agents/skills/health-check-sql/SKILL.md` during Phase 4 REPL exploration. Minimum: 1 iteration (EXP-01)."
    - Format description (4 bullets): "What triggered it", "What changed (diff summary)", "Why it changed (hypothesis)", "Whether re-run showed improvement"
    - `## Iteration 1` section with placeholder fields: Triggered by, Before (excerpt, fenced block), After (excerpt, fenced block), Hypothesis, Re-run result, Verdict

    **File 3: `.planning/experiments/observations.md`** — empty scaffold for Task 3.

    Structure:
    - H1 title: "Phase 4 Observations — CLI + Skill + IBMiShell Pattern"
    - Intro: "Concrete observations (minimum 2, target 3) from REPL exploration that inform whether to migrate additional agents in v1.2+ (EXP-02)."
    - Three `## Observation N` placeholder sections. Each with empty fields: "Finding:", "Evidence:", "Implication for v1.2:"
    - Final section: `## Open questions surfaced during REPL exploration` with a note "list any new open questions that emerged — these feed next milestone scoping"

    **File 4: Update `.planning/experiments/README.md`** TOC to list the new files. Add a `## Contents` section (if not already present) listing:
    - `open-questions.md` — Phase 4 empirical baseline (Plan 01)
    - `canonical-questions.md` — 3 canonical System Health questions + REPL runs (Plan 06)
    - `skill-iteration-log.md` — skill iterations applied during REPL (Plan 06)
    - `observations.md` — concrete findings for v1.2 input (Plan 06)

    **Pre-run checks the agent runs (no files modified by these):**

    1. Confirm experimental agent loads:
    ```bash
    IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from cli import load_agent; agent = load_agent('system-health-cli'); print(f'Loaded: {agent.id}'); print(f'Tools count: {len(agent.tools)}')"
    ```
    Expected: `Loaded: ibmi-system-health-cli` and a non-zero tools count.

    2. Confirm MCP agent still works (regression check):
    ```bash
    uv run python -c "from cli import load_agent; agent = load_agent('system-health'); print(f'MCP agent still loads: {agent.id}')"
    ```

    3. Confirm teams untouched (AGT-04 regression check):
    ```bash
    grep -nE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py && echo FAIL || echo OK
    ```
    Expected: `OK` (grep finds nothing, echoes OK).

    All three checks must pass. If any fails, STOP and return to the prior plan.

    No Python code changes in this task. No ruff/mypy required. No docker restart required.
  </action>
  <verify>
    <automated>test -f .planning/experiments/canonical-questions.md && test -f .planning/experiments/skill-iteration-log.md && test -f .planning/experiments/observations.md && grep -q canonical-questions.md .planning/experiments/README.md && ! grep -qE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py</automated>
  </verify>
  <acceptance_criteria>
    - `test -f .planning/experiments/canonical-questions.md` exits 0
    - `test -f .planning/experiments/skill-iteration-log.md` exits 0
    - `test -f .planning/experiments/observations.md` exits 0
    - `grep -c '^## Q[1-3]:' .planning/experiments/canonical-questions.md` returns 3
    - `grep -q 'QMAXACTLVL' .planning/experiments/canonical-questions.md` exits 0 (Q3 references the target system value)
    - `grep -qi 'storage' .planning/experiments/canonical-questions.md` exits 0 (Q2 references storage)
    - `grep -q 'CPU' .planning/experiments/canonical-questions.md` exits 0 (Q1 references CPU)
    - `grep -q 'canonical-questions.md' .planning/experiments/README.md` exits 0 (TOC updated)
    - `grep -q 'skill-iteration-log.md' .planning/experiments/README.md` exits 0
    - `grep -q 'observations.md' .planning/experiments/README.md` exits 0
    - AGT-04 regression: `grep -qE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py` exits 1 (no match)
    - Experimental agent still loads: `IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from cli import load_agent; assert load_agent('system-health-cli').id == 'ibmi-system-health-cli'"` exits 0
    - MCP agent still loads (regression): `uv run python -c "from cli import load_agent; assert load_agent('system-health').id == 'ibmi-system-health'"` exits 0
  </acceptance_criteria>
  <done>
    Four experiments files exist (three new scaffolds, one updated TOC). Pre-run checks all pass. Ready for the human-verify checkpoint in Task 2.
  </done>
</task>

<task type="checkpoint:human-verify" gate="blocking">
  <name>Task 2: Human runs REPL exploration and captures transcripts + iteration</name>
  <files>.planning/experiments/canonical-questions.md, .planning/experiments/skill-iteration-log.md, .agents/skills/health-check-sql/SKILL.md</files>
  <action>CHECKPOINT — human-driven. The execution agent must NOT write transcripts or iteration content. See `<how-to-verify>` below for the steps the human executes. The agent's role during this task is to (a) present the steps to the human, (b) stand by while the human runs the REPL on the host, (c) accept the human's pasted transcripts into the scaffolded files when they ask, (d) wait for the `iteration complete` resume signal. All file modifications in this task are at human direction only.</action>
  <verify>Human confirms with `iteration complete` signal. At that point, Task 3 Step 1 reads the populated files and runs grep-based structural checks. No automated command runs during this checkpoint task itself.</verify>
  <done>Human has captured Run 1 for all 3 questions in `.planning/experiments/canonical-questions.md`, documented at least 1 skill iteration (before/after + rationale) in `.planning/experiments/skill-iteration-log.md`, applied that iteration to `.agents/skills/health-check-sql/SKILL.md` without breaking Plan 04 tripwires, and captured at least one post-iteration Run 2. Human replies `iteration complete` (or `issue: ...` if blocked).</done>
  <what-built>
    Phase 4 infrastructure is complete (Plans 01-05). The experimental `system-health-cli` agent loads, uses `IBMiCLITools` + `health-check-sql` skill, and is reachable via `uv run python cli.py --agent system-health-cli`. Task 1 scaffolded the experiment capture files.

    Now the human must drive the REPL exploration — the agent cannot substitute its own judgment for observation of real behavior. This is the actual R&D deliverable.
  </what-built>
  <how-to-verify>
    **Step 1: Start the REPL**

    In your terminal on the host (NOT inside the container):
    ```
    IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --agent system-health-cli
    ```

    Expected: banner shows `Interactive Agent CLI (active: system-health-cli)`.

    **Step 2: Run the 3 canonical questions, one at a time, and paste transcripts**

    For each question below:
    1. Type the question at the `[system-health-cli] >` prompt
    2. Watch the tool-call trace (the stream shows which SQL text the agent passed to `run_sql`)
    3. After the response completes, copy the transcript into `.planning/experiments/canonical-questions.md` under the appropriate `### Run 1` section
    4. Redact any IBM i hostname, username, or password to `<host>`, `<user>`, `<password>`
    5. Fill in the "Did the agent use a skill SQL pattern?" / "Which pattern?" lines

    **Q1:** `What is the current CPU load on the system?`
    - Expected: agent loads `health-check-sql` skill, calls `run_sql` with SQL containing `QSYS2.SYSTEM_STATUS` + `RESET_STATISTICS` + `DETAILED_INFO` (Pattern 1)
    - If the SQL doesn't match Pattern 1 exactly, note what it used instead

    **Q2:** `Who is consuming the most storage on the system?`
    - Expected: agent calls `run_sql` referencing `QSYS2.ASP_INFO` or `QSYS2.USER_STORAGE` (Pattern 3)

    **Q3:** `What is QMAXACTLVL set to on this system?`
    - Expected: agent calls `run_sql` referencing `QSYS2.SYSTEM_VALUE_INFO` + `WHERE SYSTEM_VALUE_NAME = 'QMAXACTLVL'` (Pattern 5)
    - ALTERNATIVELY: agent uses `run_cl("DSPSYSVAL QMAXACTLVL")` as the skill's recovery clause. Both are acceptable — capture which.

    **Step 3: Decide on ONE skill iteration**

    Pick ONE thing that didn't work or could be clearer based on the 3 runs. Examples:
    - If the agent picked the wrong pattern: rephrase the pattern's "Use when" heading to be more specific
    - If the agent hit a TR-level NULL that wasn't flagged: tighten the TR note wording
    - If the agent invented SQL instead of using the pattern: add a stronger "use this, not training data" callout
    - If all three runs were perfect: pick the weakest pattern and add a 4th canonical question (e.g. "how is memory looking?") to validate it under Pattern 4

    Document the iteration in `.planning/experiments/skill-iteration-log.md` BEFORE changing the skill. The before/after excerpts are the proof.

    **Step 4: Apply the iteration to `.agents/skills/health-check-sql/SKILL.md`**

    Edit the file. Keep it under 500 lines. Keep the frontmatter valid. Re-check the tool-dispatch tripwires from Plan 04's acceptance criteria:
    - `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` must return 0
    - The 13-MCP-tool grep must return 0

    **Step 5: Re-run the affected question(s) post-iteration**

    Simplest path: `/quit` the REPL, re-launch with the same command. (If Q4 from `open-questions.md` confirmed `Skills.reload()` works without rebinding, you can optionally try the hot-reload path — but the quit-and-relaunch is more reliable.)

    Paste the re-run transcript into the affected `## Qn` section as `### Run 2`.

    **Step 6: Signal when done**

    When all three questions have Run 1 captured, the iteration log has at least one entry with a re-run, and you're ready for the observations step, reply with `iteration complete` plus any notes on what surprised you.

    **DO NOT:**
    - Skip redaction (credentials in committed files is a scope violation)
    - Write `observations.md` yet — that's Task 3 after this checkpoint
    - Touch `agents/system_health.py` (MCP agent) or `teams/ibmi_team.py` (routing) — any change to those is a scope violation
    - Add new agents to other modules
  </how-to-verify>
  <resume-signal>Reply with `iteration complete` to proceed to Task 3 (observations writeup), or `issue: {description}` if something blocks.</resume-signal>
</task>

<task type="auto" tdd="false">
  <name>Task 3: Assist the human in writing 2-3 observations</name>
  <files>.planning/experiments/observations.md</files>
  <read_first>
    - .planning/experiments/canonical-questions.md (after human populated Run 1 + Run 2 sections in Task 2)
    - .planning/experiments/skill-iteration-log.md (after human documented the iteration)
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (lines 154-164 — what "success looks like" at phase completion)
  </read_first>
  <action>
    This task populates `.planning/experiments/observations.md` based on what the human captured in Task 2.

    **IMPORTANT:** The agent is NOT authorized to invent observations from imagination. The role here is to READ the canonical-questions.md transcripts and iteration log, then ASK the human one open-ended question at a time and TYPE UP their answers in the right format.

    **Step 1: Read the human-populated files**

    Read `.planning/experiments/canonical-questions.md` and `.planning/experiments/skill-iteration-log.md` carefully. Look for:
    - Which question runs succeeded vs failed vs partially succeeded
    - Whether the agent used the skill patterns or invented SQL
    - What the iteration addressed and whether the re-run improved
    - Any surprising behaviors the human flagged in the Notes lines

    **Step 2: Surface a candidate observation list to the human**

    Based on what is actually in those files (not what you imagine), propose 3-4 potential observations as bullet points in chat:
    - "Observation candidate A: {what the transcripts suggest}"
    - "Observation candidate B: ..."
    - "Observation candidate C: ..."
    - "Observation candidate D (optional): ..."

    Use ONLY what the transcripts support. If a pattern has no evidence in the captured runs, do NOT propose an observation about it.

    **Step 3: Ask the human**

    "Which of these do you want to keep as concrete observations? Rewrite them in your own words if you want — I'll type them into the file."

    Wait for human response. If the human wants to edit freeform, support that (just save what they type). If they approve 2-3 candidates, populate `observations.md` using those.

    **Step 4: For each approved observation, fill out the template**

    For each observation, fill out three sections:
    - **Finding:** 1-2 sentences — what was observed
    - **Evidence:** reference specific line(s) in canonical-questions.md or skill-iteration-log.md (e.g. "see Q2 Run 1, line 42")
    - **Implication for v1.2:** 1-3 sentences — what this means for whether to migrate other agents, whether to build a harness, whether the pattern generalizes

    **Step 5: Open questions**

    Ask the human: "Any new open questions that came up during REPL exploration? I'll add them to the end of observations.md." Type up whatever they offer into the `## Open questions surfaced during REPL exploration` section.

    **Step 6: Verify the file is well-formed** (agent runs, no human input):
    ```bash
    grep -c '^## Observation [0-9]' .planning/experiments/observations.md
    wc -l .planning/experiments/observations.md
    ```
    Expect: 2-3 observation sections, total line count 30 or more.

    **Step 7: Final regression checks (agent runs, no human required)**

    Run these 5 regression checks sequentially:

    1. AGT-04 regression:
    ```bash
    grep -qE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py && echo FAIL || echo OK
    ```

    2. MCP agent not regressed:
    ```bash
    uv run python -c "from cli import load_agent; load_agent('system-health')"
    ```

    3. Experimental agent still loads:
    ```bash
    IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from cli import load_agent; load_agent('system-health-cli')"
    ```

    4. Skill still passes Plan 04 tripwires:
    ```bash
    grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md
    grep -cE '\bsystem_status\b|\bmemory_pools\b|\bactive_job_info\b|\btemp_storage_buckets\b|\bsystem_values\b|\bjoblog_info\b|\bsystem_value_lookup\b|\bhttp_server\b|\bremote_connections\b|\bcollection_services\b|\bcollection_categories\b|\bsystem_activity\b|\bunnamed_temp_storage\b' .agents/skills/health-check-sql/SKILL.md
    ```
    Both counts must be 0.

    5. Skill still within line budget:
    ```bash
    wc -l .agents/skills/health-check-sql/SKILL.md
    ```
    Must be 500 or less.

    All five regression checks must pass. If any fails, document in `observations.md` under a new `## Blockers` section and STOP — the phase cannot be marked complete with a regression.

    **No Python code changed; no ruff/mypy required in this task.** The only file written by the agent is `.planning/experiments/observations.md`. The skill edits from Task 2 are already committed by then.
  </action>
  <verify>
    <automated>test -f .planning/experiments/observations.md && [ $(grep -c '^## Observation [0-9]' .planning/experiments/observations.md) -ge 2 ] && [ $(grep -c '^## Observation [0-9]' .planning/experiments/observations.md) -le 4 ] && [ $(wc -l < .planning/experiments/observations.md) -ge 30 ] && ! grep -qE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py && [ $(grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md) -eq 0 ]</automated>
  </verify>
  <acceptance_criteria>
    - `test -f .planning/experiments/observations.md` exits 0
    - `grep -c '^## Observation [0-9]' .planning/experiments/observations.md` returns 2, 3, or 4
    - `wc -l < .planning/experiments/observations.md` returns 30 or more
    - `grep -q 'Finding:' .planning/experiments/observations.md` exits 0 (each observation has a Finding line)
    - `grep -q 'Evidence:' .planning/experiments/observations.md` exits 0
    - `grep -q 'Implication for v1.2' .planning/experiments/observations.md` exits 0 (EXP-02 requires v1.2 relevance)
    - AGT-04 regression: `grep -qE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py` exits 1
    - MCP agent not regressed: `uv run python -c "from cli import load_agent; assert load_agent('system-health').id == 'ibmi-system-health'"` exits 0
    - Experimental agent still loads: `IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from cli import load_agent; assert load_agent('system-health-cli').id == 'ibmi-system-health-cli'"` exits 0
    - Skill tool-dispatch tripwire: `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` returns 0
    - Skill 13-MCP-tool tripwire: `grep -cE '\bsystem_status\b|\bmemory_pools\b|\bactive_job_info\b|\btemp_storage_buckets\b|\bsystem_values\b|\bjoblog_info\b|\bsystem_value_lookup\b|\bhttp_server\b|\bremote_connections\b|\bcollection_services\b|\bcollection_categories\b|\bsystem_activity\b|\bunnamed_temp_storage\b' .agents/skills/health-check-sql/SKILL.md` returns 0
    - Skill line budget: `[ $(wc -l < .agents/skills/health-check-sql/SKILL.md) -le 500 ]`
    - `grep -c '^## Q[1-3]:' .planning/experiments/canonical-questions.md` returns 3 (structure preserved)
    - `grep -q '### Run 1' .planning/experiments/canonical-questions.md` exits 0 (at least Run 1 captured by human)
    - Iteration log populated: `grep -c '^## Iteration [0-9]' .planning/experiments/skill-iteration-log.md` returns 1 or more
    - No credentials leaked to committed files: `grep -iE 'password|secret' .planning/experiments/canonical-questions.md .planning/experiments/observations.md .planning/experiments/skill-iteration-log.md` returns no matches that look like actual credentials (allow docstring-style mentions)
  </acceptance_criteria>
  <done>
    observations.md has 2-3 concrete observations tied to transcript evidence, each with a v1.2 implication. All 5 regression checks pass. EXP-01 and EXP-02 satisfied. Phase 4 success criteria from CONTEXT.md lines 154-164 all checkable against the committed files.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| REPL session output <-> `.planning/experiments/` files | Transcripts must be redacted before commit — hostnames, usernames, passwords never in git |
| Skill iteration <-> Plan 04 tripwires | An iteration that reintroduces tool-dispatch-in-disguise would reset SKL-02; regression check enforces |
| Human experimental judgment <-> agent hallucination | Agent must NOT invent observations — role is scaffolding + transcription only |
| Experimental agent <-> MCP agent | Must not accidentally modify `agents/system_health.py` during skill iteration |
| Experimental agent <-> team routing | Must not accidentally add to `teams/ibmi_team.py` during exploration |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-06-01 | Information Disclosure | REPL transcripts pasted with hostnames, usernames, passwords | mitigate | Task 2 instructions explicitly require redaction to `<host>/<user>/<password>`. Acceptance criteria grep for credential-like strings. |
| T-04-06-02 | Tampering | Skill iteration reintroduces `run_tool(` or named MCP tool reference | mitigate | Task 3 regression check runs the Plan 04 tripwire greps; must return 0. |
| T-04-06-03 | Tampering | Skill iteration balloons past 500-line Agent Skills spec ceiling | mitigate | Task 3 regression check `wc -l < SKILL.md <= 500`. |
| T-04-06-04 | Elevation of Privilege | Experimental agent accidentally added to team routing during exploration | mitigate | Task 1 + Task 3 both grep `teams/ibmi_team.py`. AGT-04 regression. |
| T-04-06-05 | Tampering | `agents/system_health.py` modified by accident during Task 2 skill iteration | mitigate | `files_modified` in frontmatter excludes `agents/system_health.py`. Task 3 regression loads the MCP agent; an import-time failure there would signal the issue. |
| T-04-06-06 | Repudiation | Agent writes fabricated observations instead of transcript-derived findings | mitigate | Task 3 explicit instruction: agent reads transcripts first, proposes candidates, waits for human approval, never invents. Acceptance criterion requires "Evidence:" field referencing specific lines. |
| T-04-06-07 | Information Disclosure | SKILL.md iteration accidentally embeds a password or hostname from the live system | mitigate | SKILL.md tripwires don't catch this directly; rely on `.gitignore` (Plan 01) and the grep for "ashedivy|plaintext.*secret" pattern in Task 3 acceptance. Accepted R&D risk; pre-commit grep is v1.2+ hardening. |
</threat_model>

<verification>
- `.planning/experiments/canonical-questions.md` has 3 Q sections with Run 1 populated by human, at least one Run 2 (post-iteration)
- `.planning/experiments/skill-iteration-log.md` has at least 1 Iteration entry with before/after excerpts
- `.planning/experiments/observations.md` has 2-3 Observation sections, each with Finding/Evidence/Implication
- `.agents/skills/health-check-sql/SKILL.md` still under 500 lines, still passes Plan 04 tripwires
- `teams/ibmi_team.py` unchanged (AGT-04 regression)
- MCP `system_health_agent` still loads
- Experimental `system_health_cli_agent` still loads
- No credentials leaked into any committed file
</verification>

<success_criteria>
1. EXP-01: `.planning/experiments/canonical-questions.md` + `.planning/experiments/skill-iteration-log.md` contain freeform markdown notes on what worked / what didn't, with at least 1 skill iteration captured
2. EXP-02: `.planning/experiments/observations.md` contains 2-3 concrete observations, each tied to transcript evidence and each with a v1.2 implication
3. Phase 4 success criteria from CONTEXT.md lines 154-164 all verifiable:
   - Developer can run `uv run python cli.py --agent system-health-cli` and get coherent answers to 3 canonical questions (visible in canonical-questions.md)
   - Answers use SQL patterns from the skill, not MCP tools (visible in the YES/NO/"Which pattern?" lines)
   - At least one skill iteration captured (visible in skill-iteration-log.md)
   - 2-3 observations captured in `.planning/experiments/` (visible in observations.md)
   - No disruption to MCP agent or team routing (enforced by Task 3 regression checks)
4. All Plan 04 tripwires still pass on the iterated skill
5. All Plan 05 AGT-04 constraints still satisfied
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-06-repl-exploration-SUMMARY.md` documenting:
- The 3 canonical questions and each run's pattern hit/miss outcome
- Summary of the iteration applied (what changed, why)
- The 2-3 observations (copy from observations.md)
- Regression check results from Task 3 Step 7
- Phase 4 overall completion status against CONTEXT.md Success Criteria lines 154-164
- Git commits touching `.planning/experiments/` and `.agents/skills/health-check-sql/SKILL.md`
</output>
