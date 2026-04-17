# learning

IBM i learning infrastructure. Thin wrapper over Agno 2.5's `LearningMachine`
with one shared configuration used by every agent and team.

## What it captures

| Axis | Agno store | Scope |
|---|---|---|
| User preferences | `UserProfile` + `UserMemory` | per-user (automatic) |
| System facts | `EntityMemory` | namespace `"ibmi"` |
| Domain insights | `LearnedKnowledge` | namespace `"ibmi"` |
| Session continuity | `SessionContext` | per-session (automatic) |
| Audit trail | `DecisionLog` | per-agent (automatic) |

All stores run in `LearningMode.ALWAYS` — Agno extracts on every turn.

## Usage

```python
from learning import get_learning

agent = Agent(..., learning=get_learning())
```

That's it. No domain parameter, no namespace to pick. Every agent gets the
same shared machine, so cross-domain recall (security ↔ health ↔ perf) is
automatic.

## Extension points

Four scale vectors, each with one extension point:

| When you want to... | Edit | Agent code changes? |
|---|---|---|
| Add a custom schema (e.g. `IBMiUserProfile`) | `schemas/*.py` + one field on `DEFAULT_CONFIG` | No |
| Change namespace strategy | `factory.py::resolve_namespace()` | No |
| Adjust per-store mode / instructions | Fields on `DEFAULT_CONFIG` | No |
| Specialize one agent | `get_learning(config=custom)` | Only that agent |

## CLI

```bash
uv run learning --help         # top-level
uv run learning stats          # counts per namespace + type
uv run learning knowledge      # list learned knowledge
uv run learning knowledge -s "slow query"  # semantic search
uv run learning structured     # list entity_memory, decision_log, etc.
uv run learning structured -t entity_memory
uv run learning export -o dump.json
uv run learning delete --all-knowledge -y
```

Remote DB: `uv run learning --db-url "postgres://..." stats` or
`DATABASE_URL=... uv run learning stats`.

## Storage

| Table | Purpose |
|---|---|
| `ibmi_learned_knowledge` + `_contents` | PgVector embeddings for `LearnedKnowledge` |
| `ai.learnings` | Structured learnings (user_profile, user_memory, session_context, entity_memory, decision_log) |

Tables are auto-created by Agno on first use.
