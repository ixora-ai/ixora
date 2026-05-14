"""External tool settings — ibmi CLI binary, RAG API, web context, Slack."""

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

    ibmi_cli: str = Field(default="ibmi", alias="IBMI_CLI")
    ibmi_cli_timeout: int = Field(default=120, alias="IBMI_CLI_TIMEOUT")
    user_tools_dir: Path = Field(
        default=Path("/data/user_tools"), alias="IXORA_USER_TOOLS_DIR"
    )

    rag_url: str = Field(default="http://rag-api:8000", alias="RAG_API_URL")
    rag_timeout: int = Field(default=30, alias="RAG_API_TIMEOUT")

    parallel_api_key: SecretStr | None = Field(default=None, alias="PARALLEL_API_KEY")
    slack_token: SecretStr | None = Field(default=None, alias="SLACK_TOKEN")
