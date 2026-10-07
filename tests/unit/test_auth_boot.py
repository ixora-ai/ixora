"""The boot step and ``python -m auth invite``, over a stand-in principal service.

``tests/integration/test_principals.py`` runs both against Postgres.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

import auth.__main__ as auth_cli
import auth.bootstrap as bootstrap
from auth.principals import IssuedCode

EXPIRES = datetime(2026, 9, 26, 14, 2, tzinfo=UTC)


class FakeService:
    def __init__(self, *, can_sign_in: bool = False, activated: bool = False) -> None:
        self.can_sign_in = can_sign_in
        self.activated = activated
        self.calls: list[tuple[str, Any]] = []
        self.resynced: list[str] = []

    def ensure_local_principal(self) -> None:
        self.calls.append(("local", None))

    def disable_local_principal(self) -> None:
        self.calls.append(("disable local", None))

    def revoke_bootstrap_keys(self) -> None:
        self.calls.append(("revoke bootstrap", None))

    def ensure_bootstrap_admin(self, sha: str) -> None:
        self.calls.append(("bootstrap", sha))

    def admin_can_sign_in(self) -> bool:
        return self.can_sign_in

    def recover(self, name: str, role: str, *, hours: int) -> IssuedCode:
        if name == "Bad":
            raise ValueError("Invalid user name 'Bad'")
        if role not in ("admin", "member", "ops"):
            raise ValueError(f"no role {role!r}. Roles: admin, member, ops")
        self.calls.append(("recover", (name, role, hours)))
        purpose = "reset" if self.activated else "invite"
        return IssuedCode(name, role, purpose, "ixc_code", EXPIRES)  # type: ignore[arg-type]


def _use(monkeypatch: pytest.MonkeyPatch, fake: FakeService) -> FakeService:
    monkeypatch.setattr(bootstrap, "get_principal_service", lambda: fake)
    monkeypatch.setattr(auth_cli, "get_principal_service", lambda: fake)
    # The shipped roles come first, then the accounts that hold them, before
    # any principal work.
    monkeypatch.setattr(
        bootstrap,
        "reconcile_templates",
        lambda engine: fake.calls.append(("roles", None)),
    )
    monkeypatch.setattr(
        bootstrap,
        "resync_service_accounts",
        lambda engine: fake.calls.append(("resync", None)) or fake.resynced,
    )
    monkeypatch.setattr(bootstrap, "get_engine", lambda: "engine")
    return fake


def test_token_mode_warns_when_no_admin_can_sign_in(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _use(monkeypatch, FakeService())

    bootstrap.bootstrap_auth()

    assert fake.calls == [
        ("roles", None),
        ("resync", None),
        ("disable local", None),
        ("revoke bootstrap", None),
    ]
    assert "python -m auth invite <name> --role admin" in caplog.text


def test_the_bootstrap_hash_is_registered_and_quiets_the_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _use(monkeypatch, FakeService(can_sign_in=True))
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "A" * 64)

    bootstrap.bootstrap_auth()

    assert fake.calls == [
        ("roles", None),
        ("resync", None),
        ("disable local", None),
        ("bootstrap", "a" * 64),
    ]
    assert "No admin can sign in" not in caplog.text


def test_none_mode_creates_the_local_admin_and_allows_jwt_variables(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _use(monkeypatch, FakeService())
    monkeypatch.setenv("IXORA_AUTH", "none")
    monkeypatch.setenv("RUNTIME_ENV", "dev")
    monkeypatch.setenv("JWT_JWKS_FILE", "/tmp/jwks.json")

    bootstrap.bootstrap_auth()

    assert fake.calls == [
        ("roles", None),
        ("resync", None),
        ("local", None),
        ("revoke bootstrap", None),
    ]
    assert "IXORA_AUTH=none" in caplog.text
    assert "No admin can sign in" not in caplog.text


def test_the_boot_logs_the_accounts_it_resynced(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _use(monkeypatch, FakeService(can_sign_in=True))
    fake.resynced = ["ci", "deploy-bot"]

    with caplog.at_level("INFO", logger="auth.bootstrap"):
        bootstrap.bootstrap_auth()

    assert "Resynced 2 service account(s) to their roles: ci, deploy-bot" in caplog.text


def test_none_mode_refuses_to_boot_outside_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _use(monkeypatch, FakeService())
    monkeypatch.setenv("IXORA_AUTH", "none")

    with pytest.raises(RuntimeError, match="needs RUNTIME_ENV=dev"):
        bootstrap.bootstrap_auth()
    assert fake.calls == []


def test_token_mode_refuses_planted_jwt_keys_before_touching_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _use(monkeypatch, FakeService())
    monkeypatch.setenv("JWT_VERIFICATION_KEY", "planted")
    monkeypatch.setenv("JWT_JWKS_FILE", "/tmp/jwks.json")

    with pytest.raises(RuntimeError, match="JWT_VERIFICATION_KEY and JWT_JWKS_FILE"):
        bootstrap.bootstrap_auth()
    assert fake.calls == []


def test_invite_prints_the_code_alone_on_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _use(monkeypatch, FakeService())

    assert auth_cli.main(["invite", "ops", "--role", "admin"]) == 0

    out, err = capsys.readouterr()
    assert out == "ixc_code\n"
    assert (
        "Invited ops (admin). One-time code, expires 2026-09-26 14:02 UTC (72 h)" in err
    )
    assert "ixora instances add" in err
    assert fake.calls == [("recover", ("ops", "admin", 72))]


def test_invite_takes_any_existing_role(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _use(monkeypatch, FakeService())

    assert auth_cli.main(["invite", "devuser", "--role", "ops"]) == 0
    assert fake.calls == [("recover", ("devuser", "ops", 72))]
    assert auth_cli.main(["invite", "devuser", "--role", "owner"]) == 1
    assert (
        "error: no role 'owner'. Roles: admin, member, ops" in capsys.readouterr().err
    )


def test_invite_for_an_active_user_is_a_reset(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, FakeService(activated=True))

    assert (
        auth_cli.main(["invite", "ops", "--role", "member", "--expires-in-hours", "2"])
        == 0
    )

    assert "New reset code for ops (member)" in capsys.readouterr().err


def test_invite_refusals(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, FakeService())

    assert auth_cli.main(["invite", "Bad", "--role", "member"]) == 1
    assert "error: Invalid user name" in capsys.readouterr().err
    for argv in (
        ["invite", "ops"],
        ["invite", "ops", "--role", "admin", "--expires-in-hours", "721"],
        ["mint-admin"],
    ):
        with pytest.raises(SystemExit):
            auth_cli.main(argv)
