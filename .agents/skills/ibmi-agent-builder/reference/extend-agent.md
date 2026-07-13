# Extend an IBM i agent

User-driven enhancement loop. The user names a change — add a tool, add a
capability, refine the prompt, fix a bug — you implement it with an
Agno-aware eye, verify against the live workbench via `agno-cli`, and ask if
there's more. IBM-i adaptation of the AgentOS railway template's `extend-agent`
prompt.

Difference from `improve-agent.md`: that one is autonomous (you derive the
goals from the agent's instructions and grind a probe loop); this one is
*directed* (the user says what they want; you do exactly that and stop).

## Step 0 — Preconditions

- Workbench running (`curl -sSf http://localhost:8000/health`), `agno-cli`
  context active.
- Ask for the target agent **slug** (`agno-cli agent list`).
- Recommend a branch: `git checkout -b extend/<slug>-$(date +%Y%m%d)`.

## Step 1 — Read the agent first

Open `agents/<slug>.py` (and `tools/<slug>.yaml` if it has one). Capture:
purpose (docstring + `INSTRUCTIONS`), tools wired (built-in `IBMiCLITools`
surface + named YAML tools), and the levers in use (`enable_agentic_memory`,
`num_history_runs`, `knowledge=`, model id). Restate the purpose to the user
in 1–2 sentences — catches "I thought it did X but it actually does Y" upfront.

## Step 2 — Ask what to change

Use the `AskUserQuestion` tool (multi-select OK):

- **Add a SQL tool** — a new named tool in `tools/<slug>.yaml`.
- **Add an agno toolkit / MCP tool** — e.g. web search, a function tool, an
  external MCP server.
- **Add a capability** — a knowledge base (RAG), a memory tweak, a sub-agent /
  context provider, a scheduled task.
- **Refine instructions** — clarify a rule, narrow scope, change tone/format.
- **Fix a bug** — the user has a specific failing prompt / wrong behavior.
- **Something else** — free-form.

For "Fix a bug" / "Something else", ask a follow-up for specifics.

## Step 3 — Ground the change

- **Add a SQL tool** → do Steps 2–4 of `reference/create-agent.md`:
  introspect with the `ibmi` CLI, draft the parameterized statement, validate
  with `ibmi sql --validate`, preview to the user, add it to
  `tools/<slug>.yaml`, run `scripts/validate_tools.py`. (See the `ibmi` CLI
  skill for the introspection commands.)
- **Add an agno toolkit / MCP tool / capability touching the Agno surface**
  (toolkit imports, `knowledge=`, memory flags, sub-agents, scheduler) → look
  it up in the agno docs first. Use the `agno` docs MCP if available
  (`mcp__agno__search_agno`), or fetch `https://docs.agno.com/llms.txt` and
  search inline. Capture: import path, constructor args that matter, required
  env vars, pip dependencies (a toolkit's *Prerequisites* section lists them).
  Don't guess — if the docs return nothing for a name the user gave, tell them
  and offer the generic `MCPTools(url=..., transport=...)`, asking for a URL.
  - *Knowledge base*: `from db import create_knowledge`; instantiate with a
    name + table; pass via `knowledge=` on the `Agent`. Document where
    ingestion happens (`knowledge.add_content_async(...)`). Needs
    `OPENAI_API_KEY` for embeddings.
  - *Memory*: flags on the `Agent` — `enable_agentic_memory`,
    `enable_user_memories`, `add_history_to_context`, `num_history_runs`.
  - *Sub-agent / context provider*: mirror the `WorkspaceContextProvider` /
    sub-agent pattern from agno docs — the parent sees one
    `query_<thing>(question)` tool; the sub-agent does the work.
  - *Scheduled task*: agno scheduler docs + `scheduler=True` on the `AgentOS`
    in `app/main.py` (this one *does* need a restart).
- **Refine instructions** → no docs needed. Read the current `INSTRUCTIONS`,
  propose a minimal diff. Prefer narrowing over forbidding.
- **Fix a bug** → first reproduce it on the live agent
  (`agno-cli agent run <slug> "<failing prompt>"`, then `agno-cli trace get`).
  Identify the layer: `INSTRUCTIONS` (most common), a tool (bad SQL / vague
  description), the model, or env.

## Step 4 — Propose, then edit

Before editing, tell the user in 2–3 lines what you're changing and why; get a
quick "yes" — missteps come from misunderstanding the ask, not bad code.
Then edit. Files in scope:

- `agents/<slug>.py` — instructions, `tools=[...]`, model, memory flags,
  `knowledge=`.
- `tools/<slug>.yaml` — new/changed SQL tools (re-validate after).
- `app/main.py` — only for registering a new sub-agent, enabling the
  scheduler, or wiring an interface (these need `docker compose restart
  agentos-api`).
- `app/config.yaml` — add/update the agent's `quick_prompts` to exercise the
  new capability.
- `pyproject.toml` + `requirements.txt` — only if a new toolkit needs a pip
  dep (then rebuild: `docker compose up -d --build`).

One change per iteration — if the user asked for three things, do them one at
a time so each can be smoke-tested independently.

## Step 5 — Reload

- Edited only files under `agents/`, `tools/`, `app/config.yaml` → uvicorn
  hot-reloads in ~1–2s. Confirm:
  `docker compose exec agentos-api grep -c "<unique substring>" /app/agents/<slug>.py`
- Edited `app/main.py` → `docker compose restart agentos-api`, then poll
  `until curl -sSf http://localhost:8000/health >/dev/null 2>&1; do sleep 1; done`.
- Added pip deps → `docker compose up -d --build`, then poll `/health`.

## Step 6 — Smoke test the change

Pick a prompt that **exercises exactly what you changed** — for "add a tool",
one that forces the new tool to fire; for "fix a bug", the user's failing
prompt; for "refine instructions", a prompt the rule was meant to handle.

```bash
agno-cli agent run <slug> "<the targeted prompt>"          # approve SQL if it pauses
agno-cli trace list --agent-id <slug> --limit 2
agno-cli trace get <trace_id>                               # did the new tool / behavior land?
```

Show the user the response + the tool calls.
- **Yes** → Step 7.
- **Almost** → one more edit pass; iterate at most 2–3 times before stopping
  and asking the user (revert, try a different approach, accept and move on).
- **No / worse** → surface what happened; offer to revert before retrying.

## Step 7 — Loop or wrap up

Ask the user (free-form): *"Anything else to change, or are we done?"*
More → back to Step 2. Done → Step 8.

## Step 8 — Report

- One line per accepted change (lever, what changed).
- `git diff --stat` + a short `git diff` block for the agent / tools files.
- Suggested commit — `feat(<slug>): <one-line>` for tools/capabilities,
  `fix(<slug>): <one-line>` for bugs, `chore(<slug>): refine instructions` for
  prompt-only. Combine if multiple types.
- **Recommended next step** — run `reference/improve-agent.md` to autonomously
  re-verify the agent still does what its (now-wider) `INSTRUCTIONS` say.

### Worked example

Target: `orders-reporter`. User: "it should also handle questions about order
line detail, not just headers." Step 2: "Add a SQL tool." Step 3: `ibmi
describe ORDERS.ORDERDET` → confirm columns (ORDERNO, LINENO, ITEM, QTY,
PRICE); draft `SELECT … WHERE ORDERNO = :orderno ORDER BY LINENO FETCH FIRST
:limit ROWS ONLY`; `ibmi sql --validate` passes. Preview to user → yes. Step
4: add `order_lines` to `tools/orders-reporter.yaml`; `scripts/validate_tools.py`
clean. Step 4 (agent): add a line to `INSTRUCTIONS` — "for line-level
questions, use `order_lines`"; add a quick prompt. Step 5: hot-reload. Step 6:
`agno-cli agent run orders-reporter "show me the lines on order 50012"` →
trace shows `describe_tool(order_lines)` then `run_tool(order_lines, ...)`,
answer lists the lines. Step 7: user says done. Step 8: commit `feat(orders-
reporter): add order_lines tool`; recommend `improve-agent.md`.
