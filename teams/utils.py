"""Shared team utilities — member construction helpers."""

from __future__ import annotations

from agno.agent import Agent

from agents.base import get_model
from agents.config import DEFAULT_TEAM_MODEL_ID
from agents.utils.copy import derive_agent


def _team_member(agent: Agent) -> Agent:
    """Create a team-variant: Sonnet model, no ID conflicts, no confirmations."""
    return derive_agent(agent, update={"model": DEFAULT_TEAM_MODEL_ID})
