# Feature Landscape — v1.1 Agent Design Experimentation

**Domain:** CLI-based agent experimentation sandbox for IBM i
**Researched:** 2026-04-13
**Project context:** R&D milestone, not feature delivery. Goal: make iteration fast on IBMiShell + skills + harness composition. System Health is the sandbox; the rest of Ixora's agents stay on the current MCP architecture until v1.2+.
**Driving issue:** [ibmi-agi/ixora#87 — Seeing Like an IBM i Agent](https://github.com/ibmi-agi/ixora/issues/87)
**Reference philosophy:** [Seeing Like an Agent](https://claude.com/blog/seeing-like-an-agent), Thariq Shihipar, Anthropic, April 2026

---

## Background: The Skills Revolution Is Real and Standardized

Before jumping to features, the strategic context the user asked about:

**Skills are now an open standard.** Anthropic released the Agent Skills format (`SKILL.md` + YAML frontmatter + bundled resources + progressive disclosure) on **2025-12-18**. Within weeks it was adopted by:

| Platform | Adoption | Source |
|---|---|---|
| Claude Code, Claude.ai, Claude API | First-class via `~/.claude/skills/` and `.claude/skills/` | [Claude Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) |
| OpenAI Codex CLI + ChatGPT | Native integration | [SwirlAI analysis](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure) |
| Google Gemini CLI | Native integration | [SwirlAI analysis](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure) |
| GitHub Copilot | Launched same day as standard | [SwirlAI analysis](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure) |
| Cursor | Skills + Rules side-by-side | [Cursor agent best practices](https://cursor.com/blog/agent-best-practices) |
| Microsoft Agent Framework | Code skills, script execution, approval | [DevBlogs](https://devblogs.microsoft.com/agent-framework/whats-new-in-agent-skills-code-skills-script-execution-and-approval-for-python/) |
| Spring AI | Agent Skills as agentic pattern | [Spring blog](https://spring.io/blog/2026/01/13/spring-ai-generic-agent-skills/) |
| Agno (Ixora's framework) | Native `agno.skills.LocalSkills` | [Agno docs](https://docs.agno.com/skills/creating-skills) |

Ixora is already using Agno's native `LocalSkills` in `agents/system_health.py` — the import is `from agno.skills import LocalSkills, Skills`. This means **the platform foundation is already aligned with the standard**. v1.1 doesn't need to invent skill machinery; it needs to use it well.

**The composition model is also standardized.** Across all the above platforms, the same three-layer architecture appears:

1. **Discovery layer** — name + description in YAML frontmatter, ~80 tokens per skill, always loaded ([Anthropic docs](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview))
2. **Activation layer** — full `SKILL.md` body (median ~2,000 tokens, target <500 lines), loaded when the agent decides the skill applies
3. **Execution layer** — bundled scripts, references, assets, loaded only when needed

This is exactly the model in issue #87. Ixora's job in v1.1 is not to validate that the model works — it's validated by the entire industry. Ixora's job is to **build the iteration infrastructure that makes it cheap to test variations on it**.

**What "Seeing Like an Agent" actually says.** Three operational claims worth quoting before listing features ([Claude Code blog](https://claude.com/blog/seeing-like-an-agent)):

1. **"The bar to add a new tool is high, because this gives the model one more option to think about."** Claude Code stays at ~20 tools by deliberately rejecting additions and using subagents instead.
2. **"Even the best designed tool doesn't work if Claude doesn't understand how to call it."** Three iterations on `AskUserQuestion` failed before they recognized the discoverability problem.
3. **"As model capabilities increase, the tools that your models once needed might now be constraining them."** They retired the todos system because better models found it limiting. Tools must be revisited as models improve.

The lesson for Ixora: **the iteration infrastructure matters more than the initial design choices**. Build the harness so that any tool/skill/instruction change can be tested quickly against canonical questions with side-by-side comparison.

---

## P1 — Iteration Unblockers

These are the minimum features without which the v1.1 milestone cannot move fast. Everything in P1 should be built first; nothing should ship to v1.2 until P1 is in place.

### IBMiShell primitive expansion (7 → ~12 tools)

| Feature | Why Expected | Complexity | Dependencies |
|---|---|---|---|
| `run_cl` primitive | Agent builder uses 7 tools today and they're all SQL-flavored. CL commands are a first-class IBM i interface; can't have a "shell" without them. Issue #87 explicitly lists this. | Hours (1-2). Wraps `ibmi cmd` if it exists, otherwise `subprocess.run("system <CL>")`. Must require confirmation for write CLs. | Existing `IBMiCLITools` class. CLI binary must support CL execution; check `ibmi --help`. |
| `run_pase` primitive | PASE shell is the third leg of the IBM i shell tripod (SQL, CL, PASE). Without it, agents can't read IFS files, run shell utilities, or invoke `qsh` scripts. | Hours (1-2). Wraps `ibmi pase` or shells out via `system QSH CMD()`. Read-only by default; write operations require confirmation. | Same as above. |
| `discover_services` primitive | Progressive disclosure cornerstone. Queries `QSYS2.SERVICES_INFO` to find capabilities the skills don't know about. Already in the issue #87 toolkit list. | Hours (2-3). Single SQL query against `QSYS2.SERVICES_INFO`, returning `SERVICE_NAME`, `SERVICE_SCHEMA_NAME`, `SERVICE_CATEGORY`, `EXAMPLE`, `DESCRIPTION`. Add an optional `category` filter parameter. | `run_sql` already exists. Pure thin wrapper. |
| `list_tools` primitive | Discoverability for the agent's *own* toolkit and its YAML user tools. Equivalent to `Glob "tools/*.yaml"` in Claude Code's primitives. Without it the agent doesn't know what skill scripts or YAML tools exist. | Hours (1). Scans `USER_TOOLS_DIR` and skill `scripts/` directories, returns names + descriptions. | Existing `USER_TOOLS_DIR` constant. |
| Self-describing tool listing in `IBMiCLITools.__init__` | Agno's tool listing already exposes docstrings to the model. Verify all 12 tools have rich docstrings answering: what does it do, what does it return, when to use vs. siblings, gotchas. | Hours (2-3). Mostly editing existing docstrings against the [AGENT_DESIGN.md tool description quality bar](docs/AGENT_DESIGN.md). | Nothing — pure docstring work. |

**Definition of done:** running `agents.system_health.system_health_agent.print_response("What tools do you have access to?")` lists all 12 tools with descriptions and the agent can pick the right one for a question without prompting. Side note: this is also what `agents.agent_builder` already does — copy that pattern.

**Anti-feature:** do **not** add `read_file`, `write_file`, `glob`, or other Claude-Code-style filesystem primitives unless an experiment proves the agent needs them. The IBMiShell is shaped like a database shell, not a coding shell. The whole point of "meet the model where its fluency lives" is that for IBM i the fluency is SQL, not files.

### CLI config integration (project-scoped IBM i config)

| Feature | Why Expected | Complexity | Dependencies |
|---|---|---|---|
| Read `~/.ibmi/config.yaml` and `DB2i_*` env vars in `IBMiCLITools._run_cli` | Agent builder works against a single CLI-configured system today. To experiment against real systems without docker round-trips, the sandbox needs to inherit whatever the developer's `ibmi` CLI is pointed at. PROJECT.md explicitly calls this out. | Hours (3-4). Read precedence: `IBMI_SYSTEM` env var → `~/.ibmi/config.yaml` `default_system` → fall back to default. Pass `--system <name>` to CLI calls. | `ibmi` CLI's existing config system. Must verify the CLI accepts a `--system` flag. |
| `IBMI_SYSTEM` env override for tests | Lets the test harness pin a specific system per fixture run. | Hours (1). Just an env var read in `_run_cli`. | Above. |
| `--no-confirm` env or flag for non-interactive runs | The default `requires_confirmation_tools=["run_sql"]` blocks the eval harness. Need a switch that auto-confirms for fixture runs (sandbox systems only). | Hours (2). Honor `IXORA_AGENT_AUTOCONFIRM=1` in the toolkit. Document loudly that this disables a safety net. | Existing confirmation infrastructure. |

**Anti-feature:** do **not** wire the existing `ConnectionsService` / per-request MCP credential pipeline into CLI agents. PROJECT.md already deferred this. The CLI agents run as the developer's identity, single-system. Trying to bridge ConnectionsService into the CLI path adds days of work for zero R&D value.

### Experimentation harness (the core P1 deliverable)

This is the feature the milestone hinges on. It mirrors Anthropic's own [`skill-creator`](https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md) workflow, which is the canonical reference implementation for fast skill iteration.

| Feature | Why Expected | Complexity | Dependencies |
|---|---|---|---|
| **Fixture set format** — JSONL of canonical IBM i questions with metadata | All fast-iteration patterns (Anthropic skill-creator, [LangChain DeepAgents evals](https://blog.langchain.com/how-we-build-evals-for-deep-agents/), [Anthropic eval guidance](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)) start with 20-50 fixture questions sourced from real failures. Without a canonical set, "did this change help?" is unanswerable. | Hours (2-3). JSONL with `id`, `prompt`, `category` (health, security, perf, etc.), `expected_topic`, optional `should_call_tools`, optional `should_emit_sql_pattern` regex, optional `notes`. Start with 20 questions for System Health. | None. Pure file. |
| **Variant runner** — same fixture against N agent variants, capture trajectory | The skill-creator workflow runs `with_skill` and `without_skill` (or `old_skill`) **simultaneously** then compares. This is the single most important feature for fast iteration. Without it, iteration is "edit, manually run, vibe-check, forget what the previous output looked like." | Days (1-2). Python script: load fixtures, instantiate N variants of the agent, run each fixture against each variant in parallel, write per-variant `runs/<variant>/<fixture-id>/{trajectory.json, response.md, timing.json}`. Each variant is just a Python factory function returning an `Agent`. | Agno `Agent.arun` exists. Agno already exposes message history per run. Use `asyncio.gather` for parallelism. |
| **Trajectory capture** — full tool calls, SQL emitted, token counts, latency | LangSmith, agentevals, [agent-eval-harness](https://github.com/plaited/agent-eval-harness), and [Anthropic's eval guidance](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) all converge on trajectory as the unit of analysis. The final answer is necessary but not sufficient — what matters for "is the new design better" is *what the agent did*. | Days (1). Pull `RunResponse.messages` from Agno, walk it for tool calls, extract SQL strings from `run_sql` arguments, count tokens, time each call. Serialize to a stable JSON schema. | Agno `RunResponse` already has all this. |
| **Side-by-side diff viewer** — one HTML page comparing variants on the same fixture | Anthropic's skill-creator literally launches an HTML viewer (`generate_review.py`) for blind comparison. This is the difference between "I think the new version is better" and "the new version is 30% fewer tool calls and answers the question 40% of the time the old one missed." | Days (2-3). Single static HTML generator: per fixture, render variant columns side-by-side with trajectory, SQL emitted, tokens, latency, final response. Color-code differences. Run as `python -m experiments.viewer runs/<run-id>/`. | Trajectory capture above. Use Jinja2 (already a transitive dep). |
| **Aggregate metrics report** — per-variant pass rate, mean tokens, mean latency, mean tool calls | Same source: skill-creator's `aggregate_benchmark` script, [DeepAgents efficiency metrics](https://blog.langchain.com/how-we-build-evals-for-deep-agents/) (step ratio, tool-call ratio, latency ratio). Without aggregates you can't see whether a change helps overall, only whether it helps a single fixture. | Hours (4-6). Walk variant runs, compute mean/median/stddev per metric, write `benchmark.json` and `benchmark.md`. | Trajectory capture. |
| **Findings log** — append-only `.planning/experiments/log.md` | "Lightweight experiment log driving v1.2 decisions" is in PROJECT.md as a target feature. Captures what was tried, what worked, what didn't, and why. The whole point of the R&D milestone is to produce a defensible v1.2 plan. | Hours (1). Markdown convention, no tooling. Each experiment gets a heading, a hypothesis, a result, a takeaway. | None. |

**The shape of the harness in concrete terms.** A developer sits down to test a new health-check skill. The flow should be:

```bash
# 1. Edit the skill
$ vim skills/health-check/SKILL.md

# 2. Run the same 20 fixtures against the old + new variants
$ uv run python -m experiments.run \
    --variants health-baseline,health-with-new-skill \
    --fixtures fixtures/system_health.jsonl

# 3. Open the diff viewer
$ uv run python -m experiments.view runs/2026-04-13-1405/

# 4. Read the aggregate report
$ cat runs/2026-04-13-1405/benchmark.md

# 5. Append a finding
$ vim .planning/experiments/log.md
```

Total time from edit to insight: under 2 minutes for 20 fixtures. That's the bar. Anything slower kills R&D throughput.

### Skill hot-reload from disk

| Feature | Why Expected | Complexity | Dependencies |
|---|---|---|---|
| Per-run skill loading from disk (no agent restart) | Agno's `LocalSkills` reads from disk at agent instantiation. The variant runner instantiates a fresh agent per run, so this is "free" — but it must be verified. The flow is: edit `SKILL.md`, kick off the harness, agent picks up new file. | Hours (1). Verify that `Skills(loaders=[LocalSkills(path)])` re-reads on each `Agent(...)` instantiation. If it caches, force a fresh load per variant run. | Existing Agno skills support. |

**This is intentionally not a "live FastAPI hot-reload" feature.** PROJECT.md says "Restart Docker after code changes — uvicorn reload is unreliable for new files." Don't fight that for v1.1. The CLI experimentation path (`uv run python -m experiments.run`) bypasses Docker entirely. The point of v1.1 is that R&D iteration happens outside the long-running services, against the CLI binary, in seconds.

---

## P2 — Sandbox Polish (do if P1 lands fast)

These features make the sandbox better but aren't blockers. Each only ships if P1 is solid and there's milestone time left.

### Skill scaffolding from existing YAML tools

| Feature | Why | Complexity | Notes |
|---|---|---|---|
| Script that converts a `tools/*.yaml` entry into a draft `SKILL.md` | The 150+ curated SQL queries are the most valuable asset Ixora has. Issue #87's migration plan literally says "skills carry the best SQL from YAML tools." A scaffolder that takes a YAML toolset and generates a SKILL.md draft (with the SQL embedded as the procedural pattern) cuts skill authoring from minutes to seconds. | Hours (4-6). Read YAML, group by category, emit a SKILL.md template per group with the SQL inline as code blocks and the descriptions as commentary. Output is a *draft* the human edits, not the final skill. | Existing `tools/*.yaml` + `parse_mcp_tools.py`. |

**This is high-leverage.** Even if you don't migrate every YAML tool, scaffolding makes "let's try a security skill" cost minutes instead of an afternoon.

### Trajectory diff against previous iteration

| Feature | Why | Complexity | Notes |
|---|---|---|---|
| Viewer takes `--previous-run <id>` and shows delta | Anthropic skill-creator does this with `--previous-workspace`. Lets you see at a glance whether iteration N is better than N-1, not just whether it's better than baseline. | Hours (3-4). Just adds a "previous" column to the existing viewer. | Side-by-side viewer above. |

### Skill-aware fixture tagging

| Feature | Why | Complexity | Notes |
|---|---|---|---|
| Fixtures declare `requires_skill: health-check` | Lets the harness flag when a fixture passed *despite* the skill not being loaded (signal that the skill description is wrong / under-triggering). Mirrors skill-creator's "trigger eval" workflow. | Hours (3-4). Capture which skills the agent invoked from the trajectory; cross-check against fixture metadata. | Trajectory capture. |

### Subagent for documentation lookup

| Feature | Why | Complexity | Notes |
|---|---|---|---|
| Documentation subagent (analogous to Claude Code's "Claude Code Guide" subagent) | Issue #87 mentions IBM Redbooks, RZ documentation. When the agent doesn't know an SQL Service column, it could spawn a subagent that searches docs and returns just the answer — avoiding `knowledge_search` as a top-level tool. | Days (2-3). Knowledge agent already exists. Re-pattern as a Tool that the System Health agent can call, not a peer agent. | Existing knowledge agent + Agno `Team` or `Tool` wrapping. |

**Why this is P2 not P1:** Ixora already has a knowledge agent. The proof-of-concept question ("does discover_services + skills cover the same ground") doesn't require this — it's a refinement, not a foundation.

### Token economics dashboard

| Feature | Why | Complexity | Notes |
|---|---|---|---|
| Aggregate report includes net token usage (input + output) per variant | Issue #87 risk: "Higher token usage." Skills load on demand but still consume context. The harness should *measure* this so we can answer "did we save or spend tokens overall" instead of guessing. | Hours (2). Sum `RunResponse` token counts in aggregator. | Aggregate metrics. |

---

## P3+ — Deferred to v1.2 or Later

These come up in the literature and would be valuable, but PROJECT.md explicitly defers them or they have nothing to do with the v1.1 R&D goal.

| Feature | Why Deferred |
|---|---|
| Migrating Security, Work Management, Text2SQL, DB Explorer, DB Performance, System Config to IBMiShell | Explicitly in v1.2+ scope per PROJECT.md. R&D milestone, not migration milestone. |
| Full 177-tool / 40-toolset audit | Same. Audit only System Health's 13 tools in v1.1. |
| `filtered_mcp_tools.py` retirement and `toolsets.json` cleanup | Same. |
| Canonical `AGENT_DESIGN.md` rewrite | Same. The current AGENT_DESIGN.md already documents the three-layer model; rewriting it before v1.1 has data is premature. |
| Team coordination simplification | Same. |
| LangSmith / Braintrust / Phoenix integration | These are the eval platforms identified in [Anthropic's eval guidance](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents). Powerful, but they're an *online observability* layer for production agents. The v1.1 sandbox is offline, local, JSONL-driven. Adopt them in v1.2 once we know what we want to track. |
| Trajectory match modes (strict/unordered/subset/superset) | [agentevals](https://github.com/langchain-ai/agentevals) exposes these for trajectory comparison. Useful for production regression tests, overkill for the R&D phase where humans read every diff. |
| Agent-eval-harness integration | [plaited/agent-eval-harness](https://github.com/plaited/agent-eval-harness) is exactly the right shape for this work — Unix-pipeline CLI eval harness with adapters. If we'd been doing v1.2 it'd be P1. For v1.1 a custom Python script is faster to ship and easier to evolve. Revisit in v1.2. |
| Wallaroo AI integration, S112, multi-user CLI auth | Out of scope per PROJECT.md. |
| Opik / Langfuse self-hosted observability | Production observability, not R&D iteration. v1.0 already shipped without it; nothing in v1.1 needs it. |

---

## Anti-Features (Explicit Don't-Build List)

| Anti-Feature | Why Not | What to Do Instead |
|---|---|---|
| **Filesystem primitives in IBMiShell** (`read_file`, `write_file`, `glob`) | Claude Code uses these because its substrate is the developer's filesystem. IBMiShell's substrate is the IBM i database. Adding filesystem tools blurs the agent's identity and adds decision points the model doesn't need. | If the agent needs to read the IFS, it can use `run_pase` with `cat` or `ls`. |
| **A Python-package agent delivery format for v1.1** | Already deferred in PROJECT.md (`python-package-agent-delivery.md` seed). The container rebuild loop is fast enough now post-v1.0. | Use the `uv run python -m experiments.run` CLI path. It bypasses Docker entirely for the R&D loop. |
| **Live agent hot-reload via uvicorn** | PROJECT.md is unambiguous: uvicorn reload is unreliable for new files. Fighting this for v1.1 wastes days. | Hot-reload happens at the `experiments.run` level — fresh agent per fixture, fresh skill from disk. |
| **A custom skill format** | Skills are an industry standard now. Inventing a "Ixora skill format" splits us from Agno, Anthropic, OpenAI, Google, GitHub, Cursor, Microsoft, and Spring AI all at once. | Use Agno's `LocalSkills` (already wired into `system_health.py`). |
| **A new abstraction over Agno's tool/toolkit/agent classes** | Agent builder works because it doesn't reinvent anything — it's a `Toolkit` subclass and an `Agent` instance. The MCP path got complicated because of layered abstractions (`mcp_tools()`, `filtered_mcp_tools.py`, `LazyMCPTools`). The CLI path should stay flat. | Use `IBMiCLITools` directly. New tools = new methods on the class, full stop. |
| **An LLM-as-judge eval grader for v1.1** | Powerful but slow, expensive, and adds a model dependency to the R&D loop. [Anthropic's guidance](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) recommends LLM judges for *subjective* dimensions only. For "did the agent emit a SQL query that hit `QSYS2.USER_INFO`?" a regex check is faster, free, and deterministic. | Pattern-match assertions in fixtures (`should_emit_sql_pattern: "QSYS2\\.USER_INFO"`). Add LLM judge in v1.2 if needed. |
| **A "skill marketplace" or sharing format** | Nice idea, premature. Build one good skill first, prove the iteration loop, *then* think about packaging. | Iterate on `skills/health-check/SKILL.md` until it's better than the current 13-tool MCP version. |
| **CrewAI / AutoGen / LangGraph experimentation** | Agno is working. Switching frameworks for a 1-milestone R&D effort burns weeks for zero R&D value. | Stay on Agno. |
| **Building a "compare across model providers" feature** | Cool, irrelevant to the question being asked. v1.1 is "is the skills+primitives+harness composition better than the MCP-tool-catalog approach for IBM i" — model choice is orthogonal. | Pick one model (Sonnet 4.6 default) and hold it constant across variants. |

---

## Feature Dependencies

```
P1: Primitives (run_cl, run_pase, discover_services, list_tools)
        │
        ▼
P1: CLI config integration (so primitives work against real systems)
        │
        ▼
P1: Fixture set (canonical questions for System Health)
        │
        ▼
P1: Variant runner ──────► P1: Trajectory capture
        │                          │
        ▼                          ▼
P1: Aggregate metrics        P1: Side-by-side diff viewer
        │                          │
        └──────────┬───────────────┘
                   ▼
P1: Findings log (drives v1.2 decisions)
                   │
                   ▼
            P2 features unlock (skill scaffolder, trajectory diff vs prior, subagents)
```

**Critical path:** primitives → fixture set → variant runner → trajectory capture → viewer. Everything else stacks on top of that core loop.

---

## MVP Recommendation

Build P1 in this order, ship the minimum viable harness, then iterate the skill itself against it:

1. **Day 1-2**: Expand `IBMiCLITools` to 12 tools. Verify CLI config integration. Wire a `--no-confirm` switch.
2. **Day 2-3**: Write 20 System Health fixtures (CPU spikes, memory pressure, slow jobs, ASP issues, temp storage exhaustion, the questions that already break the current agent).
3. **Day 3-5**: Build the variant runner and trajectory capture. Two variants to start: `system-health-baseline` (current 13-tool MCP) and `system-health-shell` (12 IBMiShell tools + new skill).
4. **Day 5-6**: Build the side-by-side viewer + aggregate report.
5. **Day 6-7**: Convert the existing health-check skill from tool-name dispatch to SQL patterns.
6. **Week 2+**: Iterate the skill against the harness. Every change runs through the loop. Findings logged.

Defer everything in P2/P3 until the iteration loop is proven and there's milestone budget left.

**Single most important success criterion:** "edit a skill, see whether it helps, in under 2 minutes, against a fixed canonical question set." If the harness can do that on day 7, v1.1 succeeds. If it can't, every other feature is a distraction.

---

## What Differentiates Agents When Tools Are Uniform

The user explicitly asked this. Synthesis from issue #87, [Seeing Like an Agent](https://claude.com/blog/seeing-like-an-agent), [Equipping Agents with Skills](https://claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills), and [Anthropic's eval guide](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents):

| Differentiator | What It Does | Where It Lives in Ixora Today |
|---|---|---|
| **Skills (procedural knowledge)** | The biggest differentiator. Same tools, different skills = different agents. SQL patterns + investigation steps + interpretation logic. | `skills/<skill-name>/SKILL.md` (Agno `LocalSkills` already wired). |
| **Instructions (mission + scope + judgment)** | Identity, what's in/out of scope, when to escalate. Defines *who* the agent is. | `agents/instructions/{agent_id}.md` + composable blocks via `build_instructions()`. |
| **Knowledge bases (RAG)** | When the answer is in a corpus the model wasn't trained on. IBM Redbooks, internal runbooks, customer-specific notes. | Existing `knowledge/` system, used by Knowledge agent. |
| **Learning (persistent patterns)** | What worked last time, what failed, what's specific to this customer's system. | Existing `learnings/` system (`get_agent_learning(Namespace.X)`). |
| **Few-shot examples in skills** | Example queries + expected results, embedded in `SKILL.md`. The model treats them as templates. | Belongs in skill bodies (currently absent for most skills). |
| **Subagents for depth** | Spawn focused sub-agent with rich skills + small toolkit when the question needs a deep investigation. Issue #87 explicitly mentions this. | Agno `Team` exists; not yet used as "depth on demand" pattern. |
| **Specialized fixtures** | When you ship a fixture set per agent, you're encoding "what this agent is supposed to be good at" — and the eval harness keeps that promise. | New in v1.1. |

The single biggest lever is **skills**. Everything else is supporting infrastructure. That's why the v1.1 milestone hinges on the skill-iteration loop.

---

## Discovery Mechanisms — How Modern Agents Find Capabilities

The user asked specifically about progressive disclosure patterns. Comparison of how the major systems do it:

| System | Discovery Pattern | Token Cost | Notes |
|---|---|---|---|
| **Claude Skills** | YAML frontmatter (~80 tokens per skill) loaded at startup; full body loaded on activation; bundled files loaded on demand | ~1700 tokens for 17 skills indexed; ~2000 tokens median per activated skill | [SwirlAI analysis](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure) |
| **MCP tool catalogs (current Ixora)** | All tool schemas loaded at startup, every turn | ~50,000 tokens for 90+ MCP tools; 5,000-8,000 tokens for 25-tool security agent (per issue #87) | The thing v1.1 is moving away from. |
| **Claude Code's Grep + Read** | No catalog at all. Agent finds its own context via search and read. | Zero upfront; tokens consumed only for what's actually read | The "build context, don't load context" pattern from [Seeing Like an Agent](https://claude.com/blog/seeing-like-an-agent). |
| **`QSYS2.SERVICES_INFO` (IBM i native)** | Single SQL query against a built-in catalog table. `discover_services` returns names, schemas, categories, examples, descriptions on demand. | One round-trip per discovery query | Issue #87 calls this "the grep for IBM i." Built into the platform. The fact that IBM i ships its own progressive-disclosure mechanism for SQL Services is the architectural superpower of the whole approach. |
| **AGENTS.md** | Markdown file at repo root, optionally nested. Multi-tool standard (Codex, Cursor, GitLab Duo, Factory, etc.). | ~1500 tokens typical | [agents.md](https://agents.md/). Cross-tool replacement for `.cursorrules`, `CLAUDE.md`, `.github/copilot-instructions.md`. |
| **MCP tool search** | Anthropic now ships [tool search](https://tessl.io/blog/anthropic-brings-mcp-tool-search-to-claude-code/) so MCP tools don't all preload. Lazy. | Discovery query token cost only | Newer pattern; effectively "make MCP look like skills." If Ixora keeps any MCP tools long-term, this is the migration path. |

**The convergence:** every major system has moved to "load metadata, expand on demand." MCP catalogs are the outlier, and even MCP itself is shipping search to fix that. v1.1's bet — that progressive disclosure beats preloading for IBM i agents — is consistent with where the entire industry is moving.

---

## CLI-Based Agent Reference Implementations

The user asked for examples of agents built around shell/CLI primitives instead of curated tool catalogs. Survey:

| Agent | Primitives | Differentiation Strategy | Notes |
|---|---|---|---|
| **Claude Code** | ~20 tools: `Bash`, `Read`, `Write`, `Edit`, `Glob`, `Grep`, `WebFetch`, `WebSearch`, `Task` (subagent), `TodoWrite`/`Task`, `BashOutput`, `KillBash`, `NotebookEdit`, `SlashCommand`, `AskUserQuestion`, `MCP servers` (lazy) | Skills + `CLAUDE.md` + subagents + plugins | The reference. ~20 tools, deliberately small, high bar for additions. [Seeing Like an Agent](https://claude.com/blog/seeing-like-an-agent). |
| **Ixora Agent Builder** | 7 tools (`run_sql`, `run_tool`, `list_schemas`, `list_tables`, `list_columns`, `describe`, `validate_sql`) | Mission instructions + builder-specific second toolkit | The empirical proof-point inside Ixora. Outperforms the MCP agents on IBM i investigation tasks. |
| **OpenAI Codex CLI** | Bash, file editing, search; reads `AGENTS.md` | `AGENTS.md` + Skills (post-Dec 2025) | [OpenAI Codex agents.md guide](https://developers.openai.com/codex/guides/agents-md). |
| **Google Gemini CLI** | Similar shell primitives + Skills | `AGENTS.md` + Skills | Adopted Anthropic's skills standard within weeks of release. |
| **Aider** | Git + file editing + shell | Per-language conventions in instructions | Still tool-heavy by Claude Code standards but shell-centric. |
| **plaited/agent-eval-harness** | N/A (it's the harness, not the agent) | Schema-driven adapters for any CLI agent | Not an agent — but the test harness Ixora's variant runner should look like in the long run. [GitHub](https://github.com/plaited/agent-eval-harness) |

**Pattern across all of them:** small primitive set + rich procedural knowledge in skills/instructions + discovery mechanism. None of them ship a 177-tool catalog. The Ixora agent builder fits this shape perfectly with 7 tools.

---

## Open Questions for v1.1 Execution

These don't block P1 but should be answered during the milestone:

1. **Does Agno's `LocalSkills` re-read on each agent instantiation, or does it cache?** Need to verify before relying on it for hot-iteration. If it caches, the variant runner needs to clear the cache between runs.
2. **Does the `ibmi` CLI binary already support `run_cl` / `run_pase`?** If not, those primitives need to wrap `system QCMDEXC()` and `system QSH CMD()` via `run_sql`. Either works; just need to pick.
3. **Where do skill `scripts/` get executed from inside Agno?** The Agno docs say "scripts are executed with the skill directory as the working directory." Need to verify the exact mechanism for v1.1's experimentation flow.
4. **Should fixtures live in `.planning/experiments/fixtures/` or `tests/fixtures/`?** Recommendation: `tests/fixtures/system_health.jsonl`. Treat the fixture set as a test asset, not planning ephemera. CI can run a subset on every commit later.
5. **Do we need a `IXORA_AGENT_AUTOCONFIRM` env override, or is it safer to subclass `IBMiCLITools` for tests?** Subclass is safer. Don't add an env-var bypass to a security-critical path.

---

## Sources

### Primary references (HIGH confidence — verified, official, cited in issue #87)
- [Seeing Like an Agent — Claude Code Tool Design Philosophy](https://claude.com/blog/seeing-like-an-agent) (Anthropic, April 2026, Thariq Shihipar)
- [Equipping Agents for the Real World with Agent Skills](https://claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills) (Anthropic, Oct 2025)
- [Agent Skills Overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) (Anthropic API docs)
- [Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (Anthropic engineering)
- [Demystifying Evals for AI Agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) (Anthropic engineering)
- [Building Agents with the Claude Agent SDK](https://claude.com/blog/building-agents-with-the-claude-agent-sdk) (Anthropic engineering)
- [Anthropic Skills Repository](https://github.com/anthropics/skills) — official open-source skills + spec
- [Anthropic skill-creator SKILL.md](https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md) — the canonical fast-iteration workflow
- [Agno Skills Documentation](https://docs.agno.com/skills/creating-skills) — what Ixora actually uses

### Skill ecosystem and adoption (HIGH confidence — multi-source)
- [Agent Skills as System Design Pattern](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure) (SwirlAI, 2026) — token economics, industry adoption
- [Inside Claude Skills: Anthropic's New Pattern](https://bdtechtalks.com/2025/10/20/anthropic-agent-skills/) (BDTechTalks)
- [Progressive Disclosure Might Replace MCP](https://www.mcpjam.com/blog/claude-agent-skills) (MCPJam)
- [Spring AI Agentic Patterns: Agent Skills](https://spring.io/blog/2026/01/13/spring-ai-generic-agent-skills/) (Spring, Jan 2026)
- [Claude Skills Deep Dive](https://leehanchung.github.io/blogs/2025/10/26/claude-skills-deep-dive/) (Lee Han Chung)
- [Anthropic brings MCP tool search to Claude Code](https://tessl.io/blog/anthropic-brings-mcp-tool-search-to-claude-code/) (Tessl) — MCP catching up to skills

### Eval / iteration patterns (HIGH confidence — multi-source)
- [Eval-driven development: Build and evaluate reliable AI agents](https://developers.redhat.com/articles/2026/03/23/eval-driven-development-build-evaluate-ai-agents) (Red Hat, March 2026)
- [How we build evals for Deep Agents](https://blog.langchain.com/how-we-build-evals-for-deep-agents/) (LangChain) — efficiency metrics, fixture organization
- [Anatomy of an Agent Harness](https://blog.langchain.com/the-anatomy-of-an-agent-harness/) (LangChain)
- [What is an agent harness?](https://parallel.ai/articles/what-is-an-agent-harness) (Parallel.ai)
- [LangSmith Trajectory Evaluations](https://docs.langchain.com/langsmith/trajectory-evals) (LangChain)
- [agentevals GitHub](https://github.com/langchain-ai/agentevals) — readymade trajectory evaluators
- [agent-eval-harness GitHub](https://github.com/plaited/agent-eval-harness) — Unix-pipeline CLI eval harness
- [Cursor agent best practices](https://cursor.com/blog/agent-best-practices) — side-by-side model comparison, hooks, hot reload
- [Harness Engineering for Coding Agents](https://martinfowler.com/articles/harness-engineering.html) (Martin Fowler)

### Cross-tool standards (MEDIUM confidence — recent, evolving)
- [agents.md](https://agents.md/) — the AGENTS.md cross-tool standard
- [OpenAI Codex AGENTS.md guide](https://developers.openai.com/codex/guides/agents-md)
- [AGENTS.md & SKILL.md Complete Guide 2026](https://www.morphllm.com/agents-md-guide)

### CLI-agent / SQL-native references (MEDIUM confidence — useful context, less central)
- [Rethinking Text-to-SQL: Dynamic Multi-Turn Benchmarks](https://text2sql-hub.dev/approaches/rethinking-text-to-sql)
- [How to Build SQL Tools for AI Agents](https://www.arcade.dev/blog/sql-tools-ai-agents-security/)

### Project context (HIGH confidence — internal authoritative)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/.planning/PROJECT.md` — milestone goals
- `/tmp/issue-87.txt` — Seeing Like an IBM i Agent (issue #87)
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/agent_builder.py` — empirical proof point
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/system_health.py` — sandbox agent
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/tools/ibmi_cli.py` — current 7-tool CLI toolkit
- `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/docs/AGENT_DESIGN.md` — current canonical agent pattern
