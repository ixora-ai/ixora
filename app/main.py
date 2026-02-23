"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

import app._configure_logging as _configure_logging  # noqa: F401  # Set log level from LOG_LEVEL env var
import app._patch_agno_deep_copy as _patch_agno_deep_copy  # noqa: F401  # Fix deep_copy passing parent_team_id to __init__
import app._patch_agno_structured_outputs as _patch_agno_structured_outputs  # noqa: F401  # Fix Agno 4.6 structured outputs
import app._suppress_mcp_noise as _suppress_mcp_noise  # noqa: F401  # Suppress MCP streamable-http cleanup noise
from os import getenv
from pathlib import Path

from app.factory import create_agent_os

deployment_config_path = getenv("IAASSIST_DEPLOYMENT_CONFIG", str(Path(__file__).parent / "deployment.yaml"))
agent_os, _deployment = create_agent_os(
    name="AgentOS",
    deployment_config_path=deployment_config_path,
    app_config_path=str(Path(__file__).parent / "config.yaml"),
    tracing=True,
    enable_mcp_server=True,
)

# ============================================================================
# Create AgentOS
# ============================================================================
app = agent_os.get_app()

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
