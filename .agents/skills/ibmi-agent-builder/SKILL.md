---
name: ibmi-agent-builder
description: Build IBM i agents — scaffold a lightweight local AgentOS "workbench" then create, improve, extend, and review agents inside it. The output of building an agent is a single agent Python file (plus its validated SQL-tool YAML). Use when the user wants to build / create / scaffold / improve / extend / harden an IBM i (Db2 for i) agent, set up an agent-building workbench or playground, generate an agent that queries an IBM i system, design SQL tools for an agent, or iterate on an agent's behavior with probe-based testing. Derived from the AgentOS railway-template agent-lifecycle prompts, adapted for IBM i (the `ibmi` CLI instead of an MCP server) and the `agno-cli` skill for driving the running instance. NOT for editing the production Ixora app's own agents — that's a different codebase pattern.
---

# IBM i Agent Builder

A skills package for **building IBM i agents**. It works in two layers:

1. **The workbench** — a lightweight, all-local AgentOS app it scaffolds into
   your current folder (`app/`, `db/`, `agents/`, `tools/`, a Postgres, a
   `compose.yaml`). Agents in it talk to a live IBM i system through the
   `ibmi` CLI — no MCP server. This is the home base; you build agents *in* it.
2. **The agent lifecycle** — create, improve, extend, and review agents inside
   that workbench. Each is a step-by-step workflow in [`reference/`](reference/),
   adapted from the AgentOS railway-template prompts. **Building an agent
   produces one file: `agents/<slug>.py`** (plus `tools/<slug>.yaml` — its SQL
   tools, validated against the IBM i MCP server's schema).

You drive a *running* workbench through the **`agno-cli` skill** (`agno-cli
agent run …`, `agno-cli trace get …`, `agno-cli approval …`) — not raw `curl`.

## Routing — pick the workflow

| The user wants to… | Read and follow |
|---|---|
| Set up / scaffold the workbench (first time, or a new one) | [`reference/init.md`](reference/init.md) |
| Build a new IBM i agent | [`reference/create-agent.md`](reference/create-agent.md) |
| Autonomously harden an existing agent (probe → judge → fix loop) | [`reference/improve-agent.md`](reference/improve-agent.md) |
| Make a specific change to an agent (add a tool/capability, refine prompt, fix a bug) | [`reference/extend-agent.md`](reference/extend-agent.md) |
| Sweep the workbench for drift (agents registered, tool YAML valid, lint clean) | [`reference/review-workbench.md`](reference/review-workbench.md) |

If the user hasn't scaffolded a workbench yet (no `app/main.py` + `compose.yaml`
in the current folder), start with `reference/init.md` regardless of what they
asked for — then continue to the workflow they wanted.

## Prerequisites

- **Docker or Podman** — `docker compose` / `podman compose` available.
- **The `agno-cli` skill** — installed and on `PATH` as `agno-cli`. Every
  lifecycle workflow uses it to talk to the running workbench.
- **The `ibmi` CLI** — for *authoring* (introspecting the target system while
  designing an agent's SQL tools). The workbench's own API container has its
  own copy baked in; you also want it locally for `ibmi schemas` / `ibmi
  describe` / `ibmi sql --validate` during `create-agent`. A configured IBM i
  connection (`ibmi config add`) is required to actually run agents.
- **Python with `jsonschema` + `pyyaml`** — for validating authored tool YAML.
  `uv run --with jsonschema --with pyyaml python …` works if they're not in the
  ambient environment.

## What this skill does NOT do

- It does **not** edit the production Ixora app's agents (`agents/system_health.py`
  et al.) — that's a heavier, different codebase (registry, factory, learning
  system, multi-system auth). This skill builds *standalone* IBM i agents in a
  *new, lightweight* app.
- It does **not** deploy anything to the cloud. The workbench is local-only.
- It does **not** replace the `agno-cli` skill — it *uses* it.

## The workbench at a glance

```
agentos-api (:8000)  ── ibmi CLI ──▶  IBM i (Db2 for i)
      │
      └── agentos-db (:5432, pgvector)   # sessions, memory, traces
```

- Agents are plain `agno.agent.Agent` objects wired with `IBMiCLITools()` (the
  vendored `agents/tools/ibmi_cli/` package — the bridge to a live IBM i box),
  registered in `app/main.py`'s `agents=[…]` list.
- SQL tools are per-agent `tools/<slug>.yaml` files validated against
  `tools/sql-tools-config.schema.json` and executed by the `ibmi` CLI's
  `run_tool` (the agent prefers a named tool over hand-written SQL).
- `app/config.yaml` `chat.quick_prompts` is the per-agent "sections" surface —
  click-to-send prompts shown in the chat UI; keep it in sync with `app/main.py`.
- After adding/removing an agent in `app/main.py`: `docker compose restart
  agentos-api` (uvicorn hot-reload doesn't reliably re-register modules).
