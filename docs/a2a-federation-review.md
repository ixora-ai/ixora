# Review: A2A Federation Spec for Multi-System IBM i

## Context

The A2A federation plan proposes replacing Ixora's complex per-request multi-system auth chain (12 files, ~2,656 LOC across middleware, token exchange, encryption, LazyMCPTools, context variables) with a simpler architecture: one Ixora instance per IBM i system, federated through an A2A gateway using Agno's built-in `RemoteAgent`/`RemoteTeam` classes. This review validates the plan against the actual codebase and Agno framework capabilities.

---

## Verdict: Architecturally Sound, Needs Tightening

The core idea is strong and well-aligned with the codebase. The main issues are: (1) unverified Agno API assumptions that should be gated, (2) CLI tooling that's overscoped for this spec, and (3) several gaps around session/memory, streaming, and MCP server topology.

---

## Technical Accuracy

### Confirmed Correct

- **`a2a_interface=True`** is a real, documented AgentOS parameter (agno v2.5.9)
- **`RemoteAgent` and `RemoteTeam`** exist in the installed agno package
- **A2A endpoints** (`/a2a/agents/{id}/v1/message:send` and `:stream`) are real
- **Auth complexity characterization** is accurate (actually understated — 12 files, not 8+)
- **`create_agent_os()` change** is indeed minimal — one kwarg addition to `app/factory.py:101-111`
- **Deployment profiles** (full, security, sql-services, knowledge) exist and work as described

### Unverified — Must Be Proven Before Implementation

- **`RemoteAgent` constructor signature** — the plan assumes `RemoteAgent(base_url=..., agent_id=..., protocol="a2a")` but the exact API hasn't been verified against the installed package
- **Streaming through `RemoteAgent`** — does it proxy streamed tokens end-to-end, or only support sync message-send?
- **Agent card discovery** — does `a2a_interface=True` auto-serve `/.well-known/agent.json`?
- **`RemoteAgent` as team member** — does Agno's Team coordinator handle remote members transparently (tool calls, memory, delegation)?

**Recommendation: Add a Phase 0 proof-of-concept** (standalone script, two AgentOS instances, RemoteAgent calling between them) to gate the entire plan.

---

## Architecture Fit

### multi_main.py: Complement, Not Conflict

The plan should explicitly clarify the relationship:

- **`multi_main.py`** = multiple deployment profiles in one process, sub-path routing (`/full`, `/security`). Monolithic multi-tenant.
- **A2A gateway** = federated instances across separate processes/hosts via A2A protocol. Distributed.

These complement each other. An individual A2A node could itself be a `multi_main.py` deployment. The plan should state this clearly.

### Gateway Entry Point Follows Existing Patterns

The proposed `app/gateway.py` fits naturally as a third entry point alongside `app/main.py` (single) and `app/multi_main.py` (multi). It should follow the same structure: parent FastAPI app with middleware, then build AgentOS with remote members.

### Registry Stays Local

The component registry (`app/registry.py`) is a static dict mapping agent IDs to module paths. The gateway should NOT modify the registry — `RemoteAgent` references are gateway-level concepts, not registry-level. The plan should clarify this boundary.

---

## Gaps That Need Addressing

### 1. Session and Memory Continuity

The ibmi_team uses `enable_agentic_memory=True`. When the gateway delegates to a remote instance via A2A, where does session memory accumulate — on the remote instance or the gateway? The plan is silent on this. **Recommendation**: State that session/memory remain instance-local in initial phases, with cross-instance memory sync as a future consideration.

### 2. Streaming End-to-End

If `RemoteAgent` doesn't proxy streaming tokens, the user experience degrades significantly for team coordination scenarios (gateway coordinator makes sequential A2A calls). This must be verified in Phase 0.

### 3. Error Propagation and Partial Failure

The existing `multi_system_security.py` handles partial failure (skips connections where token acquisition fails). The plan's fleet teams need equivalent resilience: timeouts per remote agent, graceful degradation when an instance is down, health checking. None of this is specified.

### 4. MCP Server Topology

The plan says each instance uses "static .env credentials" but doesn't address MCP server topology. Each instance needs its own `ibmi-mcp-server` container (or an MCP server that routes by credentials). The Docker Compose gets significantly more complex with N instances each having their own MCP server. The plan's Compose example omits this.

### 5. Auth at the Gateway Level

The plan's Open Question #3 should be answered in the spec: **yes, the gateway needs its own auth layer**. API keys at the gateway, no auth on internal-network instances. This is the standard edge-auth pattern and should be the default recommendation, not an open question.

---

## Scope Concerns

### CLI Tooling: Remove from This Spec

The CLI section (`ixora init`, `instance add`, `fleet` commands, `~/.ixora/` config directory, interactive wizard) is roughly 40% of the plan's content but is implementation convenience, not architecture. It belongs in a separate implementation plan.

The A2A federation spec should cover: (1) how to enable A2A on an instance, (2) how the gateway discovers and communicates with instances, (3) how fleet teams are composed from remote agents. CLI tooling is Phase 4+ at most.

### Namespacing: Defer

Agent namespacing (system-prefix like `production-ibmi-sql-services`) adds complexity without clear benefit initially. The gateway config maps `instance_url + agent_id` pairs — it already knows which instance owns which agent. Namespacing only matters with a global agent registry, which isn't proposed. Defer to a later phase.

### Auth Simplification (Phase 5): Separate Concern

Deprecating the auth subsystem is a separate decision from enabling A2A federation. The A2A spec should be neutral about auth — it works regardless of whether instances use `AUTH_ENABLED=false` or full `MCP_AUTH_MODE=ibmi`. Remove Phase 5 from this spec.

---

## Recommended Changes to the Plan

### R1: Add Phase 0 — Proof of Concept (Gate)

Before any code changes, verify Agno's A2A API surface with a standalone script:

- Two AgentOS instances with `a2a_interface=True`
- `RemoteAgent` calling from one to the other
- Verify: streaming, error handling, constructor signature
- If this fails, the entire plan needs redesign

### R2: Modify factory.py with a New Parameter

Add `a2a_interface: bool = False` to `create_agent_os()` signature. Don't read env vars in `main.py` and pass them ad-hoc — keep the factory as the single configuration point:

```python
def create_agent_os(*, ..., a2a_interface: bool = False):
    ...
    kwargs["a2a_interface"] = a2a_interface
```

### R3: Gateway as a Docker Compose Profile

Follow existing patterns (`multi`, `rag`, `auth`):

```yaml
agentos-gateway:
  profiles: ["gateway"]
```

Not a separate compose file.

### R4: Explicitly Address MCP Server Topology

Each federated instance needs its own MCP server. The plan's Compose example should show this:

```yaml
ixora-prod-mcp:
  image: ghcr.io/ibmi-agi/ibmi-mcp-server
  environment:
    DB2i_HOST: ibmi-prod.example.com
ixora-prod:
  environment:
    MCP_URL: http://ixora-prod-mcp:3010/mcp
```

### R5: Document the multi_system_security.py Migration Path

Explicitly state these coexist:

- `multi_system_security.py` handles "N systems through 1 instance" (existing auth chain)
- Fleet teams handle "N instances with 1 system each" (A2A federation)
- Migration is optional; users choose the pattern that fits their deployment

### R6: Answer Open Questions in the Spec

- **Shared vs per-instance DB**: Recommend shared initially (simpler), per-instance for production isolation. State this, don't leave it open.
- **Gateway auth**: Edge auth at gateway, no auth on internal instances. Standard pattern.
- **Knowledge agent placement**: Gateway (it doesn't need IBM i access). State this definitively.
- **Auto-discovery**: Static config initially. K8s discovery is a future enhancement, not part of this spec.

---

## Revised Phased Approach

| Phase | Scope | Risk | Files Changed |
|-------|-------|------|---------------|
| **0: Verify** | Standalone A2A proof-of-concept | Gate for entire plan | None (scratch script) |
| **1: Enable A2A** | Add `a2a_interface` param to factory, env var support | Minimal, backwards compatible | `app/factory.py`, `app/main.py`, `app/instances.py` |
| **2: Gateway** | New entry point, gateway config loader, RemoteAgent wiring | Medium, new code only | New: `app/gateway.py`, `app/config/gateway.yaml`. Modified: `compose.yaml` |
| **3: Fleet Teams** | Fleet security + query teams using RemoteAgent members | Medium, new team definitions | New: `teams/fleet_security.py`. Reference: `teams/multi_system_security.py` |
| **4: Tooling** | CLI, Compose generation, health monitoring | Low priority, separate spec | Out of scope for this spec |

**Dropped from original**: CLI tooling (overscoped), auth simplification (separate concern), namespacing (premature).

---

## Verification Plan

1. **Phase 0**: Run the proof-of-concept script — confirm RemoteAgent works with streaming, confirm agent cards are discoverable
2. **Phase 1**: Start Ixora with `A2A_INTERFACE=true`, hit `/a2a/agents/ibmi-sql-services/v1/message:send` with a test payload, confirm response
3. **Phase 2**: Start gateway + 2 instances via Docker Compose `gateway` profile, send a request to the gateway, confirm it delegates to the correct remote instance and returns the response
4. **Phase 3**: Send a fleet security scan request to the gateway's fleet team, confirm it fans out to all instances and aggregates results, including when one instance is down (partial failure)
