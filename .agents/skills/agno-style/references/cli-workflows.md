# CLI & Workflows — Agno Patterns

## Public surface

- **CLI**: Agno's CLI entry point is `agno.cli.entrypoint.agno_cli` (a `typer.Typer` instance). The infrastructure subcommand is `agno.cli.infra_cli.infra_cli`. **Framework: Typer** (not Click, not argparse).
- **Workflow** (`agno.workflow`): exports `Workflow`, `Step`, `Steps`, `Loop`, `Parallel`, `Condition`, `Router`, plus type hints (`StepInput`, `StepOutput`, `OnError`, `OnReject`, `OnTimeout`, `HumanReview`).
- **Run** (`agno.run`): exports `RunContext` (dataclass) and `RunStatus` (string enum: `PENDING`, `RUNNING`, `COMPLETED`, `PAUSED`, `CANCELLED`, `ERROR`).

## Dominant shapes

**CLI** — Typer-based subcommand groups. A root `typer.Typer(name="...")` is created; nested groups added via `agno_cli.add_typer(infra_subcommands)`. Commands use `@subcommand_group.command()` decorator. Heavy operations (cloud provisioning, dependency resolution) are imported lazily inside command bodies to keep `--help` fast.

**Workflow** — `Workflow` is a regular class (not a dataclass, despite field-style declarations); `Steps` is a `@dataclass` container. Control-flow primitives (`Loop`, `Parallel`, `Condition`, `Router`) are `@dataclass` and compose into the `WorkflowSteps` union type.

**Run** — `RunStatus` is a `str` enum (subclass of both `str` and `Enum`) for trivial JSON serialization. `RunContext` is a `@dataclass` carrying `run_id`, `session_id`, optional `user_id`, `workflow_id`, `dependencies`, `metadata`, `session_state`, `messages`, and runtime factories (`tools`, `knowledge`, `members`).

**Events** — typed dataclasses with `*Event` suffix (`WorkflowStartedEvent`, `StepCompletedEvent`, `StepOutputEvent`). Base class `BaseRunOutputEvent` provides `to_dict()`.

## Naming conventions

- CLI subcommand files: noun-named (`infra_cli.py`, not `infra_commands.py`)
- Command function names: lowercase verbs (`create`, `up`, `down`)
- Workflow primitives: capitalized nouns (`Step`, `Steps`, `Loop`, `Parallel`, `Condition`, `Router`)
- Event classes: `*Event` suffix (`WorkflowStartedEvent`, `StepContinuedEvent`, `StepErrorEvent`)
- Status enums: `*Status` suffix (`RunStatus`, `TaskStatus`)

## Golden code excerpts

### 1. Typer entry point with subcommand dispatch

`/libs/agno_infra/agno/cli/infra_cli.py:20–78`

```python
infra_cli = typer.Typer(
    name="infra",
    short_help="Manage Agent Infrastructure",
    help="""...""",
    no_args_is_help=True,
    add_completion=False,
)

@infra_cli.command(short_help="Create a new AgentOS codebase...")
def create(
    name: Optional[str] = typer.Option(...),
    template: Optional[str] = typer.Option(...),
    print_debug_log: bool = typer.Option(False, "-d", "--debug"),
):
    """Create a new AgentOS Infrastructure project..."""
    if print_debug_log:
        set_log_level_to_debug()
    from agno.infra.operator import create_infra_from_template
    create_infra_from_template(name=name, template=template, url=url)
```

Typer handles arg parsing, help text, and shell completion. Heavy imports happen lazily inside the command body so `--help` stays fast.

### 2. Workflow + Step composition

`/libs/agno/agno/workflow/workflow.py:333–392` and `step.py:73–80`

```python
class Workflow:
    """Pipeline-based workflow execution"""
    name: Optional[str] = None
    id: Optional[str] = None
    steps: Optional[WorkflowSteps] = None
    db: Optional[Union[BaseDb, AsyncBaseDb]] = None
    agent: Optional[WorkflowAgent] = None
    stream: Optional[bool] = None
    stream_events: bool = False
    store_events: bool = False
    metadata: Optional[Dict[str, Any]] = None
    dependencies: Optional[Dict[str, Any]] = None

@dataclass
class Step:
    """A single unit of work in a workflow pipeline"""
    name: Optional[str] = None
    agent: Optional[Agent] = None
    # ... executor options, callbacks, error handling
```

`Workflow` as plain class with named attributes; `Step` as dataclass. `WorkflowSteps` is a union over all composable node types.

### 3. RunStatus enum + RunContext dataclass

`/libs/agno/agno/run/base.py:15–40, 299–308`

```python
@dataclass
class RunContext:
    run_id: str
    session_id: str
    user_id: Optional[str] = None
    workflow_id: Optional[str] = None
    dependencies: Optional[Dict[str, Any]] = None
    metadata: Optional[Dict[str, Any]] = None
    messages: Optional[List[Message]] = None
    tools: Optional[List[Any]] = None
    knowledge: Optional[Any] = None

class RunStatus(str, Enum):
    """State of the main run response"""
    pending = "PENDING"
    running = "RUNNING"
    completed = "COMPLETED"
    paused = "PAUSED"
    cancelled = "CANCELLED"
    error = "ERROR"
```

Execution state as immutable dataclass; status as string enum for JSON-friendly serialization.

## What Ixora can borrow

Ixora currently uses **argparse** across:
- `cli.py` (170 LOC) — root entry point
- `learning/cli.py` (486 LOC) — learning operations
- `auth/cli.py` (280 LOC) — auth key management
- `auth/connections_cli.py` (364 LOC) — connection management
- `parse_mcp_tools.py` (233 LOC) — toolset compiler

**Migration value (Typer over argparse):**
- Less boilerplate per command (function signature → CLI args)
- Built-in `--help` formatting and shell completion
- Type-driven coercion (booleans, enums) without manual handling
- Easier subcommand composition (`add_typer()`)
- Already a dependency of Agno, so no new requirements

**Recommended migration path:** start with the simplest CLI (`auth/cli.py`) as a proof of concept. If it lands cleanly, follow with `learning/cli.py` (highest LOC payoff) and `auth/connections_cli.py`. Leave `cli.py` (root entry point) for last to avoid a double-migration as subcommands move.

**Other patterns:**
- **Lazy imports inside command bodies**: keep `--help` fast by deferring heavy imports (e.g., `from learning.knowledge import ibmi_knowledge`) until the command actually runs.
- **`RunStatus` / `RunContext`**: Ixora agents already inherit these from Agno via the framework — no work needed; just don't shadow them with local definitions.

## What NOT to borrow

- **Full Workflow control-flow algebra** (`Loop`, `Parallel`, `Condition`, `Router`, CEL expressions): Ixora's only workflow (`workflows/security_assessment.py`) is linear. Don't introduce these primitives speculatively.
- **Custom event hierarchies**: Ixora streams via Agno's built-in `RunEvent`, `RunContentEvent`, `WorkflowRunEvent`. Defining Ixora-specific event types would duplicate the upstream type system.
- **Infrastructure-provisioning CLI patterns**: Agno's `infra create`, cloud templates, etc. are framework-author concerns. Ixora is a consumer — no need to replicate.
- **Migrate everything to Typer in one PR**: do it incrementally. The agno-style skill is ammunition for future work, not a forcing function for a giant rewrite.
