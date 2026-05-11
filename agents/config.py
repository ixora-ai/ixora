"""Centralized environment variable parsing and project-wide constants.

All model configuration, MCP URLs, API keys, and tool lists live here.
Agent modules should import from here (or via re-exports in agents.base).
"""

from __future__ import annotations

from os import getenv
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Model config: agent_models.yaml -> env-var overrides -> hardcoded fallbacks
# ---------------------------------------------------------------------------

_CONFIG_PATH = Path(__file__).resolve().parents[1] / "agent_models.yaml"
_MODEL_CONFIG: dict[str, Any] = {}
if _CONFIG_PATH.is_file():
    _MODEL_CONFIG = yaml.safe_load(_CONFIG_PATH.read_text()) or {}

_DEFAULTS = _MODEL_CONFIG.get("defaults", {})
AGENT_OVERRIDES: dict[str, dict[str, str]] = _MODEL_CONFIG.get("agents", {}) or {}

DEFAULT_MODEL_ID = getenv(
    "IXORA_AGENT_MODEL", _DEFAULTS.get("model", "anthropic:claude-sonnet-4-6")
)
DEFAULT_TEAM_MODEL_ID = getenv(
    "IXORA_TEAM_MODEL", _DEFAULTS.get("team_model", "anthropic:claude-haiku-4-5")
)
# Optional extraction-model override. When unset, learning stores fall
# through to the agent's own primary model via agno's default injection
# (agno/learn/machine.py::_create_*_store + agno/agent/_init.py).
DEFAULT_LEARNING_MODEL_ID: str | None = (
    getenv("IXORA_LEARNING_MODEL") or _DEFAULTS.get("learning_model") or None
)
EMBEDDING_MODEL = getenv(
    "IXORA_EMBEDDING_MODEL", _DEFAULTS.get("embedding_model", "text-embedding-3-small")
)
EMBEDDING_PROVIDER = getenv(
    "IXORA_EMBEDDING_PROVIDER", _DEFAULTS.get("embedding_provider", "openai")
)

# ---------------------------------------------------------------------------
# System identity (multi-system deployments)
# ---------------------------------------------------------------------------
# When set, agents tag their names and IDs with the system name so users
# can distinguish which IBM i system they're working with.
# Set by ixora.sh in multi-system mode.

SYSTEM_ID = getenv("IXORA_SYSTEM_ID", "")
SYSTEM_NAME = getenv("IXORA_SYSTEM_NAME", "")


def system_agent_name(base_name: str) -> str:
    """Append system name to agent display name if in multi-system mode."""
    if SYSTEM_NAME:
        return f"{base_name} ({SYSTEM_NAME})"
    return base_name


def system_agent_id(base_id: str) -> str:
    """Append system ID to agent ID if in multi-system mode."""
    if SYSTEM_ID:
        return f"{base_id}--{SYSTEM_ID}"
    return base_id


# ---------------------------------------------------------------------------
# Service URLs
# ---------------------------------------------------------------------------

MCP_URL = getenv("MCP_URL", "http://ibmi-mcp-server:3010/mcp")

# Upstream MCP server URL (used by the auth proxy when MCP_AUTH_MODE=ibmi)
MCP_UPSTREAM_URL = getenv("MCP_UPSTREAM_URL", "http://ibmi-mcp-server:3010")

# ---------------------------------------------------------------------------
# Parallel.ai web search MCP (research capabilities)
# ---------------------------------------------------------------------------
# ParallelMCPBackend reads PARALLEL_API_KEY itself; surfacing it here keeps
# credential handling discoverable next to the other API-key envs and lets
# startup logging warn when it is unset (the backend falls back to the
# rate-limited keyless endpoint in that case).

PARALLEL_API_KEY = getenv("PARALLEL_API_KEY", "")

# ---------------------------------------------------------------------------
# SQL tool lists (built-in to ibmi-mcp-server v0.4.1+)
# ---------------------------------------------------------------------------

CORE_SQL_TOOLS = [
    "describe_sql_object",
    "validate_query",
    "execute_sql",
]
SQL_TOOLS = [
    *CORE_SQL_TOOLS,
    "list_schemas",
    "list_tables_in_schema",
    "get_table_columns",
    "get_related_objects",
]
SQL_CONFIRMATION_TOOLS = ["execute_sql"]

SYSTEM_ACTION_TOOLS = ["execute_cl_command", "execute_pase_command"]

# ---------------------------------------------------------------------------
# Agent skills directory
# ---------------------------------------------------------------------------

SKILLS_DIR = Path(__file__).resolve().parents[1] / ".agents" / "skills"

# ---------------------------------------------------------------------------
# IBM i CLI (local agent builder)
# ---------------------------------------------------------------------------

ENABLE_BUILDER = bool(getenv("IXORA_ENABLE_BUILDER", ""))
USER_TOOLS_DIR = Path(getenv("IXORA_USER_TOOLS_DIR", "/data/user_tools"))
PROJECT_TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
IBMI_CLI = getenv("IBMI_CLI", "ibmi")
IBMI_CLI_TIMEOUT = int(getenv("IBMI_CLI_TIMEOUT", "120"))

# When true, agents talk to the local ``ibmi`` binary via IBMiCLITools
# instead of connecting to ibmi-mcp-server. Read at import time — flipping
# it requires a container restart (same as IXORA_ENABLE_BUILDER).
CLI_MODE = getenv("IXORA_CLI_MODE", "false").lower() in ("true", "1", "yes")


def _ensure_user_tools_dir() -> None:
    """Create USER_TOOLS_DIR when the agent builder is enabled.

    Called at import time so agent_builder can rely on the directory
    existing before any tool is written to it.
    """
    if ENABLE_BUILDER:
        USER_TOOLS_DIR.mkdir(parents=True, exist_ok=True)


_ensure_user_tools_dir()
