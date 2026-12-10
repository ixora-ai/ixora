"""Classify what changed between two manifest definitions.

- ``content`` — what the agent reads: name, description, instructions, model
  preferences (``model``, ``reasoning_model``, ``followup_model``), tool statements and descriptions, skills (their version or the
  scope the name resolved to), knowledge, learning, options, metadata. Needs
  nothing.
- ``surface`` — what the agent can call: a tool added, removed, or moved to
  another slot, its parameters or ``readOnly``, the toolsets, the default slot,
  a toolkit added or removed, resolved to another scope, or its filters
  changed, the Company tools turned on or off (``company``), the file
  systems (``filesystem``: Company file access, the store's scope, name or
  access). Needs review.
- ``authority`` — a profile added or removed, a ``requires`` entry added or
  removed. Needs a grant on each bound connection.

An ixora/v3 definition adds its ``sources`` and Toolbox tools: a source or a
Toolbox tool added, removed or changed, and a ``prebuilt`` entry, are surface;
a Toolbox tool's description or statement is content. (An ibmi source is also
a profile, so adding one is authority too.)

Both arguments are definitions as :func:`app.manifest.compile.compile_bundle`
builds them, so every tool carries its slot and every profile its full
``requires``.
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


def _read_only(tool: Mapping[str, Any]) -> Any:
    return (tool.get("security") or {}).get("readOnly")


def _without_read_only(tool: Mapping[str, Any]) -> dict[str, Any]:
    security = {
        k: v for k, v in (tool.get("security") or {}).items() if k != "readOnly"
    }
    return {k: v for k, v in tool.items() if k != "security"} | {"security": security}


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


def _tools(
    old: Mapping[str, Any], new: Mapping[str, Any], budget: list[int]
) -> list[Change]:
    out: list[Change] = []
    before, after = old.get("tools") or {}, new.get("tools") or {}
    if before.get("profile") != after.get("profile"):
        out.append(
            _change(
                "surface",
                f"tools.profile {_show(before.get('profile'))} → "
                f"{_show(after.get('profile'))}",
            )
        )
    old_sets, new_sets = before.get("toolsets", []), after.get("toolsets", [])
    out += [_change("surface", f"+ toolset {s}") for s in new_sets if s not in old_sets]
    out += [_change("surface", f"− toolset {s}") for s in old_sets if s not in new_sets]
    # A definition carries ``company`` only as the opt-out (``false``).
    was, now = old.get("company", True), new.get("company", True)
    if was != now:
        out.append(_change("surface", f"company {was} → {now}"))
    out += _filesystem(old.get("filesystem") or {}, new.get("filesystem") or {})

    old_kits = {t["name"]: t for t in before.get("toolkits") or []}
    new_kits = {t["name"]: t for t in after.get("toolkits") or []}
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

    old_tools, new_tools = before.get("ibmi") or {}, after.get("ibmi") or {}
    for name in sorted(new_tools.keys() - old_tools.keys()):
        out.append(_change("surface", f"+ {name} ({new_tools[name]['profile']})"))
    for name in sorted(old_tools.keys() - new_tools.keys()):
        out.append(_change("surface", f"− {name} ({old_tools[name]['profile']})"))
    for name in sorted(old_tools.keys() & new_tools.keys()):
        o, n = old_tools[name], new_tools[name]
        if o["profile"] != n["profile"]:
            out.append(
                _change("surface", f"{name} moved {o['profile']} → {n['profile']}")
            )
        if o.get("parameters") != n.get("parameters"):
            out.append(_change("surface", f"{name} parameters"))
        if _read_only(o) != _read_only(n):
            out.append(
                _change(
                    "surface",
                    f"{name} readOnly {_show(_read_only(o))} → {_show(_read_only(n))}",
                )
            )
        if o.get("statement") != n.get("statement"):
            lines = _lines(o.get("statement"), n.get("statement"), budget)
            out.append(_change("content", f"{name} statement {lines}"))
        o_rest, n_rest = _without_read_only(o), _without_read_only(n)
        other = sorted(
            k
            for k in o_rest.keys() | n_rest.keys()
            if k not in ("profile", "parameters", "statement")
            and o_rest.get(k) != n_rest.get(k)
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
    """An ixora/v3 definition's ``sources`` and Toolbox ``tools`` and
    ``prebuilt`` (its IBM i tools are under ``tools.ibmi``): a source or a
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
        content = [k for k in changed if k in ("description", "statement")]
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


def _authority(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    out: list[Change] = []
    before, after = old.get("profiles") or {}, new.get("profiles") or {}
    for slot in after:
        added = requirement_items(after[slot]["requires"])
        if slot in before:
            removed = requirement_items(before[slot]["requires"])
            added, removed = (
                [i for i in added if i not in removed],
                [i for i in removed if i not in added],
            )
            if before[slot].get("description") != after[slot].get("description"):
                out.append(_change("content", f"profile {slot} description"))
        else:
            removed = []
            out.append(_change("authority", f"+ profile {slot}"))
        out += [_change("authority", f"+ {item} → {slot}") for item in added]
        out += [_change("authority", f"− {item} → {slot}") for item in removed]
    out += [
        _change("authority", f"− profile {slot}")
        for slot in before
        if slot not in after
    ]
    return out


def classify(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    """Every difference from ``old`` to ``new``: content, then surface, then authority."""
    budget = [_DIFF_LINES]
    changes = (
        _content(old, new, budget) + _tools(old, new, budget) + _authority(old, new)
    )
    if "sources" in old or "sources" in new:
        changes += _sources(old, new)
    order: dict[ChangeClass, int] = {"content": 0, "surface": 1, "authority": 2}
    return sorted(changes, key=lambda c: order[c.class_])


def authority_slots(old: Mapping[str, Any], new: Mapping[str, Any]) -> set[str]:
    """Slots of ``new`` that are new or whose ``requires`` changed."""
    before = old.get("profiles") or {}
    return {
        slot
        for slot, profile in (new.get("profiles") or {}).items()
        if slot not in before or before[slot]["requires"] != profile["requires"]
    }
