"""Tests for the auth module — service, middleware, rate limiter, and router."""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from auth.rate_limit import RateLimiter
from auth.service import KEY_PREFIX, AuthService

# ===========================================================================
# AuthService — unit tests (no DB required)
# ===========================================================================


class TestKeyGeneration:
    def test_generate_key_has_prefix(self) -> None:
        key = AuthService.generate_key()
        assert key.startswith(KEY_PREFIX)

    def test_generate_key_is_unique(self) -> None:
        keys = {AuthService.generate_key() for _ in range(100)}
        assert len(keys) == 100

    def test_generate_key_length(self) -> None:
        key = AuthService.generate_key()
        # ixr_ prefix (4) + base64url of 32 bytes (~43 chars)
        assert len(key) > 40

    def test_hash_key_is_sha256(self) -> None:
        key = "ixr_test-key-123"
        expected = hashlib.sha256(key.encode()).hexdigest()
        assert AuthService.hash_key(key) == expected

    def test_hash_key_is_deterministic(self) -> None:
        key = AuthService.generate_key()
        assert AuthService.hash_key(key) == AuthService.hash_key(key)

    def test_hash_key_is_hex(self) -> None:
        h = AuthService.hash_key("anything")
        assert len(h) == 64
        int(h, 16)  # Raises if not valid hex

    def test_get_prefix(self) -> None:
        key = "ixr_abcdefghijklmnop"
        assert AuthService.get_prefix(key) == "ixr_abcdefgh"

    def test_verify_legacy_key_match(self) -> None:
        assert AuthService.verify_legacy_key("secret123", "secret123") is True

    def test_verify_legacy_key_mismatch(self) -> None:
        assert AuthService.verify_legacy_key("wrong", "secret123") is False


# ===========================================================================
# RateLimiter — unit tests
# ===========================================================================


class TestRateLimiter:
    def test_allows_under_limit(self) -> None:
        rl = RateLimiter(max_requests=5, window_seconds=60)
        for _ in range(5):
            allowed, _ = rl.check("test-key")
            assert allowed is True

    def test_blocks_over_limit(self) -> None:
        rl = RateLimiter(max_requests=3, window_seconds=60)
        for _ in range(3):
            rl.check("test-key")
        allowed, headers = rl.check("test-key")
        assert allowed is False
        assert "Retry-After" in headers

    def test_separate_keys_have_separate_limits(self) -> None:
        rl = RateLimiter(max_requests=2, window_seconds=60)
        rl.check("key-a")
        rl.check("key-a")
        allowed, _ = rl.check("key-b")
        assert allowed is True

    def test_headers_include_rate_limit_info(self) -> None:
        rl = RateLimiter(max_requests=10, window_seconds=60)
        _, headers = rl.check("test-key")
        assert "X-RateLimit-Limit" in headers
        assert "X-RateLimit-Remaining" in headers
        assert "X-RateLimit-Reset" in headers
        assert headers["X-RateLimit-Limit"] == "10"

    def test_window_expiry_resets_count(self) -> None:
        """After the window passes, requests are allowed again."""
        rl = RateLimiter(max_requests=1, window_seconds=1)
        rl.check("test-key")
        allowed_before, _ = rl.check("test-key")
        assert allowed_before is False
        time.sleep(1.05)
        allowed_after, _ = rl.check("test-key")
        assert allowed_after is True


# ===========================================================================
# Middleware — integration tests with TestClient
#
# Patches must be active when TestClient is created (middleware __init__)
# AND during requests (_lazy_init + dispatch).
# ===========================================================================


def _build_app() -> FastAPI:
    """Create a minimal FastAPI app with routes (no middleware yet)."""
    from auth.middleware import APIKeyAuthMiddleware

    app = FastAPI()

    @app.get("/health")
    def _health():
        return {"status": "ok"}

    @app.get("/protected")
    def _protected():
        return {"data": "secret"}

    app.add_middleware(APIKeyAuthMiddleware)
    return app


class TestMiddlewareDisabled:
    """When AUTH_ENABLED is not true, everything passes through."""

    def test_no_auth_required(self) -> None:
        with patch.dict(os.environ, {"AUTH_ENABLED": "false"}, clear=False):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/protected")
        assert resp.status_code == 200


class TestMiddlewareExemptPaths:
    """Health and docs endpoints should never require auth."""

    def test_health_exempt(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter"),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/health")
        assert resp.status_code == 200

    def test_docs_exempt(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter"),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/docs")
        assert resp.status_code in (200, 307)


class TestMiddlewareAuthRequired:
    """When auth is enabled, protected endpoints require a valid key."""

    def test_no_header_returns_401(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None
        mock_rl = MagicMock()
        mock_rl.check.return_value = (True, {})
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/protected")
        assert resp.status_code == 401

    def test_invalid_key_returns_401(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None
        mock_rl = MagicMock()
        mock_rl.check.return_value = (True, {})
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/protected", headers={"Authorization": "Bearer bad-key"})
        assert resp.status_code == 401

    def test_valid_key_returns_200(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = {
            "id": uuid4(),
            "name": "test",
            "key_prefix": "ixr_test1234",
            "scopes": ["agents:run"],
        }
        mock_rl = MagicMock()
        mock_rl.check.return_value = (True, {})
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer ixr_valid-key"}
            )
        assert resp.status_code == 200

    def test_empty_bearer_returns_401(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None
        mock_rl = MagicMock()
        mock_rl.check.return_value = (True, {})
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get("/protected", headers={"Authorization": "Bearer "})
        assert resp.status_code == 401

    def test_legacy_os_security_key_works(self) -> None:
        mock_svc = MagicMock()
        mock_svc.verify_key.return_value = None  # API key lookup fails
        mock_rl = MagicMock()
        mock_rl.check.return_value = (True, {})
        with (
            patch.dict(
                os.environ,
                {"AUTH_ENABLED": "true", "OS_SECURITY_KEY": "my-legacy-secret"},
                clear=False,
            ),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer my-legacy-secret"}
            )
        assert resp.status_code == 200

    def test_rate_limit_returns_429(self) -> None:
        mock_svc = MagicMock()
        mock_rl = MagicMock()
        mock_rl.check.return_value = (False, {"Retry-After": "60"})
        with (
            patch.dict(os.environ, {"AUTH_ENABLED": "true"}, clear=False),
            patch("auth.middleware.AuthService", return_value=mock_svc),
            patch("auth.middleware.RateLimiter", return_value=mock_rl),
        ):
            app = _build_app()
            client = TestClient(app)
            resp = client.get(
                "/protected", headers={"Authorization": "Bearer some-key"}
            )
        assert resp.status_code == 429


# ===========================================================================
# Dependencies — unit tests
# ===========================================================================


class TestDependencies:
    def _run(self, coro) -> None:  # type: ignore[no-untyped-def]
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(coro)
        finally:
            loop.close()

    def test_require_scope_admin_bypasses(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("some:scope")
        request = MagicMock()
        request.state.scopes = ["admin"]
        self._run(check(request))

    def test_require_scope_missing_raises_403(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("admin")
        request = MagicMock()
        request.state.scopes = ["agents:run"]
        with pytest.raises(HTTPException) as exc_info:
            self._run(check(request))
        assert exc_info.value.status_code == 403

    def test_require_scope_present_passes(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("agents:run")
        request = MagicMock()
        request.state.scopes = ["agents:run", "teams:run"]
        self._run(check(request))
