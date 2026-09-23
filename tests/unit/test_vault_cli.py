"""``python -m vault generate-key | status | rotate``."""

from __future__ import annotations

import base64

import pytest

import vault.boot as boot
from vault.__main__ import main
from vault.errors import VaultError, VaultUnavailable
from vault.keyring import KEY_BYTES
from vault.service import VaultStatus


class _FakeVault:
    def status(self) -> VaultStatus:
        return VaultStatus(
            active_key_id="aaaa",
            key_ids=["aaaa", "bbbb"],
            rows_by_key_id={"bbbb": 2, "aaaa": 1},
            secrets=3,
        )

    def rotate(self, *, actor: str | None = None) -> int:
        assert actor == "python -m vault"
        return 2


def test_generate_key_prints_one_key_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["generate-key"]) == 0
    line = capsys.readouterr().out.strip()
    assert len(base64.urlsafe_b64decode(line + "=" * (-len(line) % 4))) == KEY_BYTES


def test_status_and_rotate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(boot, "get_vault", _FakeVault)

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "active key  aaaa" in out
    assert "key ids     aaaa, bbbb" in out
    assert "secrets     3" in out
    assert out.index("aaaa  1") < out.index("bbbb  2")

    assert main(["rotate"]) == 0
    assert "Re-encrypted 2 secret(s)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "error", [VaultUnavailable("key file not found"), VaultError("stopped")]
)
def test_vault_errors_exit_1(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: VaultError,
) -> None:
    def _raise() -> None:
        raise error

    monkeypatch.setattr(boot, "get_vault", _raise)
    assert main(["status"]) == 1
    assert str(error) in capsys.readouterr().err
