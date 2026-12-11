"""Tool-result offloading for manifest agents: agno's ``ResultStore``, with
the manifest's choice of tools.

agno offloads every tool's result alike: :meth:`ResultStore.should_offload`
is one rule for all tools. A manifest turns offloading on for the whole agent
(``offload: true``, a tool opting out with ``offload: false``) or for named
tools only (a tool's ``offload: true``, a prebuilt entry's ``offload`` list).
The compiler writes that choice to ``dependencies.offload`` (:func:`marker`
reads it back), and the load hook (``app._agent_load``) sets the agent's
``offload_tool_results`` to a :class:`ManifestResultStore` built from it, so
it is rebuilt on every load. A stored config never carries
``offload_tool_results`` itself (``runtime.agents.REFUSED_CONFIG_KEYS``).

**Names.** A Toolbox tool reaches agno under its manifest name. An IBM i YAML
tool (an ``ibmi-sql`` tool, or a tool of a YAML toolset) does not: the model
calls it through ``run_tool`` or ``run_write_tool``, with its name in the
``tool_name`` argument. agno asks :meth:`should_offload` with the function
name only, so the store admits the two runners there and decides on the
argument in :meth:`offload_for_model`, which keeps a result inline by
returning it unchanged.

**Masking.** agno writes the payload through ``FileSystem.write`` (or
``awrite``), which :mod:`filesystems.masking` masks with the credential shapes
and the instance's own values. The store first masks it as
:mod:`db.redacted` masks the index row: the run's ``sensitive: true`` values
too, those known when the result is stored. A value the run passes later is
masked in the run row, not in a payload stored before it.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from agno.offload.store import ResultStore

from db.redacted import _masker, run_user

# The IBM i toolkit's runners of a YAML tool: the tool's name is their
# ``tool_name`` argument.
RUNNERS = frozenset({"run_tool", "run_write_tool"})


def _masked(output: str, run_id: str, user_id: str | None) -> str:
    return _masker({run_id}, user=run_user(user_id))(output)


class ManifestResultStore(ResultStore):
    """A ``ResultStore`` that offloads the tools a manifest chose: every tool
    but those in ``tools`` when ``default`` is true, else only those."""

    def __init__(
        self, *, default: bool, tools: Iterable[str] = (), **settings: Any
    ) -> None:
        super().__init__(**settings)
        self.default = default
        self.tools = frozenset(tools)

    def offloads(self, name: str) -> bool:
        """Whether the manifest turns offloading on for the tool ``name``."""
        return self.default != (name in self.tools)

    def bound(self, db: Any) -> ManifestResultStore:
        # agno's returns a plain ResultStore, which would drop the tool rule.
        store = copy.copy(self)
        if store.db is None:
            store.db = db
        return store

    def should_offload(self, tool_name: str | None, output: Any) -> bool:
        if not super().should_offload(tool_name, output):
            return False
        return tool_name in RUNNERS or self.offloads(str(tool_name))

    def _inline(self, tool_name: str, tool_args: Mapping[str, Any] | None) -> bool:
        """A runner's result is kept inline unless its YAML tool offloads."""
        if tool_name not in RUNNERS:
            return False
        name = (tool_args or {}).get("tool_name")
        return not self.offloads(name if isinstance(name, str) else tool_name)

    def offload_for_model(self, **kwargs: Any) -> str:
        if self._inline(kwargs["tool_name"], kwargs.get("tool_args")):
            return str(kwargs["output"])
        return super().offload_for_model(**kwargs)

    async def aoffload_for_model(self, **kwargs: Any) -> str:
        if self._inline(kwargs["tool_name"], kwargs.get("tool_args")):
            return str(kwargs["output"])
        return await super().aoffload_for_model(**kwargs)

    def offload(self, **kwargs: Any) -> Any:
        kwargs["output"] = _masked(
            kwargs["output"], kwargs["run_id"], kwargs.get("user_id")
        )
        return super().offload(**kwargs)

    async def aoffload(self, **kwargs: Any) -> Any:
        kwargs["output"] = _masked(
            kwargs["output"], kwargs["run_id"], kwargs.get("user_id")
        )
        return await super().aoffload(**kwargs)

    def view(self) -> dict[str, Any]:
        """The settings, as ``GET /agents/{id}/inspect`` shows them."""
        return {
            "default": self.default,
            "tools": sorted(self.tools),
            **self.to_dict(),
        }


def store_for(marker: Any) -> ManifestResultStore | None:
    """The store a ``dependencies.offload`` marker describes, or None for a
    marker that is absent or not a mapping."""
    if not isinstance(marker, Mapping):
        return None
    settings = {
        key: marker[key]
        for key in ("threshold_chars", "ttl_seconds")
        if isinstance(marker.get(key), int)
    }
    return ManifestResultStore(
        default=marker.get("default") is True,
        tools=[t for t in marker.get("tools") or [] if isinstance(t, str)],
        **settings,
    )
