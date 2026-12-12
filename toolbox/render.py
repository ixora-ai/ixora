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
from collections.abc import Mapping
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
_TOOL_KEYS = ("confirm", "offload")
_PREBUILT_KEYS = {"source", "toolsets", "exclude", "confirm", "offload"}

# Source types on which ``access: read_only`` writes a session setting.
SESSION_READ_ONLY = frozenset({"postgres", "mysql", "sqlite"})

# The session setting ``access: read_only`` writes as a query parameter, by
# source type, and the values of it that mean read-only.
READ_ONLY_PARAMS = {
    "postgres": ("default_transaction_read_only", "on"),
    "mysql": ("transaction_read_only", "1"),
}
_READ_ONLY_VALUES = frozenset({"on", "true", "1", "yes"})
# Every name of that setting: MySQL 5.7 and MariaDB also read tx_read_only.
_READ_ONLY_NAMES = {
    "postgres": ("default_transaction_read_only",),
    "mysql": ("transaction_read_only", "tx_read_only"),
}


def _param_name(key: str) -> str:
    """A ``queryParams`` key as the session variable it names: lowercase,
    without leading ``@`` or a ``session.``, ``local.`` or ``global.``
    scope, so ``@@session.tx_read_only`` is ``tx_read_only``."""
    name = key.lower().lstrip("@")
    for scope in ("session.", "local.", "global."):
        if name.startswith(scope):
            return name.removeprefix(scope)
    return name


# The pool size Ixora writes for a Postgres source whose document sets none
# (Toolbox's default is max(4, CPU count), which differs by host). A value
# the document sets goes to Toolbox as written.
POOL_MAX_CONNS = 4
# A ``mode=`` parameter in the query string of a SQLite file URI.
_SQLITE_MODE = re.compile(r"(^|&)mode=([^&]*)")

# A free-form SQL tool (:func:`free_form`) runs on a copy of its source,
# ``<source>__free``, with a pool or client of its own, so a ``SET``, ``USE``
# or ``ALTER SESSION`` sent through it never stays on a pooled session that
# a fixed statement then runs on. Measured on Postgres and MySQL (evidence
# row 4 of the ixora-tb build); on every other type it is the safe side of
# an unmeasured risk. Two types keep one source:
FREE_SHARED_TYPES = frozenset(
    {
        # A copy opens the file a second time, and a copy of an in-memory
        # database is another, empty database.
        "sqlite",
        # ``writeMode: protected`` keeps one session per source by design
        # (Toolbox v1.19.0 internal/sources/bigquery/bigquery.go): a copy
        # would hide its temporary tables from the source's other tools.
        "bigquery",
    }
)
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

# The source types that sign in as the instance's own cloud identity: their
# Toolbox v1.19.0 driver (internal/sources/<dir>) builds its Google client
# with Application Default Credentials, whatever login the document names
# (the Cloud SQL and AlloyDB connectors fetch their certificates with it).
# Only an admin may declare one. A type is listed only once its driver has
# been read; AWS and Azure types are not in it.
CLOUD_IDENTITY_TYPES = frozenset(
    {
        "alloydb-admin",
        "alloydb-postgres",
        "bigquery",
        "bigtable",
        "cloud-gemini-data-analytics",
        "cloud-healthcare",
        "cloud-logging-admin",
        "cloud-monitoring",
        "cloud-sql-admin",
        "cloud-sql-mssql",
        "cloud-sql-mysql",
        "cloud-sql-postgres",
        "cloud-storage",
        "databaseinsights",
        "datalineage",
        "dataplex",
        "dataproc",
        "firestore",
        # Signs in to Looker with client_id and client_secret, and its
        # conversational analytics tool calls Google with the default
        # credentials.
        "looker",
        "serverless-spark",
        "spanner",
    }
)

# The source types outside CLOUD_IDENTITY_TYPES whose driver signs in as the
# instance's cloud identity when a field is set, and that field. With
# `useGCPIAM: true`, the Toolbox v1.19.0 redis and valkey drivers send a
# Google access token taken from Application Default Credentials as the AUTH
# password to whatever address the document names. Every other driver in
# internal/sources was read and none imports a cloud SDK.
CLOUD_IDENTITY_FIELDS = {"redis": "useGCPIAM", "valkey": "useGCPIAM"}


def cloud_identity(type_: str, document: Mapping[str, Any]) -> str | None:
    """Why a source of ``type_`` with ``document`` signs in as the
    instance's own cloud identity (a phrase for a refusal), else None. Any
    value of a CLOUD_IDENTITY_FIELDS field except ``false`` counts, a
    ``${NAME}`` reference included, and the field name is matched without
    regard to case."""
    if type_ in CLOUD_IDENTITY_TYPES:
        return f"a {type_} source"
    field = CLOUD_IDENTITY_FIELDS.get(type_)
    if field is None:
        return None
    for key, value in document.items():
        if (
            str(key).lower() == field.lower()
            and value is not None
            and value is not False
        ):
            return f"a {type_} source with {field}"
    return None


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


def source_refusal(type_: str, doc: Mapping[str, Any], read_only: bool) -> str | None:
    """Why the renderer cannot bound a Toolbox source document as it must,
    as ``<field>: <reason>``, else None: on Postgres and MySQL, whose
    ``queryParams`` Ixora reads, ``queryParams`` that is not a mapping of
    names to strings (another type's go to Toolbox as written); on a
    ``read_only`` source, a parameter
    that sets the read-only session setting to another value, or a SQLite
    ``mode`` other than ``ro``."""
    params = doc.get("queryParams")
    setting = READ_ONLY_PARAMS.get(type_)
    if params is not None and setting is not None:
        if not isinstance(params, Mapping) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in params.items()
        ):
            return "queryParams: must be a mapping of parameter names to strings"
        for key, value in params.items() if read_only else ():
            names = _READ_ONLY_NAMES[type_]
            if _param_name(key) in names:
                if value.strip().lower() not in _READ_ONLY_VALUES:
                    return (
                        f"queryParams.{key}: access: read_only sets "
                        f"{setting[0]} to {setting[1]}; leave it out, or use "
                        "access: read_write"
                    )
            elif any(n in value.lower() for n in ("transaction_read_only", *names)):
                return (
                    f"queryParams.{key}: access: read_only sets {setting[0]}; "
                    "another parameter may not change it"
                )
    database = doc.get("database")
    if type_ == "sqlite" and read_only and isinstance(database, str):
        _, query, _ = _uri_parts(database)
        if any(m.group(2) != "ro" for m in _SQLITE_MODE.finditer(query or "")):
            return (
                "database: access: read_only opens the file with mode=ro; "
                "leave mode out, or use access: read_write"
            )
    return None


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


def _uri_parts(text: str) -> tuple[str, str | None, str]:
    """A SQLite URI as its path, its query string (None when it has no
    ``?``) and its fragment with the ``#``. A ``?`` after the first ``#``
    belongs to the fragment."""
    body, hash_, fragment = text.partition("#")
    path, mark, query = body.partition("?")
    return path, (query if mark else None), hash_ + fragment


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
    """The prebuilt tools one source attaches, those that pause, and those
    whose large results are stored (``offload``)."""

    type: str
    tools: list[str]
    confirm: list[str]
    offload: list[str]


def _entries(prebuilt: list[Any]) -> list[dict[str, Any]]:
    entries = []
    for raw in prebuilt or []:
        if isinstance(raw, str):
            raw = {"source": raw}
        if not isinstance(raw, dict) or not isinstance(raw.get("source"), str):
            raise PrebuiltInvalid(
                "A prebuilt entry is a source name or {source, toolsets, exclude, "
                "confirm, offload}"
            )
        extra = set(raw) - _PREBUILT_KEYS
        if extra:
            raise PrebuiltInvalid(
                f"Unknown key(s) {', '.join(sorted(extra))} in the prebuilt entry "
                f"for {raw['source']!r}"
            )
        for key in ("toolsets", "exclude", "confirm", "offload"):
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
    source, an unknown collection or tool name, a ``confirm`` or ``offload``
    name that is not attached, or a tool name two sources would both attach.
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
        acc = wanted.setdefault(
            name, {"toolsets": [], "exclude": [], "confirm": [], "offload": []}
        )
        acc["toolsets"] += entry.get("toolsets") or ["default"]
        for key in ("exclude", "confirm", "offload"):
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
        for key in ("confirm", "offload"):
            missing = [t for t in acc[key] if t not in tools]
            if missing:
                raise PrebuiltInvalid(
                    f"prebuilt {key} for {name!r} names {', '.join(missing)}, "
                    "which is not attached"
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
            type=type_,
            tools=tools,
            confirm=list(dict.fromkeys(acc["confirm"])),
            offload=list(dict.fromkeys(acc["offload"])),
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
    """A source as Toolbox gets it, bounded as :func:`source_refusal` says: a
    ``read_only`` source always gets the read-only setting (a named source
    narrowed from a ``read_write`` connection too), and a Postgres pool its
    bound. Raises :class:`SourceInvalid` for a document stored before the
    rules held that they refuse."""
    type_ = str(doc.get("type"))
    out = {k: copy.deepcopy(v) for k, v in doc.items() if k not in _SOURCE_KEYS}
    read_only = doc.get("access", "read_only") == "read_only"
    params = out.get("queryParams")
    if params is not None:
        params = dict(params) if isinstance(params, Mapping) else params
        # The read-only setting is assigned below, whatever the document says.
        setting = READ_ONLY_PARAMS.get(type_)
        if read_only and setting and isinstance(params, dict):
            names = _READ_ONLY_NAMES[type_]
            params = {k: v for k, v in params.items() if _param_name(k) not in names}
        refusal = source_refusal(type_, {"queryParams": params}, False)
        if refusal is not None:
            raise SourceInvalid(f"Source {name!r}: {refusal}")
    if type_ in READ_ONLY_PARAMS:
        params = dict(params or {})
        if type_ == "postgres":
            out.setdefault("connectTimeout", 5)
            params.setdefault("pool_max_conns", str(POOL_MAX_CONNS))
            params.setdefault("pool_max_conn_idle_time", "5m")
        else:
            params.setdefault("timeout", "5s")
        if read_only:
            key, value = READ_ONLY_PARAMS[type_]
            params[key] = value
        out["queryParams"] = params
    elif type_ == "sqlite" and read_only and isinstance(out.get("database"), str):
        database = out["database"]
        if not database.startswith("file:"):
            database = f"file:{_uri_path(database)}"
        path, query, fragment = _uri_parts(database)
        if query and _SQLITE_MODE.search(query):
            query = _SQLITE_MODE.sub(r"\1mode=ro", query)
        else:
            query = f"{query}&mode=ro" if query else "mode=ro"
        out["database"] = f"{path}?{query}{fragment}"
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


def free_form(source_type: Any, tool: dict[str, Any]) -> bool:
    """True for a tool that runs its caller's SQL, which runs on its source's
    copy: a tool whose type ends in ``-execute-sql`` (a managed type's tool
    is typed after its engine, ``postgres-execute-sql`` on
    ``cloud-sql-postgres``), and a tool with ``templateParameters``, whose
    values Toolbox writes into the statement as text. Never on a type of
    :data:`FREE_SHARED_TYPES`."""
    if source_type in FREE_SHARED_TYPES:
        return False
    return str(tool.get("type", "")).endswith("-execute-sql") or bool(
        tool.get("templateParameters")
    )


def _split_free(
    sources: dict[str, dict[str, Any]], docs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``docs`` with each free-form SQL tool moved to ``<source>__free``, a
    copy of its source document, when the source also serves a fixed tool:
    the two then never share a pooled database session (module
    :data:`FREE_SHARED_TYPES`)."""
    by_source: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        if doc["kind"] == "tool":
            by_source.setdefault(str(doc.get("source")), []).append(doc)
    copies: list[dict[str, Any]] = []
    for doc in docs:
        if doc["kind"] != "source":
            continue
        tools = by_source.get(doc["name"], [])
        free = [t for t in tools if free_form(doc.get("type"), t)]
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
