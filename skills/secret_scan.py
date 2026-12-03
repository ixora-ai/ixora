"""Find credentials in text that other users will read.

An instance skill is visible to every user and a personal one to its owner and
the admins, so a pasted token would leak to them. :func:`scan` checks each line
against a short list of well-known credential shapes, plus the password syntax
of CL and SQL (:func:`vault.redact.mask_passwords`: ``PASSWORD(…)``,
``SET ENCRYPTION PASSWORD``, ...). A finding names the file, the line and the
kind, never the matched value. There is no generic ``password=`` heuristic: it
matches prose in docs far more often than secrets. Nor does it compare lines
with the values the vault holds: a refusal would tell any member which of their
guesses is another user's stored secret.

Skill bundles and manifest instructions are refused on a finding;
:func:`redact` masks the same findings in learnings, which an agent writes
without a person to refuse.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from vault.redact import MASK, mask_passwords

# A token shape must not continue a longer word: "task-management-…" is not an
# OpenAI key. Anthropic comes before OpenAI, whose pattern also matches it.
_B = r"(?<![\w-])"
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern))
    for kind, pattern in (
        ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
        ("AWS access key", _B + r"(AKIA|ASIA)[0-9A-Z]{16}"),
        ("GitHub token", _B + r"gh[pousr]_[A-Za-z0-9]{36,}"),
        ("GitHub token", _B + r"github_pat_\w{20,}"),
        ("Anthropic key", _B + r"sk-ant-[\w-]{20,}"),
        ("OpenAI key", _B + r"sk-(proj-)?[\w-]{20,}"),
        ("Slack token", _B + r"xox[abprs]-[\w-]{10,}"),
        ("Google API key", _B + r"AIza[\w-]{35}"),
        ("JWT", _B + r"eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"),
        ("ixora key", _B + r"ix[pc]_[0-9A-Za-z]{49}"),
        ("agno service-account token", _B + r"agno_pat_[0-9A-Za-z]{40,}"),
    )
)


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    kind: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line} ({self.kind})"


def _kind(line: str) -> str | None:
    for kind, pattern in _PATTERNS:
        if pattern.search(line):
            return kind
    if mask_passwords(line) != line:
        return "password"
    return None


# A literal every match of the same _PATTERNS entry contains: a text without
# any of them is not searched (stored runs are masked with these on each save).
_LITERALS: tuple[tuple[str, ...], ...] = (
    ("-----BEGIN ",),
    ("AKIA", "ASIA"),
    ("gh",),
    ("github_pat_",),
    ("sk-ant-",),
    ("sk-",),
    ("xox",),
    ("AIza",),
    ("eyJ",),
    ("ix",),
    ("agno_pat_",),
)


def redact(text: str) -> str:
    """``text`` with every credential shape and password parameter masked."""
    for (_, pattern), literals in zip(_PATTERNS, _LITERALS, strict=True):
        if any(literal in text for literal in literals):
            text = pattern.sub(MASK, text)
    return mask_passwords(text)


def scan(files: dict[str, str]) -> list[Finding]:
    """One finding per line that looks like a secret, in path then line order."""
    findings: list[Finding] = []
    for path in sorted(files):
        for number, line in enumerate(files[path].splitlines(), start=1):
            kind = _kind(line)
            if kind is not None:
                findings.append(Finding(path, number, kind))
    return findings
