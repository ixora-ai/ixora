"""``ixp_`` token format, checksum, and principal-name rules (no database)."""

from __future__ import annotations

import hashlib

import pytest

from auth.principals import (
    TOKEN_PREFIX,
    generate_token,
    hash_token,
    is_well_formed,
    validate_principal_name,
)


def test_generated_tokens_have_a_fixed_shape_and_a_valid_checksum() -> None:
    tokens = {generate_token() for _ in range(200)}

    assert len(tokens) == 200
    for token in tokens:
        assert token.startswith(TOKEN_PREFIX)
        assert len(token) == 53  # ixp_ + 43 base62 (32 bytes) + 6 base62 (CRC32)
        assert token[4:].isalnum() and token[4:].isascii()
        assert is_well_formed(token)


@pytest.mark.parametrize(
    ("raw", "token", "sha256"),
    [
        (
            bytes(range(32)),
            "ixp_003aUlTJC7tjlCTQj2uNU3MFagCXG9LRKRcwGkBIDlf1Yo7hP",
            "aff129a8036ec62753f71d4e50bf11bcedfca19b4618d14adae8e67836ebe36c",
        ),
        (
            bytes(32),
            "ixp_00000000000000000000000000000000000000000002CZclj",
            "a2d5df9c1e21b51689bf983879a37b20e84e00041c23f68ab7153955d08c4fb1",
        ),
    ],
)
def test_the_ixora_cli_generates_the_same_tokens(
    monkeypatch: pytest.MonkeyPatch, raw: bytes, token: str, sha256: str
) -> None:
    """The CLI mints the bootstrap admin token and sends only its hash; these
    vectors are shared with ixora-cli's stack-keys tests."""
    monkeypatch.setattr("auth.principals.secrets.token_bytes", lambda n: raw)

    assert generate_token() == token
    assert is_well_formed(token)
    assert hash_token(token) == sha256


def test_every_single_character_typo_fails_the_checksum() -> None:
    token = generate_token()
    for i in range(len(TOKEN_PREFIX), len(token)):
        replacement = "0" if token[i] != "0" else "1"
        assert not is_well_formed(token[:i] + replacement + token[i + 1 :]), i


@pytest.mark.parametrize(
    "token",
    [
        "",
        "ixr_" + "A" * 49,  # another product's prefix
        "IXP_" + "A" * 49,
        "ixp_" + "A" * 48,  # short
        "ixp_" + "A" * 50,  # long
        "ixp_" + "A" * 48 + "-",  # outside base62
        "ixp_" + "A" * 49 + "\n",
    ],
)
def test_malformed_tokens_are_rejected(token: str) -> None:
    assert not is_well_formed(token)


def test_hash_is_sha256_hex_of_the_whole_token() -> None:
    token = generate_token()
    assert hash_token(token) == hashlib.sha256(token.encode()).hexdigest()


@pytest.mark.parametrize("name", ["admin", "adam", "a", "ops.team_1-x", "0", "a" * 64])
def test_valid_principal_names(name: str) -> None:
    assert validate_principal_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", "Adam", "-adam", ".adam", "_adam", "__scheduler__", "sa:bot", "a b", "a" * 65],
)
def test_invalid_principal_names(name: str) -> None:
    with pytest.raises(ValueError, match="Invalid user name"):
        validate_principal_name(name)


def test_local_is_reserved_for_auth_none() -> None:
    with pytest.raises(ValueError, match="reserved"):
        validate_principal_name("local")
