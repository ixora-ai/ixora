# Testing Patterns

**Analysis Date:** 2026-04-11

## Test Framework

### Runner

**Framework:** pytest

**Configuration:**
- No `pytest.ini` or `pyproject.toml` pytest section (uses defaults)
- Implied: pytest auto-discovers `test_*.py` and `*_test.py` files
- Test directory: `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tests/`

**Run Commands:**

```bash
# Run all tests
pytest

# Run specific test file
pytest tests/test_auth.py

# Run specific test class
pytest tests/test_auth.py::TestKeyGeneration

# Run specific test
pytest tests/test_auth.py::TestKeyGeneration::test_generate_key_has_prefix

# Verbose output
pytest -v

# Stop on first failure
pytest -x
```

### Assertion Library

**Built-in:** pytest assertions (`assert` keyword)

- No third-party assertion library (pytest's built-in assertions are sufficient)
- Standard `assert` statements with optional messages

Example from `tests/test_auth.py` line 27:
```python
def test_generate_key_is_unique(self) -> None:
    keys = {AuthService.generate_key() for _ in range(100)}
    assert len(keys) == 100
```

## Test File Organization

### Location

**Pattern:** Co-located in `/tests/` directory parallel to source

- Source: `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/agents/`, `/auth/`, `/app/`, `/db/`
- Tests: `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/tests/`
- Not: co-located with source files (separate tests/ directory)

### Naming

**Convention:** `test_<module>.py`

- `test_auth.py` — tests for `auth/*` modules
- `test_tool_yaml.py` — tests for YAML tool definitions
- `test_deployment_config.py` — tests for deployment configuration
- `test_db_application_tools.py` — tests for application tools
- Consistent prefix: all start with `test_`

### File Structure

```
tests/
├── __init__.py
├── conftest.py              # Shared fixtures and helpers
├── test_auth.py
├── test_backup_tools.py
├── test_communication_tools.py
├── test_db_application_tools.py
├── test_db_utility_tools.py
├── test_deployment_config.py
├── test_spool_tools.py
├── test_storage_tools.py
├── test_structured_outputs.py
├── test_tool_yaml.py
└── test_application_tools.py
```

Total: 18 test files

## Test Structure

### Test Classes

**Organization:** Group related tests in classes with `Test` prefix

- `class TestKeyGeneration:` — tests for key generation
- `class TestRateLimiter:` — tests for rate limiting
- `class TestMiddlewareDisabled:` — tests for disabled auth
- `class TestMiddlewareExemptPaths:` — tests for exempt paths
- `class TestMiddlewareAuthRequired:` — tests for auth validation
- `class TestDependencies:` — tests for dependency injection
- `class TestYamlStructure:` — parametrized tests for YAML files

Example from `tests/test_auth.py` lines 24-51:

```python
class TestKeyGeneration:
    def test_generate_key_has_prefix(self) -> None:
        key = AuthService.generate_key()
        assert key.startswith(KEY_PREFIX)

    def test_generate_key_is_unique(self) -> None:
        keys = {AuthService.generate_key() for _ in range(100)}
        assert len(keys) == 100

    def test_generate_key_length(self) -> None:
        key = AuthService.generate_key()
        # ixr_ prefix (4) + base64url of 32 bytes (~43 chars)
        assert len(key) > 40
```

### Test Methods

**Naming:** `test_<what_is_being_tested>`

- Descriptive names that document the test
- No generic names like `test_it` or `test_case_1`
- Examples: `test_generate_key_has_prefix()`, `test_rate_limit_returns_429()`, `test_json_schema_validation()`

**Return Type:** All return `None` (assertion-based, no return value)

Example from `tests/test_auth.py` line 25:
```python
def test_generate_key_has_prefix(self) -> None:
    key = AuthService.generate_key()
    assert key.startswith(KEY_PREFIX)
```

### Fixtures

**Definition Location:** `tests/conftest.py`

**Pattern:** Pytest `@pytest.fixture` decorator

Example from `conftest.py` lines 16-28:

```python
@pytest.fixture
def tools_dir() -> Path:
    return TOOLS_DIR

@pytest.fixture
def json_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text())

@pytest.fixture
def all_yaml_files() -> list[Path]:
    return sorted(TOOLS_DIR.glob("*.yaml"))
```

**Usage:** Fixtures injected as function parameters

Example from `tests/test_tool_yaml.py` lines 71-76:

```python
@pytest.mark.parametrize("yaml_file", _YAML_FILES, ids=_YAML_IDS)
class TestYamlStructure:
    def test_parses_without_errors(self, yaml_file: Path) -> None:
        """YAML file must parse without errors."""
        data = yaml.safe_load(yaml_file.read_text())
        assert isinstance(data, dict)
```

### Helper Functions

**Location:** `conftest.py` for shared helpers

Example from `conftest.py` lines 36-50:

```python
def load_yaml(path: Path) -> dict[str, Any]:
    """Parse a YAML file and return the root dict."""
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict), f"{path.name}: root must be a mapping"
    return data

def get_all_tools_from_yaml(data: dict[str, Any]) -> dict[str, Any]:
    """Extract the 'tools' section from parsed YAML."""
    return data.get("tools", {})
```

**Usage:** Import and call directly in tests

Example from `tests/test_tool_yaml.py` lines 71-84:

```python
def test_parses_without_errors(self, yaml_file: Path) -> None:
    """YAML file must parse without errors."""
    data = yaml.safe_load(yaml_file.read_text())
    assert isinstance(data, dict)

def test_has_tools_section(self, yaml_file: Path) -> None:
    """Every YAML file must define at least one tool."""
    data = load_yaml(yaml_file)
    tools = get_all_tools_from_yaml(data)
    assert isinstance(tools, dict) and len(tools) > 0
```

## Test Patterns

### Unit Tests (No Database)

**Example:** `tests/test_auth.py` — `TestKeyGeneration`, `TestRateLimiter`

**Pattern:**
1. Call function/method
2. Assert result

Example from `tests/test_auth.py` lines 38-50:

```python
def test_hash_key_is_sha256(self) -> None:
    key = "ixr_test-key-123"
    expected = hashlib.sha256(key.encode()).hexdigest()
    assert AuthService.hash_key(key) == expected

def test_hash_key_is_deterministic(self) -> None:
    key = AuthService.generate_key()
    assert AuthService.hash_key(key) == AuthService.hash_key(key)
```

### Integration Tests (Middleware with TestClient)

**Example:** `tests/test_auth.py` — `TestMiddlewareDisabled`, `TestMiddlewareExemptPaths`, `TestMiddlewareAuthRequired`

**Setup Pattern:**
1. Create FastAPI app with routes
2. Add middleware
3. Create TestClient
4. Make requests
5. Assert responses

Example from `tests/test_auth.py` lines 117-144:

```python
def _build_app() -> FastAPI:
    """Create a minimal FastAPI app with routes (no middleware yet)."""
    from auth.middleware import APIKeyAuthMiddleware

    app = FastAPI()

    @app.get("/health")
    def _health():
        return {"status": "ok"}

    @app.get("/protected")
    def _protected():
        return {"data": "secret"}

    app.add_middleware(APIKeyAuthMiddleware)
    return app

class TestMiddlewareDisabled:
    """When AUTH_ENABLED is not true, everything passes through."""

    def test_no_auth_required(self) -> None:
        with patch.dict(os.environ, {"AUTH_ENABLED": "false"}, clear=False):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/protected")
        assert resp.status_code == 200
```

### Validation Tests (Parametrized)

**Example:** `tests/test_tool_yaml.py` — `TestYamlStructure`

**Pattern:**
1. Collect all test inputs (e.g., all YAML files)
2. Parametrize with `@pytest.mark.parametrize`
3. Run same test on each input
4. Use `ids` parameter for readable output

Example from `tests/test_tool_yaml.py` lines 24-67:

```python
# Collect all YAML files at module level for parametrize
_YAML_FILES = sorted(TOOLS_DIR.glob("*.yaml"))
_YAML_IDS = [f.stem for f in _YAML_FILES]

@pytest.mark.parametrize("yaml_file", _YAML_FILES, ids=_YAML_IDS)
class TestYamlStructure:
    """Structural tests applied to every YAML file."""

    def test_parses_without_errors(self, yaml_file: Path) -> None:
        """YAML file must parse without errors."""
        data = yaml.safe_load(yaml_file.read_text())
        assert isinstance(data, dict)

    def test_has_tools_section(self, yaml_file: Path) -> None:
        """Every YAML file must define at least one tool."""
        data = load_yaml(yaml_file)
        tools = get_all_tools_from_yaml(data)
        assert isinstance(tools, dict) and len(tools) > 0
```

## Mocking

### Framework

**Tool:** `unittest.mock` (standard library)

- `MagicMock` for creating mock objects
- `patch` for replacing objects/functions
- `patch.dict` for environment variables

### Patterns

**Mock Service/Database Objects:**

Example from `tests/test_auth.py` lines 149-160:

```python
def test_health_exempt(self) -> None:
    mock_svc = MagicMock()
    mock_svc.verify_key.return_value = None
    with (
        patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
        patch("auth.middleware.AuthService", return_value=mock_svc),
        patch("auth.middleware.RateLimiter"),
    ):
        app = _build_app()
        client = TestClient(app)
        resp = client.get("/health")
    assert resp.status_code == 200
```

**Pattern:**
1. Create mock with `MagicMock()`
2. Set return values: `mock_svc.verify_key.return_value = None`
3. Use `patch()` context manager to replace real implementation
4. Verify behavior

**Mock Context Manager:**

Use `with` statement for patch scope (preferred):

```python
with patch("auth.middleware.AuthService", return_value=mock_svc):
    # Test code here
    ...
# Mock is automatically cleaned up
```

**Patch Multiple Objects:**

Use multiple context managers:

```python
with (
    patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
    patch("auth.middleware.AuthService", return_value=mock_svc),
    patch("auth.middleware.RateLimiter", return_value=mock_rl),
):
    # All patches active here
    ...
```

### What to Mock

**Mock These:**
- External services (databases, APIs)
- Time-dependent functions (use fixed time in tests)
- Expensive operations
- Non-deterministic behavior

**Don't Mock:**
- Pure functions (test the real implementation)
- Standard library utilities
- Your own utility functions (test them separately)
- Business logic (test it with real data)

## Fixtures and Factories

### Test Data

**Helper Functions in `conftest.py`:**

```python
def load_yaml(path: Path) -> dict[str, Any]:
    """Parse a YAML file and return the root dict."""
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict), f"{path.name}: root must be a mapping"
    return data
```

**Fixture-Based Setup:**

Example from `conftest.py` lines 16-28:

```python
@pytest.fixture
def tools_dir() -> Path:
    return TOOLS_DIR

@pytest.fixture
def json_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text())
```

**Test Data Creation:**

Example from `tests/test_deployment_config.py` lines 17-40:

```python
def _write(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path

def test_resolve_defaults_when_config_missing(tmp_path: Path) -> None:
    plan = resolve_deployment_plan(tmp_path / "missing.yaml")
    assert "ibmi-team" in plan.selected_keys["teams"]

def test_team_selection_auto_adds_dependencies(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "deployment.yaml",
        """
include_dependencies: true
agents: []
teams:
  - ibmi-team
workflows: []
knowledge: []
""".strip(),
    )
    plan = resolve_deployment_plan(config)
    assert "ibmi-team" in plan.selected_keys["teams"]
```

**Pattern:**
- Use `tmp_path` pytest fixture for temporary files
- Create test data in nested helpers
- Clean up happens automatically with `tmp_path`

## Coverage

### Requirements

**Not enforced:** No `[tool.coverage]` section in `pyproject.toml`

- No minimum coverage threshold
- Coverage measurement available but optional

### View Coverage

```bash
# Generate coverage report
pytest --cov=. --cov-report=html

# View report
open htmlcov/index.html
```

## Async Testing

### Pattern

**Use `asyncio` for async test setup:**

Example from `tests/test_auth.py` lines 290-313:

```python
class TestDependencies:
    def _run(self, coro) -> None:  # type: ignore[no-untyped-def]
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(coro)
        finally:
            loop.close()

    def test_require_scope_admin_bypasses(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("some:scope")
        request = MagicMock()
        request.state.scopes = ["admin"]
        self._run(check(request))
```

**Pattern:**
1. Create new event loop
2. Run coroutine with `loop.run_until_complete()`
3. Always close loop in finally block

## Error Testing

### Pattern

**Use `pytest.raises` for expected exceptions:**

Example from `tests/test_auth.py` lines 305-313:

```python
def test_require_scope_missing_raises_403(self) -> None:
    from auth.dependencies import require_scope

    check = require_scope("admin")
    request = MagicMock()
    request.state.scopes = ["agents:run"]
    with pytest.raises(HTTPException) as exc_info:
        self._run(check(request))
    assert exc_info.value.status_code == 403
```

**Pattern:**
1. Use `pytest.raises(ExceptionType)` context manager
2. Capture exception info with `as exc_info`
3. Assert exception properties: `exc_info.value.status_code`

## Best Practices

### Test Organization

- **One test class per logical unit** (e.g., `TestKeyGeneration`, `TestRateLimiter`)
- **One assertion per test** (or related assertions for same behavior)
- **Descriptive names** that explain what's being tested
- **Fixtures at module level** in `conftest.py`

### Test Quality

- **Test behavior, not implementation** — focus on what function does, not how
- **Use meaningful assertions** — `assert len(keys) == 100` is better than just `assert keys`
- **Test edge cases** — empty input, None, negative numbers, duplicates
- **Keep tests fast** — mock slow operations
- **Keep tests isolated** — no test should depend on another test's state

### Common Patterns

**Test Missing Data:**
```python
def test_has_tools_section(self, yaml_file: Path) -> None:
    """Every YAML file must define at least one tool."""
    data = load_yaml(yaml_file)
    tools = get_all_tools_from_yaml(data)
    assert isinstance(tools, dict) and len(tools) > 0
```

**Test Consistency:**
```python
def test_hash_key_is_deterministic(self) -> None:
    key = AuthService.generate_key()
    assert AuthService.hash_key(key) == AuthService.hash_key(key)
```

**Test Boundaries:**
```python
def test_allows_under_limit(self) -> None:
    rl = RateLimiter(max_requests=5, window_seconds=60)
    for _ in range(5):
        allowed, _ = rl.check("test-key")
        assert allowed is True

def test_blocks_over_limit(self) -> None:
    rl = RateLimiter(max_requests=3, window_seconds=60)
    for _ in range(3):
        rl.check("test-key")
    allowed, headers = rl.check("test-key")
    assert allowed is False
```

---

*Testing analysis: 2026-04-11*
