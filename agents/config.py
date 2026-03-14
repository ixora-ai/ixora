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
_AGENT_OVERRIDES: dict[str, dict[str, str]] = _MODEL_CONFIG.get("agents", {}) or {}

DEFAULT_MODEL_ID = getenv(
    "IXORA_AGENT_MODEL", _DEFAULTS.get("model", "anthropic:claude-sonnet-4-6")
)
DEFAULT_TEAM_MODEL_ID = getenv(
    "IXORA_TEAM_MODEL", _DEFAULTS.get("team_model", "anthropic:claude-haiku-4-5")
)
EMBEDDING_MODEL = getenv(
    "IXORA_EMBEDDING_MODEL", _DEFAULTS.get("embedding_model", "text-embedding-3-small")
)
EMBEDDING_PROVIDER = getenv(
    "IXORA_EMBEDDING_PROVIDER", _DEFAULTS.get("embedding_provider", "openai")
)

# ---------------------------------------------------------------------------
# Service URLs
# ---------------------------------------------------------------------------

MCP_URL = getenv("MCP_URL", "http://ibmi-mcp-server:3010/mcp")

# Upstream MCP server URL (used by the auth proxy when MCP_AUTH_MODE=ibmi)
MCP_UPSTREAM_URL = getenv("MCP_UPSTREAM_URL", "http://ibmi-mcp-server:3010")

# ---------------------------------------------------------------------------
# Exa search MCP (research capabilities)
# ---------------------------------------------------------------------------

EXA_API_KEY = getenv("EXA_API_KEY", "")
EXA_MCP_URL = (
    f"https://mcp.exa.ai/mcp?exaApiKey={EXA_API_KEY}&tools="
    "web_search_exa,"
    "get_code_context_exa,"
    "company_research_exa,"
    "crawling_exa,"
    "people_search_exa"
)

# ---------------------------------------------------------------------------
# SQL tool lists (built-in to ibmi-mcp-server v0.4.1+)
# ---------------------------------------------------------------------------

SQL_TOOLS = [
    "execute_sql",
    "validate_query",
    "describe_sql_object",
    "list_schemas",
    "list_tables_in_schema",
    "get_table_columns",
    "get_related_objects",
]
SQL_CONFIRMATION_TOOLS = ["execute_sql"]

# ---------------------------------------------------------------------------
# Agent skills directory
# ---------------------------------------------------------------------------

SKILLS_DIR = Path(__file__).resolve().parents[1] / ".agents" / "skills"
