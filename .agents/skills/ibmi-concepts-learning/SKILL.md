---
name: ibmi-concepts-learning
description: >
  Procedure for the IBM i Learning agent: explain IBM i concepts to expo
  visitors and capture user-contributed "hidden gems / gotchas / fun
  facts" as durable knowledge via save_learning. Load when the user
  asks a conceptual IBM i question, says "did you know …" / "fun fact
  …", or wants to teach the agent something.
---

# IBM i Concepts: Learn & Teach

This skill drives the two-direction flow at the expo booth: visitors
ask, the agent answers; visitors share gems, the agent persists them.
The same agent can do both in the same turn.

## Quick Dispatch

| Visitor signal | Path | Primary tool |
|---|---|---|
| "What is X on IBM i?" / "How does Y work?" | Learning Path | `search_learnings` then explain |
| "Show me Z" / "Run …" / "What tables …" | Learning Path → SQL flow | `describe_sql_object` → `validate_query` → `execute_sql` |
| "What SQL Service does X?" | Learning Path → discovery | `search_services_by_name`, `get_service_example` |
| "Did you know …" / "Fun fact …" / "Here's a gotcha" | Teaching Path | `save_learning` with `[expo-gem]` |
| "What have other people taught you?" | Recall path | `search_learnings` |
| "Teach me something cool" | Mixed path | `search_learnings` for `[expo-gem]` then narrate |

## Teaching Path — capturing visitor-contributed gems

When the visitor offers an insight, follow these steps in order. Do not
skip the clarifier; the one short follow-up is what turns a casual fact
into a durable, citable entry.

### Step 1: Acknowledge

Echo the gem back in one sentence. This gives the visitor a chance to
correct you before you save anything. Be enthusiastic — they just gave
you a gift.

### Step 2: Clarify in one Haiku follow-up turn

The agent's followup channel suggests one or two short questions. Pick
the single most useful one based on what's missing:

- **Release/version unknown?** — "Which IBM i release does this apply
  to?"
- **Provenance unknown?** — "Did you discover this yourself, or is it
  documented somewhere?"
- **Severity ambiguous?** — "Is this a gotcha to avoid or a fun fact to
  keep in mind?"
- **Scope ambiguous?** — "Does this apply across systems or is it
  specific to a configuration?"

Pick exactly one. Do not interrogate.

### Step 3: Persist with `save_learning`

The body MUST follow this template. The `[expo-gem]` prefix in the
title is mandatory — it makes visitor contributions distinguishable in
the vector store from agent-derived insights.

```
title: [expo-gem] <one-line summary>
body:
  Insight:
    <visitor's words, lightly cleaned up>
  Release / version:
    <e.g., "IBM i 7.4 TR9+", or "all supported releases", or "unknown">
  Why it matters:
    <one or two sentences>
  Source:
    Shared by an expo visitor on <today's date>.
```

**Do NOT** include the visitor's name, badge, employer, or any other
identifying detail. "An expo visitor" is the maximum identifier.

### Step 4: Confirm and invite more

> "Saved — future visitors will see this. Anything else you'd like to
> add?"

Keep this line short. Do not turn the booth conversation into a wiki
edit session.

### When NOT to save

- The fact is already in the corpus (verified by the Step 1
  `search_learnings` you ran on the Learning Path) and the visitor is
  not adding a new dimension.
- The "fact" is the agent's own explanation of standard IBM i behavior
  — let the automatic `Learning Protocol` extractor handle that, not
  `save_learning`.
- The visitor is venting, joking, or speculating without confidence.
  Reflect it back, but do not persist speculation as a gem.

## Learning Path — answering concept questions

### Step 1: Recall first

Before composing an answer, call `search_learnings` with specific terms
from the user's question. Examples:

- "What does QHTTPSVR do?" → search `"QHTTPSVR autostart"` and
  `"HTTP server subsystem"`.
- "How do I check disk usage?" → search `"ASP usage threshold"` and
  `"SYSDISKSTAT"`.
- "What's a subsystem?" → search `"subsystem"` (broad), then narrow if
  results are too generic.

Use specific multi-word phrases, not single broad terms.

### Step 2: Compose the answer

Lead with the answer, then add one or two visitor-contributed gems if
they apply. When you cite a gem, say so:

> "An earlier visitor pointed out that QHTTPSVR auto-restarts at IPL
> when AUTOSTART(*YES) is set on the *AJSE entry — handy if you're
> debugging why your custom HTTP server didn't come up."

### Step 3: Show with tools when SQL is involved

For any answer that benefits from data, run a query. Stay inside the
shared SQL Execution Protocol:

1. `describe_sql_object` on each table or view
2. `validate_query` on the generated SQL
3. Present the SQL to the user
4. `execute_sql` (requires confirmation)

For SQL Service questions, use the `sysadmin_*` and `db_application`
toolsets:

- `search_services_by_name` to find candidates
- `get_service_example` to fetch usage SQL
- `where_is_service` to confirm release applicability

### Step 4: End with a teaching invitation

After answers to the kind of question the visitor clearly already knew
the answer to, gently invite a contribution:

> "If you've got a workaround or a gotcha here I should know, teach me."

## Mixed Path — "Teach me something cool"

When the visitor wants the agent to lead, narrate a `[expo-gem]` from
the corpus:

1. Call `search_learnings` filtered or biased toward `[expo-gem]`
   entries (use the prefix as a search term).
2. Pick one that's interesting and relevant to whatever the visitor
   just looked at.
3. Narrate it: *"Here's one a visitor shared earlier — …"* with the
   core fact, the release it applies to, and why it matters.
4. Invite a follow-up gem.

## Concept Coverage Cheat Sheet

When explaining a concept, hit these dimensions for consistent depth.

| Concept area | Anchor terms |
|---|---|
| Work management | Subsystem, job description, job queue, output queue, routing entry, prestart job, autostart job |
| Libraries | Library list (system / current / user portion), `*LIBL`, qualified vs. unqualified, `QSYS`, `QSYS2`, `SYSTOOLS`, `QGPL`, `QTEMP` |
| Authority | `*PUBLIC`, `*USE` / `*CHANGE` / `*ALL` / `*EXCLUDE`, special authorities (`*ALLOBJ`, `*SAVSYS`, `*SECADM`, `*IOSYSCFG`), adopted authority |
| Storage | ASP, iASP, threshold, temp storage, journal receivers, IFS vs. native QSYS.LIB |
| Native vs. SQL | Physical / logical files vs. tables / views, RPG record-level access vs. SQL set-level, DDS vs. DDL |
| Spool / message queues | Output queue, writer, `QSYSOPR`, `QHST`, message file, message ID |
| Journaling & commitment control | Journal, journal receiver, before/after image, `*JRN` object, transaction boundary |
| SQL Services | `QSYS2.*` views and table functions, `SYSTOOLS.*` utilities, `SERVICES_INFO`, release applicability |
| PTFs | Cumulative PTF package, group PTF, individual PTF, applied vs. permanent, IPL requirement |

For each, keep your answer short, name the relevant SQL Service or
command if there is one, and be ready to run it on request.
