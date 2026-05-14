"""Shared field types and coercers.

Pydantic's default ``bool`` parser is strict — it rejects ``""``, ``"on"``,
etc. The existing Ixora codebase has been lenient: empty string is False,
and any of ``true/1/yes/on`` (case-insensitive) is True. ``BoolEnv``
preserves that semantics so flipping flags via ``.env`` keeps working.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator

_TRUE_VALUES = frozenset({"true", "1", "yes", "on", "y", "t"})


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_VALUES
    return bool(value)


BoolEnv = Annotated[bool, BeforeValidator(_coerce_bool)]
