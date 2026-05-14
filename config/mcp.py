"""IBM i MCP server connection settings."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    url: str = Field(default="http://ibmi-mcp-server:3010/mcp", alias="MCP_URL")
    upstream_url: str = Field(
        default="http://ibmi-mcp-server:3010", alias="MCP_UPSTREAM_URL"
    )
    server_version: str | None = Field(default=None, alias="MCP_SERVER_VERSION")
