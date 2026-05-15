# Federation Architecture

Ixora supports deploying agents across multiple IBM i systems. Each system runs its own AgentOS instance with a dedicated MCP server, and a future gateway will unify them under a single endpoint with cross-system coordination teams.

## Multi-System Deployment

### How It Works

Each IBM i system gets its own stack:

```
:8000  →  api-default  →  mcp-default  →  System A (IBM i)
:8001  →  api-oss      →  mcp-oss      →  System B (IBM i)
:3000  →  ui (points to primary on :8000)
```

- **Per-system MCP server** — dedicated Node.js process with that system's IBM i credentials
- **Per-system AgentOS** — standard Ixora API with agents, teams, and workflows
- **Shared database** — all instances share one PostgreSQL for sessions, memory, and knowledge
- **Agent tagging** — each agent's ID and name include the system identifier (e.g., `ibmi-security-assistant--default`, "IBM i Security Agent (common1.iinthecloud.com)")

### Managing Systems

Systems are managed through the `ixora` CLI:

```bash
# Initial setup creates the primary system
ixora stack install

# Add more systems
ixora stack system add        # Interactive: hostname, credentials, agent profile
ixora stack system add        # Add as many as needed

# View configured systems
ixora stack system list

# Remove a system
ixora stack system remove <id>

# Restart to apply changes — compose auto-adapts to system count
ixora stack restart
```

When only one system is configured, Ixora generates a standard single-service compose. When two or more systems are configured, it generates per-system MCP and API services, each on its own port.

### System Identity

All registered components (agents, teams, and workflows) are tagged with their system identity via two environment variables set per container:

| Variable | Purpose | Example |
|----------|---------|---------|
| `IXORA_SYSTEM_ID` | Appended to component IDs | `default`, `oss` |
| `IXORA_SYSTEM_NAME` | Appended to component display names | `common1.iinthecloud.com` |

With `IXORA_SYSTEM_ID=oss` and `IXORA_SYSTEM_NAME=OSSBUILD.rzkh.de`:
- Agent ID: `ibmi-security-assistant--oss`
- Agent name: `IBM i Security Agent (OSSBUILD.rzkh.de)`
- Team ID: `ibmi-team--oss`
- Workflow ID: `security-assessment-v2--oss`

When these variables are unset (single-system mode), components use their canonical IDs and names with no suffix.

**Tagged components:**

| Component | Base ID | Type |
|-----------|---------|------|
| Security Assistant | `ibmi-security-assistant` | Agent |
| System Health | `ibmi-system-health` | Agent |
| Database Explorer | `ibmi-db-explorer` | Agent |
| DB Performance | `ibmi-db-performance` | Agent |
| Work Management | `ibmi-work-management` | Agent |
| System Configuration | `ibmi-system-config` | Agent |
| SQL Service Guide | `ibmi-sql-service-guide` | Agent |
| Knowledge Agent | `ibmi-knowledge-agent` | Agent |
| IBM i Team | `ibmi-team` | Team |
| Security Assessment | `security-assessment-v2` | Workflow |
| Security Analyst | `ibmi-security-analyst` | Workflow agent |
| Security Devil's Advocate | `ibmi-security-devils-advocate` | Workflow agent |

Inline workflow agents (researcher, re-scanner, synthesizer) are workflow-internal and don't need tagging — they have no persistent ID or session state.

### Credential Storage

System credentials are stored in `~/.ixora/.env` (chmod 600), never in config files:

```
# Primary system (from ixora install)
DB2i_HOST='common1.iinthecloud.com'
DB2i_USER='ashedivy'
DB2i_PASS='...'

# Additional systems (from ixora system add)
SYSTEM_OSS_HOST='OSSBUILD.rzkh.de'
SYSTEM_OSS_USER='githubadm'
SYSTEM_OSS_PASS='...'
```

The `ixora-systems.yaml` config file contains only non-sensitive data (system IDs, display names, agent selections).

### Known Limitations

- **UI connects to primary system only** — the carbon-ui on port 3000 points to `http://localhost:8000` (the primary system). To interact with other systems, use their API ports directly (e.g., `http://localhost:8001`) or the Agno UI at `os.agno.com` pointed at the desired port.
- **Port assignments are positional** — ports are assigned in order (8000, 8001, 8002...) based on system configuration order. Removing and re-adding systems changes port assignments. Don't hardcode ports in external load balancers.
- **The `default` system ID is reserved** — the primary system from `ixora install` always uses ID `default`. The `system add` command blocks this ID.

## A2A Interface

Ixora instances can expose A2A (Agent-to-Agent) protocol endpoints for interoperability with non-Agno frameworks (Google ADK, LangGraph, etc.).

```bash
# Enable on any instance
A2A_INTERFACE=true
```

This adds endpoints:
- `GET /a2a/agents/{id}/.well-known/agent-card.json` — agent discovery
- `POST /a2a/agents/{id}/v1/message:send` — synchronous message
- `POST /a2a/agents/{id}/v1/message:stream` — streaming message

A2A is for **inbound** calls from external platforms. Ixora's internal federation uses Agno's native `agentos` protocol.

## Gateway (Planned)

A federation gateway that sits in front of multiple Ixora instances and provides:

- **Unified endpoint** — single port for all systems
- **Namespaced agents** — each system's agents accessible through one API
- **Fleet teams** — auto-generated coordinator teams that fan out queries across systems and synthesize cross-system reports

### Architecture

```
os.agno.com  →  :8000 Fleet Gateway
                  ├── RemoteAgent → api-default:8000 (System A)
                  ├── RemoteAgent → api-oss:8000    (System B)
                  └── Fleet Teams (coordinate across systems)
```

### Key Components

| Component | Purpose |
|-----------|---------|
| `NamespacedRemoteAgent` | RemoteAgent subclass that decouples gateway-facing ID from remote routing ID |
| `FleetConfig` | YAML configuration defining instances and fleet team definitions |
| Fleet Teams | Team objects with callable members that create RemoteAgents per system |

### Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Gateway protocol | `agentos` (default) | Full feature support (sessions, streaming, knowledge) |
| Agent ID namespacing | `{agent_id}--{system_id}` | URL-safe, unique per system, does not break remote routing |
| Fleet team members | Callable returning RemoteAgents | Follows proven `multi_system_security.py` pattern |
| Per-system isolation | Separate Docker containers | Clean MCP credential isolation, no CORS issues |

### Relationship to Multi-System Security Team

The existing `multi_system_security.py` team and the fleet gateway solve different problems:

| Pattern | Scope | Mechanism |
|---------|-------|-----------|
| Multi-System Security Team | N systems through 1 instance | Per-request MCP token exchange, deep_copy agents |
| Multi-System Deployment | N instances, 1 per system | Separate containers with per-system MCP servers |
| Fleet Gateway (planned) | Unified access across N instances | RemoteAgent proxies + coordinator teams |

## Files

| File | Purpose |
|------|---------|
| `deploy/ixora.sh` | CLI with `system add/remove/list` and multi-system compose generation |
| `agents/config.py` | `system_agent_id()` and `system_agent_name()` helpers |
| `app/gateway.py` | Existing gateway entry point (agentos protocol) |
| `app/gateway_config.py` | Gateway YAML configuration loader |
| `docs/a2a-federation-review.md` | Original 3-track architecture review |
