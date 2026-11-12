"""Tests for the centralized config package.

Covers:
* Defaults resolve cleanly with an empty environment.
* Aliased env vars populate fields correctly.
* Cross-field validators fire on invalid combinations.
* Computed properties (database url, cors_origins, rate_limit_parsed) work.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from config.auth import AuthSettings
from config.database import DatabaseSettings
from config.features import FeatureFlags
from config.runtime import RuntimeSettings
from config.settings import Settings


def test_settings_instantiates_with_empty_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """All sub-settings have defaults; Settings() never raises on empty env."""
    for var in (
        "DATABASE_URL",
        "DB_HOST",
        "DB_PORT",
        "DB_USER",
        "DB_PASS",
        "IXORA_AUTH",
        "IXORA_ADMIN_TOKEN_SHA256",
        "IXORA_VAULT_KEY_FILE",
        "IXORA_AGENT_MODEL",
        "IXORA_TEAM_MODEL",
        "LOG_LEVEL",
        "CORS_ORIGINS",
        "RUNTIME_ENV",
    ):
        monkeypatch.delenv(var, raising=False)

    s = Settings()
    assert s.models.agent_model is None
    assert s.database.driver == "postgresql+psycopg"
    assert s.auth.mode == "token"
    assert s.auth.admin_token_sha256 is None
    assert str(s.vault.key_file) == "/data/ixora-vault.key"
    assert s.runtime.log_level == "INFO"


def test_database_url_assembled_from_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DB_HOST", "agentos-db")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_USER", "ai")
    monkeypatch.setenv("DB_PASS", "secret/with/slashes")

    db = DatabaseSettings()
    assert (
        db.url == "postgresql+psycopg://ai:secret%2Fwith%2Fslashes@agentos-db:5432/ai"
    )


def test_database_url_normalizes_postgres_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host:5432/db")
    db = DatabaseSettings()
    assert db.url == "postgresql+psycopg://u:p@host:5432/db"


def test_auth_mode_rejects_unknown_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    assert AuthSettings().mode == "none"
    monkeypatch.setenv("IXORA_AUTH", "basic")
    with pytest.raises(ValidationError, match="IXORA_AUTH"):
        AuthSettings()


def test_admin_token_hash_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    digest = "AB" * 32
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", f" {digest} ")
    assert AuthSettings().admin_token_sha256 == digest.lower()
    # Compose passes an unset variable through as an empty string.
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")
    assert AuthSettings().admin_token_sha256 is None
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "not-a-sha256")
    with pytest.raises(ValidationError, match="IXORA_ADMIN_TOKEN_SHA256"):
        AuthSettings()


def test_auth_rate_limit_parsed() -> None:
    a = AuthSettings(AUTH_RATE_LIMIT="250/30")  # type: ignore[call-arg]
    assert a.rate_limit_parsed == (250, 30)


def test_features_bool_coercion(monkeypatch: pytest.MonkeyPatch) -> None:
    for value in ("true", "True", "1", "yes"):
        monkeypatch.setenv("A2A_INTERFACE", value)
        assert FeatureFlags().a2a_interface is True
    for value in ("false", "0", "no", ""):
        monkeypatch.setenv("A2A_INTERFACE", value)
        assert FeatureFlags().a2a_interface is False


@pytest.mark.parametrize(
    ("variable", "flag"),
    [
        ("IXORA_SCHEDULER", "scheduler"),
        ("IXORA_DURABLE_QUEUE", "durable_queue"),
        ("IXORA_COMPANY", "company"),
    ],
)
def test_company_flags_default_on_and_coerce(
    monkeypatch: pytest.MonkeyPatch, variable: str, flag: str
) -> None:
    monkeypatch.delenv(variable, raising=False)
    assert getattr(FeatureFlags(), flag) is True
    for value in ("false", "0", "no", ""):
        monkeypatch.setenv(variable, value)
        assert getattr(FeatureFlags(), flag) is False
    for value in ("true", "1", "yes"):
        monkeypatch.setenv(variable, value)
        assert getattr(FeatureFlags(), flag) is True


def test_scheduler_base_url_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IXORA_SCHEDULER_BASE_URL", raising=False)
    assert RuntimeSettings().scheduler_base_url == "http://127.0.0.1:8000"
    monkeypatch.setenv("IXORA_LOOPBACK_PORT", "8001")
    assert RuntimeSettings().scheduler_base_url == "http://127.0.0.1:8001"
    monkeypatch.setenv("IXORA_SCHEDULER_BASE_URL", "http://127.0.0.1:9999")
    assert RuntimeSettings().scheduler_base_url == "http://127.0.0.1:9999"
    monkeypatch.setenv("IXORA_SCHEDULER_BASE_URL", "https://[::1]:8443")
    assert RuntimeSettings().scheduler_base_url == "https://[::1]:8443"


@pytest.mark.parametrize(
    "url",
    [
        "http://agentos-api:8000",
        "http://10.0.0.5:8000",
        "https://ixora.example.com",
        "http://127.0.0.1.evil.example:8000",
    ],
)
def test_scheduler_base_url_must_be_loopback(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("IXORA_SCHEDULER_BASE_URL", url)
    with pytest.raises(ValidationError, match="must be a loopback URL"):
        RuntimeSettings()


def test_runtime_cors_origins_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://a.com, https://b.com,")
    assert RuntimeSettings().cors_origins == ["https://a.com", "https://b.com"]

    monkeypatch.setenv("CORS_ORIGINS", "*")
    assert RuntimeSettings().cors_origins == ["*"]


def test_runtime_reload_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNTIME_ENV", "dev")
    assert RuntimeSettings().reload is True
    monkeypatch.setenv("RUNTIME_ENV", "prd")
    assert RuntimeSettings().reload is False
