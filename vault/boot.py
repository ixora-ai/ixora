"""The process vault and the boot check that guards it.

:func:`check_vault_on_boot` runs once at startup, after the ``ixora`` tables
exist. It never replaces a key that encrypts data: a key file is generated only
when it is missing *and* the vault is empty; otherwise a missing file, or one
that lacks a key the stored secrets were sealed with, stops the boot.
"""

from __future__ import annotations

import logging

from config import settings
from db.engine import get_engine
from vault.errors import VaultUnavailable
from vault.keyring import Keyring, create_key_file
from vault.service import Vault, rows_by_key_id

logger = logging.getLogger(__name__)

_vault: Vault | None = None


def get_vault() -> Vault:
    """The process vault; raises :class:`VaultUnavailable` without a usable key file."""
    global _vault
    if _vault is None:
        _vault = Vault(Keyring.load(settings.vault.key_file))
    return _vault


def check_vault_on_boot() -> None:
    """Load the keyring, creating a key file only for an empty vault.

    Raises :class:`VaultUnavailable` — stopping the boot — when secrets exist
    and the key file is missing, or when the file lacks a key id the stored
    secrets were sealed with.
    """
    global _vault
    path = settings.vault.key_file
    with get_engine().connect() as conn:
        counts = rows_by_key_id(conn)
    stored = sum(counts.values())

    if not path.exists():
        if stored:
            raise VaultUnavailable(
                f"Vault key file {path} is missing but the vault holds {stored} "
                f"secret(s) sealed with key(s) {', '.join(sorted(counts))}. Restore "
                "the key file from backup; ixora never generates a key while "
                "secrets exist."
            )
        try:
            create_key_file(path)
            logger.warning(
                "Generated a new vault key file at %s. Back it up: stored "
                "passwords cannot be decrypted without it.",
                path,
            )
        except FileExistsError:
            pass  # created concurrently; load it below
        except OSError as exc:
            raise VaultUnavailable(
                f"Cannot create vault key file {path}: {exc.strerror}. Set "
                "IXORA_VAULT_KEY_FILE to a writable path."
            ) from None

    keyring = Keyring.load(path)
    unknown = sorted(set(counts) - set(keyring.key_ids))
    if unknown:
        raise VaultUnavailable(
            f"The vault holds secrets sealed with key(s) {', '.join(unknown)}, "
            f"which vault key file {path} does not contain (it has "
            f"{', '.join(keyring.key_ids)}). Restore the missing key as a later "
            "line of the file."
        )
    _vault = Vault(keyring)
    logger.info(
        "Vault ready: active key %s, %d secret(s)", keyring.active_key_id, stored
    )
