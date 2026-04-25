"""Integration tests for ``auth.mcp_tokens.MCPTokenManager``.

The RSA + AES-256-GCM exchange is exercised against an in-process fake MCP
server (``httpx.MockTransport``); only the end-to-end ``requires_mcp``
test hits the real ``ibmi-mcp-server``.
"""

from __future__ import annotations

import base64
import json
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from auth.mcp_tokens import MCPAuthError, MCPTokenManager, mcp_header_provider


# ---------------------------------------------------------------------------
# Helpers — generate an RSA keypair and decrypt the encrypted payload to
# verify the manager produced something the real server would accept.
# ---------------------------------------------------------------------------


def _gen_rsa_keypair() -> tuple[bytes, rsa.RSAPrivateKey]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return public_pem, private


def _decrypt_payload(payload: dict[str, str], private: rsa.RSAPrivateKey) -> dict:
    aes_key = private.decrypt(
        base64.b64decode(payload["encryptedSessionKey"]),
        asym_padding.OAEP(
            mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    nonce = base64.b64decode(payload["iv"])
    auth_tag = base64.b64decode(payload["authTag"])
    ciphertext = base64.b64decode(payload["ciphertext"])
    aesgcm = AESGCM(aes_key)
    plaintext = aesgcm.decrypt(nonce, ciphertext + auth_tag, None)
    return json.loads(plaintext.decode())


# ---------------------------------------------------------------------------
# Mock transport that emulates the IBM i MCP auth endpoints
# ---------------------------------------------------------------------------


class _FakeMCPServer:
    def __init__(self) -> None:
        self.public_pem, self.private = _gen_rsa_keypair()
        self.received_payloads: list[dict[str, str]] = []
        self.next_token = "fake-bearer-token-xyz"

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/public-key":
            return httpx.Response(
                200, json={"publicKey": self.public_pem.decode()}
            )
        if request.url.path == "/api/v1/auth":
            payload = json.loads(request.content)
            self.received_payloads.append(payload)
            decrypted = _decrypt_payload(payload, self.private)
            assert "credentials" in decrypted
            return httpx.Response(200, json={"token": self.next_token})
        return httpx.Response(404)


@pytest.fixture
def fake_mcp(monkeypatch: pytest.MonkeyPatch) -> _FakeMCPServer:
    """Patch httpx.AsyncClient so the manager talks to an in-process fake."""
    fake = _FakeMCPServer()
    transport = httpx.MockTransport(fake.handler)

    real_async_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("auth.mcp_tokens.httpx.AsyncClient", patched_client)
    return fake


# ---------------------------------------------------------------------------
# Async tests (asyncio_mode=auto)
# ---------------------------------------------------------------------------


class TestRSAExchange:
    async def test_acquires_token(self, fake_mcp: _FakeMCPServer) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        connection_id = uuid4()
        token = await mgr.get_token(
            connection_id=connection_id,
            host="ibm.example.com",
            port="8076",
            user="QSECOFR",
            password="hunter2",
        )
        assert token == "fake-bearer-token-xyz"
        # Server received exactly one auth request
        assert len(fake_mcp.received_payloads) == 1
        # And the decrypted credentials match what we sent
        decrypted = _decrypt_payload(fake_mcp.received_payloads[0], fake_mcp.private)
        assert decrypted["credentials"]["username"] == "QSECOFR"
        assert decrypted["credentials"]["password"] == "hunter2"
        assert decrypted["request"]["host"] == "ibm.example.com"
        assert decrypted["request"]["port"] == 8076

    async def test_caches_token_per_connection(
        self, fake_mcp: _FakeMCPServer
    ) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        cid = uuid4()
        await mgr.get_token(cid, "h", "8076", "u", "p")
        await mgr.get_token(cid, "h", "8076", "u", "p")
        # Second call hit cache, only one request to fake server
        assert len(fake_mcp.received_payloads) == 1

    async def test_separate_connections_separate_tokens(
        self, fake_mcp: _FakeMCPServer
    ) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        await mgr.get_token(uuid4(), "h", "8076", "u", "p")
        await mgr.get_token(uuid4(), "h", "8076", "u", "p")
        assert len(fake_mcp.received_payloads) == 2

    async def test_invalidate_forces_refresh(
        self, fake_mcp: _FakeMCPServer
    ) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        cid = uuid4()
        await mgr.get_token(cid, "h", "8076", "u", "p")
        mgr.invalidate(cid)
        await mgr.get_token(cid, "h", "8076", "u", "p")
        assert len(fake_mcp.received_payloads) == 2

    async def test_invalidate_all(self, fake_mcp: _FakeMCPServer) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        await mgr.get_token(uuid4(), "h", "8076", "u", "p")
        await mgr.get_token(uuid4(), "h", "8076", "u", "p")
        assert len(mgr._cache) == 2
        mgr.invalidate_all()
        assert len(mgr._cache) == 0
        assert mgr._public_key_pem is None


class TestErrorHandling:
    async def test_auth_failure_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/auth/public-key":
                public, _ = _gen_rsa_keypair()
                return httpx.Response(200, json={"publicKey": public.decode()})
            return httpx.Response(401, text="bad creds")

        transport = httpx.MockTransport(handler)
        real = httpx.AsyncClient

        def patched(*args, **kwargs):
            kwargs["transport"] = transport
            return real(*args, **kwargs)

        monkeypatch.setattr("auth.mcp_tokens.httpx.AsyncClient", patched)

        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        with pytest.raises(MCPAuthError, match="status 401"):
            await mgr.get_token(uuid4(), "h", "8076", "u", "p")

    async def test_public_key_fetch_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        transport = httpx.MockTransport(handler)
        real = httpx.AsyncClient
        monkeypatch.setattr(
            "auth.mcp_tokens.httpx.AsyncClient",
            lambda *a, **k: real(*a, transport=transport, **{kk: vv for kk, vv in k.items() if kk != "transport"}),
        )
        mgr = MCPTokenManager(mcp_base_url="http://fake-mcp")
        with pytest.raises(MCPAuthError, match="public key"):
            await mgr.get_token(uuid4(), "h", "8076", "u", "p")


class TestHeaderProvider:
    def test_no_token_returns_empty(self) -> None:
        from auth.context import mcp_auth_token

        # Ensure no token in context
        token = mcp_auth_token.set("")
        try:
            assert mcp_header_provider() == {}
        finally:
            mcp_auth_token.reset(token)

    def test_token_in_context_injects_bearer(self) -> None:
        from auth.context import mcp_auth_token

        token_handle = mcp_auth_token.set("my-token-abc")
        try:
            headers = mcp_header_provider()
            assert headers == {"Authorization": "Bearer my-token-abc"}
        finally:
            mcp_auth_token.reset(token_handle)


class TestBaseURLNormalization:
    def test_strips_trailing_mcp_segment(self) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://x:3010/mcp")
        assert mgr.mcp_base_url == "http://x:3010"

    def test_strips_trailing_slash(self) -> None:
        mgr = MCPTokenManager(mcp_base_url="http://x:3010/")
        assert mgr.mcp_base_url == "http://x:3010"


# ---------------------------------------------------------------------------
# End-to-end smoke against real ibmi-mcp-server (skipped without MCP)
# ---------------------------------------------------------------------------


@pytest.mark.requires_mcp
class TestRealMCPHealthz:
    async def test_real_mcp_serves_healthz(self) -> None:
        """If MCP is running locally, the smoke check fixture wired it."""
        # If we got here, the requires_mcp marker passed; just hit healthz.
        async with httpx.AsyncClient(timeout=5.0) as client:
            base = "http://localhost:3010"
            resp = await client.get(f"{base}/healthz")
            assert resp.status_code == 200
