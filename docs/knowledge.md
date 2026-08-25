# Knowledge Bases

Ixora has two distinct knowledge systems that serve different purposes. This document covers the **curated knowledge bases** — static, file-based domain knowledge that agents use for context — plus the **User Documents** base, a general-purpose destination for user uploads. For the dynamic learning system where agents accumulate insights over time, see [`docs/learning.md`](learning.md).

Ixora ships **three knowledge bases**:

| Display name | Registry key | Vector table | Source |
|---|---|---|---|
| IBM i Learned Knowledge | `ibmi-knowledge` | `ibmi_learned_knowledge` | Agent self-learning store (see [`docs/learning.md`](learning.md)) |
| IBM i Security Knowledge | `security-knowledge` | `security_knowledge` | Curated security RAG (this doc) |
| User Documents | `user-knowledge` | `user_knowledge` | User-uploaded documents (ships empty) |

## Overview

```
Curated Knowledge (this doc)           Dynamic Learning (docs/learning.md)
├── Security Knowledge Base            ├── Shared ibmi_knowledge (PgVector)
│   ├── attack_vectors/ (12 JSON)      │   └── Agent-written learnings
│   ├── rules/ (3 JSON)                └── Agent Learning Machines
│   └── services/ (3 JSON)                └── Domain-namespaced stores
├── User Documents (ships empty)
│   └── populated by uploads
└── (extensible to other domains)
```

| Aspect | Curated Knowledge | Dynamic Learning |
|--------|-------------------|------------------|
| **Source** | JSON files checked into the repo | Agents write during conversations |
| **Loading** | Manual CLI command (see below) | Automatic via agent tools |
| **Content** | Attack vectors, compliance rules, SQL service metadata | Investigation insights, environment-specific findings |
| **Tables** | `security_knowledge` + `security_knowledge_contents` | `ibmi_learned_knowledge` + `ibmi_learned_knowledge_contents` |
| **Search** | Agent-called `search_knowledge_base` tool (registered by `search_knowledge=True`) | Searched via `search_learnings` / `search_all_learnings` tools |

## Security Knowledge Base

**Instance:** `knowledge/security/knowledge_base.py` → `security_knowledge`

The security knowledge base provides agents with curated IBM i security domain knowledge — attack vector definitions, severity rules, compliance mappings, and SQL service metadata. It is backed by PgVector with hybrid search (semantic + keyword).

### Directory Structure

```
knowledge/security/
├── knowledge_base.py       # security_knowledge instance
├── scripts/                # CLI loader
├── knowledge/              # Source files (loaded into DB)
│   ├── attack_vectors/     # 12 JSON — one per attack vector
│   ├── rules/              # Severity criteria, compliance mappings, IBM i concepts
│   └── services/           # QSYS2/SYSTOOLS SQL service metadata
├── context/                # Prompt injection (not loaded into DB)
└── tools/                  # introspect_security, save_finding
```

### How It Works

The knowledge base serves agents through **two channels**:

1. **Vector search** — `search_knowledge=True` registers a `search_knowledge_base` tool on the agent (agentic RAG): the model calls it during a run to retrieve relevant entries. Nothing is injected automatically before a response, and the curated content only exists in the DB after the loader script below has run — the security agent still works without it, since its severity criteria are inlined in its skills and instruction file.

2. **Prompt injection** — `security_model.py` and `security_rules.py` convert the same JSON files into structured prompt strings (`SECURITY_MODEL_STR`, `SECURITY_RULES_CONTEXT`). Today only the (undeployed) security-assessment workflow consumes `SECURITY_MODEL_STR`; the interactive security agent's instructions include neither string.

Both channels use the same source JSON files but serve different purposes: vector search provides relevant retrieval for specific questions, while prompt injection hands a workflow a complete domain model without a DB query.

### Agents Using This Knowledge Base

Configured in the agent modules:

| Agent/Team | Usage |
|------------|-------|
| `security_assistant` | `knowledge=security_knowledge, search_knowledge=True` |
| `ibmi_team` (triage) | Receives via component registry |
| `multi-system-security` | Security-focused team variant |

## User Documents Base

**Instance:** `knowledge/user/knowledge_base.py` → `user_knowledge`

A general-purpose destination for arbitrary documents a user uploads to an agent. Unlike the security base (curated JSON) or the learned-knowledge base (agent-written), it **ships empty** — there is no seed script, and the `user_knowledge` + `user_knowledge_contents` tables are created on the first upload. It is backed by PgVector via the same `create_knowledge()` factory.

The **IBM i Knowledge Agent searches it by default** (`knowledge=user_knowledge, search_knowledge=True`) — upload a document, then ask the Knowledge Agent. To make any other agent search it, attach it by display name when creating or updating the agent (see [`docs/agents.md`](agents.md)); the CLI flag is `--knowledge "User Documents"` and the manifest key is `knowledge: "User Documents"`.

### Discovering and uploading

```bash
# List available knowledge bases (id, name, db, table) — reads the AgentOS /config endpoint
ixora knowledge bases               # add -o json for machine output

# Upload a file to a base by its knowledge_id (the UUID shown by `ixora knowledge bases`).
# On a multi-KB system --knowledge-id (or --db-id) is REQUIRED.
ixora knowledge upload --name "Onboarding Guide" --knowledge-id <id> ./onboarding.pdf
```

## Loading Knowledge

Knowledge files are **not auto-loaded** on application startup. The app creates empty PgVector tables on first access, but you must explicitly load the JSON content.

> **Upgrading from an agno 2.x volume:** PgVector only declares agno 3.0's `user_id` column on a table it creates from scratch, and a search carrying a user id against a table without it raises `ValueError` instead of returning unscoped results — which is every knowledge search on an `AUTH_ENABLED=true` stack, and any `ixora agents run --user-id ...` with auth off. `db/migrate.py:migrate_databases()` adds the column and its index at boot (see [architecture.md](architecture.md#boot-migration)); existing rows keep `user_id IS NULL`, the shared bucket every scoped search matches. Reloading knowledge is *not* the fix — `--recreate` only rebuilds `security_knowledge`.

### Local Development

```bash
# Prerequisites: PostgreSQL must be running
docker compose up -d agentos-db

# Upsert — adds new content, updates existing (safe to re-run)
uv run python -m knowledge.security.scripts.load_knowledge

# Recreate — drops tables and reloads everything from scratch
uv run python -m knowledge.security.scripts.load_knowledge --recreate
```

### Docker Compose

```bash
# Prerequisites: services must be running
docker compose up -d

# Run inside the API container (has code + DB access)
docker compose exec agentos-api python -m knowledge.security.scripts.load_knowledge --recreate
```

### Railway

Railway services don't have persistent local storage, so knowledge must be loaded via `railway run` (executes a command in the service's environment) or by shelling into the service.

```bash
# Option 1: railway run (recommended)
# Runs the command with the service's env vars (DB_HOST, etc.)
railway run -s ixora python -m knowledge.security.scripts.load_knowledge --recreate

# Option 2: railway shell (interactive)
railway shell -s ixora
python -m knowledge.security.scripts.load_knowledge --recreate
exit
```

**Notes:**
- The `ixora` service name matches your Railway API service. Use `railway service list` to verify.
- `railway run` inherits the service's environment variables, so `DB_HOST`, `DB_PORT`, etc. are already set.
- Knowledge persists in the Railway PostgreSQL instance — you only need to reload after changing the JSON source files or redeploying the database.
- If you redeploy the database (`railway service restart` on the DB), you must reload knowledge.

### When to Reload

Reload knowledge after:
- Adding or modifying files in `knowledge/security/knowledge/`
- Changing the embedder model (rare — would change vector dimensions)
- Recreating or migrating the PostgreSQL database
- First deployment to a new environment

You do **not** need to reload after:
- Restarting the API service (knowledge is in the DB, not in memory)
- Changing agent instructions (those use prompt injection, not the DB)
- Agent-saved findings (those write to the DB automatically via `save_finding`)

## How the Loader Works

**File:** `knowledge/loader.py` → `load_knowledge_dir()`

```
load_knowledge_dir(knowledge, knowledge_dir, recreate=False, prefix="")
    │
    ├── If recreate: drop + create vector DB tables
    │
    └── For each subdirectory in knowledge_dir:
        └── knowledge.insert(name="security-{subdir}", path=subdir)
            │
            ├── Reads all files in the subdirectory
            ├── Generates embeddings via text-embedding-3-small
            └── Upserts into PgVector (security_knowledge table)
```

Batch names follow the pattern `{prefix}{subdir_name}`:
- `security-attack_vectors` — 12 attack vector definitions
- `security-rules` — severity, compliance, IBM i security concepts
- `security-services` — QSYS2/SYSTOOLS service metadata

## Adding a New Knowledge Domain

The loader is generic. To add knowledge for a new domain:

1. Create a directory structure:
   ```
   knowledge/{domain}/
   ├── knowledge_base.py    # create_knowledge(name=..., table_name=...)
   ├── paths.py             # KNOWLEDGE_DIR constant
   ├── scripts/
   │   └── load_knowledge.py  # CLI wrapper (copy from security)
   └── knowledge/
       └── {category}/      # Subdirectories of JSON/text files
   ```

2. Register in the component registry under `app/packs/catalog/` — add a `knowledge(...)` entry, copying the shape of an existing one.

3. Wire into agents: `Agent(..., knowledge=my_knowledge, search_knowledge=True)`.

4. Load: `uv run python -m knowledge.{domain}.scripts.load_knowledge --recreate`.

## Related Documentation

- [`docs/learning.md`](learning.md) — Dynamic learning system (agent-written knowledge)
- [`docs/architecture.md`](architecture.md) — System architecture, storage, model config
- [`docs/agents.md`](agents.md) — Agent pattern and how agents use knowledge
- [`auth/README.md`](../auth/README.md) — Authentication (relevant for Railway deployments)
