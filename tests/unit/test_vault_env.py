"""Instance secrets become env vars at boot — only where the variable is unset."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

import vault.env as env
from config import settings
from providers.kinds import provider_settings
from vault.errors import VaultError, VaultUnavailable
from vault.service import SecretRef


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
    monkeypatch.setattr(env, "ensure_authz_tables", lambda: None)
    monkeypatch.setattr(env, "ensure_ixora_tables", lambda engine: None)

    def _use(values: dict[str, str], **kwargs: Any) -> _FakeVault:
        fake = _FakeVault(values, **kwargs)
        monkeypatch.setattr(env, "get_vault", lambda: fake)
        return fake

    return _use


@pytest.mark.parametrize("name", ["PARALLEL_API_KEY", "WATSONX_API_KEY", "A_KEY"])
def test_valid_names(name: str) -> None:
    env.validate_env_name(name)


@pytest.mark.parametrize(("name", "provider"), sorted(provider_settings().items()))
def test_model_provider_settings_are_refused(name: str, provider: str) -> None:
    with pytest.raises(ValueError) as refused:
        env.validate_env_name(name)

    assert str(refused.value) == (
        f"{name} is a model provider setting and cannot be an instance secret. "
        f"Add the provider with: ixora models providers add {provider}"
    )


def test_the_provider_settings_cover_every_sdk_variable() -> None:
    settings_ = provider_settings()
    assert {"ANTHROPIC_API_KEY", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"} <= set(settings_)
    assert settings_["GEMINI_API_KEY"] == "google"


def test_custom_provider_keys_are_provider_settings() -> None:
    settings_ = provider_settings()
    assert settings_["DEEPSEEK_API_KEY"] == "deepseek"
    assert settings_["V0_API_KEY"] == "vercel"  # agno's name, not VERCEL_API_KEY

    with pytest.raises(ValueError, match="ixora models providers add deepseek"):
        env.validate_env_name("DEEPSEEK_API_KEY")


@pytest.mark.parametrize(
    "name",
    [
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        # Named like a credential, but with it agno's Ollama models call
        # ollama.com instead of the operator's OLLAMA_HOST.
        "OLLAMA_API_KEY",
    ],
)
def test_network_variables_are_refused(name: str) -> None:
    with pytest.raises(ValueError) as refused:
        env.validate_env_name(name)

    assert str(refused.value) == (
        f"{name} changes where the API sends requests and cannot be an instance "
        "secret. Set it in the instance environment."
    )


@pytest.mark.parametrize(
    "name",
    [
        # libpq fills unset connection options from PG* variables: a database
        # redirect (the host name is kept), no TLS, or extra server options.
        "PGHOSTADDR",
        "PGSSLMODE",
        "PGOPTIONS",
        "PGREQUIREAUTH",
        "PGSERVICEFILE",
        # ssl.create_default_context appends TLS secrets to this file.
        "SSLKEYLOGFILE",
        # Read by the model SDKs and libraries the API loads, but on no list.
        "GEMINI_NEXT_GEN_API_BASE_URL",
        "GOOGLE_VERTEX_BASE_URL",
        "GOOGLE_GENAI_REPLAYS_DIRECTORY",
        "ANTHROPIC_LOG",
        "AUTHLIB_INSECURE_TRANSPORT",
        "OPENSSL_CONF",
        "CURL_CA_BUNDLE",
        "WSS_PROXY",
        "LOCALDOMAIN",
        "RES_OPTIONS",
        "HOME",
        "PATH",
        "TMPDIR",
        # Settings of agno's own model classes; the operator's to set.
        "OLLAMA_HOST",
        "IBM_WATSONX_URL",
        "IBM_WATSONX_PROJECT_ID",
    ],
)
def test_names_not_shaped_like_a_credential_are_refused(name: str) -> None:
    with pytest.raises(ValueError) as refused:
        env.validate_env_name(name)

    assert str(refused.value) == (
        f"{name} is not named like a credential and cannot be an instance secret: "
        "the name must end in _KEY, _TOKEN, _SECRET or _PASSWORD. Set other "
        "variables in the instance environment."
    )


def test_an_ollama_key_moves_agnos_ollama_models_off_the_operators_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Why OLLAMA_API_KEY is refused: ixora builds ollama: models with no host.
    from agno.models.ollama import Ollama

    monkeypatch.setenv("OLLAMA_HOST", "http://ollama.internal:11434")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    assert Ollama(id="llama3.1")._get_client_params().get("host") is None

    monkeypatch.setenv("OLLAMA_API_KEY", "planted")
    assert Ollama(id="llama3.1")._get_client_params()["host"] == "https://ollama.com"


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
        # agno's MCP sign-in (AgentOSBuiltinAuth.from_env).
        "AGENTOS_MCP_SIGNING_KEY",
        "MCP_CONNECT_SECRET",
    ],
)
def test_names_that_configure_ixora_are_reserved(name: str) -> None:
    with pytest.raises(ValueError, match="configures ixora"):
        env.validate_env_name(name)


@pytest.mark.parametrize(
    "name",
    [
        # Every setting config/*.py reads, whatever its prefix.
        "AUTH_RATE_LIMIT",
        "CORS_ORIGINS",
        "A2A_INTERFACE",
        "RUNTIME_ENV",
        "DATA_DIR",
        "LOG_LEVEL",
        "IAASSIST_DEPLOYMENT_CONFIG",
        "RAG_API_URL",
        "MCP_TOOL_TIMEOUT_SECONDS",
        # agno's own switches, and how processes load code.
        "AGNO_DEBUG",
        "AGNO_TELEMETRY",
        "LD_PRELOAD",
        "PYTHONPATH",
    ],
)
def test_every_setting_ixora_reads_is_reserved(name: str) -> None:
    with pytest.raises(ValueError, match="configures ixora"):
        env.validate_env_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "SLACK_TOKEN",
        "PARALLEL_API_KEY",
        "EXA_API_KEY",
        "SLACK_SIGNING_SECRET",
        "JIRA_PASSWORD",
        # agno's own model classes read this one (an `ibm:` model).
        "IBM_WATSONX_API_KEY",
        # Near the refused names, but named like a credential.
        "SSL_MATE_API_KEY",
        "PGP_PRIVATE_KEY",
        "PROXY_TOKEN",
    ],
)
def test_credentials_and_integration_keys_are_allowed(name: str) -> None:
    env.validate_env_name(name)


def test_unset_and_empty_variables_are_exported(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PARALLEL_API_KEY", raising=False)
    monkeypatch.setenv("SLACK_TOKEN", "")  # compose passes unset vars as ""
    assert settings.tools.parallel_api_key is None  # settings built before export
    fake = stored({"PARALLEL_API_KEY": "par-vault", "SLACK_TOKEN": "xoxb-vault"})

    exported = env.inject_instance_secrets()

    assert sorted(exported) == ["PARALLEL_API_KEY", "SLACK_TOKEN"]
    assert env.os.environ["PARALLEL_API_KEY"] == "par-vault"
    assert env.os.environ["SLACK_TOKEN"] == "xoxb-vault"
    assert len(fake.revealed) == 2
    # Settings were rebuilt, so they see the exported value.
    assert settings.tools.parallel_api_key is not None
    assert settings.tools.parallel_api_key.get_secret_value() == "par-vault"


def test_explicit_environment_wins(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARALLEL_API_KEY", "from-env")
    fake = stored({"PARALLEL_API_KEY": "from-vault"})

    assert env.inject_instance_secrets() == []
    assert env.os.environ["PARALLEL_API_KEY"] == "from-env"
    assert fake.revealed == []  # never decrypted


def test_reserved_and_undecryptable_secrets_are_skipped(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("IXORA_AUTH", "ANTHROPIC_API_KEY", "BROKEN_KEY", "GOOD_KEY"):
        monkeypatch.delenv(name, raising=False)
    stored(
        {
            "IXORA_AUTH": "none",
            "ANTHROPIC_API_KEY": "stored-before-the-refusal",
            "BROKEN_KEY": "x",
            "GOOD_KEY": "ok",
        },
        broken=frozenset({"BROKEN_KEY"}),
    )

    assert env.inject_instance_secrets() == ["GOOD_KEY"]
    assert "IXORA_AUTH" not in env.os.environ
    assert "ANTHROPIC_API_KEY" not in env.os.environ
    assert "BROKEN_KEY" not in env.os.environ


def test_a_stored_database_redirect_or_key_log_is_not_exported(
    stored: Stored, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Rows stored before the names were refused: the boot re-checks each name.
    for name in ("PGHOSTADDR", "PGSSLMODE", "SSLKEYLOGFILE", "GOOD_KEY"):
        monkeypatch.delenv(name, raising=False)
    stored(
        {
            "PGHOSTADDR": "203.0.113.7",
            "PGSSLMODE": "disable",
            "SSLKEYLOGFILE": "/data/ixora-vault.key",
            "GOOD_KEY": "ok",
        }
    )

    assert env.inject_instance_secrets() == ["GOOD_KEY"]
    assert "PGHOSTADDR" not in env.os.environ
    assert "PGSSLMODE" not in env.os.environ
    assert "SSLKEYLOGFILE" not in env.os.environ


def test_a_value_the_environment_cannot_hold_does_not_stop_the_boot(
    stored: Stored, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("NUL_KEY", "GOOD_KEY"):
        monkeypatch.delenv(name, raising=False)
    stored({"NUL_KEY": "sk-\x00tail", "GOOD_KEY": "ok"})

    assert env.inject_instance_secrets() == ["GOOD_KEY"]
    assert "NUL_KEY" not in env.os.environ
    assert "Instance secret NUL_KEY not exported: embedded null byte" in caplog.text
    assert "sk-" not in caplog.text


def test_the_tables_are_brought_up_to_date_before_the_vault_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(env, "get_engine", lambda: None)
    # agno's authorization tables first: the ixora sync moves roles into them.
    monkeypatch.setattr(env, "ensure_authz_tables", lambda: calls.append("authz"))
    monkeypatch.setattr(
        env, "ensure_ixora_tables", lambda engine: calls.append("tables")
    )

    def _vault() -> _FakeVault:
        calls.append("vault")
        return _FakeVault({})

    monkeypatch.setattr(env, "get_vault", _vault)
    assert env.inject_instance_secrets() == []
    assert calls == ["authz", "tables", "vault"]


def test_missing_key_file_exports_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "get_engine", lambda: None)
    monkeypatch.setattr(env, "ensure_authz_tables", lambda: None)
    monkeypatch.setattr(env, "ensure_ixora_tables", lambda engine: None)

    def _unavailable() -> None:
        raise VaultUnavailable("Vault key file /data/ixora-vault.key not found")

    monkeypatch.setattr(env, "get_vault", _unavailable)
    assert env.inject_instance_secrets() == []
