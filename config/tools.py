"""External tool settings — IBM i execution (Mapepire), user tool dir, RAG API, web context, Slack."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ToolSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    user_tools_dir: Path = Field(
        default=Path("/data/user_tools"), alias="IXORA_USER_TOOLS_DIR"
    )

    # Per-call ceiling for every IBM i tool call (one Mapepire request; each
    # result page gets its own deadline). Keeps its historical name.
    ibmi_tool_timeout_seconds: int = Field(default=30, alias="MCP_TOOL_TIMEOUT_SECONDS")

    # Row ceiling for ad-hoc SQL and YAML tools on the in-process backend
    # (catalog listings page at 100 in SQL; DDL generation uses its own cap).
    # Results past the ceiling are truncated and flagged in ``meta``.
    ibmi_max_rows: int = Field(default=1000, alias="IBMI_MAX_ROWS")
    # In-process Mapepire pools (one per stored connection): jobs per pool,
    # how long an idle job stays open, how many idle jobs the sweeper always
    # keeps, and how many pools the process keeps before evicting the
    # least-recently-used idle one. JDBC options belong to each connection.
    mapepire_pool_max_size: int = Field(default=8, alias="MAPEPIRE_POOL_MAX_SIZE")
    mapepire_pool_min_idle: int = Field(default=1, alias="MAPEPIRE_POOL_MIN_IDLE")
    mapepire_pool_idle_timeout_seconds: int = Field(
        default=300, alias="MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS"
    )
    mapepire_max_pools: int = Field(default=32, alias="MAPEPIRE_MAX_POOLS")

    # Toolbox processes (toolbox/supervisor.py): how long one with no run and
    # no call in flight lives, how many the API runs at once, and how many
    # calls each runs at once (the bound on the sessions or requests a
    # process opens on any source). A source that serves free-form SQL beside
    # other tools opens two pools or clients per process (its own and its
    # ``__free`` copy), so 12 processes keep one Postgres source that sets no
    # pool size under 96 sessions (two pools of the default 4 each); a
    # document's own pool_max_conns raises that bound. A login that several
    # sources or agents use holds that many for each.
    toolbox_idle_seconds: float = Field(default=900, alias="IXORA_TOOLBOX_IDLE_SECONDS")
    toolbox_max_processes: int = Field(
        default=12, ge=1, alias="IXORA_TOOLBOX_MAX_PROCESSES"
    )
    toolbox_max_calls: int = Field(default=16, ge=1, alias="IXORA_TOOLBOX_MAX_CALLS")

    rag_url: str = Field(default="http://rag-api:8000", alias="RAG_API_URL")
    rag_timeout: int = Field(default=30, alias="RAG_API_TIMEOUT")

    parallel_api_key: SecretStr | None = Field(default=None, alias="PARALLEL_API_KEY")
    slack_token: SecretStr | None = Field(default=None, alias="SLACK_TOKEN")
