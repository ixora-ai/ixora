"""Runtime / deployment settings — log level, CORS, uvicorn server config,
deployment YAML paths.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOOPBACK = ("127.0.0.1", "localhost", "::1")


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    runtime_env: str = Field(default="prd", alias="RUNTIME_ENV")
    port: int = Field(default=8000, alias="PORT")
    cors_origins_raw: str = Field(default="*", alias="CORS_ORIGINS")
    data_dir: str = Field(default="/data", alias="DATA_DIR")
    # The image's release, baked in from the IXORA_VERSION build-arg; GET /info
    # reports it as os_version.
    version: str = Field(default="dev", alias="IXORA_VERSION")
    # Hosts /mcp answers to (agno's DNS-rebinding guard); localhost is always
    # allowed. Add the name remote MCP clients or a reverse proxy use;
    # ``*.example.com`` matches subdomains.
    mcp_allowed_hosts_raw: str = Field(
        default="agentos-api", alias="IXORA_MCP_ALLOWED_HOSTS"
    )

    # A second, plain-HTTP listener of the same app on 127.0.0.1:<port>
    # (app.loopback), for the scheduler when the main listener serves TLS.
    loopback_port: int | None = Field(
        default=None, alias="IXORA_LOOPBACK_PORT", ge=1, le=65535
    )
    # AgentOS scheduler dispatches via an in-process loopback HTTP call to the
    # server's own API with agno's internal service token, so this must be a
    # loopback URL at the *internal* port: IXORA_LOOPBACK_PORT when set, else
    # 8000, never the host-published port.
    scheduler_base_url: str | None = Field(
        default=None, alias="IXORA_SCHEDULER_BASE_URL"
    )

    deployment_config: str = Field(
        default="app/config/deployments/full.yaml",
        alias="IAASSIST_DEPLOYMENT_CONFIG",
    )
    instances_config: str = Field(
        default="app/config/instances.yaml",
        alias="IAASSIST_INSTANCES_CONFIG",
    )

    @model_validator(mode="after")
    def _loopback_scheduler(self) -> RuntimeSettings:
        if self.scheduler_base_url is None:
            port = self.loopback_port or 8000
            self.scheduler_base_url = f"http://127.0.0.1:{port}"
        if urlsplit(self.scheduler_base_url).hostname not in _LOOPBACK:
            raise ValueError(
                "IXORA_SCHEDULER_BASE_URL must be a loopback URL (127.0.0.1, "
                "localhost or [::1]): the scheduler sends agno's internal "
                "service token to it"
            )
        return self

    @property
    def cors_origins(self) -> list[str]:
        """Parse CORS_ORIGINS into a list. '*' becomes ['*']."""
        raw = self.cors_origins_raw.strip()
        if not raw:
            return ["*"]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    @property
    def mcp_allowed_hosts(self) -> list[str]:
        """Parse IXORA_MCP_ALLOWED_HOSTS into a list."""
        return [
            host.strip()
            for host in self.mcp_allowed_hosts_raw.split(",")
            if host.strip()
        ]

    @property
    def reload(self) -> bool:
        """uvicorn reload — on in dev, off elsewhere."""
        return self.runtime_env == "dev"
