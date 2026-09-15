"""Tier 3 HTTP tests: ``auth.middleware.APIKeyAuthMiddleware`` dispatch.

Each test below maps to one branch of ``dispatch()`` (see
``auth/middleware.py:262-365``). We use FastAPI's TestClient against a
minimal app with the real middleware installed.

The 14 branches covered:

| Branch                                            | Status | Test                                            |
|---------------------------------------------------|--------|-------------------------------------------------|
| AUTH_ENABLED!=true                                | 200    | TestDisabled.test_no_auth_required              |
| Exempt path (/health)                             | 200    | TestExemptPaths.test_health_exempt              |
| Exempt path (/docs)                               | 307/200| TestExemptPaths.test_docs_exempt                |
| OPTIONS request                                   | 200    | TestExemptPaths.test_options_exempt             |
| Missing Authorization header                      | 401    | TestAuthFailures.test_no_header_returns_401     |
| Empty bearer token                                | 401    | TestAuthFailures.test_empty_bearer_returns_401  |
| Invalid token                                     | 401    | TestAuthFailures.test_invalid_token_returns_401 |
| IP rate-limited                                   | 429    | TestRateLimit.test_ip_rate_limit_returns_429    |
| Per-key rate-limited                              | 429    | TestRateLimit.test_per_key_rate_limit_returns_429|
| OS_SECURITY_KEY legacy match                      | 200    | TestLegacy.test_os_security_key_works           |
| Valid API key                                     | 200    | TestSuccess.test_valid_key_returns_200          |
| MCP_AUTH_MODE=ibmi + connection ok                | 200+H  | TestMcpMode.test_status_header_ok               |
| MCP_AUTH_MODE=ibmi + invalid x-system-connection  | 400    | TestMcpMode.test_invalid_connection_returns_400 |
| MCP_AUTH_MODE=ibmi + no default connection        | 200+H  | TestMcpMode.test_no_connection_status           |
| Internal service token match                      | 200    | TestInternalServiceToken.test_matching_token_admitted |
| Internal service token mismatch                   | 401    | TestInternalServiceToken.test_other_bearer_rejected |
| Internal service token unset on app.state         | 401    | TestInternalServiceToken.test_unset_token_rejected |
| Internal token + ibmi: owner names a connection   | 200+H  | TestInternalServiceToken.test_ibmi_resolves_owner_connection |
| Internal token + ibmi: owner's default connection | 200+H  | TestInternalServiceToken.test_ibmi_owner_default_connection |
| Internal token + ibmi: pinned connection gone     | 400    | TestInternalServiceToken.test_ibmi_missing_pinned_connection_400 |
| Internal token + ibmi: no usable owner            | 200+H  | TestInternalServiceToken.test_ibmi_unowned_schedule_no_connection |
| Internal token: owner key valid                   | 200    | TestInternalServiceToken.test_owner_key_checked_before_admission |
| Internal token: owner key revoked/expired/...     | 401    | TestInternalServiceToken.test_owner_key_must_be_valid |
| Internal token + ibmi: owner key revoked          | 401    | TestInternalServiceToken.test_ibmi_revoked_owner_mints_nothing |
"""

from __future__ import annotations

import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import Depends, Request
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Helpers — keep test setup thin and readable
# ---------------------------------------------------------------------------


def _patch_middleware(
    auth_service: MagicMock | None = None,
    rate_limiter: MagicMock | None = None,
    env: dict[str, str] | None = None,
) -> tuple[Any, Any, Any]:
    """Return a (env_patch, svc_patch, rl_patch) tuple of context managers."""
    return (
        patch.dict(os.environ, env or {}, clear=False),
        patch("auth.middleware.AuthService", return_value=auth_service or MagicMock()),
        patch("auth.middleware.RateLimiter", return_value=rate_limiter or MagicMock()),
    )


def _valid_key_meta() -> dict[str, Any]:
    return {
        "id": uuid4(),
        "name": "test",
        "key_prefix": "ixr_test1234",
        "scopes": ["agents:run"],
    }


# ---------------------------------------------------------------------------
# AUTH_ENABLED=false → passthrough
# ---------------------------------------------------------------------------


class TestDisabled:
    def test_no_auth_required(self, build_app) -> None:
        with patch.dict(os.environ, {"AUTH_ENABLED": "false"}, clear=False):
            client = TestClient(build_app())
            resp = client.get("/protected")
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Exempt paths
# ---------------------------------------------------------------------------


class TestExemptPaths:
    def test_health_exempt(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/health")
        assert resp.status_code == 200

    def test_docs_exempt(self, build_app, mock_auth_service, mock_rate_limiter) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/docs")
        # FastAPI returns the Swagger HTML at /docs (200) or might redirect
        assert resp.status_code in (200, 307)

    def test_mounted_instance_health_exempt(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """``app.multi_main`` mounts each AgentOS instance under a prefix, so
        its liveness route is ``/full/health`` — that must still bypass auth."""
        from fastapi import FastAPI

        def _mount_instance(app: FastAPI) -> None:
            instance = FastAPI()

            @instance.get("/health")
            def _instance_health() -> dict[str, str]:
                return {"status": "ok"}

            app.mount("/full", instance)

        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app(_mount_instance))
            resp = client.get("/full/health")
        assert resp.status_code == 200

    def test_options_exempt(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.options("/protected")
        # OPTIONS is exempt regardless of auth
        assert resp.status_code in (200, 405)


# ---------------------------------------------------------------------------
# Auth failures
# ---------------------------------------------------------------------------


class TestAuthFailures:
    def test_no_header_returns_401(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/protected")
        assert resp.status_code == 401
        assert resp.headers.get("WWW-Authenticate") == "Bearer"

    def test_invalid_token_returns_401(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        mock_auth_service.verify_key.return_value = None
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/protected", headers={"Authorization": "Bearer bad-key"})
        assert resp.status_code == 401
        assert resp.headers.get("WWW-Authenticate") == "Bearer"

    def test_empty_bearer_returns_401(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/protected", headers={"Authorization": "Bearer "})
        assert resp.status_code == 401

    def test_non_bearer_scheme_returns_401(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get("/protected", headers={"Authorization": "Basic abc"})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


class TestRateLimit:
    def test_ip_rate_limit_returns_429(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        # IP bucket blocks immediately
        mock_rate_limiter.check.return_value = (False, {"Retry-After": "60"})
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer some-key"}
            )
        assert resp.status_code == 429
        assert resp.headers.get("Retry-After") == "60"

    def test_per_key_rate_limit_returns_429(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """IP bucket allows; per-key bucket blocks after authentication."""
        # First call (IP bucket) allows, second call (per-key) blocks
        mock_rate_limiter.check.side_effect = [
            (True, {}),
            (False, {"Retry-After": "30"}),
        ]
        mock_auth_service.verify_key.return_value = _valid_key_meta()
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer good-key"}
            )
        assert resp.status_code == 429
        # Per-key rate-limit is checked AFTER auth, so verify_key was called
        mock_auth_service.verify_key.assert_called_once_with("good-key")


# ---------------------------------------------------------------------------
# OS_SECURITY_KEY legacy fallback
# ---------------------------------------------------------------------------


class TestLegacy:
    def test_os_security_key_works(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        # API key lookup fails; legacy key matches
        mock_auth_service.verify_key.return_value = None
        env, svc, rl = _patch_middleware(
            mock_auth_service,
            mock_rate_limiter,
            {"AUTH_ENABLED": "true", "OS_SECURITY_KEY": "my-legacy-secret"},
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer my-legacy-secret"}
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == "__legacy__"
        assert "admin" in body["scopes"]


# ---------------------------------------------------------------------------
# Success path
# ---------------------------------------------------------------------------


class TestSuccess:
    def test_valid_key_returns_200(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        meta = _valid_key_meta()
        mock_auth_service.verify_key.return_value = meta
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer valid-key"}
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user_id"] == str(meta["id"])
        assert body["scopes"] == meta["scopes"]


# ---------------------------------------------------------------------------
# MCP_AUTH_MODE=ibmi — multi-user mode
# ---------------------------------------------------------------------------


def _patch_for_mcp(
    env_extra: dict[str, str] | None = None,
    connection: dict[str, Any] | None = None,
    connection_by_name: dict[str, Any] | None = None,
    token_value: str | None = "fake-token",
) -> Any:
    """Return a single context manager that sets env + patches services for
    ``MCP_AUTH_MODE=ibmi``. The ``AuthService``, ``ConnectionsService`` and
    token-manager mocks are exposed on the returned stack as ``.auth_svc``,
    ``.conn_svc`` and ``.token_mgr`` so tests can assert which lookup ran."""
    from contextlib import ExitStack

    from cryptography.fernet import Fernet

    env = {
        "AUTH_ENABLED": "true",
        "MCP_AUTH_MODE": "ibmi",
        "AUTH_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    env.update(env_extra or {})

    # AuthService mock — verify_key returns valid meta; any schedule owner is
    # a valid key unless a test says otherwise.
    auth_svc = MagicMock()
    auth_svc.verify_key.return_value = _valid_key_meta()
    auth_svc.key_invalid_reason.return_value = None

    # RateLimiter mock — always allow
    rl = MagicMock()
    rl.check.return_value = (True, {})

    # ConnectionsService mock
    conn_svc = MagicMock()
    if connection_by_name is not None:
        conn_svc.get_connection_by_name.return_value = connection_by_name
        conn_svc.get_connection.return_value = None
    elif connection is not None:
        conn_svc.get_connection.return_value = connection
        conn_svc.get_connection_by_name.return_value = None
    else:
        conn_svc.get_connection.return_value = None
        conn_svc.get_connection_by_name.return_value = None
    conn_svc.get_default_connection.return_value = (
        connection if connection is not None else None
    )
    conn_svc.get_connection_credentials.return_value = (
        {"host": "h", "port": "8076", "user": "u", "password": "p"}
        if connection is not None
        else None
    )

    # Token manager mock — async get_token
    token_mgr = MagicMock()

    async def _get_token(**kwargs):  # type: ignore[no-untyped-def]
        if token_value is None:
            raise RuntimeError("simulated token failure")
        return token_value

    token_mgr.get_token = AsyncMock(side_effect=_get_token)

    # MCP_AUTH_MODE is read at import time of auth.context — re-import
    # via patch.dict + a reload-equivalent stub: patch the module-level
    # constant directly.
    stack = ExitStack()
    stack.enter_context(patch.dict(os.environ, env, clear=False))
    stack.enter_context(patch("auth.middleware.MCP_AUTH_MODE", "ibmi"))
    stack.enter_context(patch("auth.middleware.AuthService", return_value=auth_svc))
    stack.enter_context(patch("auth.middleware.RateLimiter", return_value=rl))
    stack.enter_context(
        patch("auth.connections.ConnectionsService", return_value=conn_svc)
    )
    stack.enter_context(
        patch("auth.mcp_tokens.get_token_manager", return_value=token_mgr)
    )
    stack.auth_svc = auth_svc
    stack.conn_svc = conn_svc
    stack.token_mgr = token_mgr
    return stack


class TestMcpMode:
    """Multi-user mode adds connection resolution + X-MCP-Auth-Status header."""

    def test_status_header_ok(self, build_app) -> None:
        meta = _valid_key_meta()
        connection = {"id": str(uuid4()), "name": "ibm-prod"}
        with _patch_for_mcp(connection=connection):
            client = TestClient(build_app())
            resp = client.get("/protected", headers={"Authorization": "Bearer good"})
        assert resp.status_code == 200
        assert resp.headers.get("X-MCP-Auth-Status") == "ok"
        _ = meta

    def test_invalid_connection_returns_400(self, build_app) -> None:
        # Pass a connection header that doesn't resolve
        with _patch_for_mcp(connection=None):
            client = TestClient(build_app())
            resp = client.get(
                "/protected",
                headers={
                    "Authorization": "Bearer good",
                    "x-system-connection": "unknown-name",
                },
            )
        assert resp.status_code == 400
        body = resp.json()
        assert body["x_mcp_auth_status"] == "invalid-connection"

    def test_no_connection_status(self, build_app) -> None:
        # No header, no default connection → "no-connection"
        with _patch_for_mcp(connection=None):
            client = TestClient(build_app())
            resp = client.get("/protected", headers={"Authorization": "Bearer good"})
        assert resp.status_code == 200
        assert resp.headers.get("X-MCP-Auth-Status") == "no-connection"


# ---------------------------------------------------------------------------
# AgentOS internal service token — the scheduler executor's loopback call
# ---------------------------------------------------------------------------

INTERNAL_TOKEN = "svc-" + uuid4().hex


def _stamp_internal_token(app: Any) -> None:
    """Do what agno's ``AgentOS.get_app()`` does when the scheduler is on:
    stamp the executor's bearer on the served app's state."""
    app.state.internal_service_token = INTERNAL_TOKEN


def _stamp_and_echo_key(app: Any) -> None:
    """Stamp the token and echo the api-key contextvar the multi-system team
    reads, so the ibmi tests can pin which key the owner header resolved to."""
    from auth.context import current_api_key_id

    _stamp_internal_token(app)

    @app.get("/whoami-key")
    def _whoami_key() -> dict[str, Any]:
        key_id = current_api_key_id.get()
        return {"api_key_id": str(key_id) if key_id else None}


class TestInternalServiceToken:
    """agno 3.0's ScheduleExecutor POSTs the run endpoint over loopback with
    ``Authorization: Bearer <app.state.internal_service_token>`` — a token that
    is in no key table. The middleware must admit it as agno's
    ``__scheduler__`` principal (with agno's internal scopes) and nothing else
    may pass as it."""

    def test_matching_token_admitted(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        from agno.os.auth import INTERNAL_SERVICE_SCOPES

        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected", headers={"Authorization": f"Bearer {INTERNAL_TOKEN}"}
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user_id"] == "__scheduler__"
        assert body["scopes"] == list(INTERNAL_SERVICE_SCOPES)
        assert "admin" not in body["scopes"]
        # Accepted ahead of the key table, not by falling through to it.
        mock_auth_service.verify_key.assert_not_called()

    def test_other_bearer_rejected(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """A stamped token makes only itself valid — an unrelated bearer still
        goes through the key table and is refused there."""
        mock_auth_service.verify_key.return_value = None
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected", headers={"Authorization": f"Bearer {INTERNAL_TOKEN}x"}
            )
        assert resp.status_code == 401
        mock_auth_service.verify_key.assert_called_once_with(f"{INTERNAL_TOKEN}x")

    def test_unset_token_rejected(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """Without a scheduler there is no token on ``app.state``; the value
        the executor would have sent is just an unknown key."""
        mock_auth_service.verify_key.return_value = None
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app())
            resp = client.get(
                "/protected", headers={"Authorization": f"Bearer {INTERNAL_TOKEN}"}
            )
        assert resp.status_code == 401
        mock_auth_service.verify_key.assert_called_once_with(INTERNAL_TOKEN)

    # -- The owner must still be a valid key, in every MCP_AUTH_MODE ----------

    def test_owner_key_checked_before_admission(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """A live owner is admitted; its key id is checked by id (the bearer
        is the internal token, so the key table is never consulted by hash)."""
        key_id = uuid4()
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected",
                headers={
                    "Authorization": f"Bearer {INTERNAL_TOKEN}",
                    "X-Schedule-Owner": str(key_id),
                },
            )
        assert resp.status_code == 200
        assert resp.json()["user_id"] == "__scheduler__"
        mock_auth_service.key_invalid_reason.assert_called_once_with(key_id)
        mock_auth_service.verify_key.assert_not_called()

    @pytest.mark.parametrize("reason", ["revoked", "expired", "inactive", "unknown"])
    def test_owner_key_must_be_valid(
        self, build_app, mock_auth_service, mock_rate_limiter, reason
    ) -> None:
        """Revoking (or expiring) a key is the only kill switch for the
        schedules it created: once the owner would no longer verify as an
        interactive caller, its fired runs are refused with the reason."""
        key_id = uuid4()
        mock_auth_service.key_invalid_reason.return_value = reason
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected",
                headers={
                    "Authorization": f"Bearer {INTERNAL_TOKEN}",
                    "X-Schedule-Owner": f"{key_id}:system:{uuid4()}",
                },
            )
        assert resp.status_code == 401
        assert resp.json()["detail"] == f"Schedule owner API key {key_id} is {reason}"
        mock_auth_service.key_invalid_reason.assert_called_once_with(key_id)

    # -- MCP_AUTH_MODE=ibmi: the fired run needs the *owner's* IBM i token ----

    def test_ibmi_resolves_owner_connection(self, build_app) -> None:
        """A per_system owner ``<key>:system:<conn>`` pins the connection the
        schedule was created on; the caller identity stays the sentinel."""
        from urllib.parse import quote

        key_id, conn_id = uuid4(), uuid4()
        connection = {"id": str(conn_id), "name": "ibm-prod"}
        stack = _patch_for_mcp(connection=connection)
        with stack:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_and_echo_key))
            headers = {
                "Authorization": f"Bearer {INTERNAL_TOKEN}",
                "X-Schedule-Owner": quote(f"{key_id}:system:{conn_id}", safe=""),
            }
            resp = client.get("/protected", headers=headers)
            who = client.get("/whoami-key", headers=headers)
        assert resp.status_code == 200
        assert resp.headers.get("X-MCP-Auth-Status") == "ok"
        # Not folded to "<key>:<scope>": agno's run routes keep the executor's
        # form user_id (the owner) only while state.user_id is the sentinel.
        assert resp.json()["user_id"] == "__scheduler__"
        stack.auth_svc.key_invalid_reason.assert_called_with(key_id)
        stack.conn_svc.get_connection.assert_called_with(conn_id, key_id)
        stack.conn_svc.get_default_connection.assert_not_called()
        assert who.json()["api_key_id"] == str(key_id)

    def test_ibmi_revoked_owner_mints_nothing(self, build_app) -> None:
        """A revoked owner's stored IBM i credentials must not be touched:
        no connection lookup, no decrypt, no MCP token — the run is refused
        before resolution rather than falling back to any connection."""
        key_id, conn_id = uuid4(), uuid4()
        connection = {"id": str(conn_id), "name": "ibm-prod"}
        stack = _patch_for_mcp(connection=connection)
        stack.auth_svc.key_invalid_reason.return_value = "revoked"
        with stack:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected",
                headers={
                    "Authorization": f"Bearer {INTERNAL_TOKEN}",
                    "X-Schedule-Owner": f"{key_id}:system:{conn_id}",
                },
            )
        assert resp.status_code == 401
        assert resp.json()["detail"] == f"Schedule owner API key {key_id} is revoked"
        assert "X-MCP-Auth-Status" not in resp.headers
        stack.conn_svc.get_connection.assert_not_called()
        stack.conn_svc.get_default_connection.assert_not_called()
        stack.conn_svc.get_connection_credentials.assert_not_called()
        stack.token_mgr.get_token.assert_not_called()

    def test_ibmi_owner_default_connection(self, build_app) -> None:
        """A bare key id (shared scope) or a memory_namespace scope names no
        connection, so the owner's default is used."""
        from urllib.parse import quote

        key_id = uuid4()
        connection = {"id": str(uuid4()), "name": "ibm-prod"}
        for owner in (str(key_id), f"{key_id}:shared-prod"):
            stack = _patch_for_mcp(connection=connection)
            with stack:
                _rebuild_config()
                client = TestClient(build_app(extra_routes=_stamp_internal_token))
                resp = client.get(
                    "/protected",
                    headers={
                        "Authorization": f"Bearer {INTERNAL_TOKEN}",
                        "X-Schedule-Owner": quote(owner, safe=""),
                    },
                )
            assert resp.status_code == 200, owner
            assert resp.headers.get("X-MCP-Auth-Status") == "ok"
            stack.conn_svc.get_default_connection.assert_called_once_with(key_id)
            stack.conn_svc.get_connection.assert_not_called()

    def test_ibmi_missing_pinned_connection_400(self, build_app) -> None:
        """The pinned connection was deleted: refuse rather than silently run
        the schedule against whatever the key's default is now."""
        key_id, conn_id = uuid4(), uuid4()
        with _patch_for_mcp(connection=None):
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get(
                "/protected",
                headers={
                    "Authorization": f"Bearer {INTERNAL_TOKEN}",
                    "X-Schedule-Owner": f"{key_id}:system:{conn_id}",
                },
            )
        assert resp.status_code == 400
        assert resp.json()["x_mcp_auth_status"] == "invalid-connection"
        assert str(conn_id) in resp.json()["detail"]

    @pytest.mark.parametrize("owner", [None, "__legacy__"])
    def test_ibmi_unowned_schedule_no_connection(self, build_app, owner) -> None:
        """No header (unowned schedule) or an owner that is no API key (the
        legacy OS_SECURITY_KEY) has no connections to resolve."""
        connection = {"id": str(uuid4()), "name": "ibm-prod"}
        stack = _patch_for_mcp(connection=connection)
        headers = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
        if owner is not None:
            headers["X-Schedule-Owner"] = owner
        with stack:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_stamp_internal_token))
            resp = client.get("/protected", headers=headers)
        assert resp.status_code == 200
        assert resp.headers.get("X-MCP-Auth-Status") == "no-connection"
        assert resp.json()["user_id"] == "__scheduler__"
        # Nothing names a key, so there is no key to check.
        stack.auth_svc.key_invalid_reason.assert_not_called()
        stack.conn_svc.get_default_connection.assert_not_called()


# ---------------------------------------------------------------------------
# MCP_AUTH_MODE=ibmi initialization failure (missing AUTH_ENCRYPTION_KEY)
# ---------------------------------------------------------------------------


class TestInitializationFailure:
    def test_missing_encryption_key_logs_error(
        self, build_app, mock_auth_service, mock_rate_limiter, monkeypatch, caplog
    ) -> None:
        """When MCP_AUTH_MODE=ibmi but AUTH_ENCRYPTION_KEY is missing,
        ``_lazy_init`` logs the diagnostic and the request still proceeds
        through the standard auth path (no MCP token resolution)."""
        import logging

        monkeypatch.delenv("AUTH_ENCRYPTION_KEY", raising=False)
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.MCP_AUTH_MODE", "ibmi"),
            patch("auth.middleware.AuthService", return_value=mock_auth_service),
            patch("auth.middleware.RateLimiter", return_value=mock_rate_limiter),
            caplog.at_level(logging.ERROR),
        ):
            client = TestClient(build_app())
            client.get("/protected", headers={"Authorization": "Bearer x"})
        # The middleware logged the encryption key requirement
        assert any("AUTH_ENCRYPTION_KEY" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Path stripping (/health/ → /health)
# ---------------------------------------------------------------------------


class TestPathHandling:
    def test_trailing_slash_treated_as_exempt(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            client = TestClient(build_app())
            # /health/ should still hit the exemption (rstrip"/")
            resp = client.get("/health/")
        # FastAPI may 307 redirect /health/ to /health, but the middleware
        # exempts both before any redirect handling.
        assert resp.status_code in (200, 307, 404)


# ---------------------------------------------------------------------------
# Helper-method extractions are covered indirectly above. Sanity: verify
# that _check_rate_limit and _authenticate are still importable.
# ---------------------------------------------------------------------------


class TestHelperExtractions:
    def test_check_rate_limit_attribute_present(self) -> None:
        from auth.middleware import APIKeyAuthMiddleware

        assert hasattr(APIKeyAuthMiddleware, "_check_rate_limit")
        assert hasattr(APIKeyAuthMiddleware, "_authenticate")

    def test_authenticate_returns_none_when_service_missing(self) -> None:
        """Direct unit invocation of _authenticate against a stubbed instance."""
        from auth.middleware import APIKeyAuthMiddleware

        instance = APIKeyAuthMiddleware.__new__(APIKeyAuthMiddleware)
        instance._auth_service = None
        assert instance._authenticate("anything") is None


@pytest.mark.parametrize(
    "method,path,expected_one_of",
    [
        ("GET", "/health", (200,)),
        ("GET", "/healthz", (200, 404)),  # /healthz isn't routed in our app
        ("GET", "/openapi.json", (200,)),
        ("GET", "/favicon.ico", (404,)),  # exempt but not routed
        ("OPTIONS", "/protected", (200, 405)),
    ],
)
def test_exempt_combinations(
    build_app, mock_auth_service, mock_rate_limiter, method, path, expected_one_of
) -> None:
    """All exempt paths/methods bypass auth (no 401, regardless of routing)."""
    env, svc, rl = _patch_middleware(
        mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
    )
    with env, svc, rl:
        client = TestClient(build_app())
        resp = client.request(method, path)
    assert resp.status_code in expected_one_of


# ---------------------------------------------------------------------------
# agno 2.8 discovery/service-account surfaces stay gated (not exempt)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/info", "/service-accounts"])
def test_agno_28_surfaces_require_auth(
    build_app, mock_auth_service, mock_rate_limiter, path
) -> None:
    """agno 2.8 auto-adds GET /info (agnoctl discovery — leaks version and
    auth topology) and /service-accounts. Neither is in EXEMPT_PATHS, so on
    AUTH_ENABLED deployments the middleware must 401 them before routing."""
    env, svc, rl = _patch_middleware(
        mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
    )
    with env, svc, rl:
        client = TestClient(build_app())
        resp = client.get(path)
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# agno 3.0 admin-scope stamp (#193)
# ---------------------------------------------------------------------------


def _queue_gate_route(app: Any) -> None:
    """Mount a route behind agno's real ``_require_queue_admin`` dependency.

    ``build_app`` mounts a bare FastAPI with no ``queue_worker`` on
    ``app.state``, so agno's own ``/queue/*`` routes would 503 inside
    ``_get_store`` before the gate ever runs. Depending on the gate directly
    exercises the identical code path the durable-queue router installs
    (``get_queue_router`` puts it in ``dependencies=[...]``).

    The route echoes the whole auth state, not just ``admin_scope``: a 200 on
    its own proves nothing here, because a middleware that short-circuits on
    ``AUTH_ENABLED=false`` also returns 200. The echoed state is what pins
    *which* path produced it.
    """
    from agno.os.routers.job_queue.router import _require_queue_admin

    @app.get("/queue-gated", dependencies=[Depends(_require_queue_admin)])
    def _gated(request: Request) -> dict[str, Any]:
        return {
            "admin_scope": getattr(request.state, "admin_scope", None),
            "authenticated": getattr(request.state, "authenticated", False),
            "user_id": getattr(request.state, "user_id", None),
            "scopes": getattr(request.state, "scopes", None),
        }


# agno raises this verbatim in ``_require_queue_admin``; asserting on it
# distinguishes the gate's 403 from any other 403 on the way to the route.
QUEUE_ADMIN_DENIED = "Job queue operations require an admin scope"


def _rebuild_config() -> None:
    """Drop the cached ``config`` singleton so the *next* settings access
    re-reads the env patch this test just entered.

    ``APIKeyAuthMiddleware.__init__`` reads ``settings.auth.enabled`` once, and
    ``settings`` is a frozen singleton. The tier's autouse fixtures import
    ``auth.context``, which touches ``settings`` at module import — before the
    test body enters its ``patch.dict(os.environ, ...)`` — so whichever test
    runs first in a session can otherwise leave the singleton built from the
    ambient environment, with ``AUTH_ENABLED`` unset. Calling this inside the
    patch makes each case below independent of test order.
    """
    from config import reload as reload_config

    reload_config()


class TestAdminScopeStamp:
    """agno 3.0 gates ``/queue/*`` on ``request.state.admin_scope``; the
    middleware stamps ixora's own ``admin`` as that scope name in both auth
    branches so admin ``ixr_`` keys — and the legacy key — pass the gate."""

    def test_admin_key_passes_gate(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        meta = _valid_key_meta() | {"scopes": ["admin"]}
        mock_auth_service.verify_key.return_value = meta
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_queue_gate_route))
            resp = client.get(
                "/queue-gated", headers={"Authorization": "Bearer admin-key"}
            )
        assert resp.status_code == 200
        body = resp.json()
        # The API-key branch ran — this is not a disabled-auth passthrough ...
        assert body["authenticated"] is True
        assert body["user_id"] == str(meta["id"])
        assert body["scopes"] == ["admin"]
        # ... and it stamped the scope name agno's gate reads.
        assert body["admin_scope"] == "admin"

    def test_non_admin_key_is_forbidden(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        """The stamp names the admin scope, it does not grant it."""
        # _valid_key_meta() carries agents:run only.
        mock_auth_service.verify_key.return_value = _valid_key_meta()
        env, svc, rl = _patch_middleware(
            mock_auth_service, mock_rate_limiter, {"AUTH_ENABLED": "true"}
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_queue_gate_route))
            resp = client.get(
                "/queue-gated", headers={"Authorization": "Bearer run-only-key"}
            )
        assert resp.status_code == 403
        # agno's gate produced this, and it only reaches the scope check once
        # the middleware has stamped an identity — a passthrough would be 200.
        assert resp.json()["detail"] == QUEUE_ADMIN_DENIED

    def test_legacy_os_security_key_passes_gate(
        self, build_app, mock_auth_service, mock_rate_limiter
    ) -> None:
        mock_auth_service.verify_key.return_value = None
        env, svc, rl = _patch_middleware(
            mock_auth_service,
            mock_rate_limiter,
            {"AUTH_ENABLED": "true", "OS_SECURITY_KEY": "my-legacy-secret"},
        )
        with env, svc, rl:
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_queue_gate_route))
            resp = client.get(
                "/queue-gated", headers={"Authorization": "Bearer my-legacy-secret"}
            )
        assert resp.status_code == 200
        body = resp.json()
        # The legacy branch ran — this is not a disabled-auth passthrough.
        assert body["authenticated"] is True
        assert body["user_id"] == "__legacy__"
        assert body["admin_scope"] == "admin"

    def test_auth_disabled_still_reaches_gate(self, build_app) -> None:
        """With ``AUTH_ENABLED=false`` the middleware stamps neither scopes nor
        user_id, so agno reads "no JWT enforcement on this deployment" and lets
        the request through — open deployments keep their open ``/queue/*``."""
        with patch.dict(os.environ, {"AUTH_ENABLED": "false"}, clear=False):
            _rebuild_config()
            client = TestClient(build_app(extra_routes=_queue_gate_route))
            resp = client.get("/queue-gated")
        assert resp.status_code == 200
        body = resp.json()
        # Nothing stamped: agno reads "no JWT enforcement" and does not gate.
        assert body["authenticated"] is False
        assert body["user_id"] is None
        assert body["scopes"] is None
        assert body["admin_scope"] is None
