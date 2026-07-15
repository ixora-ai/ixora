"""Agent-facing configuration: YAML model overlay, tool lists, identity helpers.

Environment-variable parsing lives in the top-level ``config/`` package
(see :mod:`config.settings`). This module layers ``agent_models.yaml`` on
top of those env-derived defaults to preserve the existing precedence:

    env var  >  agent_models.yaml  >  hardcoded fallback

Tool name lists, multi-system identity helpers, and well-known paths stay
here because they're not env-driven — they're project constants consumed
by agent modules.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from config import settings

# ---------------------------------------------------------------------------
# Model config: agent_models.yaml overlay
# Precedence: env (via config.settings) > YAML defaults > hardcoded fallback
# ---------------------------------------------------------------------------

_CONFIG_PATH = Path(__file__).resolve().parents[1] / "agent_models.yaml"
_MODEL_CONFIG: dict[str, Any] = {}
if _CONFIG_PATH.is_file():
    _MODEL_CONFIG = yaml.safe_load(_CONFIG_PATH.read_text()) or {}

_DEFAULTS = _MODEL_CONFIG.get("defaults", {})
AGENT_OVERRIDES: dict[str, dict[str, str]] = _MODEL_CONFIG.get("agents", {}) or {}

DEFAULT_MODEL_ID = (
    settings.models.agent_model
    or _DEFAULTS.get("model")
    or "anthropic:claude-sonnet-4-6"
)
# Team members and team leaders inherit the base model unless explicitly
# overridden — one configured model flows to everything by default. A cheaper
# team-member model or a heavier leader model is opt-in (IXORA_TEAM_MODEL /
# IXORA_LEADER_MODEL, or the per-agent team_model / leader_model YAML keys).
DEFAULT_TEAM_MODEL_ID = (
    settings.models.team_model or _DEFAULTS.get("team_model") or DEFAULT_MODEL_ID
)
DEFAULT_LEADER_MODEL_ID = (
    settings.models.leader_model or _DEFAULTS.get("leader_model") or DEFAULT_MODEL_ID
)
# Model used by ContextProvider sub-agents. When None (the default), each
# provider inherits the calling agent's model. Set IXORA_CONTEXT_PROVIDER_MODEL
# to pin every provider's sub-agent to a single model (e.g. Haiku for cost).
CONTEXT_PROVIDER_MODEL_ID: str | None = (
    settings.models.context_provider_model
    or _DEFAULTS.get("context_provider_model")
    or None
)
# Optional extraction-model override. When unset, learning stores fall
# through to the agent's own primary model via agno's default injection.
DEFAULT_LEARNING_MODEL_ID: str | None = (
    settings.models.learning_model or _DEFAULTS.get("learning_model") or None
)


def resolve_context_provider_model_id(agent_model_id: str) -> str:
    """Model ID for a ContextProvider's internal sub-agent.

    Precedence: IXORA_CONTEXT_PROVIDER_MODEL > caller-supplied (inherit).
    """
    return CONTEXT_PROVIDER_MODEL_ID or agent_model_id


EMBEDDING_MODEL = (
    settings.models.embedding_model
    or _DEFAULTS.get("embedding_model")
    or "text-embedding-3-small"
)
EMBEDDING_PROVIDER = (
    settings.models.embedding_provider
    or _DEFAULTS.get("embedding_provider")
    or "openai"
)

# ---------------------------------------------------------------------------
# System identity (multi-system deployments)
# ---------------------------------------------------------------------------

SYSTEM_ID = settings.system.system_id
SYSTEM_NAME = settings.system.system_name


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
# Service URLs (re-exported for backward compatibility)
# ---------------------------------------------------------------------------

MCP_URL = settings.mcp.url
MCP_UPSTREAM_URL = settings.mcp.upstream_url

# Surface the Parallel.ai key here so startup logging can warn when unset.
# The actual consumer (ParallelMCPBackend) reads the env var directly.
PARALLEL_API_KEY = (
    settings.tools.parallel_api_key.get_secret_value()
    if settings.tools.parallel_api_key
    else ""
)

# ---------------------------------------------------------------------------
# Agent skills directory
# ---------------------------------------------------------------------------

SKILLS_DIR = Path(__file__).resolve().parents[1] / ".skills"

# ---------------------------------------------------------------------------
# Agent builder + local tool discovery
# ---------------------------------------------------------------------------

ENABLE_BUILDER = settings.features.enable_builder
USER_TOOLS_DIR = settings.tools.user_tools_dir
PROJECT_TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
# RAM-backed dir where DB-stored custom tool YAML is materialized just-in-time
# for the ``ibmi`` CLI (which reads tools only from a filesystem path). Prefer
# tmpfs (``/dev/shm``) on Linux/containers; fall back to the OS temp dir on
# hosts without it (e.g. macOS dev).
_SHM_DIR = Path("/dev/shm")
IBMI_TOOLS_RAMDIR = (
    _SHM_DIR / "ixora-ibmi-tools"
    if _SHM_DIR.is_dir()
    else Path(tempfile.gettempdir()) / "ixora-ibmi-tools"
)
# Bundled ``ibmi`` CLI — the execution backend for Agent-Builder agents.
IBMI_CLI = settings.tools.ibmi_cli
IBMI_CLI_TIMEOUT = settings.tools.ibmi_cli_timeout


def _ensure_user_tools_dir() -> None:
    """Create USER_TOOLS_DIR when the agent builder is enabled.

    Best-effort: the default path (``/data/user_tools``) is writable
    inside Docker but not on host machines, so a read-only-filesystem
    error here must not break ``import agents.config``.
    """
    if not ENABLE_BUILDER:
        return
    try:
        USER_TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


_ensure_user_tools_dir()
