"""What one catalog listing reads, read once for all of its components.

agno rebuilds each agent or team of a listing with its own queries: the
config, the component, the model override. :func:`runtime.listing.read_ahead`
reads them for the whole page and publishes them here while agno builds it;
:class:`db.redacted.RedactingPostgresDb` and the readers in ``runtime.models``
and ``filesystems.stores`` answer from it.

It lives for one listing, never for a run or a process: these rows decide who
may see a component and which stores and models it gets, and other processes
write them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Hashable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Listing:
    """``ids`` are the components read ahead: one without a row has none."""

    ids: frozenset[str]
    components: Mapping[str, Mapping[str, Any]]
    # The current config row of each, its ``config`` still JSON text.
    configs: Mapping[str, Mapping[str, Any]]
    overrides: Mapping[str, str]
    _memo: dict[Hashable, Any] = field(default_factory=dict)

    def component(self, component_id: str) -> dict[str, Any] | None:
        row = self.components.get(component_id)
        return None if row is None else dict(row)

    def config(self, component_id: str) -> dict[str, Any] | None:
        """The row with its config parsed anew: agno changes what it is given."""
        row = self.configs.get(component_id)
        return None if row is None else {**row, "config": json.loads(row["config"])}

    def once(self, key: Hashable, read: Callable[[], Any]) -> Any:
        """``read()``, called once in this listing for ``key``."""
        if key not in self._memo:
            self._memo[key] = read()
        return self._memo[key]


_current: ContextVar[Listing | None] = ContextVar("ixora_listing", default=None)


def current() -> Listing | None:
    return _current.get()


def once(key: Hashable, read: Callable[[], Any]) -> Any:
    """``read()``, called once per ``key`` inside a listing, else every time."""
    listing = _current.get()
    return read() if listing is None else listing.once(key, read)


@contextmanager
def serving(listing: Listing) -> Iterator[None]:
    token = _current.set(listing)
    try:
        yield
    finally:
        _current.reset(token)
