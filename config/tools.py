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

    rag_url: str = Field(default="http://rag-api:8000", alias="RAG_API_URL")
    rag_timeout: int = Field(default=30, alias="RAG_API_TIMEOUT")

    parallel_api_key: SecretStr | None = Field(default=None, alias="PARALLEL_API_KEY")
    slack_token: SecretStr | None = Field(default=None, alias="SLACK_TOKEN")
