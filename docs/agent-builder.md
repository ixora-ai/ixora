# IBM i Studio Agent

The IBM i Studio Agent is a conversational agent that helps users create custom IBM i **database** agents without writing code — every agent it builds is SQL-driven. It introspects the target system, authors validated Db2-for-i SQL tools, and creates/edits/versions runnable agent components on agno's `StudioTools`. Built agents are DB-backed and runnable immediately — no restart.

> The module is `agents/ibmi_studio_agent.py`; its `AGENT_ID` stays `ibmi-agent-builder` (the stable registry key / chat target / instruction filename). Earlier versions shipped a hand-rolled "Agent Builder"; this is the same surface rebuilt on `StudioTools`.

**Enabled by default** — `IXORA_ENABLE_BUILDER` defaults to `true` in `config/features.py`. Set to `false` to opt out.

## Architecture

```
User ──► IBM i Studio Agent ──► create_agent(...) ──► agno component (DB):
  • config.tools         = the fixed IBM i toolkit
  • config.dependencies  = per-agent scope + custom SQL tools (ibmi_tools, a YAML string)

Created agents run with IBMiToolkit:
  run_tool("active_jobs")                ← prefers named YAML tools
  validate_and_run_sql("SELECT ...")     ← guardrailed, requires confirmation
  list_schemas / list_tables             ← introspection
  describe("SCHEMA.TABLE")               ← DDL generation
  validate_sql("SELECT ...")             ← dry-run validation
```

Custom SQL tools travel **inside the component config** (`dependencies.ibmi_tools`), so they are version-snapshotted with the config and portable across hosts. At run time the in-process `IBMiToolkit` reads them from the calling agent's stored definition. A Studio agent declares no profiles: its calls run on the connection bound to its implicit `default` slot (`ixora agents bind <id> <connection>`), and it refuses to run until one is bound.

## Builder Workflow

The agent follows a two-phase, human-in-the-loop workflow (defined in `agents/instructions/ibmi-agent-builder.md`). It discovers live names first (never guesses), confirms at every milestone, and pauses for approval before any create/edit/delete.

**Phase 1 — design the agent's SQL tools**

1. **Understand the goal** — what the agent should do and which data it needs
2. **Introspect the system** — explore schemas, tables, columns via the in-process `IBMiToolkit`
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
| `run_tool` | Run a named read-only YAML tool | Gated by per-component scope (curated toolsets + the agent's own YAML tool names) |
| `run_write_tool` | Run a YAML tool marked `readOnly: false` | Requires confirmation; same scope gate |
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

The shared `IBMiToolkit` resolves scope, profile slot, and the agent's own YAML tools from the calling agent's stored `dependencies` at call time — never from `run_context.dependencies`, which a caller can override through the run form. A toolset-only agent has no `ibmi_tools` key — its scope is just the curated toolsets.

**No restart required**: new agents appear in `GET /agents` immediately (live DB query), their first run resolves scope fresh from `config.dependencies`, and a new config version takes effect on the next run.

### Studio Tools (`agents/tools/ibmi_studio.py`)

`IBMiStudioTools(StudioTools)` — an agno `StudioTools` subclass. It inherits component discovery, per-request rebuild, and draft/published versioning, and overrides create/edit to wire IBM i scope:

| Tool | Description |
|------|-------------|
| `list_components` / `get_component` / `run_agent` | Discover, inspect, and run DB-backed agents (inherited; `get_component(version=)` reads a specific version) |
| `create_agent` | Build + publish an agent: the fixed IBM i toolkit, curated `toolsets`, optional `ibmi_tools_yaml` stored in the config, and optional learning (`enable_learning=True` / `learning_name`) — the shared `ixora` machine, stored as `learning: {"name": "ixora"}`. Confirmation-gated |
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

## Manifest v2 — `POST /manifests:apply`

Agents can also be defined declaratively in a git-committable `agent.yaml` **manifest** (`app/manifest/`). The manifest is an input format: `ixora agents apply` sends it with the files it references as one bundle, and the server compiles it to an agno agent config and writes a new **published** component version only when the definition changed. Which connection fills each profile slot, and a model override, are instance wiring (`ixora agents bind`, `ixora agents set-model`) that persists across applies. The decisions are in [`agent-runtime/DECISIONS.md`](agent-runtime/DECISIONS.md).

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/ibmi-agi/ixora/main/docs/schemas/agent-manifest.v2.schema.json
kind: Agent                                 # required; apiVersion: ixora/v2 is optional
id: order-holds                             # required, stable
name: Order Holds
description: Reports orders stuck on hold and releases credit holds that qualify.
instructions: { file: instructions.md }     # or an inline string
model: anthropic:claude-sonnet-4-6          # a preference: used only when the instance catalog has it
profiles:                                   # slots; none declared = one implicit slot `default`
  inspect:
    description: Read orders and hold history in ORDLIB
    requires:                               # guidance: reported with GRTOBJAUT/GRANT fixes, never enforced
      objects: [{ object: ORDLIB/ORDHDR, type: "*FILE", authority: "*USE" }]
  release:
    requires:
      sql_privileges: [{ privilege: EXECUTE, on: PROCEDURE ORDLIB.RELEASE_HOLD }]
      special_authorities: ["*JOBCTL"]
      function_usage: [QIBM_DB_SQLADM]
tools:
  profile: inspect                          # slot for built-in tools, toolsets, and tools without `profile:`
  toolsets: [daily_health]
  ibmi: { <name>: <tool> }                  # inline sql-tools-config tools
  ibmi_files: [tools/holds.yaml]            # relative to the manifest, shipped in the bundle
skills: [ibmi, {name: ops-runbook, version: 3}, {path: ./skills/my-skill}]
knowledge: User Documents                   # knowledge base display name
learning: true
options: { num_history_runs: 3 }            # raw agno Agent fields under agno's own names
metadata: { owner: ops-team }
```

Rules:

- **`extra: forbid`** on every level: an unknown key is refused. The JSON Schema at `docs/schemas/agent-manifest.v2.schema.json` is regenerated by `make manifest-schema`, CI-checked by `make manifest-schema-check`, and served at `GET /manifests/schema`.
- **Slots.** Every tool's `profile` must be a declared slot. With several slots, a tool without `profile:` needs `tools.profile`; without `tools.profile` the built-in IBM i tools belong to no slot and `tools.toolsets` is refused (least authority).
- **Writes.** A tool with `security.readOnly: false` runs only through `run_write_tool`, which asks the user to confirm.
- **Skills** with `{path}` are pushed by the CLI first and sent as `{name, version}`; a name pins the latest visible version. `app/_agent_load.py` attaches them when the agent loads.

### Apply, diff, versions

`POST /manifests:apply` and `POST /manifests:diff` (same body, no write) take `{manifest, files, source: {ref, commit, dirty}, expected_version?}` and answer `{agent_id, action: created|updated|unchanged, version, previous_version, source, previous_source, changes: [{class, summary}], warnings, unbound, bind_command, findings, checks, suggested_requires, references}`:

- the same digest as the current version is `unchanged` and writes nothing; a new version records its git source (`{ref, commit, dirty}`) in its stamp and the commit as its notes;
- `expected_version` that is not current is `409 version_conflict` with `current_version`; an id held by a code-defined, archived, or non-manifest agent is `409 agent_id_taken` / `agent_archived`; an invalid bundle is `400 manifest_invalid`;
- `changes` are classed `content`, `surface` (tools, parameters, `readOnly`, toolsets, slots of tools), or `authority` (profiles, `requires`);
- for bound slots whose `requires` changed (and on the first apply), `findings` check the connection's user profile and carry the grant line; `checks` compare each tool's SQL (`QSYS2.PARSE_STATEMENT`) with its slot's `requires` when the slot declares it, and `suggested_requires` / `references` say what each slot's tools use (a diff returns them for an unchanged definition too). All are warn-only;
- the first apply records the caller as the agent's owner (agno's `components.user_id`: the person, or `sa:<name>` for a service account); a later apply by anyone but the owner or an admin is `403 not_agent_owner`, even when nothing changed.

`GET /agents/{id}/versions` lists versions with their stage and git source; `POST /agents/{id}/versions/{version}/current` rolls back (bindings are unchanged; owner or admin only). agno's routes that edit a manifest agent's definition answer `409 definition_managed`.

### CLI (`@ibm/ixora`)

```bash
ixora agents init ./order-holds                             # scaffold agent.yaml, instructions.md, tools/
ixora agents apply ./order-holds/ [--dry-run] [--expect-version N]
ixora agents diff ./order-holds/
ixora agents bind order-holds inspect=<connection> release=<connection>
ixora agents versions order-holds
ixora agents rollback order-holds 3
ixora agents set-model order-holds <provider:model> | --clear   # owner or admin; --clear sends {"model": null}
ixora agents run order-holds '…' --model <provider:model>  # one run, any catalog model
ixora agents delete order-holds                             # DELETE /agents/{id}: archive, disable schedules, forget bindings
```

## Deployment profile

Deployments select components by pack under `app/config/deployments/`. The default config (`full.yaml`, which selects every pack via `packs: all`) includes this agent, and `IXORA_ENABLE_BUILDER` defaults to `true`, so it is registered through the pack registry under `app/packs/` without extra config. To ship a narrower deployment, point `IAASSIST_DEPLOYMENT_CONFIG` at a config that selects specific packs — see [`docs/deployment.md`](deployment.md).

## Configuration

| Env Var | Default | Purpose |
|---------|---------|---------|
| `IXORA_ENABLE_BUILDER` | `true` | Feature flag — set to `false` to disable |

## YAML Tool Format

Tools are defined in the `ibmi-mcp-server` YAML format and validated against the JSON Schema at `tools/sql-tools-config.schema.json`. The API executes them in-process over Mapepire, on the connection bound to the tool's profile slot: a tool may name its slot with `profile:`, `enabled: false` hides a tool, and parameter constraints (`enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, `itemType`; arrays expand to `IN (?, ?, ?)`) are enforced before the statement runs:

```yaml
tools:
  tool_name:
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
