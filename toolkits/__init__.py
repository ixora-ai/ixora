"""
Toolkits
========

External MCP servers stored on the instance (``ixora toolkits add``), which
manifest agents list under ``tools.toolkits``. See ``docs/toolkits.md``.
"""

from toolkits.router import toolkits_router

__all__ = ["toolkits_router"]
