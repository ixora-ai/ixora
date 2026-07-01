"""IBM i Studio pack — the conversational agent-builder surface.

Gated by ``enable_builder`` (env ``IXORA_ENABLE_BUILDER``), which defaults to
true — so the builder loads by default and is opt-out, exactly as before. The
pack always appears in the manifest so the CLI can show it regardless of the
build-time env.
"""

from __future__ import annotations

from app.packs import Pack, agent

IBMI_BUILDER = Pack(
    id="ibmi-builder",
    name="IBM i Studio (Agent Builder)",
    version="1.0",
    description=(
        "Conversational agent-builder: introspects a system, generates "
        "validated Db2-for-i SQL tools, and creates runnable agents with HITL."
    ),
    gated_by="enable_builder",
    agents=(
        agent(
            "ibmi-agent-builder",
            "agents.ibmi_studio_agent:ibmi_studio_agent",
            label="IBM i Studio Agent",
            description="Authors custom IBM i database agents with HITL confirmation.",
        ),
    ),
)
