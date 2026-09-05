"""Integration tests for ``auth.service.AuthService``.

Real Postgres, savepoint-rollback per test. Verifies the full key
lifecycle: create -> verify -> revoke/rotate, plus expiry/active gating
and the OS_SECURITY_KEY legacy comparison.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.engine import Engine

from auth.service import AuthService


class TestAuthServiceLifecycle:
    def test_create_and_verify(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name="my-key")

        assert record["key"].startswith("ixr_")
        assert record["name"] == "my-key"
        assert record["scopes"] == ["agents:run", "teams:run", "workflows:run"]

        verified = svc.verify_key(record["key"])
        assert verified is not None
        assert UUID(str(verified["id"])) == UUID(str(record["id"]))

    def test_verify_unknown_key(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        assert svc.verify_key("ixr_does-not-exist") is None

    def test_verify_revoked_key(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name="r")
        assert svc.revoke_key(record["id"]) is True
        assert svc.verify_key(record["key"]) is None

    def test_revoke_idempotent(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name="r2")
        assert svc.revoke_key(record["id"]) is True
        assert svc.revoke_key(record["id"]) is False  # already revoked

    def test_verify_expired_key(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        past = datetime.now(timezone.utc) - timedelta(days=1)
        record = svc.create_key(name="exp", expires_at=past)
        assert svc.verify_key(record["key"]) is None

    def test_verify_future_expiry_passes(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        record = svc.create_key(name="exp2", expires_at=future)
        assert svc.verify_key(record["key"]) is not None

    def test_get_key_by_id(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name="g")
        fetched = svc.get_key(record["id"])
        assert fetched is not None
        assert fetched["name"] == "g"

    def test_get_key_unknown_id(self, bound_engine: Engine) -> None:
        from uuid import uuid4

        svc = AuthService(engine=bound_engine)
        assert svc.get_key(uuid4()) is None

    def test_key_invalid_reason_matches_verify_key(self, bound_engine: Engine) -> None:
        """The by-id verdict the scheduler path uses must agree with the
        by-bearer verdict interactive callers get, case by case."""
        from uuid import uuid4

        svc = AuthService(engine=bound_engine)

        live = svc.create_key(name="live")
        assert svc.key_invalid_reason(live["id"]) is None
        assert svc.verify_key(live["key"]) is not None

        revoked = svc.create_key(name="revoked")
        svc.revoke_key(revoked["id"])
        assert svc.key_invalid_reason(revoked["id"]) == "revoked"
        assert svc.verify_key(revoked["key"]) is None

        expired = svc.create_key(
            name="expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1)
        )
        assert svc.key_invalid_reason(expired["id"]) == "expired"
        assert svc.verify_key(expired["key"]) is None

        assert svc.key_invalid_reason(uuid4()) == "unknown"

    def test_list_keys_returns_all(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        svc.create_key(name="a")
        svc.create_key(name="b")
        svc.create_key(name="c")
        keys = svc.list_keys()
        names = [k["name"] for k in keys]
        assert {"a", "b", "c"} <= set(names)
        # Hash and key columns must NOT be exposed
        for k in keys:
            assert "key_hash" not in k
            assert "key" not in k

    def test_rotate_key(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        original = svc.create_key(name="rotateme", scopes=["custom:scope"])
        rotated = svc.rotate_key(original["id"])
        assert rotated is not None
        assert rotated["name"] == "rotateme"
        assert rotated["scopes"] == ["custom:scope"]
        # Original is now revoked
        assert svc.verify_key(original["key"]) is None
        # New key works
        assert svc.verify_key(rotated["key"]) is not None

    def test_rotate_unknown_returns_none(self, bound_engine: Engine) -> None:
        from uuid import uuid4

        svc = AuthService(engine=bound_engine)
        assert svc.rotate_key(uuid4()) is None

    def test_rotate_migrates_connections(self, bound_engine: Engine) -> None:
        from auth.connections import ConnectionsService

        svc = AuthService(engine=bound_engine)
        conns = ConnectionsService(engine=bound_engine)

        original = svc.create_key(name="rotate-conns")
        old_id = UUID(str(original["id"]))
        conns.create_connection(
            api_key_id=old_id,
            name="primary",
            host="h1",
            ibmi_user="u",
            ibmi_password="p",
            is_default=True,
        )
        conns.create_connection(
            api_key_id=old_id,
            name="secondary",
            host="h2",
            ibmi_user="u",
            ibmi_password="p",
        )

        rotated = svc.rotate_key(old_id)
        assert rotated is not None
        new_id = UUID(str(rotated["id"]))

        # Connections moved off the old (revoked) key...
        assert conns.list_connections(old_id) == []
        # ...and onto the new key, with the default selection preserved.
        moved = conns.list_connections(new_id)
        assert {c["name"] for c in moved} == {"primary", "secondary"}
        defaults = [c for c in moved if c["is_default"]]
        assert len(defaults) == 1
        assert defaults[0]["name"] == "primary"


class TestBootstrap:
    def test_bootstrap_creates_master_key(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        master = "ixr_master_test_secret_xyz"
        result = svc.bootstrap_from_env(master)
        assert result is not None
        assert "admin" in result["scopes"]
        verified = svc.verify_key(master)
        assert verified is not None

    def test_bootstrap_idempotent(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        master = "ixr_master_idempotent"
        first = svc.bootstrap_from_env(master)
        assert first is not None
        second = svc.bootstrap_from_env(master)
        assert second is None  # already registered


class TestLastUsedTracking:
    def test_verify_updates_last_used_at(self, bound_engine: Engine) -> None:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name="track")
        # Before any verify call, last_used_at is None
        before = svc.get_key(record["id"])
        assert before is not None
        assert before["last_used_at"] is None
        # After verify, it's populated
        svc.verify_key(record["key"])
        after = svc.get_key(record["id"])
        assert after is not None
        assert after["last_used_at"] is not None
