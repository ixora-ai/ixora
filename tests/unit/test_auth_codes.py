"""The ``ixp_`` sign-in key and ``ixc_`` one-time code formats."""

from __future__ import annotations

import pytest

from auth.principals import (
    CODE_PREFIX,
    SIGN_IN_PREFIX,
    _invalid_code,
    generate_token,
    hash_token,
    is_well_formed,
    validate_principal_name,
)


@pytest.mark.parametrize("prefix", [SIGN_IN_PREFIX, CODE_PREFIX])
def test_format_is_prefix_body_and_checksum(prefix: str) -> None:
    token = generate_token(prefix)

    assert token.startswith(prefix)
    assert len(token) == len(prefix) + 43 + 6
    assert token[len(prefix) :].isalnum()
    assert is_well_formed(token, prefix)
    assert generate_token(prefix) != token


def test_default_prefix_is_the_sign_in_key() -> None:
    """``dev/sandbox/sbx`` generates the bootstrap key with no argument."""
    assert generate_token().startswith("ixp_")


def test_a_key_is_not_a_code_and_back() -> None:
    assert not is_well_formed(generate_token(SIGN_IN_PREFIX), CODE_PREFIX)
    assert not is_well_formed(generate_token(CODE_PREFIX), SIGN_IN_PREFIX)


def test_a_typo_fails_the_checksum() -> None:
    token = generate_token()
    typo = token[:10] + ("A" if token[10] != "A" else "B") + token[11:]

    assert not is_well_formed(typo)
    assert not is_well_formed(token[:-1])
    assert not is_well_formed(token + "x")
    assert not is_well_formed(token[:-6] + "!!!!!!")


def test_hash_is_sha256_hex() -> None:
    assert hash_token("ixp_x") == hash_token("ixp_x")
    assert len(hash_token("ixp_x")) == 64


@pytest.mark.parametrize("name", ["bob", "a", "ci.bot_1-x", "0admin"])
def test_valid_names(name: str) -> None:
    assert validate_principal_name(name) == name


@pytest.mark.parametrize("name", ["", "Bob", "_x", "sa:ci", "a" * 65, "local", "b b"])
def test_invalid_names(name: str) -> None:
    with pytest.raises(ValueError):
        validate_principal_name(name)


def test_an_unusable_code_says_how_to_mint_a_new_one() -> None:
    # The first admin has no admin to ask: the message names the command.
    error = _invalid_code()
    assert (error.status_code, error.error_id) == (400, "invalid_code")
    assert "python -m auth invite <name> --role <role>" in error.detail
