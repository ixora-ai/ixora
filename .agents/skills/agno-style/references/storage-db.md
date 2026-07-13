# Storage & DB — Agno Patterns

## Public surface

`db/__init__.py` exports two symbols directly:
- **`BaseDb`** — abstract base all providers implement
- **`SessionType`** — enum (`agent`, `team`, `workflow`)

Provider classes (PostgresDb, MongoDb, DynamoDb, etc.) are loaded **lazily via `__getattr__`** — this avoids forcing dependency installation for users who don't need every backend:

```python
def __getattr__(name: str):
    """Lazy import for database implementations to avoid forcing all dependencies."""
    if name == "DynamoDb":
        from agno.db.dynamo import DynamoDb
        return DynamoDb
    elif name == "MongoDb":
        from agno.db.mongo import MongoDb
        return MongoDb
    elif name == "PostgresDb":
        from agno.db.postgres import PostgresDb
        return PostgresDb
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
```

## Dominant shapes

**`BaseDb`** (`db/base.py`) defines:
- 17 configurable table-name parameters with `agno_*` defaults (sessions, memories, evals, knowledge, traces, spans, schema versions, components, learnings, schedules, approvals)
- Default schema version `"2.0.0"`
- Abstract methods: `table_exists()`, `get_latest_schema_version()`, `upsert_schema_version()`, plus domain ops `upsert_session()`, `upsert_user_memory()`, `upsert_knowledge()`, `get_eval_runs()`

Provider subclasses live in separate directories (`db/postgres/`, `db/mongo/`, `db/dynamo/`, etc.). An async variant `AsyncPostgresDb` exists in `db/async_postgres/` but is not exported at module level.

**Schemas** in `db/schemas/`:
- `UserMemory` — `@dataclass`: `memory`, `memory_id`, `topics`, `user_id`, `input`, timestamps, `agent_id`, `team_id`, `feedback`
- `CulturalKnowledge` — `@dataclass`: `id`, `name`, `content`, `categories`, `notes`, `summary`, `metadata`, …
- `KnowledgeRow` — Pydantic: `id`, `name`, `description`, `metadata`, `type`, `size`, `linked_to`, `access_count`, `status`, …
- `EvalRunRecord` — Pydantic: `agent_id`, `team_id`, `workflow_id`, `model_id`, `model_provider`, `run_id`, `eval_type` (ACCURACY/AGENT_AS_JUDGE/PERFORMANCE/RELIABILITY), `eval_data`, `eval_input`

## Naming conventions

- Provider classes: `<Provider>Db` — `PostgresDb`, `MongoDb`, `SqliteDb` (not `PostgresDB`)
- Schema classes: domain nouns — `UserMemory`, `CulturalKnowledge`, `KnowledgeRow`, `EvalRunRecord`
- BaseDb methods: `upsert_*()`, `get_*()`, `delete_*()`, `clear_*()`, `rename_*()` — e.g., `upsert_session(session: Session)`, `get_user_memories(user_id, agent_id, team_id, topics, ...)`, `delete_eval_run(run_id)`

## Golden code excerpts

### 1. `BaseDb` ABC definition

`/libs/agno/agno/db/base.py:30–73`

```python
class BaseDb(ABC):
    """Base abstract class for all our Database implementations."""

    default_schema_version = "2.0.0"

    def __init__(
        self,
        session_table: Optional[str] = None,
        culture_table: Optional[str] = None,
        memory_table: Optional[str] = None,
        metrics_table: Optional[str] = None,
        eval_table: Optional[str] = None,
        knowledge_table: Optional[str] = None,
        traces_table: Optional[str] = None,
        spans_table: Optional[str] = None,
        versions_table: Optional[str] = None,
        components_table: Optional[str] = None,
        component_configs_table: Optional[str] = None,
        component_links_table: Optional[str] = None,
        learnings_table: Optional[str] = None,
        schedules_table: Optional[str] = None,
        schedule_runs_table: Optional[str] = None,
        approvals_table: Optional[str] = None,
        id: Optional[str] = None,
    ):
        self.id = id or str(uuid4())
        self.session_table_name = session_table or "agno_sessions"
        self.culture_table_name = culture_table or "agno_culture"
        # ... 14 more table assignments with "agno_*" defaults
```

One ABC, 17 configurable table names, sensible defaults, all on the base.

### 2. Lazy `__getattr__` for optional providers

`/libs/agno/agno/db/__init__.py`

```python
def __getattr__(name: str):
    """Lazy import for database implementations to avoid forcing all dependencies."""
    if name == "PostgresDb":
        from agno.db.postgres import PostgresDb
        return PostgresDb
    elif name == "MongoDb":
        from agno.db.mongo import MongoDb
        return MongoDb
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
```

Users pay the cost of `pymongo`, `psycopg`, `boto3` only when they import those providers. Without this, every `import agno` would pull in every driver.

### 3. Schema class as dataclass with normalization

`/libs/agno/agno/db/schemas/memory.py`

```python
@dataclass
class UserMemory:
    """Model for User Memories"""

    memory: str
    memory_id: Optional[str] = None
    topics: Optional[List[str]] = None
    user_id: Optional[str] = None
    input: Optional[str] = None
    created_at: Optional[int] = None  # epoch seconds
    updated_at: Optional[int] = None
    feedback: Optional[str] = None
    agent_id: Optional[str] = None
    team_id: Optional[str] = None

    def __post_init__(self) -> None:
        self.created_at = now_epoch_s() if self.created_at is None else to_epoch_s(self.created_at)
        if self.updated_at is not None:
            self.updated_at = to_epoch_s(self.updated_at)

    def to_dict(self) -> Dict[str, Any]:
        # ... ISO datetime conversion
```

Boundary type: dataclass with auto-timestamp normalization and explicit `to_dict()` serialization.

## What Ixora can borrow

**Specific reference points in Ixora:**
- `agents/base.py:87` — `agent_db = get_postgres_db()` module-level singleton, passed as `db=agent_db` throughout. ✓ Correct pattern; keep it.
- `learning/cli.py:41–71` — `_db()`, `_vector_db()`, `_knowledge()` recreate fresh instances per CLI call. Intentional for `--db-url` override but the helpers belong in a shared `learning/_storage.py`.
- `auth/connections.py:17–68` — raw SQLAlchemy Engine + `text()` queries. Boundary records would be cleaner as dataclasses with `to_dict()`/`from_dict()` instead of bare row dicts.

**Patterns to adopt:**
- **Dataclass schemas with `__post_init__` normalization**: anywhere Ixora reads/writes a typed record (auth keys, IBM i connections, learning entries), define a dataclass with timestamp normalization and a `to_dict()` method. Cuts boilerplate at every call site.
- **Module-level singleton DB instance**: `agents/base.py:agent_db` is the right pattern. Avoid creating Postgres engines inside hot paths.

## What NOT to borrow

- **Lazy `__getattr__` for DB providers**: Ixora uses Postgres + SQLite. Adding a provider registry would be infrastructure debt without payoff.
- **The full 17-table `BaseDb` contract**: Agno's table set is justified by its agent/memory/eval/knowledge/tracing lifecycle. Ixora's domain (IBM i connection storage, auth keys, learning) is narrower — wrapping it in `BaseDb` would over-engineer.
- **Async DB layer**: Ixora is fully sync. Don't introduce an `AsyncBaseDb` mirror unless there's a real perf need.
