"""An ixora/v3 agent's sources: their secrets, their managed IBM i
connections, and the Toolbox configuration the agent's child loads.

Manifest apply runs two steps here (:mod:`app.manifest.apply`):

1. :func:`prepare`, before the version is written: every ``${NAME}`` gets a
   value (the bundle's, else the one an earlier apply stored, but only for a
   source whose document, values and pin are all unchanged, so a stored
   password never reaches a host the applier chose; 400 ``secret_missing``
   otherwise), each ibmi source a certificate pin
   (400 ``source_pin_required``), the Toolbox sources are loaded once with the
   secrets (``toolbox invoke``; 422 ``toolbox_rejected``, 501
   ``toolbox_not_installed``), and each ibmi source's managed connection is
   created or changed, which signs on only when something changed.
2. :func:`store`, after the write and also when the definition is unchanged,
   so a rotated password lands: the secrets go to the vault (kind
   ``agent.source.secret``, named ``<agent>/<NAME>``, owned by the applier),
   one ``agent_sources`` row per source, the managed connections' slots are
   bound with the surface that runs, sources the manifest dropped are removed,
   and the agent's Toolbox child stops when the configuration or secrets it
   would load now differ from those it runs on (it starts again on its next
   use).

:func:`check_applier` runs before both, on diff and apply: a ``type: sqlite``
source is for admins only (a SQLite file has no login, so its boundary is the
API process's own files), and a non-admin's database source may not name
this stack's own services or a loopback address.

:func:`forget_sources` undoes all of it when the agent is deleted, and
:func:`load` is the Toolbox supervisor's loader: the agent's Toolbox YAML
(from its current version's ``dependencies.toolbox``) and the secrets it names.
"""

from __future__ import annotations

import ipaddress
import logging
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
    get_connections_service,
    normalize_host,
)
from db.engine import get_engine
from db.tables import agent_sources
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
    agent_id: str
    source: str
    type: str
    config: dict[str, Any]
    # NAME -> vault secret id
    secret_ids: dict[str, UUID]
    connection_id: UUID | None


class SourceTool(BaseModel):
    name: str
    description: str = ""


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
    from app.manifest.v3 import _URL_PASSWORD, REF, credential_key

    def walk(value: Any, key: str | None) -> Any:
        if isinstance(value, Mapping):
            return {
                k: walk(v, k if isinstance(k, str) else None) for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(v, None) for v in value]
        if isinstance(value, str):
            if (
                key is not None
                and credential_key(key)
                and value
                and not REF.search(value)
            ):
                return "***"
            return _URL_PASSWORD.sub(
                lambda m: (
                    m.group(0)
                    if REF.fullmatch(m.group(1))
                    else m.group(0).replace(m.group(1), "***")
                ),
                value,
            )
        return value

    return walk(doc, None)


def _internal_host(host: str) -> bool:
    """Whether ``host`` is this stack's own service, or a loopback or
    unspecified address (as written or as it resolves)."""
    from toolkits.ssrf import _stack_hosts

    name = host.strip().strip("[]").lower().rstrip(".")
    if name in _stack_hosts():
        return True
    try:
        addresses = {ipaddress.ip_address(name)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(str(info[4][0]).split("%")[0])
                for info in socket.getaddrinfo(name, None)
            }
        except (OSError, ValueError):
            return False  # unresolvable: Toolbox's own connect fails
    return any(a.is_loopback or a.is_unspecified for a in addresses)


def check_applier(compiled: Compiled, principal: Principal) -> None:
    """Refuse a source the applier may not declare (module docs): a
    ``type: sqlite`` source unless they are an admin (403
    ``sqlite_admin_only``), and, for a non-admin, a database source whose
    ``host`` is this stack's own service or a loopback address (400
    ``source_host_refused``). A host written as a reference is checked in
    :meth:`SourcesService.prepare`, once its value is known."""
    lowered = compiled.v3
    assert lowered is not None
    if principal.is_admin:
        return
    sqlite = [n for n, s in lowered.sources.items() if s.type == "sqlite"]
    if sqlite:
        raise ApiError(
            403,
            "sqlite_admin_only",
            f"sources.{sqlite[0]}: only an admin may declare a SQLite source. "
            "A SQLite file has no login, so the API process's own files are "
            "its boundary: a statement can create and write any file the "
            "instance can write.",
        )
    _refuse_internal(lowered, {})


def _refuse_internal(lowered: Lowered, values: Mapping[str, SecretStr]) -> None:
    from app.manifest.v3 import REF

    for name, spec in lowered.sources.items():
        host = spec.document.get("host")
        if spec.engine == IBMI or not isinstance(host, str):
            continue
        if REF.search(host):
            if not all(n in values for n in REF.findall(host)):
                continue
            host = _substitute(host, values)
        if _internal_host(host):
            raise ApiError(
                400,
                "source_host_refused",
                f"sources.{name}.host: {host!r} is this instance's own service "
                "or a loopback address; only an admin may declare a source "
                "there.",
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
                    get_sources_service().connections.remove_managed(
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
        """Each agent's ``agent_sources`` rows by source, in one query."""
        wanted = list(agent_ids)
        if not wanted:
            return {}
        found: dict[str, dict[str, SourceRow]] = {}
        with self._db().connect() as db:
            for row in db.execute(
                select(agent_sources).where(agent_sources.c.agent_id.in_(wanted))
            ):
                found.setdefault(row.agent_id, {})[row.source] = SourceRow(
                    agent_id=row.agent_id,
                    source=row.source,
                    type=row.type,
                    config=dict(row.config),
                    secret_ids={k: UUID(v) for k, v in (row.secret_ids or {}).items()},
                    connection_id=row.connection_id,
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
        if not principal.is_admin:
            _refuse_internal(lowered, values)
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
        current = self.connections.managed(agent_id)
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
        current = self.connections.managed(agent_id)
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
                    host = None  # put_managed refuses it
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
            return self.connections.put_managed(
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
        """Store the secrets and rows, bind the managed slots to ``surface``,
        remove the dropped sources, restart the Toolbox child (module docs,
        step 2). Returns each source's status, the removed ones last."""
        from runtime.bindings import get_bindings_service

        lowered = compiled.v3
        assert lowered is not None
        agent_id = compiled.agent_id
        stored = {
            n: i for row in prepared.rows.values() for n, i in row.secret_ids.items()
        }
        ids: dict[str, UUID] = {}
        for name in lowered.secrets:
            if name in stored and name not in prepared.changed:
                ids[name] = stored[name]
                continue
            ids[name] = (
                self._secrets()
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
            )
        results: list[SourceResult] = []
        bindings = get_bindings_service()
        for name, spec in lowered.sources.items():
            connection, did = prepared.connections.get(name, (None, None))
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
            self._upsert(agent_id, spec, ids, connection, principal)
            if connection is not None:
                bindings.bind_managed(principal, agent_id, name, connection.id, surface)
            results.append(
                SourceResult(
                    name=name,
                    type=spec.type,
                    engine=spec.engine,
                    status=status,
                    connection=None if connection is None else connection.name,
                    tools=spec.tools,
                )
            )
        for name, row in prepared.rows.items():
            if name in lowered.sources:
                continue
            removed = self.connections.remove_managed(agent_id, name, actor=principal)
            with self._db().begin() as db:
                db.execute(
                    delete(agent_sources).where(
                        agent_sources.c.agent_id == agent_id,
                        agent_sources.c.source == name,
                    )
                )
            results.append(
                SourceResult(
                    name=name,
                    type=row.type,
                    engine="ibmi" if row.type == IBMI else "toolbox",
                    status="removed",
                    connection=removed[0] if removed else None,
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
        ids: Mapping[str, UUID],
        connection: Connection | None,
        principal: Principal,
    ) -> None:
        values = {
            "type": spec.type,
            "config": spec.document,
            "secret_ids": {n: str(ids[n]) for n in dict.fromkeys(spec.refs)},
            "connection_id": None if connection is None else connection.id,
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
        for name, connection in self.connections.managed(agent_id).items():
            bindings.bind_managed(principal, agent_id, name, connection.id, surface)
        if any(row.type != IBMI for row in rows.values()):
            _toolbox().get_supervisor().restart(agent_id)

    def forget(self, agent_id: str, actor: Principal | None = None) -> None:
        """Drop an agent's sources: its managed connections (with their
        bindings), its secrets, its rows and its Toolbox child. Runs when the
        agent is deleted, and when an ixora/v2 manifest replaces an ixora/v3
        one (``actor`` is then the applier)."""
        rows = self.rows(agent_id)
        self.connections.remove_managed(agent_id, actor=actor)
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
        self, configs: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, list[SourceView]]:
        """Each agent's sources (``configs``: agent id -> the stored config
        that runs), with the managed connections read in one query."""
        from app.manifest.compile import DEFINITION_KEY

        wanted = {a: c for a, c in configs.items() if definition_sources(c)}
        if not wanted:
            return {}
        managed = self.connections.managed_of(wanted)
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
                        connection=None if connection is None else connection.name,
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
        views = {v.name: v for v in self.views_of({agent_id: config}).get(agent_id, [])}
        checks: list[SourceCheck] = []
        for name, doc in definition_sources(config).items():
            detail: str | None = None
            try:
                if doc["type"] == IBMI:
                    self.connections.check_managed(principal, agent_id, name)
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
