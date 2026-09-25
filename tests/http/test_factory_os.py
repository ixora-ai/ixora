"""What ``app.factory.create_agent_os`` configures on AgentOS itself: the
version ``GET /info`` reports and the hosts ``/mcp`` answers to.

Built with no components and an in-memory database, under ``IXORA_AUTH=none``
so requests reach the routes without a credential.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import pytest
from agno.db.in_memory import InMemoryDb
from agno.registry import Registry
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.factory as factory
from app.packs import Deployment

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
_MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def boot() -> list[str]:
    """What ``create_agent_os`` applies at boot, in order."""
    return []


@pytest.fixture
def build(monkeypatch: pytest.MonkeyPatch, boot: list[str]) -> Callable[[], FastAPI]:
    monkeypatch.setenv("IXORA_AUTH", "none")
    empty = Deployment([], [], [], [], {}, [])
    monkeypatch.setattr(factory, "load_deployment", lambda path: empty)
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: boot.append("overrides")),
    )
    monkeypatch.setattr(
        factory, "sync_default_model", lambda fresh: boot.append(f"default {fresh}")
    )
    monkeypatch.setattr(factory, "create_registry", Registry)
    monkeypatch.setattr(factory, "get_postgres_db", InMemoryDb)

    def _build() -> FastAPI:
        agent_os, _ = factory.create_agent_os(name="os", deployment_config_path=None)
        return agent_os.get_app()

    return _build


def test_boot_applies_the_overrides_then_the_stored_default(
    build: Callable[[], FastAPI], boot: list[str]
) -> None:
    build()

    assert boot == ["overrides", "default True"]


def test_info_reports_the_configured_version(
    build: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IXORA_VERSION", "1.2.3")

    info = TestClient(build()).get("/info").json()

    assert info["os_version"] == "1.2.3"


def test_mcp_answers_a_configured_host_and_refuses_others(
    build: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "IXORA_MCP_ALLOWED_HOSTS", "agentos-api, mcp.acmedev.example.com"
    )

    with TestClient(build()) as client:

        def post(host: str) -> int:
            headers = {**_MCP_HEADERS, "Host": host}
            return client.post("/mcp", json=_INITIALIZE, headers=headers).status_code

        assert post("mcp.acmedev.example.com") == 200
        assert post("agentos-api:8000") == 200
        assert post("localhost:8000") == 200
        assert post("other.example.com") == 400
