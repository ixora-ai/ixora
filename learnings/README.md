# learnings

CLI utility to inspect, search, export, and delete agent learnings stored by Agno LearningMachines.

Operates directly against PostgreSQL — no running API server required.

## Usage

```bash
uv run learnings <command> [options]
```

## Commands

### stats

Show summary counts by namespace and learning type.

```bash
uv run learnings stats
```

### knowledge (alias: k)

List or search learned knowledge entries stored in PgVector.

```bash
uv run learnings k                             # List all
uv run learnings k -n perf                     # Filter by namespace
uv run learnings k -s "slow SQL queries" -l 5  # Semantic search (requires OPENAI_API_KEY)
uv run learnings k -v                          # Full content view
```

| Flag | Description |
|------|-------------|
| `-n, --namespace` | Filter by domain namespace (perf, sql, security, ptf, jobs, health, ...) |
| `-s, --search` | Semantic search query (uses embeddings) |
| `-l, --limit` | Max results (default: 20) |
| `-v, --verbose` | Show full content instead of truncated preview |

### structured (alias: s)

List structured learnings (entity memory, decision log, session context, user memory).

```bash
uv run learnings s                             # List all
uv run learnings s -t entity_memory            # Filter by type
uv run learnings s -n global -v                # Verbose with namespace filter
```

| Flag | Description |
|------|-------------|
| `-t, --type` | Filter by learning type (entity_memory, decision_log, session_context, user_memory, ibmi_system_profile) |
| `-n, --namespace` | Filter by namespace |
| `-l, --limit` | Max results (default: 20) |
| `-v, --verbose` | Show full content JSON |

### profile (alias: p)

Display the IBM i system profile captured by the team leader.

```bash
uv run learnings p
```

### export

Export all learnings to JSON (pipeable to stdout or file).

```bash
uv run learnings export                        # JSON to stdout
uv run learnings export -o backup.json         # JSON to file
uv run learnings export -t knowledge           # Export only knowledge
```

| Flag | Description |
|------|-------------|
| `-o, --output` | Output file path (default: stdout) |
| `-t, --type` | Export scope: knowledge, structured, or all (default: all) |

### delete

Delete learnings by ID, namespace, or type. Prompts for confirmation unless `-y` is passed.

```bash
uv run learnings delete --knowledge-id abc123  # Single knowledge entry
uv run learnings delete --id some-uuid         # Single structured learning
uv run learnings delete --namespace perf       # All knowledge in a namespace
uv run learnings delete --all-knowledge -y     # Nuke all (skip confirmation)
```

| Flag | Description |
|------|-------------|
| `--id` | Delete structured learning by learning_id |
| `--knowledge-id` | Delete knowledge entry by PgVector row ID |
| `--namespace` | Delete all knowledge in a namespace |
| `--all-knowledge` | Delete all learned knowledge entries |
| `-y, --yes` | Skip confirmation prompt |

## Data Stores

The utility reads from two Agno data stores:

| Store | Tables | What it holds |
|-------|--------|---------------|
| **Learned Knowledge** (PgVector) | `ai.ibmi_learned_knowledge`, `ai.ibmi_learned_contents` | Domain insights saved by agents (semantic-searchable) |
| **Structured Learnings** (PostgresDb) | `ai.learnings` | Entity memory, decision logs, session context, user memory, system profile |

## Namespaces

Each agent writes learnings to its own domain namespace:

| Namespace | Agent(s) |
|-----------|----------|
| `perf` | Performance Monitor |
| `sql` | Text-to-SQL |
| `security` | Security Assessment, Remediation, Library List |
| `ptf` | PTF Management |
| `jobs` | Job Management |
| `health` | System Health |
| `sysadmin` | SQL Services Explorer |
| `nav` | IFS, Objects, Message Queue, Journal |
| `global` | IBM i Team (cross-domain) |

## Prerequisites

- PostgreSQL (`agentos-db`) must be running
- `.env` must contain a valid `DATABASE_URL`
- `OPENAI_API_KEY` required only for `--search` (semantic search uses embeddings)
