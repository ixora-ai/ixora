"""Instance secrets: integration keys and similar, exported as env vars at boot.

An admin stores them through ``PUT /secrets/{name}`` (kind ``instance.env``,
instance scope). :func:`inject_instance_secrets` runs first thing at boot,
before settings are read, and sets ``os.environ[name]`` for each one whose
variable is unset or empty — an explicit environment value always wins. A
change therefore applies on the next restart.

Names that configure ixora itself are refused: a stored secret must not be
able to switch off authentication, widen CORS, or redirect the database on the
next restart. That is every variable a ``config/*.py`` setting reads, except
the credentials among them (``SecretStr`` settings such as ``SLACK_TOKEN`` and
``PARALLEL_API_KEY``, which is what instance secrets are for), and the prefixes
``IXORA_``, ``DB_``, ``DATABASE_`` (ixora and its database), ``AGNO_`` (agno's
own switches, such as its debug log and telemetry), ``LD_`` and ``PYTHON``
(how processes load code). So are the names agno reads as authentication keys
(``JWT_VERIFICATION_KEY``, ``JWT_JWKS_FILE``, ``OS_SECURITY_KEY``): a planted
key would let its holder sign in as anyone.

Model provider settings (the keys and URLs the model SDKs read, and each
custom provider's key variable, see :func:`providers.kinds.provider_settings`)
are refused too: a provider is added
with ``ixora models providers add`` and applies without a restart, and a
provider variable in the environment is always the operator's. So are the
variables that change where the API sends requests (proxies, CA bundles).
"""

from __future__ import annotations

import logging
import os
import re
from functools import cache
from typing import Any, get_args

from pydantic import SecretStr

import config
from db.engine import get_engine
from db.migrate import ensure_authz_tables
from db.tables import ensure_ixora_tables
from providers.kinds import NETWORK_VARIABLES, provider_settings
from vault.boot import get_vault
from vault.errors import VaultError, VaultUnavailable

logger = logging.getLogger(__name__)

INSTANCE_ENV = "instance.env"

_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_RESERVED_PREFIXES = ("IXORA_", "DB_", "DATABASE_", "AGNO_", "LD_", "PYTHON")
_RESERVED_NAMES = frozenset(
    {"JWT_VERIFICATION_KEY", "JWT_JWKS_FILE", "OS_SECURITY_KEY"}
)


def _credential(annotation: Any) -> bool:
    return annotation is SecretStr or SecretStr in get_args(annotation)


@cache
def config_settings() -> frozenset[str]:
    """The variables ``config/*.py`` reads, except credentials (``SecretStr``)."""
    return frozenset(
        field.alias.upper()
        for section in config.Settings.model_fields.values()
        for field in section.annotation.model_fields.values()  # type: ignore[union-attr]
        if field.alias and not _credential(field.annotation)
    )


def validate_env_name(name: str) -> None:
    """Raise ``ValueError`` unless ``name`` may be stored as an instance secret."""
    if not _NAME.match(name):
        raise ValueError(
            f"Invalid secret name {name!r}: use an environment variable name "
            "(A-Z, 0-9, _; starting with a letter; 2-64 characters)"
        )
    if (
        name.startswith(_RESERVED_PREFIXES)
        or name in _RESERVED_NAMES
        or name in config_settings()
    ):
        raise ValueError(
            f"{name} configures ixora itself and cannot be an instance secret"
        )
    provider = provider_settings().get(name)
    if provider is not None:
        raise ValueError(
            f"{name} is a model provider setting and cannot be an instance "
            f"secret. Add the provider with: ixora models providers add {provider}"
        )
    if name in NETWORK_VARIABLES:
        raise ValueError(
            f"{name} changes where the API sends requests and cannot be an "
            "instance secret. Set it in the instance environment."
        )


def inject_instance_secrets() -> list[str]:
    """Export stored instance secrets as unset env vars; returns the names set.

    This is the boot's first use of the ``ixora`` tables, ahead of
    :func:`db.migrate.migrate_databases`, so it brings them up to date first:
    revealing a secret writes an audit row in the current shape. agno's
    authorization tables come before them: a sync can move data into them. A
    first boot finds no secrets, and a missing key file exports nothing;
    :func:`vault.check_vault_on_boot` reports the key file later.
    """
    ensure_authz_tables()
    ensure_ixora_tables(get_engine())
    try:
        vault = get_vault()
    except VaultUnavailable:
        return []
    exported: list[str] = []
    for ref in vault.list(owner_id=None, kind=INSTANCE_ENV):
        if os.environ.get(ref.name):
            continue
        try:
            validate_env_name(ref.name)
        except ValueError as exc:
            logger.warning("Skipping instance secret: %s", exc)
            continue
        try:
            value = vault.reveal(ref.id, purpose="boot: export as environment variable")
        except VaultError as exc:
            # A key-file problem stops the boot in check_vault_on_boot; a single
            # unreadable value must not.
            logger.error("Instance secret %s not exported: %s", ref.name, exc)
            continue
        os.environ[ref.name] = value.get_secret_value()
        exported.append(ref.name)
    if exported:
        # Settings may already be cached (reading the database URL built them):
        # rebuild on next access so they see the exported values.
        config.reload()
        logger.info("Exported instance secrets: %s", ", ".join(exported))
    return exported
