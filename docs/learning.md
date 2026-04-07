# Learning System

Ixora uses a hybrid two-tier learning system that accumulates IBM i knowledge across conversations. Agents learn domain-specific insights while the team builds a cross-domain understanding of the system.

## Overview

```
Tier 1: Shared Knowledge Base (ibmi_knowledge)
  All agents read/write to a shared PgVector knowledge base.
  Each agent writes with a domain namespace; the team reads globally.

Tier 2: Agent Learning Machines
  Standalone agents: domain-namespaced LearnedKnowledge
  Team leader: full suite (EntityMemory, DecisionLog, SessionContext,
               UserMemory, SystemProfileStore)
```

## Tier 1: Shared Knowledge Base

**File:** `agents/learn/knowledge.py`

A single `Knowledge` instance backed by PgVector with hybrid search (semantic + keyword):

```python
ibmi_knowledge = Knowledge(
    name="IBM i Learned Knowledge",
    vector_db=PgVector(
        table_name="ibmi_learned_knowledge",
        search_type=SearchType.hybrid,
        embedder=get_embedder(),  # text-embedding-3-small
    ),
    contents_db=get_postgres_db(contents_table="ibmi_learned_knowledge_contents"),
)
```

**Tables:**
- `ibmi_learned_knowledge` — PgVector embeddings + metadata
- `ibmi_learned_knowledge_contents` — Full document content storage

All agents share this knowledge base. Each agent writes and searches within its own domain namespace — agents sharing a namespace (e.g., all security agents share `"security"`) see each other's learnings, but not learnings from other domains. The team leader uses `namespace="global"` for cross-domain writes and searches.

## Tier 2: Agent Learning Machines

**File:** `agents/learn/helpers.py`

### Standalone Agents — `get_agent_learning(domain)`

Each main agent gets a `LearningMachine` with domain-namespaced `LearnedKnowledge` plus a global search store:

```python
LearningMachine(
    knowledge=ibmi_knowledge,
    learned_knowledge=LearnedKnowledgeConfig(
        mode=LearningMode.AGENTIC,    # Agent decides when to learn
        namespace=domain,              # e.g., "db_perf", "sql", "security_research"
    ),
    custom_stores={
        "global_search": GlobalSearchStore(knowledge=ibmi_knowledge),
    },
)
```

**Active domain namespaces:**

| Namespace | Agents |
|-----------|--------|
| `security_research` | IBM i Security Agent |
| `health` | System Health Agent |
| `db_util` | Database Explorer |
| `db_perf` | DB Performance Agent |
| `jobs` | Work Management Agent |
| `sys_config` | System Configuration Agent |
| `sysadmin` | SQL Service Guide |
| `sql` | Text-to-SQL Agent |
| `knowledge` | IBM i Knowledge Agent |
| `security_analysis` | Security Analyst (workflow) |
| `security_review` | Security Devil's Advocate (workflow) |
| `global` | IBM i Team (cross-domain) |

Additional namespaces exist in `agents/learn/namespaces.py` for archived agents. Agents sharing a namespace can see each other's learned insights.

#### Dual Search Capability

Every standalone agent has two search tools:

| Tool | Scope | Use case |
|------|-------|----------|
| `search_learnings` | Agent's own domain namespace | Default search — find insights relevant to this domain |
| `search_all_learnings` | All namespaces (read-only) | Cross-domain discovery — find insights from other agents |

`search_all_learnings` is provided by the `GlobalSearchStore` custom store (`agents/learn/global_search_store.py`). It queries the shared knowledge base without namespace filtering, so a `perf` agent can discover insights saved by `security`, `sql`, or any other domain. Agents still save exclusively to their own domain — global search is read-only.

### Team Leader — `get_team_learning()`

The triage team leader gets a full learning suite:

| Component | Config | Purpose |
|-----------|--------|---------|
| `LearnedKnowledge` | `namespace="global"`, `AGENTIC` | Cross-domain knowledge search |
| `EntityMemory` | `namespace="ibmi:system"`, `ALWAYS` | Auto-extracts IBM i objects from every conversation |
| `DecisionLog` | `AGENTIC` | Records actions and recommendations for audit |
| `SessionContext` | default | Tracks investigation state across turns |
| `UserMemory` | `AGENTIC` | Remembers user preferences |
| `SystemProfileStore` | custom store | Structured IBM i system profile (see below) |

## IBM i System Profile Store

**File:** `agents/learn/system_profile_store.py`

A custom `LearningStore` that maintains a structured profile of the connected IBM i system. Unlike other learning components that extract unstructured knowledge, this stores a typed dataclass:

```python
@dataclass
class IBMiSystemProfile:
    system_name: Optional[str]
    os_version: Optional[str]
    partition_id: Optional[str]
    serial_number: Optional[str]
    security_level: Optional[int]
    libraries: Dict[str, str]       # name → purpose
    subsystems: Dict[str, str]      # name → description
    system_values: Dict[str, str]   # sysval → value
    notes: List[Dict[str, str]]     # timestamped observations
    updated_at: Optional[str]
```

**Mode:** AGENTIC only — the team leader explicitly calls tools when it discovers system facts. No auto-extraction.

**Tools exposed to the team leader:**

| Tool | Purpose |
|------|---------|
| `update_system_profile(field, value)` | Set top-level fields (system_name, os_version, etc.) |
| `record_system_detail(category, key, value)` | Add to libraries, subsystems, or system_values dicts |
| `add_system_note(category, content)` | Add timestamped observation (keeps last 50) |

The profile is injected into the team leader's context via `build_context()`, rendered as an `<ibmi_system_profile>` XML block. This gives the leader persistent awareness of the system it's managing.

## File Inventory

```
agents/learn/
├── __init__.py                 # Re-exports: ibmi_knowledge, get_agent_learning, get_team_learning, GlobalSearchStore, Namespace
├── global_search_store.py      # GlobalSearchStore — cross-namespace search tool
├── helpers.py                  # LearningMachine factories
├── knowledge.py                # Shared PgVector knowledge base
└── system_profile_store.py     # IBMiSystemProfileStore
```
