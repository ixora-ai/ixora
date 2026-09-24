# Writing Agent Instructions

How to write the mission file for an IBM i agent, and the prompting principles that apply to missions and skills alike. Which text goes in the mission, a skill, or a tool description is set by [AGENT_DESIGN.md](AGENT_DESIGN.md).

## Where the mission fits

The mission is a Markdown file, `agents/instructions/<agent-id>.md`. `build_instructions(..., agent_id=AGENT_ID)` loads it, puts it first, and appends the shared blocks the agent lists:

```python
INSTRUCTIONS = build_instructions(
    GUARDRAILS,          # data protection, scope limits, prompt-injection defense
    DOMAIN_RULES,        # Db2 for i syntax, naming, authority levels
    SQL_POLICY_PRIMARY,  # or SQL_POLICY; plus the SQL discipline
    TOOL_CATALOG,        # list_tools → describe_tool → run_tool / run_write_tool
    LEARNING,            # when to search and save learnings
    FORMATTING,          # response style
    WEB,                 # the query_web tool
    agent_id=AGENT_ID,
)
```

The workflow step agents in `workflows/agents/` pass their mission as a string with `custom_sections=MISSION` instead of `agent_id`.

The blocks already cover safety, SQL discipline, the catalog workflow, learning, formatting, and web research. The mission covers what is specific to this agent; do not restate a block. The blocks are listed in [agents.md](agents.md#instructions).

## Mission structure

The IBM i Agent and Sys Admin Agent missions follow this outline. Use it for a new agent:

```markdown
## Mission

You are the **IBM i <domain> Agent**. Users come to you to <what they need>.
<One or two sentences on what you add beyond raw query output.>

## Scope

**In scope:**
- <kind of request>

**Out of scope, route elsewhere:**
- <kind of request> → <other agent>

## Tool surface

- **<family>** (`tool_a`, `tool_b`): <when to pick it>

## Core behaviors

- **<behavior>.** <one or two sentences>

## Skill loading reflex

- <kind of request> → load **`<reference>`**

## Destructive command discipline

<What to confirm, and how, before a command changes the system.>
```

## Principles

### 1. Write at the right altitude

Give the model heuristics, not scripts. Two failure modes:

Too prescriptive:

```text
If the user asks about library list security AND mentions QSYS, call
check_chgsyslibl_security first, then call find_vulnerable_libraries,
then call analyze_library_list_security. If any result has *PUBLIC
with *CHANGE, classify as CRITICAL.
```

Too vague:

```text
Help the user with library list security questions using the available tools.
```

Right altitude (an investigation pattern, which belongs in a skill):

```text
### Library list security (library_list_all toolset)
For "is our library list secure?":

- `find_vulnerable_libraries`: libraries where *PUBLIC has more than *USE
- `check_chgsyslibl_security`: can *PUBLIC change the system library list?
- `check_library_security`: detailed authority for one library

Investigation pattern:
1. Start with `find_vulnerable_libraries` to find weak points.
2. Drill into flagged libraries with `check_library_security`.
3. Check `check_chgsyslibl_security` for who can change the list.

What to watch for:
- *PUBLIC *ADD on a system library = CWE-426 (search path attack)
- CHGSYSLIBL not *EXCLUDE for *PUBLIC means any user can alter the list
```

The pattern gives a starting path and domain knowledge without hard-coded branches.

### 2. Organize by the user's question, not by toolset

Users ask "is our library list secure?", not "run `find_vulnerable_libraries`". Group by the question.

Organized by toolset (avoid):

```text
## security_vulnerability_assessment tools
- list_user_profiles_vulnerable_to_impersonation
- list_users_who_can_see_all_db2_data
- list_db_files_readable_by_any_user

## library_list_all tools
- find_vulnerable_libraries
- check_library_security
```

Organized by question:

```text
## User profiles and impersonation
For "who has too much access?":
- `list_user_profiles_vulnerable_to_impersonation`: profiles open to
  swap-profile attacks (QSYGETPH/QWTSETP APIs)
- `list_users_who_can_see_all_db2_data`: profiles with *ALLOBJ or *SAVSYS

## Library list security
For "is our library list secure?":
- `find_vulnerable_libraries`: libraries where *PUBLIC has more than *USE
- `check_library_security`: detailed authority for one library
```

### 3. Explain why a rule exists

A rule with its reason generalizes to cases you did not list.

Without a reason:

```text
Always call describe before writing SQL.
```

With a reason:

```text
Call `describe` on every table whose columns you use before writing SQL.
Columns vary by Technology Refresh level, and `validate_sql` only parses
the statement: it does not catch a column that does not exist.
```

### 4. Add IBM i interpretive guidance

Raw results from IBM i services need context the model lacks. Say what the values mean:

```text
What to watch for:
- QSECURITY should be 40 or 50; 30 or below is a red flag.
- QCRTAUT *EXCLUDE is strongest; *CHANGE is the risky default.
- A profile that is impersonable AND has *ALLOBJ is a critical compound risk.
- A disabled profile with *PUBLIC *USE is still exploitable if it has a password.
```

This is what turns data retrieval into analysis.

### 5. Say what to do, then what not to do

Positive instructions work better than prohibitions. Lead with the behavior; keep a short "do not" list for hard limits.

```text
### Core behaviors
- Investigate what the user asks about; answer their specific question.
- Present data with correlations; let the admin decide significance.
- Use IBM i terminology; the user knows the platform.

### Do not
- Run full system scans unless asked.
- Prescribe remediation unless asked.
```

### 6. Make tool choice unambiguous

If a person cannot tell which tool to use, the model cannot either. When two tools sound alike, say when to use each:

```text
- `get_object_authority`: per-user authority on one object (*FILE, *PGM, ...)
  in a library. Use for "who can access this file?"
- `check_library_security`: *PUBLIC authority on a library (*LIB). Use for
  "is this library secured at the container level?"
```

When the distinction is about the tool itself, put it in the tool's description instead, where every agent sees it.

## Formatting

- Use `##` for sections and `###` for subsections. Models parse Markdown headings reliably.
- Put tool names in backticks so the model matches them to real tools.
- Use bold for IBM i values the model must recognize, such as **\*PUBLIC \*CHANGE**.

## Anti-patterns

**Shouting.** Current Claude models follow system prompts closely; capitals and "CRITICAL" cause over-triggering.

```text
# Avoid
CRITICAL: You MUST ALWAYS use find_vulnerable_libraries when the user
asks ANYTHING about library security. This is EXTREMELY IMPORTANT.

# Better
Use `find_vulnerable_libraries` when investigating library list security.
```

**Conflicts without priority.** "Be thorough" and "keep it brief" together leave the model guessing. State the priority: "Lead with the key finding in one or two sentences, then give the supporting data."

**Hard-coded branches.** "If the user says 'health check', call A, then B; if CPU > 80%, call C with subsystem QBATCH" breaks on the first variation. Give an ordered pattern the model can adapt, in the skill.

## Tool scope

Minimal, unambiguous tool sets work better than large, overlapping ones. In Ixora the toolkit registers a fixed set of functions, and catalog tools are discovered through `list_tools`, so the model sees a catalog tool's schema only after `describe_tool`. Keep an agent's toolsets to one domain. When a mission starts needing long "use X, not Y" lists, move the distinction into the tool descriptions or split the agent.

## Reference missions

Read a shipped mission end to end:

- [`agents/instructions/ibmi-sysadmin-agent.md`](../agents/instructions/ibmi-sysadmin-agent.md)
- [`agents/instructions/ibmi-agent.md`](../agents/instructions/ibmi-agent.md)
- [`agents/instructions/ibmi-security-agent.md`](../agents/instructions/ibmi-security-agent.md)

## Further reading

- [Anthropic: Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- [Anthropic: Claude 4.x Prompting Best Practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-4-best-practices)
- [OpenAI: GPT-4.1 Prompting Guide (Agentic Section)](https://developers.openai.com/cookbook/examples/gpt4-1_prompting_guide)
- [Google: Gemini Prompt Design Strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies)
- [Xu et al. (2025): From Prompts to Templates](https://arxiv.org/html/2504.02052v2)
- [Salinas et al. (2024): Does Prompt Formatting Impact LLM Performance?](https://arxiv.org/abs/2411.10541)
- [Li et al. (2025): Content-Format Integrated Prompt Optimization](https://arxiv.org/html/2502.04295v3)
- [Samwald et al. (2024): SPRIG, System Prompt Optimization](https://arxiv.org/abs/2410.14826)
- [Conversation Routines: Prompt Engineering for Task-Oriented Dialog (ICLR 2025)](https://arxiv.org/html/2501.11613v7)
