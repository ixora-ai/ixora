"""Tool-result offloading for manifest agents: agno's ``ResultStore``, with
the manifest's choice of tools.

agno offloads every tool's result alike: :meth:`ResultStore.should_offload`
is one rule for all tools. A manifest turns offloading on for the whole agent
(``offload: true``, a tool opting out with ``offload: false``) or for named
tools only (a tool's ``offload: true``, a prebuilt entry's ``offload`` list).
The compiler writes that choice to ``dependencies.offload`` (:func:`store_for`
reads it back), and the load hook (``app._agent_load``) sets the agent's
``offload_tool_results`` to a :class:`ManifestResultStore` built from it, so
it is rebuilt on every load. A stored config never carries
``offload_tool_results`` itself (``runtime.agents.REFUSED_CONFIG_KEYS``).

**Names.** A Toolbox tool and a built-in IBM i tool reach agno under their
own names. An IBM i YAML tool (an ``ibmi-sql`` tool, or a tool of a YAML
toolset) does not: the model calls it through ``run_tool`` or
``run_write_tool``, with its name in the ``tool_name`` argument. A YAML tool
can share a name with a built-in IBM i tool, so the store keeps the two apart:
``tools`` holds function names, ``yaml_tools`` the YAML tools' names. agno
asks :meth:`should_offload` with the function name only, so the store admits
the two runners there and decides on the argument in
:meth:`offload_for_model`, which keeps a result inline by returning it
unchanged.

**Masking.** agno writes the payload through ``FileSystem.write`` (or
``awrite``), which :mod:`filesystems.masking` masks with the credential shapes
and the instance's own values. The store first masks it as :mod:`db.redacted`
masks the index row: the run's ``sensitive: true`` values too, those known
when the result is stored. When the run ends, :mod:`db.redacted` masks its
payloads again with every value the run passed.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Iterable, Mapping
from typing import Any

from agno.offload.store import MAX_RESULT_BYTES, ResultStore, render_refused_envelope

from agents.tools.ibmi.toolkit import YAML_TOOL_RUNNERS
from db.redacted import _masker, run_user


def _masked(output: str, run_id: str, user_id: str | None) -> str:
    return _masker({run_id}, user=run_user(user_id))(output)


class ManifestResultStore(ResultStore):
    """A ``ResultStore`` that offloads the tools a manifest chose. When
    ``default`` is true every tool offloads but those named in ``tools`` (by
    function name) and ``yaml_tools`` (IBM i YAML tools, by their own name);
    when false only those offload."""

    def __init__(
        self,
        *,
        default: bool,
        tools: Iterable[str] = (),
        yaml_tools: Iterable[str] = (),
        **settings: Any,
    ) -> None:
        super().__init__(**settings)
        self.default = default
        self.tools = frozenset(tools)
        self.yaml_tools = frozenset(yaml_tools)

    def bound(self, db: Any) -> ManifestResultStore:
        # agno's returns a plain ResultStore, which would drop the tool rule.
        store = copy.copy(self)
        if store.db is None:
            store.db = db
        return store

    def should_offload(self, tool_name: str | None, output: Any) -> bool:
        if not super().should_offload(tool_name, output):
            return False
        return tool_name in YAML_TOOL_RUNNERS or self.default != (
            tool_name in self.tools
        )

    def _inline(self, kwargs: Mapping[str, Any]) -> str | None:
        """The result to keep inline, or None to store it: a runner's result
        is kept inline unless its YAML tool offloads, and a result past agno's
        size limit is refused before it is masked."""
        tool_name, output = kwargs["tool_name"], str(kwargs["output"])
        if tool_name in YAML_TOOL_RUNNERS:
            name = (kwargs.get("tool_args") or {}).get("tool_name")
            if self.default == (name in self.yaml_tools):
                return output
        size = len(output.encode("utf-8"))
        if size > MAX_RESULT_BYTES:
            return render_refused_envelope(
                tool_name=tool_name,
                output=output,
                reason=(
                    f"result is too large to store ({size} of "
                    f"{MAX_RESULT_BYTES} bytes per result)"
                ),
                preview_lines=self.preview_lines,
                preview_chars=self.preview_chars,
            )
        return None

    def offload_for_model(self, **kwargs: Any) -> str:
        inline = self._inline(kwargs)
        return super().offload_for_model(**kwargs) if inline is None else inline

    async def aoffload_for_model(self, **kwargs: Any) -> str:
        inline = self._inline(kwargs)
        if inline is not None:
            return inline
        return await super().aoffload_for_model(**kwargs)

    def offload(self, **kwargs: Any) -> Any:
        kwargs["output"] = _masked(
            kwargs["output"], kwargs["run_id"], kwargs.get("user_id")
        )
        return super().offload(**kwargs)

    async def aoffload(self, **kwargs: Any) -> Any:
        # Off the event loop: masking a large result takes a while.
        kwargs["output"] = await asyncio.to_thread(
            _masked, kwargs["output"], kwargs["run_id"], kwargs.get("user_id")
        )
        return await super().aoffload(**kwargs)

    def view(self) -> dict[str, Any]:
        """The settings, as ``GET /agents/{id}/inspect`` shows them."""
        return {
            "default": self.default,
            "tools": sorted(self.tools),
            "yaml_tools": sorted(self.yaml_tools),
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
        yaml_tools=[t for t in marker.get("yaml_tools") or [] if isinstance(t, str)],
        **settings,
    )
