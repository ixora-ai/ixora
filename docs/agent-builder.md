# Agent Builder

The agent builder is a conversational agent that helps users create custom IBM i agents without writing code. It introspects the target system, generates validated YAML tool definitions, and registers agent components via the AgentOS API.

**Local-only** — gated behind the `IXORA_ENABLE_BUILDER` env var, set in `compose.yaml` for local Docker deployments. Not available on Railway.

## Architecture

```
User ──► Agent Builder Agent ──► creates:
  1. ~/.ixora/user_tools/<agent-id>/tools.yaml   (YAML tool definitions)
  2. POST /components                             (agent registration in DB)

Created agents run with IBMiCLITools:
  run_tool("active_jobs")      ← prefers named YAML tools
  run_sql("SELECT ...")        ← guardrailed, requires confirmation
  list_schemas / list_tables   ← introspection
  describe("SCHEMA.TABLE")    ← DDL generation
  validate_sql("SELECT ...")   ← dry-run validation
```

## Builder Workflow

The agent follows a 7-step conversational workflow (defined in `agents/instructions/ibmi-agent-builder.md`):

1. **Understand the goal** — what the agent should do and which data it needs
2. **Introspect the system** — explore schemas, tables, columns via CLI tools
3. **Craft SQL tools** — write and validate SQL statements
4. **Review with user** — display all tools in a table before creating anything
5. **Generate YAML** — write validated tool definitions to disk
6. **Define the agent** — collaborate on name, description, instructions
7. **Register** — create the agent component via the AgentOS API

## Components

### IBM i CLI Toolkit (`agents/tools/ibmi_cli/`)

`IBMiCLITools` — Agno `Toolkit` wrapping the `ibmi` CLI binary. See the
package [`README`](../agents/tools/ibmi_cli/README.md) for the full tool
list and security invariants; the tools most relevant to the builder flow
are:

| Tool | Description | Notes |
|------|-------------|-------|
| `run_sql` | Execute SQL | Read-only, requires confirmation |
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
path, e.g. `system_health_cli`).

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

`AgentBuilderTools` — Agno `Toolkit` with 3 tools for scaffolding:

| Tool | Description |
|------|-------------|
| `create_tool_yaml` | Validates YAML against `tools/sql-tools-config.schema.json`, injects default sources, writes to `USER_TOOLS_DIR/<agent_id>/tools.yaml` |
| `register_agent` | POSTs component to `/components` API with unique ID suffix |
| `list_user_agents` | Scans `USER_TOOLS_DIR` for existing agent tool files |

### Agent Module (`agents/agent_builder.py`)

Standard agent pattern combining both toolkits. `AGENT_ID = "ibmi-agent-builder"`, registered conditionally in `app/registry.py`.

## Configuration

| Env Var | Default | Purpose |
|---------|---------|---------|
| `IXORA_ENABLE_BUILDER` | (unset) | Feature flag — must be set to enable |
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
