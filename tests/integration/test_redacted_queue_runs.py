"""A ``sensitive: true`` value in durable-queue runs (F7, F19).

The app.main app with the durable queue on (as ``test_company_queue.py``
builds it): a member's background runs of a code agent whose tool takes a
``sensitive: true`` value, run by the queue worker, where no request names the
caller. Adapted from the F7 coverage review's queue probe.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.registry import Registry
from agno.run.base import RunContext
from agno.tools import Toolkit
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from agents.tools.ibmi.toolkit import _register_sensitive
from tests.integration.test_company_queue import PASSWORD, _bearer, _Echo, _forget
from vault import redact

SPEC = {"parameters": [{"name": "key", "sensitive": True}]}
KEY = re.compile(r"key-[0-9a-f]{12}")


class _Script(Model):
    """Reads the secret from the user message: lookup(secret); then, by the
    message's word: FAIL raises, PAUSE calls the gated change(), else DONE."""

    def __init__(self) -> None:
        super().__init__(id="script", name="Script", provider="Script")

    def _next(self, messages: Any) -> ModelResponse:
        messages = list(messages or [])
        user = next(str(m.content) for m in messages if m.role == "user")
        tools = [m for m in messages if m.role == "tool"]
        secret = KEY.search(user).group()  # type: ignore[union-attr]
        if not tools:
            return self._call("lookup", {"key": secret})
        if "FAIL" in user:
            raise RuntimeError("the provider failed")
        if "PAUSE" in user and len(tools) == 1:
            return self._call("change", {"key": "not-secret-1234"})
        return ModelResponse(role="assistant", content=f"used {secret}")

    @staticmethod
    def _call(name: str, args: dict[str, Any]) -> ModelResponse:
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": f"call_{uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ],
        )

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


class _Keys(Toolkit):
    def __init__(self) -> None:
        super().__init__(
            name="keys",
            tools=[self.lookup, self.change],
            requires_confirmation_tools=["change"],
        )

    def lookup(self, key: str, run_context: RunContext) -> str:
        """Look something up with a key."""
        _register_sensitive(SPEC, {"key": key}, run_context)
        return f"looked up with {key}"

    def change(self, key: str, run_context: RunContext) -> str:
        """Change something with a key."""
        _register_sensitive(SPEC, {"key": key}, run_context)
        return f"changed with {key}"


@pytest.fixture
def served(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    import app.factory as factory
    import auth.caller as caller
    import auth.principals as principals_mod
    import auth.router as router_mod
    import config
    import runtime.agents as agents_mod
    import runtime.models as models_mod
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.packs import Deployment
    from auth import issuer
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from db.migrate import ensure_company_tables
    from runtime.guard import RunGuardMiddleware
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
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
    monkeypatch.setattr(models_mod, "_followers", [])
    echo = _Echo()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[echo]))
    agent = Agent(id="keys-agent", name="keys-agent", model=_Script(), tools=[_Keys()])
    monkeypatch.setattr(
        factory, "load_deployment", lambda path: Deployment([agent], [], [], [], {}, [])
    )
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    monkeypatch.setattr(principals_mod, "get_principal_service", lambda: service)
    _forget(bound_engine)
    ensure_company_tables()
    issuer.signing_keys.cache_clear()
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_SYSTEM_ID", "")
    config.reload()
    with ExitStack() as stack:
        base = factory.ixora_base_app()
        base.add_middleware(RunGuardMiddleware)
        base.add_middleware(DefinitionGuardMiddleware)
        base.add_middleware(caller.CallerMiddleware)
        agent_os, _ = factory.create_agent_os(
            name="AgentOS",
            deployment_config_path=None,
            tracing=False,
            company=True,
            durable_queue=True,
            base_app=base,
        )
        client = stack.enter_context(
            TestClient(agent_os.get_app(), base_url="http://localhost:8000")
        )
        key = generate_token()
        service.ensure_bootstrap_admin(hash_token(key))
        admin = _bearer(
            client.post("/auth/token", headers=_bearer(key)).json()["access_token"]
        )
        code = client.post(
            "/auth/users", json={"name": "devuser", "role": "member"}, headers=admin
        ).json()["code"]
        member = _bearer(
            client.post(
                "/auth/login", json={"code": code, "password": PASSWORD}
            ).json()["access_token"]
        )
        try:
            yield SimpleNamespace(
                client=client, member=member, admin=admin, engine=bound_engine
            )
        finally:
            issuer.signing_keys.cache_clear()
    _forget(bound_engine)
    # The accounts these tests mint: other tests count the accounts they find.
    with bound_engine.begin() as conn:
        conn.execute(text("DELETE FROM ai.agno_service_accounts"))


def _wait(
    served: SimpleNamespace,
    run_id: str,
    session_id: str,
    want: tuple[str, ...],
    headers: dict[str, str],
) -> str | None:
    deadline = time.monotonic() + 40
    status = None
    while time.monotonic() < deadline:
        got = served.client.get(
            f"/agents/keys-agent/runs/{run_id}",
            params={"session_id": session_id},
            headers=headers,
        )
        status = got.json().get("status") if got.status_code == 200 else None
        if status in want:
            return status
        time.sleep(0.2)
    return status


@pytest.mark.parametrize("background", ["true", "false"])
def test_a_persons_service_accounts_share_one_budget(
    served: SimpleNamespace, background: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two of a member's service accounts each run one tool with a sensitive
    value, through the queue (no request names the caller) and in the
    request. The values count against the member, in the logs and in the run
    entries, so accounts do not multiply the member's bounds."""
    from collections import OrderedDict

    monkeypatch.setattr(redact, "_sensitive", {})
    monkeypatch.setattr(redact, "_sensitive_order", OrderedDict())
    monkeypatch.setattr(redact, "_runs", OrderedDict())
    for n in range(2):
        minted = served.client.post(
            "/auth/service-accounts",
            json={
                "name": f"bot{n}-{uuid4().hex[:6]}",
                "role": "member",
                "expires_in_days": 30,
                "allow_privileged": True,
            },
            headers=served.member,
        )
        assert minted.status_code == 201, minted.text
        account = _bearer(minted.json()["token"])
        accepted = served.client.post(
            "/agents/keys-agent/runs",
            data={
                "message": f"DONE with key-{uuid4().hex[:12]}",
                "stream": "false",
                "background": background,
            },
            headers=account,
        )
        assert accepted.status_code in (200, 202), accepted.text
        if background == "true":
            run = accepted.json()
            done = ("COMPLETED",)
            assert _wait(served, run["run_id"], run["session_id"], done, account)

    assert {owner: len(kept) for owner, kept in redact._sensitive.items()} == {
        "devuser": 2
    }
    # Run entries; a trace's entry (when tracing is on) has the same owner.
    assert {entry.owner for entry in redact._runs.values()} == {"devuser"}
    runs = [user for user, _ in redact._runs if isinstance(user, str)]
    assert len(runs) == 2 and all(user.startswith("sa:") for user in runs)


def test_a_paused_queued_run_that_is_cancelled_keeps_no_value(
    served: SimpleNamespace,
) -> None:
    """The queue cancels a paused run with a status-only patch
    (``acancel_queued``): the content it stored while paused is masked too."""
    secret = f"key-{uuid4().hex[:12]}"
    accepted = served.client.post(
        "/agents/keys-agent/runs",
        data={
            "message": f"PAUSE with {secret}",
            "stream": "false",
            "background": "true",
        },
        headers=served.member,
    )
    assert accepted.status_code == 202, accepted.text
    run_id, session_id = accepted.json()["run_id"], accepted.json()["session_id"]
    assert _wait(served, run_id, session_id, ("PAUSED",), served.member)

    cancelled = served.client.post(
        f"/agents/keys-agent/runs/{run_id}/cancel",
        params={"session_id": session_id},
        headers=served.member,
    )

    assert cancelled.status_code < 300, cancelled.text
    assert _wait(served, run_id, session_id, ("CANCELLED",), served.member)
    with served.engine.connect() as conn:
        status, held, masked = conn.execute(
            text(
                "SELECT status, strpos(run_data::text, :s) > 0, "
                "strpos(run_data::text, :mask) > 0 FROM ai.agno_runs WHERE run_id = :r"
            ),
            {"s": secret, "mask": redact.MASK, "r": run_id},
        ).one()
    assert (status, held, masked) == ("CANCELLED", False, True)


def test_a_revoked_accounts_queued_run_counts_against_one_shared_bucket(
    served: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The member revokes their service account while its queued run waits:
    the run no longer acts for anyone (``SubmitterInactive``). Its values
    count against one shared bucket, not a fresh one per revoked account."""
    import asyncio
    from collections import OrderedDict

    monkeypatch.setattr(redact, "_sensitive", {})
    monkeypatch.setattr(redact, "_sensitive_order", OrderedDict())
    monkeypatch.setattr(redact, "_runs", OrderedDict())
    real = _Script._next

    async def waits(self: Any, *args: Any, **kwargs: Any) -> ModelResponse:
        messages = kwargs.get("messages", args[0] if args else None)
        if not any(getattr(m, "role", None) == "tool" for m in messages or []):
            await asyncio.sleep(3)  # the worker has claimed the run
        return real(self, messages)

    monkeypatch.setattr(_Script, "ainvoke", waits)
    minted = served.client.post(
        "/auth/service-accounts",
        json={
            "name": f"steer-{uuid4().hex[:6]}",
            "role": "member",
            "expires_in_days": 30,
            "allow_privileged": True,
        },
        headers=served.member,
    )
    assert minted.status_code == 201, minted.text
    account = minted.json()
    accepted = served.client.post(
        "/agents/keys-agent/runs",
        data={
            "message": f"DONE with key-{uuid4().hex[:12]}",
            "stream": "false",
            "background": "true",
        },
        headers=_bearer(account["token"]),
    )
    assert accepted.status_code == 202, accepted.text
    time.sleep(1.5)
    revoked = served.client.delete(
        f"/service-accounts/{account['id']}", headers=served.member
    )
    assert revoked.status_code == 204, revoked.text

    deadline = time.monotonic() + 30
    while not redact._sensitive and time.monotonic() < deadline:
        time.sleep(0.2)
    assert list(redact._sensitive) == [redact.INACTIVE_OWNER]
    assert {entry.owner for entry in redact._runs.values()} == {redact.INACTIVE_OWNER}
