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
    # JDBC properties for every IBM i job the in-process Mapepire backend
    # opens (same name and format ibmi-mcp-server used). ``access=read call``
    # is the read-only floor: SELECT plus stored-procedure CALL, no direct
    # INSERT/UPDATE/DELETE, enforced by the JDBC driver itself. Setting
    # ``access=all`` also switches off the toolkit's statement-type gates,
    # leaving HITL confirmation as the only brake on writes.
    db2i_jdbc_options: str = Field(
        default="access=read call", alias="DB2i_JDBC_OPTIONS"
    )

    # Row ceiling for ad-hoc SQL and YAML tools on the in-process backend
    # (catalog listings page at 100 in SQL; DDL generation uses its own cap).
    # Results past the ceiling are truncated and flagged in ``meta``.
    ibmi_max_rows: int = Field(default=1000, alias="IBMI_MAX_ROWS")
    # In-process Mapepire pools: jobs per pool, how long an idle job stays
    # open, how many idle jobs the sweeper always keeps (also the boot-time
    # warm-up count for the stack's own connection), and how many pools (one
    # per credential/connection) the process keeps before evicting the
    # least-recently-used idle one.
    mapepire_pool_max_size: int = Field(default=8, alias="MAPEPIRE_POOL_MAX_SIZE")
    mapepire_pool_min_idle: int = Field(default=1, alias="MAPEPIRE_POOL_MIN_IDLE")
    mapepire_pool_idle_timeout_seconds: int = Field(
        default=300, alias="MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS"
    )
    mapepire_max_pools: int = Field(default=32, alias="MAPEPIRE_MAX_POOLS")

    @property
    def jdbc_options(self) -> dict[str, str]:
        """``DB2i_JDBC_OPTIONS`` parsed into a mapping (``key=value;...``).

        ``access`` is always present: when the operator sets unrelated options
        (``naming=sql``) without spelling it out, the read-only floor
        ``access=read call`` is added rather than silently falling back to the
        driver's read/write default. This is the map every job is opened with.
        """
        from mapepire import parse_jdbc_options

        options = parse_jdbc_options(self.db2i_jdbc_options)
        options.setdefault("access", "read call")
        return options

    @property
    def ibmi_read_only(self) -> bool:
        """True unless the operator opened the JDBC job for writes (``access=all``)."""
        access = self.jdbc_options["access"].strip().lower()
        return access in ("read only", "read call")

    rag_url: str = Field(default="http://rag-api:8000", alias="RAG_API_URL")
    rag_timeout: int = Field(default=30, alias="RAG_API_TIMEOUT")

    parallel_api_key: SecretStr | None = Field(default=None, alias="PARALLEL_API_KEY")
    slack_token: SecretStr | None = Field(default=None, alias="SLACK_TOKEN")
