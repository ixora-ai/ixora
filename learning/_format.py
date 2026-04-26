"""Pure formatters for the learning CLI.

No I/O, no console — formatters return plain strings. Lets command
handlers in ``learning.cli`` do the printing.

This module is private to ``learning/`` — external callers should go
through ``learning.cli`` instead.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any


def _trunc(s: str, n: int = 80) -> str:
    return s[:n] + "…" if len(s) > n else s


def _ts(val: Any) -> str:
    """Format a timestamp (epoch seconds, epoch millis, or datetime)."""
    if val is None:
        return "-"
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    if isinstance(val, (int, float)):
        epoch = val / 1000 if val > 1e12 else val
        return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%d %H:%M")
    return str(val)


def _content_preview(content: Any) -> str:
    """Extract a readable preview from JSONB content."""
    if isinstance(content, str):
        try:
            data = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            return _trunc(content)
    elif isinstance(content, dict):
        data = content
    else:
        return _trunc(str(content))

    for key in ("title", "learning", "summary", "content", "description"):
        if key in data and isinstance(data[key], str):
            return _trunc(data[key])
    for v in data.values():
        if isinstance(v, str) and len(v) > 10:
            return _trunc(v)
    return _trunc(json.dumps(data, default=str))
