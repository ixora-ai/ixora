"""``scripts/entrypoint.sh`` must never write secret values to the container log (#257).

Runs the real entrypoint under ``bash`` with a controlled environment and a
no-op command (``true``) so the script's own env-dump branch is what gets
exercised, then scans its stdout the way an operator would scan ``docker logs``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parents[2] / "scripts" / "entrypoint.sh"

SECRETS = {
    "OPENAI_API_KEY": "sk-openai-value",
    "SLACK_TOKEN": "xoxb-slack-value",
    "DB_PASS": "db-pass-value",
    "db2i_pass": "lowercase-pass-value",
    "AUTH_ENCRYPTION_KEY": "fernet-value",
    "IBMI_AUTH_JWT_SECRET": "jwt-secret-value",
    "DATABASE_URL": "postgresql://ai:url-embedded-pass@db:5432/ai",
    "IBMI_AUTH_PRIVATE_KEY": "-----BEGIN KEY-----\nline-two-of-pem\n-----END KEY-----",
}
PLAIN = {"DB_HOST": "agentos-db", "RUNTIME_ENV": "dev"}


def _boot(env: dict[str, str]) -> str:
    result = subprocess.run(
        ["bash", str(ENTRYPOINT), "true"],
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_dump_masks_secret_values_but_keeps_names() -> None:
    out = _boot({"PRINT_ENV_ON_LOAD": "True", **SECRETS, **PLAIN})

    for name, value in SECRETS.items():
        assert f"{name}=********" in out
        for line in value.splitlines():
            assert line not in out, f"{name} leaked into the boot log"
    for name, value in PLAIN.items():
        assert f"{name}={value}" in out


def test_dump_is_off_unless_opted_in() -> None:
    for env in ({}, {"PRINT_ENV_ON_LOAD": "false"}):
        out = _boot({**env, **SECRETS})
        assert "Environment" not in out
        for value in SECRETS.values():
            assert value.splitlines()[0] not in out
