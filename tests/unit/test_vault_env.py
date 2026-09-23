"""Instance secrets become env vars at boot — only where the variable is unset."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

import vault.env as env
from config import settings
from vault.errors import VaultError, VaultUnavailable
from vault.service import SecretRef


class _Inspector:
    def __init__(self, exists: bool) -> None:
        self.exists = exists

    def has_table(self, name: str, schema: str) -> bool:
        return self.exists and (schema, name) == ("ixora", "vault_secrets")


class _FakeVault:
    def __init__(self, values: dict[str, str], broken: frozenset[str] = frozenset()):
        self.refs = {
            name: SecretRef(uuid4(), None, env.INSTANCE_ENV, name, {})
            for name in values
        }
        self.values = {self.refs[n].id: v for n, v in values.items()}
        self.broken = {self.refs[n].id for n in broken}
        self.revealed: list[str] = []

    def list(self, *, owner_id: UUID | None, kind: str | None = None) -> list[Any]:
        assert owner_id is None and kind == env.INSTANCE_ENV
        return list(self.refs.values())

    def reveal(self, secret_id: UUID, *, purpose: str) -> SecretStr:
        if secret_id in self.broken:
            raise VaultError("failed to decrypt")
        self.revealed.append(purpose)
        return SecretStr(self.values[secret_id])


Stored = Callable[..., "_FakeVault"]


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> Stored:
    monkeypatch.setattr(env, "get_engine", lambda: None)
    monkeypatch.setattr(env, "inspect", lambda engine: _Inspector(True))

    def _use(values: dict[str, str], **kwargs: Any) -> _FakeVault:
        fake = _FakeVault(values, **kwargs)
        monkeypatch.setattr(env, "get_vault", lambda: fake)
        return fake

    return _use


@pytest.mark.parametrize(
    "name", ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "WATSONX_APIKEY", "A1"]
)
def test_valid_names(name: str) -> None:
    env.validate_env_name(name)


@pytest.mark.parametrize(
    "name", ["anthropic_api_key", "1KEY", "A", "A" * 65, "BAD-NAME", "HAS SPACE"]
)
def test_invalid_names(name: str) -> None:
    with pytest.raises(ValueError, match="Invalid secret name"):
        env.validate_env_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "IXORA_AUTH",
        "IXORA_VAULT_KEY_FILE",
        "DB_PASS",
        "DATABASE_URL",
        "JWT_VERIFICATION_KEY",
        "JWT_JWKS_FILE",
        "OS_SECURITY_KEY",
    ],
)
def test_names_that_configure_ixora_are_reserved(name: str) -> None:
    with pytest.raises(ValueError, match="configures ixora"):
        env.validate_env_name(name)


def test_unset_and_empty_variables_are_exported(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "")  # compose passes unset vars as ""
    assert settings.api_keys.anthropic is None  # settings built before export
    fake = stored({"ANTHROPIC_API_KEY": "sk-ant-vault", "OPENAI_API_KEY": "sk-vault"})

    exported = env.inject_instance_secrets()

    assert sorted(exported) == ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
    assert env.os.environ["ANTHROPIC_API_KEY"] == "sk-ant-vault"
    assert env.os.environ["OPENAI_API_KEY"] == "sk-vault"
    assert len(fake.revealed) == 2
    # Settings were rebuilt, so they see the exported value.
    assert settings.api_keys.anthropic is not None
    assert settings.api_keys.anthropic.get_secret_value() == "sk-ant-vault"


def test_explicit_environment_wins(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    fake = stored({"ANTHROPIC_API_KEY": "from-vault"})

    assert env.inject_instance_secrets() == []
    assert env.os.environ["ANTHROPIC_API_KEY"] == "from-env"
    assert fake.revealed == []  # never decrypted


def test_reserved_and_undecryptable_secrets_are_skipped(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("IXORA_AUTH", "BROKEN_KEY", "GOOD_KEY"):
        monkeypatch.delenv(name, raising=False)
    stored(
        {"IXORA_AUTH": "none", "BROKEN_KEY": "x", "GOOD_KEY": "ok"},
        broken=frozenset({"BROKEN_KEY"}),
    )

    assert env.inject_instance_secrets() == ["GOOD_KEY"]
    assert "IXORA_AUTH" not in env.os.environ
    assert "BROKEN_KEY" not in env.os.environ


def test_first_boot_without_tables_exports_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(env, "get_engine", lambda: None)
    monkeypatch.setattr(env, "inspect", lambda engine: _Inspector(False))

    def _no_vault() -> None:
        raise AssertionError("the vault must not be opened before its tables exist")

    monkeypatch.setattr(env, "get_vault", _no_vault)
    assert env.inject_instance_secrets() == []


def test_missing_key_file_exports_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "get_engine", lambda: None)
    monkeypatch.setattr(env, "inspect", lambda engine: _Inspector(True))

    def _unavailable() -> None:
        raise VaultUnavailable("Vault key file /data/ixora-vault.key not found")

    monkeypatch.setattr(env, "get_vault", _unavailable)
    assert env.inject_instance_secrets() == []
