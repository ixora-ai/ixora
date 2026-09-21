"""``validate_tool_parameters`` / ``bind_named_parameters`` — YAML parameter parity.

Pure functions; mirrors the MCP server's parameter processor rule by rule.
"""

from __future__ import annotations

import pytest

from agents.tools.ibmi.backends.mapepire import (
    bind_named_parameters,
    validate_tool_parameters,
)


def _defs(*defs: dict) -> list[dict]:
    return list(defs)


def test_unknown_keys_are_rejected_with_the_declared_names() -> None:
    with pytest.raises(
        ValueError, match=r"unknown parameter\(s\) \['limtt'\].*'limit'"
    ):
        validate_tool_parameters(
            {"limtt": 5}, _defs({"name": "limit", "type": "integer"})
        )
    with pytest.raises(ValueError, match="declares none"):
        validate_tool_parameters({"x": 1}, [])


def test_default_required_and_optional_missing() -> None:
    defs = _defs(
        {"name": "limit", "type": "integer", "default": 100},
        {"name": "who", "type": "string", "required": True},
        {"name": "prefix", "type": "string"},
    )
    assert validate_tool_parameters({"who": "x"}, defs) == {
        "limit": 100,
        "who": "x",
        "prefix": "",  # optional, no default: binds "" like the server
    }
    with pytest.raises(ValueError, match="required parameter 'who'"):
        validate_tool_parameters({}, defs)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", 1),
        ("YES", 1),
        ("on", 1),
        (True, 1),
        (1, 1),
        ("false", 0),
        ("off", 0),
        (0, 0),
    ],
)
def test_booleans_bind_as_one_or_zero(raw: object, expected: int) -> None:
    out = validate_tool_parameters({"f": raw}, _defs({"name": "f", "type": "boolean"}))
    assert out == {"f": expected}


def test_bad_boolean_and_bad_integer_are_errors() -> None:
    with pytest.raises(ValueError, match="not a valid boolean"):
        validate_tool_parameters(
            {"f": "maybe"}, _defs({"name": "f", "type": "boolean"})
        )
    with pytest.raises(ValueError, match="not a valid integer"):
        validate_tool_parameters({"n": "ten"}, _defs({"name": "n", "type": "integer"}))
    assert validate_tool_parameters(
        {"n": " 7 "}, _defs({"name": "n", "type": "integer"})
    ) == {"n": 7}


def test_numeric_bounds_and_enum() -> None:
    defs = _defs({"name": "pct", "type": "float", "min": 0.0, "max": 0.3})
    assert validate_tool_parameters({"pct": "0.25"}, defs) == {"pct": 0.25}
    with pytest.raises(ValueError, match="must be <= 0.3"):
        validate_tool_parameters({"pct": 0.5}, defs)
    with pytest.raises(ValueError, match="must be >= 0.0"):
        validate_tool_parameters({"pct": -1}, defs)
    dept = _defs({"name": "d", "type": "string", "enum": ["A00", "B01"]})
    assert validate_tool_parameters({"d": "A00"}, dept) == {"d": "A00"}
    with pytest.raises(ValueError, match=r"must be one of \['A00', 'B01'\]"):
        validate_tool_parameters({"d": "Z99"}, dept)


def test_string_length_and_pattern() -> None:
    defs = _defs(
        {
            "name": "id",
            "type": "string",
            "pattern": "^[0-9]{6}$",
            "minLength": 6,
            "maxLength": 6,
        }
    )
    assert validate_tool_parameters({"id": "000010"}, defs) == {"id": "000010"}
    with pytest.raises(ValueError, match="must match pattern"):
        validate_tool_parameters({"id": "00001A"}, defs)
    with pytest.raises(ValueError, match="at least 6 characters"):
        validate_tool_parameters({"id": "10"}, defs)
    bad = _defs({"name": "id", "type": "string", "pattern": "([unclosed"})
    with pytest.raises(ValueError, match="invalid pattern in its YAML"):
        validate_tool_parameters({"id": "x"}, bad)


def test_arrays_are_validated_item_by_item() -> None:
    defs = _defs(
        {
            "name": "ids",
            "type": "array",
            "itemType": "string",
            "required": True,
            "minLength": 1,
            "maxLength": 3,
        }
    )
    assert validate_tool_parameters({"ids": ["A", 2]}, defs) == {"ids": ["A", "2"]}
    with pytest.raises(ValueError, match="must be a JSON array; got str"):
        validate_tool_parameters({"ids": "A,B"}, defs)
    with pytest.raises(ValueError, match="must not be an empty array"):
        validate_tool_parameters({"ids": []}, defs)
    with pytest.raises(ValueError, match="allows at most 3 items"):
        validate_tool_parameters({"ids": ["a", "b", "c", "d"]}, defs)
    ints = _defs({"name": "n", "type": "array", "itemType": "integer", "enum": [1, 2]})
    assert validate_tool_parameters({"n": ["1", 2]}, ints) == {"n": [1, 2]}
    with pytest.raises(ValueError, match=r"must be one of \[1, 2\]"):
        validate_tool_parameters({"n": [3]}, ints)


def test_list_for_a_scalar_parameter_is_rejected() -> None:
    with pytest.raises(ValueError, match="is a string, not an array"):
        validate_tool_parameters({"s": ["a"]}, _defs({"name": "s", "type": "string"}))


def test_array_expands_to_one_placeholder_per_item() -> None:
    defs = _defs({"name": "ids", "type": "array", "itemType": "string"})
    sql, binds = bind_named_parameters(
        "SELECT * FROM T WHERE ID IN (:ids) AND X = ':ids'",
        {"ids": ["A", "B", "C"]},
        defs,
    )
    assert sql == "SELECT * FROM T WHERE ID IN (?, ?, ?) AND X = ':ids'"
    assert binds == ["A", "B", "C"]


def test_optional_missing_binds_empty_string_in_statement() -> None:
    defs = _defs({"name": "p", "type": "string"})
    sql, binds = bind_named_parameters(
        "SELECT * FROM T WHERE N LIKE :p CONCAT '%'", {}, defs
    )
    assert sql.endswith("LIKE ? CONCAT '%'")
    assert binds == [""]
