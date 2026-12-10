"""An ixora/v3 agent's sources: their agent-owned connections (one per
inline source, of any type, holding its document and secret ids), their
secrets, and the Toolbox configuration the agent's child loads.

Manifest apply runs two steps here (:mod:`app.manifest.apply`):

1. :func:`prepare`, before the version is written: every ``${NAME}`` gets a
   value (the bundle's, else the one an earlier apply stored, but only for a
   source whose document, values and pin are all unchanged, so a stored
   password never reaches a host the applier chose; 400 ``secret_missing``
   otherwise), each ibmi source a certificate pin
   (400 ``source_pin_required``), the Toolbox sources are loaded once with the
   secrets (``toolbox invoke``; 422 ``toolbox_rejected``, 501
   ``toolbox_not_installed``), and each ibmi source's agent-owned connection
   is created or changed, which signs on only when something changed.
2. :func:`store`, after the write and also when the definition is unchanged,
   so a rotated password lands: the secrets go to the vault (kind
   ``agent.source.secret``, named ``<agent>/<NAME>``, sealed again under the
   applier), each source's document and secret ids to its agent-owned
   connection (which moves to the applier), one ``agent_sources`` row per
   source, the ibmi slots are bound with the surface that runs, sources the
   manifest dropped are removed (their row before their connection), and
   the agent's Toolbox child stops when the configuration or secrets it would
   load now differ from those it runs on (it starts again on its next use).

:func:`check_document` is the host check of every source document: a
manifest's inline source (on diff and apply) and a connection's document
(add and update). A ``type: sqlite`` document is for admins only (a SQLite
file has no login, so its boundary is the API process's own files). For a
non-admin, and for an admin on an instance connection, a database document
must name one host (in ``host``, a URL field or an address field) that
resolves, and to no loopback, unspecified or link-local address and no
address of this stack's own services or of this container; its
``queryParams`` may not name another host. Addresses are compared, not names,
so a container name or an IP address of a service is refused like the
service's name. It is a deny list, run when the document is stored: the
child resolves the host again when it connects, so DNS that answers
differently then is not caught.

:func:`forget_sources` undoes all of it when the agent is deleted, and
:func:`load` is the Toolbox supervisor's loader: the agent's Toolbox YAML
(from its current version's ``dependencies.toolbox``) and the secrets it names.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from app.errors import ApiError
from app.manifest.schema import Bundle, SourceResult
from auth.principals import Principal
from connections.service import (
    Connection,
    ConnectionsError,
    InvalidConnection,
    OwnerDisabled,
    get_connections_service,
    normalize_host,
)
from db.engine import get_engine
from db.tables import agent_sources, connections, principals
from vault import Vault, VaultError, get_vault
from vault.errors import SecretNotFound

if TYPE_CHECKING:
    from app.manifest.compile import Compiled
    from app.manifest.v3 import Lowered, SourceSpec

logger = logging.getLogger(__name__)

SECRET_KIND = "agent.source.secret"
IBMI = "ibmi"


@dataclass(frozen=True)
class SourceRow:
    """An ``agent_sources`` row with its connection's document and secrets."""

    agent_id: str
    source: str
    type: str
    # The source document as the manifest's lowering wrote it (type included;
    # a Toolbox source's access too), rebuilt from the connection.
    config: dict[str, Any]
    # NAME -> vault secret id, from the connection.
    secret_ids: dict[str, UUID]
    connection_id: UUID
    # The effective access at apply: the agent's cap.
    access: str = "read_only"
    # The connection's owner, and whether they are disabled.
    owner: str = ""
    owner_disabled: bool = False


class SourceTool(BaseModel):
    name: str
    description: str = ""


class SourceEndpoint(BaseModel):
    """Where an ibmi source's managed connection points, as it is stored
    (the host resolved and normalized)."""

    host: str
    port: int


class SourceView(BaseModel):
    """One source of an agent, as ``GET /agents/{id}/sources`` shows it
    (references only, never a secret value)."""

    name: str
    type: str
    engine: Literal["toolbox", "ibmi"]
    # A Toolbox source's ``access``; None for ibmi (its options.access).
    access: str | None
    # An ibmi source's managed connection.
    connection: str | None
    # The source document as the manifest wrote it: ``${NAME}`` stays text.
    config: dict[str, Any]
    # The ``${NAME}`` references the source document holds.
    secrets: list[str]
    # A Toolbox source: its child is running, stopped, or failed its last
    # start (error). An ibmi source: bound to its managed connection, else
    # stopped.
    state: Literal["running", "stopped", "error", "bound"]
    tools: list[SourceTool]
    error: str | None = None
    # An ibmi source's managed connection's host and port, for its owner or
    # an admin (a ``${NAME}`` host's value is theirs); None otherwise, and
    # for a Toolbox source.
    endpoint: SourceEndpoint | None = None


class SourceCheck(SourceView):
    """``POST /agents/{id}/sources:check``: a source, and whether it connects
    now."""

    ok: bool
    detail: str | None = None


def definition_sources(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``sources`` of a stored config's definition ({} for v2 and Studio)."""
    from app.manifest.compile import DEFINITION_KEY

    definition = config.get(DEFINITION_KEY)
    sources = definition.get("sources") if isinstance(definition, dict) else None
    return dict(sources) if isinstance(sources, dict) else {}


def source_tools(definition: Mapping[str, Any]) -> dict[str, list[str]]:
    """The tools each source of an ixora/v3 definition runs, by source: on
    the default ibmi source the IBM i built-ins, then each source's own tools,
    then its prebuilt ones (as :func:`app.manifest.v3.lower` lists them)."""
    from agents.tools.ibmi_studio_shared import _IBMI_TOOLS

    sources: dict[str, Any] = definition.get("sources") or {}
    tools: dict[str, Any] = definition.get("tools") or {}
    toolbox: dict[str, Any] = definition.get("toolbox") or {}
    out: dict[str, list[str]] = {name: [] for name in sources}
    ibmi = [n for n, s in sources.items() if s.get("type") == IBMI]
    default = tools.get("profile") or (ibmi[0] if len(ibmi) == 1 else None)
    if default in out:
        out[default] += [t["name"] for t in _IBMI_TOOLS]
    for name, tool in (tools.get("ibmi") or {}).items():
        if tool.get("profile") in out:
            out[tool["profile"]].append(name)
    for name, tool in (toolbox.get("tools") or {}).items():
        if tool.get("source") in out:
            out[tool["source"]].append(name)
    if toolbox.get("prebuilt"):
        attached = _toolbox().resolve_prebuilt(
            {n: s for n, s in sources.items() if s.get("type") != IBMI},
            toolbox["prebuilt"],
        )
        for name, found in attached.items():
            out[name] += found.tools
    return out


def _descriptions(definition: Mapping[str, Any]) -> dict[str, str]:
    """Each tool's description: the IBM i built-ins, the manifest's own tools,
    and every prebuilt tool of the definition's source types."""
    from agents.tools.ibmi_studio_shared import _IBMI_TOOLS

    found = {t["name"]: str(t.get("description") or "") for t in _IBMI_TOOLS}
    tools: dict[str, Any] = definition.get("tools") or {}
    toolbox: dict[str, Any] = definition.get("toolbox") or {}
    for spec in [
        *(tools.get("ibmi") or {}).items(),
        *(toolbox.get("tools") or {}).items(),
    ]:
        found[spec[0]] = str(spec[1].get("description") or "")
    for doc in (definition.get("sources") or {}).values():
        prebuilt = _toolbox_render().load_prebuilt(str(doc.get("type")))
        if prebuilt is not None:
            for name, tool in prebuilt.tools.items():
                found.setdefault(name, str(tool.get("description") or "").strip())
    return found


def _refs(doc: Mapping[str, Any]) -> list[str]:
    from app.manifest.v3 import REF

    names: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            names.extend(REF.findall(value))
        elif isinstance(value, Mapping):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(doc)
    return list(dict.fromkeys(names))


def secret_name(agent_id: str, name: str) -> str:
    return f"{agent_id}/{name}"


def _toolbox() -> Any:
    import toolbox.service

    return toolbox.service


def _toolbox_render() -> Any:
    import toolbox.render

    return toolbox.render


def _substitute(text: str, values: Mapping[str, SecretStr]) -> str:
    from app.manifest.v3 import REF

    return REF.sub(lambda m: values[m.group(1)].get_secret_value(), text)


def _mask(text: str, values: Iterable[SecretStr]) -> str:
    from toolbox.supervisor import mask

    return mask(text, {str(i): v.get_secret_value() for i, v in enumerate(values)})


def masked_config(doc: Mapping[str, Any]) -> dict[str, Any]:
    """A source document for a view: each credential written as literal text
    (:func:`app.manifest.v3.credential_literals`) replaced by ``***``.
    ``${NAME}`` references stay."""
    from app.manifest.v3 import REF, credential_key, mask_url_password

    def walk(value: Any, key: str | None, parent: str | None) -> Any:
        if isinstance(value, Mapping):
            return {
                k: walk(v, k if isinstance(k, str) else None, key)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(v, None, None) for v in value]
        if isinstance(value, str):
            if (
                key is not None
                and credential_key(key, parent)
                and value
                and not REF.search(value)
            ):
                return "***"
            return mask_url_password(value)
        return value

    return dict(walk(doc, None, None))


# A host name: dot-separated labels, an optional trailing dot. Anything else
# (a comma-separated list, a port, a path, user info, whitespace) is refused.
_HOST_NAME = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?")
# Source fields that hold a URL, and fields that hold ``host:port`` addresses
# (a string or a list), whose host is checked like ``host``.
_URL_KEYS = frozenset({"uri", "url", "baseUrl", "base_url", "apiEndpoint"})
_ADDRESS_KEYS = frozenset({"address", "addresses"})
# Connection parameters that name another host than ``host`` (pgx reads a
# query parameter over the URL's host).
_TARGET_PARAMS = frozenset({"host", "hostaddr", "service", "servicefile"})
_STACK_LOOKUP_SECONDS = 2.0

_Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _addresses(host: str, person: str) -> set[_Address]:
    """The addresses ``host`` (a name or an IP address) resolves to; raises
    :class:`LookupError` when it does not resolve, or not in time
    (:mod:`hostlookup`, bounded for ``person``)."""
    import hostlookup

    try:
        return {ipaddress.ip_address(host)}
    except ValueError:
        pass
    try:
        infos = hostlookup.getaddrinfo(host, 0, person)
    except (hostlookup.LookupRefused, OSError, UnicodeError) as exc:
        raise LookupError(str(exc) or host) from None
    found = {ipaddress.ip_address(str(i[4][0]).split("%")[0]) for i in infos}
    if not found:
        raise LookupError(host)
    return found


def _stack_addresses() -> set[_Address]:
    """The addresses of this stack's own services and of this container,
    each name looked up at once (one that does not resolve is skipped)."""
    from concurrent.futures import ThreadPoolExecutor, wait

    from toolkits.ssrf import _stack_hosts

    names = sorted({*_stack_hosts(), socket.gethostname()})
    pool = ThreadPoolExecutor(max_workers=len(names))
    try:
        futures = [pool.submit(socket.getaddrinfo, name, None) for name in names]
        done, _ = wait(futures, timeout=_STACK_LOOKUP_SECONDS)
    finally:
        pool.shutdown(wait=False)
    found: set[_Address] = set()
    for future in done:
        if future.exception() is None:
            found |= {
                ipaddress.ip_address(str(i[4][0]).split("%")[0])
                for i in future.result()
            }
    return found


def _carried(address: _Address) -> list[_Address]:
    """``address``, and the IPv4 address an IPv6 one carries (mapped,
    translated, compatible, NAT64, 6to4, Teredo)."""
    from toolkits.ssrf import _embedded_ipv4

    if isinstance(address, ipaddress.IPv4Address):
        return [address]
    carried: list[_Address] = [address]
    if address.ipv4_mapped is not None:
        carried.append(address.ipv4_mapped)
    carried += _embedded_ipv4(address)
    return carried


def _host_refusal(host: str, person: str) -> str | None:
    """Why a non-admin's source may not connect to ``host``, else None: it is
    not one host name or IP address, it does not resolve, or an address it
    resolves to is loopback, unspecified, link-local, or one of this
    stack's own services or of this container."""
    name = host.strip()
    bracketed = name.startswith("[") and name.endswith("]")
    if bracketed:
        name = name[1:-1]
    try:
        ipaddress.ip_address(name)
    except ValueError:
        if bracketed or not _HOST_NAME.fullmatch(name):
            return "is not a single host name or IP address"
    name = name.lower().rstrip(".")
    from toolkits.ssrf import _stack_hosts

    if name in _stack_hosts():
        return "is this instance's own service"
    try:
        addresses = _addresses(name, person)
    except LookupError:
        return "does not resolve"
    internal = _stack_addresses()
    for address in addresses:
        for ip in _carried(address):
            if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
                return f"resolves to {ip}, a loopback or local address"
            if ip in internal:
                return f"resolves to {ip}, an address of this instance"
    return None


def _endpoint_host(value: str) -> str | None:
    """The host of a URL, or of a ``host:port`` address; None when there is
    none to read."""
    from urllib.parse import urlsplit

    text = value.strip()
    try:
        parts = urlsplit(text if "://" in text else f"//{text}")
        parts.port  # noqa: B018 — a bad port raises
    except ValueError:
        return None
    netloc = parts.netloc.rpartition("@")[2]
    if not netloc:
        return None
    host = netloc.rsplit(":", 1)[0] if not netloc.endswith("]") else netloc
    if host.startswith("[") and "]" in host:
        host = host[: host.index("]") + 1]
    return host


def check_document(
    type_: str,
    document: Mapping[str, Any],
    principal: Principal,
    scope: str,
    *,
    values: Mapping[str, SecretStr] | None = None,
    where: str = "document",
) -> None:
    """Refuse a source document ``principal`` may not store (module docs): a
    ``type: sqlite`` one unless they are an admin (403 ``sqlite_admin_only``),
    and, for a non-admin or on an instance connection, one that would connect
    to this stack itself (400 ``source_host_refused``). An ``ibmi`` document
    is not checked here: its sign-on goes through a pinned certificate. A
    host written as a reference is checked once ``values`` holds its value."""
    if type_ == IBMI:
        return
    if type_ == "sqlite" and not principal.is_admin:
        raise ApiError(
            403,
            "sqlite_admin_only",
            f"{where}: only an admin may declare a SQLite source. A SQLite file "
            "has no login, so the API process's own files are its boundary: a "
            "statement can create and write any file the instance can write.",
        )
    if principal.is_admin and scope != "instance":
        return
    _refuse_internal(where, document, values or {}, str(principal.id))


def check_applier(compiled: Compiled, principal: Principal) -> None:
    """:func:`check_document` of each inline source of a manifest (an
    agent-owned connection: personal), before its values are known."""
    lowered = compiled.v3
    assert lowered is not None
    for name, spec in lowered.sources.items():
        check_document(
            spec.type, spec.document, principal, "personal", where=f"sources.{name}"
        )


def _targets(doc: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """The fields of a source document that name where it connects:
    ``host``, a URL field, each address, and a connection parameter that
    names a host (whose presence alone is refused)."""
    found: list[tuple[str, Any]] = []
    if "host" in doc:
        found.append(("host", doc["host"]))
    for key, value in doc.items():
        if key in _URL_KEYS or key in _ADDRESS_KEYS:
            values = value if isinstance(value, list) else [value]
            found += [(key, v) for v in values]
    params = doc.get("queryParams")
    if isinstance(params, Mapping):
        found += [
            (f"queryParams.{k}", None)
            for k in params
            if isinstance(k, str) and k.lower() in _TARGET_PARAMS
        ]
    return found


def _refuse_internal(
    where: str, doc: Mapping[str, Any], values: Mapping[str, SecretStr], person: str
) -> None:
    """Refuse (400 ``source_host_refused``) a document whose host, URL or
    address is not one host, does not resolve, or reaches this stack itself
    or a loopback or local address (:func:`_host_refusal`), and one whose
    ``queryParams`` names another host. A field that holds a reference
    without a value yet is skipped."""
    from app.manifest.v3 import REF

    for field_name, raw in _targets(doc):
        at = f"{where}.{field_name}"
        if raw is None:
            raise ApiError(
                400,
                "source_host_refused",
                f"{at}: a connection parameter may not name a host; only an "
                "admin may set it. Put the host in host.",
            )
        reason: str | None
        if not isinstance(raw, str):
            reason = "is not a single host name or IP address"
            value = repr(raw)
        else:
            text = raw
            if REF.search(text):
                if not all(n in values for n in REF.findall(text)):
                    continue
                text = _substitute(text, values)
            host = text if field_name == "host" else _endpoint_host(text)
            reason = (
                "has no host to check" if host is None else _host_refusal(host, person)
            )
            value = repr(host if host is not None else text)
        if reason is not None:
            raise ApiError(
                400,
                "source_host_refused",
                f"{at}: {value} {reason}; only an admin may declare a source there.",
            )


def _refusal(name: str, exc: Exception) -> ApiError:
    """A connection or vault refusal, as the connection routes answer it."""
    from connections.router import _refusal as connection_refusal

    error = connection_refusal(exc)
    return ApiError(
        error.status_code,
        error.error_id,
        f"sources.{name}: {error.detail}",
        **error.extra,
    )


@dataclass
class Prepared:
    """What :func:`prepare` resolved and did, for :func:`store`."""

    agent_id: str
    values: dict[str, SecretStr]
    # Names whose value is not stored yet, or differs from the stored one.
    changed: set[str]
    rows: dict[str, SourceRow]
    # ibmi source -> (its managed connection, what prepare did to it)
    connections: dict[str, tuple[Connection, str]] = field(default_factory=dict)

    def discard(self) -> None:
        """Undo what can be undone when the write fails: remove the managed
        connections this apply created. A connection it changed keeps the
        change (its new settings signed on, so it still works)."""
        for source, (_, status) in self.connections.items():
            if status == "created":
                try:
                    get_sources_service().connections.remove_agent_owned(
                        self.agent_id, source
                    )
                except Exception:
                    logger.exception(
                        "Could not remove the connection of %s.%s",
                        self.agent_id,
                        source,
                    )


class SourcesService:
    def __init__(
        self, engine: Engine | None = None, vault: Vault | None = None
    ) -> None:
        self._engine = engine
        self._vault = vault

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def _secrets(self) -> Vault:
        return self._vault or get_vault()

    @property
    def connections(self) -> Any:
        return get_connections_service()

    # -- rows ----------------------------------------------------------------

    def rows_of(self, agent_ids: Iterable[str]) -> dict[str, dict[str, SourceRow]]:
        """Each agent's ``agent_sources`` rows by source, with their
        connections' documents and secret ids, in one query."""
        wanted = list(agent_ids)
        if not wanted:
            return {}
        found: dict[str, dict[str, SourceRow]] = {}
        query = (
            select(
                agent_sources,
                connections.c.config,
                connections.c.secret_ids,
                connections.c.access.label("connection_access"),
                principals.c.name.label("owner"),
                principals.c.disabled_at,
            )
            .join(connections, connections.c.id == agent_sources.c.connection_id)
            .join(principals, principals.c.id == connections.c.owner_id)
            .where(agent_sources.c.agent_id.in_(wanted))
        )
        with self._db().connect() as db:
            for row in db.execute(query):
                document = {"type": row.type, **dict(row.config)}
                if row.type != IBMI:
                    document["access"] = row.connection_access
                found.setdefault(row.agent_id, {})[row.source] = SourceRow(
                    agent_id=row.agent_id,
                    source=row.source,
                    type=row.type,
                    config=document,
                    secret_ids={
                        k: UUID(str(v)) for k, v in (row.secret_ids or {}).items()
                    },
                    connection_id=row.connection_id,
                    access=row.access,
                    owner=row.owner,
                    owner_disabled=row.disabled_at is not None,
                )
        return found

    def rows(self, agent_id: str) -> dict[str, SourceRow]:
        return self.rows_of([agent_id]).get(agent_id, {})

    # -- apply, step 1 -------------------------------------------------------

    def prepare(
        self, compiled: Compiled, bundle: Bundle, principal: Principal
    ) -> Prepared:
        """Resolve the secrets and pins, load the Toolbox sources, and create or
        change the managed connections (module docs, step 1)."""
        lowered = compiled.v3
        assert lowered is not None
        agent_id = compiled.agent_id
        rows = self.rows(agent_id)
        stored = {n: i for row in rows.values() for n, i in row.secret_ids.items()}
        values, changed = self._values(agent_id, lowered, bundle, stored, principal)
        self._require_resent(agent_id, lowered, bundle, rows, changed)
        self._check_values(lowered, values)
        for name, spec in lowered.sources.items():
            check_document(
                spec.type,
                spec.document,
                principal,
                "personal",
                values=values,
                where=f"sources.{name}",
            )
        pins = self._pins(agent_id, lowered, bundle, values)
        if lowered.toolbox is not None:
            self._validate_toolbox(lowered, values)
        prepared = Prepared(agent_id, values, changed, rows)
        try:
            for name, spec in lowered.sources.items():
                if spec.engine == IBMI:
                    prepared.connections[name] = self._put_connection(
                        principal, agent_id, spec, values, pins[name]
                    )
        except BaseException:
            prepared.discard()
            raise
        return prepared

    def _values(
        self,
        agent_id: str,
        lowered: Lowered,
        bundle: Bundle,
        stored: Mapping[str, UUID],
        principal: Principal,
    ) -> tuple[dict[str, SecretStr], set[str]]:
        values: dict[str, SecretStr] = {}
        changed: set[str] = set()
        missing: list[str] = []
        for name in lowered.secrets:
            sent = bundle.secrets.get(name)
            kept: SecretStr | None = None
            if name in stored:
                try:
                    kept = self._secrets().reveal(
                        stored[name],
                        purpose="agent.apply",
                        actor=principal.name,
                        via=principal.via,
                        agent_id=agent_id,
                    )
                except VaultError:
                    kept = None  # unreadable: a value sent replaces it
            if sent is not None:
                values[name] = sent
                if kept is None or kept.get_secret_value() != sent.get_secret_value():
                    changed.add(name)
            elif kept is not None:
                values[name] = kept
            else:
                missing.append(name)
        if missing:
            raise ApiError(
                400,
                "secret_missing",
                f"No value for {', '.join(missing)}: set "
                f"{'it' if len(missing) == 1 else 'them'} in the environment of "
                "`ixora agents apply`.",
                names=missing,
            )
        return values, changed

    def _require_resent(
        self,
        agent_id: str,
        lowered: Lowered,
        bundle: Bundle,
        rows: Mapping[str, SourceRow],
        changed: set[str],
    ) -> None:
        """A stored value is reused only for a source that is otherwise
        unchanged: same document, no value of it sent anew, and (ibmi) no new
        pin. Otherwise every name the source references must come in the
        bundle (400 ``secret_missing``), so an apply that moves a source, by
        anyone, an admin included, never sends a stored password to a host
        it chose."""
        current = self.connections.agent_owned(agent_id)
        missing: list[str] = []
        for name, spec in lowered.sources.items():
            row = rows.get(name)
            connection = current.get(name)
            pin = bundle.pins.get(name)
            moved = (
                row is None
                or row.config != spec.document
                or any(n in changed for n in spec.refs)
                or (
                    pin is not None
                    and (connection is None or connection.tls_fingerprint != pin)
                )
            )
            if moved:
                missing += [
                    n for n in spec.refs if n not in bundle.secrets and n not in missing
                ]
        if missing:
            raise ApiError(
                400,
                "secret_missing",
                f"Send {', '.join(missing)} again: a stored value is reused only "
                "for a source whose settings, values and pin are unchanged. Set "
                f"{'it' if len(missing) == 1 else 'them'} in the environment of "
                "`ixora agents apply`.",
                names=missing,
            )

    def _check_values(self, lowered: Lowered, values: Mapping[str, SecretStr]) -> None:
        """Every value must reach its source unchanged: Toolbox reads an empty
        one as missing and folds a line break (toolbox.service.secret_value_ok)."""
        on_toolbox = {
            n for s in lowered.sources.values() if s.engine == "toolbox" for n in s.refs
        }
        reasons: dict[str, str] = {}
        for name, value in values.items():
            text = value.get_secret_value()
            reason = (
                _toolbox().secret_value_ok(text)
                if name in on_toolbox
                else ("is empty" if not text else None)
            )
            if reason is not None:
                reasons[name] = reason
        if reasons:
            raise ApiError(
                400,
                "secret_invalid",
                "; ".join(f"{name} {reason}" for name, reason in reasons.items()),
                names=list(reasons),
            )

    def _pins(
        self,
        agent_id: str,
        lowered: Lowered,
        bundle: Bundle,
        values: Mapping[str, SecretStr],
    ) -> dict[str, str]:
        """Each ibmi source's pin: the manifest's ``fingerprint``, else the
        bundle's, else its managed connection's when the host and port are
        unchanged."""
        current = self.connections.agent_owned(agent_id)
        pins: dict[str, str] = {}
        required: list[str] = []
        for name, spec in lowered.sources.items():
            if spec.engine != IBMI:
                continue
            pin = spec.document.get("fingerprint") or bundle.pins.get(name)
            connection = current.get(name)
            if pin is None and connection is not None:
                try:
                    host = normalize_host(_substitute(spec.document["host"], values))
                except InvalidConnection:
                    host = None  # sign_on_agent_owned refuses it
                if (connection.host, connection.port) == (host, spec.document["port"]):
                    pin = connection.tls_fingerprint
            if pin is None:
                required.append(name)
            else:
                pins[name] = pin
        if required:
            raise ApiError(
                400,
                "source_pin_required",
                f"{', '.join(required)}: a new IBM i source needs the TLS "
                "certificate it trusts; the CLI probes it and asks "
                "(`--yes` accepts it, `--trust <source>=sha256:…` pins it), or "
                "set `fingerprint:` on the source.",
                sources=required,
            )
        return pins

    def _validate_toolbox(
        self, lowered: Lowered, values: Mapping[str, SecretStr]
    ) -> None:
        service = _toolbox()
        assert lowered.toolbox is not None
        if not service.available():
            raise ApiError(
                501,
                "toolbox_not_installed",
                "This instance has no MCP Toolbox binary, so it runs only ibmi "
                "sources; "
                f"{', '.join(lowered.toolbox['sources'])} need Toolbox.",
            )
        env = {
            name: values[name].get_secret_value()
            for name in service.refs(lowered.toolbox["sources"])
        }
        try:
            service.validate(
                lowered.toolbox["sources"],
                lowered.toolbox["tools"],
                lowered.toolbox["prebuilt"],
                env,
            )
        except service.ToolboxNotInstalled as exc:
            raise ApiError(501, "toolbox_not_installed", exc.detail) from None
        except service.ToolboxRejected as exc:
            raise ApiError(
                422, "toolbox_rejected", _mask(exc.detail, values.values())
            ) from None

    def _put_connection(
        self,
        principal: Principal,
        agent_id: str,
        spec: SourceSpec,
        values: Mapping[str, SecretStr],
        pin: str,
    ) -> tuple[Connection, str]:
        doc = spec.document
        try:
            return self.connections.sign_on_agent_owned(
                principal,
                agent_id,
                spec.name,
                host=_substitute(doc["host"], values),
                port=doc["port"],
                user=_substitute(doc["user"], values),
                password=SecretStr(_substitute(doc["password"], values)),
                fingerprint=pin,
                options=doc.get("options"),
            )
        except (ConnectionsError, VaultError) as exc:
            raise _refusal(spec.name, exc) from None

    # -- apply, step 2 -------------------------------------------------------

    def store(
        self, compiled: Compiled, prepared: Prepared, principal: Principal, surface: str
    ) -> list[SourceResult]:
        """Store the secrets, connections and rows, bind the ibmi slots to
        ``surface``, remove the dropped sources, restart the Toolbox child
        (module docs, step 2). Returns each source's status, the removed ones
        last."""
        from runtime.bindings import get_bindings_service

        lowered = compiled.v3
        assert lowered is not None
        agent_id = compiled.agent_id
        stored = {
            n: i for row in prepared.rows.values() for n, i in row.secret_ids.items()
        }
        # Every value is sealed again under the applier, who owns the
        # agent's connections from now on (the latest-applier rule).
        ids: dict[str, UUID] = {
            name: self._secrets()
            .put(
                owner_id=principal.id,
                kind=SECRET_KIND,
                name=secret_name(agent_id, name),
                value=prepared.values[name],
                secret_id=stored.get(name),
                actor=principal.name,
                via=principal.via,
            )
            .id
            for name in lowered.secrets
        }
        results: list[SourceResult] = []
        bindings = get_bindings_service()
        for name, spec in lowered.sources.items():
            signed, did = prepared.connections.get(name, (None, None))
            row = prepared.rows.get(name)
            if row is None:
                status = "created"
            elif (
                row.config != spec.document
                or row.type != spec.type
                or any(n in prepared.changed for n in spec.refs)
                or did in ("created", "updated")
            ):
                status = "updated"
            else:
                status = "unchanged"
            access = str(spec.document.get("access", "read_only"))
            try:
                connection = self.connections.put_agent_owned(
                    principal,
                    agent_id,
                    name,
                    type_=spec.type,
                    config={
                        k: v
                        for k, v in spec.document.items()
                        if k not in ("type", "access")
                    },
                    secret_ids={n: ids[n] for n in dict.fromkeys(spec.refs)},
                    access=access,
                )
            except (ConnectionsError, VaultError) as exc:
                raise _refusal(name, exc) from None
            self._upsert(
                agent_id,
                spec,
                connection,
                access if spec.engine != IBMI else connection.access,
                principal,
            )
            if signed is not None:
                bindings.bind_managed(principal, agent_id, name, connection.id, surface)
            results.append(
                SourceResult(
                    name=name,
                    type=spec.type,
                    engine=spec.engine,
                    status=status,
                    connection=None if signed is None else connection.name,
                    tools=spec.tools,
                )
            )
        for name, row in prepared.rows.items():
            if name in lowered.sources:
                continue
            # The row goes before its connection (the foreign key restricts).
            removed = self.connections.remove_agent_owned(
                agent_id, name, actor=principal
            )
            results.append(
                SourceResult(
                    name=name,
                    type=row.type,
                    engine="ibmi" if row.type == IBMI else "toolbox",
                    status="removed",
                    connection=removed[0] if removed and row.type == IBMI else None,
                    tools=[],
                )
            )
        for name in stored.keys() - set(lowered.secrets):
            self._delete_secret(stored[name], principal)
        had_toolbox = any(row.type != IBMI for row in prepared.rows.values())
        if lowered.toolbox is not None or had_toolbox:
            _toolbox().get_supervisor().restart(agent_id)
        return results

    def _upsert(
        self,
        agent_id: str,
        spec: SourceSpec,
        connection: Connection,
        access: str,
        principal: Principal,
    ) -> None:
        values = {
            "type": spec.type,
            "connection_id": connection.id,
            "access": access,
            "applied_by": principal.id,
        }
        upsert = insert(agent_sources).values(
            agent_id=agent_id, source=spec.name, **values
        )
        with self._db().begin() as db:
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=[agent_sources.c.agent_id, agent_sources.c.source],
                    set_={**values, "updated_at": func.now()},
                )
            )

    def _delete_secret(self, secret_id: UUID, actor: Principal | None) -> None:
        try:
            self._secrets().delete(
                secret_id,
                actor=None if actor is None else actor.name,
                via=None if actor is None else actor.via,
            )
        except SecretNotFound:
            pass

    # -- rollback and delete -------------------------------------------------

    def rebind(self, principal: Principal, agent_id: str, surface: str) -> None:
        """After a rollback (the sources unchanged): bind the managed slots to
        the surface of the version that now runs, and restart the child."""
        from runtime.bindings import get_bindings_service

        bindings = get_bindings_service()
        rows = self.rows(agent_id)
        for name, connection in self.connections.agent_owned(agent_id).items():
            if connection.type == IBMI:
                bindings.bind_managed(principal, agent_id, name, connection.id, surface)
        if any(row.type != IBMI for row in rows.values()):
            _toolbox().get_supervisor().restart(agent_id)

    def forget(self, agent_id: str, actor: Principal | None = None) -> None:
        """Drop an agent's sources: its rows, then its agent-owned connections
        (with their bindings), its secrets and its Toolbox child. Runs when the
        agent is deleted, and when an ixora/v2 manifest replaces an ixora/v3
        one (``actor`` is then the applier)."""
        rows = self.rows(agent_id)
        self.connections.remove_agent_owned(agent_id, actor=actor)
        for secret_id in {i for row in rows.values() for i in row.secret_ids.values()}:
            self._delete_secret(secret_id, actor)
        with self._db().begin() as db:
            db.execute(
                delete(agent_sources).where(agent_sources.c.agent_id == agent_id)
            )
        if any(row.type != IBMI for row in rows.values()):
            _toolbox().get_supervisor().stop(agent_id)

    # -- views, checks and calls ---------------------------------------------

    def views_of(
        self,
        configs: Mapping[str, Mapping[str, Any]],
        *,
        endpoints: bool = False,
    ) -> dict[str, list[SourceView]]:
        """Each agent's sources (``configs``: agent id -> the stored config
        that runs), with the agent-owned connections read in one query. With
        ``endpoints`` (the caller owns the agents or is an admin), each ibmi
        source carries its connection's host and port."""
        from app.manifest.compile import DEFINITION_KEY

        wanted = {a: c for a, c in configs.items() if definition_sources(c)}
        if not wanted:
            return {}
        managed = self.connections.agent_owned_of(wanted)
        supervisor = _toolbox().get_supervisor()
        views: dict[str, list[SourceView]] = {}
        for agent_id, config in wanted.items():
            definition = config.get(DEFINITION_KEY) or {}
            tools = source_tools(definition)
            described = _descriptions(definition)
            connections = managed.get(agent_id, {})
            rows: list[SourceView] = []
            for name, doc in definition_sources(config).items():
                connection = connections.get(name)
                ibmi = doc["type"] == IBMI
                rows.append(
                    SourceView(
                        name=name,
                        type=doc["type"],
                        engine="ibmi" if ibmi else "toolbox",
                        access=None if ibmi else doc.get("access"),
                        connection=(
                            connection.name if ibmi and connection is not None else None
                        ),
                        config=masked_config(doc),
                        secrets=_refs(doc),
                        state=(
                            ("bound" if connection is not None else "stopped")
                            if ibmi
                            else supervisor.state(agent_id)
                        ),
                        tools=[
                            SourceTool(name=t, description=described.get(t, ""))
                            for t in tools.get(name, [])
                        ],
                        error=None if ibmi else supervisor.error(agent_id),
                        endpoint=(
                            SourceEndpoint(host=connection.host, port=connection.port)
                            if endpoints
                            and ibmi
                            and connection is not None
                            and connection.host is not None
                            and connection.port is not None
                            else None
                        ),
                    )
                )
            views[agent_id] = rows
        return views

    def _env(
        self,
        agent_id: str,
        names: Iterable[str],
        purpose: str,
        principal: Principal | None = None,
    ) -> dict[str, str]:
        """The stored values of ``names`` (LookupError for one never stored),
        revealed for ``principal`` when a caller asked for them."""
        ids = {
            n: i
            for row in self.rows(agent_id).values()
            for n, i in row.secret_ids.items()
        }
        env: dict[str, str] = {}
        for name in names:
            if name not in ids:
                raise LookupError(
                    f"No stored value for {name}; apply the agent's manifest again"
                )
            env[name] = (
                self._secrets()
                .reveal(
                    ids[name],
                    purpose=purpose,
                    agent_id=agent_id,
                    actor=None if principal is None else principal.name,
                    via=None if principal is None else principal.via,
                )
                .get_secret_value()
            )
        return env

    def check(
        self, principal: Principal, agent_id: str, config: Mapping[str, Any]
    ) -> list[SourceCheck]:
        """Connect to each source now, with its stored secrets: an ibmi source
        signs on through its managed connection, a Toolbox source is loaded
        alone (``toolbox invoke``)."""
        from app.manifest.compile import DEFINITION_KEY

        service = _toolbox()
        definition = config.get(DEFINITION_KEY) or {}
        toolbox = definition.get("toolbox") or {}
        views = {
            v.name: v
            for v in self.views_of({agent_id: config}, endpoints=True).get(agent_id, [])
        }
        checks: list[SourceCheck] = []
        for name, doc in definition_sources(config).items():
            detail: str | None = None
            try:
                if doc["type"] == IBMI:
                    self.connections.check_agent_owned(principal, agent_id, name)
                else:
                    alone = {name: doc}
                    service.validate(
                        alone,
                        {
                            t: spec
                            for t, spec in (toolbox.get("tools") or {}).items()
                            if spec.get("source") == name
                        },
                        [
                            e
                            for e in toolbox.get("prebuilt") or []
                            if (e if isinstance(e, str) else e.get("source")) == name
                        ],
                        self._env(
                            agent_id, service.refs(alone), "source.check", principal
                        ),
                    )
            except (ConnectionsError, VaultError, LookupError) as exc:
                detail = str(exc)
            except service.ToolboxError as exc:
                detail = exc.detail
            checks.append(
                SourceCheck(
                    **views[name].model_dump(), ok=detail is None, detail=detail
                )
            )
        return checks

    # -- the Toolbox loader --------------------------------------------------

    def load(self, agent_id: str) -> tuple[str, dict[str, str]] | None:
        """The agent's Toolbox YAML and the secret values it references, for
        the supervisor (``toolbox.service.set_loader``); None when the version
        that runs has no Toolbox source."""
        from runtime.agents import stored_agent

        agent = stored_agent(agent_id)
        dependencies = agent.config.get("dependencies") if agent is not None else None
        spec = dependencies.get("toolbox") if isinstance(dependencies, dict) else None
        if not isinstance(spec, dict) or not spec.get("sources"):
            return None
        service = _toolbox()
        disabled = [
            row
            for row in self.rows(agent_id).values()
            if row.type != IBMI and row.owner_disabled
        ]
        if disabled:
            raise OwnerDisabled(disabled[0].owner, disabled[0].source)
        env = self._env(agent_id, service.refs(spec["sources"]), "toolbox.start")
        return service.render(spec["sources"], spec["tools"], spec["prebuilt"]), env


def diff_results(
    compiled: Compiled, previous: Mapping[str, Any] | None
) -> list[SourceResult]:
    """Each source's status on a diff, from the definitions alone (no
    secrets): ``new``, ``changed``, ``unchanged`` or ``removed``."""
    lowered = compiled.v3
    assert lowered is not None
    before: dict[str, Any] = dict((previous or {}).get("sources") or {})
    results = [
        SourceResult(
            name=name,
            type=spec.type,
            engine=spec.engine,
            status=(
                "new"
                if name not in before
                else "unchanged"
                if before[name] == spec.document
                else "changed"
            ),
            connection=None,
            tools=spec.tools,
        )
        for name, spec in lowered.sources.items()
    ]
    results += [
        SourceResult(
            name=name,
            type=str(doc.get("type")),
            engine="ibmi" if doc.get("type") == IBMI else "toolbox",
            status="removed",
            connection=None,
            tools=[],
        )
        for name, doc in before.items()
        if name not in lowered.sources
    ]
    return results


def load(agent_id: str) -> tuple[str, dict[str, str]] | None:
    """The supervisor's loader: :meth:`SourcesService.load`."""
    return get_sources_service().load(agent_id)


def forget_sources(agent_id: str) -> None:
    """:meth:`SourcesService.forget`, logged rather than raised: the delete
    it follows has already committed."""
    try:
        get_sources_service().forget(agent_id)
    except Exception:
        logger.exception("Could not forget the sources of deleted agent %r", agent_id)


@cache
def get_sources_service() -> SourcesService:
    """The process service."""
    return SourcesService()
