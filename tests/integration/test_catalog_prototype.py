"""Tier 2: the migrated ``ibmi-agent`` wired into the catalog design.

Needs Postgres because building an agent constructs its db + learning stores.
This is the proof of concept for the registry redesign: a ``Component`` holding
a *direct reference* to the agent's factory, with the AST-based key extraction
replaced by a plain equality guardrail (catalog key == module ``AGENT_ID``).
"""

from __future__ import annotations

from agents.ibmi_agent import (
    AGENT_ID,
    build_ibmi_agent,
    build_ibmi_agent_team_member,
)
from app.catalog import Component, ComponentRef, index_by_key

IBMI_AGENT = Component(
    key="ibmi-agent",
    kind="agents",
    factory=build_ibmi_agent,
    name="IBM i Agent",
    dependencies=(
        ComponentRef("knowledge", "ibmi-knowledge"),
        ComponentRef("knowledge", "security-knowledge"),
    ),
)


def test_catalog_key_matches_module_agent_id() -> None:
    # Guardrail that replaces AST extraction: the key IS the module's AGENT_ID,
    # verified by a plain import + comparison rather than parsing source.
    assert IBMI_AGENT.key == AGENT_ID


def test_factory_builds_a_real_agent() -> None:
    agent = IBMI_AGENT.factory()
    assert agent.name
    assert AGENT_ID in str(agent.id)


def test_team_member_factory_has_no_id() -> None:
    member = build_ibmi_agent_team_member()
    assert member.id is None


def test_index_by_key_resolves_the_entry() -> None:
    assert index_by_key((IBMI_AGENT,))["ibmi-agent"] is IBMI_AGENT
