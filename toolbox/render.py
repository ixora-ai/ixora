"""Turn a v3 manifest's ``sources``, ``tools`` and ``prebuilt`` into Toolbox YAML.

The output is Toolbox's flat format: one ``kind: source`` or ``kind: tool``
document per item. It covers the sources that Toolbox serves; ``type: ibmi``
sources, their ``ibmi-sql`` tools and their ``prebuilt`` entries run natively
and are left out.

Toolbox replaces ``${NAME}`` and ``${NAME:default}`` in the raw text before it
parses the YAML. Two rules follow from that:

- A ``${NAME}`` reference (``NAME`` matches ``^[A-Z][A-Z0-9_]*$``) in a source
  document's string is a secret reference. The string is written as a
  single-quoted scalar, and the value the child gets in its environment has
  every ``'`` doubled (:func:`toolbox.service.child_env`), so any character
  except a line break survives the substitution.
- Every other ``${`` is written as ``${ixora_lit:$}{``. Toolbox finds no
  ``ixora_lit`` in the child's environment (a manifest name is upper case),
  substitutes the default ``$`` and does not scan its output again, so the
  tool sees the original ``${``.

Prebuilt tools come from the files under ``toolbox/prebuilt/``, copied
unchanged from Toolbox v1.19.0 and named after the source type they serve
(README.md says which file each one is).
"""

from __future__ import annotations

import copy
import functools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PREBUILT_DIR = Path(__file__).parent / "prebuilt"

REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
# Toolbox's own placeholder pattern (cmd/internal/config.go, parseEnv).
_PLACEHOLDER = re.compile(r"\$\{(\w+)(?::([^}]*))?\}")
LITERAL = "${ixora_lit:$}{"

IBMI = "ibmi"
ALL = "all"
DEFAULT = "data"

# Ixora keys stripped from the documents Toolbox gets.
_SOURCE_KEYS = ("access",)
_TOOL_KEYS = ("confirm",)
_PREBUILT_KEYS = {"source", "toolsets", "exclude", "confirm"}

# Source types on which ``access: read_only`` writes a session setting.
SESSION_READ_ONLY = frozenset({"postgres", "mysql", "sqlite"})

# Source types whose free-form SQL tools (type ``<type>-execute-sql``) run on
# a copy of their source, ``<source>__free``, with a pool of its own, so a
# ``SET`` sent through one never reaches the source's fixed-statement tools.
# Measured on Postgres and MySQL (evidence row 4 of the ixora-tb build).
FREE_TYPES = frozenset({"postgres", "mysql"})
FREE_SUFFIX = "__free"

# Every source type Toolbox v1.19.0 registers (internal/sources/*).
SOURCE_TYPES = frozenset(
    {
        "alloydb-admin",
        "alloydb-postgres",
        "arcadedb",
        "bigquery",
        "bigtable",
        "cassandra",
        "clickhouse",
        "cloud-gemini-data-analytics",
        "cloud-healthcare",
        "cloud-logging-admin",
        "cloud-monitoring",
        "cloud-sql-admin",
        "cloud-sql-mssql",
        "cloud-sql-mysql",
        "cloud-sql-postgres",
        "cloud-storage",
        "cockroachdb",
        "couchbase",
        "databaseinsights",
        "datalineage",
        "dataplex",
        "dataproc",
        "dgraph",
        "elasticsearch",
        "falkordb",
        "firebird",
        "firestore",
        "http",
        "looker",
        "mindsdb",
        "mongodb",
        "mssql",
        "mysql",
        "neo4j",
        "oceanbase",
        "oracle",
        "postgres",
        "redis",
        "scylladb",
        "serverless-spark",
        "singlestore",
        "snowflake",
        "spanner",
        "sqlite",
        "tidb",
        "trino",
        "valkey",
        "yugabytedb",
    }
)


class PrebuiltInvalid(ValueError):
    """A ``prebuilt`` entry or a tool name the manifest cannot have."""


class SourceInvalid(ValueError):
    """A source string the renderer cannot write safely."""


def source_type_known(type_: str) -> bool:
    """True for ``ibmi`` and every source type Toolbox 1.19 knows."""
    return type_ == IBMI or type_ in SOURCE_TYPES


def session_read_only(type_: str) -> bool:
    """True when ``access: read_only`` writes a session setting for ``type_``."""
    return type_ in SESSION_READ_ONLY


# ---------------------------------------------------------------------------
# Escaping and YAML output
# ---------------------------------------------------------------------------


class _Quoted(str):
    """A string that holds a secret reference: written single-quoted."""


def escape(text: str) -> str:
    """``text`` as Toolbox reads it literally."""
    return text.replace("${", LITERAL)


def unescape(text: str) -> str:
    return text.replace(LITERAL, "${")


def _control(text: str) -> bool:
    return any(ord(c) < 32 or ord(c) == 127 for c in text)


def _source_string(text: str) -> str:
    """A source document string: ``${NAME}`` stays a reference, any other
    ``${`` is made literal."""
    parts: list[str] = []
    last = 0
    for match in REF.finditer(text):
        parts.append(escape(text[last : match.start()]))
        parts.append(match.group(0))
        last = match.end()
    if not parts:
        return escape(text)
    if _control(text):
        # PyYAML would write it double-quoted, where a doubled ' is wrong.
        raise SourceInvalid(
            "A source string with a ${NAME} reference cannot hold a tab or a line break"
        )
    parts.append(escape(text[last:]))
    return _Quoted("".join(parts))


def _uri_path(text: str) -> str:
    """A plain path as a SQLite URI path: ``%``, ``?`` and ``#`` encoded
    outside the references."""
    pieces = REF.split(text)
    for index in range(0, len(pieces), 2):  # even pieces are literal text
        pieces[index] = (
            pieces[index].replace("%", "%25").replace("?", "%3F").replace("#", "%23")
        )
    for index in range(1, len(pieces), 2):
        pieces[index] = "${" + pieces[index] + "}"
    return "".join(pieces)


def sqlite_uri_refs(sources: dict[str, dict[str, Any]]) -> list[str]:
    """The references whose values land in a SQLite ``file:`` URI after
    rendering. Such a value must not hold ``%``, ``?`` or ``#``: SQLite would
    cut the path there and drop ``mode=ro``."""
    names: list[str] = []
    for name, doc in sources.items():
        if not (_is_toolbox(sources, name) and doc.get("type") == "sqlite"):
            continue
        database = _toolbox_source(name, doc).get("database")
        if isinstance(database, str) and database.startswith("file:"):
            names += REF.findall(database)
    return list(dict.fromkeys(names))


def _walk(value: Any, fn: Any) -> Any:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, dict):
        return {_walk(k, escape): _walk(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [_walk(v, fn) for v in value]
    return value


class _Dumper(yaml.SafeDumper):
    pass


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    # A double-quoted scalar can never be read as holding a comment, and
    # Toolbox skips a placeholder that follows a YAML comment on its line.
    style = '"' if ("$" in value or "#" in value) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


def _represent_quoted(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(value), style="'")


_Dumper.add_representer(str, _represent_str)
_Dumper.add_representer(_Quoted, _represent_quoted)


def dump(documents: list[dict[str, Any]]) -> str:
    """Multi-document YAML, no line folding."""
    return "---\n".join(
        yaml.dump(
            doc, Dumper=_Dumper, sort_keys=False, width=1_000_000, allow_unicode=True
        )
        for doc in documents
    )


# ---------------------------------------------------------------------------
# Prebuilt tools
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Prebuilt:
    """The prebuilt tools Toolbox 1.19 ships for one source type."""

    type: str
    tools: dict[str, dict[str, Any]]  # name -> tool document, `source` removed
    toolsets: dict[str, list[str]]  # collection name -> tool names
    default: str  # `data` when the file has it, else `all`
    fields: dict[str, str]  # placeholder name -> the source field it fills

    def names(self, toolset: str) -> list[str]:
        if toolset == ALL:
            return list(self.tools)
        return self.toolsets[toolset]

    def toolset_names(self) -> list[str]:
        return [*self.toolsets, ALL]


def prebuilt_types() -> list[str]:
    """The source types with prebuilt tools, sorted."""
    return sorted(path.stem for path in PREBUILT_DIR.glob("*.yaml"))


@functools.cache
def load_prebuilt(type_: str) -> Prebuilt | None:
    """The prebuilt tools for ``type_``, or None when Toolbox ships none.

    A file can declare several sources (an AlloyDB or Cloud SQL file also
    declares its admin and monitoring sources). Only the tools of the source
    of type ``type_`` are kept, and each collection is narrowed to them.
    """
    if type_ not in prebuilt_types():
        return None
    documents = [
        doc
        for doc in yaml.safe_load_all((PREBUILT_DIR / f"{type_}.yaml").read_text())
        if isinstance(doc, dict)
    ]
    source = next(
        d for d in documents if d.get("kind") == "source" and d.get("type") == type_
    )
    tools = {
        d["name"]: {k: v for k, v in d.items() if k not in ("kind", "name", "source")}
        for d in documents
        if d.get("kind") == "tool" and d.get("source") == source["name"]
    }
    toolsets: dict[str, list[str]] = {}
    for doc in documents:
        if doc.get("kind") in ("toolset", "group"):
            names = [n for n in doc.get("tools") or [] if n in tools]
            if names:
                toolsets[doc["name"]] = names
    fields = {}
    for field, value in source.items():
        match = _PLACEHOLDER.fullmatch(value) if isinstance(value, str) else None
        if match:
            fields[match.group(1)] = field
    return Prebuilt(
        type=type_,
        tools=tools,
        toolsets=toolsets,
        default=DEFAULT if DEFAULT in toolsets else ALL,
        fields=fields,
    )


def _require_prebuilt(type_: str) -> Prebuilt:
    found = load_prebuilt(type_)
    if found is None:
        raise PrebuiltInvalid(
            f"Toolbox 1.19 has no prebuilt tools for source type {type_!r}; "
            f"types with prebuilt tools: {', '.join(prebuilt_types())}"
        )
    return found


def _known(kind: str, names: list[str], valid: list[str], type_: str) -> None:
    unknown = [n for n in names if n not in valid]
    if unknown:
        raise PrebuiltInvalid(
            f"Unknown prebuilt {kind} {', '.join(map(repr, unknown))} for type "
            f"{type_!r}; valid: {', '.join(valid)}"
        )


def prebuilt_tool_names(type_: str, toolsets: list[str]) -> list[str]:
    """The tool names ``toolsets`` of ``type_`` attach, in file order.

    ``default`` names the type's default collection. Raises
    :class:`PrebuiltInvalid` for an unknown type or collection.
    """
    found = _require_prebuilt(type_)
    wanted = [found.default if t == "default" else t for t in toolsets]
    _known("toolset", wanted, found.toolset_names(), type_)
    chosen = {name for t in wanted for name in found.names(t)}
    return [name for name in found.tools if name in chosen]


def prebuilt_catalog(*, descriptions: bool = False) -> list[dict[str, Any]]:
    """Every type's prebuilt collections: ``[{type, toolsets: [{name, tools}],
    default}]``. With ``descriptions``, each type also carries ``tools:
    [{name, description}]``."""
    catalog = []
    for type_ in prebuilt_types():
        found = _require_prebuilt(type_)
        entry: dict[str, Any] = {
            "type": type_,
            "toolsets": [
                {"name": name, "tools": found.names(name)}
                for name in found.toolset_names()
            ],
            "default": found.default,
        }
        if descriptions:
            entry["tools"] = [
                {"name": name, "description": str(doc.get("description", "")).strip()}
                for name, doc in found.tools.items()
            ]
        catalog.append(entry)
    return catalog


@dataclass
class Attached:
    """The prebuilt tools one source attaches, and those that pause."""

    type: str
    tools: list[str]
    confirm: list[str]


def _entries(prebuilt: list[Any]) -> list[dict[str, Any]]:
    entries = []
    for raw in prebuilt or []:
        if isinstance(raw, str):
            raw = {"source": raw}
        if not isinstance(raw, dict) or not isinstance(raw.get("source"), str):
            raise PrebuiltInvalid(
                "A prebuilt entry is a source name or {source, toolsets, exclude, "
                "confirm}"
            )
        extra = set(raw) - _PREBUILT_KEYS
        if extra:
            raise PrebuiltInvalid(
                f"Unknown key(s) {', '.join(sorted(extra))} in the prebuilt entry "
                f"for {raw['source']!r}"
            )
        for key in ("toolsets", "exclude", "confirm"):
            value = raw.get(key, [])
            if not isinstance(value, list) or not all(
                isinstance(v, str) for v in value
            ):
                raise PrebuiltInvalid(
                    f"prebuilt {key} for {raw['source']!r} must be a list of names"
                )
        entries.append(raw)
    return entries


def resolve_prebuilt(
    sources: dict[str, dict[str, Any]], prebuilt: list[Any]
) -> dict[str, Attached]:
    """The prebuilt tools each Toolbox source attaches, by source name.

    Several entries for one source add up: the union of their collections,
    less the union of their ``exclude`` lists. ``ibmi`` entries are left out
    (they run natively). Raises :class:`PrebuiltInvalid` for an undeclared
    source, an unknown collection or tool name, a ``confirm`` name that is not
    attached, or a tool name two sources would both attach.
    """
    wanted: dict[str, dict[str, list[str]]] = {}
    for entry in _entries(prebuilt):
        name = entry["source"]
        source = sources.get(name)
        if not isinstance(source, dict):
            raise PrebuiltInvalid(f"prebuilt names {name!r}, which is not a source")
        type_ = str(source.get("type"))
        if type_ == IBMI:
            continue
        found = _require_prebuilt(type_)
        acc = wanted.setdefault(name, {"toolsets": [], "exclude": [], "confirm": []})
        acc["toolsets"] += entry.get("toolsets") or ["default"]
        for key in ("exclude", "confirm"):
            _known("tool", entry.get(key, []), list(found.tools), type_)
            acc[key] += entry.get(key, [])

    attached: dict[str, Attached] = {}
    owner: dict[str, str] = {}
    for name, acc in wanted.items():
        type_ = str(sources[name]["type"])
        tools = [
            t
            for t in prebuilt_tool_names(type_, acc["toolsets"])
            if t not in acc["exclude"]
        ]
        missing = [t for t in acc["confirm"] if t not in tools]
        if missing:
            raise PrebuiltInvalid(
                f"prebuilt confirm for {name!r} names {', '.join(missing)}, which "
                "is not attached"
            )
        for tool in tools:
            if tool in owner:
                raise PrebuiltInvalid(
                    f"Prebuilt tool {tool!r} is attached from both {owner[tool]!r} "
                    f"and {name!r}; one agent serves each tool name once. Exclude "
                    "it from one of them."
                )
            owner[tool] = name
        attached[name] = Attached(
            type=type_, tools=tools, confirm=list(dict.fromkeys(acc["confirm"]))
        )
    return attached


def _bind_fields(text: str, found: Prebuilt, source: dict[str, Any]) -> str:
    """A prebuilt tool string with the placeholders its file fills from the
    source (Snowflake's ``${SNOWFLAKE_DATABASE}``, Spanner's
    ``${SPANNER_DIALECT:googlesql}``) replaced by the manifest source's value,
    or by the placeholder's default."""

    def sub(match: re.Match[str]) -> str:
        field = found.fields.get(match.group(1))
        if field is not None and field in source:
            value = source[field]
            if isinstance(value, str) and "${" in value:
                raise PrebuiltInvalid(
                    f"The prebuilt tools of type {found.type!r} need the source "
                    f"field {field!r} as a plain value, not a reference"
                )
            return str(value)
        if match.group(2) is not None:
            return match.group(2)
        return match.group(0)

    return _PLACEHOLDER.sub(sub, text)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _toolbox_source(name: str, doc: dict[str, Any]) -> dict[str, Any]:
    type_ = doc.get("type")
    out = {k: copy.deepcopy(v) for k, v in doc.items() if k not in _SOURCE_KEYS}
    read_only = doc.get("access", "read_only") == "read_only"
    if type_ == "postgres":
        out.setdefault("connectTimeout", 5)
        params = dict(out.get("queryParams") or {})
        # Toolbox's pool default is max(4, CPU count), which differs by host.
        params.setdefault("pool_max_conns", "4")
        params.setdefault("pool_max_conn_idle_time", "5m")
        if read_only:
            params.setdefault("default_transaction_read_only", "on")
        out["queryParams"] = params
    elif type_ == "mysql":
        params = dict(out.get("queryParams") or {})
        params.setdefault("timeout", "5s")
        if read_only:
            params.setdefault("transaction_read_only", "1")
        out["queryParams"] = params
    elif type_ == "sqlite" and read_only and isinstance(out.get("database"), str):
        database = out["database"]
        if "mode=" not in database:
            if not database.startswith("file:"):
                database = f"file:{_uri_path(database)}"
            out["database"] = database + ("&" if "?" in database else "?") + "mode=ro"
    return {"kind": "source", "name": name, **_own(_walk(out, _source_string))}


def _own(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` without ``kind`` and ``name``: Ixora sets both, so a document
    cannot turn a source into a tool or serve a tool under another name than
    the one Ixora lists and confirms (``app.manifest.v3`` also refuses them)."""
    return {k: v for k, v in doc.items() if k not in ("kind", "name")}


def _is_toolbox(sources: dict[str, Any], name: Any) -> bool:
    source = sources.get(name) if isinstance(name, str) else None
    return isinstance(source, dict) and source.get("type") != IBMI


def documents(
    sources: dict[str, dict[str, Any]],
    tools: dict[str, dict[str, Any]],
    prebuilt: list[Any],
) -> list[dict[str, Any]]:
    """The Toolbox documents, escaped, in the order :func:`render` writes them."""
    docs: list[dict[str, Any]] = [
        _toolbox_source(name, doc)
        for name, doc in sources.items()
        if _is_toolbox(sources, name)
    ]
    names: set[str] = set()
    for name, doc in tools.items():
        if not _is_toolbox(sources, doc.get("source")):
            continue
        body = {k: v for k, v in doc.items() if k not in _TOOL_KEYS}
        docs.append({"kind": "tool", "name": name, **_own(_walk(body, escape))})
        names.add(name)
    for source_name, attached in resolve_prebuilt(sources, prebuilt).items():
        found = _require_prebuilt(attached.type)
        source = sources[source_name]
        for tool in attached.tools:
            if tool in names:
                raise PrebuiltInvalid(
                    f"Tool {tool!r} has the name of a prebuilt tool of "
                    f"{source_name!r}; rename it or exclude the prebuilt one"
                )
            body = _walk(
                copy.deepcopy(found.tools[tool]),
                lambda s, f=found, src=source: escape(_bind_fields(s, f, src)),
            )
            docs.append({"kind": "tool", "name": tool, **body, "source": source_name})
    return _split_free(sources, docs)


def free_form(source_type: Any, tool_type: Any) -> bool:
    """True for a free-form SQL tool that runs on its source's copy."""
    return source_type in FREE_TYPES and tool_type == f"{source_type}-execute-sql"


def _split_free(
    sources: dict[str, dict[str, Any]], docs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``docs`` with each free-form SQL tool moved to ``<source>__free``, a
    copy of its source document, when the source also serves a fixed tool:
    the two then never share a pooled database session (module
    :data:`FREE_TYPES`)."""
    by_source: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        if doc["kind"] == "tool":
            by_source.setdefault(str(doc.get("source")), []).append(doc)
    copies: list[dict[str, Any]] = []
    for doc in docs:
        if doc["kind"] != "source":
            continue
        tools = by_source.get(doc["name"], [])
        free = [t for t in tools if free_form(doc.get("type"), t.get("type"))]
        if not free or len(free) == len(tools):
            continue
        name = doc["name"] + FREE_SUFFIX
        if name in sources:
            raise SourceInvalid(
                f"Source {name!r} has the name Ixora gives the free-form SQL "
                f"source of {doc['name']!r}; rename it"
            )
        copies.append({**copy.deepcopy(doc), "name": name})
        for tool in free:
            tool["source"] = name
    if not copies:
        return docs
    count = sum(1 for d in docs if d["kind"] == "source")
    return docs[:count] + copies + docs[count:]


def render(
    sources: dict[str, dict[str, Any]],
    tools: dict[str, dict[str, Any]],
    prebuilt: list[Any],
) -> str:
    """Toolbox YAML for the manifest's Toolbox sources and tools. It holds
    ``${NAME}`` references, never a secret value."""
    return dump(documents(sources, tools, prebuilt))


def tool_list(docs: list[dict[str, Any]]) -> list[dict[str, str]]:
    """``[{name, description}]`` of the tool documents, as the model sees them."""
    return [
        {
            "name": doc["name"],
            "description": unescape(str(doc.get("description", ""))).strip(),
        }
        for doc in docs
        if doc.get("kind") == "tool"
    ]


def refs(sources: dict[str, dict[str, Any]]) -> list[str]:
    """The ``${NAME}`` references in the Toolbox sources' strings, in order."""
    found: list[str] = []

    def collect(value: Any) -> Any:
        if isinstance(value, str):
            found.extend(REF.findall(value))
        return value

    for name, doc in sources.items():
        if _is_toolbox(sources, name):
            _walk(doc, collect)
    return list(dict.fromkeys(found))
