# Agents & Teams — Agno Patterns

## Public surface

### Exports from `agent/__init__.py`
- **Agent, AgentSession** — Core classes
- **AgentFactory, RemoteAgent** — Factory and remote variants
- **Toolkit, Function, Message** — Tool and messaging types
- **RunEvent, RunOutput, RunOutputEvent** — Event stream types (re-exported from `agno.run.agent`)
- **get_agent_by_id, get_agents** — Registry accessors

### Exports from `team/__init__.py`
- **Team** — Core class
- **TeamFactory, RemoteTeam** — Factory and remote variants
- **Task, TaskList, TaskStatus** — Task management (when mode=tasks)
- **TeamRunEvent, TeamRunOutput, TeamRunOutputEvent** — Event stream types

### Most-imported symbols across Agno
1. `from agno.agent import Agent` — 51 uses
2. `from agno.team.team import Team` — 54 uses
3. `from agno.agent._init import …` — 10+ uses (init helpers)
4. `from agno.team._hooks import …` — 21 uses (team hooks)
5. `from agno.team.mode import TeamMode` — 12 uses

## Dominant shapes

**Class style:** `@dataclass(init=False)` on both `Agent` (`agent/agent.py:68`) and `Team` (`team/team.py:72`). 100+ class-var fields with type annotations, then a hand-written `__init__` that delegates to private module helpers. Auto-generated `__init__` is skipped because the signature complexity outweighs the boilerplate it would save.

**Composition pattern:** Public class delegates execution to private modules. The Agent class never contains the run loop directly — it imports and calls into:
- `_init.py` — id/debug/default-model setup (idempotent functions)
- `_run.py` — sync/async run loops, 300+ lines
- `_tools.py` — tool resolution and execution
- `_managers.py` — background tasks (memory, learning, cultural knowledge)
- `_messages.py` — message building and context assembly
- `_session.py` — session lifecycle
- `_storage.py` — persistence
- `_hooks.py` — pre/post-hook execution (Team-specific)
- `_response.py` — output parsing, structured responses

Each module is single-purpose — `_run.py` never touches memory; `_tools.py` never touches session state.

## Naming conventions

**File names**
- Public classes: `agent.py`, `team.py` (lowercase, no underscore)
- Internal helpers: `_init.py`, `_run.py`, `_tools.py`, `_messages.py`, `_managers.py`, `_storage.py`, `_hooks.py`, `_session.py`, `_response.py`
- Variants: `remote.py` (RemoteAgent, RemoteTeam), `factory.py` (AgentFactory, TeamFactory)
- Domain-specific: `task.py`, `mode.py`

**Class names**
- `Agent`, `Team` — base public classes (one-word imperative nouns)
- `AgentFactory`, `TeamFactory` — `<Class>Factory` suffix
- `RemoteAgent`, `RemoteTeam` — `Remote<Class>` prefix
- `AgentSession`, `TeamSession` — `<Class>Session`
- `RunOutput`, `RunEvent` — verb + noun

**Function/method names**
- `run` / `arun` — sync vs async (`a` prefix for async, no suffix for sync)
- `run_stream` / `arun_stream` — streaming variants
- `_run_agent`, `_run_team` — private orchestrators (leading underscore)
- `set_id`, `set_debug`, `set_default_model` — init helpers in `_init.py`
- `make_memories`, `make_followups` — factory helpers in `_managers.py`
- `get_agent_by_id`, `get_agents` — public accessors

## Golden code excerpts

### 1. Agent class definition shape

`/libs/agno/agno/agent/agent.py:68–375`

```python
@dataclass(init=False)
class Agent:
    # --- Agent settings ---
    model: Optional[Model] = None
    fallback_models: Optional[List[Union[Model, str]]] = None
    fallback_config: Optional[FallbackConfig] = None
    name: Optional[str] = None
    id: Optional[str] = None

    # --- User settings ---
    user_id: Optional[str] = None

    # --- Session settings ---
    session_id: Optional[str] = None
    session_state: Optional[Dict[str, Any]] = None
    add_session_state_to_context: bool = False
    enable_agentic_state: bool = False

    # ... 90+ more fields organized into logical sections ...

    def __init__(self, *, model: Optional[Union[Model, str]] = None, ...):
        _init.set_id(self)
        _init.set_debug(self)
        _init.set_default_model(self)
```

Pure field registry with hand-written `__init__` that delegates to module-level functions instead of embedding initialization logic in the class.

### 2. Internal module wiring (`_init.py` helpers)

`/libs/agno/agno/agent/_init.py:42–78`

```python
def set_id(agent: Agent) -> None:
    if agent.id is None:
        agent.id = generate_id_from_name(agent.name)

def set_debug(agent: Agent, debug_mode: Optional[bool] = None) -> None:
    debug_level: Literal[1, 2] = (
        cast(Literal[1, 2], int(env)) if (env := getenv("AGNO_DEBUG_LEVEL")) in ("1", "2")
        else agent.debug_level
    )
    if agent.debug_mode or debug_mode or getenv("AGNO_DEBUG", "false").lower() == "true":
        set_log_level_to_debug(level=debug_level)
    else:
        set_log_level_to_info()

def set_default_model(agent: Agent) -> None:
    if agent.model is None:
        agent.model = OpenAIResponses(id="gpt-5.4")
```

Initialization as a series of pure functions taking the agent and mutating it in-place. Each function is single-purpose and individually testable.

### 3. Team composition with member delegation

`/libs/agno/agno/team/team.py:72–114`

```python
@dataclass(init=False)
class Team:
    """A class representing a team of agents."""

    members: Union[List[Union[Agent, "Team"]], Callable[..., List]]

    model: Optional[Model] = None
    fallback_models: Optional[List[Union[Model, str]]] = None
    fallback_config: Optional[FallbackConfig] = None

    mode: Optional[TeamMode] = None
    respond_directly: bool = False
    delegate_to_all_members: bool = False
    determine_input_for_members: bool = True
    max_iterations: int = 10
```

`members` is recursive (`Union[Agent, Team]`) and can be a callable factory. Execution modes control whether the leader processes member responses or returns them directly.

## What Ixora can borrow

- **Private-module organization for `agents/utils/`**: Ixora's `agents/utils/lazy_mcp.py` (173 LOC) already does one thing well. Apply the same discipline elsewhere — e.g., split `agents/utils/toolsets.py` credential-gating into `agents/utils/_credentials.py` if it grows.
- **Init helpers as pure functions**: Ixora's `agents/base.py` `get_model()` and `get_embedder()` are already pure. Keep that style; resist the urge to add stateful caches to them.
- **Callable factory for tools** at the agent level: Ixora's 11 agents call `mcp_tools(["x", "y"])` directly. That's already the right shape — don't introduce a Toolkit class for the sake of mirroring Agno.

## What NOT to borrow

- **`@dataclass(init=False)` + 100-field class definitions**: Agno's Agent has 90+ fields because it supports every model provider, every storage backend, every hook surface. Ixora's agents are config-driven via `agents/base.py:build_instructions()` — keep them small.
- **Per-class `_init.py` / `_run.py` split**: The 9-private-module split is justified by Agno's 1500-line Agent class. Ixora's agents are <200 LOC each — splitting them would obscure rather than clarify.
- **AgentFactory / RemoteAgent**: Ixora has no remote-agent use case. Don't introduce these abstractions speculatively.
- **TeamFactory and recursive `members`**: Ixora's `teams/ibmi_team.py` is a flat list. Recursive composition is unused.
