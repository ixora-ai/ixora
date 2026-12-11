---
name: ibmi-agent-builder
description: Scaffold a standalone local AgentOS workbench for IBM i agents, then create, improve, extend, or review agents in it. Each agent is a plain Agno Python file plus an optional SQL-tool YAML file, and reaches Db2 for i through the `ibmi` CLI; the running workbench is driven with `agno-cli`. Use when the user wants a local IBM i agent workbench or playground outside Ixora, a hand-written Agno agent for IBM i, SQL tools for such an agent, or probe-based hardening of one. Not for agents on a running Ixora instance (use build-ixora-agent and `ixora agents apply`), and not for the Ixora repo's own agents.
metadata:
  internal: true
---

# IBM i agent workbench

The workbench is a two-service Docker Compose app (Postgres with pgvector, and the AgentOS API) that `scripts/scaffold.py` copies from `scaffold/` into the user's folder. Building an agent produces `agents/<slug>.py` and, when it has named SQL tools, `tools/<slug>.yaml`. Agents reach IBM i through the `ibmi` CLI baked into the API image. You drive the running workbench with `agno-cli`.

## Pick the workflow

| The user wants to | Read |
|---|---|
| Set up a workbench (the folder has no `app/main.py` and `compose.yaml`) | [references/init.md](references/init.md) |
| Build a new agent | [references/create-agent.md](references/create-agent.md) |
| Harden an agent without user-written test cases | [references/improve-agent.md](references/improve-agent.md) |
| Make a specific change: a tool, a capability, an instruction, a bug | [references/extend-agent.md](references/extend-agent.md) |
| Check the workbench for drift (registration, prompts, tool YAML, lint) | [references/review-workbench.md](references/review-workbench.md) |

If the folder has no workbench yet, run init first, then continue with the request.

## Prerequisites

- Docker or Podman with compose. The references say `docker compose`; use `podman compose` where that is what works.
- `agno-cli` on `PATH`.
- The `ibmi` CLI on the host with a system configured (`ibmi system add`). You use it to introspect the target system while designing tools; the API container reads the same `~/.ibmi/` through a mount.
- Python with `jsonschema` and `pyyaml` for `scripts/validate_tools.py`. Without them, run `uv run --with jsonschema --with pyyaml python scripts/validate_tools.py`.

## Workbench files

| Path | Role |
|---|---|
| `app/main.py` | Registers agents in `agents=[...]` |
| `app/agentos.yaml` | `chat.quick_prompts`, keyed by agent id |
| `app/settings.py` | `default_model()`; `WORKBENCH_MODEL` overrides it |
| `agents/ibmi_explorer.py` | The reference agent; copy it for new agents |
| `agents/tools/ibmi_cli/` | Vendored `IBMiCLITools`, the bridge to IBM i |
| `tools/<slug>.yaml` | Per-agent SQL tools, validated against `tools/sql-tools-config.schema.json` |
| `scripts/validate.sh` | ruff, mypy, and the tool-YAML validator |

## Gotchas

- `validate_and_run_sql` and `run_cl` require confirmation, so the run pauses. `agno-cli` prints the resume command: `agno-cli agent continue <agent_id> <run_id> --confirm` (or `--reject`). These pauses create no approval record, so `agno-cli approval list` stays empty. Named YAML tools (`run_tool`) do not pause.
- Read a paused call's arguments before you confirm it. `validate_and_run_sql` runs read-only, but the model can call `run_cl` with `read_only: false`, which runs any CL command with the authority of the `ibmi` CLI's user profile. Confirm that only when the user asked for the change.
- `run_tool('<name>', ...)` fails with `PREFLIGHT_SCHEMA_NOT_DISCLOSED` unless `describe_tool('<name>')` ran earlier in the same session. The model usually recovers; an agent that loops needs the order in its instructions.
- `list_tools()` with no arguments fails with `PREFLIGHT_NO_DISCOVERY_SOURCE`, because the workbench toolkit is unscoped and `tools/toolsets.json` is empty. Agents call `list_tools(tool_path="tools/<slug>.yaml")`, or their instructions name the tools directly.
- Every agent can describe and run every tool in `tools/`. All YAML files load into one namespace, and a later file silently overrides a same-named tool, so keep tool names unique across files.
- YAML tools run on the `ibmi` CLI's own system: `IBMI_SYSTEM`, else the CLI default from the mounted `~/.ibmi/config.yaml`. A `sources:` block is parsed but never used for the connection, so tool files carry no host or credentials. The schema still requires `source:` on each tool; `source: default` is enough.
- The `ibmi` CLI manages systems with `ibmi system add|list|default|test` and checks SQL with `ibmi validate "<sql>"`. `ibmi config` only has `show`, and `ibmi sql` has no `--validate` flag.
- The API container runs `ibmi` without a terminal, so it cannot prompt for a password. Each system it uses needs a `password` in `~/.ibmi/config.yaml`, either literal or an env reference such as `${ACMEDEV_PASS}` with that variable set in the workbench `.env`. Otherwise every IBM i call fails with "No password configured ... stdin is not a terminal".
- Inside the API container, `localhost` is the container. A system whose host is `localhost` in `~/.ibmi/config.yaml` (an SSH tunnel, for example) needs `host.docker.internal`, which compose maps to the host.
- The scaffold does not pin `agno` (`requirements.txt` lists `agno[os]`), so the container gets the latest release. Check Agno APIs against the docs for the installed version before you add toolkits, knowledge, or memory settings.
- Uvicorn reloads on `.py` edits under `agents/`, `app/`, and `db/`, and the `ibmi` CLI rereads tool YAML on every call, so neither needs a restart. `app/agentos.yaml` is not watched, and a newly registered agent may not load on reload: after either change, run `docker compose restart agentos-api`. A new pip dependency needs `docker compose up -d --build`.
