"""Values the vault handled are masked out of every log record.

Each test starts from an empty registry (``empty_redaction_registry``) and
registers fresh random values: the record factory is process-wide.
"""

from __future__ import annotations

import io
import json
import logging
import random
import re
import time
from collections.abc import Callable, Iterator
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from vault import redact


pytestmark = pytest.mark.usefixtures("empty_redaction_registry")

Log = tuple[logging.Logger, io.StringIO]


@pytest.fixture
def log() -> Iterator[Log]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger(f"test.redact.{uuid4().hex}")
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.INFO)
    yield logger, stream
    logger.removeHandler(handler)


def _secret() -> str:
    return f"pw-{uuid4().hex}"


def test_registered_value_is_masked_in_messages_and_args(log: Log) -> None:
    logger, stream = log
    secret = _secret()
    redact.register(secret)

    logger.info("password is %s", secret)
    logger.info(f"inline {secret} too")

    output = stream.getvalue()
    assert secret not in output
    assert output.count(redact.MASK) == 2


def test_tracebacks_are_masked(log: Log) -> None:
    logger, stream = log
    secret = _secret()
    redact.register(secret)

    try:
        raise RuntimeError(f"sign-on failed for {secret}")
    except RuntimeError:
        logger.exception("boom")

    output = stream.getvalue()
    assert "RuntimeError" in output
    assert secret not in output


def test_a_value_containing_another_is_masked_whole() -> None:
    short = _secret()
    long = f"{short}-and-more"
    redact.register(short)
    redact.register(long)

    assert redact.redact(f"x {long} y") == f"x {redact.MASK} y"


def test_short_values_are_not_masked() -> None:
    redact.register("abc")
    assert redact.redact("abc abc") == "abc abc"


def test_a_malformed_log_call_does_not_raise_from_the_factory(log: Log) -> None:
    logger, _ = log
    redact.register(_secret())
    logger.handlers[0].handleError = lambda record: None

    logger.info("two args %s %s", "only-one")  # formatting fails in the handler


# ---------------------------------------------------------------------------
# Password syntax
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "CHGUSRPRF USRPRF(JOE) PASSWORD(Secret123) STATUS(*ENABLED)",
            "CHGUSRPRF USRPRF(JOE) PASSWORD(********) STATUS(*ENABLED)",
        ),
        ("crtusrprf joe Secret123 text('x')", "crtusrprf joe ******** text('x')"),
        (
            "CRTUSRPRF USRPRF(JOE) PASSWORD('a b)c')",
            "CRTUSRPRF USRPRF(JOE) PASSWORD('********')",
        ),
        (
            "CHGPWD CURPWD(old1234) NEWPWD(new5678)",
            "CHGPWD CURPWD(********) NEWPWD(********)",
        ),
        ("CHGDSTPWD OLDPWD( abc123 )", "CHGDSTPWD OLDPWD( ******** )"),
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD(''s3cr3t'')')",
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD('********')')",
        ),
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD(''pa(ss'')')",
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD('********')')",
        ),
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE s3cr3t')",
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE ********')",
        ),
        (
            "SET ENCRYPTION PASSWORD = 'topsecret' WITH HINT 'h'",
            "SET ENCRYPTION PASSWORD = '********' WITH HINT 'h'",
        ),
        ("set encryption password 'topsecret'", "set encryption password '********'"),
        (
            "SELECT ENCRYPT_AES(NAME, 'keypass1', 'hint') FROM T",
            "SELECT ENCRYPT_AES(NAME, '********', '********') FROM T",
        ),
        (
            "SELECT DECRYPT_CHAR(COL, 'keypass1') FROM T",
            "SELECT DECRYPT_CHAR(COL, '********') FROM T",
        ),
        (
            "CALL QSYS2.CHANGE_USER_PROFILE(P_USER_NAME => 'JOE', P_PASSWORD => 'abc12345')",
            "CALL QSYS2.CHANGE_USER_PROFILE(P_USER_NAME => 'JOE', P_PASSWORD => '********')",
        ),
    ],
)
def test_password_parameters_are_masked(text: str, expected: str) -> None:
    assert redact.redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "CHGUSRPRF JOE PASSWORD(*NONE)",
        "CHGUSRPRF JOE *SAME",
        "CHGUSRPRF USRPRF(&USR) PASSWORD(&PW)",
        "SET ENCRYPTION PASSWORD = :HV",
        "SELECT SYSTEM_VALUE_NAME FROM QSYS2.SYSTEM_VALUE_INFO WHERE NAME = 'QPWDEXPITV'",
        "DSPUSRPRF USRPRF(JOE)",
    ],
)
def test_special_values_and_variables_are_kept(text: str) -> None:
    assert redact.redact(text) == text


def test_a_value_inside_a_json_string_is_masked() -> None:
    secret = f'pw"{uuid4().hex}\\x'
    redact.register(secret)
    encoded = json.dumps({"command": f"sign on with {secret}"})

    assert secret not in redact.redact(encoded)
    assert json.dumps(secret)[1:-1] not in redact.redact(encoded)


def test_redact_value_walks_json_and_keeps_keys() -> None:
    secret = _secret()
    redact.register(secret)
    value = {
        "tools": [{"tool_args": {"command": "CHGUSRPRF JOE PASSWORD(abc12345)"}}],
        secret: (secret, 3, None),
    }

    assert redact.redact_value(value) == {
        "tools": [{"tool_args": {"command": "CHGUSRPRF JOE PASSWORD(********)"}}],
        secret: (redact.MASK, 3, None),
    }


def test_forget_drops_only_what_the_owner_alone_registered() -> None:
    mine, shared = _secret(), _secret()
    owner, other = uuid4(), uuid4()
    redact.register(mine, owner=owner)
    redact.register(shared, owner=owner)
    redact.register(shared, owner=other)

    redact.forget(owner)

    assert redact.redact(mine) == mine
    assert redact.redact(shared) == redact.MASK


# Each takes seconds (or, for the literals, doubles per added pair) when a
# pattern backtracks, and milliseconds when it is linear.
@pytest.mark.parametrize(
    "text",
    [
        "PWD(" * 10_000,  # every keyword scanned to the end of the text
        "PWD(" + " " * 2_000,  # every split of the blanks retried
        "PWD(x" + " " * 40_000,  # the blanks after a value rescanned
        "PWD('" + "PWD(''" * 8_000,  # keywords left open behind literals
        "ENCRYPT(" + "'a'" * 26,  # every split of the literals retried
        # Closed by a ')': the value's blanks are read once, never retried.
        "PWD(a" + " " * 40_000 + "b)",
        "PWD('x'" + " " * 40_000 + "y)",
    ],
    ids=[
        "unclosed-keywords",
        "blanks",
        "value-then-blanks",
        "literal-run",
        "adjacent-literals",
        "blanks-in-a-closed-value",
        "blanks-after-a-literal",
    ],
)
def test_masking_time_is_linear_on_hostile_text(text: str) -> None:
    start = time.perf_counter()
    redact.redact(text)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    ("text", "visible"),
    [
        # CL inside a SQL literal (how an agent runs CL): quotes are doubled.
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD(''Password(2024'')')",
            "Password(",
        ),
        ("CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD(''MyPwd(1)'')')", "MyPwd("),
        (
            "CALL QSYS2.QCMDEXC('CHGPWD CURPWD(''oldPwd(9'') NEWPWD(''newPwd(9'')')",
            "oldPwd(",
        ),
        # A SQL encryption password: the whole first literal stays visible.
        (
            "SELECT ENCRYPT_AES('Password(2024', 'Password(2024') FROM T",
            "'Password(2024'",
        ),
        # Unquoted (CL would reject it, but it is the user's password text).
        ("CHGUSRPRF USRPRF(JOE) PASSWORD(MyPwd(1)) STATUS(*ENABLED)", "MyPwd("),
    ],
)
def test_a_password_containing_pwd_paren_stays_masked(text: str, visible: str) -> None:
    assert visible not in redact.mask_passwords(text)


def test_a_hostile_log_line_is_masked_in_linear_time(log: Log) -> None:
    """The uvicorn access log writes an unauthenticated request's query string."""
    logger, _ = log
    redact.install()
    start = time.perf_counter()
    logger.info('"GET /health?q=%s HTTP/1.1" 200', "PWD(" * 10_000)
    assert time.perf_counter() - start < 1.0


def test_password_syntax_is_masked_in_log_lines(log: Log) -> None:
    logger, stream = log
    redact.install()

    logger.info("running %s", "CHGUSRPRF JOE PASSWORD(Hunter22)")

    assert "Hunter22" not in stream.getvalue()
    assert "PASSWORD(********)" in stream.getvalue()


# The gate ``_hinted`` replaced: a case-insensitive alternation of the hints.
_REGEX_GATE = re.compile("|".join(redact._HINTS), re.IGNORECASE)
_HINT_LETTERS = sorted(set("".join(redact._HINTS)))
# Characters whose case mapping is unusual: several upper-case to two or more
# characters (ß, ŉ, ǰ, ΐ, ﬆ), ſ and the Kelvin sign fold to ASCII letters,
# and ı / İ are the Turkish i.
_ODD_CASE = ("ß", "ſ", "K", "ı", "İ", "ŉ", "ǰ", "ΐ", "ﬆ", "ͅ", "é")
_SYNTAX = ("(", ")", "'", "''", " ", "=>", "=", "*NONE", "&PW", ":HV", "x9")


def _case_variants(letter: str) -> list[str]:
    """``letter`` as each character in :data:`_ODD_CASE` or its own two
    cases that matches it under ``re.IGNORECASE``."""
    candidates = (letter, letter.lower(), *_ODD_CASE)
    return [c for c in candidates if re.fullmatch(letter, c, re.IGNORECASE)]


def _gate_texts(rng: random.Random, count: int) -> list[str]:
    """Seeded texts around the hint words and the keywords that carry a
    password: each letter in either case or as another character that matches
    it case-insensitively, sometimes broken by a character with an odd case
    mapping, among CL and SQL syntax and random code points."""
    words = (*redact._HINTS, "CHGUSRPRF JOE", "ENCRYPT_AES", "ENCRYPTION PASSWORD")
    texts = []
    for _ in range(count):
        parts = []
        for _ in range(rng.randint(1, 6)):
            pick = rng.random()
            if pick < 0.45:
                word = "".join(
                    rng.choice(_case_variants(c)) if c.isalpha() else c
                    for c in rng.choice(words)
                )
                if rng.random() < 0.2:
                    at = rng.randrange(len(word) + 1)
                    word = word[:at] + rng.choice(_ODD_CASE) + word[at:]
                parts.append(word)
            elif pick < 0.7:
                parts.append(rng.choice(_SYNTAX))
            elif pick < 0.85:
                parts.append(rng.choice(_ODD_CASE))
            else:
                code = rng.randrange(0x110000)
                parts.append("x" if 0xD800 <= code <= 0xDFFF else chr(code))
        texts.append("".join(parts))
    return texts


def test_the_gate_passes_every_text_the_case_insensitive_pattern_matches() -> None:
    texts = _gate_texts(random.Random(330), 20_000)
    matched = [t for t in texts if _REGEX_GATE.search(t)]
    assert len(matched) > 5_000  # the fuzz reaches the gate
    assert [t for t in matched if not redact._hinted(t)] == []
    # The premise of _hinted: str.upper maps each character on its own.
    assert all("".join(c.upper() for c in t) == t.upper() for t in texts)


def test_the_gate_leaves_masking_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    texts = _gate_texts(random.Random(331), 5_000)
    masked = [redact.mask_passwords(t) for t in texts]
    assert sum(m != t for m, t in zip(masked, texts, strict=True)) > 100
    monkeypatch.setattr(redact, "_hinted", lambda text: bool(_REGEX_GATE.search(text)))
    assert [redact.mask_passwords(t) for t in texts] == masked


@pytest.mark.slow
def test_every_character_that_matches_a_hint_letter_upper_cases_to_it() -> None:
    """Every code point: one that matches a hint letter under
    ``re.IGNORECASE`` upper-cases to that one ASCII letter, so a text the
    case-insensitive pattern matches holds the hint in upper case."""
    letters = re.compile(f"[{''.join(_HINT_LETTERS)}]", re.IGNORECASE)
    found = []
    for code in range(0x110000):
        if 0xD800 <= code <= 0xDFFF:
            continue
        char = chr(code)
        if letters.fullmatch(char):
            upper = char.upper()
            assert upper in _HINT_LETTERS, (hex(code), upper)
            assert re.fullmatch(upper, char, re.IGNORECASE), hex(code)
            found.append(char)
    assert "ſ" in found and len(found) == 2 * len(_HINT_LETTERS) + 1


@pytest.mark.parametrize(
    "hint", [*redact._HINTS, "PAßWORD", "pwd", "uſrprf", "CrYpT"], ids=repr
)
def test_a_hint_across_a_slice_boundary_is_found_at_every_offset(hint: str) -> None:
    """The gate upper-cases overlapping slices: a hint is found wherever it
    falls against a slice boundary, also when one character becomes two
    (``PAßWORD`` upper-cases to ``PASSWORD``)."""
    assert _REGEX_GATE.search(hint) or hint == "PAßWORD"
    step = redact._SLICE - redact._OVERLAP
    for boundary in (redact._SLICE, step, step + redact._SLICE, 2 * step):
        for offset in range(-len(hint) - 1, 2):
            at = boundary + offset
            text = "é" * at + hint + "é" * 40
            assert redact._hinted(text), (boundary, offset)
            assert redact._hinted("é" * at + hint), (boundary, offset)
    # A hint split by one character is no hint.
    assert not redact._hinted("é" * (redact._SLICE - 3) + "PASS-WORD" + "é" * 10)


def test_the_gate_holds_a_bounded_copy_of_a_large_non_ascii_text() -> None:
    """One upper-cased copy of 10 MB of non-ASCII text takes about 130 MiB."""
    import tracemalloc

    text = "é" * 10_000_000 + "x"
    tracemalloc.start()
    try:
        assert not redact._hinted(text)
        assert redact.mask_passwords(text) is text
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024


def test_the_gate_is_faster_than_the_pattern_it_replaces() -> None:
    """Most stored text (a tool's JSON rows) holds no hint: the gate is all
    the masking it gets."""
    rows = [
        {"TABLE_NAME": f"T{i:05d}", "TABLE_TEXT": "Catalog table"} for i in range(8000)
    ]
    text = json.dumps(rows)

    def best(gate: Callable[[str], object]) -> float:
        times = []
        for _ in range(5):
            start = time.perf_counter()
            gate(text)
            times.append(time.perf_counter() - start)
        return min(times)

    assert not redact._hinted(text)
    # About 12 times faster when measured; 3 leaves room for a noisy runner.
    assert best(redact._hinted) * 3 < best(_REGEX_GATE.search)


def test_open_runs_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs that never end cannot grow the set of run values."""
    monkeypatch.setattr(redact, "OPEN_RUNS", 64)
    for i in range(redact.OPEN_RUNS + 1):
        redact.register_sensitive(_secret(), principal=f"p{i}", run_id="run")

    assert len(redact._runs) == redact.OPEN_RUNS
    assert ("p0", "run") not in redact._runs


def test_an_owners_runs_are_bounded_and_service_accounts_count_for_their_person() -> (
    None
):
    redact.register_sensitive(_secret(), principal="victim", run_id="v1")
    for i in range(redact.OWNER_RUNS + 1):
        account = "sa:one" if i % 2 else "sa:two"
        redact.register_sensitive(
            _secret(), principal=account, run_id=f"m{i}", owner="mallory"
        )

    mallorys = [e for e in redact._runs.values() if e.owner == "mallory"]
    assert len(mallorys) == redact.OWNER_RUNS
    assert ("victim", "v1") in redact._runs


def test_an_owners_values_are_bounded_by_size() -> None:
    wide = "\x01" * redact.SENSITIVE_MAX_LENGTH  # JSON-escaped six times longer
    for run in range(6):
        for i in range(redact.RUN_VALUES):
            redact.register_sensitive(
                f"{i:04}{wide}"[: redact.SENSITIVE_MAX_LENGTH],
                principal="mallory",
                run_id=f"r{run}",
            )

    held = sum(e.size for e in redact._runs.values() if e.owner == "mallory")
    assert 0 < held <= redact.OWNER_BYTES


def test_run_values_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = _secret()
    redact.register_sensitive(secret, principal="alice", run_id="r1")
    later = time.monotonic() + redact.RUN_MAX_AGE + 1
    monkeypatch.setattr(redact.time, "monotonic", lambda: later)

    assert secret not in redact.stored_values(run_ids={"r1"}, user="alice")


def test_a_value_longer_than_any_password_is_not_registered() -> None:
    value = "k" * (redact.SENSITIVE_MAX_LENGTH + 1)
    redact.register_sensitive(value, principal="alice", run_id="r1")

    assert redact.redact(value) == value
    assert not redact._runs


# ---------------------------------------------------------------------------
# Bounds (F19)
# ---------------------------------------------------------------------------


def test_registering_a_known_value_again_changes_nothing() -> None:
    """Every reveal registers its value again: that must not rebuild the set."""
    secret, owner = _secret(), uuid4()
    redact.register(secret, owner=owner)
    values = redact._values

    redact.register(secret, owner=owner)

    assert redact._values is values


def test_a_principals_sensitive_values_in_the_logs_are_bounded() -> None:
    principal = f"p-{uuid4().hex}"
    first, *rest = [_secret() for _ in range(redact.SENSITIVE_PER_PRINCIPAL + 1)]
    for value in (first, *rest):
        redact.register_sensitive(value, principal=principal, run_id=None)

    assert redact.redact(first) == first
    assert all(redact.redact(value) == redact.MASK for value in rest)


def test_evicting_a_sensitive_value_never_unmasks_a_vault_value() -> None:
    principal, shared = f"p-{uuid4().hex}", _secret()
    redact.register(shared, owner=uuid4())  # a vault secret
    redact.register_sensitive(shared, principal=principal, run_id=None)
    for _ in range(redact.SENSITIVE_PER_PRINCIPAL):
        redact.register_sensitive(_secret(), principal=principal, run_id=None)

    assert redact.redact(shared) == redact.MASK


def test_a_persons_service_accounts_share_one_bound_in_the_logs() -> None:
    first, *rest = [_secret() for _ in range(redact.SENSITIVE_PER_PRINCIPAL + 1)]
    for i, value in enumerate((first, *rest)):
        account = "sa:one" if i % 2 else "sa:two"
        redact.register_sensitive(
            value, principal=account, run_id=None, owner="mallory"
        )

    assert redact.redact(first) == first
    assert all(redact.redact(value) == redact.MASK for value in rest)


def test_all_sensitive_values_in_the_logs_are_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A backstop for owners no request names: many owners, few values each."""
    monkeypatch.setattr(redact, "SENSITIVE_TOTAL", 8)
    first, *rest = [_secret() for _ in range(redact.SENSITIVE_TOTAL + 1)]
    for i, value in enumerate((first, *rest)):
        redact.register_sensitive(value, principal=f"sa:bot{i}", run_id=None)

    assert redact.redact(first) == first
    assert all(redact.redact(value) == redact.MASK for value in rest)
    assert len(redact._sensitive_order) == redact.SENSITIVE_TOTAL


def test_a_value_with_no_letter_or_digit_is_not_registered() -> None:
    """A header of four blanks would mask every indented traceback line."""
    redact.register("    ", owner=uuid4())
    redact.register_sensitive("----", principal="alice", run_id="r1")
    line = 'Traceback (most recent call last):\n  File "x.py", line 1\n    boom() ----'

    assert redact.redact(line) == line
    assert not redact._sensitive


def test_a_punctuation_only_sensitive_value_still_masks_its_run() -> None:
    """IBM i accepts a password of special characters only (QPWDLVL 2 or 3, or
    $ @ # _ at level 0 or 1): it masks nothing now, not even its own run."""
    secret, run_id = "#$@_#$@_", str(uuid4())
    redact.register_sensitive(secret, principal="alice", run_id=run_id, owner="alice")

    assert secret in redact.stored_values([run_id], user="alice")


_CHARS = "aB1é\"\\'*() \n📝"


# Each example forgets its values, so sharing the test's one registry is safe.
@settings(
    max_examples=500,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    values=st.lists(
        st.text(_CHARS, min_size=redact.MIN_LENGTH, max_size=12).filter(
            lambda value: any(c.isalnum() for c in value)
        ),
        min_size=1,
        max_size=3,
    ),
    before=st.text(_CHARS, max_size=20),
    after=st.text(_CHARS, max_size=20),
    ascii_only=st.booleans(),
)
def test_no_registered_value_survives_in_text_or_in_json(
    values: list[str], before: str, after: str, ascii_only: bool
) -> None:
    text = before + values[0] + after
    try:
        for value in values:
            redact.register(value, owner="example")
        assert values[0] not in redact.redact(text)
        stored = redact.redact(json.dumps({"key": text}, ensure_ascii=ascii_only))
        assert json.dumps(values[0], ensure_ascii=ascii_only)[1:-1] not in stored
    finally:
        redact.forget("example")
