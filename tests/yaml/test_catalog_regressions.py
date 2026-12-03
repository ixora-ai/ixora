"""Regressions for YAML tools whose SQL did not match the IBM i catalog.

Column names were checked against QSYS2.SYSCOLUMNS2 / SYSPARMS on IBM i 7.4:
the columns listed here do not exist on the views these tools read, so a
statement naming them fails with SQL0206. ``tests/live`` runs the statements.
"""

from __future__ import annotations

import json
import re

import pytest
from jsonschema import Draft7Validator  # type: ignore[import-untyped]

from tests.yaml.conftest import SCHEMA_PATH, TOOLS_DIR, load_yaml

# (file, tool) -> columns its statement must not name.
_MISSING_COLUMNS = {
    ("storage.yaml", "get_asp_info"): ["CURRENT_USAGE_PERCENTAGE", "STORAGE_TYPE"],
    ("storage.yaml", "get_disk_status"): ["CAPACITY", "DISK_USAGE"],
    ("storage.yaml", "get_disk_status_detailed"): [
        "CAPACITY",
        "DISK_USAGE",
        r"SAMPLE_\w+",
    ],
    ("system-health.yaml", "list_disk_units"): ["CAPACITY", "STATUS"],
    ("system-health.yaml", "list_asp_info"): [
        "DISK_TYPE",
        "DISK_MODEL",
        "STORAGE_STATUS",
        "OVERFLOW_RECOVERY",
    ],
    ("troubleshooting.yaml", "sqlstate_info"): ["MEANING"],
}


def _statement(file: str, tool: str) -> str:
    return load_yaml(TOOLS_DIR / file)["tools"][tool]["statement"].upper()


def _tool(file: str, tool: str) -> dict:
    return load_yaml(TOOLS_DIR / file)["tools"][tool]


@pytest.mark.parametrize(
    ("file", "tool"), list(_MISSING_COLUMNS), ids=[t for _, t in _MISSING_COLUMNS]
)
def test_statement_names_no_missing_column(file: str, tool: str) -> None:
    statement = _statement(file, tool)
    for column in _MISSING_COLUMNS[(file, tool)]:
        # Whole identifiers only: UNIT_STORAGE_CAPACITY is fine, CAPACITY is not.
        pattern = rf"(?<![A-Z0-9_]){column}(?![A-Z0-9_])"
        # An output alias (``... AS STORAGE_TYPE``) is not a column reference.
        hits = [
            m
            for m in re.finditer(pattern, statement)
            if not statement[: m.start()].rstrip().endswith(" AS")
        ]
        assert not hits, f"{tool} selects {column}, which the catalog lacks"


def test_sqlstate_info_states_its_minimum_release() -> None:
    description = _tool("troubleshooting.yaml", "sqlstate_info")["description"]
    assert "7.5 TR6" in description and "SF99950" in description


def test_vulnerable_libraries_ignore_exclude_and_use() -> None:
    """*EXCLUDE and *USE (and user-defined sets without *ADD) are not open;
    *AUTL defers to the authorization list, so it stays reported."""
    statement = _statement("library-list-security.yaml", "find_vulnerable_libraries")
    assert "<> '*USE'" not in statement
    assert "IN ('*CHANGE', '*ALL', '*AUTL')" in statement
    assert "'USER DEFINED' AND PRIV.DATA_ADD = 'YES'" in statement


@pytest.mark.parametrize(
    "tool",
    [
        "list_db_files_writable_by_any_user",
        "list_db_files_updatable_by_any_user",
        "list_db_files_deletable_by_any_user",
    ],
)
def test_public_data_change_needs_object_operational(tool: str) -> None:
    """Insert, update, and delete each need *OBJOPR as well as the data right."""
    assert "OBJECT_OPERATIONAL = 'YES'" in _statement("security-ops.yaml", tool)


def test_refresh_tool_says_it_needs_access_all() -> None:
    description = _tool("security-ops.yaml", "repopulate_special_authority_detail")[
        "description"
    ]
    assert "access is 'all'" in description
    assert "initial setup" not in description


def test_schema_is_ixora_and_rejects_typescript_tools() -> None:
    schema = json.loads(SCHEMA_PATH.read_text())
    assert schema["title"] == "Ixora SQL Tools Configuration"
    assert "ibmi-mcp-server" not in schema["$id"]
    errors = [
        e.message
        for e in Draft7Validator(schema).iter_errors(
            {"tools": {}, "typescript_tools": {"x": {"domain": "d", "category": "c"}}}
        )
    ]
    assert any("'typescript_tools' was unexpected" in m for m in errors)


def test_schema_accepts_a_sensitive_parameter_flag() -> None:
    schema = json.loads(SCHEMA_PATH.read_text())
    tool = {
        "description": "d",
        "statement": "CALL APPLIB.SET_KEY(:key)",
        "parameters": [{"name": "key", "type": "string", "sensitive": True}],
    }
    validator = Draft7Validator(schema)

    assert list(validator.iter_errors({"tools": {"set_key": tool}})) == []
    tool["parameters"][0]["sensitive"] = "yes"
    assert list(validator.iter_errors({"tools": {"set_key": tool}}))
