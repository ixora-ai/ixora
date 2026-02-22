# Agent Pattern

## Two-Variant Design

Every agent follows a two-variant pattern:

1. **Main agent** — Full-featured, registered in AgentOS, served via the API
   - Model: Claude Sonnet (configurable via `agent_models.yaml`)
   - PostgreSQL storage for session history
   - Agentic memory enabled
   - Learning machine with domain-namespaced knowledge
   - Retries, history search, chat/tool history

2. **Team member** — Lightweight copy used inside sub-teams
   - Model: Claude Haiku (cheaper, faster)
   - No storage (stateless per-request)
   - Created via `Agent.deep_copy()` from the main agent
   - Inherits all tools, instructions, and configuration

```python
# agents/performance_agent.py — representative example

from agents.base import _AGENT_DEFAULTS, get_model, exa_tools, DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID
from agents.learn import get_agent_learning

# Main agent — full-featured
performance_agent = Agent(
    id="ibmi-performance-monitor",
    name="IBM i Performance Monitor",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=[
        MCPTools(url=MCP_URL, include_tools=get_toolset("performance") + SQL_TOOLS, ...),
        exa_tools(),
    ],
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning("perf"),
    **_AGENT_DEFAULTS,
)

# Team member — lightweight deep copy
performance_team_member = performance_agent.deep_copy(
    update={"model": get_model(model_id=DEFAULT_TEAM_MODEL_ID), "role": DESCRIPTION, "id": None}
)
```

The `deep_copy()` pattern replaced manual duplicate definitions, reducing boilerplate by ~40 lines per agent.

## Base Utilities (`agents/base.py`)

### Defaults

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

`_TEAM_DEFAULTS` is minimal: `{"markdown": True}` (team members are stateless).

### Helper Functions

| Function | Purpose |
|----------|---------|
| `get_model(model_id, agent_id, team)` | Resolve model through priority chain (explicit → yaml override → default) |
| `get_embedder(model_id, provider)` | Create embedding model (OpenAI `text-embedding-3-small` default) |
| `mcp_tools(toolset, url, include_tools)` | Build `MCPTools` with project defaults — resolves toolset names automatically |
| `exa_tools()` | Exa search MCP tools for web research |
| `default_storage()` | Shared `PostgresDb` instance |

## Shared Instructions (`agents/utils/common.py`)

Composable instruction blocks used by all agents via f-string interpolation:

| Block | Content |
|-------|---------|
| `GUARDRAILS` | Data protection, scope limits, prompt injection defense |
| `DATA_HANDLING` | Query best practices, result presentation, performance awareness |
| `ERROR_HANDLING` | Error explanation protocol, user-friendly messages |
| `AUDIT` | Action logging, reasoning visibility |
| `SQL_POLICY` | SQL execution rules — prefer MCP tools, validate before executing |
| `USER_CONTEXT` | User ID context footer |

Usage: `build_instructions(GUARDRAILS, DATA_HANDLING, custom_sections="Your mission...")` or direct f-string interpolation in `INSTRUCTIONS`.

## Agent Inventory

| Agent ID | Name | Domain | Toolset | Learning Namespace |
|----------|------|--------|---------|-------------------|
| `ibmi-performance-monitor` | Performance Monitor | Performance | `performance` | `perf` |
| `ibmi-text2sql` | Text-to-SQL | Database | `text2sql` | `sql` |
| `ibmi-security-assessment` | Security Assessment | Security | `security_all` | `security` |
| `ibmi-security-remediation` | Security Remediation | Security | `security_all` | `security` |
| `ibmi-library-list-ops` | Library List Security | Security | `library_list_all` | `security` |
| `ibmi-ptf-management` | PTF Management | Operations | `ptf_management` | `ptf` |
| `ibmi-job-management` | Job Management | Operations | `job_management` | `jobs` |
| `ibmi-system-health` | System Health | Operations | `system_health` | `health` |
| `ibmi-sysadmin` | SQL Services Explorer | Database | `sysadmin` | `sysadmin` |
| `ibmi-ifs-navigator` | IFS Navigator | Navigation | `ifs_operations` | `nav` |
| `ibmi-object-navigator` | Object Navigator | Navigation | `object_management` | `nav` |
| `ibmi-message-queue` | Message Queue Monitor | Navigation | `message_queue` | `nav` |
| `ibmi-journal-inspector` | Journal Inspector | Navigation | `journal_management` | `nav` |
| `ibmi-sample` | Sample Database | Database | `sample_data` | `sample` |
| `ibmi-skills` | Management Skills | Cross-domain | `skills` | — |
| `ibmi-spool-management` | Spool File Manager | Spool | `spool_management` + `service_discovery` | `spool` |
| `ibmi-application-services` | Application Services | Application | `application_services` + `service_discovery` | `application` |
| `ibmi-communication` | Communication & Network | Communication | `communication_services` + `service_discovery` | `comm` |
| `ibmi-storage` | Storage Management | Storage | `storage_management` + `service_discovery` | `storage` |
| `ibmi-backup-recovery` | Backup & Recovery | Backup | `backup_recovery` + `service_discovery` | `backup` |
| `ibmi-db-utility` | Database Utility | Database | `db_utility` + `service_discovery` | `db_util` |
| `ibmi-db-performance` | Database Performance | Database | `db_performance` + `service_discovery` | `db_perf` |
| `ibmi-db-application` | Database Application | Database | `db_application` + `service_discovery` | `db_app` |
| `ibmi-mirror` | Db2 Mirror Monitor | Mirror | `mirror_monitoring` + `service_discovery` | `mirror` |
| `ibmi-migration` | Migration Monitor | Migration | `migration_monitoring` + `service_discovery` | `migration` |
| `ibmi-system-config` | System Configuration | Configuration | `system_configuration` + `service_discovery` | `sys_config` |
| — | Pal | Personal | — (DuckDB + Exa) | — |
| — | Knowledge Agent | Knowledge | — (knowledge base) | — |

All agents except Pal and Knowledge Agent also include the SQL fallback tools (`execute_sql`, `validate_query`, `describe_sql_object`) and Exa web search tools.
