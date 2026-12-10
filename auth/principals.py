"""Principals (people), their sign-in keys, and one-time codes.

A principal is a named person. Their role (``admin``, ``member``, or a custom
role) lives in agno's role store (:mod:`auth.roles`), not in this schema: every
read joins it, and every write runs here, after ixora's guards. They own
their sign-in keys, their stored IBM i connections and those connections'
secrets, and the service accounts they mint (agno's table, ``user_id`` = the
name). A principal's status is derived: ``disabled`` once ``disabled_at`` is
set, else ``invited`` until the first credential exists (``activated_at``),
else ``active``.

Credentials:

- **Sign-in key** ``ixp_…``: long-lived, exchanged at ``POST /auth/token`` for a
  15-minute access JWT (:mod:`auth.issuer`). Kinds: ``bootstrap`` (the laptop
  CLI's admin key, never expires), ``cli`` (90 days), ``browser`` (7 days). A
  key from a login link has a parent, the key the link was issued with: it
  expires no later than its parent, and stops working once its parent is
  revoked.
- **One-time code** ``ixc_…``: single use. ``invite`` (sets the first password,
  72 h by default), ``reset`` (sets a new password and revokes every sign-in
  key and service account, 24 h), ``login`` (a 60-second browser sign-in link,
  no password).
- **Password**: :mod:`auth.passwords`.

Keys and codes are ``prefix`` + 32 random bytes in base62 (43 characters) + a
CRC32 checksum of those characters in base62 (6 characters). The checksum lets a
mistyped credential be refused before any lookup. Only the SHA-256 is stored; a
256-bit random value needs no slow hash, and a lookup by hash is timing-safe.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine, Row

from app.errors import ApiError
from auth import service_accounts as sa
from auth.audit import BOOT, CONTAINER_EXEC, record
from auth.context import current_principal
from auth.passwords import check_strength, hash_password, verify_password
from auth.roles import (
    grouping,
    lock_roles,
    no_role,
    principal_role_slug,
    role_exists,
    role_name,
    role_not_found,
    role_slug,
    role_store,
)
from db.engine import get_engine
from db.tables import (
    LOCAL_PRINCIPAL_ID,
    agent_bindings,
    agent_sources,
    connections,
    one_time_codes,
    principals,
    sign_in_keys,
)

_parent = sign_in_keys.alias("parent")

if TYPE_CHECKING:
    from auth.removal import Removal

logger = logging.getLogger(__name__)

Status = Literal["active", "invited", "disabled"]
KeyKind = Literal["bootstrap", "cli", "browser", "control_plane"]
Client = Literal["cli", "browser"]
Purpose = Literal["invite", "reset", "login"]

SIGN_IN_PREFIX = "ixp_"
CODE_PREFIX = "ixc_"
BOOTSTRAP_ADMIN = "admin"
BOOTSTRAP_LABEL = "bootstrap"
KEY_LIFETIMES: dict[Client, timedelta] = {
    "cli": timedelta(days=90),
    "browser": timedelta(days=7),
}
LOGIN_LINK_LIFETIME = timedelta(seconds=60)
INVITE_HOURS = 72
RESET_HOURS = 24

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_BODY_LEN = 43  # 32 bytes: 62**43 > 2**256
_CHECKSUM_LEN = 6  # CRC32: 62**6 > 2**32
_DISPLAY_LEN = 12
_LAST_USED_INTERVAL = timedelta(minutes=5)


class _Unset:
    """A keyword argument not passed (``None`` means clear)."""


UNSET = _Unset()

# Longest stored email (RFC 5321's path limit).
_MAX_EMAIL = 254
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


@dataclass(frozen=True)
class Principal:
    """Who is calling: the person, their role's name, and the credential
    presented.

    ``is_admin`` comes from the request's scopes (they hold ``agent_os:admin``),
    not from ``role``. ``via`` names what acts for the person: ``sa:<name>`` or
    ``__scheduler__``; it is agno's ``user_id`` for the request when set.
    ``credential_id`` is the sign-in key id (the JWT's ``sid``) or the
    service-account id.
    """

    id: UUID
    name: str
    role: str
    is_admin: bool
    via: str | None = None
    credential_id: str | None = None


# The built-in principal of IXORA_AUTH=none. Its id is fixed and its name is
# reserved, so the caller middleware needs no lookup to act as it.
LOCAL_PRINCIPAL = Principal(LOCAL_PRINCIPAL_ID, "local", "admin", is_admin=True)

# The caller of an unowned schedule's run; no database row.
SCHEDULER_PRINCIPAL = Principal(
    UUID(int=0),
    INTERNAL_SCHEDULER_USER_ID,
    "member",
    is_admin=False,
    via=INTERNAL_SCHEDULER_USER_ID,
)


@dataclass(frozen=True)
class User:
    """A principal as the users list shows it; ``role`` is ``None`` when they
    hold none."""

    name: str
    role: str | None
    status: Status
    created_at: datetime
    activated_at: datetime | None
    last_sign_in_at: datetime | None
    service_accounts: int
    invited_by: str | None
    # The os.agno.com account (by email) this user signs in as, if any.
    email: str | None = None
    # An admin signs in through os.agno.com only when allowed.
    control_plane_allowed: bool = False
    # The last os.agno.com sign-in; None: not seen yet.
    control_plane_seen_at: datetime | None = None


@dataclass(frozen=True)
class IssuedCode:
    """A new one-time code; ``code`` is shown once and never stored. ``role``
    is ``None`` only on a reset code for a user who holds no role."""

    name: str
    role: str | None
    purpose: Purpose
    code: str
    expires_at: datetime


@dataclass(frozen=True)
class SignedIn:
    """A new sign-in key; ``key`` is shown once and never stored."""

    name: str
    role: str
    key: str
    key_id: UUID
    key_expires_at: datetime | None
    # (name, token_hash) of each service account a reset code revoked.
    revoked: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class KeyHolder:
    """Who a sign-in key belongs to, for an access JWT."""

    name: str
    role: str
    key_id: UUID


@dataclass(frozen=True)
class SignInKeyInfo:
    """A stored sign-in key's metadata — never the key or its hash."""

    id: UUID
    kind: KeyKind
    label: str
    prefix: str
    expires_at: datetime | None


@dataclass(frozen=True)
class Binding:
    agent_id: str
    slot: str
    connection: str


@dataclass(frozen=True)
class RoleChange:
    user: User
    # (name, token_hash) of each service account whose stored scopes changed
    # with the role: the caller evicts them from agno's verifier cache.
    resynced: list[tuple[str, str]]


@dataclass(frozen=True)
class Disabled:
    user: User
    revoked_sign_in_keys: int
    # (name, token_hash) of each service account revoked.
    revoked: list[tuple[str, str]]
    bindings: list[Binding]
    connections: list[str]
    schedule_owners: list[str]
    # (id, credential_version) of each of their connections, whose cached
    # targets and pools the caller retires.
    pools: list[tuple[UUID, int]] = field(default_factory=list)
    # The agents whose Toolbox sources hold one of their connections: the
    # caller stops their processes, which start again only for an enabled
    # owner.
    toolbox_agents: list[str] = field(default_factory=list)


def _base62(value: int, width: int) -> str:
    digits = []
    for _ in range(width):
        value, digit = divmod(value, 62)
        digits.append(_BASE62[digit])
    return "".join(reversed(digits))


def _checksum(body: str) -> str:
    return _base62(zlib.crc32(body.encode()), _CHECKSUM_LEN)


def generate_token(prefix: str = SIGN_IN_PREFIX) -> str:
    """A new credential: ``prefix`` + random body + checksum."""
    body = _base62(int.from_bytes(secrets.token_bytes(32)), _BODY_LEN)
    return f"{prefix}{body}{_checksum(body)}"


def is_well_formed(token: str, prefix: str = SIGN_IN_PREFIX) -> bool:
    """Whether ``token`` has ``prefix``, the right length, and a matching checksum."""
    body = token.removeprefix(prefix)
    return (
        token.startswith(prefix)
        and len(body) == _BODY_LEN + _CHECKSUM_LEN
        and body.isascii()
        and body.isalnum()
        and body[-_CHECKSUM_LEN:] == _checksum(body[:_BODY_LEN])
    )


def hash_token(token: str) -> str:
    """SHA-256 hex of a key or code: the only form in which it is stored."""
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


def _now() -> datetime:
    return datetime.now(UTC)


def _usable_key(now: datetime) -> ColumnElement[bool]:
    """A sign-in key that authenticates: not revoked, not expired, its
    principal enabled, and its parent (a login link's key) not revoked. The
    key expires no later than its parent."""
    return and_(
        sign_in_keys.c.revoked_at.is_(None),
        or_(sign_in_keys.c.expires_at.is_(None), sign_in_keys.c.expires_at > now),
        principals.c.disabled_at.is_(None),
        or_(
            sign_in_keys.c.parent_id.is_(None),
            exists().where(
                _parent.c.id == sign_in_keys.c.parent_id,
                _parent.c.revoked_at.is_(None),
            ),
        ),
    )


def _session(conn: Connection, name: str, sid: str) -> tuple[UUID, str | None] | None:
    """:meth:`PrincipalService.session`, read on ``conn``."""
    try:
        key_id = UUID(sid)
    except (TypeError, ValueError):
        return None
    row = conn.execute(
        _with_role(select(principals.c.id, _role()))
        .join(sign_in_keys, sign_in_keys.c.principal_id == principals.c.id)
        .where(
            principals.c.name == name,
            sign_in_keys.c.id == key_id,
            _usable_key(_now()),
        )
    ).one_or_none()
    return None if row is None else (row.id, role_name(row.role_slug))


def check_session(conn: Connection, principal: Principal) -> None:
    """Refuse a person whose sign-in changed after the caller middleware
    resolved them: their sign-in key (``credential_id``) must still be theirs
    and usable (``401 session_revoked``: disabled, removed or signed out
    since), and their role still ``principal.role`` (``401 session_stale``).
    Read on ``conn`` after the roles lock, which every disable, removal,
    code redemption and role change takes first, the answer holds against
    them until ``conn`` commits. A sign-out takes no lock: one that commits
    after this read does not stop the caller's write."""
    found = _session(conn, principal.name, str(principal.credential_id))
    if found is None or found[0] != principal.id:
        raise ApiError(
            401,
            "session_revoked",
            "Your sign-in was revoked or has expired. Sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if found[1] is None:
        raise no_role(principal.name)
    if found[1] != principal.role:
        raise ApiError(
            401,
            "session_stale",
            "Your role changed since this access token was issued. Exchange "
            "your sign-in key for a new one.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _owned_connections(tx: Connection, principal_id: UUID) -> Sequence[Row[Any]]:
    """The connections ``principal_id`` owns, by name."""
    return tx.execute(
        select(connections.c.id, connections.c.name, connections.c.credential_version)
        .where(connections.c.owner_id == principal_id)
        .order_by(connections.c.name)
    ).all()


def _status(row: Row[Any]) -> Status:
    """``row`` has ``disabled_at`` and ``activated_at``."""
    if row.disabled_at is not None:
        return "disabled"
    return "invited" if row.activated_at is None else "active"


def _not_found(name: str) -> ApiError:
    return ApiError(404, "user_not_found", f"No user {name!r}")


def _role() -> ColumnElement[str]:
    """A principal's role slug, as ``role_slug``; select it from
    :func:`_with_role`."""
    return principal_role_slug(principals).label("role_slug")


def _with_role(query: Select[Any]) -> Select[Any]:
    """``query`` with agno's grouping table outer-joined to ``principals``, so
    :func:`_role` reads each principal's role. A principal with two
    assignments (only a direct database edit makes one) yields two rows: a
    ``one_or_none()`` read then fails closed."""
    table = grouping()
    return query.outerjoin(table, table.c.subject == principals.c.name)


def _actor() -> str | None:
    """agno's ``user_id`` of the request's principal (the change trail's actor),
    or ``None`` outside a request."""
    principal = current_principal.get()
    return None if principal is None else principal.via or principal.name


def _invalid_code() -> ApiError:
    return ApiError(
        400,
        "invalid_code",
        "The code is invalid, used, or expired. Ask an admin for a new one. With "
        "access to the API container, run `python -m auth invite <name> --role "
        "<role>` there for a new code.",
    )


def _new_key(
    tx: Connection,
    principal_id: UUID,
    kind: KeyKind,
    label: str,
    *,
    lifetime: timedelta | None,
    parent_id: UUID | None = None,
    not_after: datetime | None = None,
) -> tuple[str, UUID, datetime | None]:
    """A new key; ``not_after`` caps its expiry (a login link's parent's)."""
    key = generate_token(SIGN_IN_PREFIX)
    key_id = uuid4()
    now = _now()
    expires_at = None if lifetime is None else now + lifetime
    if not_after is not None:
        expires_at = not_after if expires_at is None else min(expires_at, not_after)
    tx.execute(
        insert(sign_in_keys).values(
            id=key_id,
            principal_id=principal_id,
            kind=kind,
            label=label,
            prefix=key[:_DISPLAY_LEN],
            token_hash=hash_token(key),
            expires_at=expires_at,
            # Signing in is the key's first use: it comes with an access token.
            last_used_at=now,
            parent_id=parent_id,
        )
    )
    return key, key_id, expires_at


def normalize_email(email: str) -> str:
    """``email`` trimmed and lowercase; ``ValueError`` unless it looks like
    one address."""
    value = email.strip().lower()
    if len(value) > _MAX_EMAIL or not _EMAIL.fullmatch(value):
        raise ValueError(f"Invalid email {email[:_MAX_EMAIL]!r}")
    return value


def name_from_email(conn: Connection, email: str) -> str:
    """A free user name from ``email``'s local part: lowercase, other
    characters as ``-``, at most 64 characters, never ``local``; a taken name
    gets ``-2``, ``-3`` and so on."""
    local = re.sub(r"[^a-z0-9._-]+", "-", email.split("@", 1)[0].lower())
    base = local.lstrip("._-")[:60].rstrip("._-") or "user"
    if base == LOCAL_PRINCIPAL.name:
        base = "local-user"
    taken = set(
        conn.scalars(
            select(principals.c.name).where(
                or_(principals.c.name == base, principals.c.name.like(f"{base}-%"))
            )
        )
    )
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return validate_principal_name(name)


def _set_email(tx: Connection, principal_id: UUID, name: str, email: str) -> None:
    """Store ``email`` (normalized) for the principal; ``409 email_taken``
    when another user has it. Clears ``control_plane_seen_at``."""
    try:
        value = normalize_email(email)
    except ValueError as exc:
        raise ApiError(422, "invalid_email", str(exc)) from None
    owner = tx.scalar(
        select(principals.c.name).where(
            principals.c.email == value, principals.c.id != principal_id
        )
    )
    if owner is not None:
        raise ApiError(409, "email_taken", f"{owner} already has the email {value}.")
    tx.execute(
        update(principals)
        .where(principals.c.id == principal_id)
        .values(email=value, control_plane_seen_at=None)
    )
    record(tx, "user.email", target=name, detail={"email": value})


def _gate_control_plane_admin(tx: Connection, principal_id: UUID, role: str) -> None:
    """A user who becomes admin without ``control_plane_allowed`` loses their
    os.agno.com sign-in, and the login-link keys made from it: the exchange
    gates only new os.agno.com tokens."""
    if role != "admin":
        return
    allowed = tx.scalar(
        select(principals.c.control_plane_allowed).where(
            principals.c.id == principal_id
        )
    )
    if not allowed:
        revoke_control_plane_keys(tx, principal_id)


def revoke_control_plane_keys(tx: Connection, principal_id: UUID | None) -> int:
    """Revoke the principal's ``control_plane`` sign-in keys, or everyone's
    for ``None``; a login link's key made from one stops with it."""
    query = update(sign_in_keys).where(
        sign_in_keys.c.kind == "control_plane", sign_in_keys.c.revoked_at.is_(None)
    )
    if principal_id is not None:
        query = query.where(sign_in_keys.c.principal_id == principal_id)
    return len(
        tx.execute(
            query.values(revoked_at=func.now()).returning(sign_in_keys.c.id)
        ).all()
    )


def _new_code(
    tx: Connection,
    principal_id: UUID,
    purpose: Purpose,
    lifetime: timedelta,
    created_by: UUID | None,
    parent_key_id: UUID | None = None,
) -> tuple[str, datetime]:
    """Issue a code; an invite or reset code voids the principal's other unused
    invite and reset codes. ``parent_key_id``: a login code's parent key."""
    if purpose != "login":
        tx.execute(
            update(one_time_codes)
            .where(
                one_time_codes.c.principal_id == principal_id,
                one_time_codes.c.used_at.is_(None),
                one_time_codes.c.purpose.in_(("invite", "reset")),
            )
            .values(used_at=func.now())
        )
    code = generate_token(CODE_PREFIX)
    expires_at = _now() + lifetime
    tx.execute(
        insert(one_time_codes).values(
            id=uuid4(),
            principal_id=principal_id,
            purpose=purpose,
            code_hash=hash_token(code),
            created_by=created_by,
            expires_at=expires_at,
            parent_key_id=parent_key_id,
        )
    )
    return code, expires_at


def _other_active_admins(tx: Connection, principal_id: UUID) -> int:
    """Active admins other than ``principal_id`` (and ``local``). The caller
    holds :data:`auth.roles.ROLES_LOCK_KEY`, so two concurrent demotions or
    disables cannot both pass; the principal rows are locked too."""
    rows = tx.execute(
        _with_role(select(principals.c.id))
        .where(
            grouping().c.role == role_slug("admin"),
            principals.c.disabled_at.is_(None),
            principals.c.activated_at.is_not(None),
            principals.c.id != principal_id,
            principals.c.id != LOCAL_PRINCIPAL_ID,
        )
        .with_for_update(of=principals)
    ).all()
    return len(rows)


def _enable(tx: Connection, name: str) -> None:
    """Enable ``name`` when disabled, clearing their password too: no
    credential comes back (a disable revoked the rest), so an old password
    works again only once a code sets it."""
    tx.execute(
        update(principals)
        .where(principals.c.name == name, principals.c.disabled_at.is_not(None))
        .values(disabled_at=None, password_hash=None)
    )


def _refuse_last_admin(tx: Connection, row: Row[Any], name: str) -> None:
    """``row`` comes from :meth:`PrincipalService._row`."""
    if (
        role_name(row.role_slug) == "admin"
        and _status(row) == "active"
        and _other_active_admins(tx, row.id) == 0
    ):
        raise ApiError(
            409,
            "last_admin",
            f"{name} is the last active admin. Promote another user first.",
        )


class PrincipalService:
    """Principals, sign-in keys and one-time codes in the ``ixora`` schema."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine or get_engine()

    # ------------------------------------------------------------------
    # Per request (the caller middleware)
    # ------------------------------------------------------------------

    def get(self, name: str) -> Principal | None:
        """The active (not disabled) principal ``name``, when they hold a role."""
        with self._engine.connect() as conn:
            row = conn.execute(
                _with_role(select(principals.c.id, _role())).where(
                    principals.c.name == name, principals.c.disabled_at.is_(None)
                )
            ).one_or_none()
        role = None if row is None else role_name(row.role_slug)
        if row is None or role is None:
            return None
        return Principal(row.id, name, role, is_admin=role == "admin")

    def session(self, name: str, sid: str) -> tuple[UUID, str | None] | None:
        """The id and current role of ``name`` (``None`` when they hold none)
        when sign-in key ``sid`` is theirs and still usable (the JWT's
        session); ``None`` otherwise."""
        with self._engine.connect() as conn:
            return _session(conn, name, sid)

    def service_account_owner(self, name: str) -> sa.Owner | None:
        """Service account ``name`` (unrevoked) and its owner."""
        with self._engine.connect() as conn:
            return sa.owner(conn, name)

    def owner_since(self, owner: str) -> int | None:
        """When schedule owner ``owner`` (a person's name, or ``sa:<account>``)
        was created, in whole epoch seconds; ``None`` when there is none."""
        with self._engine.connect() as conn:
            if owner.startswith(sa.SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
                return sa.created_at(
                    conn, owner.removeprefix(sa.SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
                )
            created = conn.execute(
                select(principals.c.created_at).where(principals.c.name == owner)
            ).scalar_one_or_none()
        return None if created is None else int(created.timestamp())

    def record_event(self, action: str, *, credential_id: str) -> None:
        """An auth audit row, by the request's principal, for a change agno's
        own routes made (:mod:`auth.audit`)."""
        with self._engine.begin() as tx:
            record(tx, action, credential_id=credential_id)

    def sign_in_key(self, key_id: UUID) -> SignInKeyInfo | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    sign_in_keys.c.id,
                    sign_in_keys.c.kind,
                    sign_in_keys.c.label,
                    sign_in_keys.c.prefix,
                    sign_in_keys.c.expires_at,
                ).where(sign_in_keys.c.id == key_id)
            ).one_or_none()
        return None if row is None else SignInKeyInfo(*row)

    # ------------------------------------------------------------------
    # Signing in and out
    # ------------------------------------------------------------------

    def login(
        self, name: str, password: str, *, client: Client, label: str
    ) -> SignedIn:
        """A new sign-in key for ``name`` after checking the password.

        A wrong password, an unknown or disabled user, and a user with no
        password yet are one refusal (``invalid_credentials``), and take the
        same time; so is a disable, reset or removal that commits during the
        check. A user who holds no role gets ``403 no_role`` after the
        password check, and no key.
        """
        with self._engine.connect() as conn:
            row = conn.execute(
                _with_role(
                    select(
                        principals.c.id,
                        _role(),
                        principals.c.password_hash,
                        principals.c.disabled_at,
                    )
                ).where(principals.c.name == name)
            ).one_or_none()
        stored = None if row is None or row.disabled_at else row.password_hash
        if not verify_password(password, stored) or row is None:
            raise self._sign_in_failed(name)
        role = role_name(row.role_slug)
        if role is None:
            raise no_role(name)
        with self._engine.begin() as tx:
            # Locked until the key is stored, the row must still be enabled and
            # hold the password just checked: a disable, reset or removal that
            # committed during the check refuses the sign-in, and one still
            # running waits, then revokes the key.
            unchanged = tx.execute(
                select(principals.c.id)
                .where(
                    principals.c.id == row.id,
                    principals.c.disabled_at.is_(None),
                    principals.c.password_hash == stored,
                )
                .with_for_update(read=True)
            ).first()
            if unchanged is not None:
                key, key_id, expires_at = _new_key(
                    tx, row.id, client, label, lifetime=KEY_LIFETIMES[client]
                )
                record(
                    tx,
                    "sign_in",
                    actor=name,
                    target=name,
                    credential_id=key_id,
                    detail={"client": client},
                )
        if unchanged is None:
            raise self._sign_in_failed(name)
        logger.info("Signed in %s (%s key %s)", name, client, key[:_DISPLAY_LEN])
        return SignedIn(name, role, key, key_id, expires_at)

    def _sign_in_failed(self, name: str) -> ApiError:
        """The refusal of a password sign-in, recorded."""
        with self._engine.begin() as tx:
            record(tx, "sign_in.failed", target=name)
        return ApiError(401, "invalid_credentials", "Invalid user name or password")

    def redeem(
        self, code: str, password: str | None, *, client: Client, label: str
    ) -> SignedIn:
        """A new sign-in key for the owner of a one-time code, which is used up.

        An invite or reset code needs ``password``, which becomes the user's
        password (a reset also revokes their sign-in keys and service
        accounts); without one the refusal (``password_required``) leaves the
        code unused. A login code needs no password, and its key is the child
        of the key the link was issued with, which must still be usable. For a
        user who holds no role the refusal (``no_role``) leaves the code unused
        too.
        """
        if not is_well_formed(code, CODE_PREFIX):
            raise _invalid_code()
        now = _now()
        with self._engine.connect() as conn:
            row = conn.execute(
                _with_role(
                    select(
                        one_time_codes.c.id,
                        one_time_codes.c.purpose,
                        one_time_codes.c.used_at,
                        one_time_codes.c.expires_at,
                        one_time_codes.c.parent_key_id,
                        principals.c.id.label("principal_id"),
                        principals.c.name,
                        _role(),
                        principals.c.disabled_at,
                    ).join(principals, principals.c.id == one_time_codes.c.principal_id)
                ).where(one_time_codes.c.code_hash == hash_token(code))
            ).one_or_none()
        if (
            row is None
            or row.used_at is not None
            or row.expires_at <= now
            or row.disabled_at is not None
        ):
            raise _invalid_code()
        role = role_name(row.role_slug)
        if role is None:
            raise no_role(row.name)
        password_hash = None
        if row.purpose != "login":
            if password is None:
                raise ApiError(
                    400,
                    "password_required",
                    f"Choose a password for {row.name} to finish signing in",
                    name=row.name,
                    role=role,
                    purpose=row.purpose,
                )
            if weak := check_strength(password):
                raise ApiError(400, "weak_password", weak)
            password_hash = hash_password(password)

        with self._engine.begin() as tx:
            # First, as a disable, removal or mint takes it: a reset's
            # revocation and a mint (which re-checks the sign-in under it)
            # cannot interleave, and the row locks below follow it.
            lock_roles(tx)
            used = tx.execute(
                update(one_time_codes)
                .where(
                    one_time_codes.c.id == row.id,
                    one_time_codes.c.used_at.is_(None),
                    one_time_codes.c.expires_at > now,
                )
                .values(used_at=now)
                .returning(one_time_codes.c.id)
            ).first()
            if used is None:  # redeemed or voided concurrently
                raise _invalid_code()
            parent_expires_at = None
            if row.purpose == "login":
                parent = tx.execute(
                    select(sign_in_keys.c.expires_at)
                    .join(principals, principals.c.id == sign_in_keys.c.principal_id)
                    .where(
                        sign_in_keys.c.id == row.parent_key_id,
                        sign_in_keys.c.principal_id == row.principal_id,
                        _usable_key(now),
                    )
                ).one_or_none()
                if parent is None:  # signed out since the link was issued
                    raise _invalid_code()
                parent_expires_at = parent.expires_at
            if password_hash is not None:
                tx.execute(
                    update(principals)
                    .where(principals.c.id == row.principal_id)
                    .values(
                        password_hash=password_hash,
                        activated_at=func.coalesce(principals.c.activated_at, now),
                    )
                )
            revoked: list[tuple[str, str]] = []
            if row.purpose == "reset":
                tx.execute(
                    update(sign_in_keys)
                    .where(
                        sign_in_keys.c.principal_id == row.principal_id,
                        sign_in_keys.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                revoked = sa.revoke_owned(tx, row.name)
            key, key_id, expires_at = _new_key(
                tx,
                row.principal_id,
                client,
                label,
                lifetime=KEY_LIFETIMES[client],
                parent_id=row.parent_key_id,
                not_after=parent_expires_at,
            )
            record(
                tx,
                f"{row.purpose}.redeem",
                actor=row.name,
                target=row.name,
                credential_id=key_id,
                detail={
                    "client": client,
                    "revoked_service_accounts": [n for n, _ in revoked],
                },
            )
        logger.info("Redeemed a %s code for %s", row.purpose, row.name)
        return SignedIn(row.name, role, key, key_id, expires_at, revoked)

    def exchange(self, key: str) -> KeyHolder | None:
        """Who sign-in key ``key`` belongs to, or ``None`` when it is malformed,
        unknown, revoked, expired, or its user is disabled. A user who holds no
        role gets ``403 no_role``.

        Records ``last_used_at`` at most once per five minutes per key.
        """
        if not is_well_formed(key, SIGN_IN_PREFIX):
            return None
        now = _now()
        with self._engine.begin() as tx:
            row = tx.execute(
                _with_role(
                    select(
                        sign_in_keys.c.id,
                        sign_in_keys.c.last_used_at,
                        principals.c.name,
                        _role(),
                    ).join(principals, principals.c.id == sign_in_keys.c.principal_id)
                ).where(sign_in_keys.c.token_hash == hash_token(key), _usable_key(now))
            ).one_or_none()
            if row is None:
                known = tx.execute(
                    select(sign_in_keys.c.id, principals.c.name)
                    .join(principals, principals.c.id == sign_in_keys.c.principal_id)
                    .where(sign_in_keys.c.token_hash == hash_token(key))
                ).one_or_none()
                if known is not None:  # revoked, expired, or its user disabled
                    record(
                        tx, "token.refused", target=known.name, credential_id=known.id
                    )
                return None
            role = role_name(row.role_slug)
            if role is None:
                raise no_role(row.name)
            if (
                row.last_used_at is None
                or now - row.last_used_at >= _LAST_USED_INTERVAL
            ):
                tx.execute(
                    update(sign_in_keys)
                    .where(sign_in_keys.c.id == row.id)
                    .values(last_used_at=now)
                )
        return KeyHolder(row.name, role, row.id)

    def logout(self, key: str) -> None:
        """Revoke sign-in key ``key``; nothing happens for an unknown key."""
        if not is_well_formed(key, SIGN_IN_PREFIX):
            return
        with self._engine.begin() as tx:
            tx.execute(
                update(sign_in_keys)
                .where(sign_in_keys.c.token_hash == hash_token(key))
                .values(revoked_at=func.coalesce(sign_in_keys.c.revoked_at, func.now()))
            )

    def login_link(self, principal: Principal) -> IssuedCode:
        """A 60-second login code for ``principal`` (``ixora ui``), a person
        signed in with a sign-in key (``credential_id``). The code's parent is
        that key, or the key that key came from, so a chain of links is one
        level deep."""
        with self._engine.begin() as tx:
            key_id = UUID(str(principal.credential_id))
            parent = tx.execute(
                select(sign_in_keys.c.parent_id).where(sign_in_keys.c.id == key_id)
            ).scalar_one_or_none()
            root = parent or key_id
            code, expires_at = _new_code(
                tx,
                principal.id,
                "login",
                LOGIN_LINK_LIFETIME,
                principal.id,
                parent_key_id=root,
            )
            record(tx, "login.issue", target=principal.name, credential_id=root)
        return IssuedCode(principal.name, principal.role, "login", code, expires_at)

    # ------------------------------------------------------------------
    # os.agno.com (auth/control_plane.py)
    # ------------------------------------------------------------------

    def control_plane_sign_in(self, email: str, *, join: bool) -> KeyHolder:
        """Who the os.agno.com account ``email`` signs in as: the user with
        that email, on their ``control_plane`` sign-in key (made on first use,
        and again after an email change or disable revoked it).

        No user has the email: with ``join``, a new user named after it
        (:func:`name_from_email`) holding the default role; else
        ``403 not_invited``. A disabled user is ``401 account_disabled``; an
        admin not allowed (``control_plane_allowed``) ``403
        control_plane_admin``; one who holds no role ``403 no_role``. Writes
        ``control_plane_seen_at`` and the key's ``last_used_at`` at most once
        per five minutes. Parallel first sign-ins make one key: the principal
        row is locked before a key is made."""
        email = normalize_email(email)
        now = _now()
        if join:
            with self._engine.begin() as tx:
                known = tx.scalar(
                    select(principals.c.id).where(principals.c.email == email)
                )
                if known is None:
                    self._join(tx, email)
        with self._engine.begin() as tx:
            person = tx.execute(
                _with_role(
                    select(
                        principals.c.id,
                        principals.c.name,
                        principals.c.disabled_at,
                        principals.c.control_plane_allowed,
                        principals.c.control_plane_seen_at,
                        _role(),
                    )
                ).where(principals.c.email == email)
            ).one_or_none()
            if person is None:
                raise ApiError(
                    403,
                    "not_invited",
                    f"{email} has no Ixora user on this instance. Ask an Ixora "
                    f"admin to run `ixora users invite {email}`, or `ixora users "
                    f"edit <name> --email {email}` for an existing user.",
                )
            if person.disabled_at is not None:
                raise ApiError(
                    401,
                    "account_disabled",
                    f"The Ixora user {person.name!r} for {email} is disabled.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            role = role_name(person.role_slug)
            if role is None:
                raise no_role(person.name)
            if role == "admin" and not person.control_plane_allowed:
                raise ApiError(
                    403,
                    "control_plane_admin",
                    f"{person.name!r} is an admin, and admins sign in through "
                    "os.agno.com only when allowed: `ixora users edit "
                    f"{person.name} --allow-control-plane`.",
                )
            if (
                person.control_plane_seen_at is None
                or now - person.control_plane_seen_at >= _LAST_USED_INTERVAL
            ):
                tx.execute(
                    update(principals)
                    .where(principals.c.id == person.id)
                    .values(control_plane_seen_at=now)
                )
            live_key = select(sign_in_keys.c.id, sign_in_keys.c.last_used_at).where(
                sign_in_keys.c.principal_id == person.id,
                sign_in_keys.c.kind == "control_plane",
                sign_in_keys.c.revoked_at.is_(None),
            )
            key = tx.execute(live_key).first()
            if key is None:
                # Parallel first requests (a page load) must make one key.
                tx.execute(
                    select(principals.c.id)
                    .where(principals.c.id == person.id)
                    .with_for_update()
                )
                key = tx.execute(live_key).first()
            if key is None:
                _, key_id, _ = _new_key(
                    tx, person.id, "control_plane", "os.agno.com", lifetime=None
                )
                tx.execute(
                    update(principals)
                    .where(principals.c.id == person.id)
                    .values(activated_at=func.coalesce(principals.c.activated_at, now))
                )
                record(
                    tx,
                    "control_plane.sign_in",
                    target=person.name,
                    credential_id=key_id,
                    detail={"email": email},
                )
            else:
                key_id = key.id
                if (
                    key.last_used_at is None
                    or now - key.last_used_at >= _LAST_USED_INTERVAL
                ):
                    tx.execute(
                        update(sign_in_keys)
                        .where(sign_in_keys.c.id == key_id)
                        .values(last_used_at=now)
                    )
        return KeyHolder(person.name, role, key_id)

    @staticmethod
    def _join(tx: Connection, email: str) -> None:
        """Make a user for ``email`` holding the default role (``join``
        mode). A name already taken gets a number; a parallel join of the same
        email keeps the first."""
        lock_roles(tx)
        store = role_store()
        role = role_name(store.default_role())
        if role is None:
            raise ApiError(
                403,
                "not_invited",
                f"{email} has no Ixora user, and this instance has no default "
                "role to give one. Ask an Ixora admin to invite you.",
            )
        name = name_from_email(tx, email)
        principal_id = tx.execute(
            insert(principals)
            .values(id=uuid4(), name=name, email=email)
            .on_conflict_do_nothing()
            .returning(principals.c.id)
        ).scalar_one_or_none()
        if principal_id is None:
            return  # a parallel request made them
        sa.revoke_owned(tx, name)
        record(
            tx,
            "control_plane.join",
            target=name,
            actor=name,
            detail={"email": email, "role": role},
        )
        store.set_role(name, role_slug(role), actor=name)
        logger.info("os.agno.com account %s joined as %s (%s)", email, name, role)

    def email_of(self, name: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.scalar(
                select(principals.c.email).where(principals.c.name == name)
            )

    def edit(
        self,
        name: str,
        *,
        email: str | None | _Unset = UNSET,
        control_plane_allowed: bool | None = None,
    ) -> User:
        """Set or clear (``None``) ``name``'s email, and whether an admin may
        sign in through os.agno.com. A changed or cleared email, and taking the
        allowance away, revoke their ``control_plane`` sign-in key (and so the
        keys made from it): the old account stops at its next request."""
        with self._engine.begin() as tx:
            lock_roles(tx)
            row = self._row(tx, name)
            current = tx.execute(
                select(principals.c.email, principals.c.control_plane_allowed).where(
                    principals.c.id == row.id
                )
            ).one()
            revoke = False
            if not isinstance(email, _Unset):
                try:
                    new = None if email is None else normalize_email(email)
                except ValueError as exc:
                    raise ApiError(422, "invalid_email", str(exc)) from None
                if new != current.email:
                    if new is None:
                        tx.execute(
                            update(principals)
                            .where(principals.c.id == row.id)
                            .values(email=None, control_plane_seen_at=None)
                        )
                        record(tx, "user.email", target=name, detail={"email": None})
                    else:
                        _set_email(tx, row.id, name, new)
                    revoke = current.email is not None
            if control_plane_allowed is not None and (
                control_plane_allowed != current.control_plane_allowed
            ):
                tx.execute(
                    update(principals)
                    .where(principals.c.id == row.id)
                    .values(control_plane_allowed=control_plane_allowed)
                )
                record(
                    tx,
                    "user.control_plane_allowed",
                    target=name,
                    detail={"allowed": control_plane_allowed},
                )
                revoke = revoke or not control_plane_allowed
            if revoke:
                revoke_control_plane_keys(tx, row.id)
            return self._user(tx, name)

    # ------------------------------------------------------------------
    # Users (admins)
    # ------------------------------------------------------------------

    def _users(self, conn: Connection, name: str | None = None) -> list[User]:
        inviter = principals.alias("inviter")
        last_sign_in = (
            select(func.max(sign_in_keys.c.last_used_at))
            .where(sign_in_keys.c.principal_id == principals.c.id)
            .scalar_subquery()
        )
        query = (
            _with_role(
                select(
                    principals.c.name,
                    _role(),
                    principals.c.created_at,
                    principals.c.activated_at,
                    principals.c.disabled_at,
                    last_sign_in.label("last_sign_in_at"),
                    inviter.c.name.label("invited_by"),
                    principals.c.email,
                    principals.c.control_plane_allowed,
                    principals.c.control_plane_seen_at,
                )
            )
            .outerjoin(inviter, inviter.c.id == principals.c.created_by)
            .where(principals.c.id != LOCAL_PRINCIPAL.id)
            .order_by(principals.c.created_at, principals.c.name)
        )
        if name is not None:
            query = query.where(principals.c.name == name)
        counts = sa.active_counts(conn)
        return [
            User(
                name=row.name,
                role=role_name(row.role_slug),
                status=_status(row),
                created_at=row.created_at,
                activated_at=row.activated_at,
                last_sign_in_at=row.last_sign_in_at,
                service_accounts=counts.get(row.name, 0),
                invited_by=row.invited_by,
                email=row.email,
                control_plane_allowed=row.control_plane_allowed,
                control_plane_seen_at=row.control_plane_seen_at,
            )
            for row in conn.execute(query)
        ]

    def list_users(self) -> list[User]:
        with self._engine.connect() as conn:
            return self._users(conn)

    def _user(self, conn: Connection, name: str) -> User:
        [user] = self._users(conn, name)
        return user

    @staticmethod
    def _row(tx: Connection, name: str) -> Row[Any]:
        """``name``'s id, role slug (``role_slug``), activated_at and
        disabled_at, the principal row locked; 404 when there is no such user.

        Only the principal row is locked: Postgres refuses ``FOR UPDATE`` on
        the nullable side of an outer join, and a lock on the grouping row
        would block the transaction's own role write (agno's, on another
        connection)."""
        row = tx.execute(
            _with_role(
                select(
                    principals.c.id,
                    _role(),
                    principals.c.activated_at,
                    principals.c.disabled_at,
                )
            )
            .where(principals.c.name == name, principals.c.id != LOCAL_PRINCIPAL.id)
            .with_for_update(of=principals)
        ).one_or_none()
        if row is None:
            raise _not_found(name)
        return row

    def invite(
        self,
        name: str | None,
        role: str | None,
        *,
        hours: int,
        created_by: UUID | None,
        actor: str | None = None,
        email: str | None = None,
    ) -> IssuedCode:
        """Create the invited user ``name`` (default: made from ``email``
        with :func:`name_from_email`) holding ``role`` (default: the store's
        default role), and their invite code. ``email`` (normalized
        with :func:`normalize_email`) is the os.agno.com account they sign in
        as; ``409 email_taken`` when another user has it. ``actor`` (default:
        the request's) is the change trail's."""
        if name is not None:
            validate_principal_name(name)
        store = role_store()
        with self._engine.begin() as tx:
            lock_roles(tx)
            if name is None:
                if email is None:
                    raise ValueError("invite needs a name or an email")
                name = name_from_email(tx, normalize_email(email))
            if role is None:
                role = role_name(store.default_role())
                if role is None:
                    raise ApiError(
                        400, "role_required", "No default role is set. Pass a role."
                    )
            if not role_exists(role):
                raise role_not_found(role)
            principal_id = tx.execute(
                insert(principals)
                .values(id=uuid4(), name=name, created_by=created_by)
                .on_conflict_do_nothing(index_elements=[principals.c.name])
                .returning(principals.c.id)
            ).scalar_one_or_none()
            if principal_id is None:
                raise ApiError(
                    409,
                    "user_exists",
                    f"User {name!r} exists. Issue a new code with `ixora users reset "
                    f"{name}`, or re-enable a disabled user with `ixora users enable "
                    f"{name}`.",
                )
            # Accounts are owned by name: any left under it are not theirs.
            sa.revoke_owned(tx, name)
            code, expires_at = _new_code(
                tx, principal_id, "invite", timedelta(hours=hours), created_by
            )
            if email is not None:
                _set_email(tx, principal_id, name, email)
            record(tx, "invite.issue", target=name, detail={"role": role})
            store.set_role(name, role_slug(role), actor=actor or _actor())
        logger.info("Invited %s (%s)", name, role)
        return IssuedCode(name, role, "invite", code, expires_at)

    def set_role(self, name: str, role: str, *, actor: str | None = None) -> RoleChange:
        """Give ``name`` the existing role ``role`` and resync their service
        accounts to it, also when the role is unchanged (a retry heals a sync
        that failed). Refuses to demote the last active admin. ``actor``
        (default: the request's) is the change trail's."""
        with self._engine.begin() as tx:
            lock_roles(tx)
            row = self._row(tx, name)
            if not role_exists(role):
                raise role_not_found(role)
            if role != "admin":
                _refuse_last_admin(tx, row, name)
            _gate_control_plane_admin(tx, row.id, role)
            resynced = sa.resync(tx, owner=name, pending_owner_role=role)
            record(
                tx,
                "role.change",
                target=name,
                detail={
                    "role": role,
                    "resynced_service_accounts": [n for n, _ in resynced],
                },
            )
            user = replace(self._user(tx, name), role=role)
            role_store().set_role(name, role_slug(role), actor=actor or _actor())
        logger.info("Set %s's role to %s", name, role)
        return RoleChange(user, resynced)

    def disable(self, name: str) -> Disabled:
        """Disable ``name``: void their codes and revoke their sign-in keys and
        service accounts. What they own stays (connections, secrets); bindings
        on their connections refuse at the next tool call. Idempotent."""
        with self._engine.begin() as tx:
            lock_roles(tx)
            row = self._row(tx, name)
            principal_id: UUID = row.id
            _refuse_last_admin(tx, row, name)
            tx.execute(
                update(principals)
                .where(principals.c.id == principal_id)
                .values(disabled_at=func.coalesce(principals.c.disabled_at, func.now()))
            )
            tx.execute(
                update(one_time_codes)
                .where(
                    one_time_codes.c.principal_id == principal_id,
                    one_time_codes.c.used_at.is_(None),
                )
                .values(used_at=func.now())
            )
            keys = tx.execute(
                update(sign_in_keys)
                .where(
                    sign_in_keys.c.principal_id == principal_id,
                    sign_in_keys.c.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
                .returning(sign_in_keys.c.id)
            ).all()
            revoked = sa.revoke_owned(tx, name)
            owned = _owned_connections(tx, principal_id)
            bindings = [
                Binding(*b)
                for b in tx.execute(
                    select(
                        agent_bindings.c.agent_id,
                        agent_bindings.c.slot,
                        connections.c.name,
                    )
                    .join(
                        connections, connections.c.id == agent_bindings.c.connection_id
                    )
                    .where(connections.c.owner_id == principal_id)
                    .order_by(agent_bindings.c.agent_id, agent_bindings.c.slot)
                )
            ]
            result = Disabled(
                user=self._user(tx, name),
                revoked_sign_in_keys=len(keys),
                revoked=revoked,
                bindings=bindings,
                connections=[c.name for c in owned],
                schedule_owners=sa.schedule_owners(tx, name),
                pools=[(c.id, c.credential_version) for c in owned],
                toolbox_agents=sorted(
                    set(
                        tx.execute(
                            select(agent_sources.c.agent_id)
                            .join(
                                connections,
                                connections.c.id == agent_sources.c.connection_id,
                            )
                            .where(
                                connections.c.owner_id == principal_id,
                                connections.c.scope == "personal",
                                agent_sources.c.type != "ibmi",
                            )
                        ).scalars()
                    )
                ),
            )
            record(
                tx,
                "user.disable",
                target=name,
                detail={
                    "revoked_sign_in_keys": len(keys),
                    "revoked_service_accounts": [n for n, _ in revoked],
                },
            )
        logger.info(
            "Disabled %s: %d sign-in key(s), %d service account(s) revoked",
            name,
            len(keys),
            len(revoked),
        )
        return result

    def enable(self, name: str) -> User:
        """Clear ``disabled_at`` and the password; no credential comes back."""
        with self._engine.begin() as tx:
            self._row(tx, name)
            _enable(tx, name)
            record(tx, "user.enable", target=name)
            return self._user(tx, name)

    def reset(
        self, name: str, *, hours: int | None, created_by: UUID | None
    ) -> IssuedCode:
        """A new code for ``name``: an invite code while they were never
        activated (72 h by default), else a reset code (24 h)."""
        with self._engine.begin() as tx:
            lock_roles(tx)  # before the row locks, as a redemption takes them
            row = self._row(tx, name)
            if _status(row) == "disabled":
                raise ApiError(
                    409,
                    "user_disabled",
                    f"{name} is disabled. Enable them first: `ixora users enable {name}`.",
                )
            purpose: Purpose = "invite" if _status(row) == "invited" else "reset"
            default = INVITE_HOURS if purpose == "invite" else RESET_HOURS
            code, expires_at = _new_code(
                tx,
                row.id,
                purpose,
                timedelta(hours=hours or default),
                created_by,
            )
            record(tx, f"{purpose}.issue", target=name)
        return IssuedCode(name, role_name(row.role_slug), purpose, code, expires_at)

    def remove(self, name: str, actor: Principal, *, dry_run: bool) -> Removal:
        """Remove ``name`` and everything stored for them (:mod:`auth.removal`);
        ``dry_run`` reports the same and changes nothing."""
        from auth.removal import remove_user

        removal = remove_user(self._engine, name, actor, dry_run=dry_run)
        if not dry_run:
            logger.info("Removed %s: %s", name, removal.rows)
        return removal

    # ------------------------------------------------------------------
    # Boot and operator recovery
    # ------------------------------------------------------------------

    def recover(self, name: str, role: str, *, hours: int) -> IssuedCode:
        """``python -m auth invite``: create ``name`` (invited) or, when it
        exists, set its role (resyncing their service accounts), enable it
        (:func:`_enable`), and issue a fresh code. ``role`` must exist
        (``ValueError`` otherwise). This runs in another process than the
        API: agno's verifier there picks up re-scoped accounts within 30
        seconds."""
        validate_principal_name(name)
        store = role_store()
        with self._engine.begin() as tx:
            lock_roles(tx)
            if not role_exists(role):
                roles = [r for slug in store.list_roles() if (r := role_name(slug))]
                raise ValueError(f"no role {role!r}. Roles: {', '.join(roles)}")
            created = tx.execute(
                insert(principals)
                .values(id=uuid4(), name=name)
                .on_conflict_do_nothing(index_elements=[principals.c.name])
                .returning(principals.c.id)
            ).scalar_one_or_none()
            if created is not None:  # accounts left under the name: not theirs
                sa.revoke_owned(tx, name)
            _enable(tx, name)
            row = tx.execute(
                select(principals.c.id, principals.c.activated_at).where(
                    principals.c.name == name
                )
            ).one()
            purpose: Purpose = "invite" if row.activated_at is None else "reset"
            code, expires_at = _new_code(
                tx, row.id, purpose, timedelta(hours=hours), None
            )
            record(
                tx,
                f"{purpose}.issue",
                actor=CONTAINER_EXEC,
                target=name,
                detail={"role": role},
            )
            _gate_control_plane_admin(tx, row.id, role)
            sa.resync(tx, owner=name, pending_owner_role=role)
            store.set_role(name, role_slug(role), actor=CONTAINER_EXEC)
        logger.info("Issued an operator %s code for %s (%s)", purpose, name, role)
        return IssuedCode(name, role, purpose, code, expires_at)

    def admin_can_sign_in(self) -> bool:
        """Whether an enabled admin has a password or a usable sign-in key, or
        an unused invite or reset code."""
        now = _now()
        key = select(sign_in_keys.c.id).where(
            sign_in_keys.c.principal_id == principals.c.id,
            sign_in_keys.c.revoked_at.is_(None),
            or_(sign_in_keys.c.expires_at.is_(None), sign_in_keys.c.expires_at > now),
        )
        code = select(one_time_codes.c.id).where(
            one_time_codes.c.principal_id == principals.c.id,
            one_time_codes.c.used_at.is_(None),
            one_time_codes.c.expires_at > now,
            one_time_codes.c.purpose.in_(("invite", "reset")),
        )
        with self._engine.connect() as conn:
            row = conn.execute(
                _with_role(select(principals.c.id))
                .where(
                    grouping().c.role == role_slug("admin"),
                    principals.c.disabled_at.is_(None),
                    principals.c.id != LOCAL_PRINCIPAL.id,
                    or_(
                        principals.c.password_hash.is_not(None),
                        key.exists(),
                        code.exists(),
                    ),
                )
                .limit(1)
            ).first()
        return row is not None

    def ensure_local_principal(self) -> Principal:
        """Create, or enable, the ``local`` admin that IXORA_AUTH=none runs every
        request as. It holds no role in the store: its role reads as admin."""
        with self._engine.begin() as tx:
            tx.execute(
                insert(principals)
                .values(id=LOCAL_PRINCIPAL.id, name=LOCAL_PRINCIPAL.name)
                .on_conflict_do_update(
                    index_elements=[principals.c.id], set_={"disabled_at": None}
                )
            )
        return LOCAL_PRINCIPAL

    def disable_local_principal(self) -> None:
        """Token mode: disable ``local``, if it exists, so what it owns (its
        schedules) stops running as it."""
        with self._engine.begin() as tx:
            changed = tx.execute(
                update(principals)
                .where(
                    principals.c.id == LOCAL_PRINCIPAL.id,
                    principals.c.disabled_at.is_(None),
                )
                .values(disabled_at=func.now())
            ).rowcount
            if changed:
                record(tx, "user.disable", actor=BOOT, target=LOCAL_PRINCIPAL.name)
        if changed:
            logger.info("Disabled the local principal of IXORA_AUTH=none")

    def revoke_bootstrap_keys(self) -> None:
        """``IXORA_ADMIN_TOKEN_SHA256`` is unset: revoke every bootstrap key, so
        one never outlives the variable that registered it."""
        with self._engine.begin() as tx:
            revoked = (
                tx.execute(
                    update(sign_in_keys)
                    .where(
                        sign_in_keys.c.kind == "bootstrap",
                        sign_in_keys.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                    .returning(sign_in_keys.c.id)
                )
                .scalars()
                .all()
            )
            for key_id in revoked:
                record(
                    tx,
                    "bootstrap.revoke",
                    actor=BOOT,
                    target=BOOTSTRAP_ADMIN,
                    credential_id=key_id,
                )
        if revoked:
            logger.warning(
                "Revoked %d bootstrap key(s): IXORA_ADMIN_TOKEN_SHA256 is unset",
                len(revoked),
            )

    def ensure_bootstrap_admin(self, key_sha256: str) -> None:
        """Register a sign-in key by its SHA-256 for principal ``admin``, unless a
        key with that hash already exists (a revoked one stays revoked), and
        revoke the admin's other bootstrap keys.

        The key was generated outside the container (by the operator); only its
        hash is known, so its display prefix is just ``ixp_``. It never expires.
        Only the configured hash is the bootstrap key: one an earlier install
        registered would otherwise stay valid for good.

        A hash that names a key someone signed in for changes nothing: that key is not a bootstrap key, and the bootstrap key stays.

        A newly created ``admin`` gets the admin role; an existing ``admin``
        must hold it already.
        """
        created = False
        with self._engine.begin() as tx:
            lock_roles(tx)
            registered = tx.execute(
                select(sign_in_keys.c.kind).where(
                    sign_in_keys.c.token_hash == key_sha256
                )
            ).first()
            if registered is not None and registered.kind != "bootstrap":
                logger.warning(
                    "IXORA_ADMIN_TOKEN_SHA256 names a %s sign-in key, not a "
                    "bootstrap key; the bootstrap key is unchanged",
                    registered.kind,
                )
                return
            if not registered:
                created = (
                    tx.execute(
                        insert(principals)
                        .values(id=uuid4(), name=BOOTSTRAP_ADMIN)
                        .on_conflict_do_nothing(index_elements=[principals.c.name])
                        .returning(principals.c.id)
                    ).scalar_one_or_none()
                    is not None
                )
                if created:  # accounts left under the name: not theirs
                    sa.revoke_owned(tx, BOOTSTRAP_ADMIN)
                admin = tx.execute(
                    _with_role(
                        select(principals.c.id, _role(), principals.c.disabled_at)
                    ).where(principals.c.name == BOOTSTRAP_ADMIN)
                ).one()
                if not created and (
                    role_name(admin.role_slug) != "admin"
                    or admin.disabled_at is not None
                ):
                    raise ValueError(
                        f"User {BOOTSTRAP_ADMIN!r} is not an enabled admin; the "
                        "bootstrap sign-in key cannot be registered for it"
                    )
                key_id = tx.execute(
                    insert(sign_in_keys)
                    .values(
                        id=uuid4(),
                        principal_id=admin.id,
                        kind="bootstrap",
                        label=BOOTSTRAP_LABEL,
                        prefix=SIGN_IN_PREFIX,
                        token_hash=key_sha256,
                    )
                    .on_conflict_do_nothing(index_elements=[sign_in_keys.c.token_hash])
                    .returning(sign_in_keys.c.id)
                ).scalar_one_or_none()
                if key_id is not None:
                    record(
                        tx,
                        "bootstrap.register",
                        actor=BOOT,
                        target=BOOTSTRAP_ADMIN,
                        credential_id=key_id,
                    )
            tx.execute(
                update(principals)
                .where(
                    principals.c.name == BOOTSTRAP_ADMIN,
                    principals.c.activated_at.is_(None),
                )
                .values(activated_at=func.now())
            )
            admin_id = (
                select(principals.c.id)
                .where(principals.c.name == BOOTSTRAP_ADMIN)
                .scalar_subquery()
            )
            revoked = (
                tx.execute(
                    update(sign_in_keys)
                    .where(
                        sign_in_keys.c.principal_id == admin_id,
                        sign_in_keys.c.kind == "bootstrap",
                        sign_in_keys.c.token_hash != key_sha256,
                        sign_in_keys.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                    .returning(sign_in_keys.c.id)
                )
                .scalars()
                .all()
            )
            for revoked_id in revoked:
                record(
                    tx,
                    "bootstrap.revoke",
                    actor=BOOT,
                    target=BOOTSTRAP_ADMIN,
                    credential_id=revoked_id,
                )
            if created:
                role_store().set_role(BOOTSTRAP_ADMIN, role_slug("admin"), actor=BOOT)
        if not registered:
            logger.info("Registered the bootstrap sign-in key for %s", BOOTSTRAP_ADMIN)
        if revoked:
            logger.warning(
                "Revoked %d earlier bootstrap key(s) of %s: IXORA_ADMIN_TOKEN_SHA256 "
                "names a different key",
                len(revoked),
                BOOTSTRAP_ADMIN,
            )


def get_principal_service() -> PrincipalService:
    """A principal service on the shared engine (also a FastAPI dependency)."""
    return PrincipalService()
