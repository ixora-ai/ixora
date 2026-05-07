---
title: MCP Context Provider Design for Ixora
date: 2026-05-04
context: Pattern for collapsing per-agent MCP toolset bundles into a single sub-agent-backed `query_<id>` tool to reduce calling-agent context surface
---

# MCP Context Provider Design

## Problem

Ixora agents already scope their MCP tool exposure via toolset YAML
(`mcp_tools(["performance", "daily_health"], include_tools=CORE_SQL_TOOLS, ...)`).
Even so, individual agents end up with 15–20 flat MCP tool schemas in their
prompt context, plus secondary kits (`exa_tools()`, etc). The surface is
expanding as toolsets grow, and the schemas live in every turn's input
context — pure overhead per call.

Goal: hide a toolset bundle behind a single `query_<id>(question)` tool whose
sub-agent owns the bundle. The calling agent sees one tool; the sub-agent's
prompt carries both the tool catalog (auto-built from `list_tools()`) and the
domain workflow (carried explicitly by the developer). Same pattern works for
any MCP server (IBM i, Exa, future custom) and is opt-in per toolkit so a
developer can mix wrapped + flat tools on one agent.

## What We're Borrowing From Agno

`agno.context.ContextProvider` (`libs/agno/agno/context/provider.py` in agno-dev)
ships the abstraction:

- Provider exposes `aquery(question) -> Answer` and `get_tools()` (returns
  `[query_<id>]`).
- Default tool routes through a sub-agent, built lazily.
- `instructions()` returns a short caller-side hint; constructor
  `*_instructions=` kwargs carry the sub-agent's playbook.
- `_run_kwargs_for_sub_agent(run_context)` forwards `user_id`, `session_id`,
  `metadata`, `dependencies` from caller to sub-agent.
- `asetup()` / `aclose()` are explicit lifecycle hooks for providers that
  hold async resources (MCP sessions). MCP SDK is anyio-strict — cancel
  scopes must exit on the task that entered them.

Agno's stock `MCPContextProvider` wraps **one MCP server** and connects to it
itself. Ixora has **one MCP server with N filtered toolsets**, and the
existing `mcp_tools()` factory already builds the right `MCPTools` /
`LazyMCPTools` instance with `include_tools=[...]`. So we don't inherit
`MCPContextProvider`; we subclass `ContextProvider` directly and reuse the
MCPTools instance produced by `mcp_tools()`.

## Architecture Decisions

### Two API surfaces, both kept

- `mcp_tools(...)` and `exa_tools()` stay as-is — return flat MCPTools.
  Existing agents and direct-flat use keep working.
- New helper `as_context_provider(tools, *, id, instructions, model=None,
  name=None) -> ContextProvider` wraps any toolkit (or list of toolkits)
  in a provider. Generic — works for IBM i MCP, Exa MCP, or any future
  MCP server. Developer opts in per toolkit per agent.

### Per-agent bundle granularity

Each agent's full toolset bundle (e.g. `performance + daily_health +
CORE_SQL_TOOLS` for system_health) becomes one provider with one
`query_ibmi_health(question)` tool. Not per-toolset, not whole-server —
matches how agents already think about their tool scope.

### Two instruction surfaces

1. **Caller hint** — `provider.instructions()` returns a one-liner the
   calling agent's prompt includes: "call `query_ibmi_health(question)`
   for IBM i performance/health questions."
2. **Sub-agent playbook** — `instructions=` kwarg on `as_context_provider`
   becomes the sub-agent's system prompt. This is where the existing
   `agents/instructions/{AGENT_ID}.md` body largely moves: domain rules,
   SQL policy, workflow patterns. Shared blocks (`GUARDRAILS`, `FORMATTING`)
   stay on the caller — the sub-agent inherits them via the answer it
   returns.

### Local vs Railway both work, no extra plumbing

- **Local (`MCP_AUTH_MODE != "ibmi"`, dominant case)** — `mcp_tools()`
  returns a regular `MCPTools` with one persistent connection. Provider
  asetup connects once at app startup; sub-agent reuses across requests.
- **Railway (`MCP_AUTH_MODE == "ibmi"`)** — `mcp_tools()` returns
  `LazyMCPTools` with `refresh_connection=True` and
  `header_provider=mcp_header_provider`. Per-request reconnect already
  reads `mcp_auth_token` contextvar at connect time. Sub-agent's
  `arun()` runs in the **same asyncio task** as the caller's run, so
  contextvars propagate naturally. **Verification spike still required**
  (see research questions) before claiming this works end-to-end.

### Lifecycle ownership

Provider implements `asetup()` / `aclose()`; both proxy to the wrapped
MCPTools. Wired into the FastAPI/AgentOS lifespan in `app/factory.py` so
the MCP session is owned by the lifespan task (anyio cancel-scope safety).
For LazyMCPTools the asetup is a no-op connect (no headers yet); per-request
connect happens when the first tool call lands.

## Cost Tradeoff (Acknowledged)

Each wrapped call adds one extra LLM round trip (caller picks
`query_<id>` → sub-agent picks underlying tool → sub-agent synthesizes →
caller synthesizes). Sub-agent uses Haiku by default → small dollar cost,
~1–2s added latency per turn. Acceptable for the surface-reduction win;
to be measured on the system_health pilot before generalizing.

## Pilot Scope

System Health agent only. Other agents stay flat for now.

- Migrate `agents/system_health.py` to wrap its MCP toolset bundle behind
  `as_context_provider`. Keep `exa_tools()` flat to demonstrate mix-and-match.
- Split `agents/instructions/ibmi-system-health.md` content between caller
  prompt (thin: shared blocks + "call query_ibmi_health for X") and
  sub-agent prompt (thick: domain rules, SQL policy, workflow).
- Validate end-to-end: `python -m agents.system_health` returns sensible
  health check; tool count on caller drops from ~17 to ~1 + Exa's flat tools.

Scaling to other agents is **out of scope** for this iteration — see
`.planning/seeds/context-providers-scale-to-all-agents.md` for the
trigger conditions and follow-up plan.

## References

- Bedi blog: https://www.ashpreetbedi.com/context-providers
- Agno cookbook: `agno-dev/agno/cookbook/12_context/` (especially
  `06_mcp_server.py`, `10_custom_provider.py`, `08_multi_provider.py`)
- Agno provider base: `agno-dev/agno/libs/agno/agno/context/provider.py`
- Agno MCP provider: `agno-dev/agno/libs/agno/agno/context/mcp/provider.py`
- Existing Ixora factory: `agents/utils/toolsets.py:87` (`mcp_tools`)
- Existing lazy auth path: `agents/utils/lazy_mcp.py`, `auth/mcp_tokens.py`
