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
        "MCP_URL",
        "MCP_AUTH_MODE",
        "AUTH_ENABLED",
        "AUTH_MASTER_KEY",
        "AUTH_ENCRYPTION_KEY",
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
    assert s.mcp.url == "http://ibmi-mcp-server:3010/mcp"
    assert s.auth.mcp_auth_mode == "none"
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


def test_auth_ibmi_mode_requires_encryption_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_AUTH_MODE", "ibmi")
    monkeypatch.delenv("AUTH_ENCRYPTION_KEY", raising=False)
    with pytest.raises(ValidationError, match="AUTH_ENCRYPTION_KEY"):
        AuthSettings()


def test_auth_enabled_without_master_key_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AUTH_ENABLED without AUTH_MASTER_KEY is valid — bootstrap is optional."""
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.delenv("AUTH_MASTER_KEY", raising=False)
    monkeypatch.delenv("MCP_AUTH_MODE", raising=False)
    a = AuthSettings()
    assert a.enabled is True
    assert a.master_key is None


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


def test_scheduler_flag_defaults_off_and_coerces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("IXORA_SCHEDULER", raising=False)
    assert FeatureFlags().scheduler is False
    for value in ("false", "0", "no", ""):
        monkeypatch.setenv("IXORA_SCHEDULER", value)
        assert FeatureFlags().scheduler is False
    for value in ("true", "1", "yes"):
        monkeypatch.setenv("IXORA_SCHEDULER", value)
        assert FeatureFlags().scheduler is True


def test_scheduler_base_url_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IXORA_SCHEDULER_BASE_URL", raising=False)
    assert RuntimeSettings().scheduler_base_url == "http://127.0.0.1:8000"
    monkeypatch.setenv("IXORA_SCHEDULER_BASE_URL", "http://127.0.0.1:9999")
    assert RuntimeSettings().scheduler_base_url == "http://127.0.0.1:9999"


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
