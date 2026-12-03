"""The security agent's knowledge tools: introspect_security and save_finding."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from knowledge.security.tools import (
    create_introspect_security_tool,
    create_save_finding_tool,
)


def _recipes() -> dict[str, dict[str, str]]:
    return json.loads(create_introspect_security_tool().entrypoint("all"))


@pytest.mark.parametrize("category", ["security_level", "password", "audit"])
def test_system_value_recipes_select_numeric_and_character_values(
    category: str,
) -> None:
    """QPWDLVL, QPWDMINLEN, QAUDFRCLVL and friends are numeric system values:
    their CURRENT_CHARACTER_VALUE is NULL."""
    sql = _recipes()[category]["sql"]
    assert "CURRENT_NUMERIC_VALUE" in sql
    assert "CURRENT_CHARACTER_VALUE" in sql


def test_authority_recipe_names_both_split_columns() -> None:
    """SYSTOOLS.SPLIT returns (ORDINAL_POSITION, ELEMENT); a one-name
    correlation list fails with SQL0158."""
    sql = _recipes()["authority"]["sql"]
    assert "AS T(ORDINAL_POSITION, SPECIAL_AUTHORITY)" in sql
    assert "SPECIAL_AUTHORITY <> ''" in sql


def _save(knowledge: MagicMock, run_context: object) -> str:
    return create_save_finding_tool(knowledge).entrypoint(
        title="QGPL writable by *PUBLIC",
        attack_vector_id="library_list_attack",
        severity="high",
        description="*PUBLIC has *CHANGE on QGPL.",
        run_context=run_context,
    )


def test_save_finding_scopes_the_row_to_the_caller() -> None:
    knowledge = MagicMock()
    result = _save(knowledge, SimpleNamespace(user_id="devuser@acmedev.example.com"))
    assert result.startswith("Finding saved")
    assert knowledge.insert.call_args.kwargs["user_id"] == (
        "devuser@acmedev.example.com"
    )


def test_save_finding_without_a_run_context_writes_unscoped() -> None:
    knowledge = MagicMock()
    _save(knowledge, None)
    assert knowledge.insert.call_args.kwargs["user_id"] is None


def test_save_finding_hides_run_context_from_the_model() -> None:
    function = create_save_finding_tool(MagicMock())
    function.process_entrypoint()
    assert "run_context" not in function.parameters["properties"]
