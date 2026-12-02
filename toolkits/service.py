"""Toolkits: external MCP servers stored on the instance, like ``claude mcp add``.

A toolkit is a URL, a transport, tool filters, and the names of the HTTP
headers sent to the server. It lives in one scope:

- ``personal``: its owner's (the principal who added it; a service account
  adds for its person). Only the owner and admins see it, URL included.
- ``instance``: added by an admin (``owner_id`` records who, returned as
  ``added_by``); everyone sees and may use it.
- ``builtin``: ``web``, the Parallel web search provider
  (:mod:`agents.utils.web_context`), and ``slack``, agno's ``SlackTools`` on
  the instance's ``SLACK_TOKEN`` (it exists only while that is set). Their
  names are reserved.

A name is unique within its scope: once among instance toolkits, once per
person among personal ones. A bare name resolves for a person to their
personal toolkit, then the instance one, then the built-in one. Nobody sees a
header value.

Header values are vault secrets of kind ``toolkit.header``, owned by the
toolkit row's ``owner_id``, named ``<toolkit id>/<header name, lower case>``,
and bound to the toolkit id, the header name, and the URL. They are revealed
with those fields rebuilt from the toolkit row, so a row moved to another URL
outside ixora fails to decrypt instead of sending the credential there.

Rules:

- Anyone adds a personal toolkit (with ``IXORA_MEMBER_TOOLKITS`` off, only
  admins); only its owner updates it, the owner or an admin removes it. Admins
  add, update and remove instance toolkits.
- An agent may use its applier's personal toolkits, instance toolkits, and
  the built-in ones. Every run sends the toolkit's stored header values,
  whoever calls: a personal toolkit lends its owner's credential to the agents
  they apply, and ``slack`` posts as the instance's Slack bot.
- A disabled owner's personal toolkit does not run: its values are never
  revealed, agents leave it out, and ``test`` refuses, as a binding on a
  disabled owner's connection refuses. An instance toolkit does not depend on
  who added it.
- The URL passes :func:`toolkits.ssrf.check_url`, with private addresses
  allowed for an instance toolkit and for an enabled admin's personal one.
"""

from __future__ import annotations

import asyncio
import builtins
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cache
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import (
    ColumnElement,
    Row,
    Select,
    delete,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from auth.principals import Principal
from auth.roles import grouping, principal_role_slug, role_name
from config import settings
from db.engine import get_engine, violates_constraint
from db.tables import principals, toolkits
from toolkits.ssrf import check_url
from vault import SecretNotFound, SecretRef, Vault, get_vault

if TYPE_CHECKING:
    from toolkits.runtime import IxoraMCPTools

HEADER_KIND = "toolkit.header"
PERSONAL = "personal"
INSTANCE = "instance"
BUILTIN = "builtin"
# Most specific first: the order a bare name resolves in.
SCOPES: tuple[str, ...] = (PERSONAL, INSTANCE, BUILTIN)
WEB = "web"
WEB_ID = "builtin:web"
WEB_URL = "https://search.parallel.ai/mcp"
SLACK = "slack"
SLACK_ID = "builtin:slack"
SLACK_URL = "https://slack.com/api"
# What ``dependencies.toolkits`` and ``used_by`` call each built-in toolkit.
BUILTIN_IDS: dict[str, str] = {WEB: WEB_ID, SLACK: SLACK_ID}
TRANSPORTS: tuple[str, ...] = ("streamable-http", "sse")
DEFAULT_TIMEOUT = 30
# Every header value is masked in every log line (vault.redact), so what one
# person can store is bounded.
MAX_HEADERS = 20
MAX_HEADER_VALUE = 8192
MAX_PERSONAL_TOOLKITS = 50

_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_PREFIX = re.compile(r"[A-Za-z0-9_-]{1,32}")
# RFC 7230 token.
_HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
# Not allowed in a header value (RFC 7230 allows a tab).
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
# Set by the HTTP or MCP client itself.
_CLIENT_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "connection",
        "transfer-encoding",
        "mcp-session-id",
        "mcp-protocol-version",
    }
)


class ToolkitsError(Exception):
    """Base of the toolkit errors below."""


class InvalidToolkit(ToolkitsError, ValueError):
    """A name, transport, filter, prefix, timeout, or header is not acceptable (422)."""


class ToolkitNotFound(ToolkitsError):
    """No toolkit has that name (404)."""


class OwnerNeedsPersonal(ToolkitsError, ValueError):
    """``owner`` names a person's personal toolkit; it goes with no scope or
    ``personal`` (422 ``invalid_request``)."""

    def __init__(self) -> None:
        super().__init__("owner applies to scope=personal only")


class ToolkitNameTaken(ToolkitsError):
    """The scope already has a toolkit of that name (409, ``owner``)."""

    def __init__(self, name: str, scope: str, owner: str | None) -> None:
        self.owner = owner
        super().__init__(
            f"Toolkit '{name}' ({scope_label(scope, owner)}) already exists; "
            "choose another name."
        )


class ToolkitNameReserved(ToolkitsError):
    """The name is a built-in toolkit's (409)."""


class ToolkitBuiltin(ToolkitsError):
    """A built-in toolkit cannot be changed or removed (409)."""


class ToolkitNotConfigured(ToolkitsError):
    """A built-in toolkit whose credential the instance does not have (409)."""

    def __init__(self) -> None:
        super().__init__(
            f"Toolkit '{SLACK}' is not configured on this instance: an admin "
            "stores SLACK_TOKEN with `ixora secrets set SLACK_TOKEN`, then "
            "restarts the instance."
        )


class NotToolkitOwner(ToolkitsError, PermissionError):
    """Only a personal toolkit's owner may do that (403)."""


class AdminRequired(ToolkitsError, PermissionError):
    """An instance toolkit's writes, another person's toolkits, and every
    person's list need an admin (403)."""


class MemberToolkitsDisabled(ToolkitsError, PermissionError):
    """``IXORA_MEMBER_TOOLKITS`` is off and the caller is not an admin (403)."""


class HeadersRequired(ToolkitsError):
    """A new URL needs every header value sent again (400)."""


class ToolkitInUse(ToolkitsError):
    """Current agent configs use the toolkit (409, ``agents``)."""

    def __init__(self, agent_ids: Sequence[str]) -> None:
        self.agent_ids = list(agent_ids)
        super().__init__(f"used by the current config of: {', '.join(self.agent_ids)}")


class ToolkitUnreachable(ToolkitsError):
    """The server could not be reached or did not list its tools (400, as a
    connection's unreachable daemon is ``signon_failed``: a 5xx makes clients
    retry, and each retry reveals the header values again)."""


class ToolkitOwnerDisabled(ToolkitsError):
    """The toolkit's owner is disabled: nothing reveals its header values or
    connects to it until the owner is enabled again (409)."""

    def __init__(self, name: str, owner: str | None) -> None:
        self.owner = owner
        super().__init__(
            f"Toolkit '{name}' belongs to {owner}, who is disabled; it does not "
            f"run until {owner} is enabled again."
        )


@dataclass(frozen=True)
class Toolkit:
    """A toolkit as its readers see it: never a header value."""

    id: UUID | None
    name: str
    scope: str
    # The person whose personal toolkit it is; ``None`` in the other scopes.
    owner: str | None
    # Who added an instance toolkit; ``None`` in the other scopes.
    added_by: str | None
    builtin: bool
    url: str
    host: str
    # ``None`` for ``slack``, which is not an MCP server.
    transport: str | None
    include_tools: list[str] | None
    exclude_tools: list[str]
    confirm: list[str]
    tool_name_prefix: str | None
    timeout_seconds: int | None
    header_names: list[str]
    created_at: datetime | None
    updated_at: datetime | None

    @property
    def label(self) -> str:
        """``'github' (personal: alice)``, ``'github' (instance)``, ``'web' (builtin)``."""
        return f"'{self.name}' ({scope_label(self.scope, self.owner)})"


WEB_TOOLKIT = Toolkit(
    id=None,
    name=WEB,
    scope=BUILTIN,
    owner=None,
    added_by=None,
    builtin=True,
    url=WEB_URL,
    host=urlsplit(WEB_URL).hostname or "",
    transport="streamable-http",
    include_tools=None,
    exclude_tools=[],
    confirm=[],
    tool_name_prefix=None,
    timeout_seconds=None,
    header_names=[],
    created_at=None,
    updated_at=None,
)
SLACK_TOOLKIT = replace(
    WEB_TOOLKIT,
    name=SLACK,
    url=SLACK_URL,
    host=urlsplit(SLACK_URL).hostname or "",
    transport=None,
)


@dataclass(frozen=True)
class StoredToolkit:
    """A stored toolkit with what a check or a run needs about its owner (for
    an instance toolkit, who added it)."""

    toolkit: Toolkit
    owner_id: UUID
    # Whether the owner is currently an enabled admin.
    owner_is_admin: bool
    owner_disabled: bool

    @property
    def allow_private(self) -> bool:
        """Private addresses: an instance toolkit, or an enabled admin's own."""
        return self.toolkit.scope == INSTANCE or self.owner_is_admin

    @property
    def suspended(self) -> bool:
        """A disabled owner's personal toolkit does not run."""
        return self.toolkit.scope == PERSONAL and self.owner_disabled


@dataclass(frozen=True)
class TestedTool:
    __test__ = False  # not a pytest class

    name: str
    agent_name: str
    description: str
    confirm: bool


@dataclass(frozen=True)
class TestResult:
    __test__ = False  # not a pytest class

    name: str
    host: str
    tools: list[TestedTool]
    # Names in include_tools, exclude_tools, or confirm the server does not offer.
    missing: list[str]


def scope_label(scope: str, owner: str | None) -> str:
    """``personal: alice``, ``instance``, ``builtin``."""
    return f"{scope}: {owner}" if scope == PERSONAL else scope


def slack_configured() -> bool:
    """Whether the instance has ``SLACK_TOKEN``: ``slack`` exists only then."""
    return bool(settings.tools.slack_token)


def _builtin_toolkit(name: str) -> Toolkit:
    """``web``, or ``slack`` while it is configured."""
    if name == WEB:
        return WEB_TOOLKIT
    if not slack_configured():
        raise ToolkitNotConfigured()
    return SLACK_TOOLKIT


def usable(toolkit: Toolkit, person: str | None) -> bool:
    """Whether ``person``'s agents may use the toolkit: it is built in, an
    instance toolkit, or their own personal one."""
    return toolkit.scope != PERSONAL or (person is not None and toolkit.owner == person)


# ---------------------------------------------------------------------------
# Input rules
# ---------------------------------------------------------------------------


def validate_name(name: str) -> str:
    if name in BUILTIN_IDS:
        raise ToolkitNameReserved(f"'{name}' is a built-in toolkit's name")
    if not _NAME.fullmatch(name):
        raise InvalidToolkit(
            f"name: {name!r} is not a toolkit name (a lower-case letter, then up "
            "to 31 lower-case letters, digits, or _)"
        )
    return name


def _transport(value: str) -> str:
    if value not in TRANSPORTS:
        raise InvalidToolkit(f"transport must be one of {', '.join(TRANSPORTS)}")
    return value


def _timeout(value: int) -> int:
    if not 1 <= value <= 300:
        raise InvalidToolkit("timeout_seconds must be between 1 and 300")
    return value


def _prefix(value: str | None) -> str | None:
    """``""`` (or ``None`` on update) means no prefix."""
    if not value:
        return None
    if not _PREFIX.fullmatch(value):
        raise InvalidToolkit(
            f"tool_name_prefix: {value!r} must be up to 32 letters, digits, _ or -"
        )
    return value


def _tool_names(field: str, names: Sequence[str] | None) -> list[str] | None:
    if names is None:
        return None
    out: list[str] = []
    for name in names:
        if not name.strip():
            raise InvalidToolkit(f"{field}: a tool name is empty")
        if name not in out:
            out.append(name)
    return out


def _header_values(
    headers: Mapping[str, SecretStr] | None,
) -> dict[str, tuple[str, SecretStr]]:
    """``{lower name: (name as given, value)}``."""
    if len(headers or {}) > MAX_HEADERS:
        raise InvalidToolkit(f"headers: at most {MAX_HEADERS} per toolkit")
    out: dict[str, tuple[str, SecretStr]] = {}
    for given, value in (headers or {}).items():
        lower = given.lower()
        if not _HEADER.fullmatch(given):
            raise InvalidToolkit(f"headers: {given!r} is not a header name")
        if lower in _CLIENT_HEADERS:
            raise InvalidToolkit(f"headers: {given} is set by the MCP client")
        if lower in out:
            raise InvalidToolkit(f"headers: {given} is given twice")
        if not value.get_secret_value():
            raise InvalidToolkit(f"headers: {given} has no value")
        if len(value.get_secret_value()) > MAX_HEADER_VALUE:
            raise InvalidToolkit(
                f"headers: {given} is longer than {MAX_HEADER_VALUE} characters"
            )
        if _CONTROL.search(value.get_secret_value()):
            raise InvalidToolkit(f"headers: {given} has a control character")
        out[lower] = (given, value)
    return out


def _bound(toolkit_id: UUID, lower: str, url: str) -> dict[str, str]:
    """What a header value is sealed to: its toolkit, its name, where it goes."""
    return {"toolkit": str(toolkit_id), "header": lower, "url": url}


def _secret_name(toolkit_id: UUID, lower: str) -> str:
    return f"{toolkit_id}/{lower}"


@cache
def _rows() -> Select[Any]:
    """Toolkits with their owner's name, role slug (agno's role store; ``local``
    reads as admin) and disabled time."""
    return (
        select(
            toolkits,
            principals.c.name.label("owner"),
            principal_role_slug(principals).label("owner_role"),
            principals.c.disabled_at.label("owner_disabled_at"),
        )
        .join(principals, toolkits.c.owner_id == principals.c.id)
        .outerjoin(grouping(), grouping().c.subject == principals.c.name)
    )


def _to_stored(row: Row[Any]) -> StoredToolkit:
    personal = row.scope == PERSONAL
    toolkit = Toolkit(
        id=row.id,
        name=row.name,
        scope=row.scope,
        owner=row.owner if personal else None,
        added_by=None if personal else row.owner,
        builtin=False,
        url=row.url,
        host=urlsplit(row.url).hostname or "",
        transport=row.transport,
        include_tools=None if row.include_tools is None else list(row.include_tools),
        exclude_tools=list(row.exclude_tools),
        confirm=list(row.confirm),
        tool_name_prefix=row.tool_name_prefix,
        timeout_seconds=row.timeout_seconds,
        header_names=list(row.header_names),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
    return StoredToolkit(
        toolkit,
        row.owner_id,
        role_name(row.owner_role) == "admin" and row.owner_disabled_at is None,
        row.owner_disabled_at is not None,
    )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ToolkitsService:
    def __init__(
        self, engine: Engine | None = None, vault: Vault | None = None
    ) -> None:
        self._engine = engine
        self._vault = vault

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def _secrets(self) -> Vault:
        return self._vault or get_vault()

    def _one(self, where: ColumnElement[bool]) -> StoredToolkit | None:
        with self._db().connect() as db:
            row = db.execute(_rows().where(where)).one_or_none()
        return None if row is None else _to_stored(row)

    @staticmethod
    def _addressing(principal: Principal, owner: str | None, everyone: bool) -> None:
        """``owner`` (another person's toolkits) and ``everyone`` need an admin."""
        if (owner is not None or everyone) and not principal.is_admin:
            raise AdminRequired(
                "Only an admin may address another person's toolkits (owner, all)."
            )

    def _find(
        self,
        principal: Principal | None,
        name: str,
        scope: str | None = None,
        owner: str | None = None,
    ) -> StoredToolkit | None:
        """The stored toolkit ``name`` resolves to for ``principal``: their
        personal one, else the instance one — or only ``scope``'s, or
        ``owner``'s personal one (the caller checked ``owner`` is allowed)."""
        where = toolkits.c.name == name
        if owner is not None:
            if scope not in (None, PERSONAL):
                raise OwnerNeedsPersonal()
            where &= (toolkits.c.scope == PERSONAL) & (principals.c.name == owner)
        else:
            visible = toolkits.c.scope == INSTANCE
            if principal is not None:
                visible |= (toolkits.c.scope == PERSONAL) & (
                    toolkits.c.owner_id == principal.id
                )
            where &= visible
            if scope is not None:
                where &= toolkits.c.scope == scope
        with self._db().connect() as db:
            rows = [_to_stored(row) for row in db.execute(_rows().where(where))]
        rows.sort(key=lambda stored: SCOPES.index(stored.toolkit.scope))
        return rows[0] if rows else None

    @staticmethod
    def _is_builtin(name: str, scope: str | None, owner: str | None) -> bool:
        return name in BUILTIN_IDS and owner is None and scope in (None, BUILTIN)

    def _not_found(
        self,
        principal: Principal | None,
        name: str,
        scope: str | None,
        owner: str | None,
    ) -> ToolkitNotFound:
        if scope is None and owner is None:
            return ToolkitNotFound(f"Toolkit '{name}' not found")
        person = owner or (None if principal is None else principal.name)
        return ToolkitNotFound(
            f"Toolkit '{name}' ({scope_label(scope or PERSONAL, person)}) not found"
        )

    def _writable(
        self,
        principal: Principal,
        name: str,
        scope: str | None,
        owner: str | None,
        verb: str,
    ) -> StoredToolkit:
        """The stored toolkit ``principal`` may ``verb`` ("change" or
        "remove"): an instance one as an admin; a personal one as its owner,
        or to remove it, as an admin."""
        self._addressing(principal, owner, False)
        if self._is_builtin(name, scope, owner):
            raise ToolkitBuiltin(
                f"'{name}' is built in; it cannot be changed or removed"
            )
        stored = None if scope == BUILTIN else self._find(principal, name, scope, owner)
        if stored is None:
            raise self._not_found(principal, name, scope, owner)
        label = stored.toolkit.label
        if stored.toolkit.scope == INSTANCE:
            if not principal.is_admin:
                raise AdminRequired(f"Toolkit {label} — only an admin can {verb} it.")
        elif stored.owner_id != principal.id and not (
            verb == "remove" and principal.is_admin
        ):
            who = "its owner or an admin" if verb == "remove" else "its owner"
            raise NotToolkitOwner(f"Toolkit {label} — only {who} can {verb} it.")
        return stored

    @staticmethod
    def _personal_count(tx: Any, principal: Principal) -> int:
        """Their personal toolkits, with their principal row locked, so
        concurrent adds cannot pass the bound."""
        tx.execute(
            select(principals.c.id)
            .where(principals.c.id == principal.id)
            .with_for_update()
        )
        return tx.execute(
            select(func.count())
            .select_from(toolkits)
            .where(
                (toolkits.c.scope == PERSONAL) & (toolkits.c.owner_id == principal.id)
            )
        ).scalar_one()

    def _header_secrets(self, stored: StoredToolkit) -> dict[str, SecretRef]:
        """The toolkit's header secrets by lower-case header name."""
        prefix = f"{stored.toolkit.id}/"
        return {
            ref.name.removeprefix(prefix): ref
            for ref in self._secrets().list(owner_id=stored.owner_id, kind=HEADER_KIND)
            if ref.name.startswith(prefix)
        }

    # -- reads ---------------------------------------------------------------

    def list(
        self,
        principal: Principal,
        *,
        scope: str | None = None,
        owner: str | None = None,
        everyone: bool = False,
    ) -> builtins.list[Toolkit]:
        """The built-in toolkits first (``web``, then ``slack`` while it is
        configured), then the instance toolkits and the caller's personal
        ones by name (every person's with ``everyone``, only ``owner``'s with
        ``owner``) — or only ``scope``'s."""
        self._addressing(principal, owner, everyone)
        where: ColumnElement[bool]
        if owner is not None:
            if scope not in (None, PERSONAL):
                raise OwnerNeedsPersonal()
            where = (toolkits.c.scope == PERSONAL) & (principals.c.name == owner)
        else:
            where = toolkits.c.scope == INSTANCE
            if everyone:
                where |= toolkits.c.scope == PERSONAL
            else:
                where |= (toolkits.c.scope == PERSONAL) & (
                    toolkits.c.owner_id == principal.id
                )
            if scope is not None:
                where &= toolkits.c.scope == scope
        with self._db().connect() as db:
            rows = [_to_stored(row).toolkit for row in db.execute(_rows().where(where))]
        rows.sort(key=lambda t: (t.name, SCOPES.index(t.scope), t.owner or ""))
        if owner is not None or scope not in (None, BUILTIN):
            return rows
        return [WEB_TOOLKIT, *([SLACK_TOOLKIT] if slack_configured() else []), *rows]

    def get(
        self,
        principal: Principal | None,
        name: str,
        *,
        scope: str | None = None,
        owner: str | None = None,
    ) -> Toolkit:
        """The toolkit ``name`` resolves to for ``principal`` (``None``: only
        the instance and built-in ones). ``slack`` without ``SLACK_TOKEN``
        raises :class:`ToolkitNotConfigured`."""
        if principal is not None:
            self._addressing(principal, owner, False)
        if self._is_builtin(name, scope, owner):
            return _builtin_toolkit(name)
        stored = None if scope == BUILTIN else self._find(principal, name, scope, owner)
        if stored is None:
            raise self._not_found(principal, name, scope, owner)
        return stored.toolkit

    def by_id(self, toolkit_id: UUID) -> StoredToolkit | None:
        """The toolkit an agent's compiled config names, whoever owns it."""
        return self._one(toolkits.c.id == toolkit_id)

    def used_by(self, toolkit_id: UUID | str) -> builtins.list[str]:
        """Components whose current config names the toolkit in
        ``dependencies.toolkits`` (live, manifest-managed components only: the
        only configs a toolkit attaches to); a built-in one is
        its :data:`BUILTIN_IDS` entry. A marker that is not a list names none."""
        from db import get_postgres_db
        from runtime.agents import MANAGED_BY

        agno = get_postgres_db()
        schema = agno.db_schema
        sql = text(f"""
            SELECT DISTINCT c.component_id
            FROM "{schema}"."{agno.components_table_name}" c
            JOIN "{schema}"."{agno.component_configs_table_name}" cc
              ON cc.component_id = c.component_id AND cc.version = c.current_version
            JOIN LATERAL jsonb_array_elements(
              CASE WHEN jsonb_typeof(cc.config->'dependencies'->'toolkits') = 'array'
                THEN cc.config->'dependencies'->'toolkits' ELSE '[]'::jsonb END
            ) AS t ON TRUE
            WHERE c.deleted_at IS NULL AND t->>'id' = :id
              AND cc.config->'metadata'->'ixora'->>'managed_by' = :managed_by
            ORDER BY c.component_id
        """)
        with self._db().connect() as db:
            return [
                str(r[0])
                for r in db.execute(
                    sql, {"id": str(toolkit_id), "managed_by": MANAGED_BY}
                )
            ]

    # -- writes --------------------------------------------------------------

    def add(
        self,
        principal: Principal,
        *,
        name: str,
        url: str,
        scope: str = PERSONAL,
        transport: str = "streamable-http",
        include_tools: Sequence[str] | None = None,
        exclude_tools: Sequence[str] = (),
        confirm: Sequence[str] = (),
        tool_name_prefix: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT,
        headers: Mapping[str, SecretStr] | None = None,
    ) -> Toolkit:
        """Store a toolkit in ``scope``: the caller's personal one, or an
        instance one (admin). ``tool_name_prefix`` ``None`` means the
        toolkit's name; ``""`` means no prefix."""
        if scope not in (PERSONAL, INSTANCE):
            raise InvalidToolkit("scope must be personal or instance")
        if not principal.is_admin:
            if scope == INSTANCE:
                raise AdminRequired("Only an admin may add an instance toolkit.")
            if not settings.features.member_toolkits:
                raise MemberToolkitsDisabled(
                    "Only admins add toolkits on this instance (IXORA_MEMBER_TOOLKITS is off)."
                )
        validate_name(name)
        values = {
            "url": url,
            "transport": _transport(transport),
            "include_tools": _tool_names("include_tools", include_tools),
            "exclude_tools": _tool_names("exclude_tools", exclude_tools),
            "confirm": _tool_names("confirm", confirm),
            "tool_name_prefix": _prefix(
                name if tool_name_prefix is None else tool_name_prefix
            ),
            "timeout_seconds": _timeout(timeout_seconds),
        }
        header_values = _header_values(headers)
        check_url(
            url,
            person=principal.name,
            allow_private=scope == INSTANCE or principal.is_admin,
            refuse_query=True,
        )
        vault = self._secrets() if header_values else None  # unavailable: refuse first

        toolkit_id = uuid4()
        try:
            with self._db().begin() as tx:
                if scope == PERSONAL and self._personal_count(tx, principal) >= (
                    MAX_PERSONAL_TOOLKITS
                ):
                    raise InvalidToolkit(
                        f"You have {MAX_PERSONAL_TOOLKITS} personal toolkits, the "
                        "most one person may keep: remove one first"
                    )
                tx.execute(
                    insert(toolkits).values(
                        id=toolkit_id,
                        name=name,
                        scope=scope,
                        owner_id=principal.id,
                        header_names=[given for given, _ in header_values.values()],
                        **values,
                    )
                )
                for lower, (_, value) in header_values.items():
                    assert vault is not None
                    vault.put(
                        owner_id=principal.id,
                        kind=HEADER_KIND,
                        name=_secret_name(toolkit_id, lower),
                        value=value,
                        bound=_bound(toolkit_id, lower, url),
                        actor=principal.name,
                        via=principal.via,
                        conn=tx,
                    )
        except IntegrityError as exc:
            if violates_constraint(
                exc, "toolkits_instance_name_key"
            ) or violates_constraint(exc, "toolkits_personal_name_key"):
                raise ToolkitNameTaken(
                    name, scope, principal.name if scope == PERSONAL else None
                ) from None
            raise
        stored = self.by_id(toolkit_id)
        assert stored is not None
        return stored.toolkit

    def update(
        self,
        principal: Principal,
        name: str,
        *,
        scope: str | None = None,
        owner: str | None = None,
        changes: Mapping[str, Any],
        headers: Mapping[str, SecretStr] | None = None,
        remove_headers: Sequence[str] = (),
    ) -> Toolkit:
        """Change the fields in ``changes`` (``url``, ``transport``,
        ``include_tools`` — ``None`` is every tool — ``exclude_tools``,
        ``confirm``, ``tool_name_prefix`` — ``None`` or ``""`` is none —
        ``timeout_seconds``), set or replace header values, and remove
        headers. A new URL needs every header value sent again."""
        stored = self._writable(principal, name, scope, owner, "change")
        current = stored.toolkit
        checks: dict[str, Callable[[Any], Any]] = {
            "url": lambda v: v,
            "transport": _transport,
            "include_tools": lambda v: _tool_names("include_tools", v),
            "exclude_tools": lambda v: _tool_names("exclude_tools", v),
            "confirm": lambda v: _tool_names("confirm", v),
            "tool_name_prefix": _prefix,
            "timeout_seconds": _timeout,
        }
        unknown = sorted(set(changes) - set(checks))
        if unknown:
            raise InvalidToolkit(f"cannot change {', '.join(unknown)}")
        nulls = sorted(
            key
            for key, value in changes.items()
            if value is None and key not in ("include_tools", "tool_name_prefix")
        )
        if nulls:
            raise InvalidToolkit(f"{', '.join(nulls)} cannot be null")
        values = {key: checks[key](value) for key, value in changes.items()}

        url = values.get("url", current.url)
        url_changed = url != current.url
        if url_changed:
            check_url(
                url,
                person=current.owner or "",
                allow_private=_may_reach_private(stored, principal),
                refuse_query=True,
            )

        header_values = _header_values(headers)
        names = {given.lower(): given for given in current.header_names}
        remove = {given.lower(): given for given in remove_headers}
        if remove.keys() & header_values.keys():
            raise InvalidToolkit("headers: a header cannot be both set and removed")
        absent = [given for lower, given in remove.items() if lower not in names]
        if absent:
            raise InvalidToolkit(f"remove_headers: no header named {', '.join(absent)}")
        for lower in remove:
            names.pop(lower)
        names |= {lower: given for lower, (given, _) in header_values.items()}
        if len(names) > MAX_HEADERS:
            raise InvalidToolkit(f"headers: at most {MAX_HEADERS} per toolkit")
        if url_changed:
            missing = [
                given for lower, given in names.items() if lower not in header_values
            ]
            if missing:
                raise HeadersRequired(
                    "A new URL needs every header value sent again: "
                    f"{', '.join(missing)}"
                )
        vault = self._secrets() if header_values or remove else None
        secrets = self._header_secrets(stored) if remove else {}

        assert current.id is not None
        with self._db().begin() as tx:
            tx.execute(
                update(toolkits)
                .where(toolkits.c.id == current.id)
                .values(header_names=list(names.values()), **values)
            )
            for lower in remove:
                assert vault is not None
                if lower in secrets:
                    vault.delete(
                        secrets[lower].id,
                        actor=principal.name,
                        via=principal.via,
                        conn=tx,
                    )
            for lower, (_, value) in header_values.items():
                assert vault is not None
                vault.put(
                    owner_id=stored.owner_id,
                    kind=HEADER_KIND,
                    name=_secret_name(current.id, lower),
                    value=value,
                    bound=_bound(current.id, lower, url),
                    actor=principal.name,
                    via=principal.via,
                    conn=tx,
                )
        updated = self.by_id(current.id)
        assert updated is not None
        return updated.toolkit

    def remove(
        self,
        principal: Principal,
        name: str,
        *,
        scope: str | None = None,
        owner: str | None = None,
    ) -> None:
        """Delete the toolkit and its header values; refused while a current
        agent config uses it."""
        stored = self._writable(principal, name, scope, owner, "remove")
        assert stored.toolkit.id is not None
        agents = self.used_by(stored.toolkit.id)
        if agents:
            raise ToolkitInUse(agents)
        secrets = self._header_secrets(stored) if stored.toolkit.header_names else {}
        with self._db().begin() as tx:
            tx.execute(delete(toolkits).where(toolkits.c.id == stored.toolkit.id))
            for ref in secrets.values():
                self._secrets().delete(
                    ref.id, actor=principal.name, via=principal.via, conn=tx
                )

    # -- use -----------------------------------------------------------------

    def reveal_headers(
        self,
        stored: StoredToolkit,
        *,
        actor: Principal | None,
        agent_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, str]:
        """``{header name: value}``, each revealed from the vault with its bound
        fields rebuilt from the toolkit row (vault audit purpose ``toolkit.header``).

        Raises :class:`ToolkitOwnerDisabled` when a personal toolkit's owner
        is disabled, and :class:`~vault.VaultError` when a value is missing or
        no longer decrypts."""
        toolkit = stored.toolkit
        if stored.suspended:
            raise ToolkitOwnerDisabled(toolkit.name, toolkit.owner)
        if not toolkit.header_names:
            return {}
        assert toolkit.id is not None
        secrets = self._header_secrets(stored)
        values: dict[str, str] = {}
        for given in toolkit.header_names:
            lower = given.lower()
            ref = secrets.get(lower)
            if ref is None:
                raise SecretNotFound(
                    f"Toolkit '{toolkit.name}' has no stored value for header {given}"
                )
            values[given] = (
                self._secrets()
                .reveal(
                    ref.id,
                    purpose=HEADER_KIND,
                    actor=None if actor is None else actor.name,
                    via=None if actor is None else actor.via,
                    agent_id=agent_id,
                    run_id=run_id,
                    bound=_bound(toolkit.id, lower, toolkit.url),
                    # Only admins add one: its values are the instance's.
                    instance=toolkit.scope == INSTANCE,
                )
                .get_secret_value()
            )
        return values

    async def test(
        self,
        principal: Principal,
        name: str,
        *,
        scope: str | None = None,
        owner: str | None = None,
    ) -> TestResult:
        """Connect, list the server's tools, apply the stored filters, close.

        The caller's agents must be able to use the toolkit (their own
        personal one, an instance one, or a built-in one), and a personal
        toolkit's owner must be enabled. The connection is built without
        filters, which agno refuses when they name a tool the server does not
        offer; ``missing`` reports those. A built-in toolkit connects to
        nothing: the result lists the tools agents get.
        """
        self._addressing(principal, owner, False)
        if self._is_builtin(name, scope, owner):
            return _builtin_test_result(_builtin_toolkit(name))
        stored = (
            None
            if scope == BUILTIN
            else await asyncio.to_thread(self._find, principal, name, scope, owner)
        )
        if stored is None:
            raise self._not_found(principal, name, scope, owner)
        toolkit = stored.toolkit
        if not usable(toolkit, principal.name):
            raise NotToolkitOwner(
                f"Toolkit {toolkit.label} — only its owner can use it."
            )
        if stored.suspended:
            raise ToolkitOwnerDisabled(name, toolkit.owner)
        host = await asyncio.to_thread(
            check_url,
            toolkit.url,
            person=toolkit.owner or "",
            allow_private=_may_reach_private(stored, principal),
        )
        headers = await asyncio.to_thread(self.reveal_headers, stored, actor=principal)
        offered = await _list_tools(
            _unfiltered(stored, headers, _may_reach_private(stored, principal)), host
        )
        include, exclude = toolkit.include_tools, toolkit.exclude_tools
        prefix = toolkit.tool_name_prefix
        return TestResult(
            name=name,
            host=host,
            tools=[
                TestedTool(
                    name=tool,
                    agent_name=f"{prefix}_{tool}" if prefix else tool,
                    description=description,
                    confirm=tool in toolkit.confirm,
                )
                for tool, description in offered.items()
                if (include is None or tool in include) and tool not in exclude
            ],
            missing=[
                tool
                for tool in dict.fromkeys(
                    [*(include or []), *exclude, *toolkit.confirm]
                )
                if tool not in offered
            ],
        )


def _may_reach_private(stored: StoredToolkit, principal: Principal) -> bool:
    """Whether ``principal`` may point (update) or connect (test) ``stored`` at
    a private address: an instance toolkit, or a personal one whose owner is an
    enabled admin and whose caller holds ``agent_os:admin``, as on add. An
    admin's member-scoped service account acts as the admin but gets no more
    than a member's reach."""
    return stored.toolkit.scope == INSTANCE or (
        stored.allow_private and principal.is_admin
    )


def _unfiltered(
    stored: StoredToolkit, headers: dict[str, str], allow_private: bool
) -> IxoraMCPTools:
    from toolkits.runtime import IxoraMCPTools

    return IxoraMCPTools(
        stored,
        include_tools=None,
        exclude_tools=[],
        confirm=[],
        tool_name_prefix=None,
        headers=(lambda _run_id: headers) if headers else None,
        allow_private=allow_private,
    )


async def _list_tools(tools: IxoraMCPTools, host: str) -> dict[str, str]:
    """``{tool name: description}`` the server offers."""
    try:
        async with tools:
            if not tools.initialized:
                raise ToolkitUnreachable(
                    f"could not list tools from {host}: the server did not list its tools"
                )
            return {
                name: function.description or ""
                for name, function in tools.functions.items()
            }
    except ToolkitUnreachable:
        raise
    except Exception as exc:
        raise ToolkitUnreachable(
            f"could not list tools from {host}: {type(exc).__name__}"
        ) from None


def slack_tool_names() -> builtins.list[str]:
    """The tools ``slack`` offers (``SLACK_TOKEN`` must be set): what a
    manifest's ``include_tools``, ``exclude_tools`` and ``confirm`` may name."""
    return builtins.list(_slack_functions())


def _slack_functions() -> dict[str, Any]:
    from agents.utils.toolsets import slack_tools

    slack = slack_tools()
    if slack is None:
        raise ToolkitNotConfigured()
    return dict(slack.functions)


def _builtin_test_result(toolkit: Toolkit) -> TestResult:
    if toolkit.name == WEB:
        from agents.utils.web_context import web_tools

        tools = web_tools()
    else:
        tools = builtins.list(_slack_functions().values())
        for tool in tools:
            tool.process_entrypoint()  # reads the description from the docstring
    return TestResult(
        name=toolkit.name,
        host=toolkit.host,
        tools=[
            TestedTool(
                name=tool.name,
                agent_name=tool.name,
                description=getattr(tool, "description", None) or "",
                confirm=False,
            )
            for tool in tools
        ],
        missing=[],
    )


@cache
def get_toolkits_service() -> ToolkitsService:
    return ToolkitsService()
