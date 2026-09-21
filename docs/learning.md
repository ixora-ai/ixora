# Learning System

Ixora's learning system is a thin wrapper over Agno 2.8's `LearningMachine`. Every agent and team share the same default configuration — `session_context` is the sole `ALWAYS` store; every other store runs `AGENTIC`. `entity_memory` is agentic-only in Agno 2.8 (`ALWAYS` raises at construction, and the automatic extraction pass was removed upstream): per-system facts persist when the agent calls its entity tools, e.g. `remember_about`. All stores write into a per-system namespace that falls back to `"ibmi"`. Cross-domain recall — a security agent seeing a sysadmin agent's notes on `QHTTPSVR` — is automatic because all agents on a system share one namespace.

## What the system captures

| Axis | Agno store | Scope | Mode |
|---|---|---|---|
| User preferences | `UserProfile` + `UserMemory` | per-user (automatic) | AGENTIC |
| System facts | `EntityMemory` | per-system namespace | AGENTIC (tool-driven) |
| Domain insights | `LearnedKnowledge` | per-system namespace | AGENTIC |
| Session continuity | `SessionContext` | per-session (automatic) | ALWAYS |
| Audit trail | `DecisionLog` | per-agent (automatic) | AGENTIC |

The one in-repo specialization is the sysadmin agent's trimmed health profile (`learning/schemas/health.py` → `HEALTH_LEARNING_CONFIG`): user-profile and session-context extraction off, no `ALWAYS` stores at all, agentic stores on Haiku.

Procedural knowledge lives in **skills** + the **IBM i toolkit** (`tools/*.yaml`). Learning is only for what those two can't encode: facts about *this* specific system and preferences of *this* specific user.

## Usage

```python
from learning import get_learning

agent = Agent(..., learning=get_learning())
```

Every agent, every team. No domain parameter. No namespace to pick.

## One named machine, declared on the registry

`get_learning()` with no arguments returns a single process-wide `IxoraLearningMachine` named `ixora` (`learning.LEARNING_MACHINE_NAME`). It is memoized, so every core agent, every team, and the Agno registry — `create_registry()` passes `Registry(learning=[get_learning()])` — hold the same instance. That matters because agno 3.0 stores a named machine on a component as a **reference**, `learning: {"name": "ixora"}`, and resolves the live instance from the registry when AgentOS loads the component out of the database; a strict load (`Agent.from_dict(..., strict=True)`, what AgentOS uses) refuses a name that is undeclared or that two distinct instances claim. The shared machine also declares its extraction model up front (`IXORA_LEARNING_MODEL`, else the platform default model) so the first component to run never binds its own model into it. `GET /registry` lists it as a `learning` resource; the Studio agent's `list_learning` shows the same row.

Builder-created agents opt in through the Studio knobs — `create_agent` / `edit_agent` with `enable_learning=True` (or `learning_name="ixora"`; `""` detaches), or `options: {enable_learning: true}` in an `ixora agents create` manifest — and get the same per-system learnings and user memory as the core agents. Wiring learning drops the legacy `enable_agentic_memory` / `update_memory_on_run` pair: both register a tool named `update_user_memory` and the legacy one would shadow the store's. See [agent-builder.md](agent-builder.md).

A custom config (`get_learning(HEALTH_LEARNING_CONFIG)`) builds a fresh **unnamed** machine that belongs to the one agent that made it; agno inlines its config in that agent instead of referencing it by name.

## Files

```
learning/
├── __init__.py     # exports get_learning, ibmi_knowledge, LearningConfig
├── factory.py      # LearningConfig + DEFAULT_CONFIG + resolve_namespace() + get_learning()
├── knowledge.py    # Shared PgVector Knowledge singleton (ibmi_knowledge)
├── cli.py          # Inspection/export/delete CLI (entry point: `uv run learning`)
├── schemas/        # IBM i-specific learning schemas/profiles (already includes one)
└── README.md
```

## Storage

| Table | Purpose |
|---|---|
| `ibmi_learned_knowledge` + `_contents` | PgVector embeddings for `LearnedKnowledge` (hybrid search: semantic + keyword) |
| `ai.agno_learnings` | Structured learnings — `user_profile`, `user_memory`, `session_context`, `entity_memory`, `decision_log` |

Tables are auto-created by Agno on first use. Rows are tagged with the resolved namespace (`"ibmi"` unless a per-system scope key is set) via metadata.

`ibmi_learned_knowledge` also carries agno 3.0's `user_id` column. `LearnedKnowledgeStore` writes and searches unscoped today, but the table is migrated alongside the other vector stores at boot (see [architecture.md](architecture.md#boot-migration)) so it is ready when user isolation is turned on.

## Extending (scale without boilerplate)

Four scale vectors, each with one extension point. **Agent code never changes.**

### 1. Add a custom schema

When Agno's generic extraction doesn't capture enough detail, define an IBM i-specific dataclass in `learning/schemas/` and point `DEFAULT_CONFIG` at it:

```python
# learning/schemas/ibmi_user.py
from dataclasses import dataclass, field

@dataclass
class IBMiUserProfile:
    role: str | None = None              # admin | developer | operator
    default_library_list: list[str] = field(default_factory=list)
    risk_tolerance: str | None = None    # conservative | normal | aggressive
```

```python
# learning/factory.py
from learning.schemas.ibmi_user import IBMiUserProfile

DEFAULT_CONFIG = LearningConfig(user_profile_schema=IBMiUserProfile)
```

Two edits. Zero agent changes. Agno's extractor uses the dataclass metadata to populate fields.

### 2. Change namespace strategy

`resolve_namespace()` in `factory.py` is the single resolution point. It reads the per-request `mcp_memory_namespace` contextvar (set by the auth middleware) and falls back to `"ibmi"`:

```python
def resolve_namespace() -> str:
    return mcp_memory_namespace.get() or "ibmi"
```

One function. Zero agent changes. See [Per-system namespace resolution](#per-system-namespace-resolution) for how `MCP_AUTH_MODE=ibmi` threads this through every learning write.

### 3. Adjust per-store mode or instructions

Add to `DEFAULT_CONFIG`. Example — attach an extraction hint to user-memory:

```python
DEFAULT_CONFIG = LearningConfig(
    extra_instructions={
        "user_memory": "Focus on IBM i workflow preferences (SQL vs CL, library list style).",
    },
)
```

### 4. Specialize one agent

For rare cases where a single agent needs a different learning profile (e.g. the security assistant should `PROPOSE` learned knowledge before saving):

```python
# agents/ibmi_security_agent.py
from learning import LearningConfig, get_learning
from agno.learn import LearningMode

learning = get_learning(
    LearningConfig(learned_knowledge_mode=LearningMode.PROPOSE)
)
```

One agent. One line. Everyone else keeps `get_learning()`.

## Per-system namespace resolution

Under `MCP_AUTH_MODE=ibmi`, learnings are partitioned per IBM i system. `resolve_namespace()` reads the per-request `mcp_memory_namespace` contextvar — the scope key the auth middleware derives from the selected connection (its explicit `memory_namespace`, or `system:<connection_id>` in `per_system` mode) — and falls back to `"ibmi"`. See [Per-System Memory & Learning Isolation](../auth/README.md#per-system-memory--learning-isolation) for how the scope key is computed.

Agno never threads a per-request namespace into its entry methods, so a thin `IxoraLearningMachine(LearningMachine)` subclass injects `resolve_namespace()` into the six methods agno calls — `build_context`/`abuild_context`, `get_tools`/`aget_tools`, `process`/`aprocess` — partitioning the `agno_learnings.namespace` column without touching agent code. The subclass survives rehydration because the shared machine is resolved by name from the registry (the live `IxoraLearningMachine`), never rebuilt from a serialized config — an inline rebuild would come back as a base `LearningMachine` and lose the per-request namespace.

**Async vs. sync write path.** On the async serving path `aprocess` runs via `asyncio.create_task`, which copies the contextvar into the run task — so writes resolve to the per-system namespace. The synchronous `process` path runs in the `agno-bg` worker thread with an empty context and falls back to `"ibmi"`; that path is only reached from the local `cli.py` loop and tests, where the namespace is `"ibmi"` anyway.

## CLI

```bash
uv run learning --help
uv run learning stats                      # counts per namespace + type
uv run learning knowledge                  # list learned knowledge
uv run learning knowledge -s "slow query"  # semantic search
uv run learning structured                 # list entity_memory, decision_log, etc.
uv run learning structured -t entity_memory
uv run learning export -o dump.json
uv run learning delete --all-knowledge -y
```

Remote DB: `uv run learning --db-url "postgres://..." stats` or `DATABASE_URL=... uv run learning stats`.

## Design rationale (why one namespace?)

The prior system namespaced every agent by domain (`sql`, `health`, `security_research`, `perf`, …). It was built for a 28-agent generation where domains were loosely coupled. Today's ~10 agents cover tightly integrated IBM i concerns: a security finding depends on system health, which depends on library-list configuration, which depends on job management. Domain-isolated namespaces made an agent's insights invisible to the agents that would most benefit, forcing a `search_all_learnings` escape hatch that was rarely used.

Collapsing to one namespace makes cross-domain recall automatic, eliminates a 32-constant registry, removes the need for the custom `GlobalSearchStore`, and turns adding a new agent from a three-step ritual into `learning=get_learning()`.
