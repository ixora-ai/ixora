# Cookbook agents

Example IBM i specialist agents that ship with the project but are **not**
registered as defaults. Use them as templates when crafting your own agents
via the IBM i Agent Builder, or rehydrate them into the active registry.

## Why they aren't registered

Ixora ships a small, opinionated set of 5 reference agents:

| Agent | Pattern |
|---|---|
| `ibmi-agent` | Generalist: tool composition (SQL + PASE/CL + web + docs via providers) |
| `ibmi-security-agent` | Knowledge-grounded domain specialist |
| `ibmi-sysadmin-agent` | Combined ops agent — jobs, performance, PTFs, CVEs (consolidates `system_health`, `work_management`, `system_config` cookbook examples) |
| `ibmi-knowledge-agent` | RAG retrieval agent (also used as sub-agent behind a ContextProvider) |
| `ibmi-agent-builder` | Meta-agent for scaffolding new agents and SQL YAML tools |

The cookbook agents previously shipped as defaults were narrow IBM i
sub-domain specialists. Their surface area is now covered by the
generalist **IBM i Agent**, the consolidated **Sys Admin Agent**, and
targeted YAML tools authored via the **Agent Builder**.

## Inventory

| File | Domain |
|---|---|
| `db_explorer.py` | Schema and data investigation |
| `db_performance.py` | Query optimization, indexes, MTI |
| `system_health.py` | CPU, memory, ASP, top jobs |
| `work_management.py` | Jobs, queues, locks, spool, CL/PASE |
| `system_config.py` | PTFs, hardware, licensing |
| `sql_service_guide.py` | IBM-provided SQL Service discovery |
| `text2sql.py` | Natural language → Db2 for i SQL |

## Rehydrating an agent

To bring any cookbook agent back as a default:

1. Move the module up one directory: `mv agents/cookbook/<name>.py agents/`
2. Re-register it in `app/registry.py`:

   ```python
   _AGENT_MODULES: list[tuple[str, str, tuple[ComponentRef, ...]]] = [
       ...
       ("agents.<name>", "<name>_agent", ()),
   ]
   ```

3. Add to `_DEFAULT_AGENT_MODULE_ORDER`.
4. Regenerate the manifest: `uv run python -m app.registry`.
5. Add to `teams/ibmi_team.py` members if the team should route to it.

## Using as Agent Builder examples

Each module demonstrates a recipe for an IBM i specialist:

- **`db_explorer.py`** → composing `database_*` toolsets + skills loader
- **`db_performance.py`** → composing performance toolsets + learning schema
- **`system_health.py`** → curated performance views + severity-rated outputs
- **`work_management.py`** → jobs/queues/locks + CL/PASE confirmation tools
- **`system_config.py`** → hardware/PTF/licensing read-only surface
- **`sql_service_guide.py`** → SQL Service catalog discovery + filter tools
- **`text2sql.py`** → NL → SQL with validate-before-execute discipline

Point the Agent Builder at these when asking it to scaffold something
in the same shape.
