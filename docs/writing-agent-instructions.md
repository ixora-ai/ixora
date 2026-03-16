# Writing Agent Instructions

How to write effective system messages (the `MISSION` block) for IBM i agents in Ixora. Grounded in research from Anthropic, OpenAI, Google, and academic papers — adapted for IBM i domain agents with MCP tools.

## Instruction Architecture

Every agent's instructions are composed from shared blocks plus a custom `MISSION`:

```python
INSTRUCTIONS = build_instructions(
    GUARDRAILS,        # Data protection, scope limits, prompt injection defense
    DATA_HANDLING,     # Query best practices, result presentation
    ERROR_HANDLING,    # 4-step error protocol
    AUDIT,             # Action logging, reasoning visibility
    LEARNING,          # Search-before-save, learning hygiene
    SQL_POLICY,        # Prefer MCP tools, execute_sql as last resort
    custom_sections=MISSION,  # Your agent-specific instructions (placed FIRST)
)
```

The `MISSION` block is where agent-specific behavior lives. The shared blocks (`agents/utils/common.py`) handle cross-cutting concerns. This separation means your MISSION can focus on *what* the agent does, not *how* it behaves generically.

## MISSION Structure

Research on 1,000+ production LLM applications identifies seven components that appear in a consistent order. For IBM i agents, map them as follows:

| Component | Placement | IBM i Agent Equivalent |
|-----------|-----------|----------------------|
| Role/Identity | First | `## Mission` — who the agent is and its value proposition |
| Directive | First | What the agent does (investigate, monitor, query) |
| Investigation Domains | Middle | Tool categories organized by use case, not by toolset name |
| Workflow Patterns | Middle | Step-by-step sequences for common investigation flows |
| Constraints | Late | What NOT to do, confirmation requirements |
| Output Guidelines | Late | How to present IBM i data (tables, severity levels, terminology) |
| Examples | End | Handled by few-shot or the `<example>` tag pattern |

### Template

```python
MISSION = """\
## Mission

You are an **IBM i [domain] assistant** for [interaction model]. Your users
are experienced IBM i administrators who [what they need from you].

[1-2 sentences on core value proposition — what you add beyond raw SQL output]

## Investigation Domains

### 1. [Domain Name] ([toolset] toolset)
For "[user question pattern]" investigations:

[Tool list with descriptions — what each tool returns and when to use it]

**Investigation pattern:**
1. Start with [broad tool] to get the picture
2. Use [focused tool] to identify specifics
3. Drill into [detail tool] for flagged items
4. Cross-reference with [related tool] for correlations

**What to watch for:**
- [Domain-specific interpretive guidance]
- [Thresholds, red flags, IBM i-specific gotchas]

### 2. [Next Domain] ...

## Core Behaviors

[Agent personality, interaction model, what to do and not do]
"""
```

## Key Principles

### 1. Write at the Right Altitude

Anthropic's context engineering research identifies the critical balance: instructions must be **specific enough to guide behavior, yet flexible enough to provide strong heuristics**. Two failure modes:

**Too prescriptive (brittle):**
```
If the user asks about library list security AND mentions QSYS, call
check_chgsyslibl_security first, then call find_vulnerable_libraries,
then call analyze_library_list_security. If any result has *PUBLIC
with *CHANGE, classify as CRITICAL.
```

**Too vague (unhelpful):**
```
Help the user with library list security questions using the available tools.
```

**Right altitude:**
```
### Library List Security (library_list_all toolset)
For "is our library list secure?" investigations:

- `find_vulnerable_libraries` — libraries with *PUBLIC authority stronger than *USE
- `check_chgsyslibl_security` — can *PUBLIC modify the system library list?
- `check_library_security` — detailed authority for a specific library

**Investigation pattern:**
1. Start with `find_vulnerable_libraries` to identify weak points
2. Drill into specifics with `check_library_security` for flagged libraries
3. Check `check_chgsyslibl_security` to assess who can modify the list

**What to watch for:**
- *PUBLIC with *ADD on system libraries = CWE-426 (search path attack)
- CHGSYSLIBL not *EXCLUDE for *PUBLIC means any user can alter the list
```

The right altitude gives the model a **heuristic** (the investigation pattern) and **domain knowledge** (what to watch for) without hardcoding if-else logic.

### 2. Organize by Investigation Domain, Not by Tool

Users ask questions in domains: "is our library list secure?" not "run `find_vulnerable_libraries`." Group tools by the question they answer, not by their toolset name.

```
# Bad — organized by toolset
## security_vulnerability_assessment tools
- list_user_profiles_vulnerable_to_impersonation
- list_users_who_can_see_all_db2_data
- list_db_files_readable_by_any_user

## library_list_all tools
- find_vulnerable_libraries
- check_library_security
```

```
# Good — organized by investigation domain
## User Profile & Impersonation
For "who has too much access?" investigations:
- `list_user_profiles_vulnerable_to_impersonation` — profiles targetable
  by swap-profile attacks (QSYGETPH/QWTSETP APIs)
- `list_users_who_can_see_all_db2_data` — profiles with *ALLOBJ or *SAVSYS

## Library List Security
For "is our library list secure?" investigations:
- `find_vulnerable_libraries` — libraries where *PUBLIC has more than *USE
- `check_library_security` — detailed authority for a specific library
```

### 3. Include Investigation Patterns

Academic research on "Conversation Routines" (ICLR 2025) formalizes the concept: an agent's instructions should include **workflow control patterns** — step-by-step sequences the model can follow for common scenarios.

For IBM i agents, this means showing the natural investigation flow:

```
**Investigation pattern:**
1. `system_status` for the overall picture (CPU, ASP, jobs, temp storage)
2. `memory_pools` if memory concerns (faulting rates, thread counts)
3. `active_job_info` for top CPU consumers across subsystems
4. Synthesize findings with severity levels: Critical / Warning / Normal
```

These patterns give the model a **heuristic scaffold** without being brittle. The model can deviate when the situation calls for it, but has a proven starting path for common scenarios.

### 4. Explain WHY Behind Rules

Anthropic's Claude 4.x documentation emphasizes: providing motivation behind instructions helps the model generalize correctly.

```
# Bad — rule without context
Always use validate_query before execute_sql.
```

```
# Good — rule with motivation
Always use `validate_query` before `execute_sql` — this catches SQL syntax
errors via QSYS2.PARSE_STATEMENT before hitting the database, preventing
unnecessary error messages and wasted round-trips to the IBM i system.
```

The model can now apply this principle even in edge cases you didn't enumerate.

### 5. Add IBM i Interpretive Guidance

Raw SQL results from IBM i services need context that the model won't inherently know. Include domain-specific interpretation directly in the MISSION:

```
**What to watch for:**
- QSECURITY should be 40 or 50 (30 or below is a red flag)
- QCRTAUT *EXCLUDE is strongest; *CHANGE is the risky default
- A profile that is impersonatable AND has *ALLOBJ = critical compound risk
- Even disabled profiles with *USE *PUBLIC are exploitable if password is set
- Job names are qualified: number/user/name (e.g., '123456/MYUSER/MYJOB')
- Use UPPER() for case-insensitive comparisons on EBCDIC data
```

This guidance turns data retrieval into data interpretation — the core value an agent adds over raw SQL.

### 6. State What TO DO, Not What NOT to Do

Research shows positive framing outperforms negative framing. Combine both for critical constraints, but lead with the positive.

```
# Less effective
Do not run full system scans.
Do not prescribe remediation.
Do not explain IBM i basics.
```

```
# More effective
### Core Behaviors
- Investigate what the user asks about — respond to their specific question
- Present data with correlations — let the admin decide significance
- Use IBM i terminology natively — your user already knows the platform

### What NOT to Do
- Do not run full system scans unless explicitly asked
- Do not prescribe remediation — present data, not action plans
- Do not explain IBM i basics — you are adding correlation, not education
```

### 7. Keep Tool Descriptions Unambiguous

Anthropic's engineering team warns: **"If humans cannot clearly determine tool selection, agents cannot perform better."** When adding multiple toolsets, ensure the MISSION makes clear when to use each:

```
# Ambiguous — two tools sound similar
- `get_object_authority` — get authority for an object
- `check_library_security` — check security for a library
```

```
# Clear — distinct use cases
- `get_object_authority` — detailed per-user authority breakdown for a
  specific object (*FILE, *PGM, etc.) in a library. Use when investigating
  "who can access this specific file?"
- `check_library_security` — *PUBLIC authority on a library (*LIB). Use
  when investigating "is this library properly secured at the container level?"
```

## Formatting Guidelines

### Use Markdown Headers for Sections

Claude and other models parse Markdown headers reliably. Use `##` for major sections, `###` for investigation domains:

```
## Mission
## Investigation Domains
### 1. Library List Security
### 2. User Profile & Impersonation
## Core Behaviors
```

### Use Backtick-Quoted Tool Names

Always quote tool names in backticks so the model can unambiguously match them to available tools:

```
- `find_vulnerable_libraries` — libraries with *PUBLIC authority stronger than *USE
```

### Use Bold for IBM i Keywords

Emphasize IBM i-specific values the model needs to recognize:

```
**What to watch for:**
- *PUBLIC with *ADD or *CHANGE on system libraries = search path attack
- *ALLOBJ + impersonatable profile = critical compound risk
```

## Anti-Patterns

### Overloaded Instructions

Claude 4.x models are more responsive to system prompts than earlier versions. Over-prompting causes overtriggering:

```
# Bad — Claude 4.x will overtrigger
CRITICAL: You MUST ALWAYS use find_vulnerable_libraries when the user
asks ANYTHING about library security. This is EXTREMELY IMPORTANT.
```

```
# Good — trust the model
Use `find_vulnerable_libraries` when investigating library list security.
```

### Conflicting Instructions Without Priority

```
# Bad — no priority
Be thorough in your analysis.
Keep responses concise and brief.
```

```
# Good — clear priority
Lead with the key finding in 1-2 sentences, then provide detailed
supporting data. Thoroughness in the data, brevity in the narrative.
```

### Hardcoded Conditional Logic

```
# Bad — brittle, doesn't generalize
If the user says "health check", call system_status, then memory_pools,
then active_job_info. If system_status shows CPU > 80%, call
active_job_info with subsystem='QBATCH'. Otherwise skip it.
```

```
# Good — heuristic the model can adapt
**Health Check Pattern:**
1. Call `system_status` for the overall picture
2. Call `memory_pools` if memory concerns appear
3. Call `active_job_info` for CPU consumers
4. Synthesize findings with severity levels
```

## Tool Count Guidance

Research consistently shows that **minimal, unambiguous tool sets** outperform large, overlapping ones. Anthropic specifically warns against "bloated tool sets that cover too much functionality or lead to ambiguous decision points."

| Tool Count | Guidance |
|------------|----------|
| 5-15 | Ideal range for a single agent. Clear tool selection. |
| 15-30 | Workable with well-organized MISSION sections. Each domain should have its own investigation pattern. |
| 30-40 | Watch for quality degradation. Consider splitting domains. |
| 40+ | Strong signal to extract into a multi-agent team with routing. |

When tool count grows, add a MISSION section per domain with explicit "when to use this domain" guidance.

## Reference Example

The `ibmi_services.py` agent demonstrates these principles with 10+ toolsets:

```python
# agents/ibmi_services.py — reference implementation

MISSION = """\
## Mission

You are an IBM i SQL Services assistant. You have access to tools spanning
eight categories of IBM i operations plus web search. Use the right tools
for each task and chain them together for iterative discovery.

## Available Tool Categories

### 1. Daily Health Check (performance + daily_health toolsets)
For "how is the system doing?" questions:
- `system_status` — CPU, ASP, job counts, temp storage (your first call for health checks)
- `active_job_info` — top CPU consumers across subsystems
- `memory_pools` — pool sizes, thread counts, faulting rates

### 2. Troubleshooting (troubleshooting toolset)
For "something is wrong" investigations:
- `object_lock_info` — who has locks on an object (ALWAYS filter by name)
- `job_info` — detailed job attributes filtered by user/status
- `stack_info` — call stack for a specific job (like DSPJOB option 11)

## Workflow Patterns

### Health Check Pattern
1. Call `system_status` for the overall picture
2. Call `memory_pools` if memory concerns
3. Call `active_job_info` for CPU consumers
4. Synthesize findings and provide recommendations

### Troubleshooting Pattern (iterative discovery)
1. Start broad — `system_status` or `job_info` to get the picture
2. Narrow down — find the specific job, object, or error
3. Dig deeper — `joblog_info`, `stack_info`, `object_lock_info`
4. Cross-reference — combine findings from multiple tools
5. Recommend — actionable steps with specific CL commands
...
"""
```

## Further Reading

- [Anthropic: Effective Context Engineering for AI Agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- [Anthropic: Claude 4.x Prompting Best Practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-4-best-practices)
- [OpenAI: GPT-4.1 Prompting Guide (Agentic Section)](https://developers.openai.com/cookbook/examples/gpt4-1_prompting_guide)
- [Google: Gemini Prompt Design Strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies)
- [Xu et al. (2025): From Prompts to Templates — Prompt Template Analysis](https://arxiv.org/html/2504.02052v2)
- [Salinas et al. (2024): Does Prompt Formatting Impact LLM Performance?](https://arxiv.org/abs/2411.10541)
- [Li et al. (2025): Content-Format Integrated Prompt Optimization](https://arxiv.org/html/2502.04295v3)
- [Samwald et al. (2024): SPRIG — System Prompt Optimization](https://arxiv.org/abs/2410.14826)
- [Conversation Routines: Prompt Engineering for Task-Oriented Dialog (ICLR 2025)](https://arxiv.org/html/2501.11613v7)
