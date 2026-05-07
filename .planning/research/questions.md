# Open Research Questions

Open questions that need investigation before or during implementation work.
Each entry: question, why it matters, how to answer it.

---

## MCP Context Providers

### Q1: Does `mcp_auth_token` contextvar propagate through an agno sub-agent's `arun()` into a wrapped `LazyMCPTools.connect()` call?

**Why it matters:** Railway/multi-user mode (`MCP_AUTH_MODE=ibmi`) depends on
`auth/middleware.py` setting the contextvar before each request. If the sub-agent
spawned by `ContextProvider` runs in a forked asyncio task (e.g. via
`asyncio.create_task` without context copy, or `to_thread`), the contextvar will
read empty inside `LazyMCPTools._get_auth_headers()` and the per-user MCP
connection will either fail or — worse — silently use the wrong identity.

**How to answer:** 30-line spike. Construct `as_context_provider` around a
mock `LazyMCPTools` whose `_get_auth_headers()` records what it sees. Wrap
the call site in `mcp_auth_token.set("test-token-123")`. Run the sub-agent
via `provider.aquery("ping")`. Assert the recorded headers contain
`test-token-123`.

**Owner:** Phase `260504-cpx` (MCP context provider for system health).

**Status:** Open.

---

### Q2: What is the actual latency / token-cost delta of wrapping `system_health`'s toolset behind a sub-agent vs. the current flat surface?

**Why it matters:** The pattern adds one LLM round trip per wrapped tool call
(caller → query_<id> → sub-agent picks tool → sub-agent synthesizes →
caller synthesizes). Default Haiku sub-agent keeps dollar cost cheap, but
real-world latency on `claude-sonnet-4-6` caller + `claude-haiku-4-5`
sub-agent is the number that decides whether the pattern is worth scaling.

**How to answer:** After pilot lands, run a representative system_health
prompt ("full system health check — CPU, memory, top jobs") through both
flat and wrapped paths. Capture wall-clock latency, total tokens, and total
$ spend per turn. Compare. Threshold for "good enough to scale": <2× latency,
<1.5× cost.

**Owner:** Phase `260504-cpx` (measurement tasks at end of plan).

**Status:** Open.

---

### Q3: How does the context-provider pattern interact with `Agent.deep_copy()` for team-member variants?

**Why it matters:** `system_health_team_member = system_health_agent.deep_copy(...)`
swaps model and clears the id. The team coordinator routes to this copy. If
the deep-copied agent's tools list contains `query_ibmi_health` (the wrapped
tool), does that tool reference the *same* sub-agent instance as the
standalone agent (shared sub-agent), or does deep_copy clone the provider
too (independent sub-agent per copy)? Shared is fine in local mode; in
Railway mode it could cross-contaminate per-user MCP sessions.

**How to answer:** Read agno's `Agent.deep_copy()` implementation; trace
whether `tools` are deep-copied or shared by reference. Then write a small
assertion test that constructs a provider, deep-copies the agent, and
checks `id(provider._agent)` from both copies.

**Owner:** Phase `260504-cpx` (call out as plan deviation if shared-state
turns out to be wrong; otherwise document and move on).

**Status:** Open.

---
