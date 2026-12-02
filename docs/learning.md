# Learning System

Ixora's learning system is a thin wrapper (`learning/`) over agno 3.0's `LearningMachine`. It records what agents learn about this IBM i and about each user, so later runs can reuse it. Procedural knowledge does not belong here: it lives in skills and in the YAML tools (see [AGENT_DESIGN.md](AGENT_DESIGN.md)).

## What it stores

| What | agno store | Scope | Mode | Agent tools |
|---|---|---|---|---|
| User preferences | `UserProfile`, `UserMemory` | per user | AGENTIC | `update_profile`, `update_user_memory` (present only when the run has a user id) |
| System facts | `EntityMemory` | shared namespace `ibmi` | AGENTIC | `remember_about`, `link_entities`, `search_entities`, `forget` |
| Domain insights | `LearnedKnowledge` | shared namespace `ibmi` | AGENTIC | `search_learnings`, `save_learning` |
| Session continuity | `SessionContext` | per session | ALWAYS | none (extracted after each run) |
| Decisions | `DecisionLog` | per agent | AGENTIC | `log_decision`, `record_outcome`, `search_decisions` |

- **ALWAYS** extracts automatically after every run. `session_context` is the only ALWAYS store.
- **AGENTIC** saves only when the agent calls the store's tool. agno supports only AGENTIC for `EntityMemory`.

`DEFAULT_CONFIG` in `learning/factory.py` also gives two stores extra extraction instructions: `entity_memory` records which objects and columns exist on this system, and `learned_knowledge` records SQL error-to-fix patterns.

System facts and domain insights are shared across agents and users. A fact the Sys Admin Agent saves about `QHTTPSVR` is visible to the Security Agent and to every user.

## Use it in an agent

```python
from learning import get_learning

agent = Agent(..., learning=get_learning())
```

Every core agent and the IBM i Team call `get_learning()` with no arguments. The Sys Admin Agent is the one exception (see [Specialize one agent](#specialize-one-agent)).

A manifest agent opts in with `learning: true`, which wires the same shared machine. Apply refuses `learning: true` together with `options.enable_agentic_memory` or `options.update_memory_on_run`: the legacy keys register a second `update_user_memory` tool that shadows the store's.

## One named machine

`get_learning()` with no arguments returns one process-wide `LearningMachine` named `ixora` (`LEARNING_MACHINE_NAME`). It is memoized, so every core agent, the team, and the registry hold the same instance.

This matters for stored agents. agno 3.0 stores a named machine on a component as a reference, `learning: {"name": "ixora"}`, and resolves it from the registry on load. A strict load, which AgentOS uses, refuses a name that is undeclared or that two different instances claim. `create_registry()` therefore declares `learning=[get_learning()]`. `GET /registry` lists it as a `learning` resource.

The machine's extraction model is `IXORA_LEARNING_MODEL` (or `defaults.learning_model` in `agent_models.yaml`), else the platform default model. It is set up front so the first agent to run does not bind its own model into the shared machine.

## Specialize one agent

`get_learning(config)` with a custom `LearningConfig` builds a separate, unnamed machine owned by the agent that made it. agno stores its config inline in that agent.

The Sys Admin Agent uses `HEALTH_LEARNING_CONFIG` (`learning/schemas/health.py`):

- `user_profile` and `session_context` off, so no ALWAYS store runs.
- `user_memory` and `decision_log` AGENTIC.
- Extraction on the model named by `HEALTH_LEARNING_MODEL_ID` in that file.

Other extension points, all in `learning/factory.py`, need no agent changes:

| Change | Where |
|---|---|
| A custom schema for a store (for example an IBM i user profile dataclass) | Add it under `learning/schemas/` and set `user_profile_schema` (or another `*_schema` field) on `DEFAULT_CONFIG` |
| A store's mode | `*_mode` fields on `DEFAULT_CONFIG` |
| Extra extraction instructions | `extra_instructions` on `DEFAULT_CONFIG`, keyed by store name |
| Turn a store off | `enable_*` fields on `DEFAULT_CONFIG` |
| The namespace | `LEARNING_NAMESPACE` |

## Namespace

Every store that takes a namespace writes under `ibmi` (`LEARNING_NAMESPACE`). Per-system namespaces depended on the per-request IBM i connection that profile bindings replaced. They will be revisited on top of bindings ([agent-runtime/DECISIONS.md](agent-runtime/DECISIONS.md), decision 19).

One namespace makes cross-domain recall automatic: a security finding often depends on system health or library-list configuration that another agent recorded.

## Storage

| Table | Holds |
|---|---|
| `ibmi_learned_knowledge`, `ibmi_learned_knowledge_contents` | `LearnedKnowledge` (PgVector, hybrid search) |
| `ai.agno_learnings` | `user_profile`, `user_memory`, `session_context`, `entity_memory`, `decision_log` |

Learnings are shared across users, so a secret an agent saves into one is masked before it is stored: `skills.secret_scan.redact` replaces credential shapes and CL or SQL password parameters with `********` ([skills.md](skills.md#secret-scan)). `ai.agno_learnings` is masked by the database's writes (`db/redacted.py`), learned knowledge by its schema (`RedactedLearnedKnowledge` in `learning/factory.py`). The vault's values are not compared: a masked guess would tell a member it is another user's secret.

agno creates the tables on first use. `ibmi_learned_knowledge` has agno 3.0's `user_id` column, added at boot by the migration in `db/migrate.py` ([architecture.md](architecture.md#boot-migration)). `LearnedKnowledgeStore` writes and searches without a user id, so learned knowledge stays shared when user isolation is on.

## Inspect and manage learnings

Over the API, from any machine:

```bash
ixora learnings list --type entity_memory
ixora learnings get <learning_id>
ixora learnings users
```

Members read, create, change, and delete their own learnings. A member's `create` without `--user-id` is stamped with theirs, so it never lands as a shared learning. Shared learnings (no owner), including what agents save to the `ibmi` namespace, are readable by everyone and changed or deleted only by an admin. A learning created with `ixora learnings create` (default type `learned_knowledge`) lands in `ai.agno_learnings`, which `search_learnings` does not read, so agents never find it ([ixora#282](https://github.com/ixora-ai/ixora/issues/282)).

Directly against the database, from a checkout:

```bash
uv run learning stats                        # counts per namespace and type
uv run learning knowledge                    # list learned knowledge
uv run learning knowledge -s 'slow query'    # semantic search
uv run learning structured -t entity_memory  # list one structured type
uv run learning export -o dump.json
uv run learning delete --all-knowledge -y
```

`uv run learning --help` lists every option. To target another database, set `DATABASE_URL` or pass `--db-url`.
