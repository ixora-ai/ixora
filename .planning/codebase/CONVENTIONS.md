# Coding Conventions

**Analysis Date:** 2026-04-11

## Overview

The codebase is split across two main domains:
- **Backend (Python)**: FastAPI with SQLAlchemy, Agno agents, MCP tools
- **Frontend (TypeScript/React)**: Next.js with Carbon Design System

Conventions are language-specific and clearly enforced via linting and type checking.

## Python Conventions

### Naming Patterns

**Files:**
- Snake case: `auth_service.py`, `mcp_tokens.py`, `lazy_mcp.py`
- Test files: `test_auth.py`, `test_deployment_config.py`, `test_tool_yaml.py`

**Functions:**
- Snake case: `generate_key()`, `verify_key()`, `get_engine()`, `resolve_mcp_connection()`
- Private module functions: Leading underscore `_lazy_init()`, `_resolve_mcp_connection()`, `_ensure_table()`
- Constants: Uppercase with underscores: `KEY_PREFIX`, `KEY_BYTE_LENGTH`, `DEFAULT_SCOPES`, `EXEMPT_PATHS`, `_CREATE_TABLE_SQL`

**Classes:**
- PascalCase: `AuthService`, `RateLimiter`, `LazyMCPTools`, `APIKeyAuthMiddleware`, `ConnectionsService`

**Variables:**
- Snake case: `api_key_id`, `conn_svc`, `token_manager`, `auth_header`, `client_ip`
- Private/internal: Leading underscore: `_last_touch`, `_initialized`, `_os_security_key`, `_conn_service`

**Type Hints:**
- Full forward references in annotations: `from __future__ import annotations` at top of file (used throughout)
- TYPE_CHECKING blocks for circular imports: `if TYPE_CHECKING: from auth.connections import ConnectionsService`
- Union types: Use `|` syntax (PEP 604) not `Union[]`: `Engine | None`, `dict[str, Any]`
- Optional: Use `X | None` not `Optional[X]`

### Code Style

**Formatting:**
- Line length: 88 characters (configured in `pyproject.toml`: `[tool.ruff] line-length = 88`)
- Tool: Ruff (linter + formatter)
- Configuration: `pyproject.toml` lines 55-60

**Imports Organization:**
1. Future imports (`from __future__ import annotations`)
2. Standard library imports (`import logging`, `from datetime import datetime`)
3. Third-party imports (`from fastapi import FastAPI`, `from sqlalchemy import text`)
4. Local imports (`from auth.service import AuthService`, `from db.engine import get_engine`)

**Import Style:**
- Absolute imports preferred: `from auth.service import AuthService` not relative paths
- Module-level imports, not inline (except for conditional `TYPE_CHECKING` blocks)
- Explicit imports, not star imports (except `__init__.py` which has F401/F403 exemption in `pyproject.toml`)

Example from `auth/middleware.py`:
```python
from __future__ import annotations

import logging
import time
from os import getenv
from typing import TYPE_CHECKING
from uuid import UUID

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

if TYPE_CHECKING:
    from starlette.types import ASGIApp
    from auth.connections import ConnectionsService
    from auth.mcp_tokens import MCPTokenManager

from auth.context import (
    MCP_AUTH_MODE,
    current_api_key_id,
    mcp_auth_token,
)
from auth.rate_limit import RateLimiter
from auth.service import AuthService
```

### Error Handling

**Pattern:**
- Try/except for expected failure modes
- Log exceptions at appropriate level (info for expected, error for unexpected)
- Return user-safe error messages (never expose internals)
- Re-raise only for truly exceptional conditions

Example from `auth/middleware.py` (lines 226-230):
```python
except Exception:
    logger.exception(
        "Failed to acquire MCP token for connection %s", connection_id
    )
    request.state.mcp_auth_status = "auth-failed"
```

Example from `tools/rag/rag_tools.py` (lines 35-42):
```python
try:
    rag_client = _get_rag_client(agent)
    if not rag_client:
        return "Error: RAG client not available"
    # ... business logic
except Exception as e:
    logger.error(f"Semantic search failed: {str(e)}")
    return f"Error performing semantic search: {str(e)}"
```

**Silent Error Handling:**
- Catch exceptions to prevent cascade failures
- Log with context (file, operation, key details)
- Return safe default or error message string
- Never swallow exceptions without logging

### Logging

**Framework:** Python `logging` module (standard library)

**Setup:**
- Module-level logger: `logger = logging.getLogger(__name__)` (see `auth/middleware.py` line 42)

**Patterns:**
- Info level: `logger.info("auth_success key_prefix=%s ...", key_meta.get("key_prefix"))`
- Warning level: `logger.warning("Rate limit exceeded: ip=%s path=%s", client_ip, path)`
- Error level: `logger.error(f"Semantic search failed: {str(e)}")`
- Exception level: `logger.exception("Failed message")` (auto-includes traceback)

**Style:**
- Use %-formatting for sensitive logs: `"ip=%s path=%s"` with params (avoids f-strings with secrets)
- Include context: don't just log the error, log what operation was happening

### Comments and Docstrings

**Module Docstrings:**
- Triple-quoted docstring immediately after `"""[module description]"""` line
- Explains what the module does, not how
- Example from `auth/middleware.py` (lines 1-12):
```python
"""
API Key Auth Middleware
======================

Starlette middleware that validates API keys on every request.

Skips health/status endpoints. Falls back to OS_SECURITY_KEY if configured.
Sets ``request.state.auth_key`` with key metadata on success.
"""
```

**Class Docstrings:**
- Docstring immediately after class declaration
- Describes responsibilities and key behavior
- Example from `auth/middleware.py` lines 69-82:
```python
class APIKeyAuthMiddleware(BaseHTTPMiddleware):
    """Validate ``Authorization: Bearer <key>`` on every request.

    Auth is skipped when ``AUTH_ENABLED`` is not ``true``.

    Verification order:
    1. Check API keys table (hashed lookup)
    2. Fall back to ``OS_SECURITY_KEY`` env var (legacy single-token)
    3. Reject with 401
    """
```

**Function Docstrings:**
- Present for public functions, optional for private
- First line: one-sentence summary
- Args section with types and descriptions
- Returns section if function returns a value
- Example from `agents/utils/lazy_mcp.py` lines 22-30:
```python
class LazyMCPTools(MCPTools):
    """MCPTools that defers connection until auth credentials are available.

    Lifecycle:
    1. ``connect()`` at startup — no token → register name-only stubs
    2. ``connect()`` during agent run — token available → real MCP connect
    """
```

**Inline Comments:**
- Rare, only for non-obvious logic
- Typically above problematic lines, not to the right
- Example from `auth/middleware.py` line 28: `# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.`

**Section Separators:**
- Use comment blocks to organize code within classes/modules
- Example from `auth/middleware.py` lines 69-71:
```python
# ------------------------------------------------------------------
# connect() — called by Agno at startup AND before each agent run
# ------------------------------------------------------------------
```

### Function Design

**Size:**
- Aim for <50 lines per function (pragmatic, not dogmatic)
- Break out helpers for complex control flow
- Example: `_resolve_mcp_connection()` in `auth/middleware.py` is ~95 lines but clearly structured with comments

**Parameters:**
- Use keyword-only args where appropriate: `def get_model(model_id: str | None = None, *, agent_id: str | None = None, team: bool = False)`
- Max 3-4 positional params before using `*` (seen in `auth/connections.py`)

**Return Values:**
- Return tuple instead of modifying args
- Return None only for void operations
- Prefer dict/dataclass for multiple return values (used in connection service)
- Example from `auth/rate_limit.py`: returns `(allowed: bool, headers: dict)` tuple

### Module Design

**Exports:**
- `__all__` list at module level when defining public API
- Example from `agents/base.py` lines 16-22:
```python
__all__ = [
    "_AGENT_DEFAULTS",
    "_TEAM_DEFAULTS",
    "default_storage",
    "get_embedder",
    "get_model",
]
```

**Barrel Files:**
- `__init__.py` imports and re-exports public symbols
- Typically used in package structure (`agents/__init__.py`, `auth/__init__.py`)
- Ruff linter ignores F401/F403 in `__init__.py` per `pyproject.toml`

## TypeScript/React Conventions

### Naming Patterns

**Files:**
- Components: PascalCase with `.tsx`: `EntityTile.tsx`, `StudioPage.tsx`, `StudioPageClient.tsx`
- Types: PascalCase with `.ts`: `knowledge.ts`, `traces.ts`, `os.ts`
- Utilities: camelCase with `.ts`: handled in Next.js app structure

**Component Names:**
- PascalCase: `function EntityTile()`, `export default function StudioPageClient()`

**Props Interfaces:**
- PascalCase with Props suffix: `interface EntityTileProps`, `interface KnowledgeContent`
- Example from `carbon-ui/src/components/home/EntityTile.tsx` lines 10-13:
```typescript
interface EntityTileProps {
  entity: AgentDetails | TeamDetails
  entityType: 'agent' | 'team'
}
```

**Event Handlers:**
- camelCase with `handle` prefix: `handleTileClick()`, `handleViewConfig()`, `handleChange()`
- Example from `EntityTile.tsx` lines 23-32:
```typescript
function handleTileClick() {
  router.push(chatUrl)
}

function handleViewConfig(e: React.MouseEvent) {
  e.stopPropagation()
  setConfigEntityId(entity.id)
  setConfigEntityType(entityType)
  router.push('/config')
}
```

**Type Names:**
- Type unions: CamelCase with descriptive names: `ContentStatus`, `ContentType`
- Discriminated unions for status types: `'processing' | 'completed' | 'failed'`
- Example from `carbon-ui/src/types/knowledge.ts` lines 1-3:
```typescript
export type ContentStatus = 'processing' | 'completed' | 'failed'
export type ContentType = 'file' | 'web' | 'text' | string
```

### Code Style

**Formatting:**
- Controlled by Next.js defaults (no explicit `.prettierrc` in carbon-ui)
- TypeScript strict mode enabled: `"strict": true` in `tsconfig.json`
- Target: ES2017 per `tsconfig.json`

**Type Annotations:**
- Explicit return types on functions: `function handleTileClick(): void`
- Explicit parameter types: `function handleViewConfig(e: React.MouseEvent)`
- Use `|` for unions: `AgentDetails | TeamDetails`
- Use explicit `Record<K, V>` for object maps: `Record<string, unknown>`

**Import Organization:**
- Path aliases configured in `tsconfig.json`: `@/*` maps to `./src/*`
- Use path aliases: `import { EntityTile } from '@/components/home/EntityTile'` not relative paths
- Group imports: React/Next → Carbon UI → types → custom components
- Example from `EntityTile.tsx` lines 1-8:
```typescript
'use client'

import { useRouter } from 'next/navigation'
import { ClickableTile, Tag } from '@carbon/react'
import { Chat } from '@carbon/icons-react'
import { getEntityIcon } from '@/lib/entityIcons'
import { useStore } from '@/store'
import type { AgentDetails, TeamDetails } from '@/types/os'
```

**Styling:**
- Inline styles with CSS variables from Carbon theme
- Example from `EntityTile.tsx` lines 38-44:
```typescript
style={{
  display: 'flex',
  flexDirection: 'column',
  padding: '1.25rem',
  height: '100%',
  borderLeft: '3px solid var(--cds-border-interactive, #0f62fe)',
}}
```

### JSX/TSX Conventions

**Client Components:**
- Mark with `'use client'` directive at top of file (required for hooks)
- Example from `StudioPageClient.tsx` line 1: `'use client'`

**Component Structure:**
- Props interface at top
- Component function
- Internal event handlers with arrow functions or nested functions
- Return JSX
- Example from `EntityTile.tsx` lines 10-129

**Event Binding:**
- Use arrow functions for inline handlers: `onClick={handleTileClick}`
- Use nested function defs for complex logic: `function handleViewConfig(e: React.MouseEvent) { ... }`
- Always call `e.stopPropagation()` when needed

**Conditional Rendering:**
- Ternary for single condition: `{entity.model?.model && <Tag ...>}`
- Never render `false`/`null`/`undefined` directly (safe but verbose)

### Error Handling

**Pattern:**
- Try/catch in async operations
- Return error state in component state
- Display user-friendly error messages
- Log errors for debugging

### Comments

**Minimal comments:**
- Focus on "why" not "what" (code is readable)
- Use comments for non-obvious logic or important flow
- Example from `EntityTile.tsx` line 47: `{/* Header: title + icon */}`

## Linting & Type Checking

### Python

**Ruff Configuration (`pyproject.toml`):**
- Line length: 88
- Exclude: `.venv*`
- Per-file ignores: `__init__.py` ignores F401 (unused import) and F403 (wildcard import)

**MyPy Configuration (`pyproject.toml`):**
- `check_untyped_defs: true` — require types on all definitions
- `no_implicit_optional: true` — no implicit Optional
- `warn_unused_configs: true` — catch unused mypy config
- `plugins: ["pydantic.mypy"]` — Pydantic integration
- Excluded: `.venv*`, `tmp/`, `tests/`, `_archive/`, `services/`
- Overrides: Ignore missing imports for external packages (pgvector, agno, yaml, etc.)
- Override: Tools RAG module ignores all errors (legacy)

### TypeScript

**Configuration (`carbon-ui/tsconfig.json`):**
- Strict mode: `true`
- Source target: ES2017
- Module resolution: bundler
- Path aliases: `@/*` → `./src/*`
- JSX: react-jsx

**Linting:**
- Next.js built-in linting (command: `npm run lint`)
- No explicit ESLint or Prettier config (using Next.js defaults)

---

*Convention analysis: 2026-04-11*
