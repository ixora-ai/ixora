"""Early-boot monkey-patches for Agno framework bugs.

Import this module before anything else in entry points (main.py, multi_main.py).
Each sub-module applies its patch at import time.

Remove individual patches as upstream fixes land.

Patches applied:
    - _suppress_mcp_noise: Silence MCP streamable-http async generator cleanup errors
"""

import app._suppress_mcp_noise  # noqa: F401
