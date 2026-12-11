"""An ixora/v3 agent's sources: their connections (a stored one a named
source resolves to, or one agent-owned connection per inline source, of any
type, holding its document and secret ids), the inline sources' secrets, and
the Toolbox configuration the agent's child loads.

:func:`resolve_sources` resolves each named source for the applier (compile).
A named source's secrets are its connection's: apply never stores, reseals
or deletes them, and an apply never changes a named connection. An apply
that would lend the applier's personal connection to the agent's runners
needs the bundle's ``confirm_lend`` (:func:`lends_of`).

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
   source, sources the manifest dropped are removed (their row before their connection), and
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
from uuid import UUID, uuid4

from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from app.errors import ApiError
from app.manifest.schema import Bundle, Lend, SourceConnection, SourceResult
from auth.principals import Principal
from connections.service import (
    Connection,
    ConnectionsError,
    SignOnThrottled,
    InvalidConnection,
    OwnerDisabled,
    OwnerNotAdmin,
    get_connections_service,
    owner_is_admin,
    normalize_host,
)
from db.engine import get_engine
from db.tables import agent_sources, connections, principals
from toolbox.render import CLOUD_IDENTITY_TYPES, cloud_identity
from vault import Vault, VaultError, get_vault
from vault.errors import SecretNotFound

if TYPE_CHECKING:
    from app.manifest.compile import Compiled
    from toolbox.supervisor import ProcessKey, Rendered
    from app.manifest.schema import AgentManifestV3
    from app.manifest.v3 import Checked, SourceSpec

logger = logging.getLogger(__name__)

SECRET_KIND = "agent.source.secret"
IBMI = "ibmi"
# A Toolbox child's environment name of source ``i``'s ``${NAME}``
# (:func:`child_env_names`): two sources that both reference ``${PASSWORD}``
# keep their own values.
_CHILD_NAME = re.compile(r"\bIXS\d+_")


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
    # Whether the connection is the source's agent-owned one (an inline
    # source), and the connection's name and scope.
    agent_owned: bool = True
    connection_name: str = ""
    scope: str = "personal"


class SourceTool(BaseModel):
    name: str
    description: str = ""


class SourceView(BaseModel):
    """One source of an agent, as ``GET /agents/{id}/sources`` shows it
    (references only, never a secret value)."""

    name: str
    type: str
    engine: Literal["toolbox", "ibmi"]
    # The access a call runs with: the narrower of the applied access and
    # the connection's current one.
    access: str | None
    connection: SourceConnection | None
    # The connection's document (``${NAME}`` stays text, a literal
    # credential is masked for everyone but its owner) and the names of its
    # secrets; None for a caller who may not read the connection.
    document: dict[str, Any] | None
    secrets: list[str] | None
    # A Toolbox source: its child is running, stopped, or failed its last
    # start (error). An ibmi source: ready, or error when its connection is
    # gone or its owner disabled.
    state: Literal["running", "draining", "stopped", "error", "ready"]
    processes: int
    tools: list[SourceTool]
    error: str | None = None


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
    the ibmi prebuilt source the built-in tools of its reserved toolsets,
    then each source's own tools, then its prebuilt ones (as
    :func:`app.manifest.v3.check` lists them)."""
    from agents.tools.ibmi_studio_shared import RESERVED_TOOLSETS

    sources: dict[str, Any] = definition.get("sources") or {}
    ibmi: dict[str, Any] = definition.get("ibmi") or {}
    toolbox: dict[str, Any] = definition.get("toolbox") or {}
    out: dict[str, list[str]] = {name: [] for name in sources}
    prebuilt = ibmi.get("prebuilt") or {}
    if prebuilt.get("source") in out:
        out[prebuilt["source"]] += [
            tool
            for name in prebuilt.get("toolsets") or []
            for tool in RESERVED_TOOLSETS.get(name, ())
        ]
    for name, tool in (ibmi.get("tools") or {}).items():
        if tool.get("source") in out:
            out[tool["source"]].append(name)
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


def narrower(access: str, other: str) -> str:
    """The narrower of two accesses (``read_only`` or ``read_write``)."""
    return "read_write" if access == other == "read_write" else "read_only"


def is_named(doc: Mapping[str, Any]) -> bool:
    """Whether a ``dependencies.toolbox.sources`` entry names a stored
    connection (``{type, connection: <id>}``) rather than holding a document."""
    return set(doc) == {"type", "connection"}


def child_env_names(
    sources: Mapping[str, Mapping[str, Any]],
    values: Mapping[str, Mapping[str, SecretStr]],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """The sources of one Toolbox config with each ``${NAME}`` rewritten to
    ``${IXS<i>_NAME}`` (``i``: the source's index among the sorted source
    names), and the child environment those names hold (``values``: each
    source's values by name). Raises :class:`ToolboxUnavailable` when two
    child names would collide."""
    from app.manifest.v3 import REF

    rewritten: dict[str, dict[str, Any]] = {}
    env: dict[str, str] = {}
    for index, name in enumerate(sorted(sources)):
        own = values.get(name, {})

        def child(match: re.Match[str], index: int = index, own: Any = own) -> str:
            ref = match.group(1)
            if ref not in own:
                raise LookupError(
                    f"No stored value for {ref}; apply the agent's manifest again"
                )
            key = f"IXS{index}_{ref}"
            if key in env and env[key] != own[ref].get_secret_value():
                raise _toolbox().ToolboxUnavailable(
                    f"Two sources map to the child variable for ${{{ref}}}"
                )
            env[key] = own[ref].get_secret_value()
            return "${" + key + "}"

        def walk(value: Any) -> Any:
            if isinstance(value, str):
                return REF.sub(child, value)
            if isinstance(value, Mapping):
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value

        rewritten[name] = walk(dict(sources[name]))
    return rewritten, env


def original_names(text: str) -> str:
    """``text`` (a Toolbox message) with each child name back to the
    ``${NAME}`` the source wrote."""
    return _CHILD_NAME.sub("", text)


def _descriptions(definition: Mapping[str, Any]) -> dict[str, str]:
    """Each tool's description: the IBM i built-ins, the manifest's own tools,
    and every prebuilt tool of the definition's source types."""
    from agents.tools.ibmi_studio_shared import _IBMI_TOOLS

    found = {t["name"]: str(t.get("description") or "") for t in _IBMI_TOOLS}
    ibmi: dict[str, Any] = definition.get("ibmi") or {}
    toolbox: dict[str, Any] = definition.get("toolbox") or {}
    for spec in [
        *(ibmi.get("tools") or {}).items(),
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
    """A source document for someone who may not read its literal
    credentials: ``***`` in place of each credential written as literal text
    (:func:`app.manifest.v3.credential_literals`), of each value in a URL's
    query string, and of each ``queryParams`` value of a type whose
    parameters are not SQL driver options (:data:`_DRIVER_PARAM_TYPES`),
    where a key name does not say what a value is. ``${NAME}`` references
    stay."""
    from app.manifest.v3 import REF, credential_key, credential_text, mask_url_password

    every_param = doc.get("type") not in _DRIVER_PARAM_TYPES

    def walk(value: Any, key: str | None, parent: str | None) -> Any:
        if isinstance(value, Mapping):
            return {
                k: walk(v, k if isinstance(k, str) else None, key)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(v, None, None) for v in value]
        # A boolean or the text true or false is never a credential; a
        # number is one where its text would be (credential_text).
        text = credential_text(value)
        if text and not REF.fullmatch(text):
            if (
                key is not None and credential_key(key, parent) and not REF.search(text)
            ) or (every_param and parent == "queryParams"):
                return "***"
        if isinstance(value, str):
            return _mask_query(mask_url_password(value))
        return value

    return dict(walk(doc, None, None))


# Source types whose ``queryParams`` are the SQL driver's connection options
# (``sslmode``, ``timeout``), shown unmasked unless the key names a
# credential.
_DRIVER_PARAM_TYPES = frozenset({"postgres", "mysql", "sqlite"})


def _mask_query(value: str) -> str:
    """``value`` with each value in a URL's query string that is not a
    ``${NAME}`` reference as ``***``."""
    from app.manifest.v3 import REF

    if "://" not in value or "?" not in value:
        return value
    head, _, rest = value.partition("?")
    query, hash_, fragment = rest.partition("#")
    pairs = []
    for pair in query.split("&"):
        name, eq, item = pair.partition("=")
        masked = eq and item and not REF.fullmatch(item)
        pairs.append(f"{name}=***" if masked else pair)
    return f"{head}?{'&'.join(pairs)}{hash_}{fragment}"


# A host name: dot-separated labels, an optional trailing dot. Anything else
# (a comma-separated list, a port, a path, user info, whitespace) is refused.
_HOST_NAME = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?")
# Source fields that hold a URL, and fields that hold ``host:port`` addresses
# (a string or a list), whose host is checked like ``host``.
_URL_KEYS = frozenset(
    {
        "uri",
        "url",
        "baseUrl",
        "base_url",
        "apiEndpoint",
        "dgraphUrl",
        "connectionString",
    }
)
_ADDRESS_KEYS = frozenset({"address", "addresses", "hosts"})
# Connection parameters that name another host than ``host`` (pgx reads a
# query parameter over the URL's host).
_TARGET_PARAMS = frozenset({"host", "hostaddr", "service", "servicefile"})
# Oracle fields that connect where Ixora cannot check (a tnsnames.ora entry,
# its directory, a wallet's directory), and read the instance's own files:
# their presence alone is refused.
_TARGET_FIELDS = frozenset({"tnsAlias", "tnsAdmin", "walletLocation"})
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


def _looked_up(names: Iterable[str]) -> set[_Address]:
    """The addresses ``names`` resolve to, each looked up at once (one that
    does not resolve, or not in time, is skipped)."""
    from concurrent.futures import ThreadPoolExecutor, wait

    names = sorted(set(names))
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


def _gateway_addresses() -> set[_Address]:
    """The container host's gateway: this container's default-route gateway
    and the addresses of the names Docker and Podman give the host."""
    from toolkits.ssrf import GATEWAY_HOSTS, gateway_address

    gateway = gateway_address()
    return _looked_up(GATEWAY_HOSTS) | (set() if gateway is None else {gateway})


def _stack_addresses() -> set[_Address]:
    """The addresses of this stack's own services, of this container and of
    the container host's gateway."""
    from toolkits.ssrf import _stack_hosts

    return _looked_up({*_stack_hosts(), socket.gethostname()}) | _gateway_addresses()


_NOT_ONE_HOST = "is not a single host name or IP address"
_GATEWAY = "is the container host's gateway, which reaches this instance's own services"


def _host_refusal(host: str, person: str) -> str | None:
    """Why a non-admin's source may not connect to ``host``, else None: it is
    not one host name or IP address, it does not resolve, or an address it
    resolves to is loopback, unspecified, link-local, the container host's
    gateway, or one of this stack's own services or of this container."""
    name = host.strip()
    bracketed = name.startswith("[") and name.endswith("]")
    if bracketed:
        name = name[1:-1]
    try:
        ipaddress.ip_address(name)
    except ValueError:
        if bracketed or not _HOST_NAME.fullmatch(name):
            return _NOT_ONE_HOST
    name = name.lower().rstrip(".")
    from toolkits.ssrf import GATEWAY_HOSTS, _carried, _stack_hosts

    if name in GATEWAY_HOSTS:
        return _GATEWAY
    if name in _stack_hosts():
        return "is this instance's own service"
    try:
        addresses = _addresses(name, person)
    except LookupError:
        return "does not resolve"
    gateway = _gateway_addresses()
    internal = _stack_addresses()
    for address in addresses:
        for ip in _carried(address):
            if ip.is_loopback or ip.is_unspecified or ip.is_link_local:
                return f"resolves to {ip}, a loopback or local address"
            if ip in gateway:
                return _GATEWAY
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
    one that signs in as the instance's own cloud identity
    (``toolbox.render.cloud_identity``) unless they are an admin (403
    ``source_admin_only``), and, for a non-admin or on an instance
    connection, one that would connect to this stack itself (400
    ``source_host_refused``). An ``ibmi`` document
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
    cloud = cloud_identity(type_, document)
    if cloud is not None and not principal.is_admin:
        subject = "This type" if type_ in CLOUD_IDENTITY_TYPES else "It"
        raise ApiError(
            403,
            "source_admin_only",
            f"{where}: only an admin may declare {cloud}. {subject} "
            "signs in as the instance's own cloud identity, not as a login the "
            "source names.",
        )
    if principal.is_admin and scope != "instance":
        return
    _refuse_internal(where, document, values or {}, str(principal.id), scope)


def check_applier(compiled: Compiled, principal: Principal) -> None:
    """:func:`check_document` of each inline source of a manifest (an
    agent-owned connection: personal), before its values are known. A named
    source's connection was checked when it was stored."""
    lowered = compiled.v3
    for name, spec in lowered.sources.items():
        if not spec.inline:
            continue
        check_document(
            spec.type, spec.document, principal, "personal", where=f"sources.{name}"
        )


def _targets(doc: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """The fields of a source document that name where it connects:
    ``host``, a URL field, each address, and an Oracle field or a connection
    parameter that names a host (whose presence alone is refused)."""
    found: list[tuple[str, Any]] = []
    if "host" in doc:
        found.append(("host", doc["host"]))
    found += [(k, None) for k in doc if k in _TARGET_FIELDS]
    for key, value in doc.items():
        if key in _URL_KEYS or key in _ADDRESS_KEYS:
            values = value if isinstance(value, list) else [value]
            found += [(key, v) for v in values]
    params = doc.get("queryParams")
    if params is None:
        return found
    if not isinstance(params, Mapping):
        raise ApiError(
            400,
            "source_host_refused",
            "queryParams: must be a mapping of parameter names to strings.",
        )
    found += [
        (f"queryParams.{k}", None)
        for k in params
        if not isinstance(k, str) or k.lower() in _TARGET_PARAMS
    ]
    return found


def _refuse_internal(
    where: str,
    doc: Mapping[str, Any],
    values: Mapping[str, SecretStr],
    person: str,
    scope: str,
) -> None:
    """Refuse (400 ``source_host_refused``) a document whose host, URL or
    address is not one host, does not resolve, or reaches this stack itself
    or a loopback or local address (:func:`_host_refusal`), and one whose
    ``queryParams`` names another host. A field that holds a reference
    without a value yet is skipped. The message names the rule of
    ``scope``: an instance connection may not connect there, whoever adds
    it; a personal one may only when an admin declares it."""
    from app.manifest.v3 import REF

    rule = (
        "an instance connection may not connect there"
        if scope == "instance"
        else "only an admin may declare a source there"
    )
    for field_name, raw in _targets(doc):
        at = f"{where}.{field_name}"
        if raw is None and field_name in _TARGET_FIELDS:
            raise ApiError(
                400,
                "source_host_refused",
                f"{at}: names where the source connects, or reads a file of the "
                "instance, which Ixora cannot check"
                + (
                    "; an instance connection may not set it."
                    if scope == "instance"
                    else "; only an admin may set it."
                ),
            )
        if raw is None:
            raise ApiError(
                400,
                "source_host_refused",
                f"{at}: a connection parameter may not name a host"
                + (
                    " on an instance connection."
                    if scope == "instance"
                    else "; only an admin may set it."
                )
                + " Put the host in host.",
            )
        reason: str | None
        shown: str | None = None
        host: str | None = None
        if not isinstance(raw, str):
            reason = _NOT_ONE_HOST
        else:
            text = raw
            if REF.search(text):
                if not all(n in values for n in REF.findall(text)):
                    continue
                # The values serve the check alone.
                text = _substitute(text, values)
            host = text if field_name == "host" else _endpoint_host(text)
            reason = (
                "has no host to check" if host is None else _host_refusal(host, person)
            )
            shown = _shown_host(field_name, raw, host, values)
        if reason is not None:
            # The message never shows the field's value, only a host that a
            # strict parse of the field as written produced. A host it may
            # not show keeps the reason, without the address it resolved to.
            if shown is not None:
                said = f"{shown!r} {reason}"
            elif host is None or reason == _NOT_ONE_HOST:
                said = "has no single host that can be checked"
            else:
                said = "the host it names " + re.sub(
                    r"^resolves to \S+, ", "resolves to ", reason
                )
            raise ApiError(400, "source_host_refused", f"{at}: {said}; {rule}.")


_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")


def _shown_host(
    field_name: str,
    raw: str,
    checked: str | None,
    values: Mapping[str, SecretStr],
) -> str | None:
    """The host a refusal of the field ``raw`` may show, else None.

    It is the host part a strict parse of ``raw`` as written produced (a
    port dropped): one host name, one IP address, or one whole ``${NAME}``
    reference, and, its reference resolved, the very host the check read
    (``checked``). Anything else shows no host: a ``key=value`` string,
    whitespace, a user info or path that holds a reserved character
    (``@``, ``/``, ``?``, ``#``, ``=``, ``;``), a list of hosts."""
    from app.manifest.v3 import REF

    text = raw.strip()
    if not text or any(c.isspace() for c in text):
        return None
    scheme, sep, rest = text.partition("://")
    if sep:
        if not _SCHEME.fullmatch(scheme):
            return None
        cut = min([rest.find(c) for c in "/?#" if c in rest], default=len(rest))
        authority, tail = rest[:cut], rest[cut:]
        user, _, authority = authority.rpartition("@")
        if "@" in tail or "@" in user or user.count(":") > 1:
            return None
        if any(c in user + authority for c in "=;,"):
            return None
    elif any(c in text for c in "=;,/?#@"):
        return None
    else:
        authority = text
    if _is_ip(authority) and field_name == "host":
        host, port = authority, ""
    elif authority.startswith("["):
        end = authority.find("]") + 1
        host, port = authority[:end], authority[end:]
        if not end or not _is_ip(host[1:-1], v6=True):
            return None
    else:
        host, colon, digits = authority.partition(":")
        port = colon + digits
        if not (REF.fullmatch(host) or _is_ip(host) or _HOST_NAME.fullmatch(host)):
            return None
    if port and not re.fullmatch(r":\d{1,5}", port):
        return None
    if checked is None or checked.strip() != _substitute(host, values):
        return None
    return host


def _is_ip(text: str, *, v6: bool = False) -> bool:
    """``text`` is one IP address (an IPv6 one when ``v6``), no zone."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return "%" not in text and (not v6 or address.version == 6)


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
    # Inline source -> the id of its agent-owned connection (an existing
    # one, or the id store creates it with).
    ids: dict[str, UUID] = field(default_factory=dict)

    def fill(self, compiled: Compiled) -> None:
        """Write each inline source's connection id into the version's
        ``dependencies.sources`` before it is written (the definition, and
        so the digest, does not hold it)."""
        sources = compiled.config.get("dependencies", {}).get("sources", {})
        for name, connection_id in self.ids.items():
            if name in sources:
                sources[name]["connection"] = str(connection_id)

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
                connections.c.agent_id.label("connection_agent"),
                connections.c.name.label("connection_name"),
                connections.c.scope.label("connection_scope"),
                principals.c.name.label("owner"),
                principals.c.disabled_at,
            )
            .join(connections, connections.c.id == agent_sources.c.connection_id)
            .join(principals, principals.c.id == connections.c.owner_id)
            .where(agent_sources.c.agent_id.in_(wanted))
        )
        with self._db().connect() as db:
            for row in db.execute(query):
                agent_owned = row.connection_agent is not None
                if agent_owned:
                    document = {"type": row.type, **dict(row.config)}
                    if row.type != IBMI:
                        document["access"] = row.connection_access
                else:  # as the definition records a named source
                    document = {
                        "type": row.type,
                        "connection": row.connection_name,
                        "connection_id": str(row.connection_id),
                        "scope": row.connection_scope,
                        "owner": row.owner,
                        "access": row.access,
                    }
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
                    agent_owned=agent_owned,
                    connection_name=row.connection_name,
                    scope=row.connection_scope,
                )
        return found

    @staticmethod
    def _stored(rows: Mapping[str, SourceRow]) -> dict[str, UUID]:
        """The secret ids the agent's inline sources hold, by name (a named
        connection's secrets are never the agent's)."""
        return {
            n: i
            for row in rows.values()
            if row.agent_owned
            for n, i in row.secret_ids.items()
        }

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
        stored = self._stored(rows)
        values, changed = self._values(agent_id, lowered, bundle, stored, principal)
        self._require_resent(agent_id, lowered, bundle, rows, changed)
        self._check_values(lowered, values)
        for name, spec in lowered.sources.items():
            if not spec.inline:
                continue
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
            self._validate_toolbox(lowered, values, principal)
        for name, spec in lowered.sources.items():
            if spec.engine == IBMI and spec.connection is not None:
                try:  # a named IBM i connection signs on before the write
                    self.connections.check_source(principal, spec.connection.id)
                except (ConnectionsError, VaultError) as exc:
                    raise _refusal(name, exc) from None
        prepared = Prepared(agent_id, values, changed, rows)
        owned = self.connections.agent_owned(agent_id)
        try:
            for name, spec in lowered.sources.items():
                if not spec.inline:
                    continue
                if spec.engine == IBMI:
                    prepared.connections[name] = self._put_connection(
                        principal, agent_id, spec, values, pins[name]
                    )
                    prepared.ids[name] = prepared.connections[name][0].id
                else:
                    current = owned.get(name)
                    prepared.ids[name] = uuid4() if current is None else current.id
        except BaseException:
            prepared.discard()
            raise
        return prepared

    def _values(
        self,
        agent_id: str,
        lowered: Checked,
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
        lowered: Checked,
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

    def _check_values(self, lowered: Checked, values: Mapping[str, SecretStr]) -> None:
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
        lowered: Checked,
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
            if spec.engine != IBMI or not spec.inline:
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
        self,
        lowered: Checked,
        values: Mapping[str, SecretStr],
        principal: Principal,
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
        documents: dict[str, dict[str, Any]] = {}
        own: dict[str, dict[str, SecretStr]] = {}
        for name, doc in lowered.toolbox["sources"].items():
            if is_named(doc):
                spec = lowered.sources[name]
                assert spec.connection is not None
                connection, found = self.connections.source_values(
                    spec.connection.id, purpose="agent.apply", actor=principal
                )
                documents[name] = _named_document(connection, spec.access)
                own[name] = found
            else:
                documents[name] = doc
                own[name] = {n: values[n] for n in _refs(doc)}
        # An inline source's values come from the applier, so loading the
        # inline sources alone is one of their sign-ons, held and counted as
        # a connection's is. The whole configuration (tools, prebuilt entries
        # and named sources) is loaded after it, uncounted.
        inline = [n for n, d in lowered.toolbox["sources"].items() if not is_named(d)]
        if inline:
            try:
                with self.connections.toolbox_sign_on(principal):
                    self._validate_documents(
                        lowered,
                        {n: documents[n] for n in inline},
                        {n: own[n] for n in inline},
                        sources_only=True,
                    )
            except SignOnThrottled as exc:
                from connections.router import _refusal as connection_refusal

                raise connection_refusal(exc) from None
        self._validate_documents(lowered, documents, own)

    @staticmethod
    def _validate_documents(
        lowered: Checked,
        documents: dict[str, dict[str, Any]],
        own: dict[str, dict[str, SecretStr]],
        *,
        sources_only: bool = False,
    ) -> None:
        service = _toolbox()
        assert lowered.toolbox is not None
        tools = {} if sources_only else lowered.toolbox["tools"]
        prebuilt = [] if sources_only else lowered.toolbox["prebuilt"]
        try:
            rendered, env = child_env_names(documents, own)
            service.validate(rendered, tools, prebuilt, env)
        except service.ToolboxNotInstalled as exc:
            raise ApiError(501, "toolbox_not_installed", exc.detail) from None
        except service.ToolboxRejected as exc:
            shown = [v for found in own.values() for v in found.values()]
            raise ApiError(
                422, "toolbox_rejected", original_names(_mask(exc.detail, shown))
            ) from None
        except service.ToolboxUnavailable as exc:
            raise ApiError(502, "toolbox_unavailable", exc.detail) from None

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
        self, compiled: Compiled, prepared: Prepared, principal: Principal
    ) -> list[SourceResult]:
        """Store the secrets, connections and rows, remove the dropped sources, restart the Toolbox child
        (module docs, step 2). A named source's row points at its stored
        connection; when it was inline before, its agent-owned connection is
        deleted once the row no longer holds it. Returns each source's
        status, the removed ones last."""
        lowered = compiled.v3
        agent_id = compiled.agent_id
        stored = self._stored(prepared.rows)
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
        replaced: list[str] = []  # inline sources that are named now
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
            if spec.connection is not None:
                connection = spec.connection
                if row is not None and row.agent_owned:
                    replaced.append(name)
            else:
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
                        access=spec.access,
                        connection_id=prepared.ids.get(name),
                    )
                except (ConnectionsError, VaultError) as exc:
                    raise _refusal(name, exc) from None
            self._upsert(agent_id, spec, connection, spec.access, principal)
            results.append(_result(spec, status, connection))
        for name in replaced:
            # The row holds the named connection now (the foreign key
            # restricts): the agent-owned one and its own secrets go.
            self.connections.remove_agent_owned(agent_id, name, actor=principal)
        for name, row in prepared.rows.items():
            if name in lowered.sources:
                continue
            if row.agent_owned:
                # The row goes before its connection (the foreign key restricts).
                self.connections.remove_agent_owned(agent_id, name, actor=principal)
            else:  # a named connection stays
                self._drop_row(agent_id, name)
            results.append(
                SourceResult(
                    name=name,
                    type=row.type,
                    engine="ibmi" if row.type == IBMI else "toolbox",
                    status="removed",
                    connection=None,
                    access=None,
                    enforced_by="statement_gate" if row.type == IBMI else "grants",
                    tools=[],
                )
            )
        for name in stored.keys() - set(lowered.secrets):
            self._delete_secret(stored[name], principal)
        had_toolbox = any(row.type != IBMI for row in prepared.rows.values())
        if lowered.toolbox is not None or had_toolbox:
            drain_agent(agent_id)
        return results

    def _drop_row(self, agent_id: str, source: str) -> None:
        with self._db().begin() as db:
            db.execute(
                delete(agent_sources).where(
                    agent_sources.c.agent_id == agent_id,
                    agent_sources.c.source == source,
                )
            )

    def _upsert(
        self,
        agent_id: str,
        spec: SourceSpec | _Mapped,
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

    def rollback_check(
        self,
        principal: Principal,
        agent_id: str,
        target: Mapping[str, Any],
        now: Mapping[str, Any] | None,
        confirm_lend: Iterable[str],
    ) -> None:
        """Refuse making the stored config ``target`` current over ``now``
        (rules 2 to 4 of a rollback; the caller is the agent's owner or an
        admin): 409 ``sources_changed`` when a named source's connection is
        gone or has another type, or an inline source's document or secret
        names differ from the current one's; 403 ``connection_not_owned``
        for another person's personal connection that the agent does not
        hold now; 409 ``lend_confirmation_required`` for the caller's own
        that is not confirmed."""
        from toolbox.runtime import needs_apply, needs_apply_refusal

        if needs_apply(target):
            raise needs_apply_refusal(agent_id)
        mapping = _mapping(target)
        wanted = definition_sources(target)
        current = definition_sources(now or {})
        rows = self.rows(agent_id)
        held = {row.connection_id for row in rows.values()}
        named = {
            n: UUID(str(m["connection"]))
            for n, m in mapping.items()
            if not m.get("inline")
        }
        found = self.connections.by_ids(named.values())
        lends: list[Lend] = []
        for name, entry in mapping.items():
            if entry.get("inline"):
                if current.get(name) != wanted.get(name) or (
                    name in rows and not rows[name].agent_owned
                ):
                    raise _rollback_changed(agent_id, name, "its settings differ")
                continue
            connection = found.get(named[name])
            if connection is None or connection.type != entry.get("type"):
                raise _rollback_changed(
                    agent_id,
                    name,
                    "its connection was removed"
                    if connection is None
                    else f"its connection is a {connection.type} connection now",
                )
            if connection.scope != "personal" or connection.id in held:
                continue
            if connection.owner_id != principal.id:
                raise ApiError(
                    403,
                    "connection_not_owned",
                    f"Version of {agent_id} runs source {name} on "
                    f"{connection.owner}'s personal connection {connection.name}, "
                    "which the agent does not use now; only its owner can make "
                    "that version current.",
                )
            lends.append(_lend(agent_id, name, connection))
        refuse_unconfirmed(agent_id, lends, confirm_lend)

    def restore(
        self,
        principal: Principal,
        agent_id: str,
        config: Mapping[str, Any],
    ) -> None:
        """After a rollback (:meth:`rollback_check` passed): the agent's rows
        point at the connections of the version that runs now, an inline source the
        version no longer has loses its agent-owned connection, and the
        Toolbox child restarts."""
        mapping = _mapping(config)
        rows = self.rows(agent_id)
        found = self.connections.by_ids(
            UUID(str(m["connection"])) for m in mapping.values() if not m.get("inline")
        )
        owned = self.connections.agent_owned(agent_id)
        for name, entry in mapping.items():
            connection = (
                owned.get(name)
                if entry.get("inline")
                else found.get(UUID(str(entry["connection"])))
            )
            if connection is None:  # rollback_check refuses this
                continue
            self._upsert(
                agent_id,
                _Mapped(name, str(entry["type"])),
                connection,
                str(entry["access"]),
                principal,
            )
        for name, row in rows.items():
            if name in mapping and mapping[name].get("inline"):
                continue
            if row.agent_owned:
                self.connections.remove_agent_owned(agent_id, name, actor=principal)
            elif name not in mapping:
                self._drop_row(agent_id, name)
        if any(row.type != IBMI for row in rows.values()) or any(
            m.get("type") != IBMI for m in mapping.values()
        ):
            drain_agent(agent_id)

    def forget(self, agent_id: str, actor: Principal | None = None) -> None:
        """Drop an agent's sources: its rows, then its agent-owned connections
        and its secrets; its Toolbox processes drain. A named connection
        stays. Runs when the agent is deleted."""
        rows = self.rows(agent_id)
        self.connections.remove_agent_owned(agent_id, actor=actor)
        for secret_id in set(self._stored(rows).values()):
            self._delete_secret(secret_id, actor)
        with self._db().begin() as db:
            db.execute(
                delete(agent_sources).where(agent_sources.c.agent_id == agent_id)
            )
        if any(row.type != IBMI for row in rows.values()):
            drain_agent(agent_id)

    # -- views, checks and calls ---------------------------------------------

    def views_of(
        self,
        configs: Mapping[str, Mapping[str, Any]],
        principal: Principal,
    ) -> dict[str, list[SourceView]]:
        """Each agent's sources (``configs``: agent id -> the stored config
        that runs), with their rows and connections read in one query each.
        A connection's document and secret names are shown to whoever may
        read it (an instance one to everyone, a personal or agent-owned one
        to its owner, every one to an admin); a literal credential in it
        only to its owner (an admin, for an instance one)."""
        from app.manifest.compile import DEFINITION_KEY
        from connections.router import _reads_literals

        wanted = {a: c for a, c in configs.items() if definition_sources(c)}
        if not wanted:
            return {}
        rows = self.rows_of(wanted)
        found = self.connections.by_ids(
            {row.connection_id for agent in rows.values() for row in agent.values()}
        )
        supervisor = _toolbox().get_supervisor()
        views: dict[str, list[SourceView]] = {}
        running = {
            agent_id: supervisor.state(
                lambda key, a=agent_id: (
                    key.agent_id == a and key.kind in ("agent", "override")
                )
            )
            for agent_id in wanted
        }
        for agent_id, config in wanted.items():
            definition = config.get(DEFINITION_KEY) or {}
            tools = source_tools(definition)
            described = _descriptions(definition)
            mapping = _mapping(config)
            out: list[SourceView] = []
            for name, doc in definition_sources(config).items():
                ibmi = doc["type"] == IBMI
                row = rows.get(agent_id, {}).get(name)
                connection = None if row is None else found.get(row.connection_id)
                applied = (mapping.get(name) or {}).get("access") or (
                    None if row is None else row.access
                )
                if ibmi:
                    ready = connection is not None and not (
                        row is not None and row.owner_disabled
                    )
                    state: Any = "ready" if ready else "error"
                    processes = 0
                else:
                    state, processes, failure = running[agent_id]
                out.append(
                    SourceView(
                        name=name,
                        type=doc["type"],
                        engine="ibmi" if ibmi else "toolbox",
                        access=(
                            applied
                            if connection is None or applied is None
                            else narrower(applied, connection.access)
                        ),
                        connection=(
                            None if connection is None else _connection(connection)
                        ),
                        document=(
                            None
                            if connection is None
                            or not _may_read(connection, principal)
                            else (
                                connection.document()
                                if _reads_literals(connection, principal)
                                else masked_config(connection.document())
                            )
                        ),
                        secrets=(
                            None
                            if connection is None
                            or not _may_read(connection, principal)
                            else connection.secret_names()
                        ),
                        state=state,
                        processes=processes,
                        tools=[
                            SourceTool(name=t, description=described.get(t, ""))
                            for t in tools.get(name, [])
                        ],
                        error=(None if ibmi else failure),
                    )
                )
            views[agent_id] = out
        return views

    def _env(
        self,
        agent_id: str,
        names: Iterable[str],
        purpose: str,
        principal: Principal | None = None,
    ) -> dict[str, SecretStr]:
        """The stored values of the inline sources' ``names`` (LookupError for
        one never stored), revealed for ``principal`` when a caller asked for
        them."""
        ids = self._stored(self.rows(agent_id))
        env: dict[str, SecretStr] = {}
        for name in names:
            if name not in ids:
                raise LookupError(
                    f"No stored value for {name}; apply the agent's manifest again"
                )
            env[name] = self._secrets().reveal(
                ids[name],
                purpose=purpose,
                agent_id=agent_id,
                actor=None if principal is None else principal.name,
                via=None if principal is None else principal.via,
            )
        return env

    def _documents(
        self,
        agent_id: str,
        sources: Mapping[str, Mapping[str, Any]],
        purpose: str,
        principal: Principal | None = None,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """``dependencies.toolbox.sources`` (or some of them) rendered for one
        Toolbox config: a named source from its connection, at the narrower
        of its applied access and the connection's, and every ``${NAME}``
        under its child name (:func:`child_env_names`), with the environment
        that holds the values."""
        rows = self.rows(agent_id)
        documents: dict[str, dict[str, Any]] = {}
        own: dict[str, dict[str, SecretStr]] = {}
        inline: dict[str, SecretStr] | None = None
        for name, doc in sources.items():
            if is_named(doc):
                row = rows.get(name)
                if row is None:
                    raise LookupError(
                        f"Source {name} has no connection; apply the agent's "
                        "manifest again"
                    )
                connection, own[name] = self.connections.source_values(
                    row.connection_id, purpose=purpose, actor=principal
                )
                documents[name] = _named_document(connection, row.access)
            else:
                if inline is None:
                    inline = self._env(
                        agent_id,
                        _toolbox().refs(
                            {n: d for n, d in sources.items() if not is_named(d)}
                        ),
                        purpose,
                        principal,
                    )
                documents[name] = dict(doc)
                own[name] = {n: inline[n] for n in _refs(doc)}
        return child_env_names(documents, own)

    def check(
        self, principal: Principal, agent_id: str, config: Mapping[str, Any]
    ) -> list[SourceCheck]:
        """Connect to each source now: a named source signs on through its
        connection (the connection's own check), an inline ibmi source
        through its agent-owned connection, and an inline Toolbox source is
        loaded alone with its stored secrets (``toolbox invoke``)."""
        from app.manifest.compile import DEFINITION_KEY

        service = _toolbox()
        definition = config.get(DEFINITION_KEY) or {}
        toolbox = definition.get("toolbox") or {}
        marker = (config.get("dependencies") or {}).get("toolbox") or {}
        mapping = _mapping(config)
        views = {
            v.name: v
            for v in self.views_of({agent_id: config}, principal).get(agent_id, [])
        }
        rows = self.rows(agent_id)
        checks: list[SourceCheck] = []
        for name, doc in definition_sources(config).items():
            detail: str | None = None
            try:
                row = rows.get(name)
                if not (mapping.get(name) or {}).get("inline", True):
                    if row is None:
                        raise LookupError(
                            f"Source {name} has no connection; apply the agent's "
                            "manifest again"
                        )
                    self.connections.check_source(principal, row.connection_id)
                elif doc["type"] == IBMI:
                    self.connections.check_agent_owned(principal, agent_id, name)
                else:
                    alone = {name: (marker.get("sources") or {}).get(name, doc)}
                    rendered, env = self._documents(
                        agent_id, alone, "source.check", principal
                    )
                    # Its values are the agent's own: one sign-on of the
                    # caller, held and counted as a connection's check is.
                    with self.connections.toolbox_sign_on(principal):
                        service.validate(
                            rendered,
                            {
                                t: spec
                                for t, spec in (toolbox.get("tools") or {}).items()
                                if spec.get("source") == name
                            },
                            [
                                e
                                for e in toolbox.get("prebuilt") or []
                                if (e if isinstance(e, str) else e.get("source"))
                                == name
                            ],
                            env,
                        )
            except (ConnectionsError, VaultError, LookupError) as exc:
                detail = str(exc)
            except ApiError as exc:
                detail = exc.detail
            except service.ToolboxError as exc:
                detail = original_names(exc.detail)
            checks.append(
                SourceCheck(
                    **views[name].model_dump(), ok=detail is None, detail=detail
                )
            )
        return checks

    # -- the Toolbox loader --------------------------------------------------

    def load(
        self,
        key: ProcessKey,
        actor: Any = None,
        run_id: str | None = None,
        *,
        tools: Mapping[str, Any] | None = None,
    ) -> Rendered:
        """The Toolbox YAML, secret values and audit fields of one process
        (the supervisor's loader, ``toolbox.service.set_loader``): every
        source rendered from its connection row (an inline source's from its
        agent-owned connection), at the version of the key for an agent or
        override process. Each value revealed is audited with purpose
        ``toolbox.start``, ``via`` the key's kind and ``actor``, who started
        it. Raises :class:`OwnerDisabled` for a personal or agent-owned
        connection whose owner is disabled, so no process starts on that
        owner's secrets, and :class:`OwnerNotAdmin` for one that signs in as
        the instance's own cloud identity whose owner is not an admin (one
        stored before that rule, or by an admin since made a member). ``tools`` are the tools of a ``tool`` process (an
        explore ``tool`` call)."""
        service = _toolbox()
        documents: dict[str, dict[str, Any]] = {}
        values: dict[str, dict[str, SecretStr]] = {}
        audit: dict[str, Any] = {}
        own_tools: Mapping[str, Any] = tools or {}
        prebuilt: list[Any] = []
        mapping: dict[str, dict[str, Any]] = {}
        if key.kind in ("agent", "override"):
            from db.session import get_postgres_db

            row = get_postgres_db().get_config(str(key.agent_id), version=key.version)
            config = (row or {}).get("config") or {}
            spec = (config.get("dependencies") or {}).get("toolbox")
            if not isinstance(spec, dict) or not spec.get("sources"):
                raise LookupError(
                    f"Version {key.version} of {key.agent_id} has no Toolbox source"
                )
            own_tools, prebuilt = spec["tools"], spec["prebuilt"]
            mapping = _mapping(config)
        # Every row is checked before any value is revealed.
        rows = self.connections.by_ids(UUID(c) for _, c, _ in key.sources)
        for source, connection_id, version in key.sources:
            row = rows.get(UUID(connection_id))
            if row is None:
                raise LookupError(f"The connection of source {source} is gone")
            if row.scope != "instance" and row.owner_disabled:
                raise OwnerDisabled(row.owner, row.name)
            if (
                row.scope != "instance"
                and cloud_identity(row.type, row.config) is not None
                and not owner_is_admin(row.owner)
            ):
                raise OwnerNotAdmin(row.owner, row.name)
            if row.credential_version != version:
                raise LookupError(
                    f"Connection {row.name} changed while the process started; "
                    "try again"
                )
        for source, connection_id, _ in key.sources:
            connection, own = self.connections.source_values(
                UUID(connection_id),
                purpose="toolbox.start",
                actor=actor,
                via=key.kind,
                agent_id=key.agent_id,
                run_id=run_id,
            )
            access = (mapping.get(source) or {}).get("access") or connection.access
            documents[source] = _named_document(connection, str(access))
            values[source] = own
            audit[source] = service.SourceAudit(
                connection.name, str(connection.id), ran_as(connection)
            )
        if key.kind == "explore":
            prebuilt = [explore_prebuilt(name, doc) for name, doc in documents.items()]
            prebuilt = [entry for entry in prebuilt if entry is not None]

        sources, env = child_env_names(documents, values)
        return service.Rendered(
            service.render(sources, dict(own_tools), prebuilt),
            env,
            audit,
            service.literals(documents),
        )

    def agent_key(
        self,
        agent_id: str,
        version: int | None,
        config: Mapping[str, Any],
        overrides: Mapping[str, UUID] | None = None,
    ) -> ProcessKey | None:
        """The process key of a run of ``agent_id`` at ``version`` (its
        stored ``config``): each Toolbox source on its connection, or on the
        one ``overrides`` names (an ``override`` key); None when the version
        has no Toolbox source. A source whose connection is gone raises
        :class:`runtime.resolve.SourceConnectionGone`."""
        from runtime.resolve import SourceConnectionGone

        spec = (config.get("dependencies") or {}).get("toolbox")
        names = sorted(
            name
            for name, doc in ((spec or {}).get("sources") or {}).items()
            if isinstance(doc, dict) and doc.get("type") != IBMI
        )
        if not names:
            return None
        mapping = _mapping(config)
        overridden = {n: c for n, c in (overrides or {}).items() if n in names}
        ids: dict[str, UUID] = {}
        for name in names:
            chosen = overridden.get(name) or (mapping.get(name) or {}).get("connection")
            if not chosen:
                raise SourceConnectionGone(agent_id, name)
            ids[name] = UUID(str(chosen))
        found = self.connections.by_ids(ids.values())
        sources = []
        for name in names:
            connection = found.get(ids[name])
            if connection is None:
                raise SourceConnectionGone(agent_id, name)
            sources.append((name, str(connection.id), connection.credential_version))
        return _toolbox().ProcessKey(
            "override" if overridden else "agent", agent_id, version, tuple(sources)
        )

    def explore_key(self, connection: Connection) -> ProcessKey:
        """The ``explore`` process key of one Toolbox connection."""
        return _toolbox().ProcessKey(
            "explore",
            None,
            None,
            ((EXPLORE_SOURCE, str(connection.id), connection.credential_version),),
        )


# The source name a connection takes in an explore process.
EXPLORE_SOURCE = "explore"
# The built-in tools an explore process attaches, when its type has them.
EXPLORE_TOOLS = ("execute_sql", "list_tables", "list_schemas")


def explore_tools(type_: str) -> dict[str, str]:
    """The built-in tools explore uses on ``type_``, by role (``sql``,
    ``list_tables``, ``list_schemas``) to the tool's name, among those the
    type's prebuilt file has. ``sql`` is a tool of an ``-execute-sql`` kind
    marked ``readOnly: true`` when the type has one (Spanner's
    ``execute_sql_readonly``), else ``execute_sql``: exploration is
    read-only."""
    found = _toolbox_render().load_prebuilt(type_)
    if found is None:
        return {}
    roles = {t: t for t in EXPLORE_TOOLS[1:] if t in found.tools}
    read_only = [
        name
        for name, tool in found.tools.items()
        if str(tool.get("type", "")).endswith("-execute-sql")
        and tool.get("readOnly") is True
    ]
    if read_only:
        roles["sql"] = read_only[0]
    elif "execute_sql" in found.tools:
        roles["sql"] = "execute_sql"
    return roles


def explore_prebuilt(source: str, document: Mapping[str, Any]) -> dict[str, Any] | None:
    """The prebuilt entry that gives an explore process the type's
    :func:`explore_tools`, or None when the type has none of them."""
    type_ = str(document.get("type"))
    roles = explore_tools(type_)
    if not roles:
        return None
    found = _toolbox_render().load_prebuilt(type_)
    assert found is not None
    keep = set(roles.values())
    return {
        "source": source,
        "toolsets": ["all"],
        "exclude": [t for t in found.tools if t not in keep],
    }


def ran_as(connection: Connection) -> str:
    """Who a Toolbox call on ``connection`` runs as, for the audit fields:
    ``<user>@<host>/<database>``, ``sqlite:<database>``, else the
    connection's name. Never a secret value."""
    doc = connection.config
    database = doc.get("database")
    if connection.type == "sqlite" and isinstance(database, str):
        return f"sqlite:{database}"
    if all(isinstance(doc.get(k), str | int) for k in ("user", "host", "database")):
        return f"{doc['user']}@{doc['host']}/{database}"
    return connection.name


def drain_agent(agent_id: str) -> int:
    """Drain every Toolbox process of ``agent_id`` (apply, rollback,
    delete): runs that hold one keep it, new runs start on a new key."""
    return int(_toolbox().get_supervisor().drain(lambda key: key.agent_id == agent_id))


def diff_results(
    compiled: Compiled, previous: Mapping[str, Any] | None
) -> list[SourceResult]:
    """Each source's status on a diff, from the definitions alone (no
    secrets): ``new``, ``changed``, ``unchanged`` or ``removed``."""
    lowered = compiled.v3
    before: dict[str, Any] = dict((previous or {}).get("sources") or {})
    results = [
        _result(
            spec,
            "new"
            if name not in before
            else "unchanged"
            if before[name] == spec.document
            else "changed",
            spec.connection,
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
            access=None,
            enforced_by="statement_gate" if doc.get("type") == IBMI else "grants",
            tools=[],
        )
        for name, doc in before.items()
        if name not in lowered.sources
    ]
    return results


def resolve_sources(
    manifest: AgentManifestV3, principal: Principal | None
) -> dict[str, Connection]:
    """The stored connection each named source of ``manifest`` resolves to
    for ``principal``, who applies it (:meth:`connections.service.
    ConnectionsService.resolve`)."""
    from app.manifest.schema import ManifestError
    from app.manifest.v3 import named_connections

    names = named_connections(manifest)
    if not names:
        return {}
    if principal is None:
        raise ManifestError("A source that names a connection needs an applier.")
    service = get_connections_service()
    return {source: service.resolve(principal, name) for source, name in names.items()}


def lends_of(compiled: Compiled, rows: Mapping[str, SourceRow]) -> list[Lend]:
    """The personal connections an apply of ``compiled`` lends: a named
    source's personal connection (always the applier's own) that no current
    row of the agent holds."""
    lowered = compiled.v3
    held = {row.connection_id for row in rows.values()}
    return [
        _lend(compiled.agent_id, name, spec.connection)
        for name, spec in lowered.sources.items()
        if spec.connection is not None
        and spec.connection.scope == "personal"
        and spec.connection.agent_id is None
        and spec.connection.id not in held
    ]


def refuse_unconfirmed(
    agent_id: str, lends: list[Lend], confirmed: Iterable[str]
) -> None:
    """409 ``lend_confirmation_required`` unless ``confirmed`` holds the id
    of every lent connection."""
    ok = set(confirmed)
    if all(lend.connection_id in ok for lend in lends):
        return
    names = ", ".join(dict.fromkeys(lend.connection for lend in lends))
    raise ApiError(
        409,
        "lend_confirmation_required",
        f"Applying {agent_id} makes your personal connection"
        f"{'s' if len({lend.connection for lend in lends}) > 1 else ''} {names} "
        "usable by everyone who may run the agent, directly or through a team "
        "or workflow.",
        lends=[lend.model_dump() for lend in lends],
    )


def _lend(agent_id: str, source: str, connection: Connection) -> Lend:
    return Lend(
        source=source,
        connection=connection.name,
        connection_id=str(connection.id),
        type=connection.type,
        runners=f"everyone with agents:{agent_id}:run, directly or through a team",
    )


@dataclass(frozen=True)
class _Mapped:
    """A source of a stored version, as :meth:`SourcesService._upsert` needs
    it."""

    name: str
    type: str


def _mapping(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """A stored config's ``dependencies.sources`` ({} without)."""
    dependencies = config.get("dependencies")
    sources = dependencies.get("sources") if isinstance(dependencies, dict) else None
    return dict(sources) if isinstance(sources, dict) else {}


def _rollback_changed(agent_id: str, source: str, why: str) -> ApiError:
    return ApiError(
        409,
        "sources_changed",
        f"Source {source} of that version of {agent_id} cannot run now: {why}. "
        "Apply the manifest again.",
    )


def _named_document(connection: Connection, access: str) -> dict[str, Any]:
    """A stored Toolbox connection as one source of a Toolbox config, at the
    narrower of ``access`` and the connection's own."""
    return {
        "type": connection.type,
        **connection.config,
        "access": narrower(access, connection.access),
    }


def _connection(connection: Connection) -> SourceConnection:
    return SourceConnection(
        id=str(connection.id),
        name=connection.name,
        scope="instance" if connection.scope == "instance" else "personal",
        owner=connection.owner,
        agent_owned=connection.agent_id is not None,
    )


def _result(
    spec: SourceSpec, status: Any, connection: Connection | None
) -> SourceResult:
    return SourceResult(
        name=spec.name,
        type=spec.type,
        engine=spec.engine,
        status=status,
        connection=None if connection is None else _connection(connection),
        access="read_write" if spec.access == "read_write" else "read_only",
        enforced_by="statement_gate" if spec.engine == IBMI else "grants",
        tools=spec.tools,
    )


def _may_read(connection: Connection, principal: Principal) -> bool:
    """Whether ``principal`` may read ``connection``: an instance one,
    their own, or any for an admin."""
    return (
        principal.is_admin
        or connection.scope == "instance"
        or connection.owner_id == principal.id
    )


def load(key: ProcessKey, actor: Any = None, run_id: str | None = None) -> Rendered:
    """The supervisor's loader: :meth:`SourcesService.load`."""
    return get_sources_service().load(key, actor, run_id)


def forget_sources(agent_id: str) -> None:
    """Drop a deleted agent's wiring row (its model override and approval
    mode), its runs' override rows (:func:`runtime.override.forget_agent`),
    then its sources (:meth:`SourcesService.forget`); logged rather than
    raised: the delete it follows has already committed."""
    from db.tables import agent_wiring
    from runtime.override import forget_agent

    try:
        with get_engine().begin() as db:
            db.execute(delete(agent_wiring).where(agent_wiring.c.agent_id == agent_id))
        forget_agent(agent_id)
        get_sources_service().forget(agent_id)
    except Exception:
        logger.exception("Could not forget the sources of deleted agent %r", agent_id)


@cache
def get_sources_service() -> SourcesService:
    """The process service."""
    return SourcesService()
