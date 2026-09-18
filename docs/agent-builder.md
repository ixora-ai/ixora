# IBM i Studio Agent

The IBM i Studio Agent is a conversational agent that helps users create custom IBM i **database** agents without writing code — every agent it builds is SQL-driven. It introspects the target system, authors validated Db2-for-i SQL tools, and creates/edits/versions runnable agent components on agno's `StudioTools`. Built agents are DB-backed and runnable immediately — no restart.

> The module is `agents/ibmi_studio_agent.py`; its `AGENT_ID` stays `ibmi-agent-builder` (the stable registry key / chat target / instruction filename). Earlier versions shipped a hand-rolled "Agent Builder"; this is the same surface rebuilt on `StudioTools`.

**Enabled by default** — `IXORA_ENABLE_BUILDER` defaults to `true` in `config/features.py`. Set to `false` to opt out.

## Architecture

```
User ──► IBM i Studio Agent ──► create_agent(...) ──► agno component (DB):
  • config.tools         = the fixed IBM i CLI toolkit (10 tools)
  • config.dependencies  = per-agent scope + custom SQL tools (ibmi_tools, a YAML string)

Created agents run with IBMiToolkit:
  run_tool("active_jobs")                ← prefers named YAML tools
  validate_and_run_sql("SELECT ...")     ← guardrailed, requires confirmation
  list_schemas / list_tables             ← introspection
  describe("SCHEMA.TABLE")               ← DDL generation
  validate_sql("SELECT ...")             ← dry-run validation
```

Custom SQL tools travel **inside the component config** (`dependencies.ibmi_tools`), so they are version-snapshotted with the config and portable across hosts. At run time the CLI backend materializes that YAML string to a RAM-backed, content-addressed path (`/dev/shm/ixora-ibmi-tools/<hash>`) just-in-time — the `ibmi` CLI reads tools only from a filesystem path, and the default `${DB2i_*}` source block is injected there (never stored in the DB row).

## Builder Workflow

The agent follows a two-phase, human-in-the-loop workflow (defined in `agents/instructions/ibmi-agent-builder.md`). It discovers live names first (never guesses), confirms at every milestone, and pauses for approval before any create/edit/delete.

**Phase 1 — design the agent's SQL tools**

1. **Understand the goal** — what the agent should do and which data it needs
2. **Introspect the system** — explore schemas, tables, columns via the MCP-backed `IBMiToolkit`
3. **Craft SQL tools** — write statements and validate each with `validate_sql`
4. **Read the schema** — `get_tool_yaml_schema` for the live YAML reference
5. **Validate the YAML** — `create_tool_yaml` validates against the schema and returns the canonical YAML (it does **not** persist — the YAML is attached to the agent in Phase 2)

(Skip 2–5 if the agent needs no custom SQL tools — it will be toolset-only.)

**Phase 2 — create the agent**

6. **Synthesize** name, description, and instructions from the goal and tools
7. **Choose** `model_id` (`list_available_models`), curated `toolsets` (`list_available_toolsets`), and `db_id` (`list_available_databases` — needed so paused confirmation runs persist)
8. **Preview** the full configuration and wait for explicit confirmation
9. **Create** — `create_agent(..., ibmi_tools_yaml=<validated YAML>)` publishes the agent live immediately

**Editing & versioning** — `edit_agent(agent_id, ...)` applies only the fields you pass (instructions, model, toolsets, or a full replacement `ibmi_tools_yaml`). With versioning on, edits save as a **draft**; `publish_component` promotes it, and `list_versions` / `get_component(version=)` / `set_current_version` inspect or roll back. `get_agent_tools` returns an agent's stored SQL tools so they can be read before editing. `archive_component` retires an agent (there is no hard delete; `restore_component` brings it back).

**Human-in-the-loop** — `create_agent`, `edit_agent`, `create_tool_yaml`, `archive_component`, and `delete_version` are confirmation-gated; the run pauses with the concrete change for the user to approve. `UserFeedbackTools` (`ask_user`, multiple-choice) and `UserControlFlowTools` (`get_user_input`, free-text) let the agent collect a missing toolset/model choice or instruction text before acting. `run_agent` is **not** gated — it reads through to the built agent's own HITL.

## Components

### IBM i Toolkit (`agents/tools/ibmi/`)

`IBMiToolkit` — Agno toolkit that runs IBM i tools (progressive disclosure: `list_tools` → `describe_tool` → `run_tool`). The runtime engine is **unchanged** by the Studio rebuild. See the package [`README`](../agents/tools/ibmi/README.md) for the full tool list and security invariants; the tools most relevant to the builder flow:

| Tool | Description | Notes |
|------|-------------|-------|
| `validate_and_run_sql` | Validate then execute SQL | Requires confirmation |
| `list_tools` | List YAML-defined tools in scope for this component | Falls back to the instance's construction-time `toolsets` scope when called with no args |
| `describe_tool` | Show parameter schema for a YAML tool | Must be called before `run_tool` |
| `run_tool` | Run a named YAML tool | Gated by per-component scope (curated toolsets + the agent's own YAML tool names) |
| `list_schemas` / `list_tables` / `list_columns` | Database introspection | |
| `describe` | Generate DDL for an object | |
| `validate_sql` | Dry-run SQL validation | |

Per-component scope lives in `config.dependencies` on the agent component. `create_agent(..., toolsets=[...], ibmi_tools_yaml=...)` writes:

```json
"dependencies": {
  "ibmi_toolsets": [...],
  "ibmi_extra_tools": [...],
  "ibmi_extra_inventory": [...],
  "ibmi_tools": "tools:\n  active_jobs:\n    ..."
}
```

Agno deep-copies `config.dependencies` into `run_context.dependencies` fresh on every run. The shared CLI-backed `IBMiToolkit` singleton resolves its scope from `run_context.dependencies` at call time, and the CLI backend materializes `ibmi_tools` to a RAM path for `run_tool`. A toolset-only agent has no `ibmi_tools` key (and no on-disk path) — its scope is just the curated toolsets.

**No restart required**: new agents appear in `GET /agents` immediately (live DB query), their first run resolves scope fresh from `config.dependencies`, and a new config version takes effect on the next run.

### Studio Tools (`agents/tools/ibmi_studio.py`)

`IBMiStudioTools(StudioTools)` — an agno `StudioTools` subclass. It inherits component discovery, per-request rebuild, and draft/published versioning, and overrides create/edit to wire IBM i scope:

| Tool | Description |
|------|-------------|
| `list_components` / `get_component` / `run_agent` | Discover, inspect, and run DB-backed agents (inherited; `get_component(version=)` reads a specific version) |
| `create_agent` | Build + publish an agent: the fixed IBM i CLI toolkit, curated `toolsets`, optional `ibmi_tools_yaml` stored in the config, and optional learning (`enable_learning=True` / `learning_name`) — the shared `ixora` machine, stored as `learning: {"name": "ixora"}`. Confirmation-gated |
| `edit_agent` | Sparse-merge edit (instructions / model / toolsets / `ibmi_tools_yaml` / learning knobs; `learning_name=""` or `enable_learning=False` detaches) → a new **draft**. Confirmation-gated |
| `archive_component` / `restore_component` | Retire a component and bring it back — no hard delete (inherited). Archiving is confirmation-gated |
| `list_versions` / `publish_component` / `set_current_version` / `delete_version` | Versioning lifecycle (inherited). `delete_version` is confirmation-gated |
| `validate_component` / `list_learning` | Dry-run a stored config; list registry learning machines (inherited) |
| `get_tool_yaml_schema` | Live SQL-tool YAML reference (fields, example, common mistakes) from `tools/sql-tools-config.schema.json` |
| `create_tool_yaml` | Validate authored tool YAML and return its canonical form — **does not persist**. Confirmation-gated |
| `get_agent_tools` | Return a built agent's stored custom SQL-tool YAML |
| `list_available_toolsets` / `list_available_databases` / `list_available_models` | Discovery for `toolsets` / `db_id` / `model_id` |

The class-free config assembly and SQL-tool validation helpers live in `agents/tools/ibmi_studio_shared.py`, shared with the declarative router so both paths produce **byte-identical** configs.

### Agent Module (`agents/ibmi_studio_agent.py`)

Standard agent pattern combining the runtime engine, the Studio tools, the two HITL toolkits, and web research. `AGENT_ID = "ibmi-agent-builder"`, declared in the component registry under `app/packs/` (copy the shape of an existing catalog entry) and env-gated by `IXORA_ENABLE_BUILDER`.

## Manifest v1 — `POST /components:compile`

Agents are defined declaratively in a git-committable `*.agent.yaml` **manifest**. The manifest is an **input format, never a storage format**: `POST /components:compile` (mounted from `app/manifest/router.py`) turns it into the exact `ComponentCreate` body agno's native `POST /components` route takes, and the `ixora` CLI then writes through agno's `/components` routes — which own identity, `user_id` ownership, member/step link resolution and compare-and-set guards. Only the compiled agno config is persisted, so a manifest schema change is a compiler change, never a data migration. Tracking: ixora#275.

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/ibmi-agi/ixora/main/docs/schemas/agent-manifest.v1.schema.json
apiVersion: ixora/v1                        # optional; only ixora/v1 today
kind: Agent                                 # discriminator; only Agent compiles in v1
id: active-jobs-monitor                     # optional — omit to let AgentOS mint one from the name
name: Active Jobs Monitor
description: Monitors active jobs on IBM i
model: anthropic:claude-sonnet-4-6          # provider:model-id
instructions: |                             # or {file: ./instructions.md}, resolved by the CLI
  You are an IBM i operations assistant. Prefer named SQL tools.
tools:
  toolsets: [daily_health, db_performance]  # curated names (GET /toolsets)
  ibmi:                                     # the `tools:` block of a sql-tools-config file, keyed by tool name
    long_running_sql:
      source: default
      description: SQL running longer than :seconds seconds
      statement: |
        SELECT JOB_NAME FROM TABLE(QSYS2.ACTIVE_JOB_INFO()) x
        WHERE V_ELAPSED_TIME > :seconds FETCH FIRST :limit ROWS ONLY
      parameters:
        - { name: seconds, type: integer, default: 5,  min: 1 }
        - { name: limit,   type: integer, default: 25, min: 1, max: 200 }
      security: { readOnly: true }
  ibmi_files: [./tools/jobs.yaml]           # merged into `ibmi` by the CLI before compiling
skills: [ibmi, {name: ops-runbook, version: 3}, {path: ./skills/my-skill}]  # platform skills, see skills.md
knowledge: User Documents                   # knowledge base display name
learning: true                              # true | false | "<machine name>" ("" detaches)
stage: published                            # published | draft (default published)
options:                                    # raw agno Agent fields under agno's own names
  num_history_runs: 3
  markdown: true
metadata: { owner: ops-team }
```

Rules:

- **snake_case everywhere; `extra: forbid`** on every level — an unknown key is a 422, never a silently dropped field. The JSON Schema at `docs/schemas/agent-manifest.v1.schema.json` (regenerated by `make manifest-schema`, CI-checked by `make manifest-schema-check`, served live at `GET /manifests/schema`) gives editors completion and inline errors.
- **agno fields are never renamed.** Anything that maps one-to-one onto an agno `Agent` field goes under `options` with agno's name; only fields with Ixora semantics (`model`, `instructions`, `tools`, `knowledge`, `learning`) are top-level. `options.tools`, `options.dependencies` and `options.db` are protected: ignored and reported in `warnings`.
- **`mode` is not in the file** — create / apply / update are CLI verbs.
- **Client-side forms** (`instructions: {file: …}`, `tools.ibmi_files`) are in the schema so editors validate them, but the compiler refuses them unresolved (400): the CLI reads the files and ships their contents, so the same manifest works against a remote `--url` target.
- **`skills`** references [platform skills](skills.md) by name (latest visible version, pinned at compile time), `{name, version}` to pin explicitly, or `{path}` — a client-side form the CLI pushes with `ixora agents skills push` before compiling. The compiled config carries `dependencies.skills: [{id, name, version}]`, and `app/_skills_attach.py` attaches them when the agent loads.
- **`learning`** replaces the old `options.enable_learning` / `learning_name` pair, which the compiler now rejects. Wiring learning drops the legacy `enable_agentic_memory` / `update_memory_on_run` flags a config carried (the agno Studio rule); adding a legacy flag to a learning agent is refused.

### Request / response

```jsonc
// POST /components:compile
{ "manifest": { ...the YAML above as JSON... },
  "base": { ...current config... } }     // optional: sparse merge for `update`
```

```jsonc
{
  "component": {                          // exactly agno's ComponentCreate body
    "component_id": "active-jobs-monitor", // null when the manifest has no id → agno mints one
    "component_type": "agent",
    "name": "Active Jobs Monitor",
    "description": "Monitors active jobs on IBM i",
    "metadata": { "owner": "ops-team", "ixora": { "manifest_version": "ixora/v1" } },
    "config": { "name": …, "model": …, "tools": [...], "dependencies": {...}, "db": {...}, ... },
    "stage": "published"
  },
  "warnings": ["options.tools ignored: protected key"],
  "resolved": { "model": "anthropic:claude-sonnet-4-6", "toolsets": ["daily_health"], "ibmi_tools": 1 }
}
```

With `base`, only the manifest fields present are applied onto the current config (a `tools` block rebuilds the IBM i scope, keeping the stored custom tools unless `tools.ibmi` is given; `knowledge: null` detaches). The fixed IBM i CLI toolkit list is always re-stamped, which is what heals a pre-agno-3.0 agent's stale stored tool list.

Platform validation errors (unknown toolset, model, database, knowledge base or learning machine; conflicting memory knobs; an id with whitespace or path characters) are 400 with a `field: reason` detail. The route is read-only and stateless: it never touches components. Write path from the CLI:

1. `GET /components/{id}/configs/current` — 404 means create.
2. create → `POST /components` with `component`.
3. apply → compare `config` bytes and `stage`; on a diff `POST /components/{id}/configs` with `guard.latest_version` set to the version just read — a 409 means someone else wrote first.
4. update → compile with `base` = the current config, then step 3.

## First-class create surface — `POST /agents:apply` (removed by ixora#275)

> **Deprecated:** this route and its camelCase manifest are removed by the last PR of ixora#275, once the `ixora` CLI writes through `POST /components:compile` + agno's `/components` routes. Nothing below applies to v1 manifests.

Besides the conversational agent, agents can be defined declaratively in a small, git-committable manifest and applied via a single HTTP endpoint — `POST /agents:apply` (mounted by `app/agents_builder_router.py`). This is the server side of the `ixora agents create|apply|update|delete` CLI. The endpoint expands the **friendly manifest** into the same agno component config the Studio agent's `create_agent` produces (it reuses the helpers in `agents/tools/ibmi_studio_shared.py`), stores any IBM i SQL tools in `config.dependencies.ibmi_tools`, and persists the component via the agno `db` layer directly — no self-HTTP round-trip, no restart (DB-backed agents rehydrate per run via `Agent.from_dict`).

It inherits the app-wide `APIKeyAuthMiddleware` like agno's own `/components` route (no extra route-level scope — that would 403 the local unauthenticated stack, which is the primary path).

> The declarative router supports the full agno knob surface (`options` → history / session-state / learning (`enable_learning`, `learning_name`) / legacy memory toggles / `config_overrides`), which the conversational `create_agent` keeps off its own arg list for simplicity (it takes only the learning knobs). Both paths share the same config assembly, so a manifest and a chat-built agent with equivalent inputs are byte-identical.

### Manifest (`*.agent.yaml`)

```yaml
kind: Agent                       # optional; only Agent in v1
id: active-jobs-monitor           # stable id = component_id; defaults to slug(name)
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
options:                          # optional agno knobs
  num_history_runs: 3
  enable_learning: true           # shared `ixora` learning machine: per-system learnings + user memory
metadata: { owner: ops-team }
```

`enable_learning: true` (or `learning_name: ixora`) stores `learning: {"name": "ixora"}` — a reference the registry resolves to the live shared machine on every load (see [learning.md](learning.md)). It is mutually exclusive with the legacy `enable_agentic_memory` / `update_memory_on_run` flags (400 when both are asked for; an `update` that switches an agent to learning drops the pair it carried), because both register `update_user_memory` and the legacy tool would shadow the store's.

The CLI reads any `--ibmi-tools <file>` / `ibmiTools` file refs and ships their **contents** in the request body (never relies on a shared filesystem), so the same manifest works against the local stack and a remote `--url` target.

The manifest schema is **strict** (`extra="forbid"` on `ApplyAgentRequest`): an unknown or typo'd top-level key (e.g. `instructionz`) is **rejected**, not silently dropped — the server returns 422 and the CLI catches it client-side first (`Unknown field(s) in manifest: …`). `model` must be `provider:id` with both halves non-empty (a bad value → 400). `toolsets` and each `ibmiTools` entry are validated too: an entry missing `source`/`description`, or carrying an unknown field, is rejected with a precise JSON path (`tools.<name>: 'source' is a required property`).

### Modes & idempotency

| `mode` | Behavior |
|---|---|
| `create` | 409 if `id` already exists; else create. |
| `apply` | Upsert: absent → create; present → new config version **only on a real diff** — `action: "unchanged"` is returned only when the resolved config bytes **and** the requested `stage` both match the current version. Never duplicates a component. |
| `update` | 404 if absent; else **sparse merge** — only the fields you send overwrite the current config. Empty values for sent fields (e.g. `name: ""`) are rejected, and an invalid `stage` returns **400** (not 500). The merge base is the component's **current (published) config**. |

`DELETE /agents/{id}` **archives** the component with the same agno 3.0 semantics as `DELETE /components/{id}` (204; 404 if absent or already archived; 409 if a live team still pins it). The id stays **reserved**: `create`/`apply`/`update` on an archived id return 409 naming the restore route until `POST /components/{id}/restore` brings the agent back with every config version. In the same transaction every schedule targeting the agent is disabled with `disabled_reason=target_archived:agent:<id>`, and agno refuses to re-enable those schedules (409) until the agent is restored — a hard delete left nothing for that guard to see. Custom tools live in the config and come back with the restore; a legacy `user_tools/<id>/` directory is left in place for the same reason.

### Response

```json
{
  "component_id": "active-jobs-monitor",
  "stage": "published",
  "version": 1,
  "action": "created",          // created | updated | unchanged
  "config_keys": ["db", "dependencies", "instructions", "model", "name", "tools"],
  "stripped_overrides": [],       // option keys rejected as protected (tools/dependencies/db)
  "tools_written": 1              // count of IBM i SQL tools stored in config.dependencies.ibmi_tools
}
```

> **Tool consumption:** an apply/Studio-created agent is DB-backed and rehydrated per run via `Agent.from_dict` onto the registry's CLI-backed `IBMiToolkit` (registered as **`ibmi-cli`**) — its custom `ibmi_tools` are materialized for the CLI backend at run time. `config.tools` holds fully serialized `Function` dicts tagged with that toolkit name: Agno resolves a stored tool by `(toolkit, name)` and a strict load — which is how AgentOS loads DB components — refuses a bare `{name, description}` reference. See [Tool Rehydration](registry.md#tool-rehydration); agents created before agno 3.0 must be re-saved with `ixora agents apply`. When an agent has both curated `toolsets` and its own `ibmiTools`, `list_tools` surfaces **both**; a custom tool whose name collides with a curated toolset tool loses to the toolset entry.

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

The system-prompt flag is `--instructions` (the global `-i, --instance` already selects the target AgentOS instance). Add `--dry-run` to any verb to print the resolved spec as JSON without calling the server.

## Deployment profile

Deployments select components by pack under `app/config/deployments/`. The default config (`full.yaml`, which selects every pack via `packs: all`) includes this agent, and `IXORA_ENABLE_BUILDER` defaults to `true`, so it is registered through the pack registry under `app/packs/` without extra config. To ship a narrower deployment, point `IAASSIST_DEPLOYMENT_CONFIG` at a config that selects specific packs — see [`docs/deployment.md`](deployment.md).

## Configuration

| Env Var | Default | Purpose |
|---------|---------|---------|
| `IXORA_ENABLE_BUILDER` | `true` | Feature flag — set to `false` to disable |
| `DB2i_HOST` | (unset) | IBM i host for default source injection (at tool materialization) |
| `DB2i_USER` | (unset) | IBM i user |
| `DB2i_PASS` | (unset) | IBM i password |

## YAML Tool Format

Tools are defined in standard `ibmi-mcp-server` YAML format and validated against the official JSON Schema at `tools/sql-tools-config.schema.json`:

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

The `sources` block (with `${DB2i_*}` env placeholders, expanded by the `ibmi` CLI at execution time) is injected when the tools are materialized for a run — it is not stored in the component config.
