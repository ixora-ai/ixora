# IBM i Agent Builder

The database agent builder is a conversational agent that helps users create custom IBM i **database** agents without writing code — every agent it builds is SQL-driven. It introspects the target system, generates validated YAML tool definitions, and registers agent components via the AgentOS API.

**Enabled by default** — `IXORA_ENABLE_BUILDER` defaults to `true` in `config/features.py`. Set to `false` to opt out.

## Architecture

```
User ──► Database Agent Builder ──► creates:
  1. ~/.ixora/user_tools/<agent-id>/tools.yaml   (YAML tool definitions)
  2. POST /components                             (agent registration in DB)

Created agents run with IBMiCLITools:
  run_tool("active_jobs")                ← prefers named YAML tools
  validate_and_run_sql("SELECT ...")     ← guardrailed, requires confirmation
  list_schemas / list_tables             ← introspection
  describe("SCHEMA.TABLE")               ← DDL generation
  validate_sql("SELECT ...")             ← dry-run validation
```

## Builder Workflow

The agent follows a two-phase conversational workflow (defined in
`agents/instructions/ibmi-agent-builder.md`), mirroring the Agno Studio
"Create Agent" form.

**Phase 1 — build the agent's tools**

1. **Understand the goal** — what the agent should do and which data it needs
2. **Introspect the system** — explore schemas, tables, columns via CLI tools
3. **Craft SQL tools** — write and validate SQL statements
4. **Review with user** — display all tools in a table before creating anything
5. **Read the schema** — `get_tool_yaml_schema` for the live YAML reference
6. **Generate YAML** — write validated tool definitions to disk (`create_tool_yaml`)

(Skip 2–6 if the agent needs no custom SQL tools — it will be toolset-only.)

**Phase 2 — fill the 5-section agent form** (see [Agent config](#agent-config-the-5-section-form))

7. **Read the config schema** — `get_agent_config_schema` for the section reference
8. **§1 Basics** — name, description, instructions; `model_id` (`list_available_models`);
   curated toolsets (`list_available_toolsets`); `db_id` (`list_available_databases`)
9. **§2 Context Management** — `num_history_runs`, `add_history_to_context`
10. **§3 Session State** — `session_state`, `add_session_state_to_context`, `enable_agentic_state`
11. **§4 Agent Memory** — `enable_agentic_memory` *or* `update_memory_on_run` (mutually exclusive)
12. **§5 Advanced** — explicit `component_id`, `metadata`, `config_overrides`
13. **Choose the stage** — publish (live immediately) or draft (saved, not served)

Before `register_agent`, the agent presents a consolidated summary of all five
sections plus the stage and waits for explicit confirmation.

**Editing** — a scope-only change (which toolsets the agent may call) uses
`update_agent_scope`; any other field (model, instructions, history, memory,
metadata, stage, …) uses `update_agent`, which fetches the current config,
applies only the fields you pass, re-checks memory exclusivity on the merged
config, never touches the tool list, and POSTs a new version. Only
builder-created (DB-backed) agents have editable configs.

## Components

### IBM i CLI Toolkit (`agents/tools/ibmi_cli/`)

`IBMiCLITools` — Agno `Toolkit` wrapping the `ibmi` CLI binary. See the
package [`README`](../agents/tools/ibmi_cli/README.md) for the full tool
list and security invariants; the tools most relevant to the builder flow
are:

| Tool | Description | Notes |
|------|-------------|-------|
| `validate_and_run_sql` | Validate then execute SQL | Requires confirmation |
| `list_tools` | List YAML-defined tools in scope for this component | Accepts `tool_path` or `toolsets`; falls back to the instance's construction-time `toolsets` scope when called with no args |
| `describe_tool` | Show parameter schema for a YAML tool | Must be called before `run_tool` |
| `run_tool` | Run a named YAML tool | Gated by the per-component scope (curated toolsets + the agent's own YAML tool names) |
| `list_schemas` / `list_tables` / `list_columns` | Database introspection | |
| `describe` | Generate DDL for an object | |
| `validate_sql` | Dry-run SQL validation | |

Per-component scope lives in `config.dependencies` on the agent
component — not on tool dicts and not on a per-component
`IBMiCLITools` instance. When `register_agent(..., toolsets=[...])`
runs, the builder writes:

```json
"dependencies": {
  "ibmi_toolsets": [...],
  "ibmi_extra_tools": [...],
  "ibmi_extra_inventory": [...]
}
```

Agno deep-copies `config.dependencies` into `run_context.dependencies`
fresh on every run via `resolve_run_options`. The shared
`IBMiCLITools` singleton's `run_tool` / `describe_tool` /
`list_tools` methods read their scope from `run_context.dependencies`
at call time via `_resolve_scope`, falling back to construction-time
instance state only when the dependencies are absent (the static-agent
path).

**Editing an agent**: `update_agent_scope(component_id, agent_id, toolsets=[...])`
fetches the current config via `GET /components/{id}/configs/current`,
replaces `dependencies` with a refreshed scope (re-reading the agent's
YAML for the extras inventory), and POSTs a new published version to
`/components/{id}/configs`. Agno promotes the new version to current
on write.

**No restart required**: new builder-created agents appear in
`GET /agents` immediately (live DB query), their first run resolves
the scope fresh from `config.dependencies`, and re-POSTing a new
config version takes effect on the next run with no restart.

### Builder Tools (`agents/tools/builder.py`)

`AgentBuilderTools` — Agno `Toolkit`:

| Tool | Description |
|------|-------------|
| `get_tool_yaml_schema` | Live reference (fields, example, common mistakes) for authoring the SQL-tool YAML — derived from `tools/sql-tools-config.schema.json` |
| `get_agent_config_schema` | Reference for the 5-section agent config (Basics / Context Management / Session State / Agent Memory / Advanced), the `stage` choice, and the `config_overrides` passthrough (with a sample of safe extra `Agent` kwargs) |
| `create_tool_yaml` | Validates YAML against the schema, injects default sources, writes to `USER_TOOLS_DIR/<agent_id>/tools.yaml` |
| `register_agent` | Builds the full `config` (model + the §2–§5 knobs + `metadata`/`config_overrides`) and POSTs the component to `/components`. `stage` may be `"published"` or `"draft"`; an explicit `component_id` skips the uuid suffix |
| `update_agent` | Full-field edit — `GET /components/{id}/configs/current`, merge only the passed fields (re-checking memory exclusivity on the merged config, never touching `tools`), `POST /components/{id}/configs` as a new version |
| `update_agent_scope` | Surgical scope-only edit (just `dependencies` / curated toolsets) |
| `list_user_agents` | Scans `USER_TOOLS_DIR` for existing agent tool files |
| `list_available_toolsets` | Curated IBM i toolsets (`tools/toolsets.json`) the new agent may invoke |
| `list_available_databases` | Registry databases — pick one for `db_id` |
| `list_available_models` | Model ids the new agent can use (registry models + project defaults + a curated set), each annotated with whether it resolves given the current API keys. Any other `provider:model-id` string is also accepted and validated on use |

`register_agent` / `update_agent` protect `tools`, `dependencies`, and `db` —
those are managed by the builder to preserve the IBM i CLI wiring, so anything
passed for those keys via `config_overrides` is stripped (and reported back in
`stripped_overrides`).

### Agent config (the 5-section form)

`get_agent_config_schema` returns the field reference; the configurable surface
mirrors the Agno Studio "Create Agent" form:

| Section | Fields | Maps to `Agent(...)` |
|---|---|---|
| Basics | `name`, `model_id`, `instructions`, `toolsets`, `db_id` | `name` / `model` / `instructions` / `dependencies.ibmi_toolsets` / `db` |
| Context Management | `num_history_runs`, `add_history_to_context` | same names |
| Session State | `session_state`, `add_session_state_to_context`, `enable_agentic_state` | same names |
| Agent Memory | `enable_agentic_memory` *or* `update_memory_on_run` (mutually exclusive) | same names |
| Advanced | `component_id`, `metadata`, `config_overrides` | `id` / `metadata` / any other `Agent` kwarg |

The component `config` is splatted into `Agent(**config)` by Agno — there's no
schema validation on `/components`, so any valid `Agent` constructor kwarg works
via `config_overrides` (unknown keys are silently dropped). `stage="draft"`
agents are saved but **not served** by AgentOS — they don't appear in the agent
picker until re-published.

### Agent Module (`agents/agent_builder.py`)

Standard agent pattern combining both toolkits. `AGENT_ID = "ibmi-agent-builder"`, registered conditionally in `app/registry.py`.

## First-class create surface — `POST /agents:apply`

Besides the conversational builder, agents can be defined declaratively in a
small, git-committable manifest and applied via a single HTTP endpoint —
`POST /agents:apply` (mounted by `app/agents_builder_router.py`). This is the
server side of the `ixora agents create|apply|update|delete` CLI. The endpoint
expands the **friendly manifest** into the same agno component config the
builder assembles (it reuses the helpers in `agents/tools/builder.py`), writes
any IBM i SQL tools to `user_tools/<id>/tools.yaml`, and persists the component
via the agno `db` layer directly — no self-HTTP round-trip, no restart
(DB-backed agents rehydrate per run via `Agent.from_dict`).

It inherits the app-wide `APIKeyAuthMiddleware` like agno's own `/components`
route (no extra route-level scope — that would 403 the local unauthenticated
stack, which is the primary path).

### Manifest (`*.agent.yaml`)

```yaml
kind: Agent                       # optional; only Agent in v1
id: active-jobs-monitor           # stable id = component_id = agent_id; defaults to slug(name)
name: Active Jobs Monitor
description: Monitors active jobs on IBM i
model: anthropic:claude-sonnet-4-6   # "provider:id"
db: agentos-db                    # optional; defaults to the registry primary db
stage: published                  # published | draft (default published)
instructions: |
  You are an IBM i operations assistant. Prefer named SQL tools.
toolsets: [daily_health, db_performance]   # curated toolset names (validated)
ibmiTools:                        # each entry: a tools-file mapping OR an inline tool def
  - long_running_sql:             # inline (sql-tools-config schema: statement/parameters/security)
      source: default
      description: SQL running longer than :seconds seconds
      statement: |
        SELECT JOB_NAME FROM TABLE(QSYS2.ACTIVE_JOB_INFO()) x
        WHERE V_ELAPSED_TIME > :seconds FETCH FIRST :limit ROWS ONLY
      parameters:
        - { name: seconds, type: integer, default: 5,  min: 1 }
        - { name: limit,   type: integer, default: 25, min: 1, max: 200 }
      security: { readOnly: true }
options:                          # optional agno knobs (the 5-section form)
  num_history_runs: 3
  enable_agentic_memory: true
metadata: { owner: ops-team }
```

The CLI reads any `--ibmi-tools <file>` / `ibmiTools` file refs and ships their
**contents** in the request body (never relies on a shared filesystem), so the
same manifest works against the local stack and a remote `--url` target.

The manifest schema is **strict** (`extra="forbid"` on `ApplyAgentRequest`): an
unknown or typo'd top-level key (e.g. `instructionz`) is **rejected**, not
silently dropped — the server returns 422 and the CLI catches it client-side
first (`Unknown field(s) in manifest: …`). `model` must be `provider:id` with
both halves non-empty (a bad value → 400). `toolsets` and each `ibmiTools` entry
are validated too: an entry missing `source`/`description`, or carrying an
unknown field, is rejected with a precise JSON path (`tools.<name>: 'source' is
a required property`); a malformed/non-mapping entry is rejected client-side.

### Modes & idempotency

| `mode` | Behavior |
|---|---|
| `create` | 409 if `id` already exists; else create. |
| `apply` | Upsert: absent → create; present → new config version **only on a real diff** — `action: "unchanged"` is returned only when the resolved config bytes **and** the requested `stage` both match the current version (re-applying the same config at a different stage writes a new version). Never duplicates a component. |
| `update` | 404 if absent; else **sparse merge** — only the fields you send overwrite the current config (honors `ixora agents update <id> --stage draft`). Empty values for sent fields (e.g. `name: ""`) are rejected, and an invalid `stage` returns **400** (not 500). The merge base is the component's **current (published) config**; a prior `--stage draft` edit creates a separate draft version that isn't promoted to current until re-published (agno's draft/current model). |

`DELETE /agents/{id}` **hard-deletes** the component (204; 404 if absent) so the
id is fully freed for reuse, and also removes the on-disk tool scope at
`user_tools/<id>/` so a future agent reusing the id can't inherit stale tools.

### Response

`POST /agents:apply` returns:

```json
{
  "component_id": "active-jobs-monitor",
  "stage": "published",
  "version": 1,
  "action": "created",          // created | updated | unchanged
  "config_keys": ["db", "dependencies", "instructions", "model", "name", "tools"],
  "stripped_overrides": [],       // option keys rejected as protected (tools/dependencies/db)
  "tools_written": 0              // IBM i SQL tools written to user_tools/<id>/tools.yaml
}
```

The CLI surfaces `tools_written` and `stripped_overrides` in its human output
and never prints `version=null`.

> **Tool consumption:** an apply/builder-created agent is DB-backed and
> rehydrated per run via `Agent.from_dict` onto the bundled `ibmi` CLI toolkit
> (`IBMiCLITools`) by `IxoraRegistry` — so its custom `user_tools/<id>/tools.yaml`
> tools are consumed **regardless of `IXORA_CLI_MODE`** (that flag only switches
> registry-*defined* agents between MCP and the CLI). When an agent has both
> curated `toolsets` and its own `ibmiTools`, `list_tools` surfaces **both**
> (`source: "scope+extras"`); a custom tool whose name collides with a curated
> toolset tool loses to the toolset entry.

### CLI (`@ibm/ixora`)

```bash
ixora agents create -f active-jobs-monitor.agent.yaml      # imperative (409 if exists)
ixora agents create < active-jobs-monitor.agent.yaml       # stdin
ixora agents create --name "Monitor" --model anthropic:claude-sonnet-4-6 \
  --instructions "..." --toolsets daily_health --ibmi-tools ./tools/active-jobs.yaml
ixora agents apply  -f ./agents/                           # directory of *.agent.yaml
ixora agents update active-jobs-monitor --stage draft      # sparse field edit
ixora agents delete active-jobs-monitor
```

The system-prompt flag is `--instructions` (the global `-s, --system` already
selects the target AgentOS system). Add `--dry-run` to any verb to print the
resolved spec as JSON without calling the server.

## Deployment profile

`app/config/deployments/agent_builder.yaml` ships **only** this agent — select
it via `IAASSIST_DEPLOYMENT_CONFIG`:

```bash
IAASSIST_DEPLOYMENT_CONFIG=app/config/deployments/agent_builder.yaml \
  docker compose up -d
```

`IXORA_ENABLE_BUILDER` defaults to `true`, so the `ibmi-agent-builder` module
is registered (`app/registry.py`) and `USER_TOOLS_DIR` is created
(`agents/config.py`) without extra config. For a bare (non-compose) run:

```bash
IAASSIST_DEPLOYMENT_CONFIG=app/config/deployments/agent_builder.yaml \
  uvicorn app.main:app
```

(The `full.yaml` profile also includes the builder by default, since it lists
`agents: all` and the flag is on by default.)

## Configuration

| Env Var | Default | Purpose |
|---------|---------|---------|
| `IXORA_ENABLE_BUILDER` | `true` | Feature flag — set to `false` to disable |
| `IXORA_USER_TOOLS_DIR` | `/data/user_tools` | Where YAML tool files are stored |
| `IXORA_URL` | `http://localhost:8000` | AgentOS API URL for component registration |
| `IBMI_CLI` | `ibmi` | Path to the CLI binary |
| `IBMI_CLI_TIMEOUT` | `120` | Subprocess timeout in seconds |
| `DB2i_HOST` | (unset) | IBM i host for default source injection |
| `DB2i_USER` | (unset) | IBM i user |
| `DB2i_PASS` | (unset) | IBM i password |

## YAML Tool Format

Tools are defined in standard `ibmi-mcp-server` YAML format:

```yaml
tools:
  tool_name:
    source: default
    description: "Clear description for AI agent consumption"
    statement: |
      SELECT column FROM table
      WHERE field = :param_name
      FETCH FIRST :limit ROWS ONLY
    parameters:
      - name: param_name
        type: string
        required: true
        description: "What this parameter filters"
      - name: limit
        type: integer
        default: 50
    security:
      readOnly: true
```

The builder validates all YAML against the official JSON Schema at `tools/sql-tools-config.schema.json` before writing.

## Docker Setup

The `ibmi` CLI is installed via a multi-stage Docker build from `node:20-slim`. User tool files persist on the host at `~/.ixora/user_tools/` via a bind mount with `create_host_path: true`.

```yaml
# compose.yaml (agentos-api)
volumes:
  - type: bind
    source: ${HOME}/.ixora/user_tools
    target: /data/user_tools
    bind:
      create_host_path: true
environment:
  IXORA_ENABLE_BUILDER: "true"
```
