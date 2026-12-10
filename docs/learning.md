# Learning System

Ixora's learning system is a thin wrapper (`learning/`) over agno 3.0's `LearningMachine`. It records what agents learn about this IBM i and about each user, so later runs can reuse it. Procedural knowledge does not belong here: it lives in skills and in the YAML tools (see [AGENT_DESIGN.md](AGENT_DESIGN.md)).

## What it stores

| What | agno store | Scope | Mode | Agent tools |
|---|---|---|---|---|
| User preferences | `UserProfile`, `UserMemory` | per user | AGENTIC | `update_profile`, `update_user_memory` (present only when the run has a user id) |
| System facts | `EntityMemory` | the agent's namespace (below) | AGENTIC | `remember_about`, `link_entities`, `search_entities`, `forget` |
| Domain insights | `LearnedKnowledge` | the agent's namespace (below) | AGENTIC | `search_learnings`, `save_learning` |
| Session continuity | `SessionContext` | per session | ALWAYS | none (extracted after each run) |
| Decisions | `DecisionLog` | per agent | AGENTIC | `log_decision`, `record_outcome`, `search_decisions` |

- **ALWAYS** extracts automatically after every run. `session_context` is the only ALWAYS store.
- **AGENTIC** saves only when the agent calls the store's tool. agno supports only AGENTIC for `EntityMemory`.

`DEFAULT_CONFIG` in `learning/factory.py` also gives two stores extra extraction instructions: `entity_memory` records which objects and columns exist on this system, and `learned_knowledge` records SQL error-to-fix patterns.

System facts and domain insights are shared across users. Which agents share them depends on each agent's learning mode (see [Namespaces](#namespaces)).

## Use it in an agent

```python
from learning import get_learning

agent = Agent(..., learning=get_learning())
```

Every core agent and the IBM i Team call `get_learning()` with no arguments. The Sys Admin Agent is the one exception (see [Specialize one agent](#specialize-one-agent)).

A manifest agent opts in with `learning: true`, `shared` or `isolated` (see [Namespaces](#namespaces)). Apply refuses `learning` together with `options.enable_agentic_memory` or `options.update_memory_on_run`: the legacy keys register a second `update_user_memory` tool that shadows the store's.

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
| The namespaces | `learning/namespaces.py` |

## Namespaces

Entity memory and learned knowledge are kept by namespace. The namespace `shared` is the instance base, and each agent can also have a namespace of its own, `agent:<id>`, in which every `_` of the id is written as `.`. A manifest's `learning` value decides where the agent saves and what it reads:

| `learning` | Saves to | Reads |
|---|---|---|
| `true` | `agent:<id>` | `agent:<id>` and `shared`, taken in turn, without a base entry the agent has its own entry for (the same title, or the same entity) |
| `shared` | `shared` | `shared` |
| `isolated` | `agent:<id>` | `agent:<id>` |
| `false` (default) | nothing | nothing |

The four IBM i example agents, the code team and its members use `shared`. Apply refuses `true` and `isolated` on an agent id that contains `.`, so that two agents never map to one namespace. An admin copies a learning into the base with `POST /learnings/{learning_id}:promote` (entity memory) or `POST /learnings/knowledge/{content_id}:promote` (learned knowledge), and `GET /learnings/knowledge` lists the learned knowledge of one namespace. agno's own `/learnings` routes follow the same rules for a member (`learning/guard.py`): a member cannot write a learning into `shared` or an `agent:` namespace (`403 admin_required`), and cannot list, read, change or delete one in an agent namespace they may not list with `GET /learnings/knowledge` (`404 learning_not_found`); `GET /learnings` without a namespace leaves those rows out. `DELETE /learnings/users/{user_id}` is refused (`403 admin_required`) while that user owns a row in `shared` or an `agent:` namespace, because agno would delete it with the rest. A member also cannot read the learned-knowledge base through agno's `/knowledge` routes (`403 admin_required`). At boot, `db/migrate.py` moves the learnings of the namespace `ibmi`, which every agent shared before learning modes, to `shared`.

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

Members read, create, change, and delete their own learnings. A member's `create` without `--user-id` is stamped with theirs, so it never lands as a shared learning. Shared learnings (no owner), including what agents save to a namespace, are readable by everyone and changed or deleted only by an admin. A learning created with `ixora learnings create` (default type `learned_knowledge`) lands in `ai.agno_learnings`, which `search_learnings` does not read, so agents never find it ([ixora#282](https://github.com/ixora-ai/ixora/issues/282)).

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
