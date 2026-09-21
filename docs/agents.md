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
   - Model inherits the base default unless overridden (`IXORA_TEAM_MODEL` / a per-agent `team_model` in `agent_models.yaml`) — see [`docs/teams.md`](teams.md), which also covers the `leader=True` variant used for team leaders
   - No agent ID (avoids registration conflicts)
   - Inherits all tools, instructions, and configuration

```python
# agents/ibmi_security_agent.py — representative structure

AGENT_ID = "ibmi-security-agent"
NAME = system_agent_name("IBM i Security Agent")

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,  # loads from agents/instructions/ibmi-security-agent.md
)

tools = collect_tools(
    ixora_tools(["library_list_all", "security_all"]),  # scoped IBMiToolkit
    *web_tools(),
    create_save_finding_tool(security_knowledge),
    create_introspect_security_tool(),
)

security_assistant = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,                    # security-scoped LocalSkills loaders
    knowledge=security_knowledge,
    search_knowledge=True,
    db=agent_db,
    learning=get_learning(),
    **_AGENT_DEFAULTS,
)

security_assistant_team_member = security_assistant.deep_copy(
    update={"model": team_model, "role": DESCRIPTION, "id": None}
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

`build_instructions()` in `agents/utils/common.py` loads the mission from file via `agent_id=` and composes it with shared blocks (GUARDRAILS, LEARNING, SQL_POLICY, etc.). Agent-specific instruction blocks (e.g., SECURITY_LEARNING) remain inline in the agent file.

See [`docs/writing-agent-instructions.md`](writing-agent-instructions.md) for the full instruction authoring guide.

## Shared Instruction Blocks (`agents/utils/common.py`)

| Block | Content |
|-------|---------|
| `GUARDRAILS` | Data protection, scope limits, prompt injection defense |
| `DATA_HANDLING` | Query best practices, result presentation, performance awareness |
| `ERROR_HANDLING` | Error explanation protocol, user-friendly messages |
| `AUDIT` | Action logging, reasoning visibility |
| `SQL_POLICY` | SQL execution rules — prefer YAML tools, validate before executing |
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
| `search_past_sessions` | `True` | Search past sessions |
| `num_past_sessions_to_search` | `2` | Sessions to search |
| `num_history_runs` | `3` | Recent runs in context |
| `read_chat_history` | `True` | Chat history tool |
| `add_history_to_context` | `True` | Include history in context |
| `read_tool_call_history` | `True` | Tool call history tool |
| `retries` | `3` | Auto-retry on failure |

## Agent Inventory

<!-- When adding a new agent, add a row here and a detail section below. -->

Ixora ships **4 deployable reference agents**, each demonstrating a distinct architectural pattern on Agno AgentOS. The previous narrow sub-domain specialists (`db_explorer`, `db_performance`, `system_health`, `work_management`, `system_config`, `sql_service_guide`, `text2sql`) have been removed. The `sysadmin` agent is the reference implementation that consolidates the former `system_health`, `work_management`, and `system_config` specialists into one operational agent. The IBM i Studio Agent is kept in-tree but not deployed — see its section below.

| Agent ID | Name | Pattern demonstrated | File |
|----------|------|----------------------|------|
| `ibmi-agent` | IBM i Agent | Tool composition — SQL + CL + web context provider | `agents/ibmi_agent.py` |
| `ibmi-security-agent` | IBM i Security Agent | Knowledge-grounded domain specialist (curated KB + learning) | `agents/ibmi_security_agent.py` |
| `ibmi-sysadmin-agent` | IBM i Sys Admin Agent | Combined operations agent — jobs, performance, PTFs, CVEs (consolidates the former system_health + work_management + system_config specialists) | `agents/ibmi_sysadmin_agent.py` |
| `ibmi-knowledge-agent` | IBM i Knowledge Agent | User-docs + web knowledge agent | `agents/ibmi_knowledge_agent.py` |

### IBM i Agent

Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample), runs CL commands, and pulls web context when needed. The everyday IBM i pair — the agent users reach for first when they don't already know which specialist they need.

**Tools:** the progressive-disclosure `IBMiToolkit` surface, scoped to a curated toolset list — SQL (`validate_and_run_sql`, `validate_sql`), CL (`run_cl`), schema exploration (`list_schemas`, `list_tables`, `list_columns`, `describe`), and YAML-tool discovery/dispatch (`list_toolsets` → `list_tools` → `describe_tool` → `run_tool`) — plus `query_web` (WebContextProvider sub-agent). The toolkit registers only this fixed method surface; execution runs in-process over Mapepire (`agents/tools/ibmi/backends/mapepire.py`), using the stack's `DB2i_*` credentials or the caller's registered connection.

**Skill:** [`ibmi`](../.skills/ibmi/) — single skill with progressive-disclosure reference files for IBM i procedural knowledge. SKILL.md teaches universal gotchas, the validate→describe→sample→execute discipline, and discovery patterns (`QSYS2.SERVICES_INFO` as the catalog of catalogs). References load on demand:

| Reference | When it loads |
|---|---|
| `ibmi-conventions` | Confusion about naming, library lists, qualified names, `*PUBLIC` |
| `schema-exploration` | "What's in X?" / unfamiliar library |
| `sql-discipline` | Non-trivial SQL, bulk operations, commit modes, plan output |
| `sql-error-diagnosis` | SQL0XXX codes, SQLSTATE classes |
| `job-investigation` | Find / inspect / unblock a job; joblogs; locks |
| `cl-etiquette` | Running CL commands safely; library qualification; persistence |
| `system-triage` | Quick "is the system OK?" 5-check |

### IBM i Security Agent

Investigates IBM i security posture across 12 attack domains: library list vulnerabilities, trigger attacks, rename attacks, impersonation, adopted authority, *PUBLIC authority on files and commands, limited capabilities bypass, SQL injection, and SQL PL obfuscation. Includes a curated security knowledge base and finding persistence.

**Toolsets:** `library_list_all` (8 tools), `security_all` (17 tools), SQL tools, web research, `introspect_security`, `save_finding`

### IBM i Sys Admin Agent

Reference operations agent for IBM i. Investigates jobs, job logs, errors, performance issues, and configuration concerns (PTFs, CVEs, hardware, software). Consolidates the former `system_health`, `work_management`, and `system_config` specialists into a single agent with a curated YAML toolset surface, a web context provider, and a tool-agnostic `sysadmin` skill. Business-data schema exploration and general text-to-SQL route to the IBM i Agent.

**Toolsets:** curated operational toolsets (performance, jobs, troubleshooting, PTFs, and related services) reached via the toolkit discovery flow, plus the toolkit's fixed SQL/CL surface (`validate_and_run_sql`, `validate_sql`, `discover_services`, `run_cl`) and `query_web`.

**Skill:** [`sysadmin`](../.skills/sysadmin/) — single tool-agnostic skill with progressive-disclosure references for sys admin work:

| Reference | When it loads |
|---|---|
| `job-investigation` | Find / inspect / unblock a job; joblogs; locks; hung jobs |
| `performance-triage` | "Is the system OK?" — CPU, memory, top consumers, temp storage |
| `ptf-and-cve-assessment` | PTF currency, outdated groups, HIPER/Security priorities, CVE cross-reference |
| `error-diagnosis` | SQLSTATE / SQLCODE / IBM i message ID decoding |
| `config-inspection` | CL etiquette, system action discipline |

### IBM i Knowledge Agent

Answers IBM i questions from the User Documents knowledge base (user-uploaded docs, PgVector hybrid search) and live web search, retrieving before answering rather than guessing.

**Tools:** `search_knowledge_base` (agentic tool-call search over User Documents), `query_web` (web search)

## IBM i Studio Agent (in-tree, not deployed)

**Not currently deployed** — it has no entry in the component registry (`app/packs/catalog/`), so it never appears in a running AgentOS; the module is kept in-tree as a reference. Authors custom IBM i database agents on agno's `StudioTools`: introspects the target system, generates validated Db2-for-i SQL tools, and creates/edits/versions runnable agent components — DB-backed, no restart. Custom SQL tools live in the component config (`dependencies.ibmi_tools`) and are materialized to a RAM-backed path per run. Local-only — reaches IBM i through the same in-process `IBMiToolkit` (toolkit name `ibmi`) as the static agents. (Module `agents/ibmi_studio_agent.py`; `AGENT_ID` stays `ibmi-agent-builder`.)

**Tools:** `IBMiToolkit` (runtime engine), `IBMiStudioTools` (StudioTools subclass — discovery, create/edit/archive/run/version, SQL-tool authoring), `UserFeedbackTools` + `UserControlFlowTools` (human-in-the-loop), web research. Create, edit, SQL-tool authoring, archive, and draft-version deletion are confirmation-gated.

> **Declarative alternative:** agents can also be defined in a git-committable
> `*.agent.yaml` manifest (v1) that `POST /components:compile` (`app/manifest/`)
> turns into the body of agno's native `POST /components`; the `ixora` CLI does
> the write. Byte-identical agno config contract to the Studio agent's
> `create_agent`; see
> [`agent-builder.md`](agent-builder.md#manifest-v1--post-componentscompile).

> **Attaching a knowledge base at create time:** an agent created or updated this
> way can be given a knowledge base by its **display name** — CLI flag
> `ixora agents create|apply|update --knowledge "<name>"` (quote names with spaces,
> e.g. `--knowledge "User Documents"`), or the manifest key `knowledge: "<name>"`.
> `POST /components:compile` validates the manifest's `knowledge` against the
> available bases (400 with the available list on an unknown name) and stores it
> in the agent config; agno resolves it at run time via `registry.get_knowledge(name)`.
> Resolution is **by display name**, not the registry slug. Discover names with
> `ixora knowledge bases` (see [`docs/knowledge.md`](knowledge.md)).

## Workflow Agents

These agents are scoped to workflows and not registered in the main inventory. The Security Assessment workflow is currently **not deployed** — its entry in `app/packs/catalog/ibmi_core.py` is commented out; the modules are kept in-tree:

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
4. Register the agent in the component registry under `app/packs/` — copy the shape of an existing catalog entry
5. Add a row to the inventory table above and a detail section
