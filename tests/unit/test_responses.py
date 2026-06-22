"""Unit tests for the MCP payload models (:mod:`agents.tools.ibmi.responses`).

These exercise :class:`MCPToolPayload` directly against the **real v0.5.1 server
shapes** (both families) — independent of the Envelope plumbing — because this
module is exactly what a developer edits when the server payload changes.
"""

from __future__ import annotations

import logging

from agents.tools.ibmi.responses import MCPErrorObject, MCPToolPayload

# ---------------------------------------------------------------------
# Success shapes — the count reconciliation across both families
# ---------------------------------------------------------------------


def test_execute_sql_success_top_level_count() -> None:
    # Built-in family: rowCount/executionTime are TOP-LEVEL siblings of data;
    # metadata carries only columns.
    p = MCPToolPayload.model_validate(
        {
            "success": True,
            "data": [{"COL": 1}, {"COL": 2}],
            "rowCount": 2,
            "executionTime": 12.0,
            "metadata": {"columns": [{"name": "COL", "type": "number"}]},
        }
    )

    assert p.is_failure is False
    assert p.body == [{"COL": 1}, {"COL": 2}]
    assert p.rows == 2  # top-level rowCount wins
    assert p.meta == {"columns": [{"name": "COL", "type": "number"}]}


def test_list_schemas_pagination_siblings_preserved() -> None:
    # hasMore/limit/offset are top-level extras with no metadata block.
    p = MCPToolPayload.model_validate(
        {
            "success": True,
            "data": [{"SCHEMA_NAME": "QSYS2"}],
            "rowCount": 1,
            "hasMore": True,
            "limit": 1,
            "offset": 0,
        }
    )

    assert p.rows == 1
    assert p.meta == {}  # no metadata block
    # Unknown-to-us pagination fields ride along untouched.
    assert p.__pydantic_extra__ == {"hasMore": True, "limit": 1, "offset": 0}


def test_run_tool_yaml_count_nested_under_metadata() -> None:
    # YAML/run_tool family: the count is NESTED under metadata.
    p = MCPToolPayload.model_validate(
        {
            "success": True,
            "data": [{"X": 1}],
            "metadata": {
                "rowCount": 7,
                "executionTime": 3.0,
                "columns": [{"name": "X", "type": "INTEGER"}],
            },
        }
    )

    assert p.rows == 7  # read from metadata.rowCount
    assert p.meta["rowCount"] == 7
    assert p.meta["executionTime"] == 3.0


def test_rows_falls_back_to_len_data() -> None:
    # No explicit count anywhere → last-resort len(data).
    p = MCPToolPayload.model_validate({"success": True, "data": [1, 2, 3]})
    assert p.rows == 3


def test_validate_query_empty_data_is_not_a_failure() -> None:
    # success:true + data:[] is validate_query's syntax-error signal, NOT a
    # domain failure.
    p = MCPToolPayload.model_validate({"success": True, "data": [], "rowCount": 0})
    assert p.is_failure is False
    assert p.rows == 0
    assert p.body == []


def test_describe_sql_object_full_body_preserved() -> None:
    # No `data` key: the body must surface the sql DDL AND the echoed object
    # identity fields (object_name/library/type), not just the bare sql.
    p = MCPToolPayload.model_validate(
        {
            "success": True,
            "sql": "CREATE TABLE FOO ...",
            "object_name": "FOO",
            "object_library": "LIB",
            "object_type": "TABLE",
            "executionTime": 4.0,
        }
    )

    assert p.is_failure is False
    assert p.rows is None  # not a row-returning tool
    assert p.meta == {}
    assert p.body == {
        "sql": "CREATE TABLE FOO ...",
        "object_name": "FOO",
        "object_library": "LIB",
        "object_type": "TABLE",
        "executionTime": 4.0,
    }


# ---------------------------------------------------------------------
# Error shapes — the two vocabularies collapse into error_fields()
# ---------------------------------------------------------------------


def test_error_object_built_in_family() -> None:
    # Built-in failure: error is an OBJECT {code, message, details}.
    p = MCPToolPayload.model_validate(
        {
            "success": False,
            "error": {
                "code": "-32010",
                "message": "SQL0204 not found",
                "details": {"originalMessage": "[SQL0204]"},
            },
        }
    )

    assert p.is_failure is True
    assert isinstance(p.error, MCPErrorObject)
    assert p.error_fields() == (
        "-32010",
        "SQL0204 not found",
        {"originalMessage": "[SQL0204]"},
    )


def test_error_string_yaml_family() -> None:
    # YAML/run_tool failure: error is a STRING, code in sibling errorCode,
    # detail in sibling errorDetails.
    p = MCPToolPayload.model_validate(
        {
            "success": False,
            "data": [],
            "error": "Error executing 'sample_rows': boom",
            "errorCode": -32010,
            "errorDetails": {"sql": "SELECT ..."},
        }
    )

    code, message, details = p.error_fields()
    assert code == -32010
    assert message == "Error executing 'sample_rows': boom"
    assert details == {"sql": "SELECT ..."}


def test_error_top_level_code_no_error_key() -> None:
    # isError factory-fallback body: {code, message} at the TOP level, no `error`
    # key. The code must NOT be lost (regression — see the critic's finding #2).
    p = MCPToolPayload.model_validate({"code": -32603, "message": "internal boom"})

    code, message, details = p.error_fields()
    assert code == -32603
    assert message == "internal boom"
    assert details is None


def test_error_object_without_message_falls_back_to_top_level() -> None:
    # error object missing a message but a sibling top-level message is present:
    # the real diagnostic must survive (regression — critic's finding #3).
    p = MCPToolPayload.model_validate(
        {
            "success": False,
            "error": {"code": "-32010"},
            "message": "the real diagnostic",
        }
    )

    code, message, _ = p.error_fields()
    assert code == "-32010"
    assert message == "the real diagnostic"


def test_error_fields_generic_default_when_nothing_present() -> None:
    p = MCPToolPayload.model_validate({"success": False})
    code, message, details = p.error_fields()
    assert code is None
    assert message == "MCP tool reported failure"
    assert details is None


# ---------------------------------------------------------------------
# Forward-compat: additive vs renamed fields
# ---------------------------------------------------------------------


def test_unknown_future_field_rides_along() -> None:
    # A brand-new server field must not break parsing and must not be lost.
    p = MCPToolPayload.model_validate(
        {"success": True, "data": [], "queryId": "abc-123", "cacheHit": True}
    )
    assert p.is_failure is False
    assert p.__pydantic_extra__ == {"queryId": "abc-123", "cacheHit": True}


def test_renamed_count_field_warns(caplog) -> None:
    # The rename signature: no recognized rowCount, but a count-like field under
    # an unmodeled name. The validator must surface it (the chosen forward-compat
    # posture: warn on lost-count).
    with caplog.at_level(logging.WARNING, logger="agents.tools.ibmi.responses"):
        MCPToolPayload.model_validate(
            {"success": True, "data": [{"A": 1}], "row_count": 1}
        )

    assert any("renamed rowCount" in rec.message for rec in caplog.records)


def test_no_warning_for_normal_payloads(caplog) -> None:
    # describe (no count, no count-like extra) and a normal counted payload must
    # both stay quiet — no false positives.
    with caplog.at_level(logging.WARNING, logger="agents.tools.ibmi.responses"):
        MCPToolPayload.model_validate(
            {"success": True, "sql": "X", "object_name": "FOO"}
        )
        MCPToolPayload.model_validate({"success": True, "data": [1], "rowCount": 1})

    assert caplog.records == []
