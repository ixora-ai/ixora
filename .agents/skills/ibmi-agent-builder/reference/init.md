# Initialize the IBM i agent workbench

Scaffold a lightweight, all-local AgentOS app into the user's current folder
and bring it up. Run this first if there's no workbench yet (no `app/main.py`
+ `compose.yaml` in the working directory). Typical timeline: a few minutes,
mostly the first Docker build.

The workbench is a slim, IBM-i-flavored fork of the AgentOS railway template:
two services (Postgres/pgvector + the AgentOS API), one reference agent, and
agents that reach IBM i through the `ibmi` CLI baked into the API image — no
MCP server.

## Step 0 — Preconditions

- **Docker or Podman** running. Detect which: `docker compose version` or
  `podman compose version`. Use whichever works for every `compose` command
  below (the rest of this doc says `docker compose`; substitute `podman
  compose` if that's what's available).
- **The `agno-cli` skill** — `command -v agno-cli`. If absent, tell the user
  to install it; the workbench is usable without it but every lifecycle
  workflow (`create-agent`, `improve-agent`, …) uses it.
- **An `ibmi` connection** — `ibmi config list` should show at least one
  system, and `ibmi schemas` against it should return libraries. If not, point
  the user at the `ibmi` CLI skill to run `ibmi config add` first. (The
  workbench mounts the host `~/.ibmi/` into the API container, so connections
  registered there work inside the workbench.)
- **Confirm the target directory** with the user if it's ambiguous — the
  workbench files land in the current folder. Recommend an empty/new folder.

## Step 1 — Scaffold the files

Run the bundled scaffold helper (it lives next to this skill):

```bash
python "$SKILL_DIR/scripts/scaffold.py" .
```

`$SKILL_DIR` is this skill's directory (`.../skills/ibmi-agent-builder`).
The helper copies the `scaffold/` template into the target dir, creates `.env`
from `example.env` if absent, and prints next steps. It refuses to run if
`app/main.py` already exists — in that case a workbench is already here; skip
to whichever lifecycle workflow the user wanted.

If `$SKILL_DIR` isn't set in the environment, locate the skill directory (the
folder containing this `SKILL.md`'s sibling `scaffold/`) and use that path.

## Step 2 — Fill in `.env`

Open `.env` and set:

- `ANTHROPIC_API_KEY` — required; the default agent model is
  `anthropic:claude-sonnet-4-6`. (If the user prefers OpenAI, set
  `WORKBENCH_MODEL=openai:gpt-4o` and `OPENAI_API_KEY` instead.)
- Optionally `IBMI_SYSTEM=<name>` to pin a specific registered `ibmi`
  connection; otherwise the CLI uses its default.

Ask the user for the key if you don't have it. Don't print secrets back.

## Step 3 — Bring up the stack

```bash
docker compose up -d
```

First run builds the API image (Python deps + the `ibmi` CLI from npm) — give
it a couple of minutes. Then wait for health:

```bash
until curl -sSf http://localhost:8000/health >/dev/null 2>&1; do sleep 1; done
curl -s http://localhost:8000/health
```

If the build fails:
- npm/`@ibm/ibmi-cli` install error → check network; the version is pinned in
  the `Dockerfile` as `IBMI_CLI_VERSION` — bump it to a published version if
  needed.
- port 8000 or 5432 already in use (e.g. another AgentOS) → set
  `WORKBENCH_PORT` / `WORKBENCH_DB_PORT` in `.env` and `docker compose up -d`
  again; use the chosen port everywhere below.

## Step 4 — Register the agno-cli context

```bash
agno-cli config add ibmi-workbench --url http://localhost:8000
agno-cli config use ibmi-workbench
agno-cli config show          # confirm active context points at :8000
```

(If the port isn't 8000, use the real one.)

## Step 5 — Smoke test

```bash
agno-cli agent list --json id,name           # expect: ibmi-explorer
agno-cli agent run ibmi-explorer "What schemas (libraries) are on this system?"
```

The first run that touches SQL will pause for approval (the `ibmi` CLI toolkit
gates `validate_and_run_sql` and `run_cl`). Resolve it:

```bash
agno-cli approval list
agno-cli approval resolve <approval_id> --approve     # check `agno-cli approval --help` for exact flags
```

Then inspect what happened:

```bash
agno-cli trace list --agent-id ibmi-explorer --limit 3
agno-cli trace get <trace_id>                          # span tree — see which tools fired
```

Pass = HTTP 200 from `/health`, `ibmi-explorer` in `agent list`, and a
non-empty answer that names real libraries (with the expected `list_schemas` /
`validate_and_run_sql` spans in the trace).

If the agent run errors:
- HTTP 5xx → `docker compose logs agentos-api --since 2m` — look for import
  errors or a missing `ANTHROPIC_API_KEY`.
- agent answers but can't reach IBM i → the container's `ibmi` has no
  connection. Confirm `~/.ibmi/config.yaml` exists on the host (it's mounted
  read-write into the container) or run `docker compose exec agentos-api ibmi
  config list`. Point the user at the `ibmi` CLI skill if they haven't set one
  up.

## Step 6 — Hand off

Tell the user the workbench is up at `http://localhost:8000` (chat UI:
connect it at os.agno.com), the `agno-cli` context is `ibmi-workbench`, and
the reference agent is `ibmi-explorer`. Then continue to whatever they wanted:
`reference/create-agent.md` to build a new agent, or just let them explore
with `agno-cli agent run ibmi-explorer "…"`.

> Restart rule: after adding or removing an agent in `app/main.py`, run
> `docker compose restart agentos-api` — uvicorn's hot-reload picks up edits to
> existing modules but doesn't reliably re-register newly imported ones.
