"""The model providers service against real Postgres and a real vault.

The probe is faked (``tests/unit/test_provider_probe.py`` covers it) and DNS
answers a private address for every example host. What is pinned here: the key is
sealed in the vault at instance scope, bound to the provider id, its name and
the URL the key goes to; a row edited outside ixora fails to decrypt; writes
bump the version and the next model call picks up the new key; removes are
refused while models name the provider; reveals are audited once per version.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.exceptions import ModelAuthenticationError
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

import providers.service as service_mod
from agents.base import get_embedder
from auth.principals import Principal
from config import settings
from db.tables import model_providers, vault_audit, vault_secrets
from providers.errors import (
    InvalidProvider,
    ProviderFromEnvironment,
    ProviderInUse,
    ProviderKeyRequired,
    ProviderNameTaken,
)
from providers.probe import ProbeResult
from providers.service import KEY_KIND, ProvidersService
from runtime.models import (
    ModelCatalog,
    ModelUnavailable,
    build_model,
    catalog_entries,
    provider_source,
)
from toolkits import ssrf
from vault.errors import VaultError
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault
from tests.integration.conftest import add_principal

VLLM_URL = "http://gpu.acmedev.example.com:8000/v1"


@pytest.fixture(autouse=True)
def _environment(no_provider_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    real = socket.getaddrinfo

    def getaddrinfo(host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        # Every example host is on the lab network; Postgres resolves as usual.
        if host.endswith(".example.com"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]
        return real(host, port, *args, **kwargs)

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def probes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str | None]]:
    seen: list[tuple[str, str, str | None]] = []

    def _probe(kind: str, url: str, key: str | None) -> ProbeResult:
        seen.append((kind, url, key))
        return ProbeResult(
            served_models=["llama"] if kind == "openai-compatible" else None
        )

    monkeypatch.setattr(service_mod, "probe", _probe)
    return seen


@pytest.fixture
def admin(bound_engine: Engine) -> Principal:
    person = Principal(id=uuid4(), name="admin", role="admin", is_admin=True)
    with bound_engine.begin() as tx:
        add_principal(tx, person.id, person.name, "admin")
    return person


@pytest.fixture
def service(
    bound_engine: Engine, probes: list[Any], monkeypatch: pytest.MonkeyPatch
) -> ProvidersService:
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    service = ProvidersService(engine=bound_engine, vault=vault)
    # The getters, provider_source and the catalog read the process service.
    monkeypatch.setattr(service_mod, "get_providers_service", lambda: service)
    return service


@pytest.fixture
def add(service: ProvidersService, admin: Principal) -> Callable[..., Any]:
    def _add(name: str, key: str | None = None, base_url: str | None = None) -> Any:
        return service.add(
            admin,
            name,
            base_url=base_url,
            api_key=SecretStr(key) if key is not None else None,
        )

    return _add


def _row(engine: Engine, name: str) -> Any:
    with engine.connect() as db:
        return db.execute(
            select(model_providers).where(model_providers.c.name == name)
        ).one_or_none()


def _secret(engine: Engine, secret_id: Any) -> Any:
    with engine.connect() as db:
        return db.execute(
            select(vault_secrets).where(vault_secrets.c.id == secret_id)
        ).one_or_none()


def _key(service: ProvidersService, name: str) -> str | None:
    credential = service.credential(name)
    assert credential is not None
    return credential.api_key.get_secret_value() if credential.api_key else None


def _reveals(engine: Engine) -> list[tuple[str | None, str | None]]:
    with engine.connect() as db:
        rows = db.execute(
            select(vault_audit.c.purpose, vault_audit.c.principal)
            .where(vault_audit.c.action == "reveal")
            .order_by(vault_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


# --------------------------------------------------------------------------
# add
# --------------------------------------------------------------------------


def test_a_builtin_is_sealed_at_instance_scope_bound_to_its_url(
    add: Callable[..., Any], bound_engine: Engine, admin: Principal, probes: list[Any]
) -> None:
    result = add("anthropic", "sk-ant-1")

    row = _row(bound_engine, "anthropic")
    assert (row.base_url, row.credential_version, row.added_by) == (None, 1, admin.id)
    secret = _secret(bound_engine, row.key_secret_id)
    assert (secret.owner_id, secret.kind, secret.name) == (None, KEY_KIND, str(row.id))
    assert secret.bound == {
        "provider": str(row.id),
        "name": "anthropic",
        "base_url": "https://api.anthropic.com",
    }
    assert b"sk-ant-1" not in secret.ciphertext
    assert probes == [("anthropic", "https://api.anthropic.com", "sk-ant-1")]
    assert (result.source, result.added_by, result.has_key) == ("api", "admin", True)


def test_a_keyless_openai_compatible_provider_has_no_secret(
    add: Callable[..., Any], bound_engine: Engine
) -> None:
    result = add("vllm-lab", base_url=f"{VLLM_URL}/")

    row = _row(bound_engine, "vllm-lab")
    assert (row.base_url, row.key_secret_id) == (VLLM_URL, None)
    assert result.served_models == ["llama"]


def test_a_custom_provider_is_sealed_to_agnos_url(
    add: Callable[..., Any], bound_engine: Engine, probes: list[Any]
) -> None:
    result = add("deepseek", "sk-ds-1")

    row = _row(bound_engine, "deepseek")
    assert (row.base_url, row.credential_version) == (None, 1)
    assert _secret(bound_engine, row.key_secret_id).bound == {
        "provider": str(row.id),
        "name": "deepseek",
        "base_url": "https://api.deepseek.com",
    }
    assert probes == [("custom", "https://api.deepseek.com", "sk-ds-1")]
    assert (result.kind, result.base_url, result.has_key) == ("custom", None, True)


def test_a_custom_provider_needs_a_key_and_takes_no_url(
    add: Callable[..., Any], probes: list[Any]
) -> None:
    with pytest.raises(InvalidProvider, match="'deepseek' needs an API key"):
        add("deepseek")
    with pytest.raises(InvalidProvider, match="is a custom provider and takes no URL"):
        add("deepseek", "sk-ds-1", base_url="https://proxy.example.com/v1")
    assert probes == []


def test_a_custom_key_variable_makes_an_environment_provider(
    add: Callable[..., Any],
    service: ProvidersService,
    monkeypatch: pytest.MonkeyPatch,
    probes: list[Any],
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")

    with pytest.raises(ProviderFromEnvironment, match="DEEPSEEK_API_KEY"):
        add("deepseek", "sk-ds-1")
    assert probes == []
    listed = {p.name: p for p in service.list()}
    assert (
        listed["deepseek"].source,
        listed["deepseek"].kind,
        listed["deepseek"].has_key,
    ) == ("environment", "custom", True)
    # agno's class reads DEEPSEEK_API_KEY itself: the model is not tagged.
    assert not hasattr(build_model("deepseek:deepseek-chat"), "_ixora_provider")
    assert provider_source("deepseek") == "environment"


def test_a_custom_model_is_accepted_before_its_provider(
    add: Callable[..., Any], admin: Principal, bound_engine: Engine
) -> None:
    ModelCatalog(bound_engine).add(admin, "deepseek:deepseek-chat")
    assert provider_source("deepseek") is None
    assert "deepseek:deepseek-chat" in [e.model for e in catalog_entries(bound_engine)]

    add("deepseek", "sk-ds-1")
    assert provider_source("deepseek") == "api"


def test_a_stored_name_is_taken_before_the_probe(
    add: Callable[..., Any], probes: list[Any]
) -> None:
    add("vllm-lab", base_url=VLLM_URL)

    with pytest.raises(ProviderNameTaken):
        add("vllm-lab", "sk-other", base_url="http://other.example.com/v1")
    assert len(probes) == 1


def test_a_name_the_environment_holds_is_refused(
    add: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, probes: list[Any]
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    with pytest.raises(ProviderFromEnvironment, match="ANTHROPIC_API_KEY"):
        add("anthropic", "sk-ant-1")
    assert probes == []


# --------------------------------------------------------------------------
# update
# --------------------------------------------------------------------------


def test_a_new_key_bumps_the_version(
    add: Callable[..., Any], service: ProvidersService, admin: Principal
) -> None:
    # Fresh values: the vault registers every key it stores in the process-wide
    # mask set, and a short fixed key would mask other tests' random keys.
    first, second = f"sk-{uuid4().hex}", f"sk-{uuid4().hex}"
    add("openai", first)
    assert _key(service, "openai") == first

    result = service.update(admin, "openai", api_key=SecretStr(second))
    service.invalidate()

    assert result.credential_version == 2
    credential = service.credential("openai")
    assert credential is not None
    assert (credential.version, _key(service, "openai")) == (2, second)


def test_a_new_url_needs_the_key_again_and_reseals_it(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
) -> None:
    add("vllm-lab", "sk-v1", base_url=VLLM_URL)
    new_url = "http://gpu2.acmedev.example.com:8000/v1"

    with pytest.raises(ProviderKeyRequired):
        service.update(admin, "vllm-lab", base_url=new_url)

    service.update(admin, "vllm-lab", base_url=new_url, api_key=SecretStr("sk-v2"))
    row = _row(bound_engine, "vllm-lab")
    assert _secret(bound_engine, row.key_secret_id).bound["base_url"] == new_url
    credential = service.credential("vllm-lab")
    assert credential is not None
    assert (credential.base_url, _key(service, "vllm-lab")) == (new_url, "sk-v2")


def test_a_row_edited_outside_ixora_fails_to_decrypt(
    add: Callable[..., Any], service: ProvidersService, bound_engine: Engine
) -> None:
    add("vllm-lab", "sk-v1", base_url=VLLM_URL)
    assert _key(service, "vllm-lab") == "sk-v1"

    with bound_engine.begin() as tx:  # same version, another host
        tx.execute(
            update(model_providers)
            .where(model_providers.c.name == "vllm-lab")
            .values(base_url="http://attacker.example.com/v1")
        )
    service.invalidate()

    with pytest.raises(VaultError):
        service.credential("vllm-lab")


# --------------------------------------------------------------------------
# remove
# --------------------------------------------------------------------------


def test_remove_is_refused_while_a_catalog_model_names_the_provider(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
) -> None:
    add("vllm-lab", "sk-v1", base_url=VLLM_URL)
    catalog = ModelCatalog(bound_engine)
    catalog.add(admin, "vllm-lab:x")

    with pytest.raises(ProviderInUse) as refused:
        service.remove(admin, "vllm-lab")
    assert refused.value.models == [{"model": "vllm-lab:x", "source": "api"}]

    catalog.remove(admin, "vllm-lab:x")
    secret_id = _row(bound_engine, "vllm-lab").key_secret_id
    service.remove(admin, "vllm-lab")

    assert _row(bound_engine, "vllm-lab") is None
    assert _secret(bound_engine, secret_id) is None
    assert service.credential("vllm-lab") is None
    with pytest.raises(ModelUnavailable, match="No model provider 'vllm-lab'"):
        catalog.add(admin, "vllm-lab:x")


def test_a_removed_providers_key_leaves_the_cache_and_the_mask_set(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
) -> None:
    from vault import redact

    key = f"sk-{uuid4().hex}"
    add("vllm-lab", key, base_url=VLLM_URL)
    credential = service.credential("vllm-lab")
    assert credential is not None
    assert isinstance(credential.api_key, SecretStr)
    assert key not in repr(credential)
    assert redact.redact(key) == redact.MASK

    service.remove(admin, "vllm-lab")

    assert service._keys == {}
    assert redact.redact(key) == key


def test_a_provider_removed_elsewhere_leaves_the_cache(
    add: Callable[..., Any], service: ProvidersService, bound_engine: Engine
) -> None:
    add("vllm-lab", "sk-v1", base_url=VLLM_URL)
    assert _key(service, "vllm-lab") == "sk-v1"

    with bound_engine.begin() as tx:  # another process's remove
        tx.execute(model_providers.delete().where(model_providers.c.name == "vllm-lab"))
    service.invalidate()

    assert service.credential("vllm-lab") is None
    assert service._keys == {}


def test_a_shadowed_row_can_be_removed(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add("google", "g-key")
    ModelCatalog(bound_engine).add(admin, "google:gemini-x")
    monkeypatch.setenv("GOOGLE_API_KEY", "from-the-operator")

    assert [p.active for p in service.list() if p.name == "google"] == [True, False]
    service.remove(admin, "google")

    assert _row(bound_engine, "google") is None


# --------------------------------------------------------------------------
# check and audit
# --------------------------------------------------------------------------


def test_check_stamps_last_checked_and_audits_the_caller(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
    probes: list[Any],
) -> None:
    add("openai", "sk-1")
    before = _row(bound_engine, "openai")

    result = service.check(admin, "openai")

    after = _row(bound_engine, "openai")
    assert before.last_checked_at is None and after.last_checked_at is not None
    assert after.updated_at == before.updated_at
    assert after.credential_version == 1
    assert result.last_checked_at is not None
    assert probes[-1] == ("openai", "https://api.openai.com/v1", "sk-1")
    assert _reveals(bound_engine) == [("provider.check", "admin")]


def test_one_model_build_reveal_per_version(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    bound_engine: Engine,
) -> None:
    add("openai", "sk-1")
    for _ in range(3):
        service.credential("openai")
    service.update(admin, "openai", api_key=SecretStr("sk-2"))
    for _ in range(3):
        service.credential("openai")

    assert _reveals(bound_engine) == [("model.build", None), ("model.build", None)]


# --------------------------------------------------------------------------
# end to end: a model built before its provider existed
# --------------------------------------------------------------------------


def test_a_model_picks_up_its_provider_on_the_next_call(
    add: Callable[..., Any], service: ProvidersService, admin: Principal
) -> None:
    model = build_model("anthropic:claude-x")
    with pytest.raises(ModelAuthenticationError, match="providers add anthropic"):
        model.get_client()

    add("anthropic", "k1")
    first = model.get_client()
    assert first.api_key == "k1"

    service.update(admin, "anthropic", api_key=SecretStr("k2"))
    second = model.get_client()
    assert second.api_key == "k2"
    assert not first.is_closed()


def test_a_custom_model_picks_up_a_rotated_key_with_no_restart(
    add: Callable[..., Any],
    service: ProvidersService,
    admin: Principal,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = build_model("deepseek:deepseek-chat")
    with pytest.raises(ModelAuthenticationError, match="providers add deepseek"):
        model.get_client()

    add("deepseek", "k1")
    # Set after the build: a tagged model never falls back to agno's variable.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    first = model.get_client()
    assert first.api_key == "k1"
    assert str(first.base_url).rstrip("/") == "https://api.deepseek.com"

    monkeypatch.delenv("DEEPSEEK_API_KEY")  # the environment holds no provider
    service.update(admin, "deepseek", api_key=SecretStr("k2"))
    second = model.get_client()
    assert second.api_key == "k2"
    assert not first.is_closed()
    with pytest.raises(InvalidProvider, match="takes no URL"):
        service.update(admin, "deepseek", base_url="https://proxy.example.com/v1")


def test_the_embedder_gets_the_openai_key_once_it_is_added(
    add: Callable[..., Any],
) -> None:
    embedder = get_embedder()
    with pytest.raises(ModelAuthenticationError):
        embedder.client  # noqa: B018

    add("openai", "sk-embed")

    assert embedder.client.api_key == "sk-embed"
    assert str(embedder.client.base_url).rstrip("/") == "https://api.openai.com/v1"
