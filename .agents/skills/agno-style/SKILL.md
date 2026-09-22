---
name: agno-style
description: Apply Agno framework idioms when refactoring or extending Ixora's infrastructure layer. Use when touching `app/`, `auth/`, `agents/utils/`, `knowledge/`, `learning/`, `parse_mcp_tools.py`, or `cli.py`; when adding a new agent/team/workflow that needs to fit existing patterns; or when reviewing PRs that change registry, deployment config, MCP tool wiring, or CLI command surface. Surfaces concrete Agno patterns (dataclass composition, lazy `__getattr__`, Typer subcommands, Protocol-based swap-in, factory + private module split) and — critically — flags which Agno patterns are over-engineering at Ixora's scale and should NOT be borrowed.
---

# agno-style

Reference for "how would Agno itself write this?" when refactoring Ixora's
infrastructure layer. Built from a survey of the upstream Agno source at
the local agno checkout (e.g. `../agno-dev/agno/libs/agno/agno/` in the workspace, or the installed package under `.venv`).

## When to use this skill

- Refactoring or extending any of: `app/registry.py`, `app/deployment.py`,
  `app/factory.py`, `app/main.py`, `auth/`, `agents/utils/`, `knowledge/`,
  `learning/`, `parse_mcp_tools.py`, `cli.py`.
- Adding a new agent / team / workflow and wanting it to fit the established
  shape rather than improvising.
- Reviewing a PR that touches infrastructure wiring.
- Considering "should I introduce a base class / decorator / registry here?" —
  this skill tells you when Agno does and doesn't.

**Do NOT use this skill** for:

- Authoring agent _behavior_ — prompts, instructions, tool selection. Defer to
  `agno-framework:agno-agent` and friends. This skill is about infra plumbing,
  not what an agent says or does.
- General Python style questions unrelated to Agno (PEP 8, typing arcana, etc.).
- Anything in `carbon-ui/` — that's a Next.js frontend, not Python infra.

## The six cross-cutting idioms

Six patterns recur across Agno. Apply them in Ixora when the cost-benefit
matches; pass when it doesn't.

### 1. Lazy `__getattr__` in `__init__.py` for optional providers
Agno's `db/__init__.py` defers Postgres / Mongo / Dynamo imports until you
actually use them — without this, every `import agno` would pull in every
driver. **Apply in Ixora** to `agents/utils/toolsets.py` where `EXA_API_KEY` /
`SLACK_TOKEN` checks gate optional integrations. **Don't apply** to Ixora's
`models/` (we have one provider) or `db/` (we have two — Postgres + SQLite).

### 2. Dataclass-first config; Pydantic only at boundaries
Agno uses `@dataclass` for internal state (`Knowledge`, `MemoryManager`,
`RunContext`, all `db/schemas/`) and Pydantic only where validation crosses an
LLM/HTTP boundary (`Function`, `KnowledgeRow`, `EvalRunRecord`,
`AgentOSConfig`). **Apply in Ixora**: any new internal record should be a
dataclass with `__post_init__` for normalization and `to_dict()` for
serialization. Reserve Pydantic for FastAPI request/response models and YAML
config schemas.

### 3. Factory functions over manual wiring
Agno never asks the user to construct internal types by hand — `tool(...)`,
`Knowledge(...)`, `MemoryManager(...)`, `AgentFactory(...)` all accept config
and return a fully-wired object. **Apply in Ixora**: `learning/factory.py` is
already this; `learning/knowledge.py:ibmi_knowledge` should be a one-liner
calling that factory rather than a parallel construction path.

### 4. Private modules with `_` prefix for impl details
Agno's `agent.py` and `team.py` would each be 3000-line god files without
`_init.py`, `_run.py`, `_tools.py`, `_managers.py`, `_messages.py`,
`_session.py`, `_storage.py`, `_hooks.py`, `_response.py`. Each `_module.py`
owns one concern and is independently testable. **Apply in Ixora** to files
that are getting unwieldy: `learning/cli.py` (486 LOC) → split into
`learning/_storage.py` + `learning/_format.py`, leaving `learning/cli.py` as
thin command dispatch. **Don't apply** prophylactically — the agents/*.py
files (~150 LOC each) are fine as-is.

### 5. ABC + provider subclass for swap-in backends; Protocol for duck typing
Agno uses ABC where the base owns shared init logic and providers override
abstract methods (`Model`, `BaseDb`, `VectorDb`). It uses runtime-checkable
`Protocol` (`KnowledgeProtocol`) where it just wants structural compatibility
without forcing inheritance. **Apply in Ixora** if alternate knowledge or
storage implementations are needed: define a Protocol once, let any compliant
class plug in. **Don't apply** for the sake of mirroring Agno — Ixora has one
vector DB and one knowledge backend.

### 6. Typer for CLIs, with lazy imports inside command bodies
Agno uses Typer (`agno_cli`, `infra_cli`) and defers heavy imports until a
command actually runs, keeping `--help` fast. **Apply in Ixora**: incremental
migration from argparse, starting with the simplest CLI (`auth/cli.py`) and
working up to `learning/cli.py` (486 LOC, biggest payoff). **Don't migrate
everything in one PR** — this is ammunition for ongoing work, not a forcing
function.

## How to use the references

The `references/` directory has one file per Agno subsystem. Each file follows
the same shape: public surface → dominant shapes → naming conventions → 2–3
golden code excerpts → what Ixora can borrow → what NOT to borrow.

| Reference | When to read |
|-----------|--------------|
| [agents-teams.md](references/agents-teams.md) | Touching `agents/base.py`, `agents/utils/`, or thinking about agent class shape |
| [models-tools.md](references/models-tools.md) | Touching `agents/utils/toolsets.py`, `agents/utils/web_context.py`, model selection in `agents/base.py` |
| [knowledge-memory.md](references/knowledge-memory.md) | Touching `knowledge/`, `learning/factory.py`, `learning/knowledge.py` |
| [storage-db.md](references/storage-db.md) | Touching DB construction (`learning/cli.py:_db`, `auth/connections.py`), defining a new schema |
| [app-os-middleware.md](references/app-os-middleware.md) | Touching `app/main.py`, `app/factory.py`, `auth/middleware.py`, FastAPI router setup |
| [cli-workflows.md](references/cli-workflows.md) | Touching any `*cli.py`, `parse_mcp_tools.py`, or `workflows/` |

## Workflow when applying this skill to a refactor

1. **Identify the scope file(s)** you're touching.
2. **Read the relevant reference** from the table above. (You usually need only one.)
3. **Read the current Ixora code** with the reference's "What Ixora can borrow" /
   "What NOT to borrow" sections in mind.
4. **Make the smallest diff** that adopts the relevant pattern. Surgical, not
   restructuring. If a change feels >50 LOC, leave a `# TODO(agno-style)` and
   open an issue rather than ballooning the current PR.
5. **Validate behavior preservation**: run `uv run ruff check .`,
   `uv run mypy . --config-file pyproject.toml`, restart Docker, hit `/health`.

## Anti-patterns to flag during review

If you see any of these in a PR that touches Ixora infra, push back:

- New `Optional[X] = None` field with logic that recomputes its default at every
  use site → make it a real field with a meaningful default in `__init__`.
- A new dict masquerading as a record (e.g., `connection_data: dict[str, Any]`)
  → make it a dataclass.
- Pydantic `BaseModel` for an internal-only struct that doesn't cross a boundary
  → use `@dataclass`.
- Two parallel construction paths for the same object (factory + singleton +
  inline construction) → pick one, route everything through it.
- Per-file argparse boilerplate when a Typer subcommand would do.
- ABCs added "for future providers" with only one current implementation → wait
  for the second provider before generalizing.

## Limits of this skill

This skill is **advisory**. It does not enforce changes — it tells you what
"good" looks like by Agno's standards and lets you decide whether the cost of
adopting a pattern outweighs the benefit. When in doubt, prefer the smallest
diff that preserves existing behavior.
