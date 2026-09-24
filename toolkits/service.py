"""Toolkits: external MCP servers stored on the instance, like ``claude mcp add``.

A toolkit is a URL, a transport, tool filters, and the names of the HTTP
headers sent to the server. Its name is unique on the instance and it has one
owner, the principal who added it (a service account adds for its person).
Everyone sees every definition; nobody sees a header value.

Header values are vault secrets of kind ``toolkit.header``, owned by the
toolkit's owner, named ``<toolkit id>/<header name, lower case>``, and bound to
the toolkit id, the header name, and the URL. They are revealed with those
fields rebuilt from the toolkit row, so a row moved to another URL outside
ixora fails to decrypt instead of sending the credential there.

Rules:

- Anyone adds a toolkit and owns it; with ``IXORA_MEMBER_TOOLKITS`` off only
  admins add. Only an admin sets ``shared``.
- The owner or an admin updates or removes it.
- An agent may use a toolkit its applier owns, a shared one, or any when the
  applier is an admin. Every run sends the owner's header values, whoever
  calls: sharing a toolkit lends its credential.
- A disabled owner's toolkit does not run: its values are never revealed,
  agents leave it out, and ``test`` refuses, as a binding on a disabled
  owner's connection refuses.
- The URL passes :func:`toolkits.ssrf.check_url`, with private addresses
  allowed only when the toolkit's owner is an admin.

``web`` is built in: the Parallel web search provider
(:mod:`agents.utils.web_context`). Its name is reserved.
"""

from __future__ import annotations

import asyncio
import builtins
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import ColumnElement, Row, delete, insert, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from auth.principals import Principal
from config import settings
from db.engine import get_engine
from db.tables import principals, toolkits
from toolkits.ssrf import check_url
from vault import SecretNotFound, SecretRef, Vault, get_vault

if TYPE_CHECKING:
    from toolkits.runtime import IxoraMCPTools

HEADER_KIND = "toolkit.header"
WEB = "web"
WEB_ID = "builtin:web"
WEB_URL = "https://search.parallel.ai/mcp"
TRANSPORTS: tuple[str, ...] = ("streamable-http", "sse")
DEFAULT_TIMEOUT = 30

_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_PREFIX = re.compile(r"[A-Za-z0-9_-]{1,32}")
# RFC 7230 token.
_HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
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


class ToolkitNameTaken(ToolkitsError):
    """Another toolkit has that name (409, ``owner``)."""

    def __init__(self, name: str, owner: str | None) -> None:
        self.owner = owner
        super().__init__(
            f"Toolkit '{name}' belongs to {owner or 'someone else'}; choose another name."
        )


class ToolkitNameReserved(ToolkitsError):
    """The name is a built-in toolkit's (409)."""


class ToolkitBuiltin(ToolkitsError):
    """A built-in toolkit cannot be changed or removed (409)."""


class NotToolkitOwner(ToolkitsError, PermissionError):
    """Only the owner or an admin may do that (403)."""


class AdminRequired(ToolkitsError, PermissionError):
    """Sharing a toolkit needs an admin (403)."""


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
    """A toolkit as anyone may see it: never a header value."""

    id: UUID | None
    name: str
    owner: str | None
    builtin: bool
    url: str
    host: str
    transport: str
    include_tools: list[str] | None
    exclude_tools: list[str]
    confirm: list[str]
    tool_name_prefix: str | None
    timeout_seconds: int | None
    shared: bool
    header_names: list[str]
    created_at: datetime | None
    updated_at: datetime | None


WEB_TOOLKIT = Toolkit(
    id=None,
    name=WEB,
    owner=None,
    builtin=True,
    url=WEB_URL,
    host=urlsplit(WEB_URL).hostname or "",
    transport="streamable-http",
    include_tools=None,
    exclude_tools=[],
    confirm=[],
    tool_name_prefix=None,
    timeout_seconds=None,
    shared=True,
    header_names=[],
    created_at=None,
    updated_at=None,
)


@dataclass(frozen=True)
class StoredToolkit:
    """A stored toolkit with what a check or a run needs about its owner."""

    toolkit: Toolkit
    owner_id: UUID
    # Whether the owner is currently an enabled admin: private URLs are allowed
    # for an admin's toolkit.
    owner_is_admin: bool
    # A disabled owner's toolkit does not run.
    owner_disabled: bool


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


def usable(toolkit: Toolkit, user: str | None, is_admin: bool) -> bool:
    """Whether ``user`` may put the toolkit in an agent: it is built in or
    shared, they own it, or they are an admin."""
    return (
        toolkit.builtin
        or toolkit.shared
        or is_admin
        or (user is not None and toolkit.owner == user)
    )


# ---------------------------------------------------------------------------
# Input rules
# ---------------------------------------------------------------------------


def validate_name(name: str) -> str:
    if name == WEB:
        raise ToolkitNameReserved(f"'{WEB}' is the built-in web toolkit's name")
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
        out[lower] = (given, value)
    return out


def _bound(toolkit_id: UUID, lower: str, url: str) -> dict[str, str]:
    """What a header value is sealed to: its toolkit, its name, where it goes."""
    return {"toolkit": str(toolkit_id), "header": lower, "url": url}


def _secret_name(toolkit_id: UUID, lower: str) -> str:
    return f"{toolkit_id}/{lower}"


def _violates(exc: IntegrityError, constraint: str) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == constraint


_ROWS = select(
    toolkits,
    principals.c.name.label("owner"),
    principals.c.role.label("owner_role"),
    principals.c.disabled_at.label("owner_disabled_at"),
).join(principals, toolkits.c.owner_id == principals.c.id)


def _to_stored(row: Row[Any]) -> StoredToolkit:
    toolkit = Toolkit(
        id=row.id,
        name=row.name,
        owner=row.owner,
        builtin=False,
        url=row.url,
        host=urlsplit(row.url).hostname or "",
        transport=row.transport,
        include_tools=None if row.include_tools is None else list(row.include_tools),
        exclude_tools=list(row.exclude_tools),
        confirm=list(row.confirm),
        tool_name_prefix=row.tool_name_prefix,
        timeout_seconds=row.timeout_seconds,
        shared=row.shared,
        header_names=list(row.header_names),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
    return StoredToolkit(
        toolkit,
        row.owner_id,
        row.owner_role == "admin" and row.owner_disabled_at is None,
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
            row = db.execute(_ROWS.where(where)).one_or_none()
        return None if row is None else _to_stored(row)

    def _find(self, name: str) -> StoredToolkit:
        """The stored toolkit ``name``; the built-in one cannot be changed."""
        if name == WEB:
            raise ToolkitBuiltin(
                f"'{WEB}' is built in; it cannot be changed or removed"
            )
        stored = self._one(toolkits.c.name == name)
        if stored is None:
            raise ToolkitNotFound(f"Toolkit '{name}' not found")
        return stored

    @staticmethod
    def _require_owner(stored: StoredToolkit, principal: Principal, verb: str) -> None:
        if principal.is_admin or stored.owner_id == principal.id:
            return
        raise NotToolkitOwner(
            f"Toolkit '{stored.toolkit.name}' belongs to {stored.toolkit.owner}; "
            f"only its owner or an admin may {verb} it."
        )

    def _header_secrets(self, stored: StoredToolkit) -> dict[str, SecretRef]:
        """The toolkit's header secrets by lower-case header name."""
        prefix = f"{stored.toolkit.id}/"
        return {
            ref.name.removeprefix(prefix): ref
            for ref in self._secrets().list(owner_id=stored.owner_id, kind=HEADER_KIND)
            if ref.name.startswith(prefix)
        }

    # -- reads ---------------------------------------------------------------

    def list(self) -> builtins.list[Toolkit]:
        """``web`` first, then every stored toolkit by name."""
        with self._db().connect() as db:
            rows = db.execute(_ROWS.order_by(toolkits.c.name)).all()
        return [WEB_TOOLKIT, *(_to_stored(row).toolkit for row in rows)]

    def get(self, name: str) -> Toolkit:
        if name == WEB:
            return WEB_TOOLKIT
        stored = self._one(toolkits.c.name == name)
        if stored is None:
            raise ToolkitNotFound(f"Toolkit '{name}' not found")
        return stored.toolkit

    def by_id(self, toolkit_id: UUID) -> StoredToolkit | None:
        """The toolkit an agent's compiled config names, whoever owns it."""
        return self._one(toolkits.c.id == toolkit_id)

    def is_admin(self, name: str) -> bool:
        """Whether the principal ``name`` is currently an enabled admin."""
        with self._db().connect() as db:
            role = db.execute(
                select(principals.c.role).where(
                    principals.c.name == name, principals.c.disabled_at.is_(None)
                )
            ).scalar_one_or_none()
        return role == "admin"

    def used_by(self, toolkit_id: UUID | str) -> builtins.list[str]:
        """Components whose current config names the toolkit in
        ``dependencies.toolkits`` (live components only); ``web`` is
        :data:`WEB_ID`."""
        from db import get_postgres_db

        agno = get_postgres_db()
        schema = agno.db_schema
        sql = text(f"""
            SELECT DISTINCT c.component_id
            FROM "{schema}"."{agno.components_table_name}" c
            JOIN "{schema}"."{agno.component_configs_table_name}" cc
              ON cc.component_id = c.component_id AND cc.version = c.current_version
            JOIN LATERAL jsonb_array_elements(
              COALESCE(cc.config->'dependencies'->'toolkits', '[]'::jsonb)
            ) AS t ON TRUE
            WHERE c.deleted_at IS NULL AND t->>'id' = :id
            ORDER BY c.component_id
        """)
        with self._db().connect() as db:
            return [str(r[0]) for r in db.execute(sql, {"id": str(toolkit_id)})]

    # -- writes --------------------------------------------------------------

    def add(
        self,
        principal: Principal,
        *,
        name: str,
        url: str,
        transport: str = "streamable-http",
        include_tools: Sequence[str] | None = None,
        exclude_tools: Sequence[str] = (),
        confirm: Sequence[str] = (),
        tool_name_prefix: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT,
        shared: bool = False,
        headers: Mapping[str, SecretStr] | None = None,
    ) -> Toolkit:
        """Store a toolkit owned by ``principal``. ``tool_name_prefix`` ``None``
        means the toolkit's name; ``""`` means no prefix."""
        if not principal.is_admin:
            if not settings.features.member_toolkits:
                raise MemberToolkitsDisabled(
                    "Only admins add toolkits on this instance (IXORA_MEMBER_TOOLKITS is off)."
                )
            if shared:
                raise AdminRequired("Only an admin may share a toolkit.")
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
            "shared": shared,
        }
        header_values = _header_values(headers)
        check_url(url, allow_private=principal.is_admin)
        vault = self._secrets() if header_values else None  # unavailable: refuse first

        toolkit_id = uuid4()
        try:
            with self._db().begin() as tx:
                tx.execute(
                    insert(toolkits).values(
                        id=toolkit_id,
                        name=name,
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
            if _violates(exc, "toolkits_name_key"):
                taken = self._one(toolkits.c.name == name)
                raise ToolkitNameTaken(
                    name, None if taken is None else taken.toolkit.owner
                ) from None
            raise
        return self.get(name)

    def update(
        self,
        principal: Principal,
        name: str,
        *,
        changes: Mapping[str, Any],
        headers: Mapping[str, SecretStr] | None = None,
        remove_headers: Sequence[str] = (),
    ) -> Toolkit:
        """Change the fields in ``changes`` (``url``, ``transport``,
        ``include_tools`` — ``None`` is every tool — ``exclude_tools``,
        ``confirm``, ``tool_name_prefix`` — ``None`` or ``""`` is none —
        ``timeout_seconds``, ``shared``), set or replace header values, and
        remove headers. A new URL needs every header value sent again."""
        stored = self._find(name)
        self._require_owner(stored, principal, "change")
        if changes.get("shared") and not principal.is_admin:
            raise AdminRequired("Only an admin may share a toolkit.")
        current = stored.toolkit
        checks: dict[str, Callable[[Any], Any]] = {
            "url": lambda v: v,
            "transport": _transport,
            "include_tools": lambda v: _tool_names("include_tools", v),
            "exclude_tools": lambda v: _tool_names("exclude_tools", v),
            "confirm": lambda v: _tool_names("confirm", v),
            "tool_name_prefix": _prefix,
            "timeout_seconds": _timeout,
            "shared": bool,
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
            # The owner's role decides, not the caller's: an admin cannot put
            # a private URL on a member's toolkit.
            check_url(url, allow_private=stored.owner_is_admin)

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
        return self.get(name)

    def remove(self, principal: Principal, name: str) -> None:
        """Delete the toolkit and its header values; refused while a current
        agent config uses it."""
        stored = self._find(name)
        self._require_owner(stored, principal, "remove")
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

        Raises :class:`ToolkitOwnerDisabled` when the owner is disabled, and
        :class:`~vault.VaultError` when a value is missing or no longer
        decrypts."""
        toolkit = stored.toolkit
        if stored.owner_disabled:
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
                )
                .get_secret_value()
            )
        return values

    async def test(self, principal: Principal, name: str) -> TestResult:
        """Connect, list the server's tools, apply the stored filters, close.

        The caller must be able to use the toolkit (owner, shared, or admin),
        and its owner must be enabled.
        The connection is built without filters, which agno refuses when they
        name a tool the server does not offer; ``missing`` reports those.
        """
        if name == WEB:
            return _web_test_result()
        stored = await asyncio.to_thread(self._find, name)
        toolkit = stored.toolkit
        if not usable(toolkit, principal.name, principal.is_admin):
            raise NotToolkitOwner(
                f"Toolkit '{name}' belongs to {toolkit.owner} and is not shared."
            )
        if stored.owner_disabled:
            raise ToolkitOwnerDisabled(name, toolkit.owner)
        host = await asyncio.to_thread(
            check_url, toolkit.url, allow_private=stored.owner_is_admin
        )
        headers = await asyncio.to_thread(self.reveal_headers, stored, actor=principal)
        offered = await _list_tools(_unfiltered(stored, headers), host)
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


def _unfiltered(stored: StoredToolkit, headers: dict[str, str]) -> IxoraMCPTools:
    from toolkits.runtime import IxoraMCPTools

    return IxoraMCPTools(
        stored,
        include_tools=None,
        exclude_tools=[],
        confirm=[],
        tool_name_prefix=None,
        headers=(lambda _run_id: headers) if headers else None,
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


def _web_test_result() -> TestResult:
    from agents.utils.web_context import web_tools

    return TestResult(
        name=WEB,
        host=WEB_TOOLKIT.host,
        tools=[
            TestedTool(
                name=tool.name,
                agent_name=tool.name,
                description=getattr(tool, "description", None) or "",
                confirm=False,
            )
            for tool in web_tools()
        ],
        missing=[],
    )


@cache
def get_toolkits_service() -> ToolkitsService:
    return ToolkitsService()
