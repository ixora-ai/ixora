"""The agent-runtime spec's ``order-holds`` agent, as a folder and as one file,
and a bundle builder that mirrors ``ixora agents apply``: a directory means its
``agent.md`` or ``agent.yaml``, and the bundle is the manifest, with the Markdown body
as its instructions, plus the files it references."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml

MANIFESTS = Path(__file__).parent
ORDER_HOLDS_DIR = MANIFESTS / "order-holds"
ORDER_HOLDS_FILE = MANIFESTS / "order-holds.yaml"
OTHER_MODEL = "anthropic:claude-haiku-4-5"

_BOOL = "tag:yaml.org,2002:bool"


class Yaml12Loader(yaml.SafeLoader):
    """YAML 1.2 booleans (``true``/``false`` only), as the CLI's parser reads
    them. PyYAML's 1.1 rules would read the ``on:`` key of ``sql_privileges``
    as the boolean ``True``."""


Yaml12Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != _BOOL]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
Yaml12Loader.add_implicit_resolver(
    _BOOL, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def read_manifest(path: Path) -> dict[str, Any]:
    """The manifest in ``path``: a YAML file, or the front matter of a Markdown
    file with the body, then its ``instructions``, as the instructions."""
    text = path.read_text()
    if path.suffix != ".md":
        return yaml.load(text, Loader=Yaml12Loader)
    _, front_matter, body = re.split(r"^---[ \t]*\n", text, maxsplit=2, flags=re.M)
    manifest = yaml.load(front_matter, Loader=Yaml12Loader)
    body = body.lstrip("\n")
    if not body.strip():
        return manifest
    extra = manifest.get("instructions") or ""
    if isinstance(extra, dict):
        extra = (path.parent / extra["file"]).read_text()
    if extra.strip():
        body = f"{body.rstrip()}\n\n{extra}"
    return {**manifest, "instructions": body}


def load_bundle(
    path: Path,
    *,
    ref: str | None = None,
    commit: str | None = None,
    dirty: bool = False,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """The JSON body ``POST /manifests:apply`` takes for the manifest at ``path``."""
    manifest_path = path
    if path.is_dir():
        found = [f for f in (path / "agent.md", path / "agent.yaml") if f.is_file()]
        assert len(found) == 1, f"{path}: found {found}"
        manifest_path = found[0]
    manifest = read_manifest(manifest_path)
    referenced = list(manifest.get("tool_files") or [])
    instructions = manifest.get("instructions")
    if isinstance(instructions, dict):
        referenced.append(instructions["file"])
    bundle: dict[str, Any] = {
        "manifest": manifest,
        "files": {rel: (manifest_path.parent / rel).read_text() for rel in referenced},
        "source": {"ref": ref, "commit": commit, "dirty": dirty},
    }
    if expected_version is not None:
        bundle["expected_version"] = expected_version
    return bundle


def stub_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub what compiling reads besides the bundle: the registry database
    handle, the knowledge registry (no created knowledge bases), and the model catalog (the instance
    default plus :data:`OTHER_MODEL`)."""
    import app.manifest.compile as compile_mod
    import registry.databases as databases_mod
    from agents.config import DEFAULT_MODEL_ID

    db = MagicMock()
    db.id = "agentos-db"
    db.to_dict.return_value = {"id": "agentos-db", "type": "PostgresDb"}
    monkeypatch.setattr(compile_mod, "get_postgres_db", lambda *a, **k: db)
    monkeypatch.setattr(
        databases_mod,
        "create_knowledge_entries",
        lambda: [
            SimpleNamespace(
                name="User Documents",
                vector_db=SimpleNamespace(table_name="user_knowledge"),
            )
        ],
    )
    import knowledge.bases as bases_mod

    monkeypatch.setattr(bases_mod, "custom_knowledge", lambda: [])
    monkeypatch.setattr(
        compile_mod, "catalog_model_ids", lambda: [DEFAULT_MODEL_ID, OTHER_MODEL]
    )


def fake_connection(name: str = "acmedev", **fields: Any) -> Any:
    """A stored IBM i connection named ``name``, as a caller sees it."""
    from datetime import UTC, datetime
    from uuid import uuid5, NAMESPACE_URL

    from connections.service import Connection

    now = datetime(2026, 1, 1, tzinfo=UTC)
    values: dict[str, Any] = {
        "id": uuid5(NAMESPACE_URL, name),
        "owner": "devuser",
        "name": name,
        "host": "acmedev.example.com",
        "port": 8076,
        "user": "DEVUSER",
        "system_name": "ACMEDEV",
        "release": "7.5",
        "special_authorities": [],
        "group_profile": None,
        "options": {},
        "tls_fingerprint": "sha256:" + "a" * 64,
        "credential_version": 1,
        "created_at": now,
        "updated_at": now,
        "last_checked_at": None,
        "last_used_at": None,
        "access": "read_write",
        **fields,
    }
    return Connection(**values)


def stub_named_connections(monkeypatch: pytest.MonkeyPatch, **fields: Any) -> None:
    """Resolve every named source of a manifest to :func:`fake_connection`
    of its name, for any applier."""
    from app.manifest.v3 import named_connections

    monkeypatch.setattr(
        "sources.service.resolve_sources",
        lambda manifest, principal: {
            source: fake_connection(name, **fields)
            for source, name in named_connections(manifest).items()
        },
    )
