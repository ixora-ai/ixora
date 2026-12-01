"""Mask secrets out of everything the process logs, stores or exports.

``SecretStr`` masks ``repr``/``str``, but a plaintext can still reach a log line
through an f-string, a driver error, or a traceback, and a password the model
types into a CL command or a SQL statement lands in the stored session and the
trace. :func:`redact` masks two kinds of secret:

- **Known values.** Like GitHub Actions masking, :func:`register` remembers each
  value the vault stores or reveals (and each env-sourced key at boot, each
  Basic-auth header value, each ``sensitive`` tool parameter). Values shorter
  than :data:`MIN_LENGTH` are not masked: they would match everywhere and wreck
  the output, and a secret that short is no secret.
- **Password syntax.** CL password parameters (``PASSWORD(…)``, ``PWD(…)``,
  ``NEWPWD``/``CURPWD``/``OLDPWD`` and any other ``…PWD``/``…PASSWORD``
  keyword, quoted or not, and the positional password of ``CRTUSRPRF`` and
  ``CHGUSRPRF``), SQL ``SET ENCRYPTION PASSWORD``, the string literals of
  ``ENCRYPT_*``/``DECRYPT_*`` calls, and ``PASSWORD => '…'`` named arguments
  (``QSYS2.CHANGE_USER_PROFILE`` and other SQL services). Special values
  (``*NONE``, ``*SAME``), CL variables (``&PW``) and host variables are kept.

Where it applies:

- **Logs.** :func:`install` sets a log-record factory that masks every
  record's message, traceback and stack text, for every logger (``agno``
  included) and handler, before any handler formats it.
- **Sessions, runs and traces.** ``db.session.RedactingPostgresDb`` runs
  :func:`redact_value` over what agno writes (see its docstring).

:func:`forget` drops the values a vault secret registered once it is deleted.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Hashable
from typing import Any

MASK = "********"
MIN_LENGTH = 4

_lock = threading.Lock()
# value -> the owners that registered it; ``None`` is a permanent registration.
_owners: dict[str, set[Hashable | None]] = {}
# Longest first, so a value that contains another is masked whole. Replaced,
# never mutated, so readers need no lock.
_values: tuple[str, ...] = ()
_installed = False


def register(value: str, owner: Hashable | None = None) -> None:
    """Mask ``value`` from now on; ``owner`` (a vault secret id) lets
    :func:`forget` drop it again."""
    if len(value) < MIN_LENGTH:
        return
    # The same value inside a JSON string (a trace attribute, a stored run).
    escaped = json.dumps(value)[1:-1]
    global _values
    with _lock:
        for form in {value, escaped}:
            _owners.setdefault(form, set()).add(owner)
        _values = tuple(sorted(_owners, key=len, reverse=True))
    install()


def forget(owner: Hashable) -> None:
    """Stop masking the values only ``owner`` registered."""
    global _values
    with _lock:
        for value in [v for v, owners in _owners.items() if owner in owners]:
            _owners[value].discard(owner)
            if not _owners[value]:
                del _owners[value]
        _values = tuple(sorted(_owners, key=len, reverse=True))


# ---------------------------------------------------------------------------
# Password syntax
# ---------------------------------------------------------------------------

_QUOTED = r"'(?:[^']|'')*'"
# A value that is not a secret: a special value, a CL or host variable, a
# parameter marker, or one already masked.
_KEEP = ("*", "&", ":", "?")
# Cheap gate: text without any of these carries no password syntax.
_HINT = re.compile(r"PASSWORD|PWD|CRYPT|USRPRF", re.IGNORECASE)
# A CL keyword touches its parenthesis: ``PASSWORD(x)``, never the prose of
# "a password (not *NOPWD)". Every pattern here runs on hostile text (request
# lines, stored sessions), so each must stay linear: an unquoted value's
# blanks are read once (possessive), never split between the value and its
# parentheses, and :func:`mask_passwords` searches only up to the last ``)``.
_CL_KEYWORD = re.compile(
    rf"(\b\w*(?:PASSWORD|PWD)\(\s*+)"
    rf"({_QUOTED}(?=\s*\))|(?:[^)\s]|\s++(?=[^)\s]))*+)"
    rf"(\s*\))",
    re.IGNORECASE,
)
_CL_POSITIONAL = re.compile(
    rf"(\b(?:CRTUSRPRF|CHGUSRPRF)\s+[^\s()']+\s+)({_QUOTED}|[^\s()']+)(?=[\s')]|$)",
    re.IGNORECASE,
)
_SQL_PASSWORD = re.compile(
    rf"(\bENCRYPTION\s+PASSWORD\s*(?:=\s*)?|\b\w*(?:PASSWORD|PWD)\s*=>\s*)({_QUOTED})",
    re.IGNORECASE,
)
# Literals are atomic: ``'a''b'`` is one literal, never retried as two, so an
# unclosed call over adjacent literals does not try every split.
_CRYPT_CALL = re.compile(
    rf"\b(?:EN|DE)CRYPT(?:_\w+)?\s*\((?:[^()']|(?>{_QUOTED})|\((?:[^()']|(?>{_QUOTED}))*\))*\)",
    re.IGNORECASE,
)
_LITERAL = re.compile(_QUOTED)


def _mask(value: str) -> str:
    bare = value.strip().strip("'").strip()
    if not bare or bare.startswith(_KEEP):
        return value
    return f"'{MASK}'" if value.startswith("'") else MASK


def _masked_group(match: re.Match[str]) -> str:
    return match.group(1) + _mask(match.group(2)) + "".join(match.groups()[2:])


def mask_passwords(text: str) -> str:
    """``text`` with the value of every password parameter masked."""
    if not _HINT.search(text):
        return text
    # A keyword after the last ``)`` can never close: search only up to it, so
    # an unclosed keyword is not scanned to the end of the text. Before it,
    # every keyword closes at the first ``)`` and the search resumes after it.
    end = text.rfind(")") + 1
    text = _CL_KEYWORD.sub(_masked_group, text[:end]) + text[end:]
    text = _CL_POSITIONAL.sub(_masked_group, text)
    text = _SQL_PASSWORD.sub(_masked_group, text)
    return _CRYPT_CALL.sub(
        lambda call: _LITERAL.sub(lambda lit: _mask(lit.group()), call.group()),
        text,
    )


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------


def redact(text: str) -> str:
    """``text`` with every registered value and password parameter masked."""
    for value in _values:
        if value in text:
            text = text.replace(value, MASK)
    return mask_passwords(text)


def redact_value(value: Any, text: Callable[[str], str] = redact) -> Any:
    """``text`` (:func:`redact`) over every string in a JSON-like value; keys
    are kept."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {key: redact_value(item, text) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(redact_value(item, text) for item in value)
    return value


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------


def install() -> None:
    """Mask every log record created from now on (idempotent)."""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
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
