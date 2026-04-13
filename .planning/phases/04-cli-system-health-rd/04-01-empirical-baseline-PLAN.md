---
phase: 04-cli-system-health-rd
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - .gitignore
  - .dockerignore
  - .planning/experiments/open-questions.md
  - .planning/experiments/README.md
autonomous: true
requirements: []
tags: [r-and-d, ibmi, security-baseline, empirical]
must_haves:
  truths:
    - "Developer has empirical answers to all 4 open questions from CONTEXT.md"
    - "Credential files (.ibmi/, config.yaml, token.json) cannot be committed by accident"
    - "`.planning/experiments/` directory exists as the findings capture location"
    - "Subsequent plans know whether `ibmi cl` exists natively or requires QCMDEXC fallback"
    - "Subsequent plans know whether `--system` is a supported flag"
  artifacts:
    - path: ".planning/experiments/open-questions.md"
      provides: "Empirical results for 4 open questions gating later plans"
      contains: "run_cl"
    - path: ".planning/experiments/README.md"
      provides: "Index + format spec for informal findings capture"
    - path: ".gitignore"
      provides: "Blocks .ibmi/, config.yaml, token.json from being committed"
      contains: ".ibmi/"
    - path: ".dockerignore"
      provides: "Blocks .ibmi/, config.yaml, token.json from entering Docker image"
      contains: ".ibmi/"
  key_links:
    - from: ".planning/experiments/open-questions.md"
      to: "Plan 02 (run_cl implementation)"
      via: "Question 1 answer decides native vs QCMDEXC fallback"
      pattern: "Q1:"
    - from: ".planning/experiments/open-questions.md"
      to: "Plan 02 (--system flag)"
      via: "Question 2 answer decides whether to pass --system or use env only"
      pattern: "Q2:"
    - from: ".planning/experiments/open-questions.md"
      to: "Plan 03 (Docker config)"
      via: "Question 3 answer validates bind mount + env fallback"
      pattern: "Q3:"
    - from: ".planning/experiments/open-questions.md"
      to: "Plan 06 (REPL exploration)"
      via: "Question 4 answer decides REPL restart vs Skills.reload() loop"
      pattern: "Q4:"
---

<objective>
Answer the 4 open questions from `.planning/phases/04-cli-system-health-rd/04-CONTEXT.md` empirically (~65 min total) and establish the credential-safety baseline BEFORE any code that touches `~/.ibmi/` or creates credential-adjacent files is written. These answers gate downstream planning decisions: Plan 02 needs Q1+Q2 to know how to implement `run_cl` and `--system`, Plan 03 needs Q3 to know the Docker config pattern, Plan 06 needs Q4 to decide the REPL iteration loop. The `.gitignore`/`.dockerignore` additions MUST land before any plan touches credential-adjacent files — the safety net must exist first.

Purpose: Groundwork for SHELL-01/02/03/04/05/06 empirical decisions; credential exposure prevention.
Output: `.planning/experiments/open-questions.md` (findings), `.planning/experiments/README.md` (format spec), `.gitignore` + `.dockerignore` patches.

NOTE: This plan holds no requirement IDs directly — it is pure groundwork. All 15 requirements remain distributed across Plans 02-06. This plan's `requirements` field is intentionally empty because it produces no agent/skill/shell functionality; it produces empirical answers + safety ignores. The phase-level quality gate still requires all 15 IDs covered across Plans 02-06.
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
@.planning/research/PITFALLS.md
@./CLAUDE.md
@agents/tools/ibmi_cli.py
@compose.yaml
@.gitignore
@.dockerignore
</context>

<tasks>

<task type="auto">
  <name>Task 1: Run 4 empirical tests and capture answers</name>
  <files>.planning/experiments/open-questions.md, .planning/experiments/README.md</files>
  <read_first>
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (lines 115-127 — the 4 open questions)
    - agents/tools/ibmi_cli.py (current `_run_cli` helper and the TODO at line 70)
    - compose.yaml (agentos-api service — lines 90-143)
  </read_first>
  <action>
    Create `.planning/experiments/` directory with two files:

    **File 1: `.planning/experiments/README.md`** (~40 lines) — the informal findings index. Structure:
    - Purpose: "Freeform markdown findings from Phase 4 R&D. No prescribed schema."
    - Format convention: "One file per topic. Filename lowercase-hyphenated. Link from this README."
    - Table of contents: initially lists `open-questions.md` only; will grow in Plan 06.

    **File 2: `.planning/experiments/open-questions.md`** — run each test and write the answer inline. Use this exact structure (keep headings stable — later plans grep for them):

    ```
    # Open Questions — Phase 4 Empirical Results

    Captured: {date}
    Tester: Claude (autonomous execution)

    ## Q1: Does `ibmi` CLI support `run_cl` natively, or wrap QCMDEXC?

    **Test:** `ibmi cl "DSPSYSVAL QMODEL" --format json` (run on host)
    **Fallback test (if Q1 is NO):** `ibmi sql "CALL QSYS2.QCMDEXC('DSPSYSVAL QMODEL')" --format json`

    **Result:**
    - Native `ibmi cl` exists: YES/NO
    - Exit code of native call: {0|1|2|...}
    - QCMDEXC fallback exit code: {0|1|2|...}
    - Raw output snippet (redacted): ...

    **Decision for Plan 02:**
    - If YES: `run_cl(command)` calls `ibmi cl <command> --format json` via `_run_cli`.
    - If NO: `run_cl(command)` calls `self.run_sql("CALL QSYS2.QCMDEXC(?)", [command])` — parameterized only, never f-string.

    ## Q2: Does `ibmi` CLI honor `--system <name>` flag?

    **Test:** `ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --system dev --format json`
    **Test (non-existent system):** `ibmi sql "SELECT 1" --system nonexistent --format json` — must error cleanly.

    **Result:**
    - `--system dev` succeeds: YES/NO
    - `--system nonexistent` errors cleanly: YES/NO
    - Error message shape: ...

    **Decision for Plan 02 (SHELL-04):**
    - If YES: Resolve TODO at `agents/tools/ibmi_cli.py:70` — `_run_cli` reads `self.system` and appends `--system <name>` when set.
    - If NO: Document limitation; env var `IBMI_SYSTEM` passed to subprocess via `env=`, CLI reads it.

    ## Q3: Does Docker bind mount `~/.ibmi -> /root/.ibmi` (read-only) work + env-var fallback?

    **Test A (bind mount):**
    1. Add temporary volume to `compose.yaml` (scratch only — revert before commit): `- type: bind, source: ${HOME}/.ibmi, target: /root/.ibmi, read_only: true`
    2. `docker compose up -d agentos-api`
    3. `docker compose exec agentos-api ls -la /root/.ibmi`
    4. `docker compose exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json`

    **Test B (env-var fallback, NO mount):**
    1. Remove the bind mount temp edit
    2. Set `IBMI_HOST`, `IBMI_USER`, `IBMI_PASS`, `IBMI_SYSTEM` in the container env
    3. `docker compose exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json`

    **Important:** REVERT all compose.yaml temp edits before ending this task. Plan 03 owns the final compose.yaml changes.

    **Result:**
    - Bind mount mount succeeds: YES/NO
    - CLI reads mounted config: YES/NO
    - Env-var fallback works: YES/NO
    - Precedence observed (mount + env simultaneously): {mount wins | env wins | conflict}

    **Decision for Plan 03 (SHELL-05 + SHELL-06):** {concrete guidance}

    ## Q4: Does `Skills.reload()` propagate in Agno without rebinding `agent.skills`?

    **Test (in a scratch REPL, NOT committed):**
    ```python
    from agents.system_health import system_health_agent
    # Edit .agents/skills/health-check/SKILL.md externally (add a marker line)
    system_health_agent.skills.reload()
    # Check whether the marker appears in next run's system prompt
    ```

    **Result:**
    - `Skills.reload()` is a method on the object: YES/NO
    - Reload propagates without reassigning `agent.skills`: YES/NO/UNCLEAR
    - Changes visible in next `agent.run(...)` system prompt: YES/NO

    **Decision for Plan 06 (EXP iteration loop):**
    - If YES: REPL workflow can edit SKILL.md + call `.skills.reload()` + re-run without restart.
    - If NO: REPL workflow requires `exit + uv run python cli.py --agent system-health-cli` between iterations.
    ```

    **Execution instructions:**
    - Run Q1 and Q2 against the host `ibmi` CLI (user already has `~/.ibmi/config.yaml` per ARCHITECTURE.md lines 376-390).
    - Run Q3 against the running Docker stack. REVERT compose.yaml temp edits before the task ends. Plan 03 will write the final compose.yaml.
    - Run Q4 via `uv run python -c "..."` or an interactive `uv run python` session. Do NOT leave scratch files behind.
    - If a test fails for an environmental reason (no `~/.ibmi/config.yaml`, no IBM i reachability), document the failure and write a tentative answer marked `TENTATIVE: unable to verify locally — {reason}`. Do NOT block the phase on env issues; later plans can refine.
    - Credential hygiene: do NOT paste passwords or host names into the file. Redact IBM i hostnames to `<host>` in any pasted output.
  </action>
  <verify>
    <automated>test -f .planning/experiments/open-questions.md && test -f .planning/experiments/README.md && grep -q '## Q1:' .planning/experiments/open-questions.md && grep -q '## Q2:' .planning/experiments/open-questions.md && grep -q '## Q3:' .planning/experiments/open-questions.md && grep -q '## Q4:' .planning/experiments/open-questions.md && grep -q 'Decision for Plan 02' .planning/experiments/open-questions.md</automated>
  </verify>
  <acceptance_criteria>
    - `test -f .planning/experiments/open-questions.md` exits 0
    - `test -f .planning/experiments/README.md` exits 0
    - `grep -c '^## Q[1-4]:' .planning/experiments/open-questions.md` returns 4
    - `grep -q 'Decision for Plan 02' .planning/experiments/open-questions.md` exits 0 (Q1 answered enough to guide Plan 02)
    - `grep -q 'Decision for Plan 03' .planning/experiments/open-questions.md` exits 0
    - `grep -q 'Decision for Plan 06' .planning/experiments/open-questions.md` exits 0
    - `grep -iE 'password|secret|ashedivy12345' .planning/experiments/open-questions.md` exits 1 (no credentials leaked)
    - `git diff compose.yaml` is empty at end of task (temp edits for Q3 reverted)
    - `.planning/experiments/README.md` lists `open-questions.md` in its TOC
  </acceptance_criteria>
  <done>
    All 4 questions answered (even if some marked TENTATIVE for env reasons). Concrete decision text for Plans 02, 03, 06 present. No credentials leaked. compose.yaml not modified (Plan 03 owns it). Experiments directory is the established findings location.
  </done>
</task>

<task type="auto">
  <name>Task 2: Add credential files to .gitignore and .dockerignore</name>
  <files>.gitignore, .dockerignore</files>
  <read_first>
    - .gitignore (current state — 97 lines; note line 82 already has `.claude` entry)
    - .dockerignore (current state)
  </read_first>
  <action>
    **`.gitignore`:** Add a new section AFTER the existing `# Virtual envs + secrets` block (after line 47 `secrets/`). Insert exactly:

    ```
    # =========================
    # IBM i CLI credentials (Phase 4 — never commit)
    # =========================
    .ibmi/
    config.yaml
    token.json
    ```

    Rationale comment is mandatory — the grep in acceptance criteria looks for the section header string.

    **IMPORTANT:** `config.yaml` at root is broad; that's intentional per CONTEXT.md line 106 ("Add `.ibmi/`, `config.yaml`, `token.json` to `.gitignore`"). If there are existing `config.yaml` files in the repo that are meant to be tracked (e.g. under `app/config/`), this global rule will ignore them too. Check BEFORE committing:

    ```bash
    git ls-files | grep -E '(^|/)config\.yaml$'
    ```

    If any results come back, scope the rule narrower: use `.ibmi/config.yaml` instead of bare `config.yaml`, and add a note to the .gitignore explaining why. Do NOT silently remove the rule — keep the protection, scope it safely.

    **`.dockerignore`:** Add a new section at the bottom (before or after `.claude/` — which currently appears at the end). Insert exactly:

    ```
    # --- IBM i CLI credentials (Phase 4 — never ship in image) ---
    .ibmi/
    **/config.yaml
    **/token.json
    ```

    `**/` recursive patterns are intentional for .dockerignore — blast radius matters more than git's targeted file tracking.

    After editing, verify both files parse correctly: `git status` should not unexpectedly add/remove files. If a previously-tracked file now shows as ignored, revert and scope narrower.

    **No Python changes in this task.** No ruff/mypy required. But DO run `git status --ignored` to see what the new rules now catch.
  </action>
  <verify>
    <automated>grep -q '\.ibmi/' .gitignore && grep -q 'token\.json' .gitignore && grep -q '\.ibmi/' .dockerignore && grep -q 'token\.json' .dockerignore && test -z "$(git ls-files | grep -E '(^|/)config\.yaml$' | grep -v 'app/config\|carbon-ui\|.github')"</automated>
  </verify>
  <acceptance_criteria>
    - `grep -q '\.ibmi/' .gitignore` exits 0
    - `grep -q 'token\.json' .gitignore` exits 0
    - `grep -q 'IBM i CLI credentials' .gitignore` exits 0 (section header present)
    - `grep -q '\.ibmi/' .dockerignore` exits 0
    - `grep -q 'token\.json' .dockerignore` exits 0
    - `git status --porcelain .gitignore .dockerignore` shows modifications to both files
    - `git ls-files | grep -E '(^|/)config\.yaml$'` either exits 1 OR only lists files under `app/config/`, `carbon-ui/`, `.github/` (no unintended capture) — if unintended capture, rule must be scoped narrower as described in action
    - Running `echo 'fake_secret: test' > .ibmi/probe.yaml 2>/dev/null; git status --porcelain .ibmi/ 2>/dev/null` shows no output (file is correctly ignored); cleanup: `rm -rf .ibmi/` after check
  </acceptance_criteria>
  <done>
    Both ignore files updated. Test-probe files in `.ibmi/` confirmed ignored by git. No previously-tracked file accidentally removed from tracking. Section headers grep-visible for downstream audit.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Host `~/.ibmi/` <-> git working tree | Plaintext credentials must never cross this boundary into git history |
| Host `~/.ibmi/` <-> Docker image | Credentials must never bake into the image (bind mount only, read-only) |
| Scratch REPL outputs <-> .planning/experiments/ | Test results may include hostnames/usernames that must be redacted before writing |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-01-01 | Information Disclosure | `.planning/experiments/open-questions.md` pasting of CLI output | mitigate | Redact IBM i hostnames to `<host>` in any pasted output; grep -iE 'password\|secret' acceptance criterion enforces credential absence; explicit instruction in action to strip credentials before writing |
| T-04-01-02 | Information Disclosure | `.gitignore` gap for `.ibmi/`, `config.yaml`, `token.json` | mitigate | Add explicit entries BEFORE any plan touches credential-adjacent files; acceptance criterion grep-verifies each entry |
| T-04-01-03 | Information Disclosure | `.dockerignore` gap — credentials baked into layer | mitigate | Add recursive patterns (`**/config.yaml`, `**/token.json`) + `.ibmi/`; Docker layer caching otherwise makes credential leak permanent |
| T-04-01-04 | Tampering | Test Q3 temp-edits compose.yaml mid-task | mitigate | Action explicitly requires revert before task ends; acceptance criterion checks `git diff compose.yaml` is empty |
| T-04-01-05 | Repudiation | Over-broad `config.yaml` rule hides legit tracked files | mitigate | Pre-flight `git ls-files | grep config.yaml` check in action; narrow to `.ibmi/config.yaml` if conflict found |
</threat_model>

<verification>
- `.planning/experiments/` directory exists with README.md + open-questions.md
- All 4 questions have recorded answers (TENTATIVE acceptable if env-blocked)
- `.gitignore` and `.dockerignore` both contain `.ibmi/` + `token.json` entries
- `git diff compose.yaml` is empty (no leftover temp edits from Q3 test)
- No credentials visible in `.planning/experiments/open-questions.md`
- No previously-tracked file accidentally removed from git tracking
</verification>

<success_criteria>
1. All 4 CONTEXT.md open questions have concrete answers (or TENTATIVE + reason) in `.planning/experiments/open-questions.md`
2. Each question's answer includes a "Decision for Plan NN" section that downstream plans can reference
3. `.gitignore` and `.dockerignore` block `.ibmi/`, `config.yaml`, `token.json` BEFORE any Plan 02+ code touches credential-adjacent files
4. Findings capture format/location is established for Plan 06 to extend
5. Zero credential leakage into committed files
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-01-empirical-baseline-SUMMARY.md` documenting:
- The 4 Q&A decisions (copy the "Decision for Plan NN" blocks)
- Whether any question was TENTATIVE and why
- Whether the broad `config.yaml` .gitignore rule had to be narrowed
- Git commits touching `.gitignore`, `.dockerignore`, `.planning/experiments/`
</output>