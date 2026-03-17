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

AGENT_ID = "ibmi-security-assistant"
NAME = "IBM i Security Agent"

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SECURITY_LEARNING,
    SQL_POLICY,
    agent_id=AGENT_ID,  # loads from agents/instructions/ibmi-security-assistant.md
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
| `agents/instructions/ibmi-security-assistant.md` | Security Agent |
| `agents/instructions/ibmi-sql-services.md` | SQL Services Agent |
| `agents/instructions/ibmi-knowledge-agent.md` | Knowledge Agent |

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
| `read_tool_call_history` | `True` | Tool call history tool |
| `retries` | `3` | Auto-retry on failure |
| `enable_agentic_memory` | `True` | Auto-extract facts |

## Agent Inventory

<!-- When adding a new agent, add a row here and a detail section below. -->

| Agent ID | Name | Domain | File | Learning Namespace |
|----------|------|--------|------|-------------------|
| `ibmi-security-assistant` | IBM i Security Agent | Security | `agents/security_assistant.py` | `security_research` |
| `ibmi-sql-services` | IBM i SQL Services Agent | Operations / Database | `agents/ibmi_services.py` | `ibmi_services` |
| `ibmi-knowledge-agent` | IBM i Knowledge Agent | Documentation (RAG) | `agents/knowledge_agent.py` | `knowledge` |

### IBM i Security Agent

Investigates IBM i security posture across 12 attack domains: library list vulnerabilities, trigger attacks, rename attacks, impersonation, adopted authority, *PUBLIC authority on files and commands, limited capabilities bypass, SQL injection, and SQL PL obfuscation. Includes a curated security knowledge base and finding persistence.

**Toolsets:** `library_list_all` (8 tools), `security_all` (17 tools), SQL tools, Exa web search, `introspect_security`, `save_finding`

### IBM i SQL Services Agent

Gateway to IBM i SQL Services — translates natural language into QSYS2/SYSTOOLS calls for system health, troubleshooting, spool files, database investigation, schema exploration, and SQL Service discovery. Includes CL command and PASE command execution.

**Toolsets:** `performance`, `daily_health`, `troubleshooting`, `spool_basic`, `database_investigation`, `db_utility`, `sysadmin_discovery`, `sysadmin_browse`, `sysadmin_search`, `system_actions`, SQL tools, Exa web search

### IBM i Knowledge Agent

Answers IBM i questions by retrieving documentation via 10 RAG tools backed by an OpenSearch API. Follows a phased search strategy (locate → orient → read → synthesize) adapted to question complexity.

**Tools:** `semantic_search`, `keyword_search`, `hybrid_search`, `search_headings`, `get_chunk`, `get_neighbors`, `get_section`, `get_outline`, `search_in_document`, `advanced_search`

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
