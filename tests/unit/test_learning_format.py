"""Unit tests for ``learning._format``.

Covers ``_ts`` (None / datetime / epoch seconds vs millis / fallback) and
``_content_preview`` (str / dict / fallback / various JSON shapes).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from learning._format import _content_preview, _trunc, _ts


class TestTrunc:
    def test_short_string_unchanged(self) -> None:
        assert _trunc("hello") == "hello"

    def test_at_boundary_unchanged(self) -> None:
        assert _trunc("x" * 80) == "x" * 80

    def test_long_string_truncated(self) -> None:
        result = _trunc("x" * 100)
        assert result == "x" * 80 + "…"

    def test_custom_length(self) -> None:
        assert _trunc("abcdef", n=3) == "abc…"


class TestTs:
    def test_none_returns_dash(self) -> None:
        assert _ts(None) == "-"

    def test_datetime_formatted(self) -> None:
        dt = datetime(2024, 6, 15, 10, 30, tzinfo=UTC)
        assert _ts(dt) == "2024-06-15 10:30"

    def test_naive_datetime_formatted(self) -> None:
        dt = datetime(2024, 6, 15, 10, 30)
        assert _ts(dt) == "2024-06-15 10:30"

    def test_epoch_seconds(self) -> None:
        epoch_s = 1_700_000_000  # 2023-11-14 22:13:20 UTC
        result = _ts(epoch_s)
        assert result == "2023-11-14 22:13"

    def test_epoch_millis_threshold(self) -> None:
        """Values above 1e12 are treated as milliseconds."""
        epoch_ms = 1_700_000_000_000  # same instant in ms
        result = _ts(epoch_ms)
        assert result == "2023-11-14 22:13"

    def test_float_epoch_handled(self) -> None:
        result = _ts(1_700_000_000.5)
        assert result == "2023-11-14 22:13"

    def test_unknown_type_falls_back_to_str(self) -> None:
        assert _ts("custom-string") == "custom-string"
        assert _ts([1, 2, 3]) == "[1, 2, 3]"


class TestContentPreview:
    def test_string_json_with_title(self) -> None:
        content = json.dumps({"title": "My Title", "extra": "ignored"})
        assert _content_preview(content) == "My Title"

    def test_dict_with_learning(self) -> None:
        assert _content_preview({"learning": "key insight here"}) == "key insight here"

    def test_dict_priority_order(self) -> None:
        """``title`` wins over ``learning`` wins over ``summary`` ..."""
        d = {"title": "T", "learning": "L", "summary": "S"}
        assert _content_preview(d) == "T"
        d2 = {"learning": "L", "summary": "S", "content": "C"}
        assert _content_preview(d2) == "L"
        d3 = {"summary": "S", "content": "C", "description": "D"}
        assert _content_preview(d3) == "S"

    def test_string_invalid_json_truncated(self) -> None:
        assert _content_preview("plain text not json") == "plain text not json"

    def test_long_string_truncated(self) -> None:
        long_text = "x" * 200
        assert _content_preview(long_text) == "x" * 80 + "…"

    def test_dict_with_no_known_keys_falls_back_to_long_value(self) -> None:
        d = {"meta": "this is more than ten characters"}
        assert _content_preview(d) == "this is more than ten characters"

    def test_dict_with_short_values_falls_back_to_json_dumps(self) -> None:
        d = {"a": 1, "b": 2}
        result = _content_preview(d)
        # Falls into the json.dumps branch — short values aren't picked
        assert "a" in result and "b" in result

    def test_non_str_non_dict_falls_back_to_str(self) -> None:
        assert _content_preview(42).startswith("42")
        assert _content_preview([1, 2]).startswith("[1, 2]")
        assert _content_preview(None) == "None"

    def test_empty_string(self) -> None:
        assert _content_preview("") == ""

    def test_empty_dict(self) -> None:
        result = _content_preview({})
        # Falls all the way to json.dumps({}) → "{}"
        assert result == "{}"
