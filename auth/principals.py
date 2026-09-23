"""Principals and their ``ixp_`` access tokens.

A principal is a named user with a role, ``admin`` or ``member``. It owns its
access tokens, stored IBM i connections, and their secrets, so revoking a token
never touches what the principal owns.

A token is ``ixp_`` + 32 random bytes in base62 (43 characters) + a CRC32
checksum of those characters in base62 (6 characters). The checksum lets a
malformed or mistyped token be refused before any lookup. Only the token's
SHA-256 is stored, with its first 12 characters kept for display. A 256-bit
random token needs no slow hash, and a lookup by hash is timing-safe.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast, get_args
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from db.engine import get_engine
from db.tables import access_tokens, principals

logger = logging.getLogger(__name__)

Role = Literal["admin", "member"]

TOKEN_PREFIX = "ixp_"
DEFAULT_EXPIRY_DAYS = 90
BOOTSTRAP_ADMIN = "admin"
BOOTSTRAP_LABEL = "bootstrap"

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_BODY_LEN = 43  # 32 bytes: 62**43 > 2**256
_CHECKSUM_LEN = 6  # CRC32: 62**6 > 2**32
_TOKEN = re.compile(rf"{TOKEN_PREFIX}[0-9A-Za-z]{{{_BODY_LEN + _CHECKSUM_LEN}}}")
_DISPLAY_LEN = 12
_LAST_USED_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class Principal:
    """Who is calling: a named user with a role, and the token it presented."""

    id: UUID
    name: str
    role: Role
    token_id: UUID | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


# The built-in principal of IXORA_AUTH=none. Its id is fixed and its name is
# reserved, so the middleware needs no lookup to act as it.
LOCAL_PRINCIPAL = Principal(id=UUID(int=1), name="local", role="admin")


@dataclass(frozen=True)
class IssuedToken:
    """A newly minted token; ``token`` is shown once and never stored."""

    token: str
    id: UUID
    user: str
    role: Role
    prefix: str
    expires_at: datetime | None


@dataclass(frozen=True)
class TokenInfo:
    """A stored token's metadata — never the token or its hash."""

    id: UUID
    user: str
    role: Role
    label: str
    prefix: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


def _base62(value: int, width: int) -> str:
    digits = []
    for _ in range(width):
        value, digit = divmod(value, 62)
        digits.append(_BASE62[digit])
    return "".join(reversed(digits))


def _checksum(body: str) -> str:
    return _base62(zlib.crc32(body.encode()), _CHECKSUM_LEN)


def generate_token() -> str:
    """A new ``ixp_`` access token."""
    body = _base62(int.from_bytes(secrets.token_bytes(32)), _BODY_LEN)
    return f"{TOKEN_PREFIX}{body}{_checksum(body)}"


def is_well_formed(token: str) -> bool:
    """Whether ``token`` has the ``ixp_`` shape and a matching checksum."""
    if not _TOKEN.fullmatch(token):
        return False
    body = token[len(TOKEN_PREFIX) : -_CHECKSUM_LEN]
    return token[-_CHECKSUM_LEN:] == _checksum(body)


def hash_token(token: str) -> str:
    """SHA-256 hex of a token: the only form in which it is stored."""
    return hashlib.sha256(token.encode()).hexdigest()


def validate_principal_name(name: str) -> str:
    """Return ``name`` if it may name a new principal; ``ValueError`` otherwise."""
    if not _NAME.fullmatch(name):
        raise ValueError(
            f"Invalid user name {name!r}: 1-64 characters of a-z, 0-9, '.', '_' "
            "and '-', starting with a letter or digit"
        )
    if name == LOCAL_PRINCIPAL.name:
        raise ValueError(
            f"{name!r} is reserved for the built-in principal of IXORA_AUTH=none"
        )
    return name


def _usable(now: datetime) -> ColumnElement[bool]:
    """A token that authenticates: not revoked, not expired, principal enabled."""
    return and_(
        access_tokens.c.revoked_at.is_(None),
        or_(access_tokens.c.expires_at.is_(None), access_tokens.c.expires_at > now),
        principals.c.disabled_at.is_(None),
    )


def _ensure_principal(tx: Connection, name: str, role: Role | None) -> Principal:
    """The principal ``name``, created with ``role`` (default member) if missing.

    Raises ``ValueError`` when it exists with a different role than the one
    asked for, or is disabled.
    """
    tx.execute(
        insert(principals)
        .values(id=uuid4(), name=name, role=role or "member")
        .on_conflict_do_nothing(index_elements=[principals.c.name])
    )
    row = tx.execute(
        select(principals.c.id, principals.c.role, principals.c.disabled_at).where(
            principals.c.name == name
        )
    ).one()
    if role is not None and row.role != role:
        raise ValueError(f"User {name!r} exists with role {row.role}, not {role}")
    if row.disabled_at is not None:
        raise ValueError(f"User {name!r} is disabled")
    return Principal(row.id, name, row.role)


class PrincipalService:
    """Principals and access tokens in ``ixora.principals`` / ``ixora.access_tokens``."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine or get_engine()

    def issue_token(
        self,
        name: str,
        *,
        role: str | None = None,
        label: str = "cli",
        expires_in_days: int | None = DEFAULT_EXPIRY_DAYS,
        created_by: Principal | None = None,
    ) -> IssuedToken:
        """Mint a token for principal ``name``, creating the principal if missing.

        ``role`` defaults to member for a new principal and to the current role
        for an existing one; a role that differs from an existing principal's
        raises ``ValueError``. ``expires_in_days=None`` never expires.
        """
        validate_principal_name(name)
        if role is not None and role not in get_args(Role):
            raise ValueError(f"Invalid role {role!r}: admin or member")
        token = generate_token()
        expires_at = (
            None
            if expires_in_days is None
            else datetime.now(UTC) + timedelta(days=expires_in_days)
        )
        token_id = uuid4()
        with self._engine.begin() as tx:
            principal = _ensure_principal(tx, name, cast("Role | None", role))
            tx.execute(
                insert(access_tokens).values(
                    id=token_id,
                    principal_id=principal.id,
                    label=label,
                    prefix=token[:_DISPLAY_LEN],
                    token_hash=hash_token(token),
                    created_by=None if created_by is None else created_by.id,
                    expires_at=expires_at,
                )
            )
        logger.info("Issued token %s for %s", token[:_DISPLAY_LEN], name)
        return IssuedToken(
            token=token,
            id=token_id,
            user=name,
            role=principal.role,
            prefix=token[:_DISPLAY_LEN],
            expires_at=expires_at,
        )

    def authenticate(self, token: str) -> Principal | None:
        """The principal a token belongs to, or ``None`` when it is malformed,
        unknown, revoked, expired, or its principal is disabled.

        Records ``last_used_at`` at most once per five minutes per token.
        """
        if not is_well_formed(token):
            return None
        now = datetime.now(UTC)
        with self._engine.begin() as tx:
            row = tx.execute(
                select(
                    access_tokens.c.id,
                    access_tokens.c.last_used_at,
                    principals.c.id.label("principal_id"),
                    principals.c.name,
                    principals.c.role,
                )
                .join(principals, principals.c.id == access_tokens.c.principal_id)
                .where(access_tokens.c.token_hash == hash_token(token), _usable(now))
            ).one_or_none()
            if row is None:
                return None
            if (
                row.last_used_at is None
                or now - row.last_used_at >= _LAST_USED_INTERVAL
            ):
                tx.execute(
                    update(access_tokens)
                    .where(access_tokens.c.id == row.id)
                    .values(last_used_at=now)
                )
        return Principal(row.principal_id, row.name, row.role, token_id=row.id)

    def has_active_admin_token(self) -> bool:
        """Whether any admin holds a token that authenticates."""
        with self._engine.connect() as conn:
            row = conn.execute(
                select(access_tokens.c.id)
                .join(principals, principals.c.id == access_tokens.c.principal_id)
                .where(principals.c.role == "admin", _usable(datetime.now(UTC)))
                .limit(1)
            ).first()
        return row is not None

    def list_tokens(self, *, principal_name: str | None = None) -> list[TokenInfo]:
        """Every token, or one principal's, oldest first — revoked ones included."""
        query = (
            select(
                access_tokens.c.id,
                principals.c.name,
                principals.c.role,
                access_tokens.c.label,
                access_tokens.c.prefix,
                access_tokens.c.created_at,
                access_tokens.c.expires_at,
                access_tokens.c.last_used_at,
                access_tokens.c.revoked_at,
            )
            .join(principals, principals.c.id == access_tokens.c.principal_id)
            .order_by(access_tokens.c.created_at, access_tokens.c.id)
        )
        if principal_name is not None:
            query = query.where(principals.c.name == principal_name)
        with self._engine.connect() as conn:
            return [TokenInfo(*row) for row in conn.execute(query)]

    def revoke_token(self, token_id: UUID) -> bool:
        """Revoke a token (a revoked one keeps its first ``revoked_at``);
        ``False`` when there is no such token."""
        with self._engine.begin() as tx:
            row = tx.execute(
                update(access_tokens)
                .where(access_tokens.c.id == token_id)
                .values(
                    revoked_at=func.coalesce(access_tokens.c.revoked_at, func.now())
                )
                .returning(access_tokens.c.id)
            ).first()
        return row is not None

    def get(self, name: str) -> Principal | None:
        """The active (not disabled) principal ``name``."""
        with self._engine.connect() as conn:
            row = conn.execute(
                select(principals.c.id, principals.c.role).where(
                    principals.c.name == name, principals.c.disabled_at.is_(None)
                )
            ).one_or_none()
        return None if row is None else Principal(row.id, name, row.role)

    def ensure_local_principal(self) -> Principal:
        """Create the ``local`` admin that IXORA_AUTH=none runs every request as."""
        with self._engine.begin() as tx:
            tx.execute(
                insert(principals)
                .values(
                    id=LOCAL_PRINCIPAL.id,
                    name=LOCAL_PRINCIPAL.name,
                    role=LOCAL_PRINCIPAL.role,
                )
                .on_conflict_do_nothing()
            )
        return LOCAL_PRINCIPAL

    def ensure_bootstrap_admin(self, token_sha256: str) -> None:
        """Register a token by its SHA-256 for principal ``admin``, unless a
        token with that hash already exists (a revoked one stays revoked), and
        revoke the admin's other active bootstrap tokens.

        The token was generated outside the container; only its hash is known,
        so its display prefix is just ``ixp_``. It never expires. Only the
        configured hash is the bootstrap token: one an earlier install
        registered would otherwise stay valid for good.
        """
        with self._engine.begin() as tx:
            registered = tx.execute(
                select(access_tokens.c.id).where(
                    access_tokens.c.token_hash == token_sha256
                )
            ).first()
            if not registered:
                admin = _ensure_principal(tx, BOOTSTRAP_ADMIN, "admin")
                tx.execute(
                    insert(access_tokens)
                    .values(
                        id=uuid4(),
                        principal_id=admin.id,
                        label=BOOTSTRAP_LABEL,
                        prefix=TOKEN_PREFIX,
                        token_hash=token_sha256,
                    )
                    .on_conflict_do_nothing(index_elements=[access_tokens.c.token_hash])
                )
            admin_id = (
                select(principals.c.id)
                .where(principals.c.name == BOOTSTRAP_ADMIN)
                .scalar_subquery()
            )
            revoked = tx.execute(
                update(access_tokens)
                .where(
                    access_tokens.c.principal_id == admin_id,
                    access_tokens.c.label == BOOTSTRAP_LABEL,
                    access_tokens.c.token_hash != token_sha256,
                    access_tokens.c.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
                .returning(access_tokens.c.id)
            ).all()
        if not registered:
            logger.info("Registered the bootstrap admin token for %s", BOOTSTRAP_ADMIN)
        if revoked:
            logger.warning(
                "Revoked %d earlier bootstrap token(s) of %s: IXORA_ADMIN_TOKEN_SHA256 "
                "names a different token",
                len(revoked),
                BOOTSTRAP_ADMIN,
            )


def get_principal_service() -> PrincipalService:
    """A principal service on the shared engine (also a FastAPI dependency)."""
    return PrincipalService()
