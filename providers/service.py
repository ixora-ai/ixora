"""Model providers: named sign-ons to model APIs, modeled on connections.

A provider's name is its model-ID prefix and gives its kind
(:mod:`providers.kinds`): a built-in, a custom provider (one of agno's other
providers, keyed by one API key) or an OpenAI-compatible server. A stored
provider is a row of ``ixora.model_providers``; its key is a vault secret of kind
``model.credential`` (instance scope, named by the provider id) bound to the
provider id, its name and the URL the key is sent to. Every reveal rebuilds
that binding from the row being used, so a row edited outside ixora to point
elsewhere fails to decrypt instead of sending the key there.

Lifecycle, as for connections: add (URL check, key test, seal), update (a new
key or URL; ``credential_version`` goes up), check, and remove (refused while
models name the provider). A name the instance environment holds is an
*environment provider*: listed read-only, and every write to it is refused.

Models read keys through :meth:`ProvidersService.credential`
(:mod:`providers.refresh`): it reads the rows at most once every
:data:`REFRESH_SECONDS` per process and reveals a key once per version.
"""

from __future__ import annotations

import builtins
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Literal, NamedTuple
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import Row, delete, func, insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from auth.principals import Principal
from db.engine import get_engine, violates_constraint
from db.tables import model_catalog, model_providers, principals
from providers import kinds
from providers.errors import (
    InvalidProvider,
    ProviderFromEnvironment,
    ProviderInUse,
    ProviderKeyRequired,
    ProviderNameReserved,
    ProviderNameTaken,
    ProviderNotFound,
)
from providers.probe import ProbeResult, probe
from toolkits.ssrf import check_url
from vault import Vault, get_vault, redact

KEY_KIND = "model.credential"
REFRESH_SECONDS = 5.0

logger = logging.getLogger(__name__)

Source = Literal["api", "environment"]


@dataclass(frozen=True)
class ModelProvider:
    """A provider as callers see it: never its key."""

    id: UUID | None
    name: str
    kind: str
    source: Source
    # False only for a stored row an environment provider shadows.
    active: bool
    base_url: str | None
    has_key: bool
    credential_version: int | None
    added_by: str | None
    created_at: datetime | None
    updated_at: datetime | None
    last_checked_at: datetime | None


@dataclass(frozen=True)
class ProviderResult(ModelProvider):
    """A provider after a probe: what the server serves, and any warning."""

    served_models: list[str] | None
    warning: str | None


@dataclass(frozen=True)
class SupportedProvider:
    """A custom provider an admin can add (``GET /model-providers/supported``)."""

    name: str
    kind: str
    # The variable agno reads the key from; set in the instance environment,
    # it makes the provider an environment provider.
    key_variable: str
    # Whether adding it tests the key: a GET of ``{base_url}/models``.
    checks_key: bool
    base_url: str | None


def supported_providers() -> builtins.list[SupportedProvider]:
    """The custom providers of this image (:func:`providers.kinds.custom_providers`),
    by name. Each has agno's OpenAI-style URL, so adding one tests its key."""
    return [
        SupportedProvider(
            name=p.name,
            kind=kinds.CUSTOM,
            key_variable=p.key_variable,
            checks_key=True,
            base_url=p.base_url,
        )
        for p in kinds.custom_providers().values()
    ]


@dataclass(frozen=True)
class Credential:
    """What a model needs to call its provider: the effective URL and the key."""

    provider_id: UUID
    name: str
    kind: str
    version: int
    base_url: str
    # Unwrapped only where a client is built (providers.refresh).
    api_key: SecretStr | None


class ProviderRow(NamedTuple):
    """One stored provider, as :meth:`ProvidersService.snapshot` holds it."""

    id: UUID
    name: str
    base_url: str | None
    key_secret_id: UUID | None
    credential_version: int


def _bound(provider_id: UUID, name: str, base_url: str) -> dict[str, Any]:
    """The fields the key is sealed to: the provider, and where the key goes."""
    return {"provider": str(provider_id), "name": name, "base_url": base_url}


def normalize_url(url: str, person: str) -> str:
    """One trailing ``/`` stripped, then the admin URL rule without link-local
    addresses and without a query string (:class:`UrlRefused`). ``person`` is
    the admin who sets it."""
    url = url.removesuffix("/")
    check_url(
        url,
        person=person,
        allow_private=True,
        refuse_link_local=True,
        refuse_query=True,
    )
    return url


def _check_name(name: str) -> None:
    """B5 name rules 1-3: the pattern, reserved names, the environment."""
    if not kinds.NAME_RE.match(name):
        raise InvalidProvider(
            f"Not a provider name: {name!r} (a lower-case letter, then up to 31 "
            "lower-case letters, digits, _ or -)"
        )
    if kinds.is_reserved(name):
        raise ProviderNameReserved(kinds.reserved_detail(name))
    if kinds.is_environment_provider(name):
        raise ProviderFromEnvironment(kinds.environment_detail(name))


_ROWS = select(model_providers, principals.c.name.label("added_by_name")).outerjoin(
    principals, model_providers.c.added_by == principals.c.id
)


def _stored(row: Row[Any]) -> ModelProvider:
    return ModelProvider(
        id=row.id,
        name=row.name,
        kind=kinds.kind(row.name),
        source="api",
        active=not kinds.is_environment_provider(row.name),
        base_url=row.base_url,
        has_key=row.key_secret_id is not None,
        credential_version=row.credential_version,
        added_by=row.added_by_name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_checked_at=row.last_checked_at,
    )


def _environment(name: str) -> ModelProvider:
    kind = kinds.kind(name)
    if name in kinds.BUILTIN:
        base_url = os.environ.get(kinds.BASE_URL_VARIABLES[name]) or None
        has_key = any(os.environ.get(v) for v in kinds.KEY_VARIABLES[name])
    elif name in kinds.endpoints():  # an endpoint wins over a custom provider
        endpoint = kinds.endpoints()[name]
        kind = kinds.OPENAI_COMPATIBLE
        base_url = endpoint.base_url
        has_key = bool(endpoint.api_key_var and os.environ.get(endpoint.api_key_var))
    else:  # a custom provider whose key variable is set
        base_url = None
        has_key = True
    return ModelProvider(
        id=None,
        name=name,
        kind=kind,
        source="environment",
        active=True,
        base_url=base_url,
        has_key=has_key,
        credential_version=None,
        added_by=None,
        created_at=None,
        updated_at=None,
        last_checked_at=None,
    )


def _takes_no_url(name: str, kind: str) -> InvalidProvider:
    what = "a built-in" if kind in kinds.BUILTIN else "a custom"
    return InvalidProvider(f"'{name}' is {what} provider and takes no URL")


def _result(provider: ModelProvider, probed: ProbeResult) -> ProviderResult:
    return ProviderResult(
        **vars(provider), served_models=probed.served_models, warning=probed.warning
    )


class ProvidersService:
    def __init__(self, engine: Engine | None = None, vault: Vault | None = None):
        self._engine = engine
        self._vault = vault
        self._lock = threading.Lock()
        self._snapshot: dict[str, ProviderRow] = {}
        self._loaded_at: float | None = None
        # provider id -> ((id, version, name, effective URL), key): one per
        # stored provider; an entry goes when its provider does.
        self._keys: dict[UUID, tuple[tuple[UUID, int, str, str], SecretStr]] = {}
        self._keys_lock = threading.Lock()

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def _secrets(self) -> Vault:
        return self._vault or get_vault()

    def _row(self, name: str) -> Row[Any] | None:
        with self._db().connect() as db:
            return db.execute(_ROWS.where(model_providers.c.name == name)).one_or_none()

    def _get(self, name: str) -> ModelProvider:
        row = self._row(name)
        if row is None:
            raise ProviderNotFound(f"No model provider '{name}' on this instance")
        return _stored(row)

    # -- reads ---------------------------------------------------------------

    def list(self) -> builtins.list[ModelProvider]:
        """The environment providers (the built-ins, the custom providers, then
        the endpoints, each by name), then the stored rows by name."""
        endpoints = kinds.endpoints()
        names = [
            *(n for n in kinds.BUILTIN if kinds.is_environment_provider(n)),
            *(
                n
                for n in kinds.custom_providers()
                if n not in endpoints and kinds.is_environment_provider(n)
            ),
            *sorted(endpoints),
        ]
        with self._db().connect() as db:
            rows = db.execute(_ROWS.order_by(model_providers.c.name)).all()
        return [*(_environment(n) for n in names), *(_stored(r) for r in rows)]

    # -- writes --------------------------------------------------------------

    def add(
        self,
        principal: Principal,
        name: str,
        *,
        base_url: str | None = None,
        api_key: SecretStr | None = None,
    ) -> ProviderResult:
        """Check the name and URL, test the key, then store the provider."""
        _check_name(name)
        # B5 rule 4 before the probe, so a taken name never sends a key anywhere;
        # the unique violation below still covers a concurrent add.
        if self._row(name) is not None:
            raise ProviderNameTaken(f"A model provider named '{name}' already exists")
        kind = kinds.kind(name)
        fixed = kind != kinds.OPENAI_COMPATIBLE  # a built-in or custom provider
        if fixed and base_url is not None:
            raise _takes_no_url(name, kind)
        if fixed and api_key is None:
            raise InvalidProvider(f"'{name}' needs an API key")
        if not fixed and base_url is None:
            raise InvalidProvider(
                f"A provider named '{name}' is an OpenAI-compatible server: give "
                "its base_url (include /v1)"
            )
        provider_id = uuid4()
        key = api_key.get_secret_value() if api_key is not None else None
        if key is not None:
            redact.register(key, owner=provider_id, instance=True)
        url = None if fixed else normalize_url(base_url or "", principal.name)
        effective = kinds.effective_base_url(name, url)
        vault = self._secrets() if key is not None else None
        probed = probe(kind, effective, key)

        try:
            with self._db().begin() as tx:
                secret_id = None
                if vault is not None and api_key is not None:
                    secret_id = vault.put(
                        owner_id=None,
                        kind=KEY_KIND,
                        name=str(provider_id),
                        value=api_key,
                        bound=_bound(provider_id, name, effective),
                        actor=principal.name,
                        via=principal.via,
                        conn=tx,
                    ).id
                tx.execute(
                    insert(model_providers).values(
                        id=provider_id,
                        name=name,
                        base_url=url,
                        key_secret_id=secret_id,
                        added_by=principal.id,
                    )
                )
        except IntegrityError as exc:
            if violates_constraint(exc, "model_providers_name_key"):
                raise ProviderNameTaken(
                    f"A model provider named '{name}' already exists"
                ) from None
            raise
        self.invalidate()
        logger.info("Model provider %s added by %s", name, principal.name)
        return _result(self._get(name), probed)

    def update(
        self,
        principal: Principal,
        name: str,
        *,
        base_url: str | None = None,
        api_key: SecretStr | None = None,
    ) -> ProviderResult:
        """A new key or URL: test it, store it, and bump ``credential_version``.

        A new URL for a provider with a key needs the key again: update never
        reveals the stored key, so it never sends a key to a new host.
        """
        if kinds.is_environment_provider(name):
            raise ProviderFromEnvironment(kinds.environment_detail(name))
        row = self._row(name)
        if row is None:
            raise ProviderNotFound(f"No model provider '{name}' on this instance")
        if base_url is None and api_key is None:
            raise InvalidProvider("Nothing to change: give base_url or api_key")
        kind = kinds.kind(name)
        if kind != kinds.OPENAI_COMPATIBLE and base_url is not None:
            raise _takes_no_url(name, kind)
        url = row.base_url
        if base_url is not None and base_url.removesuffix("/") != row.base_url:
            if row.key_secret_id is not None and api_key is None:
                raise ProviderKeyRequired(
                    f"A new URL for '{name}' needs its API key again: give api_key"
                )
            url = normalize_url(base_url, principal.name)
        elif api_key is None:
            raise InvalidProvider(f"Nothing to change: '{name}' already has that URL")
        key = api_key.get_secret_value() if api_key is not None else None
        if key is not None:
            redact.register(key, owner=row.id, instance=True)
        effective = kinds.effective_base_url(name, url)
        vault = self._secrets() if key is not None else None
        probed = probe(kind, effective, key)

        with self._db().begin() as tx:
            secret_id = row.key_secret_id
            if vault is not None and api_key is not None:
                secret_id = vault.put(
                    owner_id=None,
                    kind=KEY_KIND,
                    name=str(row.id),
                    value=api_key,
                    bound=_bound(row.id, name, effective),
                    secret_id=row.key_secret_id,
                    actor=principal.name,
                    via=principal.via,
                    conn=tx,
                ).id
            tx.execute(
                update(model_providers)
                .where(model_providers.c.id == row.id)
                .values(
                    base_url=url,
                    key_secret_id=secret_id,
                    credential_version=model_providers.c.credential_version + 1,
                )
            )
        self.invalidate()
        logger.info("Model provider %s updated by %s", name, principal.name)
        return _result(self._get(name), probed)

    def check(self, principal: Principal, name: str) -> ProviderResult:
        """Probe again with the stored key; sets ``last_checked_at`` only."""
        if kinds.is_environment_provider(name):
            raise ProviderFromEnvironment(kinds.environment_detail(name))
        row = self._row(name)
        if row is None:
            raise ProviderNotFound(f"No model provider '{name}' on this instance")
        if row.base_url is not None:
            normalize_url(row.base_url, principal.name)  # may resolve differently now
        effective = kinds.effective_base_url(name, row.base_url)
        key = None
        if row.key_secret_id is not None:
            key = (
                self._secrets()
                .reveal(
                    row.key_secret_id,
                    purpose="provider.check",
                    actor=principal.name,
                    via=principal.via,
                    bound=_bound(row.id, name, effective),
                )
                .get_secret_value()
            )
        probed = probe(kinds.kind(name), effective, key)
        with self._db().begin() as tx:
            tx.execute(
                update(model_providers)
                .where(model_providers.c.id == row.id)
                # A check changes nothing the admin set: keep updated_at.
                .values(
                    last_checked_at=func.now(),
                    updated_at=model_providers.c.updated_at,
                )
            )
        return _result(self._get(name), probed)

    def remove(self, principal: Principal, name: str) -> None:
        """Delete the provider and its key; refused while models name it.

        A stored row an environment provider shadows is removed with no
        in-use check: the environment provider keeps serving its models.
        """
        shadowed = kinds.is_environment_provider(name)
        row = self._row(name)
        if row is None:
            if shadowed:
                raise ProviderFromEnvironment(kinds.environment_detail(name))
            raise ProviderNotFound(f"No model provider '{name}' on this instance")
        if not shadowed:
            users = _models_naming(name)
            if users:
                raise ProviderInUse(name, users)
        with self._db().begin() as tx:
            locked = tx.execute(
                select(model_providers.c.id)
                .where(model_providers.c.id == row.id)
                .with_for_update()
            ).one_or_none()
            if locked is None:
                raise ProviderNotFound(f"No model provider '{name}' on this instance")
            if not shadowed:
                added = tx.execute(
                    select(model_catalog.c.model)
                    .where(
                        model_catalog.c.model.startswith(f"{name}:", autoescape=True)
                    )
                    .order_by(model_catalog.c.model)
                ).scalars()
                users = [(model, "api") for model in added]
                if users:
                    raise ProviderInUse(name, users)
            # The row references the secret: it goes first.
            tx.execute(delete(model_providers).where(model_providers.c.id == row.id))
            if row.key_secret_id is not None:
                self._secrets().delete(
                    row.key_secret_id,
                    actor=principal.name,
                    via=principal.via,
                    conn=tx,
                )
        self.invalidate()
        with self._keys_lock:
            self._keys.pop(row.id, None)
        redact.forget(row.id)
        logger.info("Model provider %s removed by %s", name, principal.name)

    # -- credentials (read by providers.refresh) -----------------------------

    def snapshot(self) -> dict[str, ProviderRow]:
        """Every stored provider by name, read at most once every
        :data:`REFRESH_SECONDS`."""
        with self._lock:
            now = time.monotonic()
            if self._loaded_at is None or now - self._loaded_at >= REFRESH_SECONDS:
                with self._db().connect() as db:
                    rows = db.execute(
                        select(
                            model_providers.c.id,
                            model_providers.c.name,
                            model_providers.c.base_url,
                            model_providers.c.key_secret_id,
                            model_providers.c.credential_version,
                        )
                    ).all()
                self._snapshot = {row.name: ProviderRow(*row) for row in rows}
                self._loaded_at = now
            return self._snapshot

    def invalidate(self) -> None:
        """Read the rows again on the next :meth:`snapshot`."""
        with self._lock:
            self._loaded_at = None

    def credential(self, name: str) -> Credential | None:
        """The provider's effective URL and key, or ``None`` when no row has
        the name. Raises :class:`vault.VaultError` when the key cannot be read;
        never falls back to the environment."""
        rows = self.snapshot()
        snap = rows.get(name)
        with self._keys_lock:
            # A provider another process removed leaves no key behind here.
            live = {row.id for row in rows.values()}
            for gone in self._keys.keys() - live:
                del self._keys[gone]
        if snap is None:
            return None
        url = kinds.effective_base_url(name, snap.base_url)
        key: SecretStr | None = None
        if snap.key_secret_id is not None:
            stamp = (snap.id, snap.credential_version, name, url)
            with self._keys_lock:
                cached = self._keys.get(snap.id)
                if cached is not None and cached[0] == stamp:
                    key = cached[1]
                else:
                    key = self._secrets().reveal(
                        snap.key_secret_id,
                        purpose="model.build",
                        bound=_bound(snap.id, name, url),
                    )
                    self._keys[snap.id] = (stamp, key)
        return Credential(
            provider_id=snap.id,
            name=name,
            kind=kinds.kind(name),
            version=snap.credential_version,
            base_url=url,
            api_key=key,
        )


def _models_naming(name: str) -> builtins.list[tuple[str, str]]:
    """The models named ``<name>:…``: the catalog (its rows are ``api``), the
    learning and context-provider models, and ``agent_models.yaml``."""
    from agents.config import (
        AGENT_OVERRIDES,
        CONTEXT_PROVIDER_MODEL_ID,
        DEFAULT_LEARNING_MODEL_ID,
    )
    from runtime.models import catalog_entries

    found: dict[str, str] = {e.model: e.source for e in catalog_entries()}
    for model in (
        DEFAULT_LEARNING_MODEL_ID,
        CONTEXT_PROVIDER_MODEL_ID,
        *(m for keys in AGENT_OVERRIDES.values() for m in (keys or {}).values()),
    ):
        if isinstance(model, str):
            found.setdefault(model, "environment")
    return [(m, s) for m, s in found.items() if m.startswith(f"{name}:")]


@cache
def get_providers_service() -> ProvidersService:
    """The process service (it caches the rows and revealed keys)."""
    return ProvidersService()
