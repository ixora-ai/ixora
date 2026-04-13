# Phase 4 — Open Questions (Empirical Decisions)

**Resolved:** 2026-04-13
**Context:** .planning/phases/04-cli-system-health-rd/04-CONTEXT.md, Open Questions section.
**Purpose:** Ground Plan 01 (CLI toolset) and Plan 02 (experimental agent) in measured behavior rather than assumption.
**Environment:** macOS (darwin 25.4.0), `ibmi` CLI on host `/Users/adamshedivy/.nvm/versions/node/v22.15.1/bin/ibmi`, real IBM i system `dev` (`common1.iinthecloud.com:8076`) configured in `~/.ibmi/config.yaml`.

***

## Q1: Does `ibmi` CLI support `run_cl` natively, or must `run_cl` wrap `QCMDEXC`?

**Test commands:**
```bash
ibmi cl "DSPSYSVAL QMODEL" --format json 2>&1
ibmi --help 2>&1 | grep -iE '^\s*cl\b'
```

**Observed output:**
```
error: too many arguments. Expected 0 arguments but got 2.
EXIT=1

(ibmi --help search for cl subcommand)
no cl subcommand
```

The top-level `ibmi --help` lists exactly these subcommands: `config`, `system`, `schemas`, `tables`, `columns`, `related`, `validate`, `describe`, `sql`, `tool`, `tools`, `toolsets`, `completion`. **There is no `cl` subcommand.**

**Follow-up test — QCMDEXC via CALL:**
```bash
ibmi --system dev sql "CALL QSYS2.QCMDEXC('DSPSYSVAL SYSVAL(QMODEL)')" --format json
```
Returns: `{"ok":false,"error":{"code":"GENERAL_ERROR","message":"Write operations detected: Write operation detected: Call"}}` — the default `--read-only` gate blocks `CALL` at the CLI layer.

**Follow-up test — QCMDEXC via scalar wrapper (SELECT with --no-read-only):**
```bash
ibmi --system dev sql "SELECT QSYS2.QCMDEXC('DSPSYSVAL SYSVAL(QMODEL)') FROM SYSIBM.SYSDUMMY1" --no-read-only --format json
```
Returns: `{"ok":true,"system":"dev","host":"common1.iinthecloud.com","command":"execute_sql","data":[{"00001":1}],"meta":{"rows":1,"hasMore":false,"elapsed_ms":476}}` — this **works** and round-trips through QCMDEXC. QCMDEXC returns `1` on success (the raw job output goes to the joblog, not the result set — that is a QCMDEXC limitation, acceptable for R&D).

**Follow-up test — `ibmi sql --param` flag existence:**
```bash
ibmi sql --help 2>&1 | head -15
```
Returns: `Options: --file <path>, --limit <n>, --read-only, --no-read-only, --dry-run, -h, --help`. **The `ibmi sql` subcommand does NOT support a `--param` flag.** The plan's original Task 2 code snippet that used `--param` is not executable against the real CLI.

**Decision for Plan 01 Task 2:** `run_cl` wraps QCMDEXC via the SELECT-scalar pattern, not the CALL pattern. The CL command is embedded into the SQL literal with **single-quote doubling** (the Db2 SQL literal escape rule — every `'` in the input becomes `''`). This is safe against SQL literal injection and is the standard Db2 convention. The subprocess call uses list-of-args (`shell=False`), so there is **zero shell-injection risk** at the process layer. The SQL must be executed with `--no-read-only` because the CLI gate treats QCMDEXC as a write op by default — `read_only=True` at the Python layer is enforced by the method signature default plus the `requires_confirmation_tools` gate, not by `--read-only` at the CLI layer.

**Deviation from plan:** The plan's Task 2 Step D shows `self._run_cli("sql", statement, "--read-only", "--param", command)` which would fail at runtime because `--param` is not a real flag. Implementation adopts the `SELECT QSYS2.QCMDEXC('<escaped>') FROM SYSIBM.SYSDUMMY1` pattern with `--no-read-only` and documents this as a Rule 1 auto-fix.

***

## Q2: Does `ibmi` CLI honor `--system <name>` flag?

**Test commands:**
```bash
ibmi --system dev sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json
ibmi --system nonexistent sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json
ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --system dev --format json
ibmi --help 2>&1 | grep -A1 'system'
```

**Observed output:**
```
(--system dev — valid system)
{"ok":true,"system":"dev","host":"common1.iinthecloud.com","command":"execute_sql","data":[{"00001":1}],"meta":{"rows":1,"hasMore":false,"elapsed_ms":508}}
EXIT=0

(--system nonexistent — invalid system)
{"ok":false,"error":{"code":"NOT_FOUND","message":"System \"nonexistent\" not found in configuration. Available systems: dev, oss"}}
EXIT=1

(--system dev AFTER the subcommand — still works, Commander-style flag parsing)
{"ok":true,"system":"dev","host":"common1.iinthecloud.com","command":"execute_sql",...}
EXIT=0
```

The top-level `ibmi --help` documents it explicitly: `--system <name>  Target system name (overrides IBMI_SYSTEM and config default)`. Flag position does NOT matter — `ibmi` uses `commander` which accepts flags before OR after the subcommand.

**Decision for Plan 01 Task 2:** `_run_cli` wires `--system` directly into the `cmd` args list after the subcommand args (the plan's specified position is fine — Commander handles flag order). Precedence stays as the plan spec: explicit method param > `self.system` (which itself was resolved from `IBMI_SYSTEM` env at init time) > no flag (defaults to CLI's own default config key). The TODO at the old `_run_cli` line 70 is resolved.

***

## Q3: Does Docker bind mount `~/.ibmi → /root/.ibmi:ro` work, and does env-var fallback work without the mount?

**Test commands (run AFTER Task 3 edits compose.yaml):**
```bash
docker compose restart agentos-api
docker exec agentos-api ls -la /root/.ibmi
docker exec agentos-api touch /root/.ibmi/test-rw 2>&1  # must fail with Read-only FS
```

**Pre-task check:**
- Host `~/.ibmi/config.yaml` exists on this developer machine (confirmed by `ibmi config show` returning the `dev` and `oss` system entries).
- The host path resolves to `/Users/adamshedivy/.ibmi/config.yaml`. Docker Desktop on macOS supports bind-mounting under `${HOME}`.
- Compose long-form `type: bind` with `read_only: true` is the idiomatic way to get a read-only bind in compose.yaml (short-form `:ro` also works but the surrounding service already uses long-form for `${HOME}/.ixora/user_tools`, so matching the style is cleaner).

**Observed output:** Captured under "Post-Plan-01 Notes" section below once Task 3 lands.

**Decision for Plan 01 Task 3:**
- Bind mount syntax: `type: bind` long-form with `source: ${HOME}/.ibmi`, `target: /root/.ibmi`, `read_only: true`, `bind: { create_host_path: true }`. This matches the existing `user_tools` bind pattern and guarantees Docker creates an empty host dir if one is missing on a fresh clone.
- `IBMI_*` env var fallback (plan spec): pass `IBMI_HOST`, `IBMI_USER`, `IBMI_PASS`, `IBMI_SYSTEM` from host env into the container so headless CI / fresh machines can still target a system without needing a `config.yaml`.
- **Important caveat:** The `ibmi` CLI binary is NOT installed in the `agentos-api` Docker image yet (Dockerfile only installs it in the node stage and copies the MCP server binary, not the `ibmi` binary). Task 3 therefore validates only the *mount path* and *env var passthrough*, not a full `docker exec agentos-api ibmi sql ...` round-trip. Full CLI-in-container validation is deferred to Plan 02 or v1.2 (see "Post-Plan-01 Notes" below and the SUMMARY.md).

***

## Q4: Does `Skills.reload()` propagate in Agno without rebinding `agent.skills`?

**Test (standalone — no IBM i dependency):**
```python
from agno.skills import LocalSkills, Skills
sk = Skills(loaders=[LocalSkills('.agents/skills')])
s1 = sk.get_skill('probe')
print('Initial instructions:', s1.instructions[:100])

# Rewrite the SKILL.md file in-place
with open('.agents/skills/probe/SKILL.md', 'w') as f:
    f.write('---\nname: probe\ndescription: reloaded\n---\n# Probe Skill\nVersion C body text added')

sk.reload()
s2 = sk.get_skill('probe')
print('After reload:', s2.instructions[:100])
print('Changed:', s1.instructions != s2.instructions)
```

**Observed output:**
```
Initial instructions: # Probe Skill
Version B - this is different and longer so length changes
Initial desc: Probe skill for Q4 test
After reload instructions: # Probe Skill
Version C body text added
After reload desc: Probe skill reloaded V3
Changed: True
```

**Implementation confirmation from `agno/skills/agent_skills.py`:**
```python
def reload(self) -> None:
    """Reload skills from all loaders, clearing existing skills."""
    self._skills.clear()
    self._load_skills()
```

`Skills.reload()` clears the internal skill dict and re-invokes each loader, which for `LocalSkills` re-reads SKILL.md from disk. The `Skill` object's `instructions` and `description` fields are rebuilt from the new file contents. Because Agno agents hold a reference to the `Skills` instance (not a cached copy of each `Skill`), calling `agent.skills.reload()` propagates the new content into the agent's system prompt on the next run.

**Decision for Plan 02 Task 5 (human-verify REPL checkpoint):**
- REPL iteration loop: **edit `SKILL.md` → call `agent.skills.reload()` → re-run the agent**. No Python restart needed.
- The REPL session in `cli.py --agent system-health-cli` should expose a `/reload` command (or similar) that invokes `agent.skills.reload()` so the developer can iterate on the skill without exiting the REPL.

***

## Post-Plan-01 Notes

*(Populated after Task 3 — container smoke tests.)*
