# Agno Registry

The registry populates AgentOS Studio's `/registry` endpoint with models and database connections, and supplies the live tools that **DB-backed components rehydrate onto** when AgentOS loads them out of the database.

## How It Works

```
agents/tools/ibmi   ──► IBMiToolkit(name="ibmi")   ─┐
agents/config.py    ──► create_model_entries()      ┤
db/ (package)       ──► create_db_entries()         ┼──► Registry ──► AgentOS
knowledge/, learning/ ► create_knowledge_entries()  ┤
                        create_vector_db_entries()  ┤   (each knowledge base's own vector_db)
learning/factory.py ──► get_learning()  (named "ixora") ┘
```

`app/factory.py` calls `create_registry()` at startup and passes the result to `AgentOS(registry=...)`.

## Modules

### `registry/__init__.py`

- **`create_registry()`** — Assembly point. Returns a plain Agno `Registry` holding the shared Mapepire-backed `IBMiToolkit` (named `ibmi`, registered unconditionally — `IXORA_ENABLE_BUILDER` only controls whether the builder agent is loaded), Slack tools (when `SLACK_TOKEN` is set), the model / db / vector-db / knowledge entries from the sub-factories, and the shared learning machine (`learning=[get_learning()]`) so a stored `learning: {"name": "ixora"}` reference resolves to the live `IxoraLearningMachine` — see [learning.md](learning.md).

### `registry/models.py`

- **`create_model_entries()`** — Returns `Model` instances for `DEFAULT_MODEL_ID`, `DEFAULT_TEAM_MODEL_ID`, and the `IXORA_MODELS` catalog entries (deduplicated; malformed catalog entries are logged and skipped).

### `registry/databases.py`

- **`create_db_entries()`** — Returns the shared PostgreSQL storage instance.
- **`create_vector_db_entries()`** — Returns each knowledge base's own `PgVector` instance, not a rebuilt copy: the registry dedupes vector dbs by `id`, and `PgVector` derives its id from `(db_url, table)`, so a copy would collide with the live one every time AgentOS walks a component's knowledge.

## Tool Rehydration

When an agent is saved to the database its tools are serialized as dictionaries. When AgentOS loads it back, Agno's `Registry.rehydrate_functions()` must reattach a real entrypoint to each one.

Agno 3.0 resolves each stored dict **by `(toolkit, name)`** against the registry's live toolkits:

1. `Function.from_dict()` restores what the config owns — description, parameter schema, `requires_confirmation`.
2. The `toolkit` key written at serialization time selects the owning toolkit; the flat function name is only a fallback, and a strict load (what AgentOS uses for DB components) refuses that fallback.
3. The matched registry `Function` supplies the entrypoint plus every `RUNTIME_ONLY_FIELDS` value — `pre_hook`, `tool_hooks`, `skip_entrypoint_processing`, and friends — so registry-side behavior applies on the next load without a config-level mirror.

Two consequences the builder depends on:

- **Stored tools must be full serialized `Function` dicts.** A bare `{name, description}` reference cannot be resolved from any registry, and a strict load raises `ComponentRehydrationError` (surfacing as a 422 on run/delete). `agents/tools/ibmi_studio_shared.py` builds `_IBMI_TOOLS` by serializing the live toolkit for exactly this reason.
- **One toolkit identity.** Static agents and DB-rehydrated builder agents share the single toolkit name **`ibmi`** (`IBMI_TOOLKIT_NAME` in `agents/tools/ibmi_studio_shared.py`). There is only one execution backend now (in-process Mapepire), so the old split between an `ibmi` MCP toolkit and an `ibmi-cli` builder toolkit is gone.

> **Upgrading:** builder agents created before agno 3.0 stored name-only tool dicts and will 422 on load, and agents saved under the old `ibmi-cli` toolkit name no longer resolve. Re-save them (`ixora agents apply`) to rewrite the config with serialized tools under `ibmi`.

### Skills on load

agno 3.0 restores `tools`, `knowledge`, `learning` and `db` references through the registry but never `skills` — `Agent.from_dict` has no `skills=` at all, so a DB-backed agent would always rehydrate with `skills=None`. Ixora closes that gap outside the registry: `app/_skills_attach.py` (installed from `app/_startup.py`) wraps `agno.agent._storage.from_dict`, reads the `dependencies.skills: [{id, name, version}]` marker the manifest compiler writes, and sets `agent.skills` to a cached `PlatformSkills` built from the `ixora_skills` store (`skills/loader.py`). `dependencies` round-trips verbatim and is a protected config key, which is why the marker lives there. Team members load through the same function, so one patch covers both. Details and the run-time behavior are in [`skills.md`](skills.md).

## Adding YAML Tools

YAML tool metadata lives in `tools/toolsets.json` and is read directly by `agents/utils/tools.py` (toolset scoping, `list_tools`/`describe_tool`) — not through the registry. The YAML stays in the `ibmi-mcp-server` format; the API executes it in-process.

1. Edit YAML tool definitions in `tools/*.yaml`
2. Run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`
3. Agents pick up the new tools on next startup
