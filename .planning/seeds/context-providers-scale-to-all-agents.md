---
title: Scale Context Providers to All Ixora Agents
trigger_condition: System Health pilot lands and (a) latency stays under 2× the flat baseline, (b) token cost stays under 1.5×, (c) Railway/`LazyMCPTools` contextvar spike confirms per-user auth propagates through sub-agent runs
planted_date: 2026-05-04
---

# Scale Context Providers to All Ixora Agents

## When to Trigger

After the `260504-cpx` pilot (System Health) is merged AND:

- Q1 contextvar spike confirms `mcp_auth_token` reaches the sub-agent in
  Railway/multi-user mode (see `.planning/research/questions.md`).
- Q2 latency/cost measurement clears the threshold: <2× wall-clock,
  <1.5× tokens per representative turn.
- No regressions surfaced in normal local-mode usage on the pilot agent
  for at least one release cycle.

If any of those fail, **do not trigger** — fold the failure back into the
design (e.g. limit wrapping to read-heavy agents, or restructure
sub-agent instructions) rather than scale a busted pattern.

## Approach

Per-agent migrations, one PR each, smallest change first. Order by
toolset size (biggest surface wins go first) and team usage (test
agents that aren't on a team's critical path before agents that are):

1. `db_explorer` / `text2sql` — large MCP surface (`text2sql` toolset
   plus `CORE_SQL_TOOLS`), read-heavy, easy to validate.
2. `security` — distinct toolset, audit-style queries fit the
   query/answer shape well.
3. `work_management` — already domain-coherent, has substantial tooling.
4. `system_config`, `db_performance`, others — pick up tail.

Each migration follows the same shape as `system_health`:

- Replace `mcp_tools(...)` with
  `as_context_provider(mcp_tools(...), id=..., instructions=...)`.
- Move agent-specific workflow content from
  `agents/instructions/{AGENT_ID}.md` into the provider's
  `instructions=` kwarg. Caller's prompt keeps shared blocks
  (`GUARDRAILS`, `FORMATTING`) plus a tight pointer to the wrapped tool.
- Verify the team-member variant (`{agent}_team_member = ....deep_copy(...)`)
  still routes correctly through the team coordinator.
- Re-run the latency/cost measurement; record in the phase's SUMMARY.md.

## Open Design Questions to Revisit at Scale

- **Should `exa_tools()` get wrapped too?** Today the pattern is "one
  provider for IBM i, Exa stays flat." Once 3+ agents are wrapped,
  re-evaluate whether `as_context_provider(exa_tools(), id="web", ...)`
  is worth standardizing across agents that need web research.
- **Team coordinator surface.** Once members are wrapped, the team's
  `route` instructions reference each member's *role*, not its tools —
  but the coordinator may benefit from its own provider-wrapped MCP
  access if it ever needs to call tools directly. Decide based on
  observed usage.
- **Per-domain providers (option 3 from the original exploration)** — if
  multiple agents end up wrapping near-identical toolsets, a shared
  `query_health(question)` provider could replace per-agent providers.
  Defer until a duplication pattern emerges; YAGNI today.

## Out of Scope

- Custom MCP server registration UX (the helper already accepts any
  MCPTools, so adding a new server is "build the MCPTools, hand it to
  `as_context_provider`"). If new servers become common, address
  separately.
- Replacing the `tools/*.yaml → toolsets.json` pipeline. The provider
  pattern wraps the *output* of that pipeline; the pipeline itself stays.
