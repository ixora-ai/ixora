"""Integration tests for agno 3.0's session-ownership guard (#225).

agno 3.0 added ``assert_session_writable`` to every REST and MCP run route:
a run submitted into an existing session whose ``user_id`` differs from the
caller's returns 404 ``Session not found`` unless the caller is an admin. The
check ignores the user-isolation flag, so it applies to every ``AUTH_ENABLED``
deployment. agno 2.8.5 accepted the run and silently dropped the session write.

Ixora's ``APIKeyAuthMiddleware`` pins the API key id as ``request.state.user_id``
and — under the default ``IXORA_MEMORY_SCOPE=per_system`` fold — the
``<key-id>:system:<connection-id>`` pair (``auth/middleware.py``). Those are the
owner strings the guard compares, so the rule this file pins is: **a session
accepts runs only from the key (and connection) that created it.**

The guard runs before any model call, so these tests need no model — they drive
agno's real ``assert_session_writable`` against real Postgres and the real
``PostgresDb`` adapter, which is where the ownership probe actually happens.
Driving the full ``POST /agents/{id}/runs`` route instead would need an LLM for
the admin-allowed case, which CI cannot run.
"""

from __future__ import annotations

import time
from uuid import uuid4

import pytest
from agno.db.base import SessionType
from agno.db.postgres import PostgresDb
from agno.os.middleware.user_scope import assert_session_writable, caller_is_admin
from agno.session.agent import AgentSession
from fastapi import HTTPException
from sqlalchemy.engine import Engine
from starlette.requests import Request


@pytest.fixture
def agno_db(test_engine: Engine) -> PostgresDb:
    """A real ``PostgresDb`` on the test database.

    Bound to the fixture engine explicitly rather than via
    ``db.session.get_postgres_db()``: that helper reads ``db.engine``'s
    import-time ``db_url``, which still points at the development database.
    """
    return PostgresDb(id="agentos-db-test", db_engine=test_engine)


def _make_session(db: PostgresDb, owner: str | None) -> str:
    """Persist a session row owned by *owner* (None = unowned) and return its id."""
    session_id = str(uuid4())
    now = int(time.time())
    db.upsert_session(
        AgentSession(
            session_id=session_id,
            agent_id="ibmi-agent",
            user_id=owner,
            created_at=now,
            updated_at=now,
        )
    )
    return session_id


async def _writable(db: PostgresDb, session_id: str, caller: str | None, **kw) -> bool:
    """True if a run by *caller* into *session_id* is allowed, False on the 404."""
    try:
        await assert_session_writable(
            db, session_id, caller, session_type=SessionType.AGENT, **kw
        )
        return True
    except HTTPException as exc:
        assert exc.status_code == 404
        assert exc.detail == "Session not found"
        return False


class TestSessionOwnership:
    """Key A creates the session; who else may write to it."""

    async def test_creating_key_may_write(self, agno_db: PostgresDb) -> None:
        key_a = str(uuid4())
        session_id = _make_session(agno_db, key_a)
        assert await _writable(agno_db, session_id, key_a) is True

    async def test_other_key_is_refused(self, agno_db: PostgresDb) -> None:
        key_a, key_b = str(uuid4()), str(uuid4())
        session_id = _make_session(agno_db, key_a)
        assert await _writable(agno_db, session_id, key_b) is False

    async def test_admin_bypasses(self, agno_db: PostgresDb) -> None:
        """The admin bypass is what #193's ``admin_scope`` stamp unlocks: without
        it ``caller_is_admin`` is False for every ixora key and no key can
        recover another key's session."""
        key_a, key_b = str(uuid4()), str(uuid4())
        session_id = _make_session(agno_db, key_a)
        assert await _writable(agno_db, session_id, key_b, is_admin=True) is True

    async def test_unowned_session_accepts_any_caller(
        self, agno_db: PostgresDb
    ) -> None:
        """``user_id IS NULL`` sessions stay shared — this is what keeps
        ``AUTH_ENABLED=false`` deployments and the eval suite working."""
        session_id = _make_session(agno_db, None)
        assert await _writable(agno_db, session_id, str(uuid4())) is True

    async def test_unknown_session_is_allowed(self, agno_db: PostgresDb) -> None:
        """A session id that does not exist yet is a *create*, not an intrusion."""
        assert await _writable(agno_db, str(uuid4()), str(uuid4())) is True


class TestPerSystemConnectionFold:
    """With ``IXORA_MEMORY_SCOPE=per_system`` (the default) the middleware folds
    the connection into ``user_id``, so one key on two connections is two owners
    — switching ``X-System-Connection`` pins the old session read-only."""

    async def test_same_key_other_connection_is_refused(
        self, agno_db: PostgresDb
    ) -> None:
        key = uuid4()
        conn_a, conn_b = uuid4(), uuid4()
        session_id = _make_session(agno_db, f"{key}:system:{conn_a}")
        assert await _writable(agno_db, session_id, f"{key}:system:{conn_b}") is False

    async def test_same_key_same_connection_may_write(
        self, agno_db: PostgresDb
    ) -> None:
        key, conn = uuid4(), uuid4()
        owner = f"{key}:system:{conn}"
        session_id = _make_session(agno_db, owner)
        assert await _writable(agno_db, session_id, owner) is True

    async def test_unfolded_key_cannot_write_folded_session(
        self, agno_db: PostgresDb
    ) -> None:
        """A stack flipped from ``shared`` to ``per_system`` changes the owner
        string, so pre-flip sessions stop accepting runs (the migration warning
        in ``auth/README.md``)."""
        key = uuid4()
        session_id = _make_session(agno_db, f"{key}:system:{uuid4()}")
        assert await _writable(agno_db, session_id, str(key)) is False


class TestAdminScopeCoupling:
    """``is_admin`` above is ``caller_is_admin(request)`` on the real routes, and
    that reads the ``admin_scope`` stamp ``APIKeyAuthMiddleware`` sets (#193)."""

    @staticmethod
    def _request(**state) -> Request:
        request = Request({"type": "http", "method": "POST", "path": "/", "state": {}})
        for key, value in state.items():
            setattr(request.state, key, value)
        return request

    def test_stamped_admin_key_is_admin(self) -> None:
        # Exactly what auth/middleware.py stamps for an admin ixr_ key.
        request = self._request(scopes=["admin"], admin_scope="admin")
        assert caller_is_admin(request) is True

    def test_stamped_non_admin_key_is_not_admin(self) -> None:
        """The stamp names the admin scope; it does not grant it."""
        request = self._request(scopes=["agents:run"], admin_scope="admin")
        assert caller_is_admin(request) is False

    def test_without_the_stamp_no_ixora_key_is_admin(self) -> None:
        """agno falls back to its own ``agent_os:admin``, which no ixr_ key
        carries — the pre-#193 behaviour this guard would otherwise strand."""
        request = self._request(scopes=["admin"])
        assert caller_is_admin(request) is False
