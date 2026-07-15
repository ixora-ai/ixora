# Teams

## Architecture

Teams use Agno's `TeamMode.coordinate` — a leader model triages requests to specialist agents and synthesizes cross-domain responses.

```
                        +---------------------+
                        |     IBM i Team      |
                        |    (Coordinator)    |
                        | Inherits base model |
                        +---------------------+
                       /       |         |     \
        +-----------+ +----------+ +-----------+ +-----------+
        |  IBM i    | | Security | | Sys Admin | | Knowledge |
        |  Agent    | | Agent    | | Agent     | | Agent     |
        +-----------+ +----------+ +-----------+ +-----------+
```

## Team Inventory

<!-- When adding a new team, add a row here and a detail section below. -->

| Team ID | Name | File | Members | Deployed |
|---------|------|------|---------|----------|
| `ibmi-team` | IBM i Team | `teams/ibmi_team.py` | IBM i Agent, Security, Sys Admin, Knowledge | Yes (`ibmi-core` pack) |
| `multi-system-security` | Multi-System Security | `teams/multi_system_security.py` | Dynamic (one Security Agent per connected system) | No (commented out of the `ibmi-core` catalog) |

### IBM i Team

The primary team. Routes requests to the right specialist based on domain.

| Setting | Value |
|---------|-------|
| File | `teams/ibmi_team.py` |
| Leader Model | Inherits the base model by default, resolved via `get_model(agent_id=TEAM_ID, leader=True)`. Override with `IXORA_LEADER_MODEL` or a per-agent `leader_model` key in `agent_models.yaml`. |
| Member Model | Inherits the base model by default. Override with `IXORA_TEAM_MODEL` or a per-agent `team_model` key in `agent_models.yaml`. |
| Mode | `TeamMode.coordinate` |
| Storage | PostgreSQL |
| Learning | Full team learning suite |

**Routing rules** (mirrors the leader instructions in `teams/ibmi_team.py`):
- Security posture / authorities / compliance / attack vectors → Security Agent
- Jobs, job logs, performance, PTFs, CVE assessment → Sys Admin Agent
- Pure documentation lookups ("what is X?" with no SQL needed) → Knowledge Agent
- Everything else IBM i (SQL, CL, schema, mixed docs+queries) → IBM i Agent
- Cross-domain requests → multiple specialists, synthesized response

### Multi-System Security Team

**Not currently deployed** — its catalog entry in `app/packs/catalog/ibmi_core.py` is commented out; the module is kept in-tree for `ibmi`-auth-mode deployments. Fans out security investigations across ALL connected IBM i systems in parallel. Uses a callable member factory (`_build_members`) that creates one Security Agent per registered connection at invocation time.

| Setting | Value |
|---------|-------|
| File | `teams/multi_system_security.py` |
| Mode | `TeamMode.coordinate` |
| Auth | Requires `MCP_AUTH_MODE=ibmi` and registered connections |

**How it works:**
1. At invocation, reads `current_api_key_id` from auth context
2. Queries registered IBM i connections for that API key
3. Acquires per-system MCP Bearer tokens via RSA+AES encrypted exchange
4. Creates one Security Agent per system with isolated MCP tools
5. Leader coordinates parallel investigation and synthesizes findings

## The `deep_copy` Pattern

Each agent module builds its team-member variant from the main agent using `Agent.deep_copy()` (see `docs/agents.md` for the two-variant pattern):

```python
sysadmin_team_member = sysadmin_agent.deep_copy(
    update={
        "model": team_model,   # inherits the base model unless overridden
        "role": DESCRIPTION,   # role shown to the leader for routing
        "id": None,            # prevents registration conflicts
    }
)
```

This ensures team members inherit all tools, instructions, and configuration while swapping the model. Changes to the main agent automatically propagate. Tool confirmations (HITL) are enforced at the IBM i toolkit layer, so the copies keep the same confirmation behavior as the main agents.

## Adding a New Team

1. Create `teams/new_team.py` with `TEAM_ID`, `NAME`, `DESCRIPTION` constants
2. Define members using `deep_copy()` from existing agents
3. Register in the component registry under `app/packs/` — add a team entry to the appropriate catalog module (`app/packs/catalog/`), copying the shape of an existing team entry
4. Add a row to the inventory table above and a detail section
