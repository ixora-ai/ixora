"""IBM i System Health Agent — CLI/Skills variant (experimental).

Parallel to :mod:`agents.system_health`. Uses ``IBMiCLITools`` primitives
+ the ``health-check-sql`` skill instead of MCP-curated tools. Gated by
``IXORA_ENABLE_EXPERIMENTAL=true`` in :mod:`app.registry`.

This module is intentionally a fresh ``Agent(...)`` construction, not
derived from the MCP variant via any clone mechanism. Agno's clone
helper shares MCP tool connection pools by reference and is designed
for per-request model swaps, not architecture variants. See
``.planning/research/ARCHITECTURE.md`` §1.5 "Why Agent clone helpers
are the wrong tool here" for the rationale — the short version is
that two architectures want two fresh ``Agent(...)`` instances, not
one instance cloned with a tool swap.

Test:
    IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --agent system-health-cli
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    SKILLS_DIR,
    system_agent_id,
    system_agent_name,
)
from agents.tools.ibmi_cli import IBMiCLITools
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools
from agents.utils.web_context import web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

# AGENT_ID MUST be a module-level string assignment for AST extraction in
# ``app.registry._extract_string_constant``. Do NOT wrap in a function or
# class, do NOT make it an f-string or computed expression.
AGENT_ID = "ibmi-system-health-cli"
NAME = system_agent_name("IBM i System Health Agent (CLI)")

DESCRIPTION = """\
Experimental System Health variant that uses ibmi CLI primitives + \
SQL-pattern skills instead of curated MCP tools. Targets the same \
questions (CPU load, top consumers, system values) but via raw SQL \
against QSYS2 views. R&D only — not wired into team routing.\
"""

# =============================================================================
# Instructions (shared blocks + mission file under the CLI AGENT_ID)
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBMiCLITools + Parallel.ai web research sub-agent (NO MCP tools)
# =============================================================================

# Scope to the same YAML toolsets the MCP sibling uses (``performance`` +
# ``daily_health``) so the R&D comparison is apples-to-apples: same
# toolset names, same resolved tool allowlist, two transports. The scope
# also gives ``run_tool`` an allowlist guard and ``list_tools()`` a
# zero-arg discovery primitive.
tools = collect_tools(
    IBMiCLITools(toolsets=["performance", "daily_health"]),
    *web_tools(),
)

# =============================================================================
# Skills — SQL-pattern procedural knowledge (loaded on demand)
# =============================================================================

HEALTH_SKILLS = ["health-check-sql"]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS]
)

# =============================================================================
# Module References
# =============================================================================

# Shared learning namespace with the MCP sibling by default (per
# ARCHITECTURE.md §1.6 — revisit only if contamination is measured).
learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)

# =============================================================================
# Agent Instance — fresh Agent(...), NOT cloned from the MCP variant
# =============================================================================

system_health_cli_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=agent_db,
    learning=learning,
    **_AGENT_DEFAULTS,
)

if __name__ == "__main__":
    system_health_cli_agent.print_response(
        "Give me the current CPU load and system status.",
        stream=True,
    )
