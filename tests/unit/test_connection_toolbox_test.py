"""The Toolbox test of a connection runs as apply and a run do: the
connection's name as the source name, child names for its references, and
no scratch path in the error (no database)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr

import toolbox.service as toolbox_service
from app.errors import ApiError
from auth.principals import Principal
from connections.service import ConnectionsService

needs_toolbox = pytest.mark.skipif(
    not toolbox_service.available(), reason="the toolbox binary is not installed"
)
SECRET = "S3CRET-value-91"


def _adam() -> Principal:
    return Principal(uuid4(), "adam", "member", False)


def test_the_child_of_a_connection_test_gets_child_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reference named after a driver's own variable (PASSWORD here,
    PGSSLMODE in life) never reaches the test child under that name."""
    seen = tmp_path / "seen.json"
    fake = tmp_path / "toolbox"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv\n"
        "config = open(args[args.index('--config') + 1]).read()\n"
        f"json.dump({{'env': sorted(os.environ), 'config': config}}, open({str(seen)!r}, 'w'))\n"
        "sys.stderr.write('Error: tool \"' + args[args.index('invoke') + 1] + '\" not found\\n')\n"
        "sys.exit(1)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    config = {"baseUrl": "https://api.example.com", "headers": {"X": "${PASSWORD}"}}
    ConnectionsService()._toolbox_sign_on(
        _adam(), "shop", "http", config, "read_only", {"PASSWORD": SecretStr(SECRET)}
    )
    found = json.loads(seen.read_text())
    assert "IXS0_PASSWORD" in found["env"]
    assert "PASSWORD" not in found["env"]
    assert "name: shop" in found["config"]
    assert "${IXS0_PASSWORD}" in found["config"]


@needs_toolbox
def test_a_rejected_connection_test_names_the_connection_and_no_scratch_path() -> None:
    config = {
        "baseUrl": "https://api.example.com",
        "bogus": 1,
        "headers": {"Authorization": "${PASSWORD}"},
    }
    with pytest.raises(ApiError) as caught:
        ConnectionsService()._toolbox_sign_on(
            _adam(),
            "shop",
            "http",
            config,
            "read_only",
            {"PASSWORD": SecretStr(SECRET)},
        )
    detail = caught.value.detail
    assert caught.value.error_id == "toolbox_rejected"
    assert 'source "shop"' in detail
    assert "the source document" in detail
    assert "ixora-toolbox-" not in detail
    assert "IXS0_" not in detail
    assert SECRET not in detail
