"""Resolve a bundle's file references: ``instructions.file`` and ``tools.ibmi_files``.

The CLI sends the manifest with the files it references, keyed by their path
relative to the manifest. Paths are normalized; an absolute path or one that
climbs out of the manifest's directory is refused. Files the manifest does not
reference are ignored.
"""

from __future__ import annotations

import posixpath
from collections.abc import Mapping
from typing import Any

import yaml

from agents.tools.ibmi_studio_shared import _validate_tools_yaml
from app.manifest.schema import FileRef, ManifestError, ManifestTools


def _normalize(path: str) -> str | None:
    """``path`` as a clean relative POSIX path, or ``None`` if it escapes."""
    if not path or path.startswith("/") or "\\" in path:
        return None
    clean = posixpath.normpath(path)
    if clean == ".." or clean.startswith("../"):
        return None
    return clean


def _read(files: Mapping[str, str], path: str, field: str) -> str:
    wanted = _normalize(path)
    if wanted is None:
        raise ManifestError(
            f"{field}: {path!r} must be a relative path inside the manifest's folder."
        )
    by_path = {_normalize(key): text for key, text in files.items()}
    if wanted not in by_path:
        raise ManifestError(f"{field}: {path!r} is not in the bundle.")
    return by_path[wanted]


def resolve_instructions(value: str | FileRef | None, files: Mapping[str, str]) -> str:
    """The instructions text, read from the bundle for ``{file: …}``."""
    if isinstance(value, FileRef):
        return _read(files, value.file, "instructions.file")
    return value or ""


def resolve_tools(
    tools: ManifestTools, files: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """``tools.ibmi`` merged with the ``tools:`` block of every ``ibmi_files`` entry.

    Each file is validated as a whole sql-tools-config document first, so a
    ``sources:`` block or a tool ``source:`` is reported against its file.
    """
    merged: dict[str, dict[str, Any]] = dict(tools.ibmi)
    origin = dict.fromkeys(tools.ibmi, "tools.ibmi")
    for path in tools.ibmi_files:
        field = f"tools.ibmi_files[{path}]"
        try:
            document = yaml.safe_load(_read(files, path, field))
        except yaml.YAMLError as exc:
            raise ManifestError(f"{field}: invalid YAML: {exc}") from exc
        if not isinstance(document, dict):
            raise ManifestError(f"{field}: must be a mapping with a `tools:` block.")
        errors = _validate_tools_yaml(document)
        if errors:
            raise ManifestError(f"{field}: " + "; ".join(errors))
        for name, tool in (document.get("tools") or {}).items():
            if name in merged:
                raise ManifestError(
                    f"{field}: tool {name!r} is also defined in {origin[name]}."
                )
            merged[name] = tool
            origin[name] = path
    return merged
