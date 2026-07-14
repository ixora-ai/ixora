# Teams

## Architecture

Teams use Agno's `TeamMode.coordinate` — a leader model triages requests to specialist agents and synthesizes cross-domain responses.

```
                    +---------------------+
                    |    IBM i Team       |
                    |  (Coordinator)      |
                    |  Opus 4.6 leader    |
                    +---------------------+
                   /    |    |    |    \
    +----------+ +----------+ +----------+ +----------+ +----------+
    | Security | | Sys      | | DB       | | DB Perf  | | Work     |
    | Agent    | | Health   | | Explorer | | Agent    | | Mgmt     |
    +----------+ +----------+ +----------+ +----------+ +----------+
    +----------+ +----------+ +----------+ +----------+
    | Sys      | | SQL Svc  | | Text-to- | | Knowledge|
    | Config   | | Guide    | | SQL      | | Agent    |
    +----------+ +----------+ +----------+ +----------+

    +-------------------------------+
    | Multi-System Security Team    |
    | (Dynamic per-user connections)|
    +-------------------------------+
```

## Team Inventory

<!-- When adding a new team, add a row here and a detail section below. -->

| Team ID | Name | File | Members |
|---------|------|------|---------|
| `ibmi-team` | IBM i Team | `teams/ibmi_team.py` | Security, System Health, DB Explorer, DB Performance, Work Management, System Config, SQL Service Guide, Text-to-SQL, Knowledge |
| `multi-system-security` | Multi-System Security | `teams/multi_system_security.py` | Dynamic (one Security Agent per connected system) |

### IBM i Team

The primary team. Routes requests to the right specialist based on domain.

| Setting | Value |
|---------|-------|
| File | `teams/ibmi_team.py` |
| Leader Model | Claude Opus 4.6 |
| Member Model | Claude Sonnet 4.6 |
| Mode | `TeamMode.coordinate` |
| Storage | PostgreSQL |
| Learning | Full team learning suite |

**Routing rules:**
- System health / CPU / memory / ASP → System Health Agent
- Schema discovery / table inspection / file comparison → Database Explorer
- Query performance / indexes / MTI / database monitors → DB Performance Agent
- Jobs / locks / spool files / CL commands → Work Management Agent
- PTF currency / hardware / licensing / system values → System Configuration Agent
- SQL Service discovery / "find a service" → SQL Service Guide
- Ad-hoc SQL / "write me a query" / natural language to SQL → Text-to-SQL Agent
- Security posture / authorities / vulnerabilities / compliance → Security Agent
- "What is..." / "How does..." / IBM i concepts → Knowledge Agent
- Cross-domain requests → multiple specialists, synthesized response

### Multi-System Security Team

Fans out security investigations across ALL connected IBM i systems in parallel. Uses a callable member factory (`_build_members`) that creates one Security Agent per registered connection at invocation time.

| Setting | Value |
|---------|-------|
| File | `teams/multi_system_security.py` |
| Leader Model | Claude Opus 4.6 |
| Member Model | Claude Sonnet 4.6 |
| Mode | `TeamMode.coordinate` |
| Auth | Requires `MCP_AUTH_MODE=ibmi` and registered connections |

**How it works:**
1. At invocation, reads `current_api_key_id` from auth context
2. Queries registered IBM i connections for that API key
3. Acquires per-system MCP Bearer tokens via RSA+AES encrypted exchange
4. Creates one Security Agent per system with isolated MCP tools
5. Leader coordinates parallel investigation and synthesizes findings

## The `deep_copy` Pattern

Team members are created from their main agent using `Agent.deep_copy()`:

```python
def _team_member(agent: Agent) -> Agent:
    copy = agent.deep_copy(update={"id": None, "model": MEMBER_MODEL})
    # Disable tool confirmations for team context
    for tool in copy.tools:
        if isinstance(tool, MCPTools):
            tool.requires_confirmation_tools = []
    return copy
```

This ensures team members inherit all tools, instructions, and configuration while swapping the model and removing the agent ID (prevents registration conflicts). Changes to the main agent automatically propagate.

## Adding a New Team

1. Create `teams/new_team.py` with `TEAM_ID`, `NAME`, `DESCRIPTION` constants
2. Define members using `deep_copy()` from existing agents
3. Register in the component registry under `app/packs/` — add a team entry to the appropriate catalog module (`app/packs/catalog/`), copying the shape of an existing team entry
4. Add a row to the inventory table above and a detail section
