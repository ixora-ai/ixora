"""Password hashing: PBKDF2-HMAC-SHA256, 600,000 iterations (FIPS-approved).

A stored hash is ``pbkdf2_sha256$<iterations>$<salt b64>$<hash b64>``, with a
16-byte random salt. Hashing takes a noticeable fraction of a second by design;
callers run it off the event loop (the ``/auth`` routes are sync, so FastAPI
runs them in its threadpool).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 600_000
MIN_LENGTH = 12
MAX_LENGTH = 1024
_SALT_BYTES = 16


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _derive(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)


def check_strength(password: str) -> str | None:
    """Why ``password`` may not be set, or ``None`` when it may."""
    if len(password) < MIN_LENGTH:
        return f"Passwords are at least {MIN_LENGTH} characters"
    if len(password) > MAX_LENGTH:
        return f"Passwords are at most {MAX_LENGTH} characters"
    return None


def hash_password(password: str) -> str:
    """The stored form of ``password``."""
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _derive(password, salt, ITERATIONS)
    return f"{ALGORITHM}${ITERATIONS}${_b64(salt)}${_b64(digest)}"


# Checked when a name has no password, so a refusal takes as long whether or
# not the name exists. It never matches: ``verify_password`` refuses ``None``.
_DUMMY = f"{ALGORITHM}${ITERATIONS}${_b64(bytes(_SALT_BYTES))}${_b64(bytes(32))}"


def verify_password(password: str, stored: str | None) -> bool:
    """Whether ``password`` matches ``stored``; always ``False`` for ``None``
    or a malformed hash, after the same work as a real check."""
    try:
        algorithm, iterations, salt, digest = (stored or _DUMMY).split("$")
        expected = base64.b64decode(digest)
        actual = _derive(password, base64.b64decode(salt), int(iterations))
    except ValueError:
        return False
    return (
        stored is not None
        and algorithm == ALGORITHM
        and hmac.compare_digest(actual, expected)
    )
