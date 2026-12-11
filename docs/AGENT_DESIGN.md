# Agent Design

This is the design guide for Ixora's IBM i agents: where each kind of knowledge goes, how tools are allocated, and when to add an agent or a team. For how an agent module is built, see [agents.md](agents.md). For how to write a mission file, see [writing-agent-instructions.md](writing-agent-instructions.md).

## Three layers of knowledge

An agent's knowledge lives in three layers. Each fact belongs in exactly one.

```text
┌──────────────────────────────────────────────┐
│  Instructions (always in the system prompt)  │
│  Who the agent is, its scope, its rules      │
├──────────────────────────────────────────────┤
│  Tool descriptions (tools/*.yaml)            │
│  What each tool does and returns             │
├──────────────────────────────────────────────┤
│  Skills (loaded on demand)                   │
│  How to combine tools into a procedure       │
└──────────────────────────────────────────────┘
```

- Tool usage details go in the tool's description, not the instructions.
- Step-by-step procedures go in a skill, not the instructions or a tool description.
- Rules that apply to every request go in the instructions.

Why:

- **One source of truth.** A fact written in two layers drifts.
- **Context size.** Instructions and tool listings are always in context. Skills and tool schemas load only when needed.
- **Review.** Each layer can be read on its own: the mission for identity and limits, a YAML file for tools, a skill for a procedure.
- **Reuse.** Shared instruction blocks and skills serve several agents.
- **Small models.** Short instructions, self-contained tool descriptions, and on-demand procedures help Haiku-class models. A procedure too hard for a small model can be simplified in its skill without touching the rest.

## 1. Instructions

Instructions are the agent's mission file plus shared blocks, composed by `build_instructions()`:

A manifest agent's instructions are its `instructions` text, usually `{file: instructions.md}`; the IBM i examples in [`ibmi-examples/ibmi-agents`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents) show the shape. A code-defined agent composes a mission file with shared blocks:

```python
from agents.utils.common import FORMATTING, GUARDRAILS, WEB, build_instructions

INSTRUCTIONS = build_instructions(
    GUARDRAILS, FORMATTING, WEB,
    agent_id=AGENT_ID,  # agents/instructions/<agent-id>.md, placed first
)
```

The mission always comes first; the blocks follow in the order given, then `USER_CONTEXT`. The block list and which agent uses which is in [agents.md](agents.md#instructions).

### The mission

The mission file (`agents/instructions/<agent-id>.md`) holds what is specific to one agent. The IBM i Agent and Sys Admin Agent missions use these sections:

- **Mission:** who the agent is, in one paragraph.
- **Scope:** what it handles, what it does not, and which agent to route the rest to.
- **Tool surface:** the tool families it has and when to pick each (web research, catalog tools, SQL, CL). Families, not per-tool documentation.
- **Core behaviors:** how it works: broad before narrow, validate before execute, investigate before remediating.
- **Skill loading reflex:** which skill reference to load for which kind of request.
- **Destructive command discipline:** what to confirm before a CL command or SQL statement changes the system.

The Security Agent's mission has a five-step investigation framework in place of the tool surface and skill loading sections. The Knowledge Agent's is organized around retrieval: where to look and how to answer.

A mission does not hold per-tool parameters and return shapes (tool descriptions) or step-by-step procedures (skills). The shipped missions run about 100 to 150 lines. When one grows past that, look for tool detail or procedures to move out.

### Where content belongs

| Content | Layer |
|---|---|
| "`system_status` returns CPU, memory, ASP..." | Tool description |
| "For a health check: `system_status`, then `memory_pools`..." | Skill |
| "Use `FETCH FIRST`, not `LIMIT`" | Instructions |
| "Never expose passwords in responses" | Instructions (`GUARDRAILS`) |
| "You handle security assessments, not performance" | Instructions (mission scope) |

## 2. Tool descriptions

A tool's description in `tools/*.yaml` is the only documentation of that tool. The model reads it (through `describe_tool`) to decide whether and how to call the tool, so it must stand alone.

A good description answers five questions.

**What problem does it solve?** Lead with the use case.

```yaml
# Weak
description: "Overall system performance statistics with CPU, memory, and I/O metrics"

# Better
description: |
  First-call system health check. Returns CPU utilization (total,
  interactive, batch, database), main storage usage, job counts,
  system ASP capacity, and temp storage. Use as the starting point
  for health assessments before drilling into memory_pools or
  active_job_info for specifics.
```

**What does it return?** Name the key columns or the result shape.

**When should it be used instead of a similar tool?** This does the most for accuracy.

```yaml
description: |
  Real-time CPU sample for the whole partition: one row with the
  average, minimum, and maximum CPU utilization. It has no per-pool,
  faulting, or thread data. Use to confirm whether CPU is busy right
  now. For overall system metrics and job counts, use system_status
  instead. For pool sizing and thread counts, use memory_pools.
```

**What are the gotchas?** Required filters, cost, IBM i specifics.

```yaml
description: |
  ...IMPORTANT: Always filter by object name. Never query without
  a WHERE clause; the scan is expensive.
```

**Where does it fit?** A one-line hint about what comes before or after. Not a full procedure.

Also:

- **Parameters.** Every parameter has a description: what it controls, valid values or an example, and the default.

  ```yaml
  parameters:
    - name: status_filter
      type: string
      description: "Job status filter: '*ACTIVE', '*JOBQ', '*OUTQ', or '*ALL'"
      default: "*ACTIVE"
  ```

- **Negative guidance.** When a tool is often confused with another, say "Do not use this for ...; use ... instead."
- **Format.** Use a YAML block scalar (`|`) and wrap lines at about 76 characters.
- **Length.** Two to four sentences. More than five usually means a procedure that belongs in a skill.

The YAML format itself is in [agent-builder.md](agent-builder.md#sql-tool-yaml).

## 3. Skills

A skill holds procedural knowledge: for a kind of question, which tools to call, in what order, and what to do with the results.

Skills are [Agent Skills](https://docs.agno.com/skills/overview) folders. The shipped ones are in `.skills/`:

```text
.skills/
  ibmi/                    # IBM i Agent
    SKILL.md
    references/            # ibmi-conventions.md, schema-exploration.md, sql-discipline.md, ...
  sysadmin/                # Sys Admin Agent
    SKILL.md
    references/            # job-investigation.md, performance-triage.md, ...
  attack-vectors/          # Security Agent (with authority-exposure,
  authority-exposure/      #   system-audit, audit-journal-analysis)
  system-audit/
  audit-journal-analysis/
```

`SKILL.md` starts with YAML frontmatter:

```markdown
---
name: sysadmin
description: >
  One or two sentences on what the skill covers and when to load it.
---

# Sys Admin

[Dispatch table, procedure, gotchas, pointers to references/]
```

- `name` matches the folder name.
- `description` is what the model sees in the skill catalog, and what it matches the request against. Make it specific.

A skill contains:

1. A dispatch table mapping sub-questions to tools or references.
2. The procedure.
3. Gotchas specific to that procedure.
4. Pointers into `references/` for detail.

It does not contain tool documentation (tool descriptions), agent identity or limits (instructions), or IBM i rules that apply everywhere (the instructions).

A good skill step is actionable ("call `system_status`; if CPU is above 90%, call `active_job_info`"), names real tools, is ordered, handles branches, and can be followed without reading another skill.

### Granularity

The shipped skills group one agent's procedures into a single skill with one reference file per procedure: `ibmi` has 7 references, `sysadmin` 5. The model loads the skill, then only the reference it needs. The Security Agent instead loads four smaller skills, one per security domain. Split a skill when it covers unrelated domains; merge two skills that are always loaded together.

### Loading

A code-defined agent loads skills from `.skills/` with agno's `LocalSkills`:

```python
from agno.skills import LocalSkills, Skills

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / "sysadmin"))])
agent = Agent(..., skills=skills)
```

The agent gets the skill catalog in its system prompt and the tools `get_skill_instructions`, `get_skill_reference`, and `get_skill_script`. Manifest agents reference stored platform skills instead; see [skills.md](skills.md).

## 4. Agents and teams

### One sentence per agent

If an agent's job does not fit in one sentence, it covers too much. An earlier generation of about 28 agents (now in `_archive/agents/`) split work by toolset and produced thin wrappers with no procedural knowledge. Fewer agents, each with skills for depth, work better.

### Tool allocation

- **Every IBM i agent gets the same toolkit.** `ixora_tools([...])` registers a fixed set of functions (SQL, CL, schema, catalog). Agents differ in their toolset scope, which decides what `list_tools` and `run_tool` reach.
- **Scope by domain.** Give an agent the toolsets of its domain only. Catalog tools cost little context: the model sees their names and descriptions in `list_tools` and loads a schema only with `describe_tool`.
- **SQL policy.** An agent whose main job is text-to-SQL writes SQL directly. An agent with a curated tool domain uses its tools first and treats ad-hoc SQL as a fallback; its instructions say which.
- **Writes.** Confirmation is fixed in the toolkit: `validate_and_run_sql`, `run_cl`, and `run_write_tool` always pause for the user. A write-capable YAML tool is marked `security.readOnly: false` so that it runs only through `run_write_tool`. Leave a toolset out of an agent's scope when its only tools write and CL covers the need (the Sys Admin Agent omits `system_actions`).
- **Web research.** `query_web` goes to agents that look up docs, advisories, or error messages. All four IBM i example agents have it.

### Add a capability

1. Define a toolset in `tools/*.yaml` with self-contained descriptions, then run `uv run python parse_mcp_tools.py`.
2. Add it to the toolsets of the manifest agent whose domain it belongs to, or write a focused manifest agent ([agent-builder.md](agent-builder.md)).
3. Write the procedure as a skill, or as a reference in the agent's existing skill.
4. For a new agent, add it to the members of [`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team) and its routing rules to the team's `instructions.md`.

Split an agent when it covers two distinct domains or its mission keeps growing. Use a team when one question needs several agents' answers, instead of widening one agent.

### The IBM i Team

The IBM i team example ([`ibmi-examples/ibmi-agents/ibmi-team`](https://github.com/ixora-ai/ibmi-examples/tree/main/ibmi-agents/ibmi-team)) gives users one chat entry point:

```text
User → ibmi-team (leader) → one or more of:
         ├── ibmi-agent
         ├── ibmi-security-agent
         ├── ibmi-sysadmin-agent
         └── ibmi-knowledge-agent
```

The leader uses `mode: coordinate`: it routes on each member's description and its own routing instructions, then combines the answers. Every agent also runs on its own. See [teams.md](teams.md#the-ibm-i-team).
