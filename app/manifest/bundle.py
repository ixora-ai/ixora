"""Resolve a bundle's file references: ``instructions.file`` and ``tool_files``.

The CLI sends the manifest with the files it references, keyed by their path
relative to the manifest. Paths are normalized; an absolute path or one that
climbs out of the manifest's directory is refused. Files the manifest does not
reference are ignored. A bundle's files may hold :data:`MAX_BUNDLE_BYTES` in
all, a referenced file :data:`MAX_FILE_BYTES`, and a tool file may not use
YAML anchors or aliases.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping
from typing import Any

import yaml

from app.manifest.schema import (
    MAX_FILE_BYTES,
    MAX_MANIFEST_TOOLS,
    MAX_TOOL_VALUES,
    TOO_MANY_V3_TOOL_VALUES,
    FileRef,
    ManifestError,
    refuse_long_tool_names,
    tool_values,
)
from app.yaml_safe import load_no_aliases

# The largest curated tool file in tools/ is about 22 KB (each file at most
# MAX_FILE_BYTES); the skills store caps a whole skill at 1 MiB.
MAX_BUNDLE_BYTES = 1024 * 1024


def _normalize(path: str) -> str | None:
    """``path`` as a clean relative POSIX path, or ``None`` if it escapes."""
    if not path or path.startswith("/") or "\\" in path:
        return None
    clean = posixpath.normpath(path)
    if clean == ".." or clean.startswith("../"):
        return None
    return clean


def _by_path(files: Mapping[str, str]) -> dict[str | None, str]:
    """The bundle's files by normalized path; refuses a bundle over the cap."""
    if sum(len(text.encode()) for text in files.values()) > MAX_BUNDLE_BYTES:
        raise ManifestError(
            f"The bundle's files are larger than {MAX_BUNDLE_BYTES // 1024} KiB in all."
        )
    return {_normalize(key): text for key, text in files.items()}


def _read(by_path: Mapping[str | None, str], path: str, field: str) -> str:
    wanted = _normalize(path)
    if wanted is None:
        raise ManifestError(
            f"{field}: {path!r} must be a relative path inside the manifest's folder."
        )
    if wanted not in by_path:
        raise ManifestError(f"{field}: {path!r} is not in the bundle.")
    text = by_path[wanted]
    if len(text.encode()) > MAX_FILE_BYTES:
        raise ManifestError(
            f"{field}: {path!r} is larger than {MAX_FILE_BYTES // 1024} KiB."
        )
    return text


def resolve_instructions(value: str | FileRef | None, files: Mapping[str, str]) -> str:
    """The instructions text, read from the bundle for ``{file: …}``."""
    if isinstance(value, FileRef):
        return _read(_by_path(files), value.file, "instructions.file")
    return value or ""


_TOOL_NAME = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")


def resolve_v3_tools(
    tools: Mapping[str, dict[str, Any]],
    tool_files: list[str],
    files: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """An ixora/v3 manifest's ``tools`` merged with the ``tools:`` map of each
    ``tool_files`` entry. A file holds only a ``tools:`` map; a tool defined
    twice, or a file listed twice, is refused."""
    merged: dict[str, dict[str, Any]] = dict(tools)
    values = tool_values(dict(tools))
    origin = dict.fromkeys(tools, "tools")
    by_path = _by_path(files) if tool_files else {}
    listed: set[str | None] = set()
    for path in tool_files:
        field = f"tool_files[{path}]"
        text = _read(by_path, path, field)
        if _normalize(path) in listed:
            raise ManifestError(f"{field}: the file is listed more than once.")
        listed.add(_normalize(path))
        try:
            document = load_no_aliases(text)
        except (yaml.YAMLError, RecursionError) as exc:
            raise ManifestError(f"{field}: invalid YAML: {exc}") from exc
        if (
            not isinstance(document, dict)
            or set(document) != {"tools"}
            or not isinstance(document["tools"], dict)
        ):
            raise ManifestError(f"{field}: must be a mapping with only a `tools:` map.")
        block: dict[Any, Any] = document["tools"]
        try:
            refuse_long_tool_names(list(block))
        except ValueError as exc:
            raise ManifestError(f"{field}: {exc}.") from None
        values = tool_values(block, values)
        if values > MAX_TOOL_VALUES:
            raise ManifestError(f"{field}: {TOO_MANY_V3_TOOL_VALUES}.")
        for name, tool in block.items():
            if not isinstance(name, str) or not _TOOL_NAME.match(name):
                raise ManifestError(
                    f"{field}: {name!r} is not a tool name "
                    "(^[a-zA-Z][a-zA-Z0-9_]{0,63}$)."
                )
            if not isinstance(tool, dict):
                raise ManifestError(f"{field}: tool {name!r} must be a mapping.")
            if name in merged:
                raise ManifestError(
                    f"{field}: tool {name!r} is also defined in {origin[name]}."
                )
            merged[name] = tool
            origin[name] = path
        if len(merged) > MAX_MANIFEST_TOOLS:
            raise ManifestError(
                f"{field}: a manifest holds at most {MAX_MANIFEST_TOOLS:,} tools "
                "(tools and tool_files together)."
            )
    return merged
