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
    # Client-side per-call ceiling for every IBM i MCP tool call. This is the
    # *effective* timeout: it bounds both the toolkit's ``asyncio.wait_for`` and
    # the agno ``ClientSession`` read timeout (they share ``timeout_seconds``),
    # and it fires before the server-side ``MCP_POOL_QUERY_TIMEOUT_MS`` backstop.
    # Keep it ``<=`` the server pool timeout, or accept that the client wins.
    tool_timeout_seconds: int = Field(default=30, alias="MCP_TOOL_TIMEOUT_SECONDS")
