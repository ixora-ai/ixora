"""PBKDF2-HMAC-SHA256 password hashing: format, round trip, and refusals."""

from __future__ import annotations

import pytest

from auth.passwords import (
    ITERATIONS,
    check_strength,
    hash_password,
    verify_password,
)


def test_hash_format_and_round_trip() -> None:
    stored = hash_password("correct horse battery")

    algorithm, iterations, salt, digest = stored.split("$")
    assert (algorithm, int(iterations)) == ("pbkdf2_sha256", ITERATIONS)
    assert ITERATIONS == 600_000
    assert salt and digest
    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse battery!", stored)


def test_each_hash_has_its_own_salt() -> None:
    assert hash_password("same password here") != hash_password("same password here")


@pytest.mark.parametrize(
    "stored", [None, "", "garbage", "md5$1$x$y", "pbkdf2_sha256$x$y$z"]
)
def test_no_or_malformed_hash_never_matches(stored: str | None) -> None:
    assert verify_password("anything at all", stored) is False


@pytest.mark.parametrize(
    ("password", "ok"),
    [("x" * 11, False), ("x" * 12, True), ("x" * 1024, True), ("x" * 1025, False)],
)
def test_strength_is_length(password: str, ok: bool) -> None:
    assert (check_strength(password) is None) == ok
