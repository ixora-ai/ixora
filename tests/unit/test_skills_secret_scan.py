"""``skills.secret_scan``: credential shapes, never the vault's values."""

from __future__ import annotations

import pytest

from skills.secret_scan import Finding, scan
from vault import redact

# Built by concatenation so this file does not itself look like it leaks keys.
POSITIVES = [
    ("private key", "-----BEGIN RSA " + "PRIVATE KEY-----"),
    ("private key", "-----BEGIN " + "PRIVATE KEY-----"),
    ("AWS access key", "aws_access_key_id = " + "AKIA" + "ABCDEFGHIJKLMNOP"),
    ("AWS access key", "ASIA" + "0123456789ABCDEF"),
    ("GitHub token", "export GH_TOKEN=" + "ghp_" + "a1B2" * 9),
    ("GitHub token", "github_pat_" + "11ABCDEFG0123456789_abcdef"),
    ("Anthropic key", "ANTHROPIC_API_KEY=" + "sk-ant-" + "api03-abcdefghijklmnop"),
    ("OpenAI key", "OPENAI_API_KEY=" + "sk-" + "abcdefghijklmnopqrstuv"),
    ("OpenAI key", "sk-proj-" + "abcdefghijklmnopqrstuv"),
    ("Slack token", "xoxb-" + "1234567890-abcdef"),
    ("Google API key", "key=" + "AIza" + "S" * 35),
    (
        "JWT",
        "Bearer "
        + "eyJ"
        + "hbGciOiJIUzI1."
        + "eyJ"
        + "zdWIiOiIxMjM0."
        + "abcdefghijkl",
    ),
    ("ixora key", "ixp_" + "A1b2C3d4E5" * 4 + "f6G7h8I9j"),
]

NEGATIVES = [
    "-----BEGIN PUBLIC KEY-----",
    "-----BEGIN CERTIFICATE-----",
    "AKIA is the prefix of an AWS access key id",
    "BAKIA" + "ABCDEFGHIJKLMNOP",
    "ghp_short",
    "github_pat_short",
    "sk-ant-short",
    "Run the task-management-for-operators-and-admins workflow.",
    "xoxb-short",
    "AIza" + "S" * 10,
    "eyJhbGciOiJI.notajwt",
    "ixp_" + "A1b2C3d4E5",
    "password: <your password here>",
    "Set DB2i_PASS with `ixora config set`.",
]


@pytest.mark.parametrize(("kind", "line"), POSITIVES)
def test_each_pattern_matches(kind: str, line: str) -> None:
    assert scan({"SKILL.md": f"intro\n{line}\n"}) == [Finding("SKILL.md", 2, kind)]


@pytest.mark.parametrize("line", NEGATIVES)
def test_lookalikes_do_not_match(line: str) -> None:
    assert scan({"SKILL.md": line}) == []


def test_values_the_vault_holds_are_not_compared(monkeypatch) -> None:
    """A refusal on a stored value would confirm a member's guess of another
    user's secret."""
    monkeypatch.setattr(redact, "_values", ("hunter2-but-longer",))
    files = {"references/db.md": "user: admin\npass: hunter2-but-longer\n"}
    assert scan(files) == []


def test_findings_name_file_line_and_kind_never_the_value() -> None:
    token = "ghp_" + "a1B2" * 9
    files = {
        "SKILL.md": "---\nname: x\n---\n",
        "references/x.md": "a\nb\n" + token + "\n",
    }
    findings = scan(files)
    assert [str(f) for f in findings] == ["references/x.md:3 (GitHub token)"]
    assert token not in repr(findings)


def test_agno_service_account_tokens_and_passwords_are_found() -> None:
    findings = scan(
        {
            "a.md": "token: agno_pat_" + "Ab1" * 15,
            "b.md": "CHGUSRPRF USRPRF(SVC) PASSWORD(Winter25)\nSET ENCRYPTION PASSWORD 'k3y!'",
            "c.md": "A service profile with a password (not *NOPWD) and PASSWORD(*NONE)",
        }
    )

    assert [str(f) for f in findings] == [
        "a.md:1 (agno service-account token)",
        "b.md:1 (password)",
        "b.md:2 (password)",
    ]


def test_redact_masks_shapes_and_passwords() -> None:
    from skills.secret_scan import redact

    text = "key sk-ant-" + "x" * 24 + " then CHGUSRPRF SVC Winter25"

    assert redact(text) == "key ******** then CHGUSRPRF SVC ********"
