"""External tool settings — user tool dir, RAG API, web context, Slack."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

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

    # Bundled ``ibmi`` CLI — the execution backend for Agent-Builder agents.
    ibmi_cli: str = Field(default="ibmi", alias="IBMI_CLI")
    ibmi_cli_timeout: int = Field(default=120, alias="IBMI_CLI_TIMEOUT")
    # Execution backend for static agents' IBMiToolkit: "mcp" (ibmi-mcp-server,
    # default), "mapepire" (in-process WebSocket client — prototype), or "cli".
    ibmi_backend: Literal["mcp", "cli", "mapepire"] = Field(
        default="mcp", alias="IBMI_TOOLKIT_BACKEND"
    )
    # JDBC properties for every IBM i job the in-process Mapepire backend
    # opens (same name and format the MCP server reads). ``access=read call``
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
    # open, and how many pools (one per credential/connection) the process
    # keeps before evicting the least-recently-used idle one.
    mapepire_pool_max_size: int = Field(default=4, alias="MAPEPIRE_POOL_MAX_SIZE")
    mapepire_pool_idle_timeout_seconds: int = Field(
        default=300, alias="MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS"
    )
    mapepire_max_pools: int = Field(default=32, alias="MAPEPIRE_MAX_POOLS")

    @property
    def jdbc_options(self) -> dict[str, str]:
        """``DB2i_JDBC_OPTIONS`` parsed into a mapping (``key=value;...``)."""
        from mapepire import parse_jdbc_options

        return parse_jdbc_options(self.db2i_jdbc_options)

    @property
    def ibmi_read_only(self) -> bool:
        """True unless the operator opened the JDBC job for writes (``access=all``)."""
        access = self.jdbc_options.get("access", "read call").strip().lower()
        return access in ("read only", "read call")

    rag_url: str = Field(default="http://rag-api:8000", alias="RAG_API_URL")
    rag_timeout: int = Field(default=30, alias="RAG_API_TIMEOUT")

    parallel_api_key: SecretStr | None = Field(default=None, alias="PARALLEL_API_KEY")
    slack_token: SecretStr | None = Field(default=None, alias="SLACK_TOKEN")
