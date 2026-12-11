# Agno Registry

The agno `Registry` holds the live objects that stored components reference by name. AgentOS uses it for two things:

- **Rehydration:** when AgentOS loads a stored agent (a manifest or Studio agent) from Postgres, it resolves the agent's tools, model, knowledge base, learning machine, and database against the registry.
- **Discovery:** `GET /registry` (`ixora registries list`) lists what the registry holds. It needs `registry:read`, which the `member` role holds (template version 5): os.agno.com Studio's builder lists the registry to offer tools, models and knowledge bases. The response shows class paths, model ids, provider names and tool schemas, never a base URL or a key.

`app/factory.py` calls `create_registry()` at startup and passes the result to `AgentOS(registry=...)`.

## What the registry holds

`create_registry()` in `registry/__init__.py` returns a `Registry` named `ixora` with:

| Entry | Source | Notes |
|---|---|---|
| Toolkit `ibmi` | `IBMiToolkit(name="ibmi")` | Always registered. Unscoped: each call reads its scope from the calling agent's stored `dependencies`. |
| Slack toolkit | `agents.utils.toolsets.slack_tools()` | Only when `SLACK_TOKEN` is set. |
| Models | `registry/models.py:create_model_entries()` | The default, team, and leader models, plus every `IXORA_MODELS` entry, deduplicated. A malformed `IXORA_MODELS` entry is logged and skipped. Models admins add through the API (`ixora.model_catalog`) are not registered: stored agents do not need them here (see below). |
| Database | `registry/databases.py:create_db_entries()` | The shared Postgres database. |
| Knowledge bases | `registry/databases.py:knowledge_entries()` | Learned Knowledge, IBM i Security Knowledge, User Documents (`create_knowledge_entries()`), plus the created ones (`knowledge/bases.py`). A stored `knowledge: {"name": ...}` resolves by agno's name: the display name of a built-in base, the id of a created one. |
| Vector databases | `registry/databases.py:create_vector_db_entries()` | Each knowledge base's own `PgVector`, not a copy (see below). |
| Learning machine | `learning.get_learning()` | The shared machine named `ixora`; a stored `learning: {"name": "ixora"}` resolves to it. See [learning.md](learning.md). |

Model entries are built with `agents.base.get_model`, so a model on a named endpoint (`IXORA_ENDPOINTS`) registers with its base URL, and a model on a stored provider is tagged to read its key and URL at call time.

A stored agent's or team's model does not depend on this list. Before agno rehydrates a stored agent or team, `app/_agent_load.py` replaces its model with a live one (`runtime/models.py:stored_model`), and agno keeps a model instance as it is:

- a manifest agent: its override, else its manifest's model while the catalog holds it, else the instance default; the first that builds;
- a team manifest's team: its manifest's model while the catalog holds it, else the instance default. A stored team with no model runs the instance default, and a team whose leader model cannot be built does not load, so agno never falls back to its own default model;
- another stored agent or team: its model, and its `reasoning_model` and `followup_model` (or `followups.model`) when set, must be in the catalog. One outside it does not load: a run answers 422 with the catalog message, and listings leave the component out. There is no fallback to the default. A catalog model that names `anthropic`, `openai` or `google`, a custom provider (resolved from agno's provider and name, so `xiaomi mimo` is `xiaomi`), an `IXORA_ENDPOINTS` name, or a name agno does not know is built through `agents.base.get_model`, so it gets its endpoint URL or stored provider;
- a `provider:id` string is read as the model dict `{provider, id}`, so `anthropic:claude-x` is built the same way;
- a catalog model of another agno provider (for example `ollama`) is left to agno.

So a model added or removed through the API applies on the next load in every process on the database. A removed model never leaves a manifest agent unable to load; a Studio agent or team on it stops loading until its model is changed or the model is added back.

Vector databases are the live instances because the registry deduplicates by `id`, and `PgVector` derives its id from `(db_url, table)`. A rebuilt copy would share the id with the live instance and collide every time AgentOS walks a component's knowledge.

## Tool rehydration

A stored agent's tools are serialized `Function` dicts. On load, agno 3.0's `Registry.rehydrate_functions()` resolves each one by `(toolkit, name)`:

1. `Function.from_dict()` restores what the config owns: description and parameter schema.
2. The stored `toolkit` key selects the registry toolkit. A strict load, which AgentOS uses for stored components, refuses the name-only fallback.
3. The matched registry function supplies the entrypoint and every `RUNTIME_ONLY_FIELDS` value (`pre_hook`, `tool_hooks`, `skip_entrypoint_processing`, and others). The `describe_tool`-before-`run_tool` pre-hook therefore survives the database round trip.
4. The matched registry function also supplies `requires_confirmation`, `external_execution` and `approval_type`, whatever the stored dict says. agno keeps the stored values; `app/_agent_load.py` adds these fields to `RUNTIME_ONLY_FIELDS`, so a stored config cannot turn off a tool's confirmation in other users' runs. Only the approval mode clears a confirmation ([agents.md](agents.md#approval-mode)).

Two rules follow:

- **Store full serialized functions.** A bare `{name, description}` cannot be resolved, and a strict load raises `ComponentRehydrationError` (a 422 on run or delete). `agents/tools/ibmi_studio_shared.py` builds `_IBMI_TOOLS` by serializing the live toolkit; the manifest compiler and the Studio agent both use it.
- **One toolkit name.** Code-defined and stored agents share the toolkit name `ibmi` (`IBMI_TOOLKIT_NAME`). Every instance runs the same in-process Mapepire backend.

A stored agent saved before agno 3.0 (name-only tool dicts) or under the removed `ibmi-cli` toolkit name fails to load with 422. There is no migration for these agents. Rebuild one from a manifest under a new id: `ixora agents apply` refuses an id a non-manifest agent holds (409 `agent_id_taken`).

## Skills on load

agno 3.0 restores `tools`, `knowledge`, `learning`, and `db` through the registry, but not `skills`: `Agent.from_dict` has no `skills=` argument. `app/_agent_load.py`, installed by `app/_startup.py`, wraps `agno.agent._storage.from_dict` and attaches the platform skills named in the config's `dependencies.skills` marker. Team members load through the same function. Details: [skills.md](skills.md#how-skills-reach-a-running-agent).

Stored toolkits (external MCP servers) are not registry entries either. The same wrapper reads the config's `dependencies.toolkits` marker and appends an agno `MCPTools` for each stored toolkit, the provider's `query_web` tool for `web`, and a fresh `SlackTools` narrowed by the marker for `slack`. Details: [toolkits.md](toolkits.md#at-run-time).

An `ixora/v3` agent's sources of any type other than `ibmi` are not registry entries either. The wrapper reads the config's `dependencies.toolbox` and appends one `ToolboxMCPTools`, served by the agent's own MCP Toolbox child process ([toolbox/README.md](../toolbox/README.md)).

Before agno builds a stored agent, the wrapper drops the config keys no stored component carries: `filesystem`, `offload_tool_results` and `save_response_to_file` (`runtime.agents.REFUSED_CONFIG_KEYS`), and an inline `learning` config (anything but a bool or `{"name": "<machine>"}`), whose stores agno would import by the `schema` path they name. A second wrapper, of `agno.team._storage.from_dict`, drops them from stored teams. A manifest agent turns offloading on through its compiled `dependencies.offload` instead: after agno builds it, the wrapper sets its `offload_tool_results` to a `filesystems.offload.ManifestResultStore` ([agent-builder.md](agent-builder.md#result-offloading)). `resolve_db_from_config` is rebound in agno's agent, team and workflow loaders, so every stored component runs on the OS database whatever its `db` names. See [agent-builder.md](agent-builder.md#ownership-versions-and-wiring).

## YAML tools are not in the registry

The curated IBM i tools in `tools/*.yaml` are data the `ibmi` toolkit reads, not registry entries. After editing one:

1. Run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`. CI does not check it, so commit the regenerated file.
2. Restart the API: `docker compose restart agentos-api`. The YAML is parsed once per process.

The file format is described in [agent-builder.md](agent-builder.md#sql-tool-yaml) and the toolkit [README](../agents/tools/ibmi/README.md).
