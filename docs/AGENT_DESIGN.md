# Ixora Agent Design Specification

> Canonical reference for how IBM i agents are built. All agents conform to
> this spec. New agents start here.

## Three-Layer Knowledge Architecture

An agent's knowledge is separated into three layers with distinct
responsibilities. This separation eliminates duplication and keeps each layer
focused.

```
┌──────────────────────────────────────────────┐
│  Instructions (always in system prompt)      │
│  WHO the agent is, WHAT it must not do       │
│  Identity, scope, constraints, domain rules  │
├──────────────────────────────────────────────┤
│  Tool Descriptions (from MCP server)         │
│  WHAT each tool does                         │
│  Purpose, parameters, return shape, gotchas  │
├──────────────────────────────────────────────┤
│  Skills (loaded dynamically)                 │
│  HOW to combine tools into workflows         │
│  Procedural recipes, investigation loops     │
└──────────────────────────────────────────────┘
```

**The rule:** If knowledge belongs in one layer, it does not belong in
another. Tool usage guidance lives in tool descriptions, not instructions.
Workflow procedures live in skills, not instructions or tool descriptions.

---

## 1. Instructions

### Purpose

Instructions define the agent's identity, scope, constraints, and domain
knowledge. They are always present in the system prompt — they are the
agent's constitution. Instructions are lean; they do not contain tool
documentation or procedural workflows.

### Block Types

Instructions are composed from reusable blocks via `build_instructions()`.
Each block has a single responsibility:

| Block | Responsibility | Always Present |
|-------|---------------|----------------|
| **Mission** | Identity, scope, boundaries, core behaviors | Yes |
| **Domain Rules** | IBM i / Db2i rules of the road | Yes |
| **Guardrails** | Safety, data protection, prompt injection defense | Yes |
| **Formatting** | Response style, heading rules, emoji policy | Yes |
| **SQL Policy** | When and how to use ad-hoc SQL execution | If agent has SQL tools |
| **Learning** | How to use the learning system | If agent has learning |

#### Mission Block

The mission is the agent-specific instruction file
(`agents/instructions/{agent-id}.md`). It defines:

- **Who** the agent is (one-paragraph identity statement)
- **Scope** — what the agent handles and explicitly does not handle
- **Core behaviors** — how the agent operates (conversational style,
  data-first, transparency, remediation policy)

The mission does **not** contain:
- Tool documentation (that's the tool description's job)
- Workflow procedures (that's a skill's job)
- Tool category listings or "which tool to use when" tables

**Target length:** 30-60 lines. If a mission file exceeds 80 lines, it's
likely containing tool documentation or procedures that belong elsewhere.

#### Domain Rules Block

IBM i domain knowledge that applies universally whenever an agent interacts
with the system. These are rules of the road, not procedures:

- Use `FETCH FIRST N ROWS ONLY` (not `LIMIT`) — Db2 for i syntax
- Use `UPPER()` for case-insensitive comparisons on EBCDIC data
- Qualify job names as `number/user/name` (e.g., `123456/MYUSER/MYJOB`)
- Use fully qualified object names: `SCHEMA.TABLE`
- System libraries use `QSYS`, `QSYS2`, `SYSTOOLS` schemas
- `*PUBLIC` authority semantics: `*USE`, `*CHANGE`, `*ALL`, `*EXCLUDE`
- Special authorities: `*ALLOBJ`, `*SAVSYS`, `*SECADM`, `*IOSYSCFG`

#### Guardrails Block

Safety boundaries enforced across all agents:
- Data protection (no credentials in responses, redact sensitive values)
- Scope limits (confirm destructive operations, decline unauthorized access)
- Prompt injection defense

#### Formatting Block

Response formatting rules:
- No emojis in headings
- Status indicators inline (pass/fail/caution)
- Markdown tables for tabular data
- Lead with the answer, then supporting details

### Composition

```python
from agents.utils.common import (
    GUARDRAILS, DOMAIN_RULES, FORMATTING, SQL_POLICY, LEARNING,
    build_instructions,
)

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)
```

Block ordering is flexible — callers compose blocks in whatever order suits
the agent. The mission block is always placed first by `build_instructions()`.

### What Does NOT Belong in Instructions

| Content | Where It Belongs |
|---------|-----------------|
| "system_status returns CPU, memory, ASP..." | Tool description |
| "For health checks: call system_status, then memory_pools..." | Skill |
| "Use FETCH FIRST not LIMIT" | Domain Rules block (instructions) |
| "Never expose passwords in responses" | Guardrails block (instructions) |
| "You handle security assessments, not performance" | Mission block (instructions) |

---

## 2. Tool Descriptions

### Purpose

Tool descriptions are the **single source of truth** for what each tool
does. They live in the tool YAML definitions (`tools/*.yaml`) and are served
by the MCP server. The agent's LLM reads these descriptions to decide which
tool to call and how to call it.

### Quality Standard

A tool description must be self-sufficient — an agent should be able to use
the tool correctly without any additional guidance in its instructions.

Every tool description answers five questions:

#### 1. What problem does this solve?

Lead with the use case, not the implementation.

```yaml
# Bad
description: "Overall system performance statistics with CPU, memory, and I/O metrics"

# Good
description: |
  First-call system health check. Returns CPU utilization (total,
  interactive, batch, database), main storage usage, job counts,
  system ASP capacity, and temp storage. Use as the starting point
  for health assessments before drilling into memory_pools or
  active_job_info for specifics.
```

#### 2. What does it return?

Name the key output columns or describe the result shape. The agent needs
to know what it will get back to decide if this is the right tool.

```yaml
# Bad
description: "Get detailed job attributes for active jobs"

# Good
description: |
  Get detailed job attributes filtered by user, status, or subsystem.
  Returns job name, status, type, subsystem, user, function, logging
  level, priority, CPU time, and temp storage. Use for investigating
  specific jobs or finding all jobs for a user.
```

#### 3. When should I use this vs. similar tools?

If multiple tools cover related territory, the description should
differentiate. This is the highest-value addition for agent accuracy.

```yaml
description: |
  Per-pool CPU utilization and page fault rates in real time. Use
  this for current activity snapshots. For overall system metrics and
  job counts, use system_status instead. For pool sizing and thread
  counts, use memory_pools.
```

#### 4. What are the gotchas?

Performance constraints, required filters, IBM i-specific nuances.

```yaml
description: |
  ...IMPORTANT: Always filter by object name — never query without
  a WHERE clause to avoid excessive resource usage.
```

#### 5. Where does this fit in the workflow?

A lightweight hint about sequencing — what comes before or after this tool.
Not a full procedure (that's a skill), just a breadcrumb.

```yaml
description: |
  First-call system health check. ...Use as the starting point for
  health assessments before drilling into memory_pools or
  active_job_info for specifics.
```

### Parameter Descriptions

Every parameter has a description that includes:
- What the parameter controls
- Valid values or examples
- Default behavior

```yaml
parameters:
  - name: status_filter
    type: string
    description: "Job status filter: '*ACTIVE', '*JOBQ', '*OUTQ', or '*ALL'"
    default: "*ACTIVE"
```

### Negative Guidance

When a tool is commonly misused or confused with another, add explicit
"do not use for" language:

```yaml
description: |
  ...Do NOT use this for security assessments — use the
  security_all toolset tools instead.
```

### Formatting Convention

Use YAML pipe (`|`) for multiline descriptions. Wrap lines at ~76
characters. This keeps descriptions readable in the YAML source:

```yaml
description: |
  First-call system health check. Returns CPU utilization (total,
  interactive, batch, database), main storage size and usage, system
  ASP capacity, active job counts, and temporary storage consumption.
  Use as the starting point before drilling into memory_pools or
  active_job_info for specifics. See also: system_activity for
  real-time per-pool breakdowns.
```

### Description Length

Target 2-4 sentences. Enough to answer the five questions above, short
enough to not bloat the tool listing. If a description exceeds 5 sentences,
it's likely containing procedural knowledge that belongs in a skill.

---

## 3. Skills

### Purpose

Skills contain **procedural knowledge** — step-by-step recipes for how to
combine tools to accomplish a task. They are loaded dynamically by the agent
when a user's request matches a known procedure.

Skills answer: "Given this type of question, what tools do I call, in what
order, and what do I do with the results?"

### Architecture

```
.agents/skills/                    <- shared skills directory
  health-check/
    SKILL.md                       <- procedure + dispatch table
    references/                    <- optional deep-dive docs
      performance-tools.md
  troubleshooting/
    SKILL.md
    references/
      investigation-patterns.md
  authority-exposure/
    SKILL.md
    references/
      exposure-procedures.md
```

Skills are shared across agents. Any agent with the right tools can load
and follow a skill. The `.agents/skills/` directory is the single source
for all skill files.

### Skill File Format

Each skill has a `SKILL.md` with YAML frontmatter:

```markdown
---
name: health-check
description: >
  System health assessment procedure. Load when the user asks about system
  health, performance overview, or "how is the system doing?"
---

# Health Check Procedure

[Step-by-step procedure here]
```

**Frontmatter fields:**
- `name` — skill identifier (matches directory name)
- `description` — one-line summary used for skill discovery. The agent sees
  this description to decide whether to load the skill. Make it specific
  enough that the agent can match user intent to the right skill.

### Skill Content Guidelines

A skill contains:

1. **Quick dispatch table** — maps sub-questions to specific tools
2. **Step-by-step procedure** — the workflow recipe
3. **Critical gotchas** — domain-specific traps for this procedure
4. **Reference links** — pointers to deeper documentation in `references/`

A skill does **not** contain:
- Tool API documentation (that's the tool description's job)
- Agent identity or constraints (that's the instruction's job)
- General IBM i knowledge (that's the domain rules block's job)

### Granularity

**Start singular.** One procedure, one skill. `health-check` is one skill.
`troubleshooting` is one skill. `sql-error-diagnosis` is one skill.

If a skill grows to cover multiple distinct procedures, split it. If two
skills are always loaded together, consider merging. Let usage patterns
drive granularity over time.

### Loading Pattern

Skills are loaded via Agno's `Skills` system with `LocalSkills`:

```python
from agno.skills import LocalSkills, Skills

agent = Agent(
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    ...
)
```

The agent receives tools to list available skills and load a specific
skill's content. The skill's frontmatter `description` field is what the
agent sees in the skill listing — it drives discovery.

### What Makes a Good Skill

| Quality | Example |
|---------|---------|
| **Actionable** | "1. Call system_status 2. Check CPU > 90% 3. If yes, call active_job_info" |
| **Tool-specific** | References actual tool names the agent has access to |
| **Sequenced** | Steps are ordered — what to do first, what to do next |
| **Conditional** | "If X, do Y. If Z, do W." — handles branching |
| **Self-contained** | The procedure stands alone without reading other skills |

---

## Design Rationale

### Why three layers?

**Eliminating duplication.** Before this spec, the SQL Services instruction
file was 183 lines — ~100 of which restated tool descriptions already
available from the MCP server. This duplication wastes context window tokens
and creates two sources of truth that can drift apart.

**Context window efficiency.** Instructions are always in the system prompt.
Tool descriptions are always present. Skills are loaded on-demand. This
means the system prompt stays lean (30-60 line mission + shared blocks),
and procedural knowledge only occupies context when relevant.

**Auditability.** Each layer can be reviewed in isolation:
- Read an instruction file → understand the agent's identity and constraints
- Read a tool YAML → understand what a tool does
- Read a skill → understand a workflow procedure

**Shareability.** Skills and instruction blocks are shared across agents.
The SQL Execution Protocol applies to any agent with SQL tools. The
health-check skill applies to any agent with performance tools.

### Small-model considerations

This architecture benefits smaller models (Haiku-class):
- **Lean instructions** reduce system prompt size
- **Self-sufficient tool descriptions** mean the model doesn't need to
  cross-reference instructions to understand tools
- **On-demand skills** mean the model only processes procedures relevant
  to the current task
- When a procedure is too complex for a small model, the skill can be
  simplified without touching instructions or tool descriptions

---

## 4. Agent Inventory

### Design Principles

Each agent follows the **one-sentence rule**: if you can't describe what
it does in one sentence, it has too many tools. Target 10-20 tools per
agent. Skills provide depth — tools provide breadth.

A previous attempt (28 archived agents in `_archive/`) split agents by
individual toolset, producing agents that were "shallow — just thin
wrappers around toolsets with no procedural knowledge." The three-layer
architecture fixes this: skills encode domain expertise as testable,
reusable procedures. Fewer, deeper agents beat many shallow ones.

### Current Agents

| Agent | ID | Tools | Skills | Mission |
|---|---|---|---|---|
| **System Health** | `ibmi-system-health` | 13 + Exa | health-check | Monitor performance and diagnose resource issues |
| **Database Explorer** | `ibmi-db-explorer` | 15 | schema-exploration | Investigate schemas, objects, and data |
| **DB Performance** | `ibmi-db-performance` | 11 + Exa | db-optimization | Optimize query performance and index strategy |
| **Work Management** | `ibmi-work-management` | 15 + Exa | troubleshooting, sql-error-diagnosis | Manage jobs, locks, spool files, and operations |
| **System Config** | `ibmi-system-config` | 15 + Exa | ptf-assessment | Understand system setup, PTFs, and maintenance |
| **SQL Service Guide** | `ibmi-sql-service-guide` | 15 | sql-service-discovery | Help users discover and learn SQL Services |
| **Security** | `ibmi-security-assistant` | 25 | authority-exposure, attack-vectors, system-audit, audit-journal-analysis | Investigate security posture across all domains |
| **Knowledge** | `ibmi-knowledge-agent` | ~10 | — | Search curated documentation and knowledge bases |

### Tool Allocation Rules

- **SQL_TOOLS** (execute_sql, validate_query, describe_sql_object, etc.)
  only go to agents whose domain requires schema exploration or ad-hoc SQL
  (Database Explorer, DB Performance). Other agents use their curated MCP
  tools exclusively.
- **Exa** (web search) goes to agents where external research adds value
  (health for error research, db perf for optimization articles, work
  management because troubleshooting skills reference it, system config
  for PTF advisories).
- **Troubleshooting tools** (job_info, stack_info, object_lock_info, etc.)
  live in Work Management as their natural home. Other agents redirect
  troubleshooting questions there.
- **Confirmation tools** are declared per-agent for any write operations
  (execute_sql, execute_cl_command, execute_pase_command).

### Scaling Model

Adding new capability to Ixora:

1. **Define a new toolset** in `tools/*.yaml` with self-sufficient descriptions
2. **Create a focused agent** (10-20 tools, 1-3 skills, 30-60 line instructions)
3. **Write skills** for the procedural knowledge the agent needs
4. **Add to the team roster** in `teams/ibmi_team.py`
5. **Register** in `app/registry.py`

No existing agents change. No instruction bloat. Just add and compose.

**When to split an agent:** If an agent exceeds 20 tools, covers two
clearly distinct domains, or its instruction file exceeds 80 lines, it's
time to split.

**When to create a team:** If a user question requires outputs from
multiple agents (e.g., "full security audit including performance impact"),
compose agents into a team rather than overloading one agent.

### Team Composition

The **IBM i Team** (`teams/ibmi_team.py`) provides the single-chat UX:

```
User → IBM i Team (coordinator) → routes to specialist
         ├── System Health Agent
         ├── Database Explorer
         ├── DB Performance Agent
         ├── Work Management Agent
         ├── System Configuration Agent
         ├── SQL Service Guide
         ├── Security Agent
         └── Knowledge Agent
```

The team coordinator uses `TeamMode.coordinate` — it reads the user's
question, delegates to the right specialist(s), and synthesizes the
response. Each agent's `DESCRIPTION` field drives routing. Agents can
operate standalone (via CLI, API) or as team members.
