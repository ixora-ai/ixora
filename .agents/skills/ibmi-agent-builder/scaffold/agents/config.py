"""Project-wide constants for the IBM i agent workbench.

This is the lightweight workbench's analogue of Ixora's ``agents/config.py``.
It carries only what the vendored :mod:`agents.tools.ibmi_cli` toolkit needs —
the ``ibmi`` binary name, its timeout, and the two directories the toolkit
scans for YAML tool definitions. Model configuration lives in
:mod:`app.settings`, not here.
"""

from __future__ import annotations

from os import getenv
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# IBM i CLI
# ---------------------------------------------------------------------------
# Workbench agents talk to a live IBM i system through the ``ibmi`` binary
# (baked into the API container by the Dockerfile) — not through an MCP server.

IBMI_CLI = getenv("IBMI_CLI", "ibmi")
IBMI_CLI_TIMEOUT = int(getenv("IBMI_CLI_TIMEOUT", "120"))

# Directories the toolkit passes to ``ibmi --tools`` so it can resolve
# YAML-defined tools (the per-agent ``tools/<slug>.yaml`` files written by
# the create-agent skill land in PROJECT_TOOLS_DIR). Both are optional;
# whichever exists contributes to the lookup path.
PROJECT_TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
USER_TOOLS_DIR = Path(getenv("WORKBENCH_USER_TOOLS_DIR", str(PROJECT_TOOLS_DIR)))
