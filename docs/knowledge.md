# Knowledge Bases

Ixora has two distinct knowledge systems that serve different purposes. This document covers the **curated knowledge bases** — static, file-based domain knowledge that agents use for context. For the dynamic learning system where agents accumulate insights over time, see [`docs/learning.md`](learning.md).

## Overview

```
Curated Knowledge (this doc)           Dynamic Learning (docs/learning.md)
├── Security Knowledge Base            ├── Shared ibmi_knowledge (PgVector)
│   ├── attack_vectors/ (12 JSON)      │   └── Agent-written learnings
│   ├── rules/ (3 JSON)               └── Agent Learning Machines
│   └── services/ (3 JSON)                └── Domain-namespaced stores
└── (extensible to other domains)
```

| Aspect | Curated Knowledge | Dynamic Learning |
|--------|-------------------|------------------|
| **Source** | JSON files checked into the repo | Agents write during conversations |
| **Loading** | Manual CLI command (see below) | Automatic via agent tools |
| **Content** | Attack vectors, compliance rules, SQL service metadata | Investigation insights, environment-specific findings |
| **Tables** | `security_knowledge` + `security_knowledge_contents` | `ibmi_learned_knowledge` + `ibmi_learned_contents` |
| **Search** | Auto-searched before agent responses (`search_knowledge=True`) | Searched via `search_learnings` / `search_all_learnings` tools |

## Security Knowledge Base

**Instance:** `knowledge/security/knowledge_base.py` → `security_knowledge`

The security knowledge base provides agents with curated IBM i security domain knowledge — attack vector definitions, severity rules, compliance mappings, and SQL service metadata. It is backed by PgVector with hybrid search (semantic + keyword).

### Directory Structure

```
knowledge/security/
├── knowledge_base.py              # security_knowledge instance
├── paths.py                       # Path constants
├── scripts/
│   └── load_knowledge.py          # CLI loader
├── knowledge/                     # Source files (loaded into DB)
│   ├── attack_vectors/            # 12 JSON files — one per attack vector
│   │   ├── adopted_authority.json
│   │   ├── command_authority.json
│   │   ├── impersonation.json
│   │   ├── library_list_attack.json
│   │   ├── limited_capabilities.json
│   │   ├── public_delete.json
│   │   ├── public_read.json
│   │   ├── public_update.json
│   │   ├── public_write.json
│   │   ├── rename_attack.json
│   │   ├── sql_injection.json
│   │   └── trigger_attack.json
│   ├── rules/                     # Severity criteria, compliance, IBM i concepts
│   │   ├── compliance.json
│   │   ├── ibmi_security.json
│   │   └── severity.json
│   └── services/                  # QSYS2/SYSTOOLS SQL service metadata
│       ├── audit_journal.json
│       ├── security_services.json
│       └── supporting_services.json
├── context/                       # Prompt injection (not loaded into DB)
│   ├── security_model.py          # SECURITY_MODEL_STR — attack vectors as prompt text
│   └── security_rules.py          # SECURITY_RULES_CONTEXT — rules as prompt text
└── tools/
    ├── introspect_security.py     # SQL recipe tool
    └── save_finding.py            # Persist findings to knowledge base
```

### How It Works

The knowledge base serves agents through **two channels**:

1. **Vector search** — When `search_knowledge=True`, Agno automatically searches the PgVector knowledge base before each agent response and injects relevant results into context.

2. **Prompt injection** — `security_model.py` and `security_rules.py` convert the same JSON files into structured prompt strings (`SECURITY_MODEL_STR`, `SECURITY_RULES_CONTEXT`) that are always available in agent instructions, without requiring a DB query.

Both channels use the same source JSON files but serve different purposes: vector search provides relevant retrieval for specific questions, while prompt injection gives agents a complete domain model at all times.

### Agents Using This Knowledge Base

Configured in `app/deployment.py`:

| Agent/Team | Usage |
|------------|-------|
| `security_assistant` | `knowledge=security_knowledge, search_knowledge=True` |
| `ibmi_team` (triage) | Receives via component registry |
| `multi-system-security` | Security-focused team variant |

## Loading Knowledge

Knowledge files are **not auto-loaded** on application startup. The app creates empty PgVector tables on first access, but you must explicitly load the JSON content.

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

2. Register in `app/deployment.py` under `KNOWLEDGE`.

3. Wire into agents: `Agent(..., knowledge=my_knowledge, search_knowledge=True)`.

4. Load: `uv run python -m knowledge.{domain}.scripts.load_knowledge --recreate`.

## Related Documentation

- [`docs/learning.md`](learning.md) — Dynamic learning system (agent-written knowledge)
- [`docs/architecture.md`](architecture.md) — System architecture, storage, model config
- [`docs/agents.md`](agents.md) — Agent pattern and how agents use knowledge
- [`auth/README.md`](../auth/README.md) — Authentication (relevant for Railway deployments)
