"""What the vault adds to the log mask set (F19): only committed values, and
a bounded number per person.

Every value the vault stores is masked in every log line, on the single
worker's event loop, so a member's route into the mask set must be bounded.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.engine import Engine

import connections.service as service_mod
import vault.service as vault_service
from connections.service import ConnectionNameTaken
from tests.integration.conftest import add_principal
from tests.integration.test_connections_service import (  # noqa: F401
    FakeIBMi,
    add,
    closed_pools,
    ibmi,
    people,
    service,
)
from vault import redact
from vault.env import INSTANCE_ENV
from vault.keyring import KEY_BYTES, Keyring
from vault.service import SecretLimitReached, Vault

KIND = "connection.password"


def test_a_taken_name_leaves_no_value_registered(
    add: Callable[..., service_mod.Connection],  # noqa: F811 (fixture)
    ibmi: FakeIBMi,  # noqa: F811 (fixture)
) -> None:
    """Each refused add (same name, a new password the attacker's own
    Mapepire endpoint accepts) left one more value in the log mask set."""
    add(name="x")
    before = len(redact._values)
    for _ in range(5):
        with pytest.raises(ConnectionNameTaken):
            add(name="x", password=SecretStr(f"orphan-{uuid4().hex}"))

    assert len(redact._values) == before


@pytest.fixture
def vault(bound_engine: Engine) -> Vault:
    return Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)


@pytest.fixture
def owner(bound_engine: Engine) -> UUID:
    principal_id = uuid4()
    with bound_engine.begin() as conn:
        add_principal(conn, principal_id, "adam", "member")
    return principal_id


def test_a_person_keeps_a_bounded_number_of_secrets(
    vault: Vault, owner: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vault_service, "OWNER_SECRETS", 2)
    for name in ("a", "b"):
        vault.put(owner_id=owner, kind=KIND, name=name, value=SecretStr("pw-1234"))

    refused = f"pw-{uuid4().hex}"
    with pytest.raises(SecretLimitReached, match="2 stored secrets"):
        vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr(refused))
    assert redact.redact(refused) == refused
    # Replacing a stored value is not a new secret; the instance has no bound.
    vault.put(owner_id=owner, kind=KIND, name="a", value=SecretStr("pw-5678"))
    for name in ("K1", "K2", "K3"):
        vault.put(
            owner_id=None, kind=INSTANCE_ENV, name=name, value=SecretStr("pw-inst")
        )
