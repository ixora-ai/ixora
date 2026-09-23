"""Mask every value the vault has handled in this process out of log output.

``SecretStr`` masks ``repr``/``str``, but a plaintext can still reach a log line
through an f-string, a driver error, or a traceback. Like GitHub Actions
masking, :func:`register` remembers each value the vault stores or reveals, and
a log-record factory replaces it in every record's message and traceback text
before any handler formats it. The factory covers every logger and handler,
including ones configured after registration.

Values shorter than :data:`MIN_LENGTH` are not masked: they would match
everywhere and wreck the logs, and a secret that short is no secret.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

MASK = "********"
MIN_LENGTH = 4

_lock = threading.Lock()
# Longest first, so a value that contains another is masked whole. Replaced,
# never mutated, so readers need no lock.
_values: tuple[str, ...] = ()
_installed = False


def register(value: str) -> None:
    """Mask ``value`` in every log record created from now on."""
    global _values, _installed
    if len(value) < MIN_LENGTH or value in _values:
        return
    with _lock:
        _values = tuple(sorted({*_values, value}, key=len, reverse=True))
        if not _installed:
            _install_record_factory()
            _installed = True


def redact(text: str) -> str:
    """``text`` with every registered value replaced by :data:`MASK`."""
    for value in _values:
        if value in text:
            text = text.replace(value, MASK)
    return text


def _install_record_factory() -> None:
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:
            # A malformed format call: leave it to the handler's own error path
            # rather than raising from inside the caller's logging statement.
            return record
        masked = redact(message)
        if masked != message:
            record.msg, record.args = masked, None
        if record.exc_info:
            trace = logging.Formatter().formatException(record.exc_info)
            masked = redact(trace)
            if masked != trace:
                record.exc_text = masked
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return record

    logging.setLogRecordFactory(factory)
