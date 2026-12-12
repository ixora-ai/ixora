"""Classify what changed between two manifest definitions.

- ``content`` — what the agent reads: name, description, instructions, model
  preferences (``model``, ``reasoning_model``, ``followup_model``), tool
  statements and descriptions, result offloading (``offload``, a tool's
  ``offload``, a prebuilt entry's ``offload`` list), skills (their version or the scope the name
  resolved to), knowledge, learning, options, metadata. Needs nothing.
- ``surface`` — what the agent can call: a source added, removed or
  changed, a tool added, removed or moved to another source, its parameters
  or ``confirm``, a ``prebuilt`` entry, a toolkit added or removed, resolved
  to another scope, or its filters changed, the Company tools turned on or
  off (``company``), the file systems (``filesystem``: Company file access,
  the store's scope, name or access). Needs review.
- ``authority`` — an ibmi source's ``requires`` added, removed or changed.
  Needs a grant on the source's connection.

Both arguments are definitions as :func:`app.manifest.compile.compile_bundle`
builds them, so every IBM i tool carries its source and every ibmi source its
full ``requires``. A definition stored before that shape is read with
``.get``: comparing with one reports its tools as changed.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from typing import Any

from app.manifest.schema import Change, ChangeClass

_SIMPLE_CONTENT = (
    "name",
    "model",
    "reasoning_model",
    "followup_model",
    "knowledge",
    "learning",
    "offload",
)
# The lines one diff compares with difflib, both sides of every field together
# (description, instructions, each tool's statement). difflib's time grows with
# the square of a field's lines in the worst order: 5,000 lines a side took
# 1.6 s, and this budget's worst is 0.32 s. Past it, a field says so instead.
_DIFF_LINES = 5_000
TOO_LARGE = "changed (too large to show line by line)"


def _change(kind: ChangeClass, summary: str) -> Change:
    return Change(class_=kind, summary=summary)


def _show(value: Any) -> str:
    return "(none)" if value is None else str(value)


def _lines(old: str | None, new: str | None, budget: list[int]) -> str:
    """``~N lines``: lines added plus lines removed, while ``budget`` (the
    lines this diff may still compare) lasts."""
    before, after = (old or "").splitlines(), (new or "").splitlines()
    if len(before) + len(after) > budget[0]:
        return TOO_LARGE
    budget[0] -= len(before) + len(after)
    diff = difflib.unified_diff(before, after, lineterm="", n=0)
    n = sum(
        1 for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---"))
    )
    return f"~{n} line" if n == 1 else f"~{n} lines"


def _confirm(tool: Mapping[str, Any]) -> bool:
    return tool.get("confirm") is True


def requirement_items(requires: Mapping[str, Any]) -> list[str]:
    """Each ``requires`` entry as one line of IBM i vocabulary."""
    return [
        *(f"{o['object']} {o['type']} {o['authority']}" for o in requires["objects"]),
        *(f"{p['privilege']} ON {p['on']}" for p in requires["sql_privileges"]),
        *requires["special_authorities"],
        *requires["function_usage"],
    ]


def _scope(item: Mapping[str, Any]) -> str:
    """`` (personal: alice)``, `` (instance)``, `` (builtin)``; ``""`` for a
    definition from before scopes."""
    scope = item.get("scope")
    if scope is None:
        return ""
    return f" ({scope}: {item.get('owner')})" if scope == "personal" else f" ({scope})"


def _content(
    old: Mapping[str, Any], new: Mapping[str, Any], budget: list[int]
) -> list[Change]:
    out: list[Change] = []
    for key in _SIMPLE_CONTENT:
        if old.get(key) != new.get(key):
            out.append(
                _change(
                    "content", f"{key} {_show(old.get(key))} → {_show(new.get(key))}"
                )
            )
    for key in ("description", "instructions"):
        if old.get(key) != new.get(key):
            out.append(
                _change(
                    "content", f"{key} {_lines(old.get(key), new.get(key), budget)}"
                )
            )
    old_skills = {s["name"]: s for s in old.get("skills", [])}
    new_skills = {s["name"]: s for s in new.get("skills", [])}
    for name in sorted(new_skills.keys() - old_skills.keys()):
        skill = new_skills[name]
        out.append(
            _change("content", f"+ skill {name}{_scope(skill)} v{skill['version']}")
        )
    for name in sorted(old_skills.keys() - new_skills.keys()):
        out.append(_change("content", f"− skill {name}{_scope(old_skills[name])}"))
    for name in sorted(old_skills.keys() & new_skills.keys()):
        was, now = old_skills[name], new_skills[name]
        if _scope(was) != _scope(now):
            out.append(
                _change(
                    "content",
                    f"skill {name}{_scope(was)} v{was['version']} →"
                    f"{_scope(now)} v{now['version']}",
                )
            )
        elif was["version"] != now["version"]:
            out.append(
                _change(
                    "content", f"skill {name} v{was['version']} → v{now['version']}"
                )
            )
    for key in ("options", "metadata"):
        before, after = old.get(key) or {}, new.get(key) or {}
        changed = sorted(
            k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
        )
        if changed:
            out.append(_change("content", f"{key} {', '.join(changed)}"))
    return out


def _store(store: Mapping[str, Any] | None) -> str:
    """``shared common1-perf (read)``, ``agent (read_write)``; ``(none)``."""
    if not store:
        return "(none)"
    name = f" {store['name']}" if store.get("name") else ""
    return f"{store['scope']}{name} ({store.get('access', 'read_write')})"


def _filesystem(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """A definition carries ``filesystem`` only when it turns something on."""
    out: list[Change] = []
    was, now = old.get("company", "none"), new.get("company", "none")
    if was != now:
        out.append(_change("surface", f"filesystem.company {was} → {now}"))
    was_store, now_store = _store(old.get("store")), _store(new.get("store"))
    if was_store != now_store:
        out.append(_change("surface", f"filesystem.store {was_store} → {now_store}"))
    return out


def _ibmi_prebuilt(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    return (definition.get("ibmi") or {}).get("prebuilt") or {}


def _tools(
    old: Mapping[str, Any], new: Mapping[str, Any], budget: list[int]
) -> list[Change]:
    out: list[Change] = []
    before, after = _ibmi_prebuilt(old), _ibmi_prebuilt(new)
    if before.get("source") != after.get("source"):
        out.append(
            _change(
                "surface",
                f"prebuilt ibmi source {_show(before.get('source'))} → "
                f"{_show(after.get('source'))}",
            )
        )
    old_sets, new_sets = before.get("toolsets") or [], after.get("toolsets") or []
    out += [_change("surface", f"+ toolset {s}") for s in new_sets if s not in old_sets]
    out += [_change("surface", f"− toolset {s}") for s in old_sets if s not in new_sets]
    # A definition carries ``company`` only as the opt-out (``false``).
    was, now = old.get("company", True), new.get("company", True)
    if was != now:
        out.append(_change("surface", f"company {was} → {now}"))
    # A definition carries ``allow_override`` only when it is on.
    was, now = old.get("allow_override", False), new.get("allow_override", False)
    if was != now:
        out.append(_change("authority", f"allow_override {was} → {now}"))
    out += _filesystem(old.get("filesystem") or {}, new.get("filesystem") or {})

    old_kits = {t["name"]: t for t in old.get("toolkits") or []}
    new_kits = {t["name"]: t for t in new.get("toolkits") or []}
    out += [
        _change("surface", f"+ toolkit {n}{_scope(t)}")
        for n, t in new_kits.items()
        if n not in old_kits
    ]
    out += [
        _change("surface", f"− toolkit {n}{_scope(t)}")
        for n, t in old_kits.items()
        if n not in new_kits
    ]
    for name in (n for n in new_kits if n in old_kits):
        was, now = _scope(old_kits[name]), _scope(new_kits[name])
        if was != now:
            out.append(_change("surface", f"toolkit {name}{was} →{now}"))
        out += [
            _change("surface", f"toolkit {name} {key}")
            for key in ("include_tools", "exclude_tools", "confirm")
            if old_kits[name].get(key) != new_kits[name].get(key)
        ]

    old_tools = (old.get("ibmi") or {}).get("tools") or {}
    new_tools = (new.get("ibmi") or {}).get("tools") or {}
    for name in sorted(new_tools.keys() - old_tools.keys()):
        out.append(_change("surface", f"+ {name} ({new_tools[name].get('source')})"))
    for name in sorted(old_tools.keys() - new_tools.keys()):
        out.append(_change("surface", f"− {name} ({old_tools[name].get('source')})"))
    for name in sorted(old_tools.keys() & new_tools.keys()):
        o, n = old_tools[name], new_tools[name]
        if o.get("source") != n.get("source"):
            out.append(
                _change(
                    "surface", f"{name} moved {o.get('source')} → {n.get('source')}"
                )
            )
        if o.get("parameters") != n.get("parameters"):
            out.append(_change("surface", f"{name} parameters"))
        if _confirm(o) != _confirm(n):
            out.append(
                _change("surface", f"{name} confirm {_confirm(o)} → {_confirm(n)}")
            )
        if o.get("statement") != n.get("statement"):
            lines = _lines(o.get("statement"), n.get("statement"), budget)
            out.append(_change("content", f"{name} statement {lines}"))
        other = sorted(
            k
            for k in o.keys() | n.keys()
            if k not in ("source", "parameters", "statement", "confirm")
            and o.get(k) != n.get(k)
        )
        if other:
            out.append(_change("content", f"{name} {', '.join(other)}"))
    return out


def _keys(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    return sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))


def _prebuilt(entry: Mapping[str, Any]) -> str:
    """``shop (data, monitor; exclude execute_sql; confirm list_locks)``."""
    parts = [", ".join(entry.get("toolsets") or ["default"])]
    for key in ("exclude", "confirm"):
        if entry.get(key):
            parts.append(f"{key} {', '.join(entry[key])}")
    return f"{entry['source']} ({'; '.join(parts)})"


def _sources(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """A definition's ``sources`` and Toolbox ``tools`` and ``prebuilt``
    (its IBM i tools are under ``ibmi``): a source or a
    Toolbox tool added, removed or repointed, and a prebuilt entry changed,
    are surface; a tool's description or statement is content."""
    out: list[Change] = []
    before, after = old.get("sources") or {}, new.get("sources") or {}
    out += [
        _change("surface", f"+ source {n} ({after[n]['type']})")
        for n in after
        if n not in before
    ]
    out += [_change("surface", f"− source {n}") for n in before if n not in after]
    out += [
        _change("surface", f"source {n} {', '.join(_keys(before[n], after[n]))}")
        for n in after
        if n in before and before[n] != after[n]
    ]
    was, now = old.get("toolbox") or {}, new.get("toolbox") or {}
    old_tools, new_tools = was.get("tools") or {}, now.get("tools") or {}
    for name in sorted(new_tools.keys() - old_tools.keys()):
        out.append(_change("surface", f"+ {name} ({new_tools[name].get('source')})"))
    for name in sorted(old_tools.keys() - new_tools.keys()):
        out.append(_change("surface", f"− {name} ({old_tools[name].get('source')})"))
    for name in sorted(old_tools.keys() & new_tools.keys()):
        changed = _keys(old_tools[name], new_tools[name])
        content = [k for k in changed if k in ("description", "statement", "offload")]
        surface = [k for k in changed if k not in content]
        if surface:
            out.append(_change("surface", f"{name} {', '.join(surface)}"))
        if content:
            out.append(_change("content", f"{name} {', '.join(content)}"))
    old_sets = [_prebuilt(e) for e in was.get("prebuilt") or []]
    new_sets = [_prebuilt(e) for e in now.get("prebuilt") or []]
    out += [
        _change("surface", f"+ prebuilt {s}") for s in new_sets if s not in old_sets
    ]
    out += [
        _change("surface", f"− prebuilt {s}") for s in old_sets if s not in new_sets
    ]
    return out


def _prebuilt_offload(definition: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each prebuilt entry's ``offload`` list, by source."""
    entries = [
        *((definition.get("toolbox") or {}).get("prebuilt") or []),
        _ibmi_prebuilt(definition),
    ]
    out: dict[str, list[str]] = {}
    for entry in entries:
        if entry.get("offload"):
            out.setdefault(entry["source"], []).extend(entry["offload"])
    return out


def _offload(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    before, after = _prebuilt_offload(old), _prebuilt_offload(new)
    return [
        _change(
            "content",
            f"prebuilt {source} offload {', '.join(before.get(source, [])) or '(none)'}"
            f" → {', '.join(after.get(source, [])) or '(none)'}",
        )
        for source in sorted(before.keys() | after.keys())
        if sorted(before.get(source, [])) != sorted(after.get(source, []))
    ]


def _authority(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """Each ibmi source's ``requires``, entry by entry."""
    out: list[Change] = []
    before, after = old.get("requires") or {}, new.get("requires") or {}
    for source in after:
        added = requirement_items(after[source])
        removed = requirement_items(before[source]) if source in before else []
        out += [
            _change("authority", f"+ {i} → {source}") for i in added if i not in removed
        ]
        out += [
            _change("authority", f"− {i} → {source}") for i in removed if i not in added
        ]
    for source in before:
        if source not in after:
            out += [
                _change("authority", f"− {i} → {source}")
                for i in requirement_items(before[source])
            ]
    return out


def classify(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """Every difference from ``old`` to ``new``: content, then surface, then authority."""
    budget = [_DIFF_LINES]
    changes = (
        _content(old, new, budget)
        + _tools(old, new, budget)
        + _sources(old, new)
        + _offload(old, new)
        + _authority(old, new)
    )
    order: dict[ChangeClass, int] = {"content": 0, "surface": 1, "authority": 2}
    return sorted(changes, key=lambda c: order[c.class_])


def classify_team(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """Every difference between two team definitions: its name, model
    preference, description and instructions are ``content``; its mode and
    its members (added, removed, or listed in another order) are
    ``surface``: who the leader delegates to and how."""
    out = _content(old, new, [_DIFF_LINES])
    if old.get("mode") != new.get("mode"):
        out.append(
            _change(
                "surface",
                f"mode {_show(old.get('mode'))} → {_show(new.get('mode'))}",
            )
        )
    before, after = list(old.get("members") or []), list(new.get("members") or [])
    out += [_change("surface", f"+ member {m}") for m in after if m not in before]
    out += [_change("surface", f"− member {m}") for m in before if m not in after]
    if [m for m in before if m in after] != [m for m in after if m in before]:
        out.append(_change("surface", "members reordered"))
    return out


def authority_sources(old: Mapping[str, Any], new: Mapping[str, Any]) -> set[str]:
    """The ibmi sources of ``new`` that are new or whose ``requires`` or
    connection changed."""
    before, sources = old.get("requires") or {}, old.get("sources") or {}
    return {
        source
        for source, requires in (new.get("requires") or {}).items()
        if source not in before
        or before[source] != requires
        or sources.get(source) != (new.get("sources") or {}).get(source)
    }
