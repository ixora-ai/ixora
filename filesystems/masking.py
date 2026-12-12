"""Secrets masked out of every file agno writes.

agno writes a file's text through the database engine directly, so the masking
of :class:`db.redacted.RedactingPostgresDb` does not reach it. Every agent can
write to places other people read (a shared file store, the Company files), so
:func:`install` masks the text before agno stores it, with what a session row
is masked with: the credential shapes and password syntax of
:func:`skills.secret_scan.redact`, and the instance's own long values
(:func:`vault.redact.stored_values`). Never a person's values: a member reads a
file back, and a guess that came back masked would confirm another user's
password.

**Where.** ``agno.fs.FileSystem``'s ``write``, ``awrite``, ``append`` and
``aappend``. Every text write in agno 3.3 goes through one of them: the file
tools (``FileSystem.tools()``, ``replace_lines`` writes through ``write``),
``agno.company.files.CompanyFiles`` (the Company tools and the
``/company/files`` routes), and the Company wiki (``CompanyManager.write_wiki``
writes through its provider's ``FileSystem``). The ``/filesystem`` routes only
read. A move copies no text. Masking before agno's own checks keeps them
consistent with what is stored: the size limits count the masked text, and
``append(unique=True)`` compares masked lines with the masked lines stored.

Only ``str`` content is masked; anything else goes to agno as given.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
from collections.abc import Callable
from typing import Any

_PATCHED = "_ixora_masks_files"
_METHODS = ("write", "awrite", "append", "aappend")
_ASYNC = frozenset({"awrite", "aappend"})


def mask(text: str) -> str:
    """``text`` with credential shapes, password syntax and the instance's own
    values masked."""
    # Imported here: ``skills`` imports its store, which imports ``db``.
    from skills.secret_scan import redact as scan_redact
    from vault import redact

    return scan_redact(redact.mask(text, redact.stored_values()))


def _masked(method: Callable[..., Any]) -> Callable[..., Any]:
    if inspect.iscoroutinefunction(method):

        @functools.wraps(method)
        async def amasked(
            self: Any, path: str, content: Any, *args: Any, **kwargs: Any
        ) -> Any:
            if isinstance(content, str):
                # Off the event loop: masking a large file takes a while.
                content = await asyncio.to_thread(mask, content)
            return await method(self, path, content, *args, **kwargs)

        return amasked

    @functools.wraps(method)
    def masked(self: Any, path: str, content: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(content, str):
            content = mask(content)
        return method(self, path, content, *args, **kwargs)

    return masked


def install() -> None:
    """Mask every file write of agno's ``FileSystem``, once per process. Stops
    the boot when agno no longer writes through the methods it wraps."""
    from agno.fs import FileSystem

    if getattr(FileSystem, _PATCHED, False):
        return
    missing = []
    for name in _METHODS:
        method = getattr(FileSystem, name, None)
        parameters = (
            list(inspect.signature(method).parameters) if callable(method) else []
        )
        if parameters[:3] != ["self", "path", "content"] or (
            (name in _ASYNC) != inspect.iscoroutinefunction(method)
        ):
            missing.append(f"FileSystem.{name}(path, content)")
    if missing:
        raise RuntimeError(
            "File writes could not be masked: agno no longer has "
            f"{', '.join(missing)} as expected"
        )
    for name in _METHODS:
        setattr(FileSystem, name, _masked(getattr(FileSystem, name)))
    setattr(FileSystem, _PATCHED, True)
