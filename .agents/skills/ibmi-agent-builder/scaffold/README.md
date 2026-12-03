# IBM i Agent Workbench

A lightweight, all-local AgentOS app for building IBM i agents. Scaffolded by
the **ibmi-agent-builder** skill — drive everything from your coding agent
plus the [`agno-cli`](https://docs.agno.com) skill.

```
agentos-api (:8000)  ── ibmi CLI ──▶  IBM i (Db2 for i)
      │
      └── agentos-db (:5432, pgvector)   # sessions, memory, traces
```

Agents talk to IBM i through the `ibmi` CLI baked into the API image — no MCP
server. SQL tools are per-agent YAML files in [`tools/`](tools/), validated
against `tools/sql-tools-config.schema.json` (the IBM i MCP server's schema)
and run with `ibmi tool` on the CLI's configured system.

## Quickstart

```bash
cp example.env .env          # add ANTHROPIC_API_KEY
docker compose up -d         # or: podman compose up -d
curl -s localhost:8000/health

agno-cli config add ibmi-workbench --url http://localhost:8000
agno-cli config use ibmi-workbench
agno-cli agent list
agno-cli agent run ibmi-explorer "What schemas are on this system?"
```

The IBM i connection comes from your host `~/.ibmi/config.yaml` (mounted into
the container — see `compose.yaml`). If you haven't set one up, register a
system with `ibmi system add` first. Set `IBMI_SYSTEM` in `.env` to pick one
other than the CLI default.

> `validate_and_run_sql` and `run_cl` pause the run for confirmation.
> `agno-cli` prints the command to resume it
> (`agno-cli agent continue <agent_id> <run_id> --confirm` or `--reject`);
> the chat UI at [os.agno.com](https://os.agno.com) shows the same prompt.

## Layout

| Path | What |
|---|---|
| `app/main.py` | AgentOS entrypoint — register agents in the `agents=[...]` list |
| `app/settings.py` | `default_model()` — one place for the model id |
| `app/agentos.yaml` | `chat.quick_prompts` — per-agent prompt suggestions in the UI (restart after edits) |
| `agents/ibmi_explorer.py` | Reference agent — the pattern new agents are built from |
| `agents/tools/ibmi_cli/` | `IBMiCLITools` — the bridge to a live IBM i system |
| `db/session.py` | `get_postgres_db()`, `create_knowledge()` |
| `tools/*.yaml` | Per-agent SQL tool definitions consumed by the `ibmi` CLI |
| `scripts/format.sh`, `scripts/validate.sh` | Format / lint + type-check + validate tool YAML |

## Working on agents

Use the **ibmi-agent-builder** skill from your coding agent:

- **create an agent** — introspect a system, design + validate SQL tools, emit
  `agents/<slug>.py` + `tools/<slug>.yaml`, register, smoke-test
- **improve an agent** — autonomous probe-based hardening loop
- **extend an agent** — add a tool / capability / refine instructions
- **review the workbench** — consistency sweep

After adding or removing an agent in `app/main.py`, restart the API so AgentOS
re-registers it: `docker compose restart agentos-api`.
