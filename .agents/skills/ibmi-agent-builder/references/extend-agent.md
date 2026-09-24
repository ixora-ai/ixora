# Extend an agent

Make the change the user names (a new tool, a capability, an instruction change, a bug fix), verify it on the live workbench, and stop when they are done. For autonomous hardening, use [improve-agent.md](improve-agent.md) instead.

## Read the agent first

Read `agents/<slug>.py` and `tools/<slug>.yaml`: purpose, tools, model, memory flags, `knowledge=`. Restate the purpose in a sentence when it might differ from what the user believes the agent does. If the request is vague ("make it better"), ask what should change before editing.

## Ground the change

**A new SQL tool.** Introspect, draft, validate, and test it as in [create-agent.md](create-agent.md), add it to `tools/<slug>.yaml`, run `scripts/validate_tools.py`, and name the tool in the agent's instructions.

**Anything on the Agno surface** (a toolkit, an MCP server, knowledge, memory, a sub-agent, schedules). Look it up before writing code: use an Agno docs MCP server if one is connected, otherwise fetch `https://docs.agno.com/llms.txt` and follow the relevant page. The workbench installs the latest `agno`, so check the installed version (`docker compose exec agentos-api pip show agno`) against the docs. Capture the import path, the constructor arguments that matter, required environment variables, and pip dependencies. If the docs have nothing for a name the user gave, say so and ask for details; for an external MCP server, ask for its URL and transport.

Workbench-specific pieces:

- Knowledge: `from db import create_knowledge`, then `create_knowledge("<name>", "<table>")` and `knowledge=` on the `Agent`. It embeds with OpenAI, so `OPENAI_API_KEY` must be set. Say where content gets loaded (in agno 3, `Knowledge.insert` or `ainsert`).
- Memory and history: flags on the `Agent`, such as `enable_agentic_memory`, `update_memory_on_run`, `add_history_to_context`, and `num_history_runs` (agno 3 names).
- Schedules: `scheduler=True` on `AgentOS` in `app/main.py`, which needs a restart. Also set `scheduler_base_url="http://127.0.0.1:8000"`: the scheduler calls the API at `127.0.0.1:7777` by default, and the workbench serves on 8000.

**An instruction change.** Read the current instructions and propose a minimal diff. Narrow rather than forbid.

**A bug.** Reproduce it first (`agno-cli agent run <slug> '<failing prompt>'`, then `agno-cli trace get <trace_id>`) and find the layer: instructions (most often), a tool's SQL or description, the model, or the environment.

## Edit

When the change involves a choice the user has not made, describe it in two or three lines and get a yes before editing. Files in scope:

| File | For |
|---|---|
| `agents/<slug>.py` | Instructions, `tools=`, model, memory flags, `knowledge=` |
| `tools/<slug>.yaml` | New or changed SQL tools; revalidate after |
| `app/main.py` | A new sub-agent, the scheduler, an interface |
| `app/agentos.yaml` | Quick prompts that exercise the new capability |
| `pyproject.toml`, `requirements.txt` | A new pip dependency |

If the user asked for several changes, make and test them one at a time so each can be verified on its own.

## Verify

Run a prompt that exercises exactly what changed: one that forces the new tool, the user's failing prompt, or a prompt the new rule is meant to handle.

```bash
agno-cli agent run <slug> '<targeted prompt>'
agno-cli agent continue <slug> <run_id> --confirm      # if it paused; read the arguments first
agno-cli trace list --agent-id <slug> --limit 2
agno-cli trace get <trace_id>
```

Show the user the answer and the tool calls. If it is close, make another pass; after two or three passes without success, stop and ask whether to revert, try another approach, or accept it. Then ask whether there is anything else to change.

## Report

- One line per accepted change.
- `git diff --stat` for the agent and tool files, and a suggested commit message (`feat(<slug>): ...` for tools and capabilities, `fix(<slug>): ...` for bugs).
- Suggest [improve-agent.md](improve-agent.md) to recheck the agent against its wider instructions.
