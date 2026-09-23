"""Early-boot monkey-patches for Agno framework bugs.

Import this module before anything else in entry points (main.py, multi_main.py).
Each sub-module applies its patch at import time.

Remove individual patches as upstream fixes land.

Patches applied:
    - _suppress_mcp_noise: Silence MCP streamable-http async generator cleanup errors
    - _anthropic_strict_tools: Strip unsupported JSON Schema keywords from tool
      input_schemas when Anthropic ``output_config.format`` is active
    - _agent_load: Finish DB-backed agents on load — attach platform skills
      (``dependencies.skills``, which ``Agent.from_dict`` otherwise drops) and
      set a manifest agent's model from the runtime wiring
"""

import app._agent_load  # noqa: F401
import app._anthropic_strict_tools  # noqa: F401
import app._suppress_mcp_noise  # noqa: F401
