"""Model-visible agent text matches the v1 runtime.

A code agent's ``DESCRIPTION`` is its ``ixora agents list`` description and
its team-member routing role, and the instruction files and shared blocks are
its system prompt; stale claims there steer the model wrong.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from agno.learn import EntityMemoryConfig, LearningMode
from agno.learn.stores.entity_memory import EntityMemoryStore

from agents.utils.common import LEARNING

ROOT = Path(__file__).resolve().parents[2]
AGENT_MODULES = sorted((ROOT / "agents").glob("ibmi_*agent.py"))
INSTRUCTIONS = sorted((ROOT / "agents" / "instructions").glob("*.md"))


def _description(path: Path) -> str:
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "DESCRIPTION" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    pytest.skip(f"{path.name} has no DESCRIPTION")


@pytest.mark.parametrize("path", AGENT_MODULES, ids=[p.stem for p in AGENT_MODULES])
def test_descriptions_describe_the_agent_in_v1_terms(path: Path) -> None:
    description = _description(path)
    assert "MCP" not in description
    assert not description.startswith("You are"), "a description, not a system prompt"


@pytest.mark.parametrize("path", INSTRUCTIONS, ids=[p.name for p in INSTRUCTIONS])
def test_instructions_name_the_fixed_toolkit(path: Path) -> None:
    text = path.read_text()
    assert "MCP" not in text
    assert "vary by runtime" not in text


def test_learning_block_names_the_agentic_entity_memory_tools() -> None:
    """Entity memory is agentic: facts persist only through its tools."""
    assert "automatically" not in LEARNING.split("**Domain insights**")[0]
    tools = {
        t.__name__
        for t in EntityMemoryStore(
            config=EntityMemoryConfig(mode=LearningMode.AGENTIC)
        ).get_tools()
    }
    for name in ("remember_about", "search_entities"):
        assert f"`{name}`" in LEARNING
        assert name in tools
