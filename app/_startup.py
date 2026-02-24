"""Early-boot monkey-patches for Agno framework bugs.

Import this module before anything else in entry points (main.py, multi_main.py).
Each sub-module applies its patch at import time.

Remove individual patches as upstream fixes land.

Patches applied:
    - _patch_agno_deep_copy: Fix Team.deep_copy passing fields absent from __init__
    - _patch_agno_structured_outputs: Enable structured outputs for Claude 4.6 models
    - _suppress_mcp_noise: Silence MCP streamable-http async generator cleanup errors
    - _patch_mcp_skills: Inject agent skill resources into the AgentOS MCP server
"""

import app._patch_agno_deep_copy  # noqa: F401
import app._patch_agno_structured_outputs  # noqa: F401
import app._patch_mcp_skills  # noqa: F401
import app._suppress_mcp_noise  # noqa: F401
