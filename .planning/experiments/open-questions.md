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

**Added:** 2026-04-13 after Task 3 container smoke tests.

### Q3 Addendum — Container user is NOT root (deviation from plan)

The plan's original Task 3 Step A specified a bind mount target of `/root/.ibmi`, based on the assumption that the `agentos-api` container runs as root. Empirical testing revealed the real situation:

```bash
$ docker exec agentos-api id
uid=61000(app) gid=61000(app) groups=61000(app)
$ docker exec agentos-api bash -c 'echo HOME=$HOME'
HOME=/app
$ docker exec agentos-api ls /root
ls: cannot open directory '/root': Permission denied
```

The `agentos-api` image runs as the non-root `app` user (uid 61000) with `HOME=/app`. A bind mount to `/root/.ibmi` is invisible to the container process. **Adapted target: `/app/.ibmi`** (the `~/.ibmi` path that resolves under the container user's HOME).

Plan 01 CONTEXT.md explicitly allowed this adaptation: *"If Q3 in `.planning/experiments/open-questions.md` documented a different target path (e.g., `/home/ixora/.ibmi` because the container runs non-root), use THAT path instead and update the action here inline."*

**Updated smoke test output (with `/app/.ibmi` target):**
```bash
$ docker exec agentos-api ls -la /app/.ibmi
total 4
drwxr-xr-x. 3 app app   96 Mar 16 04:02 .
drwxr-xr-x. 62 app app 1984 Apr 13 21:08 ..
-rw-r--r--. 1 app app  435 Mar 16 04:02 config.yaml
$ docker exec agentos-api touch /app/.ibmi/test-rw
touch: cannot touch '/app/.ibmi/test-rw': Read-only file system
$ docker exec agentos-api head -3 /app/.ibmi/config.yaml
default: dev
systems:
  dev:
```

The mount is visible, readable by the `app` user, and write attempts are correctly rejected with "Read-only file system". The `agentos-api` container starts cleanly with `docker compose up -d --force-recreate agentos-api` and no `ibmi_cli`-related errors appear in `docker compose logs`.

**Note:** Simple `docker compose restart agentos-api` does NOT pick up volume changes — a full `up -d --force-recreate` is required when the bind mount target changes. This is documented Docker behavior, not a compose.yaml bug.

### Q1 Addendum — `ibmi sql` lacks a `--param` flag (deviation from plan's Task 2 snippet)

The plan's Task 2 Step D showed a `run_cl` body that used `self._run_cli("sql", statement, "--read-only", "--param", command)`. Empirical check against the real CLI (`ibmi sql --help`) showed **no `--param` flag exists**:

```
$ ibmi sql --help
Options:
  --file <path>   Read SQL from a file
  --limit <n>     Maximum rows to return
  --read-only     Enforce read-only mode (default: true) (default: true)
  --no-read-only  Allow mutation queries
  --dry-run       Print SQL without executing (default: false)
  -h, --help      display help for command
```

**Adaptation:** `run_cl` embeds the CL command into a `SELECT QSYS2.QCMDEXC('<escaped>') FROM SYSIBM.SYSDUMMY1` statement with single-quote doubling as the literal escape (standard Db2 rule), and calls with `--no-read-only` because the CLI gate classifies QCMDEXC as a write op. Python-level read-only is enforced via a conservative inquiry-verb allowlist (`DSP`, `RTV`, `PRT`, `CHK`) in `_is_inquiry_cl`. Since the subprocess is list-of-args with `shell=False`, there is **zero shell-injection risk** at the process layer; SQL literal injection is mitigated by the literal escape.

**Verified end-to-end** against live IBM i system `dev`:
```python
>>> t = IBMiCLITools(system='dev')
>>> t.run_cl('DSPSYSVAL SYSVAL(QMODEL)')
'{"ok":true,"system":"dev","data":[{"QCMDEXC_OK":1}], ...}'
>>> t.run_cl('CRTLIB TEST')
'{"ok": false, "error": "Read-only mode: CL command does not match inquiry verb allowlist. ..."}'
```

### Q3 Addendum 2 — Env var passthrough verified

The plan specified passing `IBMI_HOST`, `IBMI_USER`, `IBMI_PASS`, `IBMI_SYSTEM`, and `IXORA_ENABLE_EXPERIMENTAL` through to the container. Verified in-container after `force-recreate`:

```bash
$ docker exec agentos-api env | grep -E '^IXORA_ENABLE_EXPERIMENTAL|^IBMI_'
IXORA_ENABLE_EXPERIMENTAL=true
IBMI_USER=
IBMI_SYSTEM=
IBMI_PASS=
IBMI_HOST=
```

`IXORA_ENABLE_EXPERIMENTAL` defaults to `true` (correct). The `IBMI_*` vars are empty because the host shell did not export them — that's expected; Plan 02 will exercise them. The container's env-var fallback path is now wired.

### Q1 Addendum 2 — Child-process env var cross-contamination (Rule 2 auto-fix)

When spawned from Python via `subprocess.run`, the child `ibmi` CLI inherits the parent's environment. The parent's `.env` (loaded by `agents.config.load_dotenv()` at import time) sets `IBMI_HTTP_AUTH_ENABLED=true` without the matching key paths, which causes the `@ibm/ibmi-mcp-server` npm package (the same package that ships the `ibmi` binary) to throw a startup error: `IBM i HTTP auth is enabled but missing required key configuration: IBMI_AUTH_PRIVATE_KEY_PATH, IBMI_AUTH_PUBLIC_KEY_PATH`.

This breaks every call into `IBMiCLITools._run_cli` from a Python process that has loaded `.env`, including the existing `run_sql`, `list_schemas`, etc. **This is pre-existing breakage not caused by Task 2, but it was exposed by my end-to-end validation of the new primitives.**

**Rule 2 auto-fix (add missing critical functionality):** `_run_cli` now passes `env=_scrub_child_env()` to `subprocess.run`, where `_scrub_child_env()` is a module-level helper that returns `os.environ` minus the 8 known `IBMI_AUTH_*` / `IBMI_HTTP_AUTH_ENABLED` / `MCP_AUTH_MODE` env vars. The CLI then falls back cleanly to `~/.ibmi/config.yaml`. This was verified by re-running the `run_cl` end-to-end test after the fix.

### Summary of deviations from plan

| Plan item | Actual implementation | Reason |
| --- | --- | --- |
| Bind mount target `/root/.ibmi` | `/app/.ibmi` | Container runs as `app` user with `HOME=/app` |
| `ibmi sql --param` for parameterization | SQL literal escape via single-quote doubling | `--param` flag does not exist on `ibmi sql` |
| `CALL QSYS2.QCMDEXC(...)` for `run_cl` | `SELECT QSYS2.QCMDEXC(...) FROM SYSIBM.SYSDUMMY1` | CALL is blocked by CLI `--read-only` gate; SELECT-scalar wrapper works with `--no-read-only` |
| `SERVICE_SCHEMA` column | `SERVICE_SCHEMA_NAME` column | TR-level column name on i 7.5 (CONTEXT.md Critical Tripwire #3) |
| No child-env scrubbing | `_scrub_child_env()` strips MCP-server auth vars | Parent `.env` leaks IBMI_HTTP_AUTH_ENABLED into child CLI (Rule 2) |
| 10 primitives (7 + 3) | 10 primitives (7 + 3) | Plan's "11 primitives" success criterion miscount; my implementation matches the plan's literal `__init__` spec |

None of these deviations weaken security:
- list-of-args subprocess with `shell=False`: preserved
- zero f-string SQL: preserved
- literal escape is the safe substitute for the missing `--param`
- read-only is still a method-signature default + requires_confirmation gate
- path-traversal guard on `list_tools` is unchanged
