# Agents

## Pattern

Every agent follows a single-definition pattern:

1. **Main agent** — Full-featured, registered in AgentOS, served via the API
   - Model: Claude Sonnet (configurable via `agent_models.yaml`)
   - PostgreSQL storage for session history
   - Agentic memory and domain-scoped learning
   - Instructions loaded from `agents/instructions/{agent-id}.md`

2. **Team member** — Created dynamically when the agent joins a team
   - Created via `Agent.deep_copy()` by the team at initialization
   - Model swapped to Sonnet or Haiku (cheaper, faster)
   - No agent ID (avoids registration conflicts)
   - Inherits all tools, instructions, and configuration

```python
# agents/security_assistant.py — representative structure

AGENT_ID = "ibmi-security-agent"
NAME = "IBM i Security Agent"

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SECURITY_LEARNING,
    SQL_POLICY,
    agent_id=AGENT_ID,  # loads from agents/instructions/ibmi-security-agent.md
)

security_assistant = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY_RESEARCH),
    **_AGENT_DEFAULTS,
)
```

## Instructions

Core mission instructions live in markdown files under `agents/instructions/`:

| File | Agent |
|------|-------|
| `agents/instructions/ibmi-agent.md` | IBM i Agent |
| `agents/instructions/ibmi-security-agent.md` | Security Agent |
| `agents/instructions/ibmi-sysadmin-agent.md` | Sys Admin Agent |
| `agents/instructions/ibmi-knowledge-agent.md` | Knowledge Agent |
| `agents/instructions/ibmi-agent-builder.md` | IBM i Studio Agent |

Cookbook agents (under `agents/cookbook/`) keep their own instruction files (`ibmi-system-health.md`, `ibmi-db-explorer.md`, `ibmi-db-performance.md`, `ibmi-work-management.md`, `ibmi-system-config.md`, `ibmi-sql-service-guide.md`, `ibmi-text2sql.md`) — they're still loaded by the cookbook modules if rehydrated into the active registry.

`build_instructions()` in `agents/utils/common.py` loads the mission from file via `agent_id=` and composes it with shared blocks (GUARDRAILS, LEARNING, SQL_POLICY, etc.). Agent-specific instruction blocks (e.g., SECURITY_LEARNING) remain inline in the agent file.

See [`docs/writing-agent-instructions.md`](writing-agent-instructions.md) for the full instruction authoring guide.

## Shared Instruction Blocks (`agents/utils/common.py`)

| Block | Content |
|-------|---------|
| `GUARDRAILS` | Data protection, scope limits, prompt injection defense |
| `DATA_HANDLING` | Query best practices, result presentation, performance awareness |
| `ERROR_HANDLING` | Error explanation protocol, user-friendly messages |
| `AUDIT` | Action logging, reasoning visibility |
| `SQL_POLICY` | SQL execution rules — prefer MCP tools, validate before executing |
| `LEARNING` | Generic learning protocol (search before save, tagging) |
| `DOMAIN_RULES` | IBM i domain-specific SQL conventions, object naming, authority levels |
| `SLACK_POLICY` | Rules for Slack integration and message handling |
| `FORMATTING` | Markdown response style — no emojis in headings, clean tables, lead with the answer |
| `USER_CONTEXT` | User ID context footer (appended automatically) |

## Base Utilities (`agents/base.py`)

`_AGENT_DEFAULTS` is unpacked into every main agent:

| Setting | Value | Purpose |
|---------|-------|---------|
| `markdown` | `True` | Markdown response formatting |
| `add_datetime_to_context` | `True` | Current timestamp in context |
| `search_session_history` | `True` | Search past sessions |
| `num_history_sessions` | `2` | Sessions to search |
| `num_history_runs` | `3` | Recent runs in context |
| `read_chat_history` | `True` | Chat history tool |
| `add_history_to_context` | `True` | Include history in context |
| `read_tool_call_history` | `True` | Tool call history tool |
| `retries` | `3` | Auto-retry on failure |
| `enable_agentic_memory` | `True` | Auto-extract facts |

## Agent Inventory

<!-- When adding a new agent, add a row here and a detail section below. -->

Ixora ships **5 reference agents**, each demonstrating a distinct architectural pattern on Agno AgentOS. The previous narrow sub-domain specialists (`db_explorer`, `db_performance`, `system_health`, `work_management`, `system_config`, `sql_service_guide`, `text2sql`) moved to `agents/cookbook/` — they remain importable as Agent-Builder examples but are no longer registered defaults. The `sysadmin` agent is the reference implementation that consolidates the cookbook's `system_health`, `work_management`, and `system_config` examples into one operational agent.

| Agent ID | Name | Pattern demonstrated | File |
|----------|------|----------------------|------|
| `ibmi-agent` | IBM i Agent | Tool composition — SQL + CL + context providers (web + docs) | `agents/ibmi_agent.py` |
| `ibmi-security-agent` | IBM i Security Agent | Knowledge-grounded domain specialist (curated KB + learning) | `agents/ibmi_security_agent.py` |
| `ibmi-sysadmin-agent` | IBM i Sys Admin Agent | Combined operations agent — jobs, performance, PTFs, CVEs (consolidates cookbook system_health + work_management + system_config) | `agents/ibmi_sysadmin_agent.py` |
| `ibmi-knowledge-agent` | IBM i Knowledge Agent | RAG retrieval agent (also runs as sub-agent behind `query_ibmi_docs`) | `agents/ibmi_knowledge_agent.py` |
| `ibmi-agent-builder` | IBM i Studio Agent | Meta-agent — introspects schemas, authors SQL tools, creates/edits/versions agents on agno StudioTool | `agents/ibmi_studio_agent.py` |

### IBM i Agent

Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample), runs CL commands, queries IBM i docs via a knowledge sub-agent, and pulls web context when needed. The everyday IBM i pair — the agent users reach for first when they don't already know which specialist they need.

**Tools:** SQL toolset (`execute_sql`, `validate_query`, `describe_sql_object`, `sample_rows`, `list_tables_in_schema`, `get_table_columns`, `get_related_objects`, `list_schemas`), system actions (`execute_cl_command`), `query_web` (WebContextProvider sub-agent), `query_ibmi_docs` (IBMiKnowledgeContextProvider sub-agent over `knowledge_agent_team_member`).

**Skill:** [`ibmi`](.agents/skills/ibmi/) — single skill with progressive-disclosure reference files for IBM i procedural knowledge. SKILL.md teaches universal gotchas, the validate→describe→sample→execute discipline, and discovery patterns (`QSYS2.SERVICES_INFO` as the catalog of catalogs). References load on demand:

| Reference | When it loads |
|---|---|
| `ibmi-conventions` | Confusion about naming, library lists, qualified names, `*PUBLIC` |
| `schema-exploration` | "What's in X?" / unfamiliar library |
| `sql-discipline` | Non-trivial SQL, bulk operations, commit modes, plan output |
| `sql-error-diagnosis` | SQL0XXX codes, SQLSTATE classes |
| `job-investigation` | Find / inspect / unblock a job; joblogs; locks |
| `cl-and-pase-etiquette` | Running CL/PASE safely; library qualification; persistence |
| `system-triage` | Quick "is the system OK?" 5-check |

### IBM i Security Agent

Investigates IBM i security posture across 12 attack domains: library list vulnerabilities, trigger attacks, rename attacks, impersonation, adopted authority, *PUBLIC authority on files and commands, limited capabilities bypass, SQL injection, and SQL PL obfuscation. Includes a curated security knowledge base and finding persistence.

**Toolsets:** `library_list_all` (8 tools), `security_all` (17 tools), SQL tools, web research, `introspect_security`, `save_finding`

### IBM i Sys Admin Agent

Reference operations agent for IBM i. Investigates jobs, job logs, errors, performance issues, and configuration concerns (PTFs, CVEs, hardware, software). Consolidates the cookbook `system_health`, `work_management`, and `system_config` examples into a single agent with a curated ~19-tool MCP surface, IBM i docs + web context providers, and a tool-agnostic `sysadmin` skill. No schema exploration or text-to-SQL — those route to the IBM i Agent.

**Toolsets:** `performance`, `job_management`, `troubleshooting`, `ptf_management`, `system_actions` + minimal SQL (`execute_sql`, `validate_query`) + `query_web` + `query_ibmi_docs`.

**Skill:** [`sysadmin`](.agents/skills/sysadmin/) — single tool-agnostic skill with progressive-disclosure references for sys admin work:

| Reference | When it loads |
|---|---|
| `job-investigation` | Find / inspect / unblock a job; joblogs; locks; hung jobs |
| `performance-triage` | "Is the system OK?" — CPU, memory, top consumers, temp storage |
| `ptf-and-cve-assessment` | PTF currency, outdated groups, HIPER/Security priorities, CVE cross-reference |
| `error-diagnosis` | SQLSTATE / SQLCODE / IBM i message ID decoding |
| `config-inspection` | CL / PASE etiquette, system action discipline |

### IBM i Knowledge Agent

Answers IBM i questions by retrieving documentation via 10 RAG tools backed by an OpenSearch API. Follows a phased search strategy (locate → orient → read → synthesize) adapted to question complexity. Also runs as the sub-agent behind the IBM i Agent's `query_ibmi_docs` tool via `IBMiKnowledgeContextProvider`.

**Tools:** `semantic_search`, `keyword_search`, `hybrid_search`, `search_headings`, `get_chunk`, `get_neighbors`, `get_section`, `get_outline`, `search_in_document`, `advanced_search`

### IBM i Studio Agent

Authors custom IBM i database agents on agno's `StudioTool`: introspects the target system, generates validated Db2-for-i SQL tools, and creates/edits/versions runnable agent components — DB-backed, no restart. Custom SQL tools live in the component config (`dependencies.ibmi_tools`) and are materialized to a RAM-backed path per run. Local-only — reaches IBM i through the MCP-backed `IBMiToolkit`. Gated by `IXORA_ENABLE_BUILDER`. (Module `agents/ibmi_studio_agent.py`; `AGENT_ID` stays `ibmi-agent-builder`.)

**Tools:** `IBMiToolkit` (runtime engine), `IBMiStudioTools` (StudioTool subclass — discovery, create/edit/delete/run/version, SQL-tool authoring), `UserFeedbackTools` + `UserControlFlowTools` (human-in-the-loop), web research. Every mutating builder action is confirmation-gated.

> **Declarative alternative:** agents can also be defined in a git-committable
> `*.agent.yaml` manifest and applied via `POST /agents:apply`
> (`app/agents_builder_router.py`) — the server side of `ixora agents
> create|apply|update|delete`. Byte-identical agno config contract to the Studio
> agent's `create_agent`; see
> [`agent-builder.md`](agent-builder.md#first-class-create-surface--post-agentsapply).

> **Attaching a knowledge base at create time:** an agent created or updated this
> way can be given a knowledge base by its **display name** — CLI flag
> `ixora agents create|apply|update --knowledge "<name>"` (quote names with spaces,
> e.g. `--knowledge "User Documents"`), or the manifest key `knowledge: "<name>"`.
> `POST /agents:apply` accepts a `knowledge` field, validates it against the
> available bases (400 with the available list on an unknown name), and stores it
> in the agent config; agno resolves it at run time via `registry.get_knowledge(name)`.
> Resolution is **by display name**, not the registry slug. Discover names with
> `ixora knowledge bases` (see [`docs/knowledge.md`](knowledge.md)).

## Workflow Agents

These agents are scoped to workflows and not registered in the main inventory:

| Agent ID | Name | File | Used By |
|----------|------|------|---------|
| `ibmi-security-analyst` | Security Analyst | `workflows/agents/security_analyst.py` | Security Assessment workflow |
| `ibmi-security-devils-advocate` | Security Devil's Advocate | `workflows/agents/security_devils_advocate.py` | Security Assessment workflow |

## Archived Agents

The `_archive/agents/` directory contains ~28 experimental agents that were explored during development. They serve as reference for building new agents and may be revived in the future. See `_archive/docs/` for their original documentation.

## Adding a New Agent

1. Create `agents/new_agent.py` with `AGENT_ID`, `NAME`, `DESCRIPTION` constants
2. Create `agents/instructions/{agent-id}.md` with the mission instructions
3. Call `build_instructions(..., agent_id=AGENT_ID)` to compose instructions
4. Register in `app/registry.py` — add to the appropriate agent module tuple
5. Add a row to the inventory table above and a detail section
