# Review the workbench

Recurring consistency sweep over a scaffolded workbench: every agent file
registered, every registered agent has quick prompts, every `tools/*.yaml`
valid and actually used, no stale env vars, format + validate clean, every
agent answers live. IBM-i adaptation of the AgentOS railway template's
`review-and-improve` prompt. Re-run it whenever the workbench has drifted.

## Auto-fix vs. flag

**Auto-fix in place** (no asking):
- New agent file on disk (`agents/<slug>.py` defining an `Agent`) not imported
  / not in the `agents=[...]` list in `app/main.py` → add the import + list
  entry.
- Registered agent with no `chat.quick_prompts` block in `app/config.yaml` →
  draft three prompts from its `INSTRUCTIONS` (flag so the user can refine).
- Stale env var in `example.env` that nothing reads → remove it (unless a
  nearby comment marks it optional/future).
- Env var read by code (`os.getenv` / `getenv` / `os.environ`, plus
  `app/settings.py`, `agents/config.py`) with no entry in `example.env` → add
  one with a comment.
- Stale file path in `README.md` / `agents/tools/ibmi_cli/README.md` → fix it.

**Flag, don't fix** (surface for the user):
- Changes to an agent's `INSTRUCTIONS`, `tools=`, or model — that's
  `improve-agent.md` / `extend-agent.md` work.
- A `tools/<slug>.yaml` that fails schema validation — fix belongs in a
  directed pass; report the validator output.
- A `tools/<slug>.yaml` no agent's instructions reference — possibly dead;
  flag, don't delete.
- Dependency edits in `pyproject.toml` / `requirements.txt`.
- Anything in `db/`, `compose.yaml`, `Dockerfile`, or the vendored
  `agents/tools/ibmi_cli/` package.
- An agent that errors live — recommend `improve-agent.md`; don't fix here.

## Step 0 — Preconditions

- Workbench running: `curl -sSf http://localhost:8000/health`. (Step 4 reflects
  whatever the API container last brought up — if multiple workbenches exist,
  only one binds the port.)
- Recommend a branch: `git checkout -b review/$(date +%Y%m%d)`.

## Step 1 — Scope check

Restate the surface in 3–4 lines so the user can redirect:
- Code: `app/`, `agents/` (your agent files — *not* the vendored
  `agents/tools/ibmi_cli/`), `db/`.
- Config: `app/config.yaml`, `tools/*.yaml`, `example.env`, `compose.yaml`.
- Docs: `README.md`.
- Skip: `.venv/`, `*_cache/`, `.git/`, anything generated.
Fold in any specific concern the user raised.

## Step 2 — Inventory (read first, fix once)

Build a mental model:
- Agent files on disk — `agents/*.py` that construct an `Agent` (ignore the
  `tools/ibmi_cli/` package).
- Registered agents — what's imported and in `agents=[...]` in `app/main.py`?
- Quick prompts — what's under `chat.quick_prompts` in `app/config.yaml`?
- Tool YAML — `tools/*.yaml`; which agent's `INSTRUCTIONS` mention each one?
- Env vars read — grep the code; compare against `example.env`.

## Step 3 — Consistency pass

| Check | Where | Common drift |
|---|---|---|
| Every agent file registered | `agents/*.py` ↔ `app/main.py` | new agent not imported / not in `agents=[...]` |
| Every registered agent has quick prompts | `app/main.py` ↔ `app/config.yaml` | agent added without a `quick_prompts` block |
| Every quick-prompts key is a real agent id | `app/config.yaml` ↔ `app/main.py` | renamed/removed agent left a stale block |
| Every `tools/*.yaml` is schema-valid | `tools/*.yaml` ↔ `tools/sql-tools-config.schema.json` | edited by hand, drifted from schema |
| Every `tools/*.yaml` is referenced | `tools/*.yaml` ↔ agents' `INSTRUCTIONS` | agent renamed, tool file orphaned |
| Every env var in code is documented | code grep ↔ `example.env` | new var, no entry |
| Every var in `example.env` is read | `example.env` ↔ code grep | stale var nobody reads |
| Doc paths exist | `README.md` ↔ filesystem | renamed/deleted file |

Run the tool-YAML validator and the lint/type checks here:

```bash
./scripts/format.sh        # auto-fixes formatting + import order
./scripts/validate.sh      # ruff check + mypy + validate_tools.py — reports
```

Surface `validate.sh` failures verbatim — they usually point at real bugs.

## Step 4 — Live smoke

Confirm the running API serves *this* workbench's agents:

```bash
agno-cli agent list --json id,name | sort
```

Compare against `agents=[...]` in `app/main.py`. Mismatch → flag (container
bound to a different folder, or needs `docker compose restart agentos-api`).

For each registered agent, run one of its quick prompts:

```bash
agno-cli agent run <slug> "<one of its quick_prompts>"      # approve SQL if it pauses
```

Pass = HTTP 200, non-empty content, no errors. Then spot-check a trace:
`agno-cli trace list --agent-id <slug> --limit 1` → `agno-cli trace get <id>`.
Quality issues (plausible but wrong answer, missed a named tool) are out of
scope here — note them and recommend `improve-agent.md`.

## Step 5 — Report

If nothing fixed and nothing flagged: *"Workbench is consistent and all agents
are healthy. No follow-up needed."* No commit.

Otherwise, three blocks:
- **Fixed automatically** — one line per change with the file path.
- **Needs your call** — flagged items ranked by severity; one line + file/line
  + recommended action (`improve-agent.md`, `extend-agent.md`, a manual fix).
- **Diff + next step** — `git diff --stat`, suggested commit `chore: review
  workbench` + short bullets, recommended follow-up.
