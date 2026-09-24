"""Runtime / deployment settings — log level, CORS, uvicorn server config,
deployment YAML paths.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # AgentOS scheduler dispatches via an in-process loopback HTTP call to the
    # server's own API, so this must point at the *internal* uvicorn port
    # (8000), not the host-published port. Correct as-is for local and remote
    # deploys; override only if the internal bind ever changes.
    scheduler_base_url: str = Field(
        default="http://127.0.0.1:8000", alias="IXORA_SCHEDULER_BASE_URL"
    )

    deployment_config: str = Field(
        default="app/config/deployments/full.yaml",
        alias="IAASSIST_DEPLOYMENT_CONFIG",
    )
    instances_config: str = Field(
        default="app/config/instances.yaml",
        alias="IAASSIST_INSTANCES_CONFIG",
    )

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
