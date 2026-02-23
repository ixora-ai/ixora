"""Early-boot patches and configuration.

Import this module before anything else in entry points (main.py, multi_main.py)
to apply monkey-patches and configure logging. Each sub-module runs its
side-effects at import time.

Patches applied:
    - _configure_logging: Set Agno + uvicorn log levels from LOG_LEVEL env var
    - _patch_agno_deep_copy: Fix Team.deep_copy passing fields absent from __init__
    - _patch_agno_structured_outputs: Enable structured outputs for Claude 4.6 models
    - _suppress_mcp_noise: Silence MCP streamable-http async generator cleanup errors
"""

import app._configure_logging  # noqa: F401
import app._patch_agno_deep_copy  # noqa: F401
import app._patch_agno_structured_outputs  # noqa: F401
import app._suppress_mcp_noise  # noqa: F401
