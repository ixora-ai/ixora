"""agno 3.3's ``search_chat_history`` reads only the caller's own session, end
to end on Postgres.

The app is the one ``app.factory.create_agent_os`` builds in token mode, with
ixora's guards, over the test database. A stored agent sets
``search_chat_history`` (as a manifest's ``options`` stores it) and runs on a
scripted model: a message ``find <pattern>`` calls the tool, and the answer is
the tool's result, so a run's content is what the tool read.

devuser tells the agent a code in one session. The tool finds it in that
session only. devuser2 and devuser's service account cannot run in that
session (agno's ``assert_session_writable``), and in their own sessions the
tool finds nothing. Neither does devuser in another session of their own: the
tool reads one session, not the person's other sessions. An admin may run in
devuser's session, but agno loads the session by the admin's user id, so the
tool reads nothing there either.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.message import Message
from agno.models.response import ModelResponse
from agno.registry import Registry
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

PASSWORD = "correct horse battery"
SCRIPTED = {"id": "scripted", "name": "Scripted", "provider": "Scripted"}
AGENT = "recall"
CODE = "4417-ZETA"


class _Scripted(Model):
    """``find <pattern>`` calls ``search_chat_history``; a tool result is the
    answer; any other message is answered ``noted``."""

    def __init__(self) -> None:
        super().__init__(**SCRIPTED)

    def _next(self, messages: list[Message]) -> ModelResponse:
        last = messages[-1]
        if last.role == "tool":
            return ModelResponse(role="assistant", content=str(last.content))
        said = last.get_content_string()
        if said.startswith("find "):
            return ModelResponse(
                role="assistant",
                tool_calls=[
                    {
                        "id": f"call_{uuid4().hex[:8]}",
                        "type": "function",
                        "function": {
                            "name": "search_chat_history",
                            "arguments": json.dumps({"pattern": said[5:]}),
                        },
                    }
                ],
            )
        return ModelResponse(role="assistant", content="noted")

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs["messages"])

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs["messages"])

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next(kwargs["messages"])

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next(kwargs["messages"])

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _forget(engine: Engine, db: Any) -> None:
    db.delete_component(AGENT, hard_delete=True)
    with engine.begin() as conn:
        for table in ("agno_sessions", "agno_service_accounts"):
            name = f"ai.{table}"
            if conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}
            ).scalar_one():
                conn.execute(text(f"DELETE FROM {name}"))


@pytest.fixture
def served(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """The real app over the test database, with devuser, devuser2 and
    devuser's service account signed in, and the stored agent."""
    import app.factory as factory
    import auth.caller as caller
    import auth.router as router_mod
    import config
    import runtime.agents as agents_mod
    import runtime.models as models_mod
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.packs import Deployment
    from auth import issuer
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from db import get_postgres_db
    from runtime.guard import RunGuardMiddleware
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
    monkeypatch.setenv("IXORA_AUTH", "token")
    config.reload()
    issuer.signing_keys.cache_clear()
    monkeypatch.setattr(router_mod, "_client_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(
        router_mod,
        "get_connections_service",
        lambda: SimpleNamespace(default=lambda principal: None),
    )
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    monkeypatch.setattr(agents_mod, "_code_components", {})
    scripted = _Scripted()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[scripted]))
    monkeypatch.setattr(models_mod, "stored_model", lambda config: None)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["scripted:scripted"])
    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment(
            [Agent(id="catalog", name="catalog", model=scripted)], [], [], [], {}, []
        ),
    )
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    db = get_postgres_db()
    _forget(bound_engine, db)

    base = factory.ixora_base_app()
    base.add_middleware(RunGuardMiddleware)
    base.add_middleware(DefinitionGuardMiddleware)
    base.add_middleware(caller.CallerMiddleware)
    agent_os, _ = factory.create_agent_os(
        name="AgentOS", deployment_config_path=None, tracing=False, base_app=base
    )
    app = agent_os.get_app()
    factory.ungate_filesystem_paths(app)
    key = generate_token()
    service.ensure_bootstrap_admin(hash_token(key))
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            signed = client.post("/auth/token", headers=_bearer(key))
            assert signed.status_code == 200, signed.text
            admin = _bearer(signed.json()["access_token"])
            devuser = _join(client, admin, "devuser")
            minted = client.post(
                "/auth/service-accounts",
                json={"name": "recall-bot", "role": "member", "allow_privileged": True},
                headers=devuser,
            )
            assert minted.status_code == 201, minted.text
            created = client.post(
                "/components",
                json={
                    "component_id": AGENT,
                    "component_type": "agent",
                    "name": AGENT,
                    "config": {
                        "name": AGENT,
                        "model": SCRIPTED,
                        "search_chat_history": True,
                    },
                    "stage": "published",
                },
                headers=devuser,
            )
            assert created.status_code == 201, created.text
            yield SimpleNamespace(
                client=client,
                admin=admin,
                devuser=devuser,
                devuser2=_join(client, admin, "devuser2"),
                bot=_bearer(minted.json()["token"]),
            )
    finally:
        issuer.signing_keys.cache_clear()
        _forget(bound_engine, db)


def _join(client: TestClient, admin: dict[str, str], name: str) -> dict[str, str]:
    code = client.post(
        "/auth/users", json={"name": name, "role": "member"}, headers=admin
    ).json()["code"]
    signed = client.post("/auth/login", json={"code": code, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def _run(
    client: TestClient, headers: dict[str, str], message: str, session_id: str
) -> Any:
    return client.post(
        f"/agents/{AGENT}/runs",
        data={"message": message, "stream": "false", "session_id": session_id},
        headers=headers,
    )


def _answer(response: Any) -> str:
    assert response.status_code == 200, response.text
    content: str = response.json()["content"]
    return content


def test_the_tool_reads_only_the_callers_own_session(served: SimpleNamespace) -> None:
    client = served.client
    told = str(uuid4())
    assert _answer(_run(client, served.devuser, f"The door code is {CODE}.", told))

    # The tool works: devuser finds the code in the session they told it in.
    assert CODE in _answer(_run(client, served.devuser, "find door code", told))

    # Another person and devuser's own service account cannot run in it.
    for intruder in (served.devuser2, served.bot):
        refused = _run(client, intruder, "find door code", told)
        assert refused.status_code == 404, refused.text

    # An admin's run is accepted, and reads none of devuser's turns.
    found = _answer(_run(client, served.admin, "find door code", told))
    assert CODE not in found
    assert "no earlier turns" in found

    # In their own sessions the tool finds nothing; nor does devuser in another
    # session of their own.
    for caller in (served.devuser2, served.bot, served.devuser):
        found = _answer(_run(client, caller, "find door code", str(uuid4())))
        assert CODE not in found
        assert "no earlier turns" in found
