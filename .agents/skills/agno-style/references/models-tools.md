# Models & Tools — Agno Patterns

## Public surface

**Models:** `models/__init__.py` is intentionally empty — providers import directly: `from agno.models.anthropic import Claude`. No lazy `__getattr__` here; the per-provider import path is the contract.

**Tools:** `tools/__init__.py` exports a curated `__all__ = ["tool", "Function", "FunctionCall", "Toolkit"]`. The `@tool` decorator (`tools/decorator.py:87`) is the primary entry point; decorated functions become `Function` objects (Pydantic `BaseModel`). `Toolkit` (`tools/toolkit.py:10`) aggregates functions into a named collection.

Most-imported symbols:
- `from agno.models.anthropic import Claude` (provider-specific)
- `from agno.tools import tool, Toolkit` (decorator + base)
- `from agno.tools.function import Function` (type annotation)

## Dominant shapes

**Models:** ABC + provider subclass. `Model` ABC in `models/base.py:127` defines `id`, `name`, `provider`, `response()`, `response_stream()`, plus capability flags (`supports_native_structured_outputs`, `supports_json_schema_outputs`). Each provider subclasses it and overrides identity + provider-specific config — see `Claude` in `models/anthropic/claude.py:71`. Providers live one per directory under `models/`.

**Tools:** Function-centric decorator + Toolkit aggregator. `@tool(...)` wraps a callable into a `Function`. The decorator detects sync vs async (`isasyncgenfunction` / `_is_async_function`) and chooses the wrapper type. Toolkits hold lists of Functions and apply optional filters (`include_tools`, `exclude_tools`).

**Pydantic vs dataclass split:**
- Dataclass: internal config like `MessageData` in `models/base.py:61`
- Pydantic `BaseModel`: public schemas — `Function`, `FunctionCall`, `FunctionExecutionResult` — anywhere validation crosses an LLM/tool boundary

## Naming conventions

- **Model subclass names**: provider name (`Claude`, `OpenAIChat`, `GoogleModel`); subdirectory per provider (`models/anthropic/`, `models/openai/`)
- **Tool names**: keep the function name; Toolkit names use service-suffix (`SlackTools`, `GithubTools`)
- **Method names on Model**: `response()` (sync), `response_stream()` (sync streaming), `aresponse()` / `aresponse_stream()` (async). Hooks: `call_tool()`, retry/cache helpers

## Golden code excerpts

### 1. `@tool` decorator with sync/async detection

`/libs/agno/agno/tools/decorator.py:87–212`

```python
def tool(*args, **kwargs) -> Union[Function, Callable[[F], Function]]:
    """Decorator to convert a function into a Function that can be used by an agent."""

    def decorator(func: F) -> Function:
        @wraps(func)
        def sync_wrapper(*args, **kwargs) -> Any:
            try:
                return func(*args, **kwargs)
            except Exception as e:
                log_error(f"Error in tool {func.__name__!r}: {e!r}")
                raise

        if isasyncgenfunction(func):
            wrapper = async_gen_wrapper
        elif _is_async_function(func):
            wrapper = async_wrapper
        else:
            wrapper = sync_wrapper

        update_wrapper(wrapper, func)
        # construct Function with decorator kwargs (name, description, requires_confirmation, ...)
```

Detects function flavor and picks the right wrapper uniformly — caller writes one decorator regardless of sync/async.

### 2. Model ABC contract

`/libs/agno/agno/models/base.py:127–175`

```python
class Model(ABC):
    id: str
    name: Optional[str] = None
    provider: Optional[str] = None
    model_type: ModelType = ModelType.MODEL

    supports_native_structured_outputs: bool = False
    supports_json_schema_outputs: bool = False
    _tool_choice: Optional[Union[str, Dict[str, Any]]] = None
    system_prompt: Optional[str] = None
    instructions: Optional[List[str]] = None

    tool_message_role: str = "tool"
    assistant_message_role: str = "assistant"

    cache_response: bool = False
    retries: int = 0
    delay_between_retries: int = 1
    exponential_backoff: bool = False
```

Identity, capability flags, and cache/retry policy all on the base. Providers override `id`, `provider`, and the abstract `response()` family.

### 3. Claude provider subclass

`/libs/agno/agno/models/anthropic/claude.py:71–110`

```python
class Claude(Model):
    """A class representing Anthropic Claude model."""

    NON_THINKING_MODELS = {
        "claude-3-haiku-20240307",
        "claude-3-5-haiku-20241022",
    }
    NON_STRUCTURED_OUTPUT_PREFIXES = ("claude-3-",)

    id: str = "claude-sonnet-4-5-20250929"
    name: str = "Claude"
    provider: str = "Anthropic"

    max_tokens: Optional[int] = 8192
    thinking: Optional[Dict[str, Any]] = None
    # ... more Claude-specific config ...
```

Minimal provider override: identity + provider-specific config + capability sets.

## What Ixora can borrow

- **Decorator-first credential gating**: Replace the hardcoded `if EXA_API_KEY` / `if SLACK_TOKEN` blocks in `agents/utils/toolsets.py` with a small registry — e.g., a `@requires_env("EXA_API_KEY")` decorator on each optional toolkit factory, then iterate the registry in `mcp_tools()` callers.
- **`Toolkit(include_tools=[...], exclude_tools=[...])` filtering**: Already used implicitly by `mcp_tools(["performance", "daily_health"])`. Make the filter argument names match Agno's so future `Toolkit` users are immediately at home.
- **`get_model()` factory shape in `agents/base.py:33`**: Already mirrors Agno's per-provider construction. Keep it; add a parallel `get_tools()` that resolves by agent role only if the per-agent overrides table grows past a few rows.
- **Pydantic for boundary types only**: `Function` / `FunctionCall` are Pydantic because they cross the LLM boundary. Ixora's internal helpers (e.g., `LearningConfig`) should stay as plain dataclasses.

## What NOT to borrow

- **Provider-per-directory layout**: Agno has 48 model providers and 100+ tool files. Ixora has one model factory and ~10 toolsets — keep the registry flat under `agents/utils/`.
- **Lazy `__getattr__` in models/__init__.py**: Agno doesn't even use it for models (only for `db/`). Explicit imports are clearer at Ixora's scale.
- **A full `Model` ABC**: Ixora wraps a single provider (Anthropic) via `agents/base.py:get_model()`. An ABC with capability flags would be ceremony without payoff.
