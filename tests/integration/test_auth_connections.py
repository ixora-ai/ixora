"""Integration tests for ``auth.connections.ConnectionsService``.

Real Postgres + Fernet encryption. Each test runs inside a savepoint and
rolls back. Verifies CRUD, default-connection semantics, redaction, and
credential decryption.
"""

from __future__ import annotations

from typing import Callable
from uuid import UUID, uuid4

from sqlalchemy.engine import Engine

from auth.connections import ConnectionsService


class TestCreateAndRead:
    def test_create_round_trip(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        record = svc.create_connection(
            api_key_id=api_key_id,
            name="ibm-prod",
            host="prod.example.com",
            ibmi_user="QSECOFR",
            ibmi_password="hunter2",
            port=8076,
            is_default=True,
        )
        assert record["name"] == "ibm-prod"
        assert record["host"] == "prod.example.com"
        # ibmi_user is decrypted on read
        assert record["ibmi_user"] == "QSECOFR"
        # ibmi_password is never returned in safe queries
        assert "ibmi_password" not in record

    def test_get_credentials_decrypts(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        record = svc.create_connection(
            api_key_id=api_key_id,
            name="creds",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
        )
        creds = svc.get_connection_credentials(UUID(str(record["id"])), api_key_id)
        assert creds is not None
        assert creds["user"] == "u"
        assert creds["password"] == "p"
        assert creds["host"] == "h"

    def test_get_by_id_scoped_to_api_key(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        owner = make_api_key("owner")
        intruder = make_api_key("intruder")
        svc = ConnectionsService(engine=bound_engine)
        rec = svc.create_connection(
            api_key_id=owner, name="x", host="h", ibmi_user="u", ibmi_password="p"
        )
        cid = UUID(str(rec["id"]))
        # Owner sees it
        assert svc.get_connection(cid, owner) is not None
        # Intruder does not
        assert svc.get_connection(cid, intruder) is None

    def test_get_by_name(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        svc.create_connection(
            api_key_id=api_key_id,
            name="byname",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
        )
        record = svc.get_connection_by_name("byname", api_key_id)
        assert record is not None
        assert record["name"] == "byname"

    def test_list_orders_default_first(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        svc.create_connection(
            api_key_id=api_key_id,
            name="non-default",
            host="h1",
            ibmi_user="u",
            ibmi_password="p",
        )
        svc.create_connection(
            api_key_id=api_key_id,
            name="default",
            host="h2",
            ibmi_user="u",
            ibmi_password="p",
            is_default=True,
        )
        rows = svc.list_connections(api_key_id)
        assert rows[0]["name"] == "default"

    def test_list_filters_by_api_key(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        owner = make_api_key("o")
        other = make_api_key("other")
        svc = ConnectionsService(engine=bound_engine)
        svc.create_connection(
            api_key_id=owner, name="mine", host="h", ibmi_user="u", ibmi_password="p"
        )
        svc.create_connection(
            api_key_id=other, name="theirs", host="h", ibmi_user="u", ibmi_password="p"
        )
        rows = svc.list_connections(owner)
        names = [r["name"] for r in rows]
        assert names == ["mine"]


class TestDefaults:
    def test_only_one_default_per_api_key(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        svc.create_connection(
            api_key_id=api_key_id,
            name="a",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
            is_default=True,
        )
        svc.create_connection(
            api_key_id=api_key_id,
            name="b",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
            is_default=True,
        )
        # Only "b" should be default now
        default = svc.get_default_connection(api_key_id)
        assert default is not None
        assert default["name"] == "b"

    def test_set_default_flips_atomically(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        a = svc.create_connection(
            api_key_id=api_key_id,
            name="a",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
            is_default=True,
        )
        b = svc.create_connection(
            api_key_id=api_key_id,
            name="b",
            host="h",
            ibmi_user="u",
            ibmi_password="p",
        )
        assert svc.set_default(UUID(str(b["id"])), api_key_id) is True
        default = svc.get_default_connection(api_key_id)
        assert default is not None
        assert default["name"] == "b"
        # Re-fetch a to confirm it was unset
        old_a = svc.get_connection(UUID(str(a["id"])), api_key_id)
        assert old_a is not None
        assert old_a["is_default"] is False


class TestUpdateDelete:
    def test_update_partial(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        record = svc.create_connection(
            api_key_id=api_key_id,
            name="up",
            host="old",
            ibmi_user="u",
            ibmi_password="p",
        )
        cid = UUID(str(record["id"]))
        updated = svc.update_connection(cid, api_key_id, host="new", port=9999)
        assert updated is not None
        assert updated["host"] == "new"
        assert updated["port"] == 9999
        # Unchanged fields preserved
        assert updated["name"] == "up"

    def test_update_re_encrypts_credentials(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        record = svc.create_connection(
            api_key_id=api_key_id,
            name="up2",
            host="h",
            ibmi_user="old-user",
            ibmi_password="old-pass",
        )
        cid = UUID(str(record["id"]))
        svc.update_connection(
            cid, api_key_id, ibmi_user="new-user", ibmi_password="new-pass"
        )
        creds = svc.get_connection_credentials(cid, api_key_id)
        assert creds is not None
        assert creds["user"] == "new-user"
        assert creds["password"] == "new-pass"

    def test_delete(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        record = svc.create_connection(
            api_key_id=api_key_id, name="d", host="h", ibmi_user="u", ibmi_password="p"
        )
        cid = UUID(str(record["id"]))
        assert svc.delete_connection(cid, api_key_id) is True
        assert svc.get_connection(cid, api_key_id) is None

    def test_delete_unknown_returns_false(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        assert svc.delete_connection(uuid4(), api_key_id) is False

    def test_cascade_on_api_key_delete(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        from auth.service import AuthService

        api_key_id = make_api_key()
        conn_svc = ConnectionsService(engine=bound_engine)
        rec = conn_svc.create_connection(
            api_key_id=api_key_id, name="c", host="h", ibmi_user="u", ibmi_password="p"
        )
        cid = UUID(str(rec["id"]))
        # Hard-delete the api_keys row to verify ON DELETE CASCADE
        from sqlalchemy import text

        with bound_engine.begin() as raw:
            raw.execute(
                text("DELETE FROM api_keys WHERE id = :id"),
                {"id": str(api_key_id)},
            )
        assert conn_svc.get_connection(cid, api_key_id) is None
        # AuthService can still operate
        AuthService(engine=bound_engine).list_keys()


class TestTouchLastConnected:
    def test_touch_updates_timestamp(
        self, bound_engine: Engine, make_api_key: Callable[..., UUID]
    ) -> None:
        api_key_id = make_api_key()
        svc = ConnectionsService(engine=bound_engine)
        rec = svc.create_connection(
            api_key_id=api_key_id, name="t", host="h", ibmi_user="u", ibmi_password="p"
        )
        cid = UUID(str(rec["id"]))
        before = svc.get_connection(cid, api_key_id)
        assert before is not None
        assert before["last_connected"] is None
        svc.touch_last_connected(cid, api_key_id)
        after = svc.get_connection(cid, api_key_id)
        assert after is not None
        assert after["last_connected"] is not None
