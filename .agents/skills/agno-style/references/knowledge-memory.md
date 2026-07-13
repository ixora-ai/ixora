# Knowledge, Memory, VectorDB — Agno Patterns

## Public surface

**Knowledge** (`/libs/agno/agno/knowledge/__init__.py`):
- `Knowledge` — main dataclass composing readers + embedders + vector DB
- `KnowledgeProtocol` — runtime-checkable Protocol for swappable implementations
- `FileSystemKnowledge` — filesystem-backed knowledge

**Memory** (`/libs/agno/agno/memory/__init__.py`):
- `MemoryManager` — dataclass managing storage, optimization, LLM extraction
- `MemoryOptimizationStrategy` + `MemoryOptimizationStrategyFactory` — pluggable strategy
- `SummarizeStrategy` — built-in summarization for context compression
- `UserMemory` — schema for stored memory tuples

**VectorDB** (`/libs/agno/agno/vectordb/__init__.py`):
- `VectorDb` — ABC base
- No concrete providers in `__init__`; users import directly: `from agno.vectordb.pgvector import PgVector`

## Dominant shapes

**Knowledge** — dataclass composition with `__post_init__` for late binding:

```python
@dataclass
class Knowledge(RemoteKnowledge):
    name: Optional[str] = None
    vector_db: Optional[Any] = None
    contents_db: Optional[Union[BaseDb, AsyncBaseDb]] = None
    max_results: int = 10
    readers: Optional[Dict[str, Reader]] = None
    content_sources: Optional[List[BaseStorageConfig]] = None
    isolate_vector_search: bool = False

    def __post_init__(self):
        # Lazy VectorDb creation, construct readers from ContentType
```

**KnowledgeProtocol** — structural typing, no inheritance required:

```python
@runtime_checkable
class KnowledgeProtocol(Protocol):
    def build_context(self, **kwargs) -> str: ...
    def get_tools(self, **kwargs) -> List[Callable]: ...
    async def aget_tools(self, **kwargs) -> List[Callable]: ...
    def retrieve(self, query: str, **kwargs) -> List[Document]: ...
    async def aretrieve(self, query: str, **kwargs) -> List[Document]: ...
```

Any class with these methods is compatible — no base class required.

**Memory** — dataclass + strategy:

```python
@dataclass
class MemoryManager:
    model: Optional[Model] = None
    system_message: Optional[str] = None
    db: Optional[Union[BaseDb, AsyncBaseDb]] = None
    # strategy resolved at use time

class MemoryOptimizationStrategy(ABC):
    def optimize(self, memories, model) -> List[UserMemory]: ...
    async def aoptimize(self, memories, model) -> List[UserMemory]: ...
```

**VectorDB** — ABC with unified interface across 23+ providers:

```python
class VectorDb(ABC):
    def __init__(self, id, name, description, similarity_threshold): ...
    @abstractmethod
    def create(self) -> None: ...
    @abstractmethod
    async def async_create(self) -> None: ...
    # name_exists, id_exists, search, upsert, delete, ...
```

## Naming conventions

- **Knowledge**: `Content`, `ContentStatus`, `FileData`, `ContentAuth` (dataclasses in `content.py`); `Reader`/`ReaderFactory` in `reader/`; `Embedder` in `embedder/`; `Reranker` in `reranker/`
- **Memory**: `MemoryManager`, `MemorySearchResponse`, `UserMemory`, `MemoryOptimizationStrategy`, `SummarizeStrategy`
- **VectorDB**: provider-suffixed (`PgVector`, `ChromaDb`, `MilvusDb`); imports go through provider subdirectory
- **File layout**: readers/embedders/rerankers in dedicated subdirectories under `knowledge/`; strategies in `memory/strategies/`; vectordb providers as sibling directories

## Golden code excerpts

### 1. Knowledge dataclass with composition

`/libs/agno/agno/knowledge/knowledge.py:40–64`

```python
@dataclass
class Knowledge(RemoteKnowledge):
    """Knowledge class"""
    name: Optional[str] = None
    description: Optional[str] = None
    vector_db: Optional[Any] = None
    contents_db: Optional[Union[BaseDb, AsyncBaseDb]] = None
    max_results: int = 10
    readers: Optional[Dict[str, Reader]] = None
    content_sources: Optional[List[BaseStorageConfig]] = None
    isolate_vector_search: bool = False

    def __post_init__(self):
        from agno.vectordb import VectorDb
        self.vector_db = cast(VectorDb, self.vector_db)
        if self.vector_db and not self.vector_db.exists():
            self.vector_db.create()
        self.construct_readers()
```

Late-binding composition: readers and vector DB injected at init, materialized in `__post_init__`.

### 2. KnowledgeProtocol — structural typing

`/libs/agno/agno/knowledge/protocol.py:18–62`

```python
@runtime_checkable
class KnowledgeProtocol(Protocol):
    """Minimal protocol for knowledge implementations."""
    def build_context(self, **kwargs) -> str: ...
    def get_tools(self, **kwargs) -> List[Callable]: ...
    async def aget_tools(self, **kwargs) -> List[Callable]: ...
    def retrieve(self, query: str, **kwargs) -> List[Document]: ...
```

Duck typing: any class with these methods is compatible — no inheritance required.

### 3. MemoryManager with optional strategy injection

`/libs/agno/agno/memory/manager.py:43–95`

```python
@dataclass
class MemoryManager:
    """Memory Manager"""
    model: Optional[Model] = None
    system_message: Optional[str] = None
    memory_capture_instructions: Optional[str] = None
    additional_instructions: Optional[str] = None
    delete_memories: bool = True
    clear_memories: bool = True
    update_memories: bool = True
    add_memories: bool = True
    db: Optional[Union[BaseDb, AsyncBaseDb]] = None
```

Behavior controlled by dataclass fields; strategy picked at runtime via `MemoryOptimizationStrategyFactory`.

## What Ixora can borrow

**Current Ixora tension points:**
1. `knowledge/factory.py` — single factory for `Knowledge(name, table_name)` with PgVector + Postgres contents_db. ✓ Correct shape.
2. `learning/factory.py` — `LearningConfig` dataclass + `get_learning()` factory. ✓ Mirrors Agno's pattern.
3. `learning/knowledge.py` — singleton `ibmi_knowledge = create_knowledge(...)`. **Smell**: duplicates factory logic.
4. `learning/cli.py:41–71` — `_db()`, `_vector_db()`, `_knowledge()` recreate fresh instances per call. Intentional for `--db-url` override but should be in a shared helper module, not the CLI file.

**Adopt:**
- **Resolve singleton-vs-factory tension**: keep `knowledge/factory.py` as the source of truth; make `learning/knowledge.py:ibmi_knowledge` a one-liner that calls the factory. Don't duplicate construction logic.
- **`KnowledgeProtocol` for swap-in implementations**: if Ixora ever needs a non-PgVector knowledge backend (mock for tests, in-memory for dev), define the Protocol once and let alternate implementations satisfy it without inheritance.
- **CLI helper extraction**: move `_db()`, `_vector_db()`, `_knowledge()` from `learning/cli.py` to a private `learning/_storage.py` module. Keeps `cli.py` focused on command dispatch.

## What NOT to borrow

- **Vectordb provider explosion**: Agno has 23 provider directories; Ixora uses pgvector only. Don't refactor for hypothetical multi-provider support.
- **Memory strategies ≠ Learning**: `MemoryOptimizationStrategy` is for cross-conversation summarization (LLM context limits). Ixora's "learning" is domain knowledge extracted from agent runs. They're orthogonal — don't import strategy patterns into `learning/`.
- **`RemoteKnowledge` / `BaseStorageConfig`**: Agno supports cloud-hosted content sources. Ixora doesn't. Skip unless cloud doc pipelines are planned.
