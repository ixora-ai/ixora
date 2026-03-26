# A2A Federation: Architecture Review and 3-Track Plan

## Context

The original A2A federation plan proposed replacing Ixora's per-request multi-system auth chain with a simpler architecture: one Ixora instance per IBM i system, federated through a gateway. This review validated the plan against Agno's actual API surface and restructured the approach into 3 tracks.

---

## Key Findings

### Agno Has Two Remote Protocols

| Protocol | Default | Routing | Features | Requires `a2a_interface` |
|----------|---------|---------|----------|--------------------------|
| `agentos` | Yes | `agent_id` routes API calls | Full: sessions, streaming, knowledge filters | No |
| `a2a` | No | Embedded in `base_url` | Limited: no session state, no knowledge filters | Yes |

The documented gateway pattern uses `agentos` (default). A2A is for external interop (Google ADK, non-Agno frameworks).

### RemoteAgent Is Properly Typed in AgentOS

```python
# AgentOS constructor — RemoteAgent is in the union type
agents: Optional[List[Union[Agent, RemoteAgent]]] = None
teams: Optional[List[Union[Team, RemoteTeam]]] = None
```

No `# type: ignore` needed for `AgentOS.agents`.

### RemoteAgent Is NOT Typed in Team.members

```python
# Team constructor — RemoteAgent is absent
members: Union[List[Union[Agent, "Team"]], Callable[..., List]]
```

Fleet coordination (RemoteAgent as Team.members) is undocumented and needs proof-of-concept validation.

### A2A base_url Requires Full Path

```python
# agentos: root URL, agent_id routes
RemoteAgent(base_url="http://server:8000", agent_id="my-agent")

# a2a: full path in base_url, agent_id is metadata only
RemoteAgent(base_url="http://server:8000/a2a/agents/my-agent", agent_id="my-agent", protocol="a2a")
```

---

## 3-Track Architecture

### Track A: Gateway Proxy (agentos protocol)

The gateway registers `RemoteAgent` instances in `AgentOS.agents` using the default `agentos` protocol. The frontend talks to the gateway, which forwards requests to the correct remote instance.

```
Frontend ──► Gateway (AgentOS) ──agentos──► Instance A (AgentOS + IBM i)
                                ──agentos──► Instance B (AgentOS + IBM i)
```

- Each `RemoteAgent` uses `agent_id` for API routing on the remote
- The gateway has no IBM i credentials — it only proxies
- Config in `app/config/gateway.yaml` defines remotes and which agent_ids to proxy
- Follows Agno's documented gateway pattern exactly

### Track B: A2A External Interface

Enable `a2a_interface=True` on Ixora instances so external A2A clients can call in. This is additive and orthogonal to the gateway.

```
External A2A Client ──a2a──► Ixora Instance (a2a_interface=True)
```

- Controlled by `A2A_INTERFACE` env var
- Adds `/a2a/agents/{id}/v1/message:send` and `:stream` endpoints
- No changes to the gateway — this is instance-level

### Track C: Fleet Coordination (deferred)

Coordinated fan-out across instances (e.g., fleet security scans). Requires `RemoteAgent` as `Team.members`, which is not in Agno's type union.

**Deferred** pending a proof-of-concept that validates:
1. Can `RemoteAgent` be passed as `Team.members`?
2. Does the Team coordinator delegate to remote members correctly?
3. Does streaming work through the coordinator?

If POC fails, alternative: a local coordinator Agent that calls `RemoteAgent.arun()` directly via tools.

---

## Relationship to Existing Multi-System Support

These coexist — users choose the pattern that fits their deployment:

| Pattern | Use Case | Mechanism |
|---------|----------|-----------|
| `multi_system_security.py` | N systems through 1 instance | Per-request MCP token exchange, deep_copy agents |
| Gateway proxy (Track A) | N instances with 1 system each | RemoteAgent in AgentOS.agents, agentos protocol |
| Fleet teams (Track C) | Coordinated cross-instance scans | RemoteAgent as Team.members (pending POC) |

---

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Gateway protocol | `agentos` (default) | Documented pattern, full feature support, no `a2a_interface` needed |
| Agent namespacing | Deferred | `RemoteAgent.agent_id` is used for both gateway registration AND remote routing — prefixing breaks routing |
| Duplicate agent_ids | Error at startup | AgentOS's built-in `_raise_if_duplicate_ids()` catches this cleanly |
| Gateway DB | Shared PostgreSQL | AgentOS needs DB for sessions; shared is simpler |
| Gateway auth | API keys at gateway, no auth on internal instances | Standard edge-auth pattern |
| Fleet teams | Deferred to Track C | `Team.members` doesn't type RemoteAgent; needs POC |
