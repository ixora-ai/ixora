"""Mask secrets out of everything the process logs, stores or exports.

``SecretStr`` masks ``repr``/``str``, but a plaintext can still reach a log line
through an f-string, a driver error, or a traceback, and a password the model
types into a CL command or a SQL statement lands in the stored session and the
trace. Two kinds of secret are masked:

- **Known values.** Like GitHub Actions masking, :func:`register` remembers each
  value the vault stores or reveals (and each env-sourced key at boot, each
  Basic-auth header value), and :func:`register_sensitive` each ``sensitive``
  tool parameter. Values shorter than :data:`MIN_LENGTH` are not masked: they
  would match everywhere and wreck the output, and a secret that short is no
  secret. A value with no letter or digit is not masked in the logs, where four
  blanks would blank every indented line; a ``sensitive`` one still masks its
  own run's rows.
- **Password syntax.** CL password parameters (``PASSWORD(…)``, ``PWD(…)``,
  ``NEWPWD``/``CURPWD``/``OLDPWD`` and any other ``…PWD``/``…PASSWORD``
  keyword, quoted or not, and the positional password of ``CRTUSRPRF`` and
  ``CHGUSRPRF``), SQL ``SET ENCRYPTION PASSWORD``, the string literals of
  ``ENCRYPT_*``/``DECRYPT_*`` calls, and ``PASSWORD => '…'`` named arguments
  (``QSYS2.CHANGE_USER_PROFILE`` and other SQL services). Special values
  (``*NONE``, ``*SAME``), CL variables (``&PW``) and host variables are kept.

Where it applies:

- **Logs.** :func:`install` sets a log-record factory that runs :func:`redact`
  (every known value and password syntax) over every record's message,
  traceback and stack text, for every logger (``agno`` included) and handler,
  before any handler formats it.
- **Sessions, runs and traces** (``db.redacted.RedactingPostgresDb``) are never
  masked with a principal's values: a member reads their own rows back, so a
  guess that came back masked would confirm another user's secret. They get
  :func:`stored_values` only: the instance's own values of
  :data:`INSTANCE_MIN_LENGTH` or more (too long to guess), and the sensitive
  values of the run being stored (by its user and id), which its caller saw
  while it ran.

:func:`forget` drops the values a vault secret registered once it is deleted.
"""

from __future__ import annotations

import bisect
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, field
from typing import Any

MASK = "********"
MIN_LENGTH = 4
# An instance value this long also masks stored data: a masked copy would
# confirm a guess, and a value this long cannot be guessed.
INSTANCE_MIN_LENGTH = 20
# A ``sensitive`` value masks its run's stored rows until one of these bounds
# drops it: no new value for RUN_MAX_AGE seconds; more than OWNER_RUNS runs for
# its owner (the person a service account acts for) or OPEN_RUNS in all, the
# oldest dropped first; more than OWNER_BYTES of values for its owner or
# TOTAL_BYTES in all, the newest runs that fit kept. A run or trace keeps its
# newest RUN_VALUES values.
RUN_MAX_AGE = 7 * 24 * 60 * 60
OWNER_RUNS = 512
OWNER_BYTES = 1 << 20
OPEN_RUNS = 4096
TOTAL_BYTES = 16 << 20
RUN_VALUES = 32
# Sensitive values each owner (as above) keeps masked in the logs, and all
# owners together; the oldest is dropped first (never a value the vault or the
# environment registered too).
SENSITIVE_PER_PRINCIPAL = 256
SENSITIVE_TOTAL = 2048
# The owner of every value from a queued run whose submitter is no longer
# active (a revoked or expired service account): one bucket, so revoking
# accounts does not open a fresh bound for each. Not a principal name.
INACTIVE_OWNER = "(inactive submitter)"
# A longer ``sensitive`` value is not registered: an IBM i password is at most
# 128 characters, and a key or token is far shorter than this.
SENSITIVE_MAX_LENGTH = 1024

_lock = threading.Lock()
# value -> {owner that registered it: whether it masks stored data too};
# ``None`` is a permanent registration.
_owners: dict[str, dict[Hashable | None, bool]] = {}
# Longest first, so a value that contains another is masked whole. Replaced,
# never mutated, so readers need no lock.
_values: tuple[str, ...] = ()
# The values that also mask stored data, longest first.
_instance: tuple[str, ...] = ()


@dataclass
class _RunValues:
    owner: Hashable | None
    at: float
    values: dict[str, None] = field(default_factory=dict)
    size: int = 0


# ``(user, run id)``, or ``(_TRACE, trace id)`` -> that run's or trace's
# sensitive values, least recently added to first.
_runs: OrderedDict[tuple[Hashable, str], _RunValues] = OrderedDict()
_TRACE = object()
# The log owner of a principal's sensitive values.
_SENSITIVE = "sensitive"
# owner -> its sensitive values in the logs, oldest first; and every owner's,
# oldest first.
_sensitive: dict[Hashable | None, OrderedDict[str, None]] = {}
_sensitive_order: OrderedDict[tuple[Hashable | None, str], None] = OrderedDict()
_installed = False


def _forms(value: str) -> set[str]:
    # The same value inside a JSON string (a trace attribute, a stored run, a
    # model's tool-call arguments), with or without its non-ASCII escaped.
    return {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}


def _longest_first(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(values, key=len, reverse=True))


def _insert(values: tuple[str, ...], value: str) -> tuple[str, ...]:
    """``values`` (longest first) with ``value`` in its place, without a sort."""
    at = bisect.bisect_left(values, -len(value), key=lambda v: -len(v))
    return (*values[:at], value, *values[at:])


def register(
    value: str, owner: Hashable | None = None, *, instance: bool = False
) -> None:
    """Mask ``value`` in the logs from now on; ``owner`` (a vault secret id) lets
    :func:`forget` drop it again. An ``instance`` value (the instance's own: an
    environment key, a vault secret with no owner, an instance toolkit's header)
    of :data:`INSTANCE_MIN_LENGTH` or more masks stored data too. Registering a
    value again (every reveal does) changes nothing. A value with no letter or
    digit is not masked: four blanks would blank every indented log line."""
    if len(value) < MIN_LENGTH or not any(c.isalnum() for c in value):
        return
    stored = instance and len(value) >= INSTANCE_MIN_LENGTH
    global _values, _instance
    with _lock:
        for form in _forms(value):
            owners = _owners.setdefault(form, {})
            if owners.get(owner) or (owner in owners and not stored):
                continue
            if not owners:
                _values = _insert(_values, form)
            if stored and not any(owners.values()):
                _instance = _insert(_instance, form)
            owners[owner] = stored
    install()


def forget(owner: Hashable) -> None:
    """Stop masking the values only ``owner`` registered."""
    with _lock:
        _discard([v for v, owners in _owners.items() if owner in owners], owner)


def _discard(values: Iterable[str], owner: Hashable) -> None:
    """Drop ``owner``'s registration of ``values`` (under the lock)."""
    global _values, _instance
    gone: set[str] = set()
    for value in values:
        owners = _owners[value]
        owners.pop(owner, None)
        if not owners:
            del _owners[value]
        if not any(owners.values()):
            gone.add(value)
    _values = tuple(v for v in _values if v in _owners)
    _instance = tuple(v for v in _instance if v not in gone)


def register_sensitive(
    value: str,
    *,
    principal: Hashable | None,
    run_id: str | None,
    trace_id: str | None = None,
    owner: Hashable | None = None,
) -> None:
    """Mask a ``sensitive: true`` tool value in the logs, in the stored rows of
    its run, which ``principal`` (the run's ``user_id``) and ``run_id`` name,
    and in the spans of its trace (``trace_id``) until the trace ends. A run
    with no user masks the logs only. ``owner`` (default ``principal``) is who
    the value counts against: in the bounds above, and in the logs, which keep
    each owner's newest :data:`SENSITIVE_PER_PRINCIPAL`. A value with no letter
    or digit masks its run only, not the logs."""
    if not MIN_LENGTH <= len(value) <= SENSITIVE_MAX_LENGTH:
        return
    budget = principal if owner is None else owner
    logged = any(c.isalnum() for c in value)
    if logged:
        register(value, owner=(_SENSITIVE, budget))
    with _lock:
        if logged:
            _keep_in_logs(budget, value)
        if principal is None or run_id is None:
            return
        now = time.monotonic()
        _add_run_values((principal, run_id), budget, now, _forms(value))
        if trace_id is not None:
            _add_run_values((_TRACE, trace_id), budget, now, _forms(value))
        _bound(now)


def _keep_in_logs(owner: Hashable | None, value: str) -> None:
    """Make ``value`` ``owner``'s newest sensitive value in the logs, within the
    log bounds (under the lock)."""
    kept = _sensitive.setdefault(owner, OrderedDict())
    kept.pop(value, None)
    kept[value] = None
    _sensitive_order.pop((owner, value), None)
    _sensitive_order[(owner, value)] = None
    while len(kept) > SENSITIVE_PER_PRINCIPAL:
        oldest, _ = kept.popitem(last=False)
        _sensitive_order.pop((owner, oldest), None)
        _drop_sensitive(owner, oldest)
    while len(_sensitive_order) > SENSITIVE_TOTAL:
        (owner_of, oldest), _ = _sensitive_order.popitem(last=False)
        bucket = _sensitive.get(owner_of)
        if bucket is not None:
            bucket.pop(oldest, None)
        _drop_sensitive(owner_of, oldest)


def _drop_sensitive(owner: Hashable | None, value: str) -> None:
    """Stop masking ``owner``'s sensitive ``value`` in the logs (under the lock)."""
    log_owner = (_SENSITIVE, owner)
    _discard([f for f in _forms(value) if log_owner in _owners.get(f, {})], log_owner)


def _add_run_values(
    key: tuple[Hashable, str], owner: Hashable | None, now: float, forms: Iterable[str]
) -> None:
    """Add ``forms`` to ``key``'s values (under the lock)."""
    entry = _runs.pop(key, None) or _RunValues(owner, now)
    entry.at = now
    for form in forms:
        if form not in entry.values:
            entry.values[form] = None
            entry.size += len(form)
    while len(entry.values) > 3 * RUN_VALUES:
        oldest = next(iter(entry.values))
        del entry.values[oldest]
        entry.size -= len(oldest)
    _runs[key] = entry


def _bound(now: float) -> None:
    """Keep the newest entries within the bounds above (under the lock)."""
    runs: dict[Hashable | None, int] = {}
    sizes: dict[Hashable | None, int] = {}
    total_runs = total_size = 0
    drop = []
    for key, entry in reversed(_runs.items()):
        owner_runs = runs.get(entry.owner, 0) + 1
        owner_size = sizes.get(entry.owner, 0) + entry.size
        if (
            now - entry.at > RUN_MAX_AGE
            or owner_runs > OWNER_RUNS
            or owner_size > OWNER_BYTES
            or total_runs + 1 > OPEN_RUNS
            or total_size + entry.size > TOTAL_BYTES
        ):
            drop.append(key)
            continue
        runs[entry.owner], sizes[entry.owner] = owner_runs, owner_size
        total_runs, total_size = total_runs + 1, total_size + entry.size
    for key in drop:
        del _runs[key]


def adopt(user: Hashable, parent_run_id: str, run_ids: Iterable[str]) -> None:
    """Mask ``user``'s run ``parent_run_id`` with the sensitive values of
    ``user``'s runs ``run_ids`` too: a team or workflow run carries its member
    runs' replies."""
    with _lock:
        now = time.monotonic()
        for run_id in run_ids:
            entry = _runs.get((user, run_id))
            if entry is not None and run_id != parent_run_id:
                _add_run_values((user, parent_run_id), entry.owner, now, entry.values)
        _bound(now)


def end_trace(trace_id: str) -> None:
    """Drop the sensitive values kept for a trace's spans: its root span is
    stored last. A run's own values stay: the run may pause, and continue under
    another trace, or be saved again after its root span (a cancel)."""
    with _lock:
        _runs.pop((_TRACE, trace_id), None)


def stored_values(
    run_ids: Iterable[str] = (),
    trace_id: str | None = None,
    user: Hashable | None = None,
) -> tuple[str, ...]:
    """The known values stored data is masked with, longest first: the
    instance's long values, and the sensitive values of ``user``'s runs
    ``run_ids`` and of the trace ``trace_id``."""
    keys: list[tuple[Hashable, str]] = (
        [] if user is None else [(user, run_id) for run_id in run_ids]
    )
    if trace_id is not None:
        keys.append((_TRACE, trace_id))
    now = time.monotonic()
    with _lock:
        scoped = [
            value
            for key in keys
            if (entry := _runs.get(key)) is not None and now - entry.at <= RUN_MAX_AGE
            for value in entry.values
        ]
    return _longest_first({*_instance, *scoped}) if scoped else _instance


def mask(text: str, values: Iterable[str]) -> str:
    """``text`` with each of ``values`` (longest first) masked."""
    for value in values:
        if value in text:
            text = text.replace(value, MASK)
    return text


# ---------------------------------------------------------------------------
# Password syntax
# ---------------------------------------------------------------------------

_QUOTED = r"'(?:[^']|'')*'"
# A value that is not a secret: a special value, a CL or host variable, a
# parameter marker, or one already masked.
_KEEP = ("*", "&", ":", "?")
# Cheap gate: text without any of these, in any case, carries no password
# syntax (:func:`_hinted`).
_HINTS = ("PASSWORD", "PWD", "CRYPT", "USRPRF")
# :func:`_hinted` upper-cases this many characters at a time, each slice
# overlapping the last by one character less than the longest hint.
_SLICE = 64 * 1024
_OVERLAP = max(len(hint) for hint in _HINTS) - 1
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


def _hinted(text: str) -> bool:
    """Whether ``text`` holds one of :data:`_HINTS` in any case, so the
    patterns below can match.

    A substring test on the upper-cased text: a case-insensitive alternation
    has no literal for the regex engine to search for, so it tries every
    position (12 times slower on a large tool result, and every stored run and
    log line passes here). It passes every text that
    ``PASSWORD|PWD|CRYPT|USRPRF`` matches under ``re.IGNORECASE``: each
    character that matches one of these letters case-insensitively (the ASCII
    letter in either case, or ``ſ`` for ``S``) upper-cases to that one letter,
    and ``str.upper`` maps each character on its own. A character that
    upper-cases to more than one (``ß`` to ``SS``) can only pass more text to
    the patterns, which then decide as before.

    The text is upper-cased in slices of :data:`_SLICE` characters, so the
    copy stays bounded: one copy of a large non-ASCII text would take up to
    13 times its size. Consecutive slices overlap by one character less than
    the longest hint. ``str.upper`` never drops a character, so a hint of
    ``n`` letters comes from at most ``n`` consecutive characters, and those
    lie whole in some slice."""
    step = _SLICE - _OVERLAP
    for start in range(0, max(len(text) - _OVERLAP, 1), step):
        upper = text[start : start + _SLICE].upper()
        if any(hint in upper for hint in _HINTS):
            return True
    return False


def mask_passwords(text: str) -> str:
    """``text`` with the value of every password parameter masked."""
    if not _hinted(text):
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
    """``text`` with every registered value and password parameter masked, for
    the logs. Stored data never gets this (see the module docstring)."""
    return mask_passwords(mask(text, _values))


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
